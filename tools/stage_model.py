"""Stage a preprocessed HEC-RAS plan into a model folder (hecras_bmi.stage, with the test models' names).

    uv run python tools/stage_model.py <preprocessed folder> <project> <plan ##> <out folder>

With HECRAS_ENGINE set, the staged plan also gets its geometry tables from HEC's Linux RasGeomPreprocess, so
initialize doesn't build them on every run (minutes for a 1D/2D model). For a project built from scratch, which
Windows HEC-RAS hasn't run yet, use ``hecras-bmi-stage build`` (docs/staging.md).

A plan preprocessed by HEC-RAS on Windows (ras-commander's RasPreprocess, or Compute with "Write
preprocessed files") leaves <project>.p##.tmp.hdf, <project>.b## and <project>.x## beside the project.
Those three are all RasUnsteady reads. The tests look for staged models in $HECRAS_BMI_MODELS
(default work/models):

    baldeagle-1d       HEC's BaldEagle example, plan 01
    baldeagle-2d       BaldEagleCrkMulti2D, plan 03, dam breach off
    baldeagle-1d2d     BaldEagleCrkMulti2D, plan 13, both breaches off
    baldeagle-2d-rain  BaldEagleCrkMulti2D, plan 06 (gridded rain, infiltration), with its Precipitation folder
    baldeagle-2d-line  BaldEagleCrkMulti2D, plan 06, with three internal lines added by tools/internal_lines.py
    mixed-stage        MixedFlow (1D Unsteady Flow Hydraulics), plan 02
    groundwater        GroundwaterInterac (Applications Guide example 22), plan 01
    brushy-ble         FEMA BLE Turkey Creek-Brushy Creek (San Gabriel 12070205, LBSG_504), plan 05, the 1%
                       storm; staged by tools/graft_geometry.py (its terrain isn't public; docs/real-models.md)
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from hecras_bmi.stage import Staged
from hecras_bmi.stage import stage as _stage


def stage(src: Path, project: str, plan: str, out: Path) -> list[Path]:
    s: Staged = _stage(src, project, plan, out, engine=os.environ.get("HECRAS_ENGINE"), overwrite=True)
    return s.files


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) != 4:
        sys.exit(__doc__)
    for f in stage(Path(a[0]), a[1], a[2], Path(a[3])):
        print(f)
