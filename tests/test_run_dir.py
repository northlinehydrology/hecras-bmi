"""What hecras-bmi deletes: only folders it made.

initialize makes ``run_dir`` anew, and staging replaces what is in its folders with ``overwrite``, so a folder named by
mistake must be refused before anything in it is touched. HEC's engine is only constructed here, never run.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from hecras_bmi import bmi as B
from hecras_bmi import stage as S

DATA = Path(__file__).parent / "data"
PLAN = "BaldEagle.p01.tmp.hdf"
WIN, N = DATA / "projects" / "nutrient-unsteady-win", "WaterQualityExamp"


class _Stub:
    def __init__(self, *args, **kwargs):
        self.path, self.threads = Path("engine"), 1


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """A folder with a staged model and something else the user keeps there."""
    monkeypatch.setattr(B, "Engine", _Stub)
    shutil.copytree(DATA / "models" / "baldeagle-1d", tmp_path / "model")
    (tmp_path / "notes.txt").write_text("mine")
    return tmp_path


def files(folder: Path) -> dict[Path, bytes]:
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def initialize(home: Path, run_dir: str) -> None:
    (home / "c.toml").write_text(f'plan = "model/{PLAN}"\nengine = "engine"\nrun_dir = "{run_dir}"\n')
    m = B.HecRasBmi()
    m.initialize(str(home / "c.toml"))
    m.finalize()


@pytest.mark.parametrize("run_dir", ["model", ".", "model/../model"])
def test_a_run_dir_that_is_or_holds_the_plans_folder_is_refused(home, run_dir):
    before = files(home)
    with pytest.raises(ValueError, match="the plan's folder"):
        initialize(home, run_dir)
    after = files(home)
    after.pop(Path("c.toml"))
    assert after == before


def test_a_folder_hecras_bmi_didnt_make_is_refused(home):
    (home / "results").mkdir()
    (home / "results" / "year.csv").write_text("1,2")
    with pytest.raises(FileExistsError, match="hecras-bmi didn't make it"):
        initialize(home, "results")
    assert (home / "results" / "year.csv").read_text() == "1,2"


@pytest.mark.parametrize("run_dir", ["run", "model/runs/a"])
def test_a_run_folder_is_replaced(home, run_dir):
    run = home / run_dir
    run.mkdir(parents=True)                         # an empty folder is taken
    initialize(home, run_dir)
    (run / "left over").write_text("")
    initialize(home, run_dir)
    assert (run / PLAN).exists() and not (run / "left over").exists()


def test_a_run_folder_of_an_earlier_release_is_replaced(home):
    """Up to 0.13.1 a run folder had no marker; it had the plan HDF's .source.hdf copy."""
    initialize(home, "run")
    (home / "run" / B.MARKER).unlink()
    initialize(home, "run")


def test_a_start_that_failed_can_be_tried_again(home):
    b = home / "model" / "BaldEagle.b01"
    text = b.read_bytes()
    b.unlink()
    with pytest.raises(FileNotFoundError, match="preprocess the plan"):
        initialize(home, "run")
    b.write_bytes(text)
    initialize(home, "run")


def test_staging_onto_the_folder_it_reads_is_refused(tmp_path):
    run = tmp_path / "win"
    shutil.copytree(WIN, run)
    before = files(run)
    with pytest.raises(S.StageError, match="the folder it is staged from"):
        S.stage(run, N, "02", run, overwrite=True)
    assert files(run) == before


def test_a_build_folder_that_holds_the_project_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "compute", lambda *a, **k: pytest.fail("ran HEC-RAS"))
    project = tmp_path / "work" / "project"
    shutil.copytree(DATA / "projects" / "nutrient-unsteady", project)
    before = files(project)
    with pytest.raises(S.StageError, match="holds the project folder"):
        S.build(project / f"{N}.prj", ["02"], tmp_path / "out", work=tmp_path / "work", overwrite=True)
    assert files(project) == before
