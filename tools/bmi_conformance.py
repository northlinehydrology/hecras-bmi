"""CSDMS's BMI conformance tests (bmi-tester) on HecRasBmi, on a staged model.

    uv run python tools/bmi_conformance.py [baldeagle-1d | baldeagle-2d | path/to/<project>.p##.tmp.hdf]

Runs bmi-tester's stages 1 to 3 (info, time, variables, values and grids) with pytest directly, as
epaswmm-bmi does. Three tests are left out because bmi-tester 0.5.10 doesn't know the `points` grid type
BMI 2.0 defines, which the cross section, flow area and boundary grids are: `test_get_grid_type` checks
against a list without it, and `test_grid_x` and `test_grid_y` size their arrays only for unstructured and
rectilinear grids. The point grids' coordinates are checked in tests/test_bmi.py. No stage calls update(),
so this needs HEC's engine only for a plan without geometry tables.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEFT_OUT = ("test_get_grid_type", "test_grid_x", "test_grid_y")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    arg = argv[0] if argv else "baldeagle-1d"
    import bmi_tester

    if arg.endswith(".tmp.hdf"):
        plan = Path(arg).resolve()
    else:
        models = Path(os.environ.get("HECRAS_BMI_MODELS", ROOT / "work" / "models"))
        plan = next((models / arg).glob("*.p??.tmp.hdf"))
    stem = plan.name.split(".p")[0]
    tests = Path(bmi_tester.__file__).parent / "_tests"
    with tempfile.TemporaryDirectory(prefix="hecras-bmi-conformance-", ignore_cleanup_errors=True) as tmp:
        files = [f.name for f in plan.parent.iterdir() if f.is_file() and f.name.startswith(stem + ".")]
        for f in files:
            shutil.copy2(plan.parent / f, Path(tmp) / f)
        # bmi-tester copies the manifest's files into its own folder before initialize
        env = dict(os.environ, BMITEST_CLASS="hecras_bmi:HecRasBmi", BMITEST_INPUT_FILE=plan.name,
                   BMITEST_MANIFEST="\n".join(files), BMI_VERSION_STRING="2.0")
        env.setdefault("HECRAS_ENGINE", str(ROOT / "work" / "engines" / "7.0.1"))
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
               f"--confcutdir={tests}", f"--rootdir={tests}",
               "-k", " and ".join(f"not {t}" for t in LEFT_OUT),
               *(str(tests / s) for s in ("stage_1", "stage_2", "stage_3"))]
        print(f"bmi-tester {bmi_tester.__version__}, stages 1-3, {plan.name}; left out: {', '.join(LEFT_OUT)}",
              flush=True)
        return subprocess.run(cmd, cwd=tmp, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
