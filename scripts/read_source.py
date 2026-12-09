"""Which copy of a boundary series does RasUnsteady read: the .b file's or the plan HDF's?

For each staged model and series kind, runs the full plan three times: as staged, with the series shifted in the
.b only, and with it shifted in the plan HDF only; then reports where the results moved.

    HECRAS_ENGINE=work/engines/7.0.1 uv run python scripts/read_source.py
"""
import os
import shutil
import sys
from pathlib import Path

import h5py
import numpy as np

from hecras_bmi.engine import Engine
from hecras_bmi.plan import _fields, _format_pairs, find_series, fmt8

TS = "Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series"
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "work" / "read_source"

# model folder, project, plan, geometry, .b kind, HDF group, shift (a factor for gates), result to compare
CASES = [
    ("mixed-stage", "MixedFlow", "02", "01", "stage", "Stage Hydrographs", 1.0, "Cross Sections/Water Surface"),
    ("groundwater", "GroundwaterInterac", "01", "01", "groundwater", "Ground Water Inflows", 3.0,
     "Cross Sections/Flow"),
    ("baldeagle-1d", "BaldEagle", "01", "01", "gate", None, 0.8, "Cross Sections/Water Surface"),
]


def shift_b(text: str, kind: str, dv: float) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    for s in sorted(find_series(lines), key=lambda s: s.count_idx, reverse=True):
        if s.kind != kind:
            continue
        tok = []
        for line in lines[s.count_idx + 1: s.count_idx + 1 + s.data_lines]:
            tok += _fields(line)
        new = (lambda v: v * dv) if kind == "gate" else (lambda v: max(v + dv, 0.0))  # gates scaled
        pairs = [(float(tok[k]), fmt8(new(float(tok[k + 1])))) for k in range(0, 2 * s.n, 2)]
        lines[s.count_idx + 1: s.count_idx + 1 + s.data_lines] = _format_pairs(pairs)
    return "\n".join(lines)


def shift_hdf(path: Path, group: str, dv: float) -> int:
    n = 0
    with h5py.File(path, "r+") as h:
        g = h["Event Conditions/Unsteady/Boundary Conditions"].get(group)
        for ds in (g.values() if g is not None else []):
            a = ds[()]
            a[:, 1] = np.maximum(a[:, 1] + dv, 0)
            ds[...] = a
            n += 1
    return n


def run(case, variant):
    model, proj, plan, geom, kind, group, dv, result = case
    d = OUT / model / variant
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(ROOT / "work" / "models" / model, d)
    b = d / f"{proj}.b{plan}"
    hdf = d / f"{proj}.p{plan}.tmp.hdf"
    if variant == "b":
        b.write_text(shift_b(b.read_text(), kind, dv))
    elif variant == "hdf":
        if not group or not shift_hdf(hdf, group, dv):
            return None
    Engine(os.environ["HECRAS_ENGINE"]).run(d, proj, plan, geom)
    with h5py.File(hdf, "r") as h:
        return h[f"{TS}/{result}"][()].astype(np.float64)


def main():
    for case in CASES if len(sys.argv) < 2 else [c for c in CASES if c[0] in sys.argv[1:]]:
        base = run(case, "base")
        for variant in ("b", "hdf"):
            r = run(case, variant)
            if r is None:
                print(f"{case[0]:14s} {case[4]:12s} {variant:4s} no HDF copy")
                continue
            print(f"{case[0]:14s} {case[4]:12s} {variant:4s} max change in {case[7]}: {np.abs(r - base).max():.4g}")


if __name__ == "__main__":
    sys.exit(main())
