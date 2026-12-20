"""Patch a preprocessed HEC-RAS unsteady plan for one run window, without HEC-RAS on Windows.

A plan preprocessed once (``<proj>.p##.tmp.hdf``, ``<proj>.b##``, ``<proj>.x##``) is rewritten for a
window [t0, t1] inside its original simulation: the computational time window, the restart flags
(write a restart at the end, start from a restart file) and every time series cut to the window,
with hours relabelled from the window's start. The full-length files stay the source; each window is
written from them, so values are copied as HEC-RAS wrote them, never reformatted.

Formats were read from HEC-RAS 7.0.1's own output for the same plan with the restart options set in
the GUI's files (``tests/data/oracle_*``): the ``.b##`` is fixed-width text in labelled sections, with
series as (hour, value) pairs in 8-character fields, ten fields a line.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import h5py
import numpy as np

from .units import Units

W = 8  # field width in the .b file


# ---------------------------------------------------------------- dates

def _attr(a, k: str) -> str:
    v = a[k]
    return (v.decode() if isinstance(v, bytes) else str(v)).strip()


def ras_date(t: datetime) -> str:
    """'17Feb1999 2400' style: HEC writes midnight as 2400 of the day before."""
    if t.hour == 0 and t.minute == 0:
        p = t - timedelta(days=1)
        return f"{p:%d%b%Y} 2400"
    return f"{t:%d%b%Y %H%M}"


def rst_name(project: str, plan: str, t: datetime) -> str:
    """Restart file name HEC-RAS writes at t: 'BaldEagle.p01.18FEB1999 2400.rst' (midnight as 2400)."""
    day, hm = ras_date(t).split()
    return f"{project}.p{plan}.{day.upper()} {hm}.rst"


def parse_ras_date(s: str) -> datetime:
    s = s.strip()
    d, hm = s.split()
    if hm == "2400":
        return datetime.strptime(d, "%d%b%Y") + timedelta(days=1)
    return datetime.strptime(f"{d} {hm}", "%d%b%Y %H%M")


# ---------------------------------------------------------------- .b file

def _fields(line: str) -> list[str]:
    return [line[i:i + W] for i in range(0, len(line), W) if line[i:i + W].strip() != ""]


@dataclass
class Series:
    """A (hour, value) series block: the count line and the data lines after it.

    ``key`` names the series uniquely in its file: the line above its count, with what sets it apart where that
    line repeats (a gate's group, a groundwater interflow's location line). ``kind`` is flow, stage, gate or
    groundwater.
    """
    count_idx: int
    n: int
    key: str = ""
    kind: str = ""

    @property
    def data_lines(self) -> int:
        return math.ceil(2 * self.n / 10)


def _series_after(lines: list[str], header_idx: int, skip: int) -> Series:
    i = header_idx + 1 + skip
    return Series(i, int(lines[i].split()[0]))


_FLOW = re.compile(r"^(Upstream Flow Hydrograph|Flow Hydrograph|Lateral Inflow Hydrograph|Lateral Inflow Time Series"
                   r"|Uniform Lateral Inflow)")
_STAGE = re.compile(r"^(Downstream Stage Hydrograph|Upstream Stage Hydrograph|Stage Hydrograph|Internal Stage Hydrograph)")


def find_series(lines: list[str]) -> list[Series]:
    """Every timed series in the .b file: gate openings, flow and stage hydrographs, groundwater stages."""
    out = []
    for i, line in enumerate(lines):
        if line.startswith("Time Series of Gate Opening Data for:"):
            # flag line, then one 'Gate:' line per gate followed by its series
            group = " ".join(line.split(":", 1)[1].split())
            j = i + 2
            while j < len(lines) and lines[j].startswith("Gate:"):
                s = _series_after(lines, j, 0)
                s.key, s.kind = f"Gate: {group} / {lines[j].split(':', 1)[1].strip()}", "gate"
                out.append(s)
                j = s.count_idx + 1 + s.data_lines
        elif line.startswith("Ground Water Stage Time Series"):
            # the line above holds the interflow's location: cross section indexes (or storage area), distance, K
            s = _series_after(lines, i, 0)
            s.key, s.kind = f"{line.strip()} [{' '.join(lines[i - 1].split())}]", "groundwater"
            out.append(s)
        elif _FLOW.match(line) or _STAGE.match(line) or line.startswith("Stage and Flow Hydrograph"):
            s = _series_after(lines, i, 0)
            s.key = line.strip()
            s.kind = "stage" if _STAGE.match(line) else "flow"
            out.append(s)
    return out


def fmt8(v: float) -> str:
    """A value in an 8-character .b field, with as many decimals as fit (HEC writes 1075.53, 25500, .0001).

    Trailing zeros are stripped only after a decimal point: a whole number keeps its zeros (2571050, not 257105).
    Past eight characters, scientific notation with as many decimals as fit (-1.2E+07)."""
    if abs(v - round(v)) < 1e-9 and len(str(int(round(v)))) <= W:
        return str(int(round(v))).rjust(W)
    for d in range(6, -1, -1):
        t = f"{v:.{d}f}"
        if "." in t:
            t = t.rstrip("0").rstrip(".")
        t = t.replace("0.", ".", 1) if t.startswith("0.") else t.replace("-0.", "-.", 1)
        if len(t) <= W:
            return t.rjust(W)
    for d in (2, 1, 0):
        t = f"{v:.{d}E}"
        if len(t) <= W:
            return t.rjust(W)
    raise ValueError(f"{v!r} doesn't fit an 8-character .b field")


def b_series(text: str) -> dict[str, list[tuple[float, float]]]:
    """Every series of a .b file by its key (as ``find_series`` names it): its (hour, value) points as the file
    holds them."""
    lines = text.replace("\r\n", "\n").split("\n")
    out = {}
    for s in find_series(lines):
        tokens = []
        for line in lines[s.count_idx + 1: s.count_idx + 1 + s.data_lines]:
            tokens += _fields(line)
        out[s.key] = [(float(tokens[k]), float(tokens[k + 1])) for k in range(0, 2 * s.n, 2)]
    return out


def hdf_pairs(path: Path, name: str) -> list[tuple[float, float]]:
    """The (day, value) points of the plan HDF's boundary series whose dataset is named ``name``, as stored."""
    with h5py.File(path, "r") as h:
        bc = h["Event Conditions/Unsteady/Boundary Conditions"]
        found = []
        bc.visititems(lambda n, o: found.append(n) if isinstance(o, h5py.Dataset) and n.split("/")[-1] == name
                      else None)
        if len(found) != 1:
            raise KeyError(f"{len(found)} boundary series named {name!r} in {path}")
        return [(float(t), float(v)) for t, v in bc[found[0]][()]]


