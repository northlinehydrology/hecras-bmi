"""The water quality engine's own outputs change no result: a run with the heat terms (pathways), the continuity
summary and output at every step, against the same run without them, both in daily windows through the BMI.

    uv run python scripts/wq_outputs_test.py <plan .p##.tmp.hdf> --days 2 [--step 600] [--runner parallels]

Checks, and prints:
- the state at each window's end is bit-identical with the outputs on and off;
- at the times both share, the per-step series equals the plain run's (temperature bit-identical);
- q_net is the sum of its five parts, and q_solar0 the shortwave the engine used, in W m-2;
- the summary's water in cells equals the sum of the cells' volumes in the binary output at the same time, to
  1e-4 (it prints six digits, and on a few rows the two take their hydraulics a step apart; docs/water-quality.md);
- channel_water__volume and channel_water_surface__area are the last row's.
Exits 1 if any check fails. Needs HEC's Linux engine ($HECRAS_ENGINE) and the Windows water quality engine.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

import numpy as np

from hecras_bmi.bmi import HecRasBmi

PATHWAYS = ["q_net", "q_solar0", "q_longwave_down", "q_longwave_up", "q_latent", "q_sensible"]


def run(plan: Path, days: int, step_s: int, runner: str, work: Path, engine: str, outputs: bool):
    name = "on" if outputs else "off"
    toml = work / f"{name}.toml"
    toml.write_text("\n".join([
        f'plan = "{plan}"', f'engine = "{engine}"', f'run_dir = "{work / name}"', "time_step = 86400",
        "[water_quality]", f"step = {step_s}", f'runner = "{runner}"', "keep_wq = true",
        *([f"pathways = {PATHWAYS!r}".replace("'", '"'), "summary = true", "output_every_step = true"]
          if outputs else []), ""]))
    m = HecRasBmi()
    m.initialize(str(toml))
    states, ends = [], []
    while m.get_current_time() < days * 86400 - 1:
        m.update()
        states.append(m._wq.state.copy())
        ends.append((m.get_value_ptr("channel_water__volume").copy(),
                     m.get_value_ptr("channel_water_surface__area").copy()))
    out = {"states": states, "ends": ends,
           "series": [m.wq_series(k) for k in range(len(m.windows))],
           "hydraulics": [m.wq_hydraulics(k) for k in range(len(m.windows))]}
    if outputs:
        out["pathways"] = [m.wq_pathways(k) for k in range(len(m.windows))]
        out["summary"] = [m.wq_summary(k) for k in range(len(m.windows))]
    m.finalize()
    return out


def main(argv=None) -> int:
    a = argparse.ArgumentParser()
    a.add_argument("plan", type=Path)
    a.add_argument("--days", type=int, default=2)
    a.add_argument("--step", type=int, default=600)
    a.add_argument("--runner", default="auto")
    a.add_argument("--engine", default=os.environ.get("HECRAS_ENGINE"), help="HEC's Linux engine folder")
    a.add_argument("--work", type=Path, help="run folder; default a temporary folder under the plan's")
    o = a.parse_args(argv)
    if not o.engine:
        a.error("no HEC-RAS Linux engine: --engine or HECRAS_ENGINE")
    work = o.work or Path(tempfile.mkdtemp(prefix="wqout-", dir=o.plan.resolve().parent))
    work.mkdir(parents=True, exist_ok=True)
    off = run(o.plan.resolve(), o.days, o.step, o.runner, work, o.engine, False)
    on = run(o.plan.resolve(), o.days, o.step, o.runner, work, o.engine, True)
    ok = True

    same = all(np.array_equal(x, y) for x, y in zip(off["states"], on["states"]))
    print(f"state at each window's end, outputs on vs off: {'bit-identical' if same else 'DIFFERENT'}")
    ok &= same

    for k, ((t0, v0), (t1, v1)) in enumerate(zip(off["series"], on["series"])):
        i0 = {round(t, 3): j for j, t in enumerate(t0)}
        shared = [(i0[round(t, 3)], j) for j, t in enumerate(t1) if round(t, 3) in i0]
        d = max(float(np.abs(v0[a_] - v1[b_]).max()) for a_, b_ in shared)
        print(f"window {k}: temperature, {len(t1)} rows a step against {len(t0)}, at {len(shared)} shared times: "
              f"max |dT| {d:.3g} deg C")
        ok &= d == 0.0 and len(shared) > 0

    for k, (t, p) in enumerate(on["pathways"]):
        parts = p["q_solar0"] + p["q_longwave_down"] + p["q_longwave_up"] + p["q_latent"] + p["q_sensible"]
        d = float(np.abs(parts - p["q_net"]).max())
        print(f"window {k}: q_net - sum of its parts, max {d:.3g} W m-2 over {p['q_net'].size} values; "
              f"q_net from {p['q_net'].min():.4g} to {p['q_net'].max():.4g} W m-2")
        ok &= d < 1e-3 * max(1.0, float(np.abs(p["q_net"]).max()))

    for k, ((ts, s), (th, h)) in enumerate(zip(on["summary"], on["hydraulics"])):
        vol = h["volume"].sum(axis=1)
        at = {round(t, 3): j for j, t in enumerate(th)}
        pairs = [(j, at[round(t, 3)]) for j, t in enumerate(ts) if round(t, 3) in at]
        rel = max(abs(s["cells"][j] - vol[i]) / vol[i] for j, i in pairs)
        print(f"window {k}: summary's water in cells against the sum of the cells' volumes, {len(pairs)} steps: "
              f"max relative difference {rel:.2g}; continuity error from {s['error'].min():.4g} to "
              f"{s['error'].max():.4g} m3 a step")
        ok &= len(pairs) == len(ts) and rel < 1e-4

    for k, ((vol, area), (th, h)) in enumerate(zip(on["ends"], on["hydraulics"])):
        good = np.array_equal(vol, h["volume"][-1]) and np.array_equal(area, h["surface_area"][-1])
        print(f"window {k}: channel_water__volume and _surface__area are the last row's: {good}")
        ok &= good
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
