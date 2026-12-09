"""Copy the three files a preprocessed HEC-RAS plan runs from into a model folder.

    uv run python tools/stage_model.py <preprocessed folder> <project> <plan ##> <out folder>

With HECRAS_ENGINE set, the staged plan also gets its geometry tables from HEC's Linux RasGeomPreprocess, so
initialize doesn't build them on every run (minutes for a 1D/2D model).

A plan preprocessed by HEC-RAS on Windows (ras-commander's RasPreprocess, or Compute with "Write
preprocessed files") leaves <project>.p##.tmp.hdf, <project>.b## and <project>.x## beside the project.
Those three are all RasUnsteady reads. The tests look for staged models in $HECRAS_BMI_MODELS
(default work/models):

    baldeagle-1d       HEC's BaldEagle example, plan 01
    baldeagle-2d       BaldEagleCrkMulti2D, plan 03, dam breach off
    baldeagle-1d2d     BaldEagleCrkMulti2D, plan 13, both breaches off
    baldeagle-2d-rain  BaldEagleCrkMulti2D, plan 06 (gridded rain, infiltration), with its Precipitation folder
    mixed-stage        MixedFlow (1D Unsteady Flow Hydraulics), plan 02
    groundwater        GroundwaterInterac (Applications Guide example 22), plan 01
    brushy-ble         FEMA BLE Turkey Creek-Brushy Creek (San Gabriel 12070205, LBSG_504), plan 05, the 1%
                       storm; staged by tools/graft_geometry.py (its terrain isn't public; docs/real-models.md)
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import h5py

from hecras_bmi.engine import Engine


def stage(src: Path, project: str, plan: str, out: Path) -> list[Path]:
    hdf = src / f"{project}.p{plan}.tmp.hdf"
    with h5py.File(hdf, "r") as h:
        geom = h["Plan Data/Plan Information"].attrs["Geometry Filename"].decode().strip()[-2:]
    out.mkdir(parents=True, exist_ok=True)
    files = [hdf, src / f"{project}.b{plan}", src / f"{project}.x{geom}"]
    for f in files:
        shutil.copy2(f, out / f.name)
    with h5py.File(out / hdf.name, "r") as h:
        has_tables = "GeomPreprocess" in h["Geometry"]
    if not has_tables and os.environ.get("HECRAS_ENGINE"):
        Engine(os.environ["HECRAS_ENGINE"]).run(out, project, plan, geom, program="RasGeomPreprocess")
        (out / f"geompre_{plan}.log").unlink(missing_ok=True)
    return [out / f.name for f in files]


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) != 4:
        sys.exit(__doc__)
    for f in stage(Path(a[0]), a[1], a[2], Path(a[3])):
        print(f)
