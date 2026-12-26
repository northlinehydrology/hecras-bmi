"""From a freshly built HEC-RAS project to a plan folder ``HecRasBmi.initialize`` runs.

A study that builds its own geometry, plan, unsteady flow and water quality files has two steps between those
files and the wrapper (``docs/staging.md``):

1. **compute**: Windows HEC-RAS runs each plan once (``Ras.exe -c``), natively or in a Parallels VM through the
   same path as the water quality engine (``windows.WindowsHost``). It preprocesses the geometry and writes what
   the Linux engine reads: the plan HDF with the geometry tables (``.p##.hdf``), the plan's ``.b##`` and the
   geometry's ``.x##``, and, with water quality on, the ``.bc##`` and the kinetics in the plan HDF.
2. **stage**: the plan's files go into a folder of their own: the plan HDF as ``.p##.tmp.hdf`` without
   Windows' ``Results``, the ``.b##`` and ``.x##`` with LF line endings, the ``.bc##`` repaired (``Bc.fix``) and,
   optionally, with its boundary and weather series replaced. A ``model.toml`` for ``initialize`` and a
   ``stage.json`` record of what was done are written beside them.

From the command line (``hecras-bmi-stage --help``)::

    hecras-bmi-stage build ras/model/Saline.prj data/stage --plan 01 --series forcing.csv
    hecras-bmi-stage compute data/win Saline 01 02
    hecras-bmi-stage stage data/win Saline 01 data/stage/p01 --series forcing.csv
    hecras-bmi-stage series data/win/Saline.bc01
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import shutil
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import h5py

from . import __version__
from .engine import Engine
from .windows import GuestError, WindowsHost
from .wq import KINETICS, MET, Bc, layout, met_series

RAS_EXE = r"C:\Program Files (x86)\HEC\HEC-RAS\7.0.1\Ras.exe"
TIME = "Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series/Time"
MESSAGES = "Results/Summary/Compute Messages (text)"


class StageError(RuntimeError):
    pass


# ---------------------------------------------------------------- plan files

def plan_settings(path: str | os.PathLike) -> dict[str, str]:
    """A plan file's ``Key=value`` lines (the first of each key), values stripped."""
    out: dict[str, str] = {}
    for line in Path(path).read_bytes().decode("latin-1").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out.setdefault(k.strip(), v.strip())
    return out


def _on(v: str | None) -> bool:
    try:
        return v is not None and float(v) != 0
    except ValueError:
        return False


def _plan_geom(hdf: Path) -> str:
    with h5py.File(hdf, "r") as h:
        g = h["Plan Data/Plan Information"].attrs["Geometry Filename"]
    g = (g.decode() if isinstance(g, bytes) else str(g)).strip()
    return g[-2:]


def _messages(hdf: Path, lines: int = 25) -> str:
    try:
        with h5py.File(hdf, "r") as h:
            m = h[MESSAGES][()]
    except (OSError, KeyError):
        return ""
    t = (m[0] if getattr(m, "ndim", 0) else m)
    t = t.decode("latin-1") if isinstance(t, bytes) else str(t)
    return "\n".join(l.rstrip() for l in t.replace("\r", "").splitlines()[-lines:] if l.strip())


def _finished(hdf: Path) -> bool:
    """Whether the plan HDF holds unsteady results to the plan's end."""
    with h5py.File(hdf, "r") as h:
        if TIME not in h:
            return False
        pi = h["Plan Data/Plan Information"].attrs
        t0, t1 = (datetime.strptime(_s(pi[k]), "%d%b%Y %H:%M:%S")
                  for k in ("Simulation Start Time", "Simulation End Time"))
        t = h[TIME]
        return len(t) > 0 and abs(float(t[-1]) - (t1 - t0).total_seconds() / 86400) < 1e-4


def _has(hdf: Path, path: str) -> bool:
    with h5py.File(hdf, "r") as h:
        return path in h


def _s(v) -> str:
    return (v.decode() if isinstance(v, bytes) else str(v)).strip()


# ---------------------------------------------------------------- compute: Ras.exe -c