def window_pairs(pairs: list[tuple[float, float]], t0: float, t1: float) -> list[tuple[float, float, bool]]:
    """Points of a linearly interpolated series inside [t0, t1], with values interpolated at either edge
    that falls between points. Each item is (t, value, copied) where copied marks an original point."""
    inside = [(t, v, True) for t, v in pairs if t0 - 1e-9 <= t <= t1 + 1e-9]
    out = list(inside)
    for edge in (t0, t1):
        if any(abs(t - edge) < 1e-9 for t, _, _ in inside):
            continue
        before = [(t, v) for t, v in pairs if t < edge]
        after = [(t, v) for t, v in pairs if t > edge]
        if before and after:
            (ta, va), (tb, vb) = before[-1], after[0]
            out.append((edge, va + (vb - va) * (edge - ta) / (tb - ta), False))
        elif before:  # past the series' end: hold the last value, as HEC-RAS does
            out.append((edge, before[-1][1], False))
        elif after:
            out.append((edge, after[0][1], False))
    return sorted(out)


_INTERVAL = {"SEC": 1, "MIN": 60, "HOUR": 3600, "DAY": 86400, "WEEK": 604800}


def interval_seconds(s: str) -> int:
    """A HEC-RAS interval such as ``30SEC`` or ``1HOUR``, in seconds."""
    m = re.fullmatch(r"\s*(\d+)\s*([A-Z]+?)S?\s*", s.upper())
    if not m or m.group(2) not in _INTERVAL:
        raise ValueError(f"can't read HEC-RAS interval {s!r}")
    return int(m.group(1)) * _INTERVAL[m.group(2)]


