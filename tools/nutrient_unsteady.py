"""Make an unsteady variant of HEC's Nutrient Example (HEC-RAS 6.6 example data, "Water Quality/Nutrient Example").

HEC ships one water quality example, and it is steady flow. This keeps its geometry and .w01 (nine constituents,
energy-budget temperature) and adds an unsteady plan (p02) and flow file (u01): a constant 0.75 m3/s inflow at
13.6, uniform laterals of +1, +1 and -1 m3/s where the .w01 has its lateral loads (13.18-12.75, 10.2-9.35,
5.95-5.10), and normal depth (slope 0.0003) downstream; 21-25 Aug 2000. The plan's other settings come from
Bald Eagle Creek's unsteady plan (HEC's 1D unsteady example), less its Bald Eagle output locations.

Run once through Windows HEC-RAS 7.0.1 (Ras.exe -c), it gives Ras.exe's own .bc02 for unsteady hydraulics
(tests/data/wq_nutrient_unsteady.bc02).

    uv run python tools/nutrient_unsteady.py <Nutrient Example folder> <BaldEagle.p01> <out folder>
"""
import re, shutil, sys
from pathlib import Path
src, tmpl, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
if out.exists(): shutil.rmtree(out)
out.mkdir()
for f in src.iterdir():
    if f.suffix.lower() in (".prj", ".g01", ".w01", ".f01", ".p01", ".r01") or f.name.endswith((".g01.hdf", ".w01.hdf")):
        shutil.copy2(f, out / f.name)
N = "WaterQualityExamp"
def rows(v, n):
    s = "".join(f"{x:>8}" for x in [v] * n)
    return "\r\n".join(s[i:i + 80] for i in range(0, len(s), 80))
def bl(rs, rs2=""):
    return (f"Boundary Location=Chester Creek   ,Upstream Reach  ,{rs:<8},{rs2:<8},                ,                ,"
            f"                ,                                ,                                ")
tail = "DSS Path=\r\nUse DSS=False\r\nUse Fixed Start Time=False\r\nFixed Start Date/Time=,\r\n"
u = ["Flow Title=Unsteady Nutrient", "Program Version=6.30", "Use Restart= 0 ",
     bl("13.6"), "Interval=1DAY", "Flow Hydrograph= 5 ", rows(".75", 5), "Stage Hydrograph TW Check=0", tail.rstrip("\r\n"),
     "Is Critical Boundary=False", "Critical Boundary Flow="]
for a, b, q in (("13.18", "12.75", "1"), ("10.2", "9.35", "1"), ("5.95", "5.10", "-1")):
    u += [bl(a, b), "Interval=1DAY", "Uniform Lateral Inflow Hydrograph= 5 ", rows(q, 5), tail.rstrip("\r\n")]
u += [bl("0"), "Friction Slope=0.0003,0", ""]
(out / f"{N}.u01").write_bytes("\r\n".join(u).encode())
# plan p02 from Bald Eagle's unsteady plan, with this project's files, dates and the Nutrient plan's WQ lines
t = tmpl.read_bytes().decode("latin-1").split("\r\n")
nut = (src / f"{N}.p01").read_bytes().decode("latin-1").split("\r\n")
wq = [l for l in nut if l.startswith("WQ ")]
p = []
for l in t:
    if l.startswith("WQ "): continue
    if l.startswith("Plan Title="): l = "Plan Title=Unsteady Nutrient"
    elif l.startswith("Short Identifier="): l = "Short Identifier=UnstNut"
    elif l.startswith("Simulation Date="): l = "Simulation Date=21AUG2000,0000,25AUG2000,0000"
    elif l.startswith("Flow File="): l = "Flow File=u01"
    elif l.startswith("Computation Interval="): l = "Computation Interval=1MIN"
    elif l.startswith("Output Interval="): l = "Output Interval=15MIN"
    elif l.startswith("Instantaneous Interval="): l = "Instantaneous Interval=1HOUR"
    elif l.startswith("UNET ZSATol="): l = "UNET ZSATol= 0.05 "
    elif "Bald Eagle" in l or "Loc Hav" in l: continue
    p.append(l)
p = [x for x in p if x != ""] + wq + [""]
(out / f"{N}.p02").write_bytes("\r\n".join(p).encode("latin-1"))
prj = (out / f"{N}.prj").read_bytes().decode("latin-1")
prj = prj.replace("Current Plan=p01", "Current Plan=p02")
prj = prj.replace("Flow File=f01\r\n", "Flow File=f01\r\nUnsteady File=u01\r\n")
prj = prj.replace("Plan File=p01\r\n", "Plan File=p01\r\nPlan File=p02\r\n")
(out / f"{N}.prj").write_bytes(prj.encode("latin-1"))
print("ok", sorted(f.name for f in out.iterdir()))
