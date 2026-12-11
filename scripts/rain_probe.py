"""Measure how HEC-RAS assigns a period series (rain) to its computation steps, and check plan.takes_next against it.

The probe is HEC's small 2D rain example (work/models/baldeagle-2d-rain, 18,066 cells) with its gridded rain taken
out and a precipitation hydrograph put on its 2D area instead: a point every 30 s, rates alternating 0.001 and
0.002 in, on a 30 s step with output every step, so each step's rain shows which interval it took. Which interval
a step takes depends only on the times, not the mesh or the rain, so the probe stands in for any model.

  measure: one unbroken run over [0, H] hours; every step's choice against plan.takes_next.
  window:  runs [0, h0] and, from its restart, [h0, h1] through plan.patch_hdf; each step's rain in the window
           against an unbroken run over [0, h1].

usage: HECRAS_ENGINE=work/engines/7.0.1 uv run python scripts/rain_probe.py measure <out> <H>
       HECRAS_ENGINE=work/engines/7.0.1 uv run python scripts/rain_probe.py window <out> <h0> <h1>
"""
import os
import re
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

import h5py
import numpy as np

from hecras_bmi.engine import Engine
from hecras_bmi.plan import Window, patch_b, patch_hdf, rst_name

REPO = Path(__file__).resolve().parents[1]
M = REPO / "work/models/baldeagle-2d-rain"
N, PL, G = "BaldEagleDamBrk", "06", "09"
ORIGIN = datetime(2021, 1, 1)
STEP = 30
TS = "Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series"
RAIN = TS + "/2D Flow Areas/BaldEagleCr/Cell Cumulative Precipitation Depth"
SERIES = "Event Conditions/Unsteady/Boundary Conditions/Precipitation Hydrographs/2D: BaldEagleCr"


def stage(out: Path, h0: float, h1: float, restart_from: Path | None = None) -> Path:
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    shutil.copy2(M / f"{N}.x{G}", out)
    src = out / f"{N}.p{PL}.source.hdf"
    shutil.copy2(M / f"{N}.p{PL}.tmp.hdf", src)
    n = 4 * 3600 * 24 // STEP                                    # three days of 30 s points, and some
    data = np.zeros((n, 2), dtype=np.float32)
    data[:, 0] = (np.arange(1, n + 1) * STEP / 86400).astype(np.float32)
    data[:, 1] = np.where(np.arange(n) % 2 == 0, 0.001, 0.002)
    with h5py.File(src, "r+") as h:
        pi = h["Plan Data/Plan Information"].attrs
        pi["Simulation Start Time"] = np.bytes_("01Jan2021 00:00:00")
        pi["Simulation End Time"] = np.bytes_("04Jan2021 00:00:00")
        pi["Time Window"] = np.bytes_("01Jan2021 00:00:00 to 04Jan2021 00:00:00")
        pi["Computation Time Step Base"] = np.bytes_(f"{STEP}SEC")
        pi["Base Output Interval"] = np.bytes_(f"{STEP}SEC")
        met = h["Event Conditions/Meteorology"]
        for k in list(met.keys()):
            del met[k]
        for k in list(met.attrs):
            del met.attrs[k]
        g = h.require_group("Event Conditions/Unsteady/Boundary Conditions/Precipitation Hydrographs")
        d = g.create_dataset("2D: BaldEagleCr", data=data, maxshape=(None, 2), chunks=True)
        for k, v in {"2D Flow Area": "BaldEagleCr", "Data Type": "PER-CUM", "Interval": "Days",
                     "Start Date": "31Dec2020 2400", "End Date": "03Jan2021 2400"}.items():
            d.attrs[k] = np.bytes_(v)
        d.attrs["Node Index"] = np.int32(1)
        f = h["Event Conditions/Unsteady/Boundary Conditions/Flow Hydrographs/2D: BaldEagleCr BCLine: Upstream Inflow"]
        f.attrs["Start Date"] = np.bytes_("31Dec2020 2400")
        f.attrs["End Date"] = np.bytes_("03Jan2021 2400")
    b = (M / f"{N}.b{PL}").read_text(errors="replace").replace("\r\n", "\n")
    b = re.sub(r"Computation Interval  = \S+", f"Computation Interval  = {STEP}SEC", b)
    b = re.sub(r"Hydrograph Interval   = \S+", f"Hydrograph Interval   = {STEP}SEC", b)
    b = re.sub(r"(Start Date/Time       = ).*", r"\g<1>31Dec2020 2400", b)
    b = re.sub(r"(End Date/Time         = ).*", r"\g<1>03Jan2021 2400", b)
    b = re.sub(r"(F-3.4E\+38 3.4E\+38(?:       F){9}   )\S+", rf"\g<1>{STEP}SEC", b)   # output every step
    rst = rst_name(N, PL, ORIGIN + timedelta(hours=h0)) if restart_from else None
    w = Window(ORIGIN + timedelta(hours=h0), ORIGIN + timedelta(hours=h1), ORIGIN, restart_file=rst)
    (out / f"{N}.b{PL}").write_text(patch_b(b, w))
    shutil.copy2(src, out / f"{N}.p{PL}.tmp.hdf")
    patch_hdf(out / f"{N}.p{PL}.tmp.hdf", w, source=src)
    if restart_from:
        shutil.copy2(restart_from / rst, out / rst)
    Engine(str(Path(os.environ["HECRAS_ENGINE"]).resolve())).run(out, N, PL, G)
    return out / f"{N}.p{PL}.tmp.hdf"


def step_rain(hdf: Path, hours: float) -> np.ndarray:
    with h5py.File(hdf) as h:
        rain = np.diff(h[RAIN][:, 0].astype(np.float64))
    if len(rain) != round(hours * 3600 / STEP):
        # e.g. the probe's 2D area goes unstable on a restart at 1 h, with the inflow just into the mesh; 6 h works
        raise SystemExit(f"{hdf.parent}: the run stopped after {len(rain)} steps (see its compute log)")
    return rain


def main() -> None:
    mode, out = sys.argv[1], Path(sys.argv[2])
    if mode == "measure":
        from hecras_bmi.plan import takes_next
        hours = float(sys.argv[3])
        rain = step_rain(stage(out, 0, hours), hours)
        k = np.arange(1, len(rain) + 1)
        own = np.where(k % 2 == 1, 0.001, 0.002)                    # each 30 s point's depth
        nxt = np.where(k % 2 == 1, 0.002, 0.001)
        took_next = np.abs(rain - nxt) < np.abs(rain - own)
        rule = np.array([takes_next(STEP * int(i)) for i in k])
        print(f"{len(k)} steps, {int(took_next.sum())} took the next interval; plan.takes_next agrees on "
              f"{int((took_next == rule).sum())}")
    else:
        h0, h1 = float(sys.argv[3]), float(sys.argv[4])
        first = stage(out / "first", 0, h0)
        win = step_rain(stage(out / "window", h0, h1, restart_from=first.parent), h1 - h0)
        whole = step_rain(stage(out / "unbroken", 0, h1), h1)[int(h0 * 3600 / STEP):]
        print(f"{len(win)} window steps; largest difference in a step's rain from the unbroken run: "
              f"{np.abs(win - whole).max():.2e} in")


if __name__ == "__main__":
    main()
