"""Withdrawals on a lateral, through the BMI: what the water quality engine does with a negative lateral flow.

    uv run python scripts/wq_lateral_signs_test.py <plan .p##.tmp.hdf> --lateral "13.18 - 12.75" [--q -0.05]
        [--runner parallels] [--over 0.80]

On a plan with water quality (HEC's Nutrient model made unsteady: tests/data/wq_nutrient_unsteady.bc02), one day,
fixed 600 s steps, the engine's continuity summary on:

2a. The withdrawal's temperature boundary set to 0 C and to 40 C: if the engine takes heat out at the cell's own
    temperature, the two runs are identical.
2b. The summary books the withdrawal as a lateral outflow, q times the step, a step, on top of the model's own.
2d. With --over Q (m3 s-1, more than the reach carries there): a withdrawal larger than the flow. HEC-RAS and the
    engine are run and their messages reported; nothing is asserted (HEC-RAS 7.0.1 doesn't stop it).

Exits 1 if 2a or 2b fails. Needs HEC's Linux engine ($HECRAS_ENGINE) and the Windows water quality engine.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

import numpy as np

from hecras_bmi.bmi import HecRasBmi

QB, TB = "boundary_water__volume_flow_rate", "boundary_water__temperature"


def run(o, work: Path, name: str, q: float | None, temp: float | None, step: int):
    toml = work / f"{name}.toml"
    toml.write_text("\n".join([
        f'plan = "{o.plan.resolve()}"', f'engine = "{o.engine}"', f'run_dir = "{work / name}"', "time_step = 86400",
        "[water_quality]", f"step = {step}", f'runner = "{o.runner}"', "summary = true", ""]))
    m = HecRasBmi()
    m.initialize(str(toml))
    flows = m.object_ids(m.get_var_grid(QB))
    temps = m.object_ids(m.get_var_grid(TB))
    up, dn = (x.strip() for x in o.lateral.split("-"))
    i = next(k for k, x in enumerate(flows) if f"RS: {up} to {dn}" in x)
    j = next(k for k, x in enumerate(temps) if x.endswith(f"{up} - {dn}"))
    base = m.get_value_ptr(QB)[i]
    if q is not None:
        m.set_value_at_indices(QB, np.array([i]), np.array([q]))
    if temp is not None:
        m.set_value_at_indices(TB, np.array([j]), np.array([temp]))
    m.update()
    T = m.get_value_ptr("channel_water__temperature").copy()
    Q = m.get_value_ptr("channel_water_x-section__volume_flow_rate").copy()
    _, s = m.wq_summary()
    log = (m.run_dir / "wq" / f"{m.project}.wq_msg{m.plan}").read_text(errors="replace")
    ras = "\n".join(p.read_text(errors="replace") for p in (m.run_dir).glob("*.log"))
    m.finalize()
    return {"T": T, "Q": Q, "summary": s, "base": base, "msg": log, "ras": ras}


def main(argv=None) -> int:
    a = argparse.ArgumentParser()
    a.add_argument("plan", type=Path)
    a.add_argument("--lateral", default="13.18 - 12.75", help="a uniform lateral, 'RS up - RS down'")
    a.add_argument("--q", type=float, default=-0.05, help="the withdrawal, m3 s-1 (negative)")
    a.add_argument("--over", type=float, help="2d: a withdrawal larger than the flow, m3 s-1 (positive)")
    a.add_argument("--runner", default="auto")
    a.add_argument("--engine", default=os.environ.get("HECRAS_ENGINE"))
    a.add_argument("--work", type=Path)
    o = a.parse_args(argv)
    if not o.engine:
        a.error("no HEC-RAS Linux engine: --engine or HECRAS_ENGINE")
    work = o.work or Path(tempfile.mkdtemp(prefix="wqsign-", dir=o.plan.resolve().parent))
    work.mkdir(parents=True, exist_ok=True)
    ok = True

    plain = run(o, work, "plain", None, None, 600)
    cold = run(o, work, "w0", o.q, 0.0, 600)
    hot = run(o, work, "w40", o.q, 40.0, 600)
    d = float(np.abs(cold["T"] - hot["T"]).max())
    print(f"2a. withdrawal of {o.q:g} m3 s-1 with its boundary at 0 C and at 40 C: max |dT| {d:.3g} deg C "
          f"({'heat leaves at the cell temperature' if d == 0 else 'the boundary temperature matters'}); "
          f"against the run without it, max |dT| {np.abs(cold['T'] - plain['T']).max():.3g} deg C")
    ok &= d == 0.0

    # 2b: from the second hour on (the first window's first hydraulic row has its laterals at 0, so they ramp in)
    late = slice(6, None)
    out, out0 = cold["summary"]["lateral_out"][late], plain["summary"]["lateral_out"][late]
    want = -o.q * 600
    dif = out - out0
    print(f"2b. lateral outflows a 600 s step: {np.median(out):.6g} m3 with the withdrawal, {np.median(out0):.6g} "
          f"without; the difference {dif.min():.6g} to {dif.max():.6g} m3 against {want:g} "
          f"({-o.q:g} m3 s-1 x 600 s); lateral inflows {np.median(cold['summary']['lateral_in'][late]):.6g} m3")
    ok &= bool(np.allclose(dif, want, rtol=2e-3, atol=0.05))

    if o.over is not None:
        over = run(o, work, "over", -abs(o.over), None, 60)
        s = over["summary"]
        vae = re.findall(r"Overall Volume Accounting Error.*", over["ras"])
        print(f"2d. withdrawal of {-abs(o.over):g} m3 s-1 (60 s steps): HEC-RAS ran; {vae[-1] if vae else 'no volume '
              'accounting line found'}; flow below the lateral at the day's end {over['Q'].min():.4g} m3 s-1 at the "
              f"least; the engine ran, lateral outflows {np.median(s['lateral_out'][60:]):.6g} m3 a step, continuity "
              f"error {s['error'][0]:.4g} m3 in its first step and {s['error'][-1]:.4g} in its last")
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
