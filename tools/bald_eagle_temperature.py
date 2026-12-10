"""Add a water temperature model (energy budget) to HEC's Bald Eagle 1D unsteady example.

usage: uv run python tools/bald_eagle_temperature.py <Bald Eagle project folder> <Nutrient Example folder> <out folder>

The Bald Eagle folder is HEC's "1D Unsteady Flow Hydraulics/Balde Eagle Creek" example; the Nutrient Example is
HEC-RAS 6.6's "Water Quality/Nutrient Example" (tools/fetch_zip_members.py takes it out of HEC's example zip:
https://github.com/HydrologicEngineeringCenter/hec-downloads/releases/download/1.0.33/Example_Projects_6_6.zip).
The result still needs Windows HEC-RAS once, to write the plan's water quality data (docs/water-quality.md).

Written after HEC's 6.6 "Water Quality/Nutrient Example" (.w01 text and .w01.hdf kinetics): water temperature
only, the energy budget library, a diurnal inflow temperature at the upstream boundary, diurnal air
temperature, and constant humidity, cloudiness and wind (shortwave computed from the site).
"""
import math
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

import h5py
import numpy as np

src, ex, out = (Path(a) for a in sys.argv[1:4])
if out.exists():
    shutil.rmtree(out)
shutil.copytree(src, out)

START = datetime(1999, 2, 18)
END = datetime(1999, 2, 24, 5)
EPOCH = datetime(1899, 12, 30)


def serial(t: datetime) -> str:
    d = (t - EPOCH).total_seconds() / 86400
    s = f"{d:.10f}".rstrip("0")
    return s.rjust(16)[:16] if len(s) <= 16 else s[:16]


def table(pairs):
    """(time, value) pairs, 16-character serial days and 8-character values, five pairs a line."""
    lines, cur = [], ""
    for k, (t, v) in enumerate(pairs):
        cur += serial(t) + f"{v:.2f}".rjust(8)
        if k % 5 == 4:
            lines.append(cur)
            cur = ""
    if cur:
        lines.append(cur)
    return lines


hours = [START + timedelta(hours=h) for h in range(int((END - START).total_seconds() // 3600) + 2)]
inflow = [(t, 3.0 + 1.5 * math.sin(2 * math.pi * (t.hour - 10) / 24)) for t in hours]
air = [(t, 2.0 + 5.0 * math.sin(2 * math.pi * (t.hour - 9) / 24)) for t in hours]

UP = "Bald Eagle,Loc Hav,138154.4,,,,,,,"
w = ["WQ   Title=Bald Eagle water temperature",
     "Program Version=6.00",
     "Model Temperature=1",
     "Model Nutrients=0",
     "Model TDG=0",
     "Model Arbitrary=0",
     "Constituent= Water Temperature",
     f"BC={UP}",
     "BC Time Series",
     "Time Series Mode= 1 ",
     "Observed Data=0",
     f"Table Data= {len(inflow)} ",
     *table(inflow),
     "Table Units= 1 ",
     "End Time Series Data",
     "IC Use Restart= 0",
     "Restart Filename= ",
     "Constituent=Water Temperature",
     f"IC={UP}",
     "IC Value=4",
     "Compute Dispersion=0",
     "Dispersion Factor=1",
     f"Dispersion={UP}",
     "Dispersion Value=0",
     "Use Shading=0",
     "Min Cell Length= 100",
     "Met Assignment=0",
     "Met Region=Bald Eagle",
     "Reference Elevation=600",
     "Longitude=77.45",
     "Latitude=41.13",
     "Nearest Meridian=75W",
     "Met Location(Schem Coord)=0.2,0.5",
     "Barometric Pressure Time Series",
     "Time Series Mode= 5 ",
     "Observed Data=0",
     "End Time Series Data",
     "Air Temperature Time Series",
     "Time Series Mode= 1 ",
     "Observed Data=0",
     f"Table Data= {len(air)} ",
     *table(air),
     "Table Units= 1 ",
     "End Time Series Data",
     "Humidity Time Series",
     "Time Series Mode= 4 ",
     "Observed Data=0",
     "Constant Value=3.9",
     "Constant Units= 4 ",
     "End Time Series Data",
     "Short Wave Time Series",
     "Time Series Mode= 5 ",
     "Observed Data=0",
     "End Time Series Data",
     "Short Wave Dust Coef=0.2",
     "Short Wave Interval=10MIN",
     "Cloudiness Time Series",
     "Time Series Mode= 4 ",
     "Observed Data=0",
     "Constant Value=0.62",
     "Constant Units= 1 ",
     "End Time Series Data",
     "Wind Time Series",
     "Time Series Mode= 4 ",
     "Observed Data=0",
     "Constant Value=2",
     "Constant Units= 1 ",
     "End Time Series Data",
     "Wind Non standard gage height=0",
     "Wind Gage Height=",
     "Wind Surface Characteristic= 1 ",
     "Use Bethic Algae = 0",
     ]
(out / "BaldEagle.w01").write_text("\r\n".join(w) + "\r\n")

# kinetics: the example's libraries, with only the energy budget selected
shutil.copy2(ex / "WaterQualityExamp.w01.hdf", out / "BaldEagle.w01.hdf")
with h5py.File(out / "BaldEagle.w01.hdf", "r+") as h:
    for name, g in h["Kinetics Libraries"].items():
        g.attrs["Is Selected"] = np.bytes_("True" if name == "TemperatureEnergyBudget" else "False")

prj = (out / "BaldEagle.prj").read_text().replace("\r\n", "\n").split("\n")
i = next(k for k, l in enumerate(prj) if l.startswith("Unsteady File="))
prj.insert(i + 1, "Water Quality File=w01")
(out / "BaldEagle.prj").write_text("\r\n".join(prj))

p = (out / "BaldEagle.p01").read_text().replace("\r\n", "\n").split("\n")
p = [l for l in p if not l.startswith("Water Quality File=")]
i = next(k for k, l in enumerate(p) if l.startswith("Flow File="))
p.insert(i + 1, "Water Quality File=w01")
sets = {"Run WQNet": "Run WQNet=-1 ", "WQ StartDate": "WQ StartDate=18FEB1999", "WQ StartTime": "WQ StartTime=0000",
        "WQ EndDate": "WQ EndDate=24FEB1999", "WQ EndTime": "WQ EndTime=0500", "WQ Max Comp Step": "WQ Max Comp Step=10MIN",
        "WQ Output Interval": "WQ Output Interval=1HOUR", "WQ Output Selected Increments": "WQ Output Selected Increments= 1 "}
for k, l in enumerate(p):
    key = l.split("=")[0]
    if key in sets:
        p[k] = sets.pop(key)
missing = [k for k in sets if not k.startswith("WQ Start") and not k.startswith("WQ End")]
for k in list(sets):
    p.append(sets.pop(k))
(out / "BaldEagle.p01").write_text("\r\n".join(p))
print("wrote", out, "missing keys appended:", missing)