def takes_next(seconds: int) -> bool:
    """Whether HEC-RAS 7.0.1 gives a computation step that ends exactly on a series point the next interval's value.

    ``seconds`` is the point's time from the run's own start. At such a step HEC-RAS compares two single-precision
    numbers in hours: the step's time, rounded once from the exact hours, and the point's time, read to the nearest
    second, held as single-precision days and multiplied by 24 in single precision. If the step's is the larger, the
    step takes the next interval. Found by experiment (docs/real-models.md): the rule gives every step's choice in
    probe runs at 30 s and 1 minute points over 18 hours, in a run and in a window restarted at 6 hours, and
    Brushy Creek's rain hour by hour to output precision.
    """
    clock = np.float32(seconds / 3600)
    point = np.float32(np.float32(seconds / 86400) * np.float32(24))
    return bool(clock > point)


def window_days(t: float, d0: float) -> float:
    """A plan-HDF series time (days from the plan's start) as days from the window's start, to the nearest second.

    HEC-RAS reads these times relative to the simulation start, not the series' Start Date, so each window's series
    is re-timed. The stored times are single precision, and their rounding depends on where they sit: 0.2506944
    days (06:01) carries an error of up to a few milliseconds that, moved to 0.00069444 days, it would otherwise keep.
    HEC-RAS's computation steps fall on the series' times (two 30 s steps a minute), and which interval a step takes
    rain from turns on that rounding: on FEMA's Brushy Creek storm, re-timing without the snap put up to 0.05 in
    more rain into a 6-hour window than the unbroken run gave it; with it, 0.013 in; with the step clock matched too
    (``as_unbroken``), none (docs/real-models.md)."""
    return round((t - d0) * 86400.0) / 86400.0


def as_unbroken(t: float, d0: float, step: int) -> float:
    """A window's period-series time (days from the window's start), moved a second if needed so the step ending on it
    takes the interval it took in the unbroken run.

    HEC-RAS's step clock runs from each run's own start, so a window's steps can choose differently from the
    unbroken run's at points that fall on a step's end (``takes_next``). Where they would, the point moves one second
    towards the choice the unbroken run made; HEC-RAS reads series times to the second, so the step then chooses as it
    did, and no other step changes as long as the step is longer than a second. Period series only (rain, PER-CUM and
    PER-AVER): an interpolated series has the same value on either side of its point.
    """
    sec = round(t * 86400)
    sec0 = round(d0 * 86400)
    if sec <= 0 or step < 2 or sec % step or (sec + sec0) % step:
        return t
    want = takes_next(sec + sec0)
    if takes_next(sec) == want:
        return t
    return (sec - 1 if want else sec + 1) / 86400


def _slice_pairs(tokens: list[str], h0: float, h1: float) -> list[tuple[float, str]]:
    raw = {float(tokens[k]): tokens[k + 1] for k in range(0, len(tokens) - 1, 2)}
    pairs = [(h, float(v)) for h, v in raw.items()]
    return [(h - h0, raw[h] if copied else fmt8(v)) for h, v, copied in window_pairs(pairs, h0, h1)]


def _hour_field(h: float) -> str:
    return fmt8(h)  # HEC's own style: 0, 24, .25, 1.25


