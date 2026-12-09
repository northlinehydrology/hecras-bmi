"""Fixtures: HEC's Linux engine and the staged example models (tools/stage_model.py).

Tests that run HEC-RAS need the engine ($HECRAS_ENGINE, default work/engines/7.0.1) and the models
($HECRAS_BMI_MODELS, default work/models); without them they are skipped. 2D runs take minutes and are
marked slow: set HECRAS_BMI_SLOW=1 to run them.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENGINE = Path(os.environ.get("HECRAS_ENGINE", ROOT / "work" / "engines" / "7.0.1"))
MODELS = Path(os.environ.get("HECRAS_BMI_MODELS", ROOT / "work" / "models"))


def pytest_collection_modifyitems(config, items):
    if os.environ.get("HECRAS_BMI_SLOW") == "1":
        return
    skip = pytest.mark.skip(reason="slow (a 2D run): set HECRAS_BMI_SLOW=1")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)


def _plan(name: str) -> Path:
    if not (ENGINE / "RasUnsteady").is_file():
        pytest.skip(f"no HEC-RAS Linux engine at {ENGINE} (set HECRAS_ENGINE)")
    found = sorted((MODELS / name).glob("*.p??.tmp.hdf"))
    if not found:
        pytest.skip(f"model {name} not staged in {MODELS} (tools/stage_model.py)")
    return found[0]


@pytest.fixture
def make_bmi(tmp_path):
    """make_bmi("baldeagle-1d", time_step=...) -> an initialized HecRasBmi running in tmp_path."""
    from hecras_bmi import HecRasBmi

    made = []

    def make(name: str, **cfg):
        plan = _plan(name)
        lines = [f'plan = "{plan}"', f'engine = "{ENGINE}"', f'run_dir = "{tmp_path / f"run{len(made)}"}"']
        lines += [f"{k} = {v!r}" for k, v in cfg.items()]
        toml = tmp_path / f"cfg{len(made)}.toml"
        toml.write_text("\n".join(lines) + "\n")
        m = HecRasBmi()
        m.initialize(str(toml))
        made.append(m)
        return m

    yield make
    for m in made:
        m.finalize()
