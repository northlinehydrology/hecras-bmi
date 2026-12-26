"""HEC-RAS unsteady flow as a BMI 2.0 model, in SI units, stepped through HEC-RAS's own restart files.

HEC-RAS has no library to step: its solver, ``RasUnsteady``, runs a plan from start to end. So each
``update_until(t)`` is one run of HEC's unchanged solver over the window [now, t], started from the restart
file the previous window wrote and writing one at t. The plan is preprocessed once by HEC-RAS (``.b##``,
``.x##`` and ``.p##.tmp.hdf``); each window's files are written from those (``plan.py``).

Values are read from the window's results at its end. Volumes are HEC-RAS's own: a cross section's flow volume
is RAS's cumulative volume over the window, integrated at every computation step.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import tomllib
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import h5py
import numpy as np
from bmipy import Bmi

from . import geometry as G
from .engine import Engine
from .plan import (Boundary, Window, b_series, boundaries, fmt8, gridded_rain, hdf_pairs,
                   interval_seconds as _interval_seconds, patch_b, patch_hdf, rst_name, window_pairs)
from .units import Units
from . import state as ST
from . import wq as WQ

TS = "Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series"
INPUT_FLOW = "boundary_water__volume_flow_rate"
INPUT_STAGE = "boundary_water_surface__elevation"
INPUT_GATE = "structure_gate__opening_height"
INPUT_GW = "groundwater-interflow_sat-zone_top__elevation"
INPUT_RAIN = "atmosphere_water__precipitation_leq-volume_flux"
GW_FLOW = "groundwater-interflow_water__volume_flow_rate"
GW_VOL = "groundwater-interflow_water__time_integral_of_volume_flow_rate"
RAIN_DEPTH = "atmosphere_water__time_integral_of_precipitation_leq-volume_flux"
INFIL_DEPTH = "soil_surface_water__time_integral_of_infiltration_volume_flux"
INPUT_ADDED = "model_grid_cell_water~added__volume_flow_rate"
ADDED_VOL = "model_grid_cell_water~added__time_integral_of_volume_flow_rate"
CELL_AREA = "model_grid_cell__area"
WQ_TEMP = "channel_water__temperature"
WQ_BND_TEMP = "boundary_water__temperature"
WQ_VOL = "channel_water__volume"
WQ_AREA = "channel_water_surface__area"
LINE_IN = "internal-line_water~incoming__last-update_time_integral_of_volume_flow_rate"

# boundary kind -> its input variable and units; held values are kept in the model's units as HEC-RAS reads them
_KINDS = {"flow": (INPUT_FLOW, "m3 s-1"), "stage": (INPUT_STAGE, "m"), "gate": (INPUT_GATE, "m"),
          "groundwater": (INPUT_GW, "m")}
_DEPTH = {"in": 0.0254, "mm": 0.001, "cm": 0.01, "ft": 0.3048, "m": 1.0}


def _last(name: str) -> str:
    """A total over the last update, from its total since the run's start (C2: the window goes before the quantity)."""
    return name.replace("__time_integral_of_", "__last-update_time_integral_of_")
DRY_DEPTH = 0.001   # m: a cell this shallow or dry at any computation step is dry (HEC-RAS's dry cells read 0.0)
SUMMARY = "Results/Unsteady/Output/Output Blocks/Base Output/Summary Output"


class DryLineError(RuntimeError):
    """A window in which an internal 2D line took water and one of its cells went dry: HEC-RAS 7.0.1 books a dry
    cell's share of the line's flow as taken though it isn't (its volume accounting's error takes the difference),
    so the window's results overstate the loss. The model isn't advanced: set a smaller flow and update again.
    ``dry`` maps each such line's boundary index to its dry cells (indexes into the 2D mesh)."""

    def __init__(self, msg: str, dry: dict[int, list[int]]):
        super().__init__(msg)
        self.dry = dry

def _columns(ds) -> dict[str, int]:
    """Column index of each variable in a results table, from its Variable_Unit attribute."""
    vu = ds.attrs.get("Variable_Unit")
    if vu is None:
        return {}
    names = [r if vu.ndim == 1 else r[0] for r in vu]   # (name, unit) rows, or names alone (groundwater)
    return {(n.decode() if isinstance(n, bytes) else str(n)).strip(): i for i, n in enumerate(names)}


STATE_FORMAT = 2         # 2 (0.10.0): the plan, .b## and .bc## by content, a later end allowed; 1 (0.9.x): bytes
MARKER = ".hecras-bmi"          # in every run folder: hecras-bmi made it, and may replace it
STATE_MANIFEST = "manifest.json"
STATE_VALUES = "values.npz"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _version() -> str:
    from . import __version__
    return __version__


def _squash(s: str) -> str:
    return " ".join(s.split())


def _attr(a, k: str) -> str:
    v = a[k]
    return (v.decode() if isinstance(v, bytes) else str(v)).strip()


@dataclass
class _Grid:
    kind: str                 # "points" or "unstructured"
    ids: list[str]            # one per node (points grids) or per face/cell (the mesh)
    x: np.ndarray
    y: np.ndarray
    mesh: G.Mesh | None = None


@dataclass
class _Var:
    grid: int
    units: str
    value: np.ndarray         # held in place: get_value_ptr hands it out
    location: str = "node"


@dataclass
class BoundarySeries:
    """A boundary's series over a span: a flow (m3 s-1) or a water temperature (deg C), at HEC-RAS's points.

    ``times`` are seconds since the plan's start (as ``get_current_time``), ``values`` SI. ``volume`` is a flow's
    water over ``start`` to ``end`` (m3): the trapezoid of its points, as HEC-RAS interpolates them; None for a
    temperature."""
    name: str                 # the input variable
    id: str                   # the boundary, as object_ids names it
    start: float
    end: float
    times: np.ndarray
    values: np.ndarray
    units: str
    volume: float | None = None


def _make_run_dir(run_dir: Path, src: Path) -> None:
    """An empty run folder. One hecras-bmi made before is replaced (it has MARKER, or a plan HDF's ``.source.hdf``
    copy from a release before the marker); the plan's folder ``src``, a folder that holds it, or any other folder
    with files in it is refused, with nothing in it touched."""
    if src.is_relative_to(run_dir):
        raise ValueError(f"run_dir is made anew, so it can't be the plan's folder or hold it: {run_dir}")
    if run_dir.exists():
        if not run_dir.is_dir() or (any(run_dir.iterdir()) and not (run_dir / MARKER).exists()
                                    and not any(run_dir.glob("*.p??.source.hdf"))):
            raise FileExistsError(f"{run_dir} exists and hecras-bmi didn't make it, so it isn't replaced: give another "
                                  "run_dir, or remove it yourself")
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)
    (run_dir / MARKER).write_text("a hecras-bmi run folder; removed and made anew by initialize\n")