def _format_pairs(pairs: list[tuple[float, str]]) -> list[str]:
    flat = []
    for h, v in pairs:
        flat += [_hour_field(h), v]
    return ["".join(flat[k:k + 10]) for k in range(0, len(flat), 10)]


@dataclass
class Window:
    start: datetime  # window start
    end: datetime    # window end
    origin: datetime  # start of the plan's full simulation (hour 0 of the source series)
    write_restart: bool = True
    restart_file: str | None = None  # read initial conditions from this restart file
    # series held constant over the window, in the model's units: .b series key -> value, HDF name -> value
    constant_b: dict[str, float] = field(default_factory=dict)
    constant_hdf: dict[str, float] = field(default_factory=dict)
    # series over the window, in the model's units, replacing a boundary's series (and a constant): .b series key ->
    # (hours from the window's start, value) points, values as the 8-character fields will hold them; HDF name ->
    # (days from the window's start, value) points
    series_b: dict[str, list[tuple[float, float]]] = field(default_factory=dict)
    series_hdf: dict[str, list[tuple[float, float]]] = field(default_factory=dict)
    # HEC-RAS's detailed computation log (.bco##): off unless asked for. ras-commander's preprocessing turns it
    # on, and for a 1D/2D model it is over 100 MB a window.
    detailed_log: bool = False
    # rain held over the window, per 2D area: one rate per cell in the precipitation's depth units per hour,
    # NaN where the plan's own rain stays (gridded precipitation only)
    rain: dict[str, np.ndarray] = field(default_factory=dict)
    # water added to the rain over the window, per 2D area: one rate per cell in the precipitation's depth units per
    # hour (0 for none), on top of the cell's rain; ``added_out`` is filled with the depth each cell was given, as
    # the plan HDF holds it (single precision)
    added: dict[str, np.ndarray] = field(default_factory=dict)
    added_out: dict[str, np.ndarray] = field(default_factory=dict)


def patch_b(text: str, w: Window) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    h0 = (w.start - w.origin).total_seconds() / 3600
    h1 = (w.end - w.origin).total_seconds() / 3600

    # series first (line counts change), from the bottom up so indices stay valid
    series = sorted(find_series(lines), key=lambda s: s.count_idx, reverse=True)
    gate_lengths = []
    for s in series:
        tokens = []
        for line in lines[s.count_idx + 1: s.count_idx + 1 + s.data_lines]:
            tokens += _fields(line)
        if s.key in w.series_b:
            pairs = [(h, fmt8(v)) for h, v in w.series_b[s.key]]
        elif s.key in w.constant_b:
            v = fmt8(w.constant_b[s.key])
            pairs = [(0.0, v), (h1 - h0, v)]
        else:
            pairs = _slice_pairs(tokens[: 2 * s.n], h0, h1)
        lines[s.count_idx] = str(len(pairs)).rjust(W)
        lines[s.count_idx + 1: s.count_idx + 1 + s.data_lines] = _format_pairs(pairs)
        if lines[s.count_idx - 1].startswith("Gate:"):
            gate_lengths.append(len(pairs))

    for i, line in enumerate(lines):
        if line.startswith("Number of Gate Groups"):
            f = lines[i + 1].split()
            if int(f[0]) > 0:
                f[1] = str(max(gate_lengths)) if gate_lengths else f[1]
                lines[i + 1] = "".join(x.rjust(W) for x in f)
            break

    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("  Write Restart File"):
            flag = "T" if w.write_restart else "F"
            out.append(f"  Write Restart File    = {flag.rjust(W)}{flag.rjust(W)}")
            if i + 1 < len(lines) and lines[i + 1].startswith("  Time to write IC"):
                i += 1
            if w.write_restart:
                out.append(f"  Time to write IC      = {f'{h1 - h0:g}.'.rjust(W)}{'0'.rjust(W)}")
        elif line.startswith("Log File Information") and i + 1 < len(lines):
            out.append(line)
            i += 1
            out.append(lines[i] if w.detailed_log else "       F       0       0")
        elif line.startswith("  Start Date/Time"):
            out.append(f"  Start Date/Time       = {ras_date(w.start)}")
        elif line.startswith("  End Date/Time"):
            out.append(f"  End Date/Time         = {ras_date(w.end)}")
        elif line.startswith("Initial Conditions (use restart file?)"):
            out.append(line)
            i += 1  # flag line
            if i + 1 < len(lines) and lines[i + 1] == "Restart File":
                i += 2
            if w.restart_file:
                out += ["       T", "Restart File", w.restart_file]
            else:
                out.append("       F")
        else:
            out.append(line)
        i += 1
    return "\r\n".join(out)