def compute(folder: str | os.PathLike, project: str, plans: list[str], host: WindowsHost | None = None,
            ras: str = RAS_EXE, timeout: float = 7200) -> dict[str, list[str]]:
    """Run Windows HEC-RAS (``Ras.exe -c``) on ``plans`` of ``folder/<project>.prj``, in place.

    The folder must be one the VM shares (under the home folder, by default). Each plan's previous ``.p##.hdf``,
    ``.b##`` and ``.bc##`` are removed first, so what is there after was written by this run. Returns, per plan,
    the notes worth reporting; raises StageError if a plan's files are missing or its hydraulics stopped early.
    """
    folder = Path(folder).resolve()
    plans = [f"{int(p):02d}" for p in plans]
    if not (folder / f"{project}.prj").exists():
        raise StageError(f"no {project}.prj in {folder}")
    want: dict[str, dict[str, str]] = {}
    for p in plans:
        pf = folder / f"{project}.p{p}"
        if not pf.exists():
            raise StageError(f"no plan file {pf.name} in {folder}")
        s = plan_settings(pf)
        if not _on(s.get("Run UNet")):
            raise StageError(f"{pf.name}: unsteady flow is off (Run UNet); turn it on in the plan")
        want[p] = s
        for ext in (f"p{p}.hdf", f"b{p}", f"bc{p}"):
            (folder / f"{project}.{ext}").unlink(missing_ok=True)
    host = host or WindowsHost(guest_dir=r"C:\hecras-bmi-ras")
    work = host.work_dir(folder)
    cmds = []
    for p in plans:
        cmds += [f"echo plan {p} start %TIME%",
                 f'"{ras}" -c "{work}\\{project}.prj" "{work}\\{project}.p{p}"',
                 f"echo plan {p} Ras.exe exit %ERRORLEVEL% %TIME%"]
    t0 = time.time()
    out, code = host.run(folder, cmds, timeout=timeout, image="Ras.exe")
    (folder / "ras_compute.log").write_text(out + f"\nexit {code} after {time.time() - t0:.0f} s\n")
    notes: dict[str, list[str]] = {}
    for p in plans:
        s, hdf, n = want[p], folder / f"{project}.p{p}.hdf", []
        gg = s.get("Geom File", "g01")[-2:]
        missing = [f.name for f in (hdf, folder / f"{project}.b{p}", folder / f"{project}.x{gg}") if not f.exists()]
        if missing:
            raise StageError(f"plan {p}: Ras.exe wrote no {', '.join(missing)} (exit {code}); "
                             f"see {folder / 'ras_compute.log'}\n{_messages(hdf)}")
        if not _finished(hdf):
            raise StageError(f"plan {p}: the hydraulics stopped before the plan's end in Windows HEC-RAS; its "
                             f"messages:\n{_messages(hdf)}")
        if s.get("Water Quality File") and _on(s.get("Run WQNet")):
            if not (folder / f"{project}.bc{p}").exists():
                raise StageError(f"plan {p}: water quality is on but Ras.exe wrote no {project}.bc{p}\n"
                                 f"{_messages(hdf)}")
            if "Fatal Error - Opening reading input file" in _messages(hdf, 10_000):
                n.append("Ras.exe's own water quality run stopped on HEC-RAS 7.0.1's .bc fault, as expected; "
                         "staging repairs the .bc")
        elif s.get("Water Quality File"):
            n.append("the plan has a water quality file but Run WQNet is off: no .bc written")
        notes[p] = n
    return notes


# ---------------------------------------------------------------- series in the .bc

def series_keys(bc: Bc) -> list[str]:
    """What ``set_series`` can replace: each boundary series by its .bc label (``Water Temperature at: <river>
    <reach> <RS>``, laterals ``... <RS> - <RS>``), and each met series as ``<met dataset>: <series>``
    (``Saline: Air Temperature``). Lateral flows are the hydraulics' and are left alone."""
    lay = layout(bc)
    return [f"{c} at: {loc}" for c, loc in lay.boundaries] + [f"{n}: {m}" for n in lay.met_names for m in MET]


