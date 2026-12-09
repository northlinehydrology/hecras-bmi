"""Sensitivity of a restarted day to the restart file's single-precision flows.

Each cross-section record in a HEC-RAS 7.0.1 restart file is
  [f8 water surface][f4 flow][f4 water surface, previous step][f4 flow, previous step][RS 8][river 16][reach 16][RS 8].
This scales every current-step flow by (1 + eps), reruns day 1 from it, and compares with the unperturbed
day 1 and the unbroken run.

usage: PRISTINE=pristine_tight RESTART_OUT=restart_tight uv run python scripts/perturb_restart.py <eps>
"""
import os, re, shutil, struct, sys
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import restart_test as rt  # noqa: E402
from compare_restart import series  # noqa: E402
from hecras_bmi.plan import Window, patch_b, patch_hdf, rst_name  # noqa: E402

eps = float(sys.argv[1])
OUT = rt.OUT
src_rst = OUT / "day0" / rst_name(rt.NAME, rt.PLAN, datetime(1999, 2, 19))
b = bytearray(src_rst.read_bytes())
n = 0
for m in re.finditer(rb"(.{8})Bald Eagle       Loc Hav         (.{8})", bytes(b), re.S):
    o = m.start() - 12  # the f4 flow sits 12 bytes before the RS string
    q, = struct.unpack_from("<f", b, o)
    struct.pack_into("<f", b, o, q * (1 + eps))
    n += 1

d = rt.fresh(OUT / f"day1_eps{eps:g}")
w = Window(datetime(1999, 2, 19), datetime(1999, 2, 20), rt.ORIGIN, True, src_rst.name)
(d / f"{rt.NAME}.b{rt.PLAN}").write_text(patch_b((rt.PRISTINE / f"{rt.NAME}.b{rt.PLAN}").read_text(errors="replace"), w),
                                          errors="replace")
patch_hdf(d / f"{rt.NAME}.p{rt.PLAN}.tmp.hdf", w, source=rt.PRISTINE / f"{rt.NAME}.p{rt.PLAN}.tmp.hdf")
(d / src_rst.name).write_bytes(bytes(b))
rt.solve(d)

t_u, u, _ = series(OUT / "unbroken" / f"{rt.NAME}.p{rt.PLAN}.tmp.hdf")
idx = {s: i for i, s in enumerate(t_u)}
t1, base, _ = series(OUT / "day1" / f"{rt.NAME}.p{rt.PLAN}.tmp.hdf")
t2, pert, _ = series(d / f"{rt.NAME}.p{rt.PLAN}.tmp.hdf")
rows = [idx[x] for x in t1][1:]
k = "Cross Sections/Flow"
print(f"eps={eps:g} ({n} flows scaled)")
print(f"  day1 vs unbroken:            max|dQ|={np.abs(base[k][1:] - u[k][rows]).max():.3f}")
print(f"  perturbed day1 vs unbroken:  max|dQ|={np.abs(pert[k][1:] - u[k][rows]).max():.3f}")
print(f"  perturbed vs day1:           max|dQ|={np.abs(pert[k][1:] - base[k][1:]).max():.3f}")