# ---------------------------------------------------------------- plan HDF

def patch_hdf(path: Path, w: Window, source: Path | None = None) -> None:
    """Rewrite the plan HDF's window, initial conditions and boundary series for w.

    Series are cut from ``source`` (the full-length plan HDF) when given, else from ``path`` itself.
    """
    src = h5py.File(source, "r") if source else None
    with h5py.File(path, "r+") as h:
        pi = h["Plan Data/Plan Information"].attrs
        pi["Simulation Start Time"] = np.bytes_(f"{w.start:%d%b%Y %H:%M:%S}")
        pi["Simulation End Time"] = np.bytes_(f"{w.end:%d%b%Y %H:%M:%S}")
        pi["Time Window"] = np.bytes_(f"{w.start:%d%b%Y %H:%M:%S} to {w.end:%d%b%Y %H:%M:%S}")

        ic = h["Event Conditions/Unsteady/Initial Conditions"].attrs
        if w.restart_file:
            ic["Startup Mode"] = np.bytes_("Restart File")
            ic["Restart Filename"] = np.bytes_(w.restart_file)
        else:
            ic["Startup Mode"] = np.bytes_("Computed")
            if "Restart Filename" in ic:
                del ic["Restart Filename"]

        d0 = (w.start - w.origin).total_seconds() / 86400
        d1 = (w.end - w.origin).total_seconds() / 86400
        try:
            step = interval_seconds(_attr(pi, "Computation Time Step Base"))
        except (KeyError, ValueError):
            step = None
        bc = h["Event Conditions/Unsteady/Boundary Conditions"]
        timed = []
        bc.visititems(lambda n, o: timed.append(n) if isinstance(o, h5py.Dataset) and "Start Date" in o.attrs else None)
        for name in timed:
            ds = bc[name]
            full = (src["Event Conditions/Unsteady/Boundary Conditions"][name] if src else ds)[()]
            if full.ndim != 2 or full.shape[1] != 2:
                continue
            if name.split("/")[-1] in w.series_hdf:
                keep = np.array(w.series_hdf[name.split("/")[-1]], dtype=np.float64)
            elif name.split("/")[-1] in w.constant_hdf:
                v = w.constant_hdf[name.split("/")[-1]]
                keep = np.array([(0.0, v), (d1 - d0, v)], dtype=np.float64)
            else:
                pts = window_pairs([(float(t), float(v)) for t, v in full], d0, d1)
                keep = np.array([(window_days(t, d0), v) for t, v, _ in pts], dtype=np.float64)
                kind = ds.attrs.get("Data Type", b"")
                if (kind.decode() if isinstance(kind, bytes) else str(kind)).upper().startswith("PER") and step:
                    keep[:, 0] = [as_unbroken(t, d0, step) for t in keep[:, 0]]
            attrs = dict(ds.attrs)
            del bc[name]
            nd = bc.create_dataset(name, data=keep.astype(full.dtype), maxshape=(None, full.shape[1]),
                                   chunks=True)
            for k, v in attrs.items():
                nd.attrs[k] = v
            nd.attrs["Start Date"] = np.bytes_(ras_date(w.start))
            nd.attrs["End Date"] = np.bytes_(ras_date(w.end))
        if w.rain or w.added:
            _patch_rain(h, w, (src or h)["Event Conditions/Meteorology/Precipitation"])
    if src:
        src.close()