def set_series(bc: Bc, series: dict[str, list[tuple[datetime | float, float]]]) -> list[str]:
    """Replace series in ``bc`` (keys as ``series_keys`` gives them) with (time, value) pairs, time a datetime in
    the plan's own clock or days from the .bc's start. Values must cover the .bc's run: points before its start
    are dropped except the last one before it when no point falls on the start. Returns the keys set."""
    keys = series_keys(bc)
    unknown = [k for k in series if k not in keys]
    if unknown:
        raise StageError(f"no series {unknown} in the .bc; it has: " + "; ".join(keys))
    lay = layout(bc)
    start, end = bc.start, float(bc.get("Sim End   (days)"))
    for key, pairs in series.items():
        days = sorted(((t - start).total_seconds() / 86400 if isinstance(t, datetime) else float(t), float(v))
                      for t, v in pairs)
        keep = [(d, v) for d, v in days if d >= -1e-9]
        before = [(d, v) for d, v in days if d < -1e-9]
        if before and (not keep or keep[0][0] > 1e-9):
            keep.insert(0, before[-1])
        if not keep or keep[0][0] > 1e-9 or keep[-1][0] < end - 1e-9:
            span = f"days {keep[0][0]:g} to {keep[-1][0]:g}" if keep else "no points"
            raise StageError(f"{key}: {span} from {start:%Y-%m-%d %H:%M}; the .bc runs days 0 to {end:g}")
        if " at: " in key:   # a boundary series, by its label (each replacement moves the lines after it)
            k0, k1 = bc.lines.index("Boundary Conditions"), bc.lines.index("Lateral Boundary Conditions")
            s = next(x for x in bc.series() if x.label == key and k0 < x.count_line < k1)
        else:                # "<met dataset>: <series>"
            name, m = key.rsplit(": ", 1)
            s = met_series(bc)[lay.met_names.index(name)][m]
        bc.set_series(s, keep)
    return list(series)


def read_series_csv(path: str | os.PathLike) -> dict[str, list[tuple[datetime, float]]]:
    """Series from a CSV: a ``time`` column (``YYYY-MM-DD HH:MM``, the plan's clock), then one column per series,
    headed by its key (``hecras-bmi-stage series <bc>`` lists them). Empty cells are skipped."""
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows or "time" not in rows[0]:
        raise StageError(f"{path}: needs a 'time' column, then one column per series")
    out: dict[str, list[tuple[datetime, float]]] = {k: [] for k in rows[0] if k != "time"}
    for r in rows:
        t = datetime.fromisoformat(r["time"].strip())
        for k in out:
            if (r.get(k) or "").strip():
                out[k].append((t, float(r[k])))
    return out


# ---------------------------------------------------------------- stage

