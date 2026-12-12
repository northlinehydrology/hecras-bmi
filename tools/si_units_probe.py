"""Find the units Ras.exe 7.0.1 writes into an SI plan's .b## and .bc##, from HEC's Nutrient Example made unsteady.

The project as `tools/nutrient_unsteady.py` builds it (`tests/data/projects/nutrient-unsteady`) is SI. This copies it
and rewrites its unsteady flow file (u01) so that the plan (p02) has one of each 1D boundary a .b## holds, each with
values that are easy to find after Ras.exe has converted them:

- the upstream flow hydrograph at 13.6: 0.75 m3/s, with an initial flow of 0.75 m3/s there;
- a point lateral inflow at 8.5: 0.5 m3/s;
- the three uniform laterals as before (+1, +1, -1 m3/s);
- a groundwater interflow on 4.25 to 3.4: a stage of 1641.0 m, Darcy K 0.1 m/hour (2.4 m/day), distance 3 m;
- a downstream stage hydrograph at 0 instead of normal depth: 1631.0 m.

Then it runs the plan in Windows HEC-RAS (``Ras.exe -c``, through ``hecras_bmi.stage.compute``) and prints each
boundary's lines in the .b02 and the lateral series of the .bc02. docs/hecras-notes.md ("Units in the .b##") has
what it found.

    uv run python tools/si_units_probe.py <out folder under the home folder>
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
N = "WaterQualityExamp"


def loc(rs: str, rs2: str = "") -> str:
    return (f"Boundary Location=Chester Creek   ,Upstream Reach  ,{rs:<8},{rs2:<8},                ,                ,"
            f"                ,                                ,                                ")


def rows(v: str, n: int) -> str:
    s = "".join(f"{v:>8}" for _ in range(n))
    return "\r\n".join(s[i:i + 80] for i in range(0, len(s), 80))


TAIL = ["DSS Path=", "Use DSS=False", "Use Fixed Start Time=False", "Fixed Start Date/Time=,"]


def flow_file() -> str:
    u = ["Flow Title=SI units probe", "Program Version=6.30", "Use Restart= 0 ",
         "Initial Flow Loc=Chester Creek   ,Upstream Reach  ,13.6    ,0.75",
         loc("13.6"), "Interval=1DAY", "Flow Hydrograph= 5 ", rows(".75", 5), "Stage Hydrograph TW Check=0", *TAIL,
         "Is Critical Boundary=False", "Critical Boundary Flow="]
    for a, b, q in (("13.18", "12.75", "1"), ("10.2", "9.35", "1"), ("5.95", "5.10", "-1")):
        u += [loc(a, b), "Interval=1DAY", "Uniform Lateral Inflow Hydrograph= 5 ", rows(q, 5), *TAIL]
    u += [loc("8.5"), "Interval=1DAY", "Lateral Inflow Hydrograph= 5 ", rows(".5", 5), *TAIL,
          "Is Critical Boundary=False", "Critical Boundary Flow="]
    u += [loc("4.25", "3.4"), "Interval=1DAY", "Ground Water Interflow= 5 ", rows("1641", 5),
          "Ground Water Darcy K=0.1", "Ground Water Darcy K/day=2.4", "Ground Water Darcy Distance=3", *TAIL,
          "Is Critical Boundary=False", "Critical Boundary Flow="]
    u += [loc("0"), "Interval=1DAY", "Stage Hydrograph= 5 ", rows("1631", 5), *TAIL, ""]
    return "\r\n".join(u)


def wq_file(text: str) -> str:
    """The .w01 with each constituent's boundary at 13.18 copied to the point lateral at 8.5 (Ras.exe stops on a
    lateral with no water quality boundary)."""
    lines = text.split("\r\n")
    out, i = [], 0
    while i < len(lines):
        out.append(lines[i])
        if lines[i].startswith("BC=Chester Creek,Upstream Reach,13.18,"):
            j = i + 1
            while not lines[j].startswith("End Time Series Data"):
                j += 1
            out += lines[i + 1:j + 1]
            out.append("BC=Chester Creek,Upstream Reach,8.5,,,,,,,")
            out += lines[i + 1:j + 1]
            i = j + 1
            continue
        i += 1
    return "\r\n".join(out)


def main(out: Path) -> None:
    from hecras_bmi.stage import compute
    from hecras_bmi.wq import Bc

    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "tests" / "data" / "projects" / "nutrient-unsteady", out)
    (out / f"{N}.u01").write_bytes(flow_file().encode("latin-1"))
    w = out / f"{N}.w01"
    w.write_bytes(wq_file(w.read_bytes().decode("latin-1")).encode("latin-1"))
    print(compute(out, N, ["02"]))
    b = (out / f"{N}.b02").read_bytes().decode("latin-1").replace("\r\n", "\n").split("\n")
    keys = ("Initial Conditions Flow", "Hydrograph", "Lateral Inflow", "Ground Water", "Stage", "Tolerance")
    for i, line in enumerate(b):
        if any(k in line for k in keys):
            print("\n".join(b[i:i + 4]))
            print("--")
    bc = Bc.read(out / f"{N}.bc02")
    for s in bc.series():
        if s.label.startswith("Lateral"):
            print(s.label, s.pairs(bc.lines)[:2])


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