# ---------------------------------------------------------------- rain

def gridded_rain(h: h5py.File) -> h5py.Group | None:
    """The plan's gridded precipitation, if it has one (Event Conditions/Meteorology/Precipitation)."""
    p = h.get("Event Conditions/Meteorology/Precipitation")
    if p is None or "Values" not in p or "2D Flow Areas" not in p:
        return None
    mode = p.attrs.get("Mode", b"")
    return p if (mode.decode() if isinstance(mode, bytes) else str(mode)).strip() == "Gridded" else None


def rain_stamps(p: h5py.Group) -> list[datetime]:
    return [datetime.strptime(t.decode().strip().split(".")[0], "%d%b%Y %H:%M:%S") for t in p["Timestamp"][()]]


def cell_rain(p: h5py.Group, area: str) -> np.ndarray:
    """Each cell's rain at each stamp, as HEC-RAS spreads the raster to it: (stamps, cells), depth per period."""
    a = p["2D Flow Areas"][area]
    info, idx, wt = a["Cell Info"][()], a["Cell Indexes"][()], a["Cell Weights"][()]
    v = p["Values"][()]
    return np.add.reduceat(v[:, idx].astype(np.float64) * wt, info[:, 0], axis=1)


def _patch_rain(h: h5py.File, w: Window, src: h5py.Group) -> None:
    """Replace the raster with one column per 2D cell, weight 1, so each cell's rain can be set on its own.

    Each cell keeps the rain HEC-RAS gave it from the raster (the same per-cell values, so a window with nothing
    set runs as before: tested bit-identical), except where ``w.rain`` sets a rate: there every stamp in the
    window gets rate x its period. ``w.added`` adds rate x period to a cell's rain at every stamp in the window
    (the window must be covered by the plan's stamps), and ``w.added_out`` gets what the cell was given as
    written. Faces take the mean of their real cells. Tested on HEC-RAS 7.0.1: RasUnsteady
    reads these values from the plan HDF, not the DSS file named beside them.
    """
    p = h["Event Conditions/Meteorology/Precipitation"]
    stamps = rain_stamps(src)
    hours = np.diff([0.0] + [(t - stamps[0]).total_seconds() / 3600 for t in stamps])
    if len(stamps) > 1:
        hours[0] = hours[1]
    inside = np.array([w.start < t <= w.end for t in stamps])
    cols, off = [], 0
    for area in src["2D Flow Areas"]:
        per = cell_rain(src, area)
        n = per.shape[1]
        rate = w.rain.get(area)
        if rate is not None:
            rate = np.asarray(rate, dtype=np.float64)
            for k in np.where(inside)[0]:
                per[k] = np.where(np.isnan(rate), per[k], rate * hours[k])
        add = w.added.get(area)
        if add is not None:
            covered = hours[inside].sum()
            want = (w.end - w.start).total_seconds() / 3600
            if abs(covered - want) > 1e-6:
                raise ValueError(f"{area}: the plan's gridded rain covers {covered:g} h of the {want:g} h window, so "
                                 "water added to its cells would not all arrive")
            add = np.asarray(add, dtype=np.float64)
            got = np.zeros(n)
            for k in np.where(inside)[0]:
                was = per[k].astype(np.float32)
                per[k] = per[k] + add * hours[k]
                got += per[k].astype(np.float32).astype(np.float64) - was.astype(np.float64)
            w.added_out[area] = got
        a = p["2D Flow Areas"][area]
        for k in ("Cell Info", "Cell Indexes", "Cell Weights", "Face Info", "Face Indexes", "Face Weights"):
            if k in a:
                del a[k]
        a["Cell Info"] = np.stack([np.arange(n), np.ones(n)], 1).astype(np.int32)
        a["Cell Indexes"] = (off + np.arange(n)).astype(np.int32)
        a["Cell Weights"] = np.ones(n, np.float32)
        fc = h[f"Geometry/2D Flow Areas/{area}/Faces Cell Indexes"][()]
        real = (fc >= 0) & (fc < n)
        cnt = real.sum(1)
        a["Face Info"] = np.stack([np.concatenate([[0], np.cumsum(cnt)[:-1]]), cnt], 1).astype(np.int32)
        a["Face Indexes"] = (fc[real] + off).astype(np.int32)
        a["Face Weights"] = np.repeat(1.0 / np.maximum(cnt, 1), cnt).astype(np.float32)
        cols.append(per)
        off += n
    values = np.concatenate(cols, 1).astype(np.float32)
    del p["Values"]
    p.create_dataset("Values", data=values, chunks=True, maxshape=(None, values.shape[1]))
    p.attrs["Raster Cols"] = np.int32(values.shape[1])
    p.attrs["Raster Rows"] = np.int32(1)


