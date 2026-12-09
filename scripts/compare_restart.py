"""Compare the daily restart chain with the unbroken run, hour by hour, at every cross section,
bridge and the dam. Writes work/restart/compare.json and prints a summary.

usage: uv run python scripts/compare_restart.py
"""
import json
from pathlib import Path

import h5py
import numpy as np

import os
OUT = Path(__file__).resolve().parents[1] / "work" / os.environ.get("RESTART_OUT", "restart")
TS = "Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series"
VARS = ["Cross Sections/Water Surface", "Cross Sections/Flow", "Cross Sections/Velocity Channel",
        "Cross Sections/Flow Volume Cumulative"]


def series(f: Path):
    with h5py.File(f, "r") as h:
        t = [s.decode() for s in h[TS + "/Time Date Stamp"][()]]
        out = {v: h[TS + "/" + v][()] for v in VARS}
        h[TS].visititems(lambda n, o: out.__setitem__(n, o[()]) if isinstance(o, h5py.Dataset)
                         and n.startswith(("Bridges/", "Inline Structures/")) else None)
        summ = {k: (v.decode() if isinstance(v, bytes) else float(v)) for k, v in h["Results/Unsteady/Summary"].attrs.items()
                if k in ("Solution", "Maximum WSEL Error")}
        return t, out, summ


def main():
    t_u, u, s_u = series(OUT / "unbroken" / "BaldEagle.p01.tmp.hdf")
    index = {s: i for i, s in enumerate(t_u)}
    days = sorted(OUT.glob("day*"), key=lambda p: int(p.name[3:]))
    chain = {k: np.full_like(v, np.nan, dtype=np.float64) for k, v in u.items()}
    solutions = []
    vol_offset = 0.0
    for d in days:
        t, r, s = series(d / "BaldEagle.p01.tmp.hdf")
        solutions.append(s)
        rows = [index[x] for x in t]
        for k, v in r.items():
            vv = v.astype(np.float64)
            if k.endswith("Flow Volume Cumulative"):
                # cumulative volume restarts at zero each piece: carry the previous piece's end forward
                vv = vv + vol_offset
            chain[k][rows] = vv
        vol_offset = chain["Cross Sections/Flow Volume Cumulative"][rows[-1]]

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
        if k.startswith("Cross Sections/") or v["max_abs_diff"] > 0:
            print(f"{k:55s} max|diff|={v['max_abs_diff']:.6g}  rel={v['max_rel_diff_of_range']:.2e}  "
                  f"rows={v['rows_compared']}  identical={v['identical']}")
    n_struct = sum(1 for k in report["variables"] if not k.startswith("Cross Sections/"))
    n_ident = sum(1 for k, v in report["variables"].items() if not k.startswith("Cross Sections/") and v["identical"])
    print(f"structures: {n_ident}/{n_struct} series identical")
    print("unbroken:", s_u, "| pieces:", {s["Solution"] for s in solutions})


if __name__ == "__main__":
    main()
