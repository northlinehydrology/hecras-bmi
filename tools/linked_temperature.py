"""Add water temperature (energy budget) to HEC's linked 1D/2D Bald Eagle plan (p13, "PMF with Multi 2D Areas").

usage: uv run python tools/linked_temperature.py <Bald Eagle dam break project folder> <Nutrient Example folder> <out>

The project folder is HEC's "Bald Eagle Creek Example Dam Break Study" (BaldEagleDamBrk.prj, the plan p13 with
geometry g06 and unsteady flow u07: a 1D river linked by lateral structures to 2D areas and storage areas). The
Nutrient Example is HEC-RAS 6.6's "Water Quality/Nutrient Example", for its kinetics (.w01.hdf). The result is run
once in Windows HEC-RAS (``hecras-bmi-stage compute <out> BaldEagleDamBrk 13``) to see whether HEC-RAS 7.0.1's water
quality runs on a plan with 2D areas (docs/water-quality.md, "Plans with 2D areas").

The simulation is cut to its first day. Water temperature only, as tools/bald_eagle_temperature.py: a diurnal
temperature at the upstream inflow and at each lateral inflow, diurnal air temperature, constant humidity,
cloudiness and wind, shortwave computed from the site.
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

P = "BaldEagleDamBrk"
START = datetime(1999, 1, 1, 12)
END = datetime(1999, 1, 2, 12)
EPOCH = datetime(1899, 12, 30)


def serial(t: datetime) -> str:
    s = f"{(t - EPOCH).total_seconds() / 86400:.10f}".rstrip("0")
    return s.rjust(16)[:16] if len(s) <= 16 else s[:16]


def table(pairs):
    lines, cur = [], ""
    for k, (t, v) in enumerate(pairs):
        cur += serial(t) + f"{v:.2f}".rjust(8)
        if k % 5 == 4:
            lines.append(cur)
            cur = ""
    return lines + ([cur] if cur else [])


hours = [START + timedelta(hours=h) for h in range(int((END - START).total_seconds() // 3600) + 2)]
water = [(t, 3.0 + 1.5 * math.sin(2 * math.pi * (t.hour - 10) / 24)) for t in hours]
air = [(t, 2.0 + 5.0 * math.sin(2 * math.pi * (t.hour - 9) / 24)) for t in hours]


def series(pairs):
    return ["BC Time Series", "Time Series Mode= 1 ", "Observed Data=0", f"Table Data= {len(pairs)} ",
            *table(pairs), "Table Units= 1 ", "End Time Series Data"]


RIVER = "Bald Eagle Cr.,Lock Haven"
UP = f"{RIVER},137520,,,,,,,"
# the u07's inflows: the upstream hydrograph and the point and uniform laterals
INFLOWS = ["137520", "28519", "1", "136948", "80720", "76865", "67130", "66041"]
w = ["WQ   Title=Bald Eagle linked 1D/2D water temperature", "Program Version=6.00", "Model Temperature=1",
     "Model Nutrients=0", "Model TDG=0", "Model Arbitrary=0", "Constituent= Water Temperature"]
for rs in INFLOWS:
    w += [f"BC={RIVER},{rs},,,,,,,", *series(water)]
w += ["IC Use Restart= 0", "Restart Filename= ", "Constituent=Water Temperature", f"IC={UP}", "IC Value=4",
      "Compute Dispersion=0", "Dispersion Factor=1", f"Dispersion={UP}", "Dispersion Value=0", "Use Shading=0",
      "Min Cell Length= 100", "Met Assignment=0", "Met Region=Bald Eagle", "Reference Elevation=600",
      "Longitude=77.45", "Latitude=41.13", "Nearest Meridian=75W", "Met Location(Schem Coord)=0.2,0.5",
      "Barometric Pressure Time Series", "Time Series Mode= 5 ", "Observed Data=0", "End Time Series Data",
      "Air Temperature Time Series", "Time Series Mode= 1 ", "Observed Data=0", f"Table Data= {len(air)} ",
      *table(air), "Table Units= 1 ", "End Time Series Data",
      "Humidity Time Series", "Time Series Mode= 4 ", "Observed Data=0", "Constant Value=3.9", "Constant Units= 4 ",
      "End Time Series Data", "Short Wave Time Series", "Time Series Mode= 5 ", "Observed Data=0",
      "End Time Series Data", "Short Wave Dust Coef=0.2", "Short Wave Interval=10MIN",
      "Cloudiness Time Series", "Time Series Mode= 4 ", "Observed Data=0", "Constant Value=0.62", "Constant Units= 1 ",
      "End Time Series Data", "Wind Time Series", "Time Series Mode= 4 ", "Observed Data=0", "Constant Value=2",
      "Constant Units= 1 ", "End Time Series Data", "Wind Non standard gage height=0", "Wind Gage Height=",
      "Wind Surface Characteristic= 1 ", "Use Bethic Algae = 0"]
(out / f"{P}.w01").write_text("\r\n".join(w) + "\r\n")

shutil.copy2(ex / "WaterQualityExamp.w01.hdf", out / f"{P}.w01.hdf")
with h5py.File(out / f"{P}.w01.hdf", "r+") as h:
    for name, g in h["Kinetics Libraries"].items():
        g.attrs["Is Selected"] = np.bytes_("True" if name == "TemperatureEnergyBudget" else "False")

prj = (out / f"{P}.prj").read_text().replace("\r\n", "\n").split("\n")
prj = [l for l in prj if not l.startswith("Water Quality File=")]
i = max(k for k, l in enumerate(prj) if l.startswith("Unsteady File="))
prj.insert(i + 1, "Water Quality File=w01")
(out / f"{P}.prj").write_text("\r\n".join(prj))

p = (out / f"{P}.p13").read_text().replace("\r\n", "\n").split("\n")
p = [l for l in p if not l.startswith("Water Quality File=")]
p[next(k for k, l in enumerate(p) if l.startswith("Simulation Date="))] = "Simulation Date=01JAN1999,1200,02JAN1999,1200"
p.insert(next(k for k, l in enumerate(p) if l.startswith("Flow File=")) + 1, "Water Quality File=w01")
sets = {"Run WQNet": "Run WQNet=-1 ", "WQ Max Comp Step": "WQ Max Comp Step=10MIN",
        "WQ Output Interval": "WQ Output Interval=1HOUR", "WQ Output Selected Increments": "WQ Output Selected Increments= 1 ",
        "WQ StartDate": "WQ StartDate=01JAN1999", "WQ StartTime": "WQ StartTime=1200",
        "WQ EndDate": "WQ EndDate=02JAN1999", "WQ EndTime": "WQ EndTime=1200"}
for k, l in enumerate(p):
    key = l.split("=")[0]
    if key in sets:
        p[k] = sets.pop(key)
p += list(sets.values())
(out / f"{P}.p13").write_text("\r\n".join(p))
print("wrote", out)
