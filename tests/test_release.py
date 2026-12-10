"""The version agrees across the files a release changes (CONTRIBUTING.md)."""
import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not (ROOT / "pyproject.toml").exists(),
                    reason="the source tree's files: not here when the wheel is tested alone (publish.yml checks them)")
def test_versions_agree():
    import hecras_bmi
    v = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    assert hecras_bmi.__version__ == v
    assert re.search(rf"^version: {re.escape(v)}$", (ROOT / "CITATION.cff").read_text(), re.M)
