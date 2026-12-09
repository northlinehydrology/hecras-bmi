"""Copy the three files a preprocessed HEC-RAS plan runs from into a model folder.

    uv run python tools/stage_model.py <preprocessed folder> <project> <plan ##> <out folder>

A plan preprocessed by HEC-RAS on Windows (ras-commander's RasPreprocess, or Compute with "Write
preprocessed files") leaves <project>.p##.tmp.hdf, <project>.b## and <project>.x## beside the project.
Those three are all RasUnsteady reads. The tests look for staged models in $HECRAS_BMI_MODELS
(default work/models): baldeagle-1d (HEC's BaldEagle example, plan 01) and baldeagle-2d
(HEC's BaldEagleCrkMulti2D example, plan 03, dam breach off).
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import h5py


def stage(src: Path, project: str, plan: str, out: Path) -> list[Path]:
    hdf = src / f"{project}.p{plan}.tmp.hdf"
    with h5py.File(hdf, "r") as h:
        geom = h["Plan Data/Plan Information"].attrs["Geometry Filename"].decode().strip()[-2:]
    out.mkdir(parents=True, exist_ok=True)
    files = [hdf, src / f"{project}.b{plan}", src / f"{project}.x{geom}"]
    for f in files:
        shutil.copy2(f, out / f.name)
    return [out / f.name for f in files]


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) != 4:
        sys.exit(__doc__)
    for f in stage(Path(a[0]), a[1], a[2], Path(a[3])):
        print(f)
