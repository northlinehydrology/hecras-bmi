"""A model's own noise floor: run a staged plan's first hours unbroken with every precipitation-hydrograph value
scaled by (1 + eps), no restart, for comparison with the unperturbed unbroken run (docs/real-models.md).

usage: HECRAS_ENGINE=work/engines/7.0.1 uv run python scripts/nudge_rain.py <staged model> <out> <eps> <hours>
e.g.   ... scripts/nudge_rain.py work/models/brushy-ble work/linked/brushy-nudge 1e-6 12
"""
import os, shutil, sys, time
from datetime import datetime, timedelta
from pathlib import Path

import h5py

from hecras_bmi.engine import Engine
from hecras_bmi.plan import Window, patch_b, patch_hdf

M, X, eps, hours = Path(sys.argv[1]), Path(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
tmp_src = next(M.glob("*.p??.tmp.hdf"))
name, plan = tmp_src.name.split(".")[0], tmp_src.name.split(".")[1][1:]
geom = next(M.glob(f"{name}.x??")).suffix[2:]
if X.exists():
    shutil.rmtree(X)
X.mkdir(parents=True)
for f in M.glob(f"{name}.[bx]??"):
    shutil.copy2(f, X / f.name)
src = X / f"{name}.p{plan}.source.hdf"
shutil.copy2(tmp_src, src)
with h5py.File(src, "r") as h:
    v = h["Plan Data/Plan Information"].attrs["Simulation Start Time"]
origin = datetime.strptime((v.decode() if isinstance(v, bytes) else str(v)).strip(), "%d%b%Y %H:%M:%S")
w = Window(origin, origin + timedelta(hours=hours), origin, write_restart=False)
b = X / f"{name}.b{plan}"
b.write_text(patch_b(b.read_text(errors="replace"), w).replace("\r\n", "\n"))
tmp = X / tmp_src.name
shutil.copy2(src, tmp)
patch_hdf(tmp, w, source=src)
P = "Event Conditions/Unsteady/Boundary Conditions/Precipitation Hydrographs"
with h5py.File(tmp, "r+") as t:
    for k in t[P]:
        d = t[P][k][()]
        d[:, 1] = d[:, 1] * (1 + eps)
        t[P][k][...] = d
        print(f"{k}: {len(d)} values scaled by 1 + {eps:g}")
t0 = time.time()
Engine(os.environ["HECRAS_ENGINE"]).run(X, name, plan, geom)
print("ran", round(time.time() - t0), "s")