# ---------------------------------------------------------------- boundaries

FLOW_KINDS = ("Upstream Flow Hydrograph", "Flow Hydrograph", "Lateral Inflow Hydrograph", "Lateral Inflow Time Series",
              "Uniform Lateral Inflow")

_LATERAL = re.compile(r"^(Uniform )?Lateral Inflow")

# plan-HDF boundary groups by the kind of series they hold
_HDF_KIND = {"Flow Hydrographs": "flow", "Lateral Inflow Hydrographs": "flow", "Uniform Lateral Inflow Hydrographs": "flow",
             "Stage Hydrographs": "stage", "Ground Water Inflows": "groundwater"}


# The .b##'s units, whatever the plan's: HEC-RAS 7.0.1 holds every series in it in U.S. customary units, in an SI plan
# too (docs/hecras-notes.md, "Units in the .b##"): flows in cfs, stages, gate openings and groundwater stages in feet.
B_UNITS = Units.of("US Customary")


def b_factor(kind: str) -> float:
    """SI per unit of a .b## series of this kind: m3 s-1 per cfs for flows, m per foot for the rest."""
    return B_UNITS.flow if kind == "flow" else B_UNITS.length


def plan_factor(units: Units, kind: str) -> float:
    """SI per unit of a plan-HDF series of this kind, in the plan's own units."""
    return units.flow if kind == "flow" else units.length


@dataclass
class Boundary:
    """A timed boundary series: where the engine reads it (its .b key, its plan-HDF dataset, or both), its kind
    (flow, stage, gate or groundwater) and its series.

    ``pairs`` are in the units of the file the engine reads the boundary from: the .b##'s U.S. customary units for a
    1D boundary, whatever the plan's units; the plan's own units for a 2D boundary line (plan HDF only). ``si`` is
    SI per unit of ``pairs`` (m3 s-1 per cfs, m per foot, ...), and ``hdf_si`` SI per unit of the plan-HDF copy."""
    b_header: str | None
    hdf_name: str | None
    pairs: list[tuple[float, float]]   # (hours from the plan's start, value in the units the engine reads)
    kind: str = "flow"
    si: float = 1.0
    hdf_si: float = 1.0

    @property
    def lateral(self) -> bool:
        """A point or uniform lateral inflow (a .b## ``Lateral Inflow`` or ``Uniform Lateral Inflow`` series)."""
        return bool(self.b_header and _LATERAL.match(self.b_header.strip()))

    @property
    def id(self) -> str:
        if self.hdf_name:
            return self.hdf_name
        if self.kind == "gate":
            return self.b_header
        return self.b_header.split(" - ", 1)[-1].strip()

    def value_at(self, hour: float) -> float:
        return float(np.interp(hour, [t for t, _ in self.pairs], [q for _, q in self.pairs]))

    def volume(self, h0: float, h1: float) -> float:
        """Integral of the series (linear between points, held past its ends) over [h0, h1], in value x hours."""
        pts = window_pairs(self.pairs, h0, h1)
        t = np.array([p[0] for p in pts])
        q = np.array([p[1] for p in pts])
        return float(np.sum((q[1:] + q[:-1]) / 2 * np.diff(t)))


