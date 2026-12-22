"""A lateral inflow set through the BMI reaches both HEC-RAS engines: the Saline-Raisin study's construction dewatering.

The study (github.com/northlinehydrology/saline-raisin-study, BSD-3) models 18.9 km of the Saline River in SI units
with water temperature. Its plan 03 is plan 01 with one change: 0.04296 m3/s of construction dewatering at 11 C on
the lateral 18247 to 18097, written into the unsteady flow file, so Ras.exe put it into the .b03 (as 1.517118 cfs)
and the .bc03 (as 0.04296 m3/s). This runs, in daily windows:

- plan 03 as staged: the reference;
- plan 01 with the same flow set on that lateral through ``boundary_water__volume_flow_rate``;
- plan 01 as staged (no dewatering).

hecras-bmi 0.4.0 wrote the flow into the .b## only, and in the plan's units: HEC-RAS took 0.0012166 m3/s, and the
water quality engine, which reads a lateral's inflow from the .bc##, none (the reach within 0.04 C of the
baseline, against 2.5 C cooler). With both fixed the two runs agree at every hour and cell to the .bc##'s rounding
of the flow, and the cell below the outfall is far cooler than plan 01's own. Prints the differences; exits 1 past
the tolerance.

    uv run python scripts/saline_lateral_test.py <study>/data/ras/stage --days 3 [--work <folder under home>]

``stage`` holds the study's staged plans (``p01/``, ``p03/``: each .tmp.hdf, .b##, .x01 and .bc##). Needs HEC's
Linux engine ($HECRAS_ENGINE) and the Windows water quality engine (a Parallels VM from macOS).
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

from hecras_bmi.bmi import HecRasBmi

QB = "boundary_water__volume_flow_rate"
LATERAL = "River: Saline River  Reach: Campus-Maple  RS: 18247 to 18097"
BELOW = "Saline River/Campus-Maple/18097 - 17947"   # the water quality cell below the dewatering lateral
TOLERANCE = 1e-3   # deg C: plan 03's .bc## holds 0.04296, the BMI writes the .b##'s 1.517118 cfs, 0.04295991 m3/s


def run(stage: Path, plan: str, days: int, work: Path, engine: str, flow: float | None = None):
    work.mkdir(parents=True, exist_ok=True)
    toml = work / f"p{plan}.toml"
    toml.write_text("\n".join([
        f'plan = "{stage / f"p{plan}" / f"Saline.p{plan}.tmp.hdf"}"', f'engine = "{engine}"', 'runner = "auto"',
        f'run_dir = "{work / f"run{plan}"}"', "time_step = 86400",
        "[water_quality]", f'bc = "{stage / f"p{plan}" / f"Saline.bc{plan}"}"', "step = 60", "keep_wq = true", ""]))
    m = HecRasBmi()
    m.initialize(str(toml))
    k = m.object_ids(m.get_var_grid(QB)).index(LATERAL)
    own = float(m.get_value_ptr(QB)[k])
    if flow is not None:
        m.set_value_at_indices(QB, np.array([k]), np.array([flow]))
    taken = float(m.get_value_ptr(QB)[k])
    vol = []
    for _ in range(days):
        m.update()
        vol.append(float(m.get_value_ptr("boundary_water__last-update_time_integral_of_volume_flow_rate")[k]))
    t = np.concatenate([m.wq_series(w)[0] for w in range(len(m.windows))])
    v = np.vstack([m.wq_series(w)[1] for w in range(len(m.windows))])
    cells = m.object_ids(m.get_var_grid("channel_water__temperature"))
    m.finalize()
    return own, taken, vol, t, v, cells


def main(argv=None) -> int:
    a = argparse.ArgumentParser()
    a.add_argument("stage", type=Path, help="the study's data/ras/stage (p01/, p03/)")
    a.add_argument("--days", type=int, default=3)
    a.add_argument("--engine", default=os.environ.get("HECRAS_ENGINE"), help="HEC's Linux engine folder")
    a.add_argument("--work", type=Path, help="run folder under the home folder (the VM shares it)")
    o = a.parse_args(argv)
    if not o.engine:
        raise SystemExit("no engine: pass --engine or set HECRAS_ENGINE")
    work = o.work or Path(tempfile.mkdtemp(prefix="saline-lateral-", dir=Path.home() / ".cache"))
    work.mkdir(parents=True, exist_ok=True)
    stage = o.stage.resolve()
    q3, _, vol3, t3, v3, cells = run(stage, "03", o.days, work, o.engine)
    q1, taken, vol1, t1, v1, _ = run(stage, "01", o.days, work, o.engine, flow=q3)
    *_, v0, _ = run(stage, "01", o.days, work / "base", o.engine)
    print(f"plan 03's own dewatering: {q3!r} m3/s; plan 01's lateral: {q1!r}, set to {taken!r} m3/s")
    print(f"water through the lateral each day: plan 03 {vol3}, plan 01 through the BMI {vol1} m3")
    ok = q1 == 0.0 and abs(q3 - 0.04296) < 1e-6 and taken == q3 and np.allclose(vol1, vol3, rtol=1e-12)
    d = np.abs(v1 - v3)
    c = cells.index(BELOW)
    print(f"hourly temperature, plan 01 + BMI vs plan 03: largest {d.max():.2e} C, mean {d.mean():.2e} C "
          f"({len(t1)} hours x {len(cells)} cells)")
    cool = v0[:, c] - v1[:, c]
    print(f"the cell below the lateral, against plan 01's own: {cool.mean():.3f} C cooler on average "
          f"({cool.min():.3f} to {cool.max():.3f})")
    ok = ok and np.array_equal(t1, t3) and d.max() <= TOLERANCE and cool.mean() > 1.0
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
