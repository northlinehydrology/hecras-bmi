"""Restart test through the BMI: a plan run as one window against the same plan run a day at a time.

    HECRAS_ENGINE=... uv run python scripts/linked_test.py <model folder> [out folder]

Both runs go through HecRasBmi with keep_results, so every result series HEC-RAS writes (cross sections, 2D
cells and faces, storage areas, lateral and inline structures, boundary lines) is compared at every output
instant. A restarted window's first instant repeats the previous window's last one; it is skipped.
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
model = Path(sys.argv[1]).resolve()
out = Path(sys.argv[2] if len(sys.argv) > 2 else Path("work/linked") / model.name).resolve()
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
    if not step:
        m._step = m.get_end_time()
    t = time.time()
    while m.get_current_time() < m.get_end_time():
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
daily, s_daily = run("daily", 86400.0)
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
(out / "compare.json").write_text(json.dumps(report, indent=1))
print(f"unbroken {s_one:.0f} s, daily {s_daily:.0f} s")
for k, v in sorted(report["variables"].items(), key=lambda kv: -kv[1]["rel_to_max"])[:25]:
    print(f"{k[:90]:90s} max|d|={v['max_abs_diff']:.4g} rel={v['rel_to_max']:.1e} same={v['identical_share']:.3f}")