@dataclass
class Staged:
    """What ``stage`` wrote."""
    folder: Path
    plan: Path                       # the .p##.tmp.hdf, for initialize
    toml: Path
    files: list[Path]
    bc_fixes: list[str] = field(default_factory=list)
    series: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def stage(run: str | os.PathLike, project: str, plan: str, out: str | os.PathLike,
          series: dict[str, list[tuple[datetime | float, float]]] | None = None,
          engine: str | os.PathLike | None = None, runner: str = "auto", overwrite: bool = False) -> Staged:
    """Stage plan ``plan`` of ``project`` from a folder Windows HEC-RAS ran it in (``run``) into ``out``.

    ``run`` holds ``<project>.p##.hdf`` (a run, ``compute``) or ``<project>.p##.tmp.hdf`` (preprocessing only,
    as ras-commander's RasPreprocess leaves it); the newer is used. ``series`` replaces .bc series (``set_series``).
    With ``engine`` (HEC's Linux engine folder), a plan without geometry tables gets them from RasGeomPreprocess
    here, rather than at every initialize. ``out`` may hold other files; its ``<project>.*`` files are replaced
    only with ``overwrite``.
    """
    run, out, plan = Path(run).resolve(), Path(out).resolve(), f"{int(plan):02d}"
    cands = [f for f in (run / f"{project}.p{plan}.hdf", run / f"{project}.p{plan}.tmp.hdf") if f.exists()]
    if not cands:
        raise StageError(f"no {project}.p{plan}.hdf or .p{plan}.tmp.hdf in {run}: run the plan in Windows HEC-RAS "
                         "first (hecras-bmi-stage compute)")
    src = max(cands, key=lambda f: f.stat().st_mtime)
    gg = _plan_geom(src)
    b, x = run / f"{project}.b{plan}", run / f"{project}.x{gg}"
    for f in (b, x):
        if not f.exists():
            raise StageError(f"no {f.name} in {run}: Windows HEC-RAS writes it when it runs the plan")
    old = [f for f in out.glob(f"{project}.*")] if out.exists() else []
    if run == out or any(run.is_relative_to(f) for f in old):   # they would be removed before they are read
        raise StageError(f"{out} is or holds the folder it is staged from, {run}: stage it somewhere else")
    if old and not overwrite:
        raise StageError(f"{out} already holds {', '.join(sorted(f.name for f in old))}: pass overwrite (--force)")
    out.mkdir(parents=True, exist_ok=True)
    for f in old:
        shutil.rmtree(f) if f.is_dir() else f.unlink()
    notes: list[str] = []

    tmp = out / f"{project}.p{plan}.tmp.hdf"
    shutil.copy2(src, tmp)
    with h5py.File(tmp, "r+") as h:
        if "Results" in h:
            del h["Results"]
            notes.append(f"{src.name}: Windows' Results removed")
        tables = "GeomPreprocess" in h["Geometry"]
        kinetics = KINETICS in h
    files = [tmp]
    for f, lf in ((b, True), (x, True), (run / f"{project}.c{gg}", False), (run / f"{project}.g{gg}.hdf", False)):
        if not f.exists():
            continue
        if lf:   # HEC's Linux engine reads LF (docs/hecras-notes.md)
            (out / f.name).write_bytes(f.read_bytes().replace(b"\r\n", b"\n"))
            shutil.copystat(f, out / f.name)
        else:
            shutil.copy2(f, out / f.name)
        files.append(out / f.name)

    if not tables:
        if engine:
            Engine(engine, runner).run(out, project, plan, gg, program="RasGeomPreprocess")
            (out / f"geompre_{plan}.log").unlink(missing_ok=True)
            notes.append("geometry tables from HEC's Linux RasGeomPreprocess")
        else:
            notes.append("no geometry tables: initialize builds them at each start (give an engine to build "
                         "them once here)")

    fixes: list[str] = []
    done: list[str] = []
    bc_src = run / f"{project}.bc{plan}"
    if bc_src.exists():
        bc = Bc.read(bc_src)
        fixes = bc.fix()
        if series:
            done = set_series(bc, series)
        bc.write(out / bc_src.name)
        files.append(out / bc_src.name)
        if bc.get("SI Units").upper() != "T":
            notes.append(f"{bc_src.name} is in U.S. customary units, which the wrapper's water quality refuses "
                         "for now")
        if not kinetics:
            with_k = [f for f in cands if f != src and _has(f, KINETICS)]
            if with_k:
                with h5py.File(tmp, "r+") as h, h5py.File(with_k[0], "r") as k:
                    h.require_group("Event Conditions")
                    k.copy(k[KINETICS], h["Event Conditions"], "Water Quality")
                notes.append(f"water quality kinetics from {with_k[0].name}")
            else:
                notes.append("the plan HDF has no water quality kinetics: set kinetics in [water_quality] to the "
                             ".p##.hdf of the Windows run that wrote the .bc")
    elif series:
        raise StageError(f"series given, but there is no {bc_src.name} in {run}")

    toml = out / "model.toml"
    lines = [f"# staged by hecras-bmi {__version__} (hecras-bmi-stage) from {run}", f'plan = "{tmp.name}"']
    if engine:
        lines.append(f'engine = "{Path(engine).expanduser().resolve()}"')
    if bc_src.exists():
        lines += ["", "[water_quality]", f'bc = "{bc_src.name}"',
                  "# step = 60    # fixed seconds, under the cells' Courant limit; default the .bc's"]
    toml.write_text("\n".join(lines) + "\n")
    (out / "stage.json").write_text(json.dumps({
        "hecras_bmi": __version__, "staged": datetime.now().isoformat(timespec="seconds"),
        "source": str(run), "project": project, "plan": plan, "plan_hdf": src.name, "geometry": f"g{gg}",
        "files": {f.name: _sha256(f) for f in files}, "bc_fixes": fixes, "series": done, "notes": notes,
    }, indent=1) + "\n")
    return Staged(out, tmp, toml, files, fixes, done, notes)


# ---------------------------------------------------------------- build: both