PLACEHOLDER = "River: Fake River"  # HEC-RAS's stand-in .b entry for a 2D boundary line, whose series is in the HDF


def boundaries(b_text: str, hdf_path: Path | None = None) -> list[Boundary]:
    """The plan's timed boundaries, each with where RasUnsteady reads it and its units.

    Tested on 7.0.1: 1D flow and stage hydrographs, lateral inflows, gate openings and groundwater stages are
    read from the .b file (a change made only in the plan HDF has no effect; gates have no HDF copy); a 2D
    boundary line's series is read from the plan HDF, and the .b holds a placeholder for it ("River: Fake River",
    a constant). A .b series is matched to its HDF copy by its values, so both can be kept in step and the
    boundary takes HEC-RAS's own name.

    The .b## is in U.S. customary units whatever the plan's (``B_UNITS``); the plan HDF, named in its root's ``Units
    System``, in the plan's. So in an SI plan a .b series and its HDF copy are matched with the conversion, or, for a
    groundwater stage, as the same number: Ras.exe 7.0.1 copies an SI plan's groundwater stage into the .b## without
    converting it, and the engine reads it as feet (docs/hecras-notes.md).
    """
    lines = b_text.replace("\r\n", "\n").split("\n")
    units = B_UNITS
    if hdf_path is not None:
        with h5py.File(hdf_path, "r") as h:
            if "Units System" in h.attrs:
                units = Units.of(_attr(h.attrs, "Units System"))
    out = []
    for s in find_series(lines):
        if PLACEHOLDER in s.key:
            continue
        tokens = []
        for line in lines[s.count_idx + 1: s.count_idx + 1 + s.data_lines]:
            tokens += _fields(line)
        pairs = [(float(tokens[k]), float(tokens[k + 1])) for k in range(0, 2 * s.n, 2)]
        out.append(Boundary(s.key, None, pairs, s.kind, b_factor(s.kind), plan_factor(units, s.kind)))
    if hdf_path is None:
        return out
    cands = {}
    with h5py.File(hdf_path, "r") as h:
        g = h.get("Event Conditions/Unsteady/Boundary Conditions")
        if g is not None:
            for grp in g:
                kind = _HDF_KIND.get(grp)
                if kind is None:
                    continue
                for name, ds in g[grp].items():
                    a = ds[()]
                    if a.ndim == 2 and a.shape[1] == 2:
                        cands[name] = (kind, a.astype(np.float64))
    used = set()
    for b in out:
        t = np.array([p[0] for p in b.pairs])
        v = np.array([p[1] for p in b.pairs])
        found = None
        for scale in (b.si / b.hdf_si, 1.0):   # converted, then as the same number (an SI plan's groundwater)
            for name, (kind, a) in cands.items():
                if name in used or kind != b.kind or len(a) != len(t):
                    continue
                if np.allclose(a[:, 0] * 24, t, atol=1e-3) and np.allclose(a[:, 1], v * scale, rtol=1e-4, atol=1e-3):
                    found = name
                    break
            if found:
                break
        if found:
            b.hdf_name = found
            used.add(found)
    for name, (kind, a) in cands.items():
        # an HDF series with no .b copy is a 2D boundary line's (flow or stage), in the plan's units; unmatched
        # groundwater copies are never read
        if name not in used and kind in ("flow", "stage") and name.startswith("2D:"):
            f = plan_factor(units, kind)
            out.append(Boundary(None, name, [(float(d) * 24, float(q)) for d, q in a], kind, f, f))
    return out


def flow_boundaries(b_text: str, hdf_path: Path | None = None) -> list[Boundary]:
    """The plan's flow boundaries (``boundaries`` of kind flow)."""
    return [b for b in boundaries(b_text, hdf_path) if b.kind == "flow"]
