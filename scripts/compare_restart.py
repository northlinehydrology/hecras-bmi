"""Compare the daily restart chain with the unbroken run, hour by hour, at every cross section,
bridge and the dam. Writes work/restart/compare.json and prints a summary.

usage: [CASE=1d|2d] uv run python scripts/compare_restart.py
"""
import json
from pathlib import Path

import h5py
import numpy as np

import os
import sys

sys.path.insert(0, str(Path(__file__).parent))
from restart_test import NAME, OUT, PLAN  # noqa: E402  (CASE picks 1d or 2d)

TS = "Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series"


def series(f: Path):
    """Every time series in the plan's results (cross sections, 2D cells and faces, structures)."""
    with h5py.File(f, "r") as h:
        t = [s.decode() for s in h[TS + "/Time Date Stamp"][()]]
        out = {}
        h[TS].visititems(lambda n, o: out.__setitem__(n, o[()]) if isinstance(o, h5py.Dataset) and o.ndim >= 1
                         and o.shape[0] == len(t) and o.dtype.kind == "f" and n != "Time" else None)
        summ = {k: (v.decode() if isinstance(v, bytes) else float(v)) for k, v in h["Results/Unsteady/Summary"].attrs.items()
                if k in ("Solution", "Maximum WSEL Error")}
        return t, out, summ


def main():
    t_u, u, s_u = series(OUT / "unbroken" / f"{NAME}.p{PLAN}.tmp.hdf")
    index = {s: i for i, s in enumerate(t_u)}
    days = sorted((p for p in OUT.glob("day*") if p.name[3:].isdigit()), key=lambda p: int(p.name[3:]))
    chain = {k: np.full_like(v, np.nan, dtype=np.float64) for k, v in u.items()}
    solutions = []
    vol_offset = {}
    for d in days:
        t, r, s = series(d / f"{NAME}.p{PLAN}.tmp.hdf")
        solutions.append(s)
        rows = [index[x] for x in t]
        # a restarted piece repeats the previous piece's last instant, with velocities and flows not yet computed
        # (they read 0): keep the earlier piece's values there
        first = 0 if solutions == [s] else 1
        rows = rows[first:]
        for k, v in r.items():
            vv = v[first:].astype(np.float64)
            if "Cumulative" in k and first:
                # cumulative series restart at zero each piece: carry the previous piece's end forward
                vv = vv + vol_offset.get(k, 0.0)
            chain[k][rows] = vv
        vol_offset = {k: chain[k][rows[-1]] for k in chain if "Cumulative" in k}

    report = {"unbroken": s_u, "pieces": solutions, "variables": {}}
    for k, ref in u.items():
        ref = ref.astype(np.float64)
        diff = chain[k] - ref
        scale = np.nanmax(np.abs(ref)) or 1.0
        report["variables"][k] = {
            "max_abs_diff": float(np.nanmax(np.abs(diff))),
            "max_rel_diff_of_range": float(np.nanmax(np.abs(diff)) / scale),
            "rows_compared": int(np.isfinite(diff).all(axis=tuple(range(1, diff.ndim))).sum()),
            "identical": bool(np.array_equal(chain[k], ref)),
        }
    (OUT / "compare.json").write_text(json.dumps(report, indent=1))
    for k, v in report["variables"].items():
        if not k.startswith(("Bridges/", "Inline Structures/")):
            print(f"{k:55s} max|diff|={v['max_abs_diff']:.6g}  rel={v['max_rel_diff_of_range']:.2e}  "
                  f"rows={v['rows_compared']}  identical={v['identical']}")
    n_struct = sum(1 for k in report["variables"] if k.startswith(("Bridges/", "Inline Structures/")))
    n_ident = sum(1 for k, v in report["variables"].items() if k.startswith(("Bridges/", "Inline Structures/")) and v["identical"])
    print(f"structures: {n_ident}/{n_struct} series identical")
    print("unbroken:", s_u, "| pieces:", {s["Solution"] for s in solutions})


if __name__ == "__main__":
    main()
