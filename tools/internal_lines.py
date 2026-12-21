"""Add internal 2D boundary lines, each with a zero flow hydrograph, to a copy of a HEC-RAS project, for the
withdrawal tests and studies whose geometry has none.

    uv run python tools/internal_lines.py <project folder> <project> <geom ##> <flow ##> <out folder> \\
        "<2D area>|<line name>|x0,y0|x1,y1" ...

Each line is written into the geometry text (``.g##``) as RAS Mapper writes a boundary line (a straight two-point
arc, in the project's coordinates) and given a flow hydrograph of zeros at one hour in the unsteady flow file
(``.u##``), for the plan's whole run; the wrapper sets its flow each window. Windows HEC-RAS then builds the line's
cells when the plan is computed (``hecras-bmi-stage build``): a line wholly inside a 2D area is an internal line.
The project folder isn't changed; the copy's ``.g##.hdf`` and the plan's old results are left for HEC-RAS to rewrite.

The test model baldeagle-2d-line (BaldEagleCrkMulti2D, plan 06) was made with

    uv run python tools/internal_lines.py <BaldEagleCrkMulti2D> BaldEagleDamBrk 09 03 work/l1probe/lines \\
        "BaldEagleCr|Channel Line|1970553,294447|1970447,294553" \\
        "BaldEagleCr|Bank Line|1970855,294145|1970645,294355" \\
        "BaldEagleCr|Creek Line|2008803,322447|2008697,322553"
    uv run hecras-bmi-stage build work/l1probe/lines/BaldEagleDamBrk.prj work/l1probe/lines-stage --plan 06
    (then work/l1probe/lines-stage/p06 copied to work/models/baldeagle-2d-line)

Channel Line lies inside channel cell 17296 (1-2 m deep from the plan's second hour); Bank Line inside bank cell
17338, dry at the plan's start; Creek Line inside channel cell 13336, downstream, in the stretch Basin Ledger's
example links to MODFLOW 6 (its bald_eagle_2d_mf6.toml).
"""

from __future__ import annotations

import math
import re
import shutil
import sys
from pathlib import Path


def _arc(x0: float, y0: float, x1: float, y1: float) -> str:
    f = lambda v: f"{v:16.8f}"[:16]  # noqa: E731 - RAS's 16-character coordinate fields
    return f(x0) + f(y0) + f(x1) + f(y1)


def geometry_block(area: str, name: str, x0: float, y0: float, x1: float, y1: float) -> str:
    if len(name) > 32 or len(area) > 16:
        raise ValueError(f"{area}|{name}: RAS holds a line's name in 32 characters and its area's in 16")
    return (f"BC Line Name={name:<32}\r\nBC Line Storage Area={area:<16}\r\n"
            f"BC Line Start Position= {x0} , {y0} \r\n"
            f"BC Line Middle Position= {(x0 + x1) / 2} , {(y0 + y1) / 2} \r\n"
            f"BC Line End Position= {x1} , {y1} \r\nBC Line Arc= 2 \r\n{_arc(x0, y0, x1, y1)}\r\n"
            "BC Line Text Position= 1.79769313486231E+308 , 1.79769313486231E+308 \r\n")


def flow_block(area: str, name: str, hours: int) -> str:
    vals = ["       0"] * (hours + 1)
    rows = "".join("".join(vals[k:k + 10]) + "\r\n" for k in range(0, len(vals), 10))
    return (f"Boundary Location={'':16},{'':16},{'':8},{'':8},{'':16},{area:<16},{'':16},{name:<32}\r\n"
            f"Interval=1HOUR\r\nFlow Hydrograph= {hours + 1} \r\n{rows}"
            "Stage Hydrograph TW Check=0\r\nDSS Path=\r\nUse DSS=False\r\nUse Fixed Start Time=False\r\n"
            "Fixed Start Date/Time=,\r\nIs Critical Boundary=False\r\nCritical Boundary Flow=\r\n")


def _run_hours(folder: Path, project: str, flow: str) -> int:
    """The longest run of the plans using this flow file, in whole hours."""
    from datetime import datetime
    longest = 0
    for p in folder.glob(f"{project}.p[0-9][0-9]"):
        t = p.read_bytes().decode("latin-1")
        if re.search(rf"^Flow File=u{flow}\s*$", t, re.M) is None:
            continue
        m = re.search(r"^Simulation Date=(\w+),(\d+),(\w+),(\d+)", t, re.M)
        if m:
            fmt = "%d%b%Y%H%M"
            a = datetime.strptime(m[1] + m[2].zfill(4).replace("2400", "2359"), fmt)
            b = datetime.strptime(m[3] + m[4].zfill(4).replace("2400", "2359"), fmt)
            longest = max(longest, math.ceil((b - a).total_seconds() / 3600) + 1)
    if not longest:
        raise ValueError(f"no plan in {folder} uses {project}.u{flow}")
    return longest


def add_lines(src: Path, project: str, geom: str, flow: str, out: Path, lines: list[str]) -> Path:
    if out.exists():
        raise FileExistsError(f"{out} exists")
    shutil.copytree(src, out)
    for p in out.glob(f"{project}.p[0-9][0-9].hdf"):
        p.unlink()
    g, u = out / f"{project}.g{geom}", out / f"{project}.u{flow}"
    gt, ut = g.read_bytes().decode("latin-1"), u.read_bytes().decode("latin-1")
    hours = _run_hours(out, project, flow)
    for spec in lines:
        area, name, a, b = spec.split("|")
        (x0, y0), (x1, y1) = (map(float, a.split(",")), map(float, b.split(",")))
        if f"BC Line Name={name}" in gt:
            raise ValueError(f"{g.name} already has a line {name!r}")
        i = gt.index("LCMann Time=") if "LCMann Time=" in gt else len(gt)
        gt = gt[:i] + geometry_block(area, name, x0, y0, x1, y1) + gt[i:]
        m = re.search(r"^Boundary Location=.*$", ut, re.M)
        i = m.start() if m else len(ut)
        ut = ut[:i] + flow_block(area, name, hours) + ut[i:]
    g.write_bytes(gt.encode("latin-1"))
    u.write_bytes(ut.encode("latin-1"))
    return out


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) < 6:
        sys.exit(__doc__)
    print(add_lines(Path(a[0]), a[1], a[2], a[3], Path(a[4]), a[5:]))
