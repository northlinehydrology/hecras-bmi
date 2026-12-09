"""Restart test through the BMI: a plan run as one window against the same plan run a day at a time.

    HECRAS_ENGINE=... uv run python scripts/linked_test.py <model folder> [out folder] [--hours N] [--step H]

--hours runs only the plan's first N hours (for a long 2D plan). --step sets the restarted run's window in
hours (default 24, a day at a time); shorter windows put restarts inside a storm.

Both runs go through HecRasBmi with keep_results, so every result series HEC-RAS writes (cross sections, 2D
cells and faces, storage areas, lateral and inline structures, boundary lines) is compared at every output
instant. A restarted window's first instant repeats the previous window's last one; it is skipped. HEC-RAS's
cumulative series (2D rain, infiltration) start again in each run, so those are compared as each day's increase.
Writes <out>/compare.json and prints the largest differences.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import h5py
import numpy as np

from hecras_bmi import HecRasBmi

TS = "Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series"
args = [a for a in sys.argv[1:]]
def option(name: str, default: float | None) -> float | None:
    if name not in args:
        return default
    k = args.index(name)
    value = float(args[k + 1])
    del args[k: k + 2]
    return value


hours = option("--hours", None)
step_hours = option("--step", 24.0)
model = Path(args[0]).resolve()
out = Path(args[1] if len(args) > 1 else Path("work/linked") / model.name).resolve()
plan = next(model.glob("*.p??.tmp.hdf"))


def run(tag: str, step: float | None):
    cfg = out / f"{tag}.toml"
    out.mkdir(parents=True, exist_ok=True)
    lines = [f'plan = "{plan}"', f'run_dir = "{out / tag}"', "keep_results = true"]
    if step:
        lines.append(f"time_step = {step}")
    cfg.write_text("\n".join(lines) + "\n")
    m = HecRasBmi()
    m.initialize(str(cfg))
    end = min(hours * 3600, m.get_end_time()) if hours else m.get_end_time()
    if not step:
        m._step = end
    t = time.time()
    while m.get_current_time() < end:
        m.update()
        print(f"  {tag}: {m.windows[-1]['end']}  {m.windows[-1]['seconds']:.1f} s", flush=True)
    return m, time.time() - t


def series(f: Path):
    with h5py.File(f, "r") as h:
        t = [s.decode() for s in h[TS + "/Time Date Stamp"][()]]
        d = {}
        h[TS].visititems(lambda n, o: d.__setitem__(n, o[()].astype(np.float64)) if isinstance(o, h5py.Dataset)
                         and o.ndim >= 1 and o.shape[0] == len(t) and o.dtype.kind == "f"
                         and not n.endswith("Time") else None)
        return t, d


one, s_one = run("unbroken", None)
daily, s_daily = run("daily", step_hours * 3600)
t_u, u = series(one.windows[0]["results"])
idx = {s: i for i, s in enumerate(t_u)}
chain = {k: np.full_like(v, np.nan) for k, v in u.items()}
for k_w, w in enumerate(daily.windows):
    t, r = series(w["results"])
    first = 0 if k_w == 0 else 1
    rows = [idx[x] for x in t][first:]
    for k, v in r.items():
        if k in chain:
            chain[k][rows] = v[first:]
report = {"seconds": {"unbroken": round(s_one, 1), "daily": round(s_daily, 1)}, "variables": {}}
for k, ref in u.items():
    if "Cumulative" in k or "Computations" in k:
        continue
    d = np.abs(chain[k] - ref)
    scale = float(np.nanmax(np.abs(ref))) or 1.0
    report["variables"][k] = {"max_abs_diff": float(np.nanmax(d)), "rel_to_max": float(np.nanmax(d)) / scale,
                              "identical_share": float(np.mean(chain[k] == ref))}
# cumulative series: each restarted window's increase against the unbroken run's over the same day
for k, ref in u.items():
    if "Cumulative" not in k or "Computations" in k:
        continue
    worst, scale = 0.0, float(np.nanmax(np.abs(ref))) or 1.0
    for w in daily.windows:
        t, r = series(w["results"])
        if k not in r:
            continue
        a, b = idx[t[0]], idx[t[-1]]
        worst = max(worst, float(np.nanmax(np.abs((r[k][-1] - r[k][0]) - (ref[b] - ref[a])))))
    report["variables"][k + " (window increase)"] = {"max_abs_diff": worst, "rel_to_max": worst / scale,
                                                    "identical_share": float("nan")}
(out / "compare.json").write_text(json.dumps(report, indent=1))
print(f"unbroken {s_one:.0f} s, daily {s_daily:.0f} s")
for k, v in sorted(report["variables"].items(), key=lambda kv: -kv[1]["rel_to_max"])[:25]:
    print(f"{k[:90]:90s} max|d|={v['max_abs_diff']:.4g} rel={v['rel_to_max']:.1e} same={v['identical_share']:.3f}")