def build(prj: str | os.PathLike, plans: list[str], out: str | os.PathLike, work: str | os.PathLike | None = None,
          series: dict | None = None, engine: str | os.PathLike | None = None, host: WindowsHost | None = None,
          ras: str = RAS_EXE, timeout: float = 7200, overwrite: bool = False) -> dict[str, Staged]:
    """Copy the project folder of ``prj`` to ``work`` (default ``<out>/windows``), run ``plans`` there in Windows
    HEC-RAS, and stage each into ``<out>/p<plan>``. The project folder itself is not changed."""
    prj, out = Path(prj).resolve(), Path(out).resolve()
    if not prj.exists():
        raise StageError(f"no project file {prj}")
    work = Path(work).resolve() if work else out / "windows"
    if work.is_relative_to(prj.parent):
        raise StageError(f"{work} is inside the project folder {prj.parent}: run it somewhere else")
    if prj.is_relative_to(work):
        raise StageError(f"{work} holds the project folder {prj.parent}: run it somewhere else")
    if work.exists():
        if not overwrite:
            raise StageError(f"{work} exists: pass overwrite (--force) to run there again")
        shutil.rmtree(work)
    shutil.copytree(prj.parent, work)
    compute(work, prj.stem, plans, host=host, ras=ras, timeout=timeout)
    return {p: stage(work, prj.stem, p, out / f"p{int(p):02d}", series=series, engine=engine, overwrite=overwrite)
            for p in plans}


# ---------------------------------------------------------------- command line

def _host(o) -> WindowsHost:
    return WindowsHost(o.runner, o.vm, guest_dir=r"C:\hecras-bmi-ras")


def _report(s: Staged) -> None:
    print(f"staged {s.plan}")
    for f in s.files[1:]:
        print(f"  {f.name}")
    for x in s.bc_fixes:
        print(f"  .bc: {x}")
    if s.series:
        print(f"  series replaced: {len(s.series)}")
    for n in s.notes:
        print(f"  note: {n}")
    print(f"  initialize with {s.toml}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="hecras-bmi-stage", description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def windows(p):
        p.add_argument("--runner", default="auto", help="native (Windows) or parallels (macOS); default auto")
        p.add_argument("--vm", default="Windows 11", help="the Parallels VM (default %(default)r)")
        p.add_argument("--ras", default=RAS_EXE, help="Ras.exe in Windows (default HEC-RAS 7.0.1's)")
        p.add_argument("--timeout", type=float, default=7200, help="seconds for all plans (default %(default)g)")

    def staging(p):
        p.add_argument("--series", type=Path, help="CSV of series for the .bc: time, then one column per key")
        p.add_argument("--engine", default=os.environ.get("HECRAS_ENGINE"),
                       help="HEC's Linux engine folder, to build missing geometry tables once (default "
                            "$HECRAS_ENGINE)")
        p.add_argument("--force", action="store_true", help="replace what an earlier staging left")

    p = sub.add_parser("build", help="copy a project, run its plans in Windows HEC-RAS and stage each")
    p.add_argument("prj", type=Path, help="the project's .prj")
    p.add_argument("out", type=Path, help="stages into <out>/p<plan>; runs in <out>/windows")
    p.add_argument("--plan", action="append", required=True, help="plan number (repeat for more)")
    p.add_argument("--work", type=Path, help="where Windows HEC-RAS runs (default <out>/windows)")
    windows(p)
    staging(p)

    p = sub.add_parser("compute", help="run plans in Windows HEC-RAS (Ras.exe -c), in place")
    p.add_argument("folder", type=Path)
    p.add_argument("project")
    p.add_argument("plans", nargs="+")
    windows(p)

    p = sub.add_parser("stage", help="stage a plan Windows HEC-RAS has run")
    p.add_argument("run", type=Path, help="the folder Windows HEC-RAS ran the plan in")
    p.add_argument("project")
    p.add_argument("plan")
    p.add_argument("out", type=Path)
    staging(p)

    p = sub.add_parser("series", help="list the series of a .bc that --series can replace")
    p.add_argument("bc", type=Path)

    o = ap.parse_args(argv)
    try:
        series = read_series_csv(o.series) if getattr(o, "series", None) else None
        if o.cmd == "build":
            for s in build(o.prj, o.plan, o.out, o.work, series, o.engine, _host(o), o.ras, o.timeout,
                           o.force).values():
                _report(s)
        elif o.cmd == "compute":
            for p, notes in compute(o.folder, o.project, o.plans, _host(o), o.ras, o.timeout).items():
                print(f"plan {p}: done" + "".join(f"\n  note: {n}" for n in notes))
        elif o.cmd == "stage":
            _report(stage(o.run, o.project, o.plan, o.out, series, o.engine, overwrite=o.force))
        else:
            print("\n".join(series_keys(Bc.read(o.bc))))
    except (StageError, GuestError) as e:
        print(f"hecras-bmi-stage: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
