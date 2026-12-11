"""Water quality restart test through the BMI: one unbroken window against daily windows, hydraulics and water
quality both restarted. Prints the largest difference per constituent at the end; exits 1 past the tolerance.

    uv run python scripts/wq_restart_test.py <plan .p##.tmp.hdf> --days 3 [--step 600] [--runner parallels]

The plan's folder holds the preprocessed plan (.tmp.hdf, .b##, .x##) and Ras.exe's .bc## for it
(docs/water-quality.md). Needs HEC's Linux engine ($HECRAS_ENGINE) and the Windows water quality engine.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

from hecras_bmi.bmi import HecRasBmi

TOLERANCE = 1e-5   # deg C: the 8-character initial conditions' rounding (docs/water-quality.md)


def run(plan: Path, days: int, step_s: int, update_s: int, runner: str, work: Path, engine: str,
        kinetics: Path | None = None):
    toml = work / f"w{update_s}.toml"
    toml.write_text("\n".join([
        f'plan = "{plan}"', f'engine = "{engine}"', 'runner = "auto"',
        f'run_dir = "{work / f"run{update_s}"}"', f"time_step = {update_s}",
        "[water_quality]", f"step = {step_s}", f'runner = "{runner}"',
        *([f'kinetics = "{kinetics}"'] if kinetics else []), ""]))
    m = HecRasBmi()
    m.initialize(str(toml))
    while m.get_current_time() < days * 86400 - 1:
        m.update()
    out = (m._wq.names, m._wq.state.copy(), m.get_value_ptr("channel_water__temperature").copy(), m.windows)
    m.finalize()
    return out


def main(argv=None) -> int:
    a = argparse.ArgumentParser()
    a.add_argument("plan", type=Path)
    a.add_argument("--days", type=int, default=3)
    a.add_argument("--step", type=int, default=600)
    a.add_argument("--runner", default="auto")
    a.add_argument("--engine", default=os.environ.get("HECRAS_ENGINE"), help="HEC's Linux engine folder")
    a.add_argument("--kinetics", type=Path, help="the Windows run's .p##.hdf, if the plan lacks the kinetics")
    a.add_argument("--work", type=Path, help="run folder; default a temporary folder under the plan's")
    o = a.parse_args(argv)
    if not o.engine:
        a.error("no HEC-RAS Linux engine: --engine or HECRAS_ENGINE")
    work = o.work or Path(tempfile.mkdtemp(prefix="wqrt-", dir=o.plan.resolve().parent))
    names, whole, tw, _ = run(o.plan.resolve(), o.days, o.step, o.days * 86400, o.runner, work, o.engine, o.kinetics)
    _, daily, td, windows = run(o.plan.resolve(), o.days, o.step, 86400, o.runner, work, o.engine, o.kinetics)
    for k, n in enumerate(names):
        print(f"{n:20s} max |diff| {np.abs(whole[:, k] - daily[:, k]).max():.3g}")
    dt = np.abs(tw - td).max()
    print(f"temperature at day {o.days}: max |dT| {dt:.3g} deg C, mean {np.abs(tw - td).mean():.3g}; "
          f"{len(windows)} daily windows, water quality {sum(w['wq_seconds'] for w in windows):.0f} s")
    return 0 if dt <= TOLERANCE else 1


if __name__ == "__main__":
    sys.exit(main())
