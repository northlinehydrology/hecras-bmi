"""CSDMS's BMI conformance tests (bmi-tester) on HecRasBmi, on a staged model.

    uv run python tools/bmi_conformance.py [baldeagle-1d | baldeagle-2d | path/to/<project>.p##.tmp.hdf]

Runs every stage of bmi-tester (bootstrap, then 1 to 3: info, time, variables, values and grids), nothing left
out, with its unit checks (gimli.units, UDUNITS), from CSDMS's main branch at the commit pinned in pyproject.toml:
the latest release, 0.5.10, predates BMI 2.0's `points` grid type, which the cross section, flow area and boundary
grids are. The bootstrap stage runs one update(), and a plan without geometry tables is preprocessed at each
initialize, so this needs HEC's engine. Staged models are found in $HECRAS_BMI_MODELS (default work/models); the
engine in $HECRAS_ENGINE (default work/engines/7.0.1). BMI_CONFORMANCE_ARGS adds arguments to pytest's.

bmi-tester checks each variable name against CSDMS Standard Names (standard_names 0.2.9), and warns on a name that
isn't one. That check's regular expression backtracks exponentially on a name it doesn't match (2 s at 30
characters, 109 s at 36). It is swapped, for the run, for one that accepts exactly the same names in linear time
(`linear_standard_names`).
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def linear_standard_names() -> None:
    """standard_names' name pattern, written so a name it doesn't match fails in linear time.

    standard_names 0.2.9 writes each half of `<object>__<quantity>` as `[a-z]+(?:[-~_]?[a-zA-Z0-9]+)*`: with the
    separator optional, a run of letters splits between the groups in exponentially many ways, all tried before a
    name fails. `[a-z][a-zA-Z0-9]*(?:[-~_][a-zA-Z0-9]+)*` is the same set of strings (a lowercase letter, then
    letters and digits, any separator followed by at least one of them) with one way to match each. Checked equal on
    every string of up to seven characters over a-, Z, 1, _, -, ~ and : (960,799 strings).
    """
    import standard_names.regex
    import standard_names.standardname

    part = r"[a-z][a-zA-Z0-9]*(?:[-~_][a-zA-Z0-9]+)*"
    pattern = re.compile(rf"^{part}__{part}$")
    standard_names.regex.STANDARD_NAME_REGEX = pattern
    standard_names.standardname.STANDARD_NAME_REGEX = pattern


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    arg = argv[0] if argv else "baldeagle-1d"
    from bmi_tester import __version__
    from bmi_tester.api import check_bmi

    if arg.endswith(".tmp.hdf"):
        plan = Path(arg).resolve()
    else:
        models = Path(os.environ.get("HECRAS_BMI_MODELS", ROOT / "work" / "models"))
        plan = next((models / arg).glob("*.p??.tmp.hdf"))
    stem = plan.name.split(".p")[0]
    os.environ.setdefault("HECRAS_ENGINE", str(ROOT / "work" / "engines" / "7.0.1"))
    linear_standard_names()
    args = ["-q", "-p", "no:cacheprovider", *os.environ.get("BMI_CONFORMANCE_ARGS", "").split()]
    with tempfile.TemporaryDirectory(prefix="hecras-bmi-conformance-", ignore_cleanup_errors=True) as tmp:
        files = [f.name for f in plan.parent.iterdir() if f.is_file() and f.name.startswith(stem + ".")]
        for f in files:
            shutil.copy2(plan.parent / f, Path(tmp) / f)
        # bmi-tester copies the manifest's files into a folder of its own for the tests that stage inputs
        print(f"bmi-tester {__version__}, every stage, {plan.name}", flush=True)
        prev = os.getcwd()
        os.chdir(tmp)
        try:
            return int(check_bmi("hecras_bmi:HecRasBmi", input_file=plan.name, manifest=files, extra_args=args))
        finally:
            os.chdir(prev)


if __name__ == "__main__":
    sys.exit(main())