class HecRasBmi(Bmi):
    """HEC-RAS unsteady flow (1D, 2D, or both) under BMI 2.0.

    ``initialize`` takes a preprocessed plan (``<project>.p##.tmp.hdf``, with its ``.b##`` and ``.x##`` beside
    it), or a TOML file::

        plan = "BaldEagle.p01.tmp.hdf"   # the preprocessed plan, relative to this file
        engine = "/opt/hec-ras/7.0.1"   # HEC's Linux engine folder; default $HECRAS_ENGINE
        runner = "auto"                 # native (Linux x86-64), docker, or auto
        run_dir = "runs/a"              # where each window runs, made anew (only a folder hecras-bmi made, or an
                                        # empty one, is replaced); default runs/<plan> beside the plan
        time_step = 86400               # seconds per update(); default one day
        threads = 1                     # solver threads
        keep_results = false            # keep each window's results HDF in run_dir/results

        [water_quality]                 # optional: HEC-RAS water quality (Windows engine), after each window
        bc = "BaldEagle.bc01"           # Ras.exe's .bc## for the plan; default <project>.bc<plan> beside the plan
        step = 600                      # fixed computation step, seconds; default the .bc's maximum step
        kinetics = "win/BaldEagle.p01.hdf"   # that Windows run's plan HDF, if the preprocessed plan lacks the
                                        # water quality kinetics (Event Conditions/Water Quality)
        keep_wq = false                 # keep each window's cell output (.wq##.hdf, .wq##, .wq_msg##) in
                                        # run_dir/wq_results
        pathways = ["q_net"]            # kinetics pathways the engine writes (the energy budget's heat terms)
        summary = false                 # the engine's water continuity summary, each step
        output_every_step = false       # the engine's output at every computation step, not the .bc's interval
        cell_length = "engine"          # "engine": each cell's length as HEC-RAS 7.0.1's engine takes it (its
                                        # cross section's ZSTRT, an elevation), byte-for-byte HEC-RAS; "channel":
                                        # the cell's channel length (docs/water-quality.md, "Cell length")
        runner = "auto"                 # native (Windows) or parallels (a Parallels Windows VM, from macOS)
        exe = "C:/Program Files (x86)/HEC/HEC-RAS/7.0.1/x64/RasWaterQuality.exe"   # default: this
        vm = "Windows 11"               # Parallels VM name

    Time is in seconds since the plan's simulation start. Each update runs whole hours. Values are in SI:
    m, m s-1, m3, m3 s-1, at the end of the last update. Before the first update, states are NaN: HEC-RAS
    computes its initial conditions in the first run.
    """

    _name = "HEC-RAS unsteady flow (hecras-bmi)"

    def __init__(self):
        self._open = False
        self._vars: dict[str, _Var] = {}
        self._grids: list[_Grid] = []

    # ------------------------------------------------------------------ setup
    def initialize(self, config_file: str | None = None) -> None:
        if config_file is None:
            raise ValueError("initialize needs a preprocessed plan (.p##.tmp.hdf) or a TOML config")
        cfg_path = Path(config_file).resolve()
        cfg: dict = {}
        if cfg_path.suffix.lower() == ".toml":
            cfg = tomllib.loads(cfg_path.read_text())
            plan_hdf = (cfg_path.parent / cfg["plan"]).resolve()
        else:
            plan_hdf = cfg_path
        m = re.fullmatch(r"(.+)\.p(\d\d)\.tmp\.hdf", plan_hdf.name)
        if not m:
            raise ValueError(f"{plan_hdf.name}: expected a preprocessed plan named <project>.p##.tmp.hdf")
        self.project, self.plan = m.group(1), m.group(2)
        src = plan_hdf.parent
        self._plan_hdf, self._src = plan_hdf, src
        engine_path = cfg.get("engine") or os.environ.get("HECRAS_ENGINE")
        if not engine_path:
            raise ValueError("no HEC-RAS engine: set engine in the TOML or HECRAS_ENGINE")
        if not Path(engine_path).is_absolute() and cfg:
            engine_path = cfg_path.parent / engine_path
        self.engine = Engine(engine_path, cfg.get("runner", "auto"), cfg.get("image", "rockylinux:8"),
                             cfg.get("threads", 1))
        base = cfg_path.parent if cfg else src
        self.run_dir = (base / cfg.get("run_dir", f"runs/{self.project}.p{self.plan}")).resolve()

        with h5py.File(plan_hdf, "r") as h:
            pi = h["Plan Data/Plan Information"].attrs
            geom_file = _attr(pi, "Geometry Filename")
            self.geom = geom_file[-2:]
            self.start_datetime = datetime.strptime(_attr(pi, "Simulation Start Time"), "%d%b%Y %H:%M:%S")
            end = datetime.strptime(_attr(pi, "Simulation End Time"), "%d%b%Y %H:%M:%S")
            self._output_interval = _interval_seconds(_attr(pi, "Base Output Interval"))
            self.units = Units.of(_attr(h.attrs, "Units System"))
            preprocessed = "GeomPreprocess" in h["Geometry"]
        self._end = (end - self.start_datetime).total_seconds()
        self._step = float(cfg.get("time_step", 86400.0))
        self._keep_results = bool(cfg.get("keep_results", False))

        # the working copy: every <project>.* file of the plan's folder
        _make_run_dir(self.run_dir, src)
        for f in src.iterdir():
            if f.is_file() and f.name.startswith(self.project + ".") and not f.name.startswith(self.project + ".io") \
                    and f.suffix not in (".rst", ".log") and ".source." not in f.name:
                shutil.copy2(f, self.run_dir / f.name)
        self._tmp = self.run_dir / f"{self.project}.p{self.plan}.tmp.hdf"
        self._bfile = self.run_dir / f"{self.project}.b{self.plan}"
        if not self._bfile.exists():
            raise FileNotFoundError(f"{self._bfile.name} missing beside the plan: preprocess the plan in HEC-RAS")
        if not preprocessed:
            # geometry tables (hydraulic property tables, 2D face and cell tables) from HEC's Linux preprocessor
            self.engine.run(self.run_dir, self.project, self.plan, self.geom, program="RasGeomPreprocess")
        self._source = self.run_dir / f"{self.project}.p{self.plan}.source.hdf"
        shutil.copy2(self._tmp, self._source)
        self._b_text = self._bfile.read_text(errors="replace")

        found = boundaries(self._b_text, self._source)
        # timed boundaries by kind, and the value each is held at (model units as HEC-RAS reads it; NaN: its own)
        self._bnd: dict[str, list[Boundary]] = {k: [b for b in found if b.kind == k] for k in _KINDS}
        self._bnd = {k: v for k, v in self._bnd.items() if v}
        self._held = {k: np.full(len(v), np.nan) for k, v in self._bnd.items()}
        with h5py.File(self._source, "r") as h:
            self._xs = G.cross_sections(h, self.units.length)
            self._mesh = G.mesh(h, self.units.length)
            self._sa = G.storage_areas(h, self.units.length)
            self._lines = G.internal_lines(h, self._mesh)
            self._st = G.structures(h, self._xs, self.units.length)
            rain = gridded_rain(h) if self._mesh is not None else None
            self._rain_depth = _DEPTH.get(_attr(rain.attrs, "Units").lower()) if rain is not None else None
            self._rain_areas = set(rain["2D Flow Areas"]) if rain is not None else set()
            # rain HEC-RAS reports per cell: gridded rain, or a precipitation hydrograph on a 2D area
            hyeto = h.get("Event Conditions/Unsteady/Boundary Conditions/Precipitation Hydrographs")
            self._rain_out = self._mesh is not None and (
                rain is not None or any(n.startswith("2D:") for n in (hyeto if hyeto is not None else [])))
            self._infiltration = self._mesh is not None and any(
                "Infiltration" in h[f"Geometry/2D Flow Areas/{a}"] for a in self._mesh.areas)
        if self._rain_depth is not None:
            self._rain_held = np.full(self._mesh.n_cells, np.nan)   # depth units per hour
            self._added_held = np.zeros(self._mesh.n_cells)          # m3 s-1, as given
            self._added_last = np.zeros(self._mesh.n_cells)          # depth units, as written, last window
        self._wq: WQ.WqWindows | None = None
        if "water_quality" in cfg:
            self._wq = self._wq_setup(cfg["water_quality"], base, src)
        self._t = 0.0
        self._restart: str | None = None
        self.windows: list[dict] = []
        # series set for the next update only (set_series): variable -> index -> (s from the update's start, values
        # in the units of the file the engine reads, as written)
        self._pending: dict[str, dict[int, tuple[np.ndarray, np.ndarray]]] = {}
        self._define()
        self._open = True

    def _wq_setup(self, c: dict, base: Path, src: Path) -> WQ.WqWindows:
        if self._mesh is not None:
            raise ValueError(
                f"{self.project}.p{self.plan} has 2D flow areas ({', '.join(self._mesh.areas)}): HEC-RAS 7.0.1's "
                "water quality is 1D, and on a plan with 2D areas its engine stops before it starts (its geometry "
                "tables count each 2D area as a storage area, the results don't: \"Number of storage areas in "
                "hydrodynamics file does not match\"), so water quality isn't run on one (docs/water-quality.md, "
                "\"Plans with 2D areas\")")
        bc = (base / c["bc"]).resolve() if "bc" in c else src / f"{self.project}.bc{self.plan}"
        self._wq_bc = bc
        if not bc.exists():
            raise FileNotFoundError(f"{bc}: water quality needs Ras.exe's .bc## for the plan (run the plan once "
                                    "with water quality in Windows HEC-RAS)")
        eng = WQ.WqEngine(c.get("exe", WQ.WqEngine.DEFAULT_EXE), c.get("runner", "auto"), c.get("vm", "Windows 11"),
                          c.get("share_host"), c.get("share_guest", r"\\psf\Home"))
        kin = (base / c["kinetics"]).resolve() if "kinetics" in c else None
        flags = {k: c.get(k, False) for k in ("keep_wq", "summary", "output_every_step")}
        for k, v in flags.items():
            if not isinstance(v, bool):
                raise ValueError(f"{k} must be true or false, not {v!r}")
        paths = c.get("pathways", [])
        if not isinstance(paths, list) or not all(isinstance(x, str) for x in paths):
            raise ValueError(f"pathways must be a list of pathway names, such as [\"q_net\"], not {paths!r}")
        cl = c.get("cell_length", "engine")
        if cl not in WQ.CELL_LENGTHS:
            raise ValueError(f"cell_length must be one of {', '.join(map(repr, WQ.CELL_LENGTHS))}, not {cl!r}")
        w = WQ.WqWindows(bc, self.project, self.plan, self.geom, self.run_dir / "wq", eng, c.get("step"), kin,
                         self.run_dir / "wq_results" if flags["keep_wq"] else None, paths, flags["summary"],
                         flags["output_every_step"], cl)
        if self._step % w.step:
            raise ValueError(f"time_step {self._step} s is not a whole number of water quality steps ({w.step} s)")
        if paths:       # checked now where the kinetics are at hand (each window sets them again)
            for f in (self._source, kin):
                if f is not None and f.exists():
                    have = WQ.pathway_names(f)
                    if have is not None:
                        missing = [x for x in paths if x not in have]
                        if missing:
                            raise ValueError(f"no pathway {missing} in the plan's selected kinetics; it has "
                                             f"{sorted(have)}")
                        break
        self._lat_of = self._wq_laterals(w)
        return w

    def _wq_laterals(self, w: WQ.WqWindows) -> dict[int, str]:
        """Each lateral flow boundary's flow series in the .bc##, by the boundary's index in the flow grid.

        HEC-RAS's water quality engine books as much water through a lateral as the hydraulics carried, as an inflow
        at the lateral's temperature or an outflow at the cell's by the sign of the .bc##'s own series
        (docs/water-quality.md), so a flow set on a lateral is written there too. Each series is checked against
        the .b##'s, converted (an SI .bc## holds m3 s-1; the .b## cfs): the two must give the same flow, or the
        water quality would carry other water than the hydraulics. Within 1%: Ras.exe 7.0.1 rounds some .b## values
        to three digits (0.00267 m3 s-1 as ``9.42E-02`` cfs, 0.1% low, in the Saline-Raisin study's plan), while a
        unit slip is a factor of 35.3 (or 3.28)."""
        out: dict[int, str] = {}
        offset = (w.template.start - self.start_datetime).total_seconds() / 3600
        series = {s.label: s for s in w.template.series()}
        for i, b in enumerate(self._bnd.get("flow", [])):
            label = WQ.lateral_label(b.b_header, w.layout) if b.b_header else None
            if label is None:
                continue
            for day, v in series[label].pairs(w.template.lines):
                hour = day * 24 + offset
                if 0 <= hour <= self._end / 3600 + 1e-9:
                    want = b.value_at(hour) * b.si
                    if not np.isclose(float(v), want, rtol=1e-2, atol=1e-6):
                        raise ValueError(f"{label!r} in the .bc## holds {v} m3 s-1 at day {day:g}, but the .b##'s "
                                         f"{b.b_header!r} gives {want:.7g} m3 s-1 there: the water quality engine "
                                         "would carry other water than the hydraulics")
            out[i] = label
        return out

    def _set_lateral(self, i: int, q: float) -> None:
        """A flow held on boundary ``i`` (m3 s-1, as the hydraulics take it) into the .bc##'s lateral series too."""
        b = self._bnd["flow"][i]
        label = self._lat_of.get(i)
        if label is None:
            if b.b_header and WQ._B_LATERAL.match(b.b_header.strip()):
                raise ValueError(f"{b.id}: a lateral inflow with no flow series in the .bc##: its water would reach "
                                 "HEC-RAS's hydraulics and not its water quality")
            return        # an upstream inflow: the water quality engine takes it from the hydraulics
        self._wq.held_lat[label] = [(0.0, float(q))]   # held over each following window, sign as given

    def _define(self) -> None:
        u = self.units
        g, v = self._grids, self._vars
        nan = lambda n: np.full(n, np.nan)  # noqa: E731
        if self._xs is not None:
            k, n = len(g), len(self._xs.ids)
            g.append(_Grid("points", self._xs.ids, self._xs.x, self._xs.y))
            v["channel_water_surface__elevation"] = _Var(k, "m", nan(n))
            v["channel_water_x-section__volume_flow_rate"] = _Var(k, "m3 s-1", nan(n))
            v["channel_water_flow__speed"] = _Var(k, "m s-1", nan(n))
            v["channel_water_x-section__time_integral_of_volume_flow_rate"] = _Var(k, "m3", np.zeros(n))
            v[_last("channel_water_x-section__time_integral_of_volume_flow_rate")] = _Var(k, "m3", np.zeros(n))
        if self._mesh is not None:
            me = self._mesh
            k = len(g)
            ids = [f"{a}/{i}" for a, n in zip(me.areas, me.cell_count) for i in range(n)]
            g.append(_Grid("unstructured", ids, me.node_x, me.node_y, me))
            v["model_grid_cell_water_surface__elevation"] = _Var(k, "m", nan(me.n_cells), "face")
            v["model_grid_cell_water__depth"] = _Var(k, "m", nan(me.n_cells), "face")
            v["model_grid_cell_land_surface__min_of_elevation"] = _Var(k, "m", me.cell_min_elevation.copy(), "face")
            v[CELL_AREA] = _Var(k, "m2", me.cell_area.copy(), "face")
            v["model_grid_cell_face_water_flow__normal_component_of_velocity"] = _Var(k, "m s-1", nan(me.n_faces),
                                                                                     "edge")
            k = len(g)
            g.append(_Grid("points", list(me.areas), me.area_x, me.area_y))
            v["flow-area_water__volume"] = _Var(k, "m3", nan(len(me.areas)))
        if self._sa is not None:
            k, n = len(g), len(self._sa.ids)
            g.append(_Grid("points", self._sa.ids, self._sa.x, self._sa.y))
            v["storage-area_water_surface__elevation"] = _Var(k, "m", nan(n))
            v["storage-area_water__volume"] = _Var(k, "m3", nan(n))
            v["storage-area_water~incoming~net__volume_flow_rate"] = _Var(k, "m3 s-1", nan(n))
        if self._st is not None:
            k, n = len(g), len(self._st.ids)
            g.append(_Grid("points", self._st.ids, self._st.x, self._st.y))
            v["structure_water__volume_flow_rate"] = _Var(k, "m3 s-1", nan(n))
            v["structure_headwater_surface__elevation"] = _Var(k, "m", nan(n))
            v["structure_tailwater_surface__elevation"] = _Var(k, "m", nan(n))
        self._ids: dict[str, list[str]] = {}
        for kind, items in self._bnd.items():
            name, units = _KINDS[kind]
            k, n = len(g), len(items)
            if kind == "gate":
                ids, bx, by = self._gate_points(items)
            else:
                ids = [b.id for b in items]
                with h5py.File(self._source, "r") as h:
                    bx, by = G.boundary_points(h, ids, self._xs, u.length, self._sa)
            self._ids[kind] = ids
            g.append(_Grid("points", ids, bx, by))
            v[name] = _Var(k, units, np.array([b.value_at(0.0) * b.si for b in items]))
            if kind == "flow":
                v["boundary_water__time_integral_of_volume_flow_rate"] = _Var(k, "m3", np.zeros(n))
                v[_last("boundary_water__time_integral_of_volume_flow_rate")] = _Var(k, "m3", np.zeros(n))
                if any(b.hdf_name in self._lines for b in items):
                    v[LINE_IN] = _Var(k, "m3", nan(n))
            if kind == "groundwater":
                v[GW_FLOW] = _Var(k, "m3 s-1", nan(n))
                v[GW_VOL] = _Var(k, "m3", np.zeros(n))
                v[_last(GW_VOL)] = _Var(k, "m3", np.zeros(n))
        if self._wq is not None:
            self._define_wq()
        if self._rain_out:
            k = self.get_var_grid("model_grid_cell_water_surface__elevation")
            n = self._mesh.n_cells
            if self._rain_depth is not None:
                v[INPUT_RAIN] = _Var(k, "m s-1", nan(n), "face")
                v[INPUT_ADDED] = _Var(k, "m3 s-1", np.zeros(n), "face")
                v[ADDED_VOL] = _Var(k, "m3", np.zeros(n), "face")
                v[_last(ADDED_VOL)] = _Var(k, "m3", np.zeros(n), "face")
            v[RAIN_DEPTH] = _Var(k, "m", np.zeros(n), "face")
            v[_last(RAIN_DEPTH)] = _Var(k, "m", np.zeros(n), "face")
            if self._infiltration:
                v[INFIL_DEPTH] = _Var(k, "m", np.zeros(n), "face")
                v[_last(INFIL_DEPTH)] = _Var(k, "m", np.zeros(n), "face")

    def _xs_point(self, river: str, reach: str, rs: str) -> tuple[float, float]:
        if self._xs is not None:
            for k, (r, c, st) in enumerate(zip(self._xs.river, self._xs.reach, self._xs.station)):
                if r == river and c == reach and st.strip() == rs:
                    return float(self._xs.x[k]), float(self._xs.y[k])
        return np.nan, np.nan

    def _define_wq(self) -> None:
        w, g, v = self._wq, self._grids, self._vars
        L = w.layout
        fx = [self._xs_point(*f) for f in L.face_loc]
        ids = [f"{L.face_loc[a - 1][0]}/{L.face_loc[a - 1][1]}/{L.face_loc[a - 1][2]} - {L.face_loc[b - 1][2]}"
               for a, b in L.cell_faces]
        cx = np.array([(fx[a - 1][0] + fx[b - 1][0]) / 2 for a, b in L.cell_faces])
        cy = np.array([(fx[a - 1][1] + fx[b - 1][1]) / 2 for a, b in L.cell_faces])
        k = len(g)
        g.append(_Grid("points", ids, cx, cy))
        if WQ.TEMPERATURE in w.names:
            v[WQ_TEMP] = _Var(k, "degC", w.state_start[:, w.names.index(WQ.TEMPERATURE)].copy())
        # the engine's own cell volume and surface area at the window's end, from its binary output
        v[WQ_VOL] = _Var(k, "m3", np.full(L.n_cells, np.nan))
        v[WQ_AREA] = _Var(k, "m2", np.full(L.n_cells, np.nan))
        # temperature boundaries: upstream ends and lateral inflows (a lateral at a temperature is a heat source)
        self._wq_bnd = [i for i, (c, _) in enumerate(L.boundaries) if c == WQ.TEMPERATURE]
        if self._wq_bnd:
            ids, bx, by = [], [], []
            for i in self._wq_bnd:
                loc = L.boundaries[i][1]
                river, reach, rs = next(((r, c, loc[len(r) + len(c) + 2:]) for r, c, _ in L.face_loc
                                         if loc.startswith(f"{r} {c} ")), ("", "", loc))
                ends = [p.strip() for p in rs.split(" - ")]
                pts = [self._xs_point(river, reach, e) for e in ends]
                ids.append(f"{river}/{reach}/{rs}" if river else loc)
                bx.append(np.mean([p[0] for p in pts]))
                by.append(np.mean([p[1] for p in pts]))
            k = len(g)
            g.append(_Grid("points", ids, np.array(bx), np.array(by)))
            v[WQ_BND_TEMP] = _Var(k, "degC", np.array(
                [w.value_at_start(f"{WQ.TEMPERATURE} at: {L.boundaries[i][1]}") for i in self._wq_bnd]))
        # met datasets, at the middle of the cells each one covers
        reg = w.template.lines.index("Cell Met Region Indicies")
        idx = []
        for l in w.template.lines[reg + 1:]:
            if l.startswith("Extra Commands"):
                break
            idx += [int(x) for x in l.split()]
        idx = np.array(idx[:L.n_cells])
        mx = np.array([np.nanmean(cx[idx == m + 1]) if np.any(idx == m + 1) else np.nan
                       for m in range(len(L.met_names))])
        my = np.array([np.nanmean(cy[idx == m + 1]) if np.any(idx == m + 1) else np.nan
                       for m in range(len(L.met_names))])
        k = len(g)
        g.append(_Grid("points", list(L.met_names), mx, my))
        series = WQ.met_series(w.template)
        for m, (name, units, f) in WQ.MET_INPUTS.items():
            v[name] = _Var(k, units, np.array(
                [float(sr[m].pairs(w.template.lines)[0][1]) * f for sr in series]))

    @property
    def _met_names(self) -> dict[str, tuple[str, float]]:
        return {n: (m, f) for m, (n, _, f) in WQ.MET_INPUTS.items()}

    def _set_wq(self, name: str, inds: np.ndarray, src: np.ndarray) -> None:
        if np.any(np.isinf(src)):
            raise ValueError(f"{name}: values must be finite (NaN for the plan's own series)")
        if name == WQ.MET_INPUTS["Humidity"][0] and np.any(src < 0):
            raise ValueError(f"{name}: vapour pressure in Pa must be at least 0 (NaN for the plan's own series)")
        w, var = self._wq, self._vars[name]
        if name == WQ_BND_TEMP:
            m, f = None, 1.0
        else:
            m, f = self._met_names[name]
        for i, x in zip(inds, src):
            label = (f"{WQ.TEMPERATURE} at: {w.layout.boundaries[self._wq_bnd[i]][1]}" if m is None else None)
            if np.isnan(x):
                held = np.nan
                own = (w.value_at_start(label) if m is None
                       else float(WQ.met_series(w.template)[i][m].pairs(w.template.lines)[0][1]))
                var.value[i] = own * f
            else:
                held = float(WQ.value12(x / f))           # what the .bc holds
                var.value[i] = held * f
            if m is None:
                w.held_bnd[self._wq_bnd[i]] = held
            else:
                w.held_met[(int(i), m)] = held

    def wq_series(self, window: int = -1, constituent: str = WQ.TEMPERATURE) -> tuple[np.ndarray, np.ndarray]:
        """A window's sub-daily water quality series at every cell: (times, values[time, cell]).

        Not a BMI variable: a BMI variable holds one value per grid element at the current time, so a series over
        the window is offered here, beside the variables. ``times`` are seconds since the plan's start, as
        ``get_current_time`` (``start_datetime + timedelta(seconds=t)`` for dates): every output time of the
        engine (the ``.bc``'s ``Output Interval``) after the window's start, up to and including its end, so
        windows joined end to end give one series without repeats. ``values`` are in the cells' order of
        ``channel_water__temperature``'s grid, in deg C for temperature (other constituents in the ``.bc``'s
        units), from the engine's single-precision output; rows are step averages, not states (the variable
        ``channel_water__temperature`` holds the state at the window's end).

        ``window`` indexes ``self.windows``: the last window by default; earlier ones need ``keep_wq = true``.
        """
        w, path = self._wq_window(window, "hdf")
        times, values = self._wq.series(w["start"], w["end"], constituent, path)
        return self._seconds(times), values

    def _wq_window(self, window: int, kind: str) -> tuple[dict, Path | None]:
        """A window and its kept file of ``kind`` (None: the run folder's, the last window's)."""
        self._check_open()
        if self._wq is None:
            raise ValueError("no water quality: add [water_quality] to the configuration")
        if not self.windows:
            raise ValueError("no window has run yet: call update() first")
        w = self.windows[window]
        if "wq_results" in w:
            return w, w["wq_results"].with_name(self._wq.kept_name(w["start"], kind))
        if w is self.windows[-1]:
            return w, None
        raise ValueError("only the last window's water quality output is kept: set keep_wq = true in "
                         "[water_quality] to read earlier windows")

    def _seconds(self, times: list[datetime]) -> np.ndarray:
        return np.array([(t - self.start_datetime).total_seconds() for t in times])

    def wq_hydraulics(self, window: int = -1) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """A window's hydraulics in the water quality engine, at every output time: (times, values).

        ``values`` holds ``volume`` (m3), ``surface_area`` (m2), ``flow`` (m3 s-1) and ``depth`` (m), each
        ``[time, cell]`` in the cells' order of ``channel_water__temperature``'s grid, from the engine's binary
        output (``.wq##``) in single precision. They are the engine's own: HEC-RAS 7.0.1's engine takes a cell's
        length as its upstream cross section's ZSTRT, not the reach length, so its volume and surface area differ
        from the geometry's, unless ``cell_length = "channel"`` (docs/water-quality.md, "Cell length"). ``times`` as in ``wq_series``: seconds since the plan's
        start, after the window's start up to and including its end. With ``output_every_step``, every step."""
        w, path = self._wq_window(window, "output")
        o = self._wq.outputs(w["start"], w["end"], path)
        return self._seconds(o.times()), WQ.hydraulics(o)

    def wq_pathways(self, window: int = -1) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """A window's kinetics pathways (``pathways`` in [water_quality]) at every output time: (times, values).

        ``values[name][time, cell]`` as the engine writes them. The energy budget's heat terms ``q_net``,
        ``q_solar0``, ``q_longwave_down``, ``q_longwave_up``, ``q_latent`` and ``q_sensible`` are in W m-2,
        positive into the water; ``q_net`` is the sum of the other five (docs/water-quality.md). Times as in
        ``wq_hydraulics``."""
        if not self._wq.pathways:
            raise ValueError("no pathways: name them in [water_quality] (pathways = [\"q_net\", ...])")
        w, path = self._wq_window(window, "output")
        o = self._wq.outputs(w["start"], w["end"], path)
        return self._seconds(o.times()), WQ.pathways(o, self._wq.pathways)

    def wq_summary(self, window: int = -1) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """A window's water continuity summary from the engine (``summary = true``), one row per computation
        step: (times, columns), columns in m3 (``wq.read_summary``): ``cells``, ``reach_in``, ``reach_out``,
        ``lateral_in``, ``lateral_out``, ``error``. Times as in ``wq_series``."""
        w, path = self._wq_window(window, "messages")
        times, cols = self._wq.summaries(w["start"], w["end"], path)
        return self._seconds(times), cols

    def _read_wq(self, state: np.ndarray, end: datetime) -> None:
        if WQ_TEMP in self._vars:
            self._vars[WQ_TEMP].value[:] = state[:, self._wq.names.index(WQ.TEMPERATURE)]
        vol, area = self._vars[WQ_VOL].value, self._vars[WQ_AREA].value
        vol[:], area[:] = np.nan, np.nan
        try:
            o = WQ.read_output(self._wq.binary, self._wq.layout) if self._wq.binary.exists() else None
        except NotImplementedError:      # storage areas in the output: not read yet; volume and area stay NaN
            o = None
        if o is not None:
            at = np.flatnonzero(np.abs(o.days * 86400 - (end - o.start).total_seconds()) < 0.5)
            if at.size:     # no row at the window's end (an output interval that misses it): NaN
                h = WQ.hydraulics(o)
                vol[:], area[:] = h["volume"][at[0]], h["surface_area"][at[0]]

    def _gate_points(self, items: list[Boundary]):
        """A gate is named and placed by its structure: 'Inline Structures/Bald Eagle Loc Hav 81500/Gate #1'."""
        ids, x, y = [], [], []
        for b in items:
            group, gate = b.b_header[len("Gate:"):].rsplit(" / ", 1)
            k = None
            if self._st is not None:
                k = next((i for i, sid in enumerate(self._st.ids) if _squash(sid.split("/", 1)[1]) == _squash(group)),
                         None)
            ids.append(f"{self._st.ids[k]}/{gate}" if k is not None else f"{group.strip()}/{gate}")
            x.append(self._st.x[k] if k is not None else np.nan)
            y.append(self._st.y[k] if k is not None else np.nan)
        return ids, np.array(x, dtype=float), np.array(y, dtype=float)

    # ------------------------------------------------------------------- time
    def update(self) -> None:
        self.update_until(min(self._t + self._step, self._end))

    def update_until(self, time: float) -> None:
        self._check_open()
        time = float(time)
        if time <= self._t + 1e-6:
            raise ValueError(f"update_until({time}): the model is already at {self._t} s")
        if time > self._end + 1e-6:
            raise ValueError(f"update_until({time}): past the plan's end, {self._end} s")
        if abs(time / 3600 - round(time / 3600)) > 1e-9:
            raise ValueError(f"update_until({time}): windows run whole hours from the plan's start")
        if abs(time / self._output_interval - round(time / self._output_interval)) > 1e-9:
            raise ValueError(f"update_until({time}): not on the plan's output interval ({self._output_interval} s)")
        self._run_window(self._t, time)

    def _run_window(self, t0: float, t1: float) -> None:
        start = self.start_datetime + timedelta(seconds=t0)
        end = self.start_datetime + timedelta(seconds=t1)
        cb, ch = {}, {}
        for kind, items in self._bnd.items():
            for b, q in zip(items, self._held[kind]):
                if np.isnan(q):
                    continue
                # held in the units the engine reads it from (the .b##'s, or the plan HDF's for a 2D line); the
                # other copy kept in step in its own units
                if b.b_header:
                    cb[b.b_header] = q
                if b.hdf_name:
                    ch[b.hdf_name] = q * b.si / b.hdf_si if b.b_header else q
        rain = {}
        if self._rain_depth is not None and not np.all(np.isnan(self._rain_held)):
            off = 0
            for a, n in zip(self._mesh.areas, self._mesh.cell_count):
                if a in self._rain_areas:
                    rain[a] = self._rain_held[off: off + n]
                off += n
        for name, by in self._pending.items():
            for i, (ts, _) in by.items():
                if abs(ts[-1] - (t1 - t0)) > 1e-6:
                    raise ValueError(f"set_series({name}, {self.object_ids(self.get_var_grid(name))[i]!r}): the series "
                                     f"runs {ts[-1]:g} s, the update {t1 - t0:g} s: a series covers the next update, "
                                     "from now to its end")
        if self._wq is not None and (t1 - t0) % self._wq.step:
            raise ValueError(f"update_until: window {t1 - t0} s isn't a whole number of water quality steps "
                             f"({self._wq.step} s)")
        sb, sh, lat = {}, {}, {}
        for i, (ts, vs) in self._pending.get(INPUT_FLOW, {}).items():
            b = self._bnd["flow"][i]
            if b.b_header:
                sb[b.b_header] = [(float(x) / 3600, float(v)) for x, v in zip(ts, vs)]
            if b.hdf_name:
                f = b.si / b.hdf_si if b.b_header else 1.0
                sh[b.hdf_name] = [(float(x) / 86400, float(v) * f) for x, v in zip(ts, vs)]
            if self._wq is not None and i in self._lat_of:
                lat[self._lat_of[i]] = [(float(x) / 86400, float(v) * b.si) for x, v in zip(ts, vs)]
        temp = {self._wq_bnd[i]: [(float(x) / 86400, float(v)) for x, v in zip(ts, vs)]
                for i, (ts, vs) in self._pending.get(WQ_BND_TEMP, {}).items()}
        added = {}
        if self._rain_depth is not None and np.any(self._added_held > 0):
            area = self._mesh.cell_area
            off = 0
            for a, n in zip(self._mesh.areas, self._mesh.cell_count):
                q = self._added_held[off: off + n]
                if np.any(q > 0):
                    added[a] = q / area[off: off + n] * 3600 / self._rain_depth   # depth units per hour
                off += n
        w = Window(start, end, self.start_datetime, write_restart=True, restart_file=self._restart,
                   constant_b=cb, constant_hdf=ch, series_b=sb, series_hdf=sh, rain=rain, added=added)
        b_text = patch_b(self._b_text, w).replace("\r\n", "\n")
        self._bfile.write_text(b_text)
        shutil.copy2(self._source, self._tmp)
        patch_hdf(self._tmp, w, source=self._source)
        if self._rain_depth is not None:
            self._added_last = np.zeros(self._mesh.n_cells)
            off = 0
            for a, n in zip(self._mesh.areas, self._mesh.cell_count):
                if a in w.added_out:
                    self._added_last[off: off + n] = w.added_out[a]
                off += n
        written = self._written_flows(b_text)
        self._check_series(sb, sh, written)
        seconds = self.engine.run(self.run_dir, self.project, self.plan, self.geom)
        self._check_lines(t0, t1, written)
        self._read(t0, t1, end, written)
        window_wq = None
        if self._wq is not None:
            t = time.time()
            self._read_wq(self._wq.run(start, end, self._tmp, self.run_dir / f"{self.project}.c{self.geom}",
                                       series_lat=lat, series_bnd=temp), end)
            window_wq = round(time.time() - t, 3)
        self._restart = rst_name(self.project, self.plan, end)
        window = {"start": start, "end": end, "seconds": round(seconds, 3), "series": {INPUT_FLOW: written}}
        if self._wq is not None and self._wq_bnd:
            window["series"][WQ_BND_TEMP] = self._written_temperatures(t0, t1)
        self._pending = {}
        if window_wq is not None:
            window["wq_seconds"] = window_wq
            if self._wq.keep is not None:
                window["wq_results"] = self._wq.keep / self._wq.kept_name(start)
        if self._keep_results:
            kept = self.run_dir / "results" / f"{self.project}.p{self.plan}.{start:%Y%m%dT%H%M}.hdf"
            kept.parent.mkdir(exist_ok=True)
            shutil.copy2(self._tmp, kept)
            window["results"] = kept
        self.windows.append(window)
        self._t = t1

    def _check_lines(self, t0: float, t1: float, written: list[tuple[np.ndarray, np.ndarray]]) -> None:
        """Refuse the window (``DryLineError``, nothing advanced) if an internal 2D line's flow was negative in it and
        one of its cells was dry at any computation step (its minimum water surface, from HEC-RAS's summary output,
        no more than ``DRY_DEPTH`` above the cell's lowest point)."""
        if not self._lines:
            return
        items = self._bnd.get("flow", [])
        taking = [i for i, b in enumerate(items) if b.hdf_name in self._lines and np.any(written[i][1] < 0)]
        if not taking:
            return
        me = self._mesh
        with h5py.File(self._tmp, "r") as h:
            low = np.concatenate([h[f"{SUMMARY}/2D Flow Areas/{a}/Minimum Water Surface"][0, :n].astype(np.float64)
                                  for a, n in zip(me.areas, me.cell_count)]) * self.units.length
        dry, said = {}, []
        for i in taking:
            line = self._lines[items[i].hdf_name]
            depth = low[line.cells] - me.cell_min_elevation[line.cells]
            bad = depth <= DRY_DEPTH
            if bad.any():
                dry[i] = line.cells[bad].tolist()
                said.append(f"{items[i].id}: cell(s) {dry[i]} (share {line.shares[bad].sum():.0%} of its flow)")
        if dry:
            raise DryLineError(
                f"window {t0:g}-{t1:g} s refused, nothing advanced: an internal 2D line took water and a cell it lies "
                f"on went dry, so HEC-RAS booked water the cell didn't have ({'; '.join(said)}). Set a smaller flow, "
                "or put the line on cells that stay wet, and update again", dry)

    def internal_line(self, ind: int) -> G.InternalLine | None:
        """The cells (indexes into the 2D mesh) an internal 2D line lies on and each one's share of its flow, for a
        flow boundary (an index into ``boundary_water__volume_flow_rate``'s grid); None if it isn't one."""
        b = self._bnd.get("flow", [])[ind]
        return self._lines.get(b.hdf_name) if b.hdf_name else None

    def _written_flows(self, b_text: str) -> list[tuple[np.ndarray, np.ndarray]]:
        """Each flow boundary's series in the window's files as written: (hours from the window's start, values in
        the units the engine reads), from the .b## or, for a 2D line, the plan HDF, whose single-precision days are
        taken to the second, as HEC-RAS reads them (``plan.window_days``)."""
        bs = b_series(b_text)
        out = []
        for b in self._bnd.get("flow", []):
            pts = bs[b.b_header] if b.b_header else [(round(d * 86400) / 3600, q)
                                                     for d, q in hdf_pairs(self._tmp, b.hdf_name)]
            out.append((np.array([h for h, _ in pts]), np.array([q for _, q in pts])))
        return out

    def _check_series(self, sb: dict, sh: dict, written: list[tuple[np.ndarray, np.ndarray]]) -> None:
        """Each series set reads back from the window's files as set: the .b##'s hours to its eight characters and
        its values as set; a 2D line's series, and a 1D boundary's plan-HDF copy, to single precision."""
        for i in self._pending.get(INPUT_FLOW, {}):
            b = self._bnd["flow"][i]
            hs, ms = written[i]
            if b.b_header:
                want = sb[b.b_header]
                ok = len(hs) == len(want) and all(h == float(fmt8(x)) and m == q
                                                  for h, m, (x, q) in zip(hs, ms, want))
            else:
                want = sh[b.hdf_name]
                ok = len(hs) == len(want) and all(abs(h - x * 24) < 0.5 / 3600 and m == float(np.float32(q))
                                                  for h, m, (x, q) in zip(hs, ms, want))
            if b.hdf_name and b.b_header:
                got, want = hdf_pairs(self._tmp, b.hdf_name), sh[b.hdf_name]
                ok = ok and len(got) == len(want) and all(abs(d - x) < 0.5 / 86400 and q == float(np.float32(m))
                                                          for (d, q), (x, m) in zip(got, want))
            if not ok:
                raise RuntimeError(f"{b.id}: the series set doesn't read back from the window's files as set")

    def _written_temperatures(self, t0: float, t1: float) -> list[tuple[np.ndarray, np.ndarray]]:
        """Each temperature boundary's series in the window's .bc## as written, cut to the window: (days from the
        window's start, deg C), the window's ends interpolated where no point falls on them."""
        found = {x.label: x for x in self._wq.bc.series()}
        out = []
        for k in self._wq_bnd:
            c, loc = self._wq.layout.boundaries[k]
            pts = [(d, float(v)) for d, v in found[f"{c} at: {loc}"].pairs(self._wq.bc.lines)]
            cut = window_pairs(pts, 0.0, (t1 - t0) / 86400)
            out.append((np.array([d for d, _, _ in cut]), np.array([v for _, v, _ in cut])))
        return out

    def _read(self, t0: float, t1: float, end: datetime,
              written: list[tuple[np.ndarray, np.ndarray]] | None = None) -> None:
        u, v = self.units, self._vars
        with h5py.File(self._tmp, "r") as h:
            summary = h.get("Results/Unsteady/Summary")
            sol = _attr(summary.attrs, "Solution") if summary is not None and "Solution" in summary.attrs else ""
            if "Finished Successfully" not in sol:
                raise RuntimeError(f"HEC-RAS window {t0}-{t1} s did not finish: {sol or 'no summary'}; "
                                   f"see {self.run_dir}/compute_{self.plan}.log")
            ts = h[TS]
            last = ts["Time Date Stamp"][-1].decode().strip()
            if datetime.strptime(last, "%d%b%Y %H:%M:%S") != end:
                raise RuntimeError(f"HEC-RAS window ended at {last}, not {end:%d%b%Y %H:%M:%S}")
            if self._xs is not None:
                v["channel_water_surface__elevation"].value[:] = ts["Cross Sections/Water Surface"][-1] * u.length
                v["channel_water_x-section__volume_flow_rate"].value[:] = ts["Cross Sections/Flow"][-1] * u.flow
                v["channel_water_flow__speed"].value[:] = ts["Cross Sections/Velocity Channel"][-1] * u.length
                vol = ts["Cross Sections/Flow Volume Cumulative"][-1].astype(np.float64) * u.volume
                v[_last("channel_water_x-section__time_integral_of_volume_flow_rate")].value[:] = vol
                v["channel_water_x-section__time_integral_of_volume_flow_rate"].value[:] += vol
            if self._mesh is not None:
                me = self._mesh
                ws, fv, av = [], [], []
                for a, n in zip(me.areas, me.cell_count):
                    ga = ts[f"2D Flow Areas/{a}"]
                    ws.append(ga["Water Surface"][-1, :n].astype(np.float64))
                    fv.append(ga["Face Velocity"][-1].astype(np.float64))
                    av.append(float(ga["Computations/Volume"][-1, 0]))
                ws = np.concatenate(ws) * u.length
                v["model_grid_cell_water_surface__elevation"].value[:] = ws
                v["model_grid_cell_water__depth"].value[:] = np.maximum(ws - me.cell_min_elevation, 0.0)
                fvel = np.concatenate(fv) * u.length
                v["model_grid_cell_face_water_flow__normal_component_of_velocity"].value[:] = fvel
                v["flow-area_water__volume"].value[:] = np.array(av) * u.storage
            if self._sa is not None:
                for i, name in enumerate(self._sa.ids):
                    sv = ts.get(f"Storage Areas/{name}/Storage Area Variables")
                    if sv is None:
                        continue
                    col = _columns(sv)
                    row = sv[-1].astype(np.float64)
                    v["storage-area_water_surface__elevation"].value[i] = row[col["Stage"]] * u.length
                    v["storage-area_water__volume"].value[i] = row[col["Volume"]] * u.storage
                    v["storage-area_water~incoming~net__volume_flow_rate"].value[i] = row[col["Net Inflow"]] * u.flow
            if self._st is not None:
                for i, cand in enumerate(self._st.groups):
                    grp = next((ts[c] for c in cand.split("|") if c in ts), None)
                    sv = None if grp is None else grp.get("Structure Variables", grp.get("Bridge Variables"))
                    if sv is None:
                        continue
                    col = _columns(sv)
                    row = sv[-1].astype(np.float64)
                    q = col.get("Total Flow", col.get("Flow"))
                    if q is not None:
                        v["structure_water__volume_flow_rate"].value[i] = row[q] * u.flow
                    if "Stage HW" in col:
                        v["structure_headwater_surface__elevation"].value[i] = row[col["Stage HW"]] * u.length
                    if "Stage TW" in col:
                        v["structure_tailwater_surface__elevation"].value[i] = row[col["Stage TW"]] * u.length
            if "groundwater" in self._bnd:
                self._read_groundwater(ts)
            if LINE_IN in v:
                self._read_line_inflow(ts)
            if self._rain_out:
                self._read_rain(ts, t1 - t0)
        h0, h1 = t0 / 3600, t1 / 3600
        series = self._pending.get(INPUT_FLOW, {})
        for kind, items in self._bnd.items():
            held = self._held[kind]
            v[_KINDS[kind][0]].value[:] = [(q if not np.isnan(q) else b.value_at(h1)) * b.si
                                           for b, q in zip(items, held)]
            if kind == "flow":
                vol = np.array([(q * (h1 - h0) if not np.isnan(q) else b.volume(h0, h1)) * 3600 * b.si
                                for b, q in zip(items, held)])
                for i in series:      # a series: its points as written, the value at the end and their trapezoid
                    hs, ms = written[i]
                    v[INPUT_FLOW].value[i] = ms[-1] * items[i].si
                    vol[i] = float(np.sum((ms[1:] + ms[:-1]) / 2 * np.diff(hs))) * 3600 * items[i].si
                v[_last("boundary_water__time_integral_of_volume_flow_rate")].value[:] = vol
                v["boundary_water__time_integral_of_volume_flow_rate"].value[:] += vol

    def _read_line_inflow(self, ts: h5py.Group) -> None:
        """Each internal line's inflow over the window (m3): the water its cells took from the area's other cells, the
        trapezoid of the inflow through each of their faces at each output time (the stretch's flow where the line
        lies, for a coupled model's limit on a withdrawal there)."""
        out = self._vars[LINE_IN].value
        secs = ts["Time"][()].astype(np.float64) * 86400
        for i, b in enumerate(self._bnd["flow"]):
            line = self._lines.get(b.hdf_name)
            if line is None:
                continue
            ds = ts.get(f"2D Flow Areas/{line.area}/Face Flow")
            if ds is None:
                raise RuntimeError(f"{b.id}: the plan writes no 2D face flow, from which a line's inflow is read: turn "
                                   "on Face Flow in the plan's 2D output (HDF5 Write Parameters) and stage it again")
            ff = ds[:, line.faces].astype(np.float64) * self.units.flow
            q = np.clip(ff * line.signs, 0.0, None).sum(axis=1)
            out[i] = float(np.sum((q[1:] + q[:-1]) / 2 * np.diff(secs)))

    def _read_groundwater(self, ts: h5py.Group) -> None:
        """Each interflow's flow at the window's end, and its water over the window: HEC-RAS keeps no cumulative
        volume here, so it is the trapezoid of the flow at each output time."""
        v, u = self._vars, self.units
        grp = ts.get("Groundwater Interflow")
        names = {_squash(n): n for n in (grp if grp is not None else [])}
        days = ts["Time"][()].astype(np.float64)
        for i, bid in enumerate(self._ids["groundwater"]):
            label = bid[3:] if bid.startswith("SA:") else bid.replace("River:", "").replace("Reach:", "").replace(
                "RS:", "")
            n = names.get(_squash(label))
            if n is None:
                continue
            sv = grp[n]["Structure Variables"]
            q = sv[:, _columns(sv).get("Flow", 0)].astype(np.float64) * u.flow
            vol = float(np.sum((q[1:] + q[:-1]) / 2 * np.diff(days) * 86400))
            v[GW_FLOW].value[i] = q[-1]
            v[_last(GW_VOL)].value[i] = vol
            v[GW_VOL].value[i] += vol

    def _read_rain(self, ts: h5py.Group, seconds: float) -> None:
        """Each cell's rain (and infiltration) over the window, from HEC-RAS's cumulative depths. HEC-RAS's
        precipitation includes the water added to a cell (written into the gridded rain); the precipitation totals
        are rain alone, and the added water has its own totals."""
        v = self._vars
        rain, infil = [], []
        for a, n in zip(self._mesh.areas, self._mesh.cell_count):
            ga = ts[f"2D Flow Areas/{a}"]
            for name, out in (("Cell Cumulative Precipitation Depth", rain),
                              ("Cell Cumulative Infiltration Depth", infil)):
                ds = ga.get(name)
                if ds is None:
                    out.append(np.zeros(n))
                    continue
                d = ds[-1, :n].astype(np.float64) - ds[0, :n].astype(np.float64)
                unit = _DEPTH.get(_attr(ds.attrs, "Units").lower(), self._rain_depth)
                if unit is None:
                    raise ValueError(f"{name} in {a}: unknown units {_attr(ds.attrs, 'Units')!r}")
                out.append(d * unit)
        rain = np.concatenate(rain)                              # HEC-RAS's precipitation: rain and added water
        if INPUT_RAIN in v:
            added = self._added_last * self._rain_depth          # m, as written; in HEC-RAS's precipitation too
            rain = rain - added
            v[_last(ADDED_VOL)].value[:] = added * self._mesh.cell_area
            v[ADDED_VOL].value[:] += added * self._mesh.cell_area
            held = self._rain_held * self._rain_depth / 3600
            v[INPUT_RAIN].value[:] = np.where(np.isnan(held), rain / seconds, held)
        v[_last(RAIN_DEPTH)].value[:] = rain
        v[RAIN_DEPTH].value[:] += rain
        if INFIL_DEPTH in v:
            infil = np.concatenate(infil)
            v[_last(INFIL_DEPTH)].value[:] = infil
            v[INFIL_DEPTH].value[:] += infil

    def get_current_time(self) -> float:
        return self._t

    def get_start_time(self) -> float:
        return 0.0

    def get_end_time(self) -> float:
        return self._end

    def get_time_step(self) -> float:
        return self._step

    def get_time_units(self) -> str:
        return "s"

    # ------------------------------------------------------------ saved runs
    def _identity_v1(self) -> dict:
        """A format-1 saved run's identity (hecras-bmi 0.9.x): every file byte for byte, the end included."""
        files = {"plan": self._plan_hdf, "b": self._src / f"{self.project}.b{self.plan}",
                 "x": self._src / f"{self.project}.x{self.geom}", "c": self._src / f"{self.project}.c{self.geom}",
                 "engine": self.engine.path / "RasUnsteady"}
        if self._wq is not None:
            files["bc"] = self._wq_bc
            if self._wq.kinetics is not None:
                files["kinetics"] = self._wq.kinetics
        return {"files": {k: _sha256(p) for k, p in files.items() if p.is_file()}, "settings": self._settings(),
                "variables": {n: [v.grid, v.units, int(v.value.size)] for n, v in self._vars.items()},
                "grids": [g.ids for g in self._grids]}

    def _settings(self) -> dict:
        settings: dict = {"start": self.start_datetime.isoformat(), "end": self._end, "time_step": self._step,
                          "threads": self.engine.threads, "water_quality": None}
        if self._wq is not None:
            w = self._wq
            settings["water_quality"] = {"step": w.step, "cell_length": w.cell_length, "pathways": w.pathways,
                                         "summary": w.summary, "output_every_step": w.every_step,
                                         "exe": w.engine.exe}
        return settings

    def _identity(self) -> tuple[dict, dict[str, tuple[np.ndarray, np.ndarray]]]:
        """What a saved run must match to be loaded, and the model's boundary series.

        The geometry (``.x##``, ``.c##``), HEC's engine and the water quality kinetics by their files' SHA-256, as
        given (before the wrapper copies or edits any); the plan HDF, ``.b##`` and ``.bc##`` by content: a
        fingerprint of everything in each but the plan's end, its boundary series and what Ras.exe writes at every
        run (``state.py``), and the series themselves (``"<file>:<name>"``: times in seconds from the plan's start,
        values as the files hold them); the settings that change a result (the end among them); the variables and
        their grids."""
        files = {"x": self._src / f"{self.project}.x{self.geom}", "c": self._src / f"{self.project}.c{self.geom}",
                 "engine": self.engine.path / "RasUnsteady"}
        contents, series = {}, {}
        contents["plan"], s = ST.plan_contents(self._plan_hdf)
        series.update({f"plan:{k}": v for k, v in s.items()})
        contents["b"], s = ST.b_contents(self._src / f"{self.project}.b{self.plan}")
        series.update({f"b:{k}": v for k, v in s.items()})
        if self._wq is not None:
            contents["bc"], s = ST.bc_contents(self._wq_bc, self.start_datetime)
            series.update({f"bc:{k}": v for k, v in s.items()})
            if self._wq.kinetics is not None:
                files["kinetics"] = self._wq.kinetics
        return ({"files": {k: _sha256(p) for k, p in files.items() if p.is_file()}, "contents": contents,
                 "series": sorted(series), "settings": self._settings(),
                 "variables": {n: [v.grid, v.units, int(v.value.size)] for n, v in self._vars.items()},
                 "grids": [g.ids for g in self._grids]}, series)

    def save_state(self, folder: str | os.PathLike) -> Path:
        """Save the run where it stands, so ``load_state`` in a new process continues it as this one would go on:
        every later update's values, files and series bit for bit (docs/restart-tests.md, "Saved runs").

        The folder gets ``manifest.json`` (the model's identity: the geometry's, engine's and kinetics' SHA-256, the
        plan HDF's, ``.b##``'s and ``.bc##``'s fingerprints, the settings and the variables; the time, the windows so far, the held inputs, and the water quality's held inputs and
        steps), ``values.npz`` (the plan's boundary series up to its end; every variable's values as they stand, running totals among them; the held values;
        series set for the next update; each window's series; the water quality state, float64 as the engine's
        restart holds it, and the last hydraulic row carried into the next window), the hydraulic restart file
        HEC-RAS wrote at the last update's end (``hydraulics/``), and with water quality the last window's output
        files (``wq/``), so ``wq_series`` and the rest read the last window after a load. A folder save_state
        wrote before is replaced; any other folder must be empty or not exist. Returns the folder."""
        self._check_open()
        folder = Path(folder).resolve()
        if folder.exists():
            if any(folder.iterdir()) and not (folder / STATE_MANIFEST).is_file():
                raise FileExistsError(f"save_state: {folder} isn't empty and isn't a saved state")
            shutil.rmtree(folder)
        folder.mkdir(parents=True)
        arrays: dict[str, np.ndarray] = {f"var.{k}": v.value for k, v in self._vars.items()}
        arrays.update({f"held.{k}": v for k, v in self._held.items()})
        if self._rain_depth is not None:
            arrays["rain_held"] = self._rain_held
            arrays["added_held"] = self._added_held
            arrays["added_last"] = self._added_last
        pending = []
        for name, by in self._pending.items():
            for i, (ts, vs) in by.items():
                arrays[f"pending.{len(pending)}.times"], arrays[f"pending.{len(pending)}.values"] = ts, vs
                pending.append([name, int(i)])
        windows = []
        for k, w in enumerate(self.windows):
            series = {name: len(pts) for name, pts in w.get("series", {}).items()}
            for name, pts in w.get("series", {}).items():
                for i, (t, v) in enumerate(pts):
                    arrays[f"window.{k}.{name}.{i}.times"], arrays[f"window.{k}.{name}.{i}.values"] = t, v
            windows.append({**{x: (str(y) if isinstance(y, Path) else y) for x, y in w.items() if x != "series"},
                            "start": w["start"].isoformat(), "end": w["end"].isoformat(), "series": series})
        if self._restart is not None:
            (folder / "hydraulics").mkdir()
            shutil.copy2(self.run_dir / self._restart, folder / "hydraulics" / self._restart)
        wq = None
        if self._wq is not None:
            w = self._wq
            if w.state is not None:
                arrays["wq.state"] = w.state
            arrays["wq.held_bnd"] = w.held_bnd
            last = sorted(w._last_row)
            for j, key in enumerate(last):
                arrays[f"wq.last_row.{j}"] = w._last_row[key]
            files = [p.name for p in (w.output, w.binary, w.messages) if self.windows and p.is_file()]
            if files:
                (folder / "wq").mkdir()
                for name in files:
                    shutil.copy2(w.folder / name, folder / "wq" / name)
            wq = {"held_met": [[k, m, v] for (k, m), v in w.held_met.items()],
                  "held_lat": {label: [[d, q] for d, q in pts] for label, pts in w.held_lat.items()},
                  "steps": [list(s) for s in w.steps], "last_row": last, "files": files,
                  "state": w.state is not None}
        model, series = self._identity()
        for j, (t, v) in enumerate(ST.over(series, self._end)[k] for k in model["series"]):
            arrays[f"plan_series.{j}.times"], arrays[f"plan_series.{j}.values"] = t, v
        manifest = {"format": STATE_FORMAT, "hecras_bmi": _version(), "model": model,
                    "time": self._t, "restart": self._restart, "windows": windows, "pending": pending,
                    "water_quality": wq}
        np.savez(folder / STATE_VALUES, **arrays)
        (folder / STATE_MANIFEST).write_text(json.dumps(manifest, indent=1) + "\n")
        return folder

    def load_state(self, folder: str | os.PathLike) -> None:
        """Continue a run that ``save_state`` saved, in this freshly initialized model: after ``initialize``, before
        the first update. The model must be the one saved: the same plan, ``.b##``, geometry and (with water
        quality) ``.bc##`` and kinetics; the same HEC-RAS engine; the same settings (start, ``time_step``,
        ``threads``, and the water quality's step, ``cell_length``, pathways, summary, output and engine); and the
        same variables and grids. The plan may end later than the saved run's did (staged again by Ras.exe with only
        its end changed): its plan HDF, ``.b##`` and ``.bc##`` may then differ in their end, in their boundary series
        after the saved plan's end, and in what Ras.exe writes at every run (when, and the folder); over the saved
        plan's span every series must be the saved one, point for point. Anything else is refused, naming what
        differs (docs/restart-tests.md, "Saved runs"). A state saved by hecras-bmi 0.9.x (format 1) needs every
        file byte for byte, the end included."""
        self._check_open()
        if self.windows or self._t:
            raise RuntimeError("load_state: after initialize, before the first update")
        folder = Path(folder).resolve()
        mf = folder / STATE_MANIFEST
        if not mf.is_file():
            raise FileNotFoundError(f"load_state: no {STATE_MANIFEST} in {folder}")
        man = json.loads(mf.read_text())
        if man.get("format") not in (1, STATE_FORMAT):
            raise ValueError(f"load_state: saved state format {man.get('format')}, this hecras-bmi reads 1 and "
                             f"{STATE_FORMAT}")
        if man["format"] == 1:
            here, series = self._identity_v1(), {}
        else:
            here, series = self._identity()
        saved = man["model"]
        diff = [f"the {k} file differs from the one saved with" if k in saved["files"] and k in here["files"]
                else f"the {k} file is {'here only' if k in here['files'] else 'missing here'}"
                for k in dict.fromkeys([*here["files"], *saved["files"]])
                if saved["files"].get(k) != here["files"].get(k)]
        names = {"plan": "plan HDF", "b": f".b{self.plan}", "bc": f".bc{self.plan}"}
        for k in dict.fromkeys([*here.get("contents", {}), *saved.get("contents", {})]):
            if saved["contents"].get(k) != here["contents"].get(k):
                diff.append(f"the {names[k]} differs from the one saved with in more than its end and its boundary "
                            f"series" if k in saved["contents"] and k in here["contents"]
                            else f"the {names[k]} is {'here only' if k in here['contents'] else 'missing here'}")
        a, b = saved["settings"], here["settings"]
        if man["format"] > 1 and b["end"] < a["end"] - 1e-6:
            diff.append(f"the plan ends at {b['end']:g} s, before the saved plan's end, {a['end']:g} s (a later end "
                        "is allowed, not an earlier one)")
        for k in dict.fromkeys([*b, *a]):
            if k == "end" and man["format"] > 1:
                continue
            if a.get(k) != b.get(k):
                if isinstance(a.get(k), dict) and isinstance(b.get(k), dict):
                    diff += [f"water_quality {j} {a[k].get(j)!r} saved, {b[k].get(j)!r} here"
                             for j in sorted(set(a[k]) | set(b[k])) if a[k].get(j) != b[k].get(j)]
                else:
                    diff.append(f"{k} {a.get(k)!r} saved, {b.get(k)!r} here")
        if saved["variables"] != here["variables"] or saved["grids"] != here["grids"]:
            diff.append("the variables or their grids differ")
        if man["format"] > 1 and not diff:
            if saved["series"] != here["series"]:
                gone, new = sorted(set(saved["series"]) - set(here["series"])), sorted(set(here["series"]) - set(saved["series"]))
                diff.append(f"the boundary series differ: {gone[:3]} saved only, {new[:3]} here only")
            else:
                with np.load(folder / STATE_VALUES) as z:
                    for j, k in enumerate(saved["series"]):
                        why = ST.same_over((z[f"plan_series.{j}.times"], z[f"plan_series.{j}.values"]), series[k],
                                           a["end"])
                        if why:
                            diff.append(f"the boundary series {k} differs over the saved plan's span, {why}")
        if diff:
            raise ValueError("load_state: not the model the state was saved from: " + "; ".join(diff))
        if man["restart"] is not None:
            shutil.copy2(folder / "hydraulics" / man["restart"], self.run_dir / man["restart"])
        with np.load(folder / STATE_VALUES) as z:
            for k, v in self._vars.items():
                v.value[...] = z[f"var.{k}"]  # in place: pointers from get_value_ptr stay good
            for k in self._held:
                self._held[k][...] = z[f"held.{k}"]
            if self._rain_depth is not None:
                self._rain_held[...] = z["rain_held"]
                self._added_held[...] = z["added_held"]
                self._added_last[...] = z["added_last"]
            pending: dict[str, dict[int, tuple[np.ndarray, np.ndarray]]] = {}
            for j, (name, i) in enumerate(man["pending"]):
                pending.setdefault(name, {})[int(i)] = (z[f"pending.{j}.times"].copy(), z[f"pending.{j}.values"].copy())
            windows = []
            for k, w in enumerate(man["windows"]):
                series = {name: [(z[f"window.{k}.{name}.{i}.times"].copy(), z[f"window.{k}.{name}.{i}.values"].copy())
                                 for i in range(n)] for name, n in w["series"].items()}
                windows.append({**w, "start": datetime.fromisoformat(w["start"]),
                                "end": datetime.fromisoformat(w["end"]), "series": series,
                                **{x: Path(w[x]) for x in ("results", "wq_results") if x in w}})
            wq = man["water_quality"]
            if self._wq is not None:
                q = self._wq
                q.state = z["wq.state"].copy() if wq["state"] else None
                q.held_bnd[...] = z["wq.held_bnd"]
                q.held_met = {(int(k), m): float(v) for k, m, v in wq["held_met"]}
                q.held_lat = {label: [(float(d), float(v)) for d, v in pts] for label, pts in wq["held_lat"].items()}
                q.steps = [tuple(s) for s in wq["steps"]]
                q._last_row = {key: z[f"wq.last_row.{j}"].copy() for j, key in enumerate(wq["last_row"])}
                if wq["files"]:
                    q.folder.mkdir(parents=True, exist_ok=True)
                    for name in wq["files"]:
                        shutil.copy2(folder / "wq" / name, q.folder / name)
                    kept = windows[-1].get("wq_results")      # the last window's kept files, if gone since
                    if kept is not None:
                        start = windows[-1]["start"]
                        for kind, name in (("hdf", q.output.name), ("output", q.binary.name),
                                           ("messages", q.messages.name)):
                            dst = kept.with_name(q.kept_name(start, kind))
                            if name in wq["files"] and not dst.exists():
                                dst.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(folder / "wq" / name, dst)
        self._t = float(man["time"])
        self._restart = man["restart"]
        self._pending = pending
        self.windows = windows

    # ---------------------------------------------------------------- finish
    def finalize(self) -> None:
        self._open = False

    def _check_open(self):
        if not self._open:
            raise RuntimeError("the model isn't initialized")

    # -------------------------------------------------------------- metadata
    def get_component_name(self) -> str:
        return self._name

    def get_output_var_names(self) -> tuple[str, ...]:
        return tuple(self._vars)

    def get_input_var_names(self) -> tuple[str, ...]:
        wq = (WQ_BND_TEMP, *(n for n, _, _ in WQ.MET_INPUTS.values()))
        return tuple(n for n in (INPUT_FLOW, INPUT_STAGE, INPUT_GATE, INPUT_GW, INPUT_RAIN, INPUT_ADDED, *wq) if n in self._vars)

    def get_input_item_count(self) -> int:
        return len(self.get_input_var_names())

    def get_output_item_count(self) -> int:
        return len(self._vars)

    def _var(self, name: str) -> _Var:
        try:
            return self._vars[name]
        except KeyError:
            raise KeyError(f"no variable {name!r}") from None

    def get_var_grid(self, name: str) -> int:
        return self._var(name).grid

    def get_var_units(self, name: str) -> str:
        return self._var(name).units

    def get_var_type(self, name: str) -> str:
        return str(self._var(name).value.dtype)

    def get_var_itemsize(self, name: str) -> int:
        return self._var(name).value.itemsize

    def get_var_nbytes(self, name: str) -> int:
        return self._var(name).value.nbytes

    def get_var_location(self, name: str) -> str:
        return self._var(name).location

    def object_ids(self, grid: int) -> list[str]:
        """Each grid element's name: river/reach/station, area/cell, area name, or HEC-RAS's boundary name."""
        return list(self._grids[grid].ids)

    def get_object_index(self, name: str, object_id: str) -> int:
        return self._grids[self.get_var_grid(name)].ids.index(object_id)

    # ---------------------------------------------------------------- values
    def get_value(self, name: str, dest: np.ndarray) -> np.ndarray:
        dest[:] = self._var(name).value
        return dest

    def get_value_ptr(self, name: str) -> np.ndarray:
        return self._var(name).value

    def get_value_at_indices(self, name: str, dest: np.ndarray, inds: np.ndarray) -> np.ndarray:
        dest[:] = self._var(name).value[np.asarray(inds, dtype=int)]
        return dest

    def set_value(self, name: str, src: np.ndarray) -> None:
        self.set_value_at_indices(name, np.arange(self._var(name).value.size), src)

    def set_value_at_indices(self, name: str, inds: np.ndarray, src: np.ndarray) -> None:
        """Set an input; it holds from the next update until set again.

        - ``boundary_water__volume_flow_rate`` (m3 s-1): a flow boundary or lateral inflow, as a constant flow over
          each following update; ``boundary_water__last-update_time_integral_of_volume_flow_rate`` gives the water
          it put in. The .b## holds it in cfs whatever the plan's units (stages, gates and groundwater stages in
          feet); the wrapper converts. With ``[water_quality]``, a lateral inflow's flow goes into the .bc##'s
          lateral series too (m3 s-1, sign kept), from which the water quality engine takes the lateral's water.
        - ``boundary_water_surface__elevation`` (m): a stage boundary.
        - ``structure_gate__opening_height`` (m, at least 0): a gate's opening.
        - ``groundwater-interflow_sat-zone_top__elevation`` (m): the groundwater stage behind an interflow; HEC-RAS
          computes the flow from it (``groundwater-interflow_water__volume_flow_rate`` and its time integrals).
        - ``atmosphere_water__precipitation_leq-volume_flux`` (m s-1, at least 0): rain on each 2D cell, for plans
          with gridded precipitation; NaN gives a cell back the plan's own rain.
        - ``model_grid_cell_water~added__volume_flow_rate`` (m3 s-1, at least 0): water added to a 2D cell, for
          plans with gridded precipitation: carried as extra rain on the cell (the rate over the cell's plan area),
          on top of its rain, over every stamp of the window;
          ``model_grid_cell_water~added__time_integral_of_volume_flow_rate`` (and its ``last-update_`` form, m3)
          is what each cell was given as the plan HDF holds it (single precision). HEC-RAS's precipitation depth
          includes it; the rain read back, as the rate and as the precipitation totals, does not. Infiltration
          takes from it as from rain.

        A negative ``boundary_water__volume_flow_rate`` (a withdrawal) is taken on a point or uniform lateral inflow
        or on a 2D area's internal line (``internal_line`` gives its cells), not on an upstream end, an internal
        hydrograph or a 2D area's outer line. HEC-RAS splits an internal line's flow over its cells by the line's
        length in each, wet or dry, and books a dry cell's share as taken though it isn't: a window in which a cell
        of a line taking water goes dry is refused with ``DryLineError`` and not advanced.

        With ``[water_quality]``:

        - ``boundary_water__temperature`` (deg C): the water temperature at an upstream end or of a lateral inflow
          (a lateral inflow at a set temperature is a point source of heat).
        - met, per met dataset: ``atmosphere_bottom_air__temperature`` (deg C),
          ``atmosphere_bottom_air_water~vapor__partial_pressure`` (Pa, at least 0), ``land_surface_radiation~
          incoming~shortwave__energy_flux`` (W m-2), ``atmosphere_clouds__area_fraction`` (0-1),
          ``atmosphere_bottom_air_flow__reference_height_speed`` (m s-1), ``atmosphere_bottom_air__pressure`` (Pa).
          Humidity is the vapour pressure itself, in Pa: not relative humidity, dew point or mb. The .bc## holds
          it in mb (Pa / 100), the unit the engine reads it in, whatever humidity unit the .w## file was given in
          (Ras.exe converts; docs/water-quality.md).

        Each replaces the plan's own series over the window. HEC-RAS takes values as written in its files (eight
        characters in the .b file, single precision in the plan HDF, the .bc##'s twelve-character fields); reading
        a variable back gives that value. A water quality input set to NaN goes back to the plan's own series.
        ``set_series`` gives a flow or a boundary temperature as points over the next update instead.
        """
        self._check_open()
        if name not in self.get_input_var_names():
            raise KeyError(f"{name!r} isn't an input; inputs are {self.get_input_var_names()}")
        inds = np.atleast_1d(np.asarray(inds, dtype=int))
        src = np.broadcast_to(np.asarray(src, dtype=np.float64), inds.shape)
        if name == INPUT_RAIN:
            ok = np.isnan(src) | (src >= 0)
            if not np.all(ok):
                raise ValueError(f"{name}: rain must be at least 0 (NaN for the plan's own)")
            model = np.where(np.isnan(src), np.nan, (src * 3600 / self._rain_depth).astype(np.float32))
            self._rain_held[inds] = model
            self._vars[name].value[inds] = model * self._rain_depth / 3600
            return
        if name == INPUT_ADDED:
            if not np.all(np.isfinite(src) & (src >= 0)):
                raise ValueError(f"{name}: added water must be finite and at least 0 m3 s-1")
            if np.any(src > 0):
                areas = np.repeat(self._mesh.areas, self._mesh.cell_count)[inds[src > 0]]
                out = sorted(set(areas) - self._rain_areas)
                if out:
                    raise ValueError(f"{name}: 2D area(s) {out} have no gridded rain to carry added water")
                if not np.all(self._mesh.cell_area[inds[src > 0]] > 0):
                    raise ValueError(f"{name}: a cell with no plan area can't take added water")
            self._added_held[inds] = src
            self._vars[name].value[inds] = src
            return
        if self._wq is not None and (name == WQ_BND_TEMP or name in self._met_names):
            self._set_wq(name, inds, src)
            return
        if not np.all(np.isfinite(src)):
            raise ValueError(f"{name}: values must be finite")
        kind = next(k for k, (n, _) in _KINDS.items() if n == name)
        if kind == "gate" and np.any(src < 0):
            raise ValueError(f"{name}: gate openings must be at least 0")
        if kind == "flow":
            for i, q in zip(inds, src):
                b = self._bnd[kind][i]
                if q < 0 and not (b.lateral or b.hdf_name in self._lines):
                    raise ValueError(f"{name}: {b.id} is a model's inflow (an upstream end, an internal hydrograph or "
                                     f"a 2D area's outer line), not a lateral inflow or internal 2D line, and can't "
                                     f"take a negative flow ({q:g} m3 s-1): a withdrawal is a negative flow on a point "
                                     "or uniform lateral inflow, or on a 2D area's internal line")
        for i, q in zip(inds, src):
            b = self._bnd[kind][i]
            model = q / b.si                         # in the units the engine reads: the .b##'s are U.S. customary
            if b.b_header:
                model = float(fmt8(model))           # what the .b file holds
            else:
                model = float(np.float32(model))     # what the plan HDF holds
            if kind == "flow" and self._wq is not None:
                self._set_lateral(int(i), model * b.si)
            self._held[kind][i] = model
            self._vars[name].value[i] = model * b.si

    # ---------------------------------------------------------------- series
    def set_series(self, name: str, inds, times, values) -> None:
        """Set boundaries to a series over the next update only: (time, value) points, HEC-RAS interpolating
        linearly between them.

        - ``name``: ``boundary_water__volume_flow_rate`` (m3 s-1; a negative flow on a lateral inflow only, as with
          ``set_value``) or, with ``[water_quality]``, ``boundary_water__temperature`` (deg C).
        - ``inds``: the boundaries, indexes into the variable's grid.
        - ``times``: seconds from now (``get_current_time``), from 0 to the next update's end, increasing, each on the
          plan's output interval (``Base Output Interval``): HEC-RAS's water quality engine reads an upstream end's
          flow from the hydraulics' output, so a series with points between outputs would reach it smoothed.
        - ``values``: one row per index (``[index, time]``), or one row for all; finite.

        A flow is written into the .b## (cfs, eight characters, hours from the window's start) or, for a 2D line, the
        plan HDF (single precision), as ``set_value`` writes a constant; with ``[water_quality]`` a lateral's series
        goes into the .bc##'s lateral series too, and a temperature into the boundary's .bc## series (twelve
        characters, days). Each window's files are read back for it. The update must run exactly the series' span
        (``update()`` a ``time_step``, ``update_until`` its time), or it stops. After that update the boundary goes
        back to the value ``set_value`` holds, or its own series.
        ``boundary_water__last-update_time_integral_of_volume_flow_rate`` is the trapezoid of the points as written;
        ``boundary_series`` gives them."""
        self._check_open()
        if name not in (INPUT_FLOW, WQ_BND_TEMP) or name not in self._vars:
            have = [n for n in (INPUT_FLOW, WQ_BND_TEMP) if n in self._vars]
            raise KeyError(f"{name!r} can't take a series; these can: {have}")
        inds = np.atleast_1d(np.asarray(inds, dtype=int))
        n = self._vars[name].value.size
        if inds.ndim != 1 or np.any(inds < 0) or np.any(inds >= n) or len(set(inds.tolist())) != inds.size:
            raise IndexError(f"{name}: indexes {inds.tolist()} must be distinct and in 0..{n - 1}")
        t = np.asarray(times, dtype=np.float64)
        if t.ndim != 1 or t.size < 2 or not np.all(np.isfinite(t)) or t[0] != 0 or np.any(np.diff(t) <= 0):
            raise ValueError(f"{name}: times must be seconds from now, at least two, starting at 0 and increasing")
        oi = self._output_interval
        k = t / oi
        off = np.abs(k - np.round(k)) > 1e-9
        if np.any(off):
            raise ValueError(
                f"{name}: points at {t[off][:3].tolist()} s from now fall between the plan's outputs (every {oi:g} s). "
                "HEC-RAS's water quality engine reads an upstream end's flow from the hydraulics' output, so a series "
                "finer than the output interval would reach it smoothed: give points on the output interval (for a "
                "hydrograph from another model, a plan whose output interval divides that model's step)")
        t = np.round(k) * oi
        if self._t + t[-1] > self._end + 1e-6:
            raise ValueError(f"{name}: the series runs to {self._t + t[-1]:g} s, past the plan's end, {self._end:g} s")
        v = np.asarray(values, dtype=np.float64)
        if v.ndim == 1:
            v = np.broadcast_to(v, (inds.size, t.size))
        if v.shape != (inds.size, t.size):
            raise ValueError(f"{name}: values have shape {v.shape}, not ({inds.size} indexes, {t.size} times)")
        if not np.all(np.isfinite(v)):
            raise ValueError(f"{name}: values must be finite (to keep a boundary's own series, leave it unset)")
        pend = self._pending.setdefault(name, {})
        if name == WQ_BND_TEMP:
            for i, row in zip(inds, v):
                pend[int(i)] = (t, np.array([float(WQ.value12(x)) for x in row]))   # what the .bc holds
            return
        for i, row in zip(inds, v):
            b = self._bnd["flow"][i]
            if np.any(row < 0) and not (b.lateral or b.hdf_name in self._lines):
                raise ValueError(f"{name}: {b.id} is a model's inflow (an upstream end, an internal hydrograph or a "
                                 f"2D area's outer line), not a lateral inflow or internal 2D line, and can't take a "
                                 f"negative flow ({row.min():g} m3 s-1): a withdrawal is a negative flow on a point or "
                                 "uniform lateral inflow, or on a 2D area's internal line")
            if self._wq is not None and int(i) not in self._lat_of and b.lateral:
                raise ValueError(f"{b.id}: a lateral inflow with no flow series in the .bc##: its water would reach "
                                 "HEC-RAS's hydraulics and not its water quality")
        for i, row in zip(inds, v):
            b = self._bnd["flow"][i]
            model = row / b.si                       # in the units the engine reads: the .b##'s are U.S. customary
            model = (np.array([float(fmt8(x)) for x in model]) if b.b_header       # what the .b file holds
                     else model.astype(np.float32).astype(np.float64))             # what the plan HDF holds
            pend[int(i)] = (t, model)

    def _series_of(self, name: str, ind: int) -> tuple[str, float, str]:
        """A boundary's id, SI per unit of its series' values and units, for a series variable."""
        if name == INPUT_FLOW and name in self._vars:
            b = self._bnd["flow"][ind]
            return b.id, b.si, "m3 s-1"
        if name == WQ_BND_TEMP and name in self._vars:
            return self.object_ids(self.get_var_grid(name))[ind], 1.0, "degC"
        raise KeyError(f"{name!r} has no series; these do: "
                       f"{[n for n in (INPUT_FLOW, WQ_BND_TEMP) if n in self._vars]}")

    def boundary_series(self, name: str, ind: int, window: int = -1) -> BoundarySeries:
        """A boundary's series over an update as HEC-RAS read it: the points written into that window's files.

        ``name`` is ``boundary_water__volume_flow_rate`` (the .b##'s points, or a 2D line's from the plan HDF; any
        flow boundary, its own series cut to the window, a constant or a series set) or ``boundary_water__temperature``
        (the .bc##'s points inside the window, its ends interpolated where no point falls on them). ``window``
        indexes ``self.windows``. Times are seconds since the plan's start, from the window's start to its end; a
        flow's ``volume`` (m3) is the trapezoid of its points,
        ``boundary_water__last-update_time_integral_of_volume_flow_rate`` for a series set. Times are as the files hold them: the .b##'s hours in eight characters, a plan HDF's days to the second
        (as HEC-RAS reads them), the .bc##'s days to eight decimals (an hour is 0.04166667 days, 3600.0003 s)."""
        self._check_open()
        bid, si, units = self._series_of(name, int(ind))
        if not self.windows:
            raise ValueError("no window has run yet: call update() first")
        w = self.windows[window]
        t0 = (w["start"] - self.start_datetime).total_seconds()
        t1 = (w["end"] - self.start_datetime).total_seconds()
        x, v = w["series"][name][int(ind)]
        if name == INPUT_FLOW:
            vol = float(np.sum((v[1:] + v[:-1]) / 2 * np.diff(x))) * 3600 * si
            return BoundarySeries(name, bid, t0, t1, t0 + x * 3600, v * si, units, vol)
        return BoundarySeries(name, bid, t0, t1, t0 + x * 86400, v * si, units)

    def plan_series(self, name: str, ind: int, start: float = 0.0, end: float | None = None) -> BoundarySeries:
        """A boundary's own series in the plan between two times (seconds since the plan's start; default the whole
        plan): a flow from the .b## (or a 2D line's plan HDF), a temperature from the template .bc##, with the ends
        interpolated where no point falls on them. A window run on the boundary's own series takes these values (to
        the files' rounding of an interpolated end). For a caller that builds a series from the boundary's own (a
        temperature mixed from its own water and water added, say)."""
        self._check_open()
        bid, si, units = self._series_of(name, int(ind))
        end = self._end if end is None else float(end)
        if not 0 <= start < end:
            raise ValueError(f"plan_series: start {start:g} s and end {end:g} s: need 0 <= start < end")
        if name == INPUT_FLOW:
            pairs = [(h * 3600, q) for h, q in self._bnd["flow"][int(ind)].pairs]
        else:
            k = self._wq_bnd[int(ind)]
            c, loc = self._wq.layout.boundaries[k]
            s = next(x for x in self._wq.template.series() if x.label == f"{c} at: {loc}")
            off = (self._wq.template.start - self.start_datetime).total_seconds()
            pairs = [(off + d * 86400, float(v)) for d, v in s.pairs(self._wq.template.lines)]
        cut = window_pairs(pairs, start, end)
        x = np.array([a for a, _, _ in cut])
        v = np.array([b for _, b, _ in cut]) * si
        vol = float(np.sum((v[1:] + v[:-1]) / 2 * np.diff(x))) if name == INPUT_FLOW else None
        return BoundarySeries(name, bid, start, end, x, v, units, vol)

    # ----------------------------------------------------------------- grids
    def _grid(self, grid: int) -> _Grid:
        return self._grids[grid]

    def get_grid_type(self, grid: int) -> str:
        return self._grid(grid).kind

    def get_grid_rank(self, grid: int) -> int:
        return 2

    def get_grid_size(self, grid: int) -> int:
        return len(self._grid(grid).x)

    def get_grid_node_count(self, grid: int) -> int:
        return len(self._grid(grid).x)

    def get_grid_x(self, grid: int, x: np.ndarray) -> np.ndarray:
        x[:] = self._grid(grid).x
        return x

    def get_grid_y(self, grid: int, y: np.ndarray) -> np.ndarray:
        y[:] = self._grid(grid).y
        return y

    def get_grid_z(self, grid: int, z: np.ndarray) -> np.ndarray:
        raise NotImplementedError("grids are 2D (x, y)")

    def get_grid_shape(self, grid: int, shape: np.ndarray) -> np.ndarray:
        raise NotImplementedError("no structured grids")

    def get_grid_spacing(self, grid: int, spacing: np.ndarray) -> np.ndarray:
        raise NotImplementedError("no uniform rectilinear grids")

    def get_grid_origin(self, grid: int, origin: np.ndarray) -> np.ndarray:
        raise NotImplementedError("no uniform rectilinear grids")

    def _mesh_of(self, grid: int) -> G.Mesh:
        m = self._grid(grid).mesh
        if m is None:
            raise NotImplementedError(f"grid {grid} is a points grid")
        return m

    def get_grid_edge_count(self, grid: int) -> int:
        return self._mesh_of(grid).n_faces

    def get_grid_face_count(self, grid: int) -> int:
        return self._mesh_of(grid).n_cells

    def get_grid_edge_nodes(self, grid: int, edge_nodes: np.ndarray) -> np.ndarray:
        edge_nodes[:] = self._mesh_of(grid).edge_nodes.ravel()
        return edge_nodes

    def get_grid_face_edges(self, grid: int, face_edges: np.ndarray) -> np.ndarray:
        face_edges[:] = np.concatenate(self._mesh_of(grid).face_edges)
        return face_edges

    def get_grid_face_nodes(self, grid: int, face_nodes: np.ndarray) -> np.ndarray:
        face_nodes[:] = np.concatenate(self._mesh_of(grid).face_nodes)
        return face_nodes

    def get_grid_nodes_per_face(self, grid: int, nodes_per_face: np.ndarray) -> np.ndarray:
        nodes_per_face[:] = [len(f) for f in self._mesh_of(grid).face_nodes]
        return nodes_per_face
