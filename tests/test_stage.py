"""Staging a freshly built project (hecras_bmi.stage).

tests/data/projects/nutrient-unsteady: the unsteady variant of HEC's Nutrient Example as built
(tools/nutrient_unsteady.py): the project's input files, never run.
tests/data/projects/nutrient-unsteady-win: what Windows HEC-RAS 7.0.1 (Ras.exe -c) wrote for its plan 02, the files
staging reads (.p02.hdf with Windows' results, .b02, .x01); its .bc02 is tests/data/wq_nutrient_unsteady.bc02.

HECRAS_BMI_WIN=1 runs the build end to end in Windows HEC-RAS (a Parallels VM from macOS, about a minute).
"""
from __future__ import annotations

import json
import os
import tomllib
from datetime import timedelta
from pathlib import Path

import h5py
import numpy as np
import pytest

from hecras_bmi import stage as S
from hecras_bmi.windows import WindowsHost
from hecras_bmi.wq import Bc, layout, met_series

DATA = Path(__file__).parent / "data"
PROJECT = DATA / "projects" / "nutrient-unsteady"
WIN = DATA / "projects" / "nutrient-unsteady-win"
BC = DATA / "wq_nutrient_unsteady.bc02"
N = "WaterQualityExamp"
ROOT = Path(__file__).resolve().parents[1]
ENGINE = Path(os.environ.get("HECRAS_ENGINE", ROOT / "work" / "engines" / "7.0.1"))
UP = "Water Temperature at: Chester Creek Upstream Reach 13.6"


@pytest.fixture
def run(tmp_path) -> Path:
    """A folder as Windows HEC-RAS leaves it after running plan 02."""
    d = tmp_path / "win"
    d.mkdir()
    for f in WIN.iterdir():
        # Windows writes CRLF; the repository may hold either
        d.joinpath(f.name).write_bytes(f.read_bytes() if f.suffix == ".hdf" else
                                       f.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    (d / f"{N}.bc02").write_bytes(BC.read_bytes())
    return d


# attributes that name when and where Windows HEC-RAS ran, and the .g##'s file time (a checkout sets it)
_RUN_ATTRS = {("Event Conditions", "Date Processed"), ("Plan Data/Plan Information", "Project Filename"),
              ("Geometry", "Geometry Time")}


def _objects(path: Path) -> dict[str, bytes]:
    """Every dataset's bytes and every attribute (but when and where it ran), by path."""
    out = {}
    with h5py.File(path, "r") as h:
        def visit(name, o):
            out[name] = o[()].tobytes() if isinstance(o, h5py.Dataset) else b""
            for k, v in o.attrs.items():
                if (name, k) not in _RUN_ATTRS:
                    out[f"{name}@{k}"] = repr(v).encode()
        h.visititems(visit)
        out.update({f"@{k}": repr(v).encode() for k, v in h.attrs.items()})
    return out


# ---------------------------------------------------------------- stage

def test_stage_writes_what_initialize_reads(run, tmp_path):
    out = tmp_path / "stage"
    s = S.stage(run, N, "2", out)
    assert s.plan == out / f"{N}.p02.tmp.hdf"
    assert sorted(f.name for f in s.files) == sorted([f"{N}.p02.tmp.hdf", f"{N}.b02", f"{N}.x01", f"{N}.bc02"])
    # the plan HDF is Windows' without its results: every other object as it was
    src, got = _objects(run / f"{N}.p02.hdf"), _objects(s.plan)
    assert "Results" in src and not any(k.startswith("Results") for k in got)
    assert got == {k: v for k, v in src.items() if not k.startswith("Results")}
    with h5py.File(s.plan, "r") as h:
        assert "GeomPreprocess" in h["Geometry"] and "Event Conditions/Water Quality" in h
    # the engine's text files with LF line endings, otherwise as written
    for ext in ("b02", "x01"):
        assert (out / f"{N}.{ext}").read_bytes() == (run / f"{N}.{ext}").read_bytes().replace(b"\r\n", b"\n")
    # the .bc repaired, nothing else changed
    fixed = Bc.read(BC)
    assert s.bc_fixes == fixed.fix() == ["added Step Increment = 1", "Kinetics Update Freq 0 -> 1"]
    assert (out / f"{N}.bc02").read_bytes() == fixed.text().encode("latin-1")
    cfg = tomllib.loads(s.toml.read_text())
    assert cfg == {"plan": f"{N}.p02.tmp.hdf", "water_quality": {"bc": f"{N}.bc02"}}
    rec = json.loads((out / "stage.json").read_text())
    assert rec["plan_hdf"] == f"{N}.p02.hdf" and rec["geometry"] == "g01" and set(rec["files"]) == {
        f.name for f in s.files}
    assert rec["bc_fixes"] == s.bc_fixes and "Results removed" in rec["notes"][0]


def test_stage_without_water_quality(run, tmp_path):
    (run / f"{N}.bc02").unlink()
    s = S.stage(run, N, "02", tmp_path / "stage")
    assert not (tmp_path / "stage" / f"{N}.bc02").exists()
    assert tomllib.loads(s.toml.read_text()) == {"plan": f"{N}.p02.tmp.hdf"}
    with pytest.raises(S.StageError, match="no WaterQualityExamp.bc02"):
        S.stage(run, N, "02", tmp_path / "stage2", series={UP: [(0, 1), (5, 1)]})


def test_stage_takes_a_preprocessed_plan_and_the_kinetics_from_the_run(run, tmp_path):
    # ras-commander's RasPreprocess leaves .p##.tmp.hdf; with an older Windows run beside it, the newer is staged,
    # and the kinetics come from the run when the preprocessed plan lacks them
    tmp = run / f"{N}.p02.tmp.hdf"
    with h5py.File(run / f"{N}.p02.hdf", "r") as a, h5py.File(tmp, "w") as b:
        for k, v in a.attrs.items():
            b.attrs[k] = v
        for k in ("Geometry", "Plan Data", "Event Conditions"):
            a.copy(k, b)
        del b["Event Conditions/Water Quality"]
    os.utime(run / f"{N}.p02.hdf", (1e9, 1e9))
    s = S.stage(run, N, "02", tmp_path / "stage")
    assert json.loads((tmp_path / "stage" / "stage.json").read_text())["plan_hdf"] == tmp.name
    assert "water quality kinetics from WaterQualityExamp.p02.hdf" in s.notes
    with h5py.File(s.plan, "r") as h:
        assert "Event Conditions/Water Quality" in h


def test_stage_errors(run, tmp_path):
    with pytest.raises(S.StageError, match="no WaterQualityExamp.p03.hdf"):
        S.stage(run, N, "03", tmp_path / "a")
    (run / f"{N}.b02").unlink()
    with pytest.raises(S.StageError, match="no WaterQualityExamp.b02"):
        S.stage(run, N, "02", tmp_path / "a")


def test_stage_replaces_only_with_overwrite(run, tmp_path):
    out = tmp_path / "stage"
    out.mkdir()
    (out / "notes.txt").write_text("mine")
    S.stage(run, N, "02", out)                      # other files don't stop it
    (out / f"{N}.p02.rst").write_text("old restart")
    with pytest.raises(S.StageError, match="pass overwrite"):
        S.stage(run, N, "02", out)
    S.stage(run, N, "02", out, overwrite=True)
    assert (out / "notes.txt").read_text() == "mine" and not (out / f"{N}.p02.rst").exists()


@pytest.mark.skipif(not (ENGINE / "RasUnsteady").is_file(), reason=f"no HEC-RAS Linux engine at {ENGINE}")
def test_staged_plan_runs_as_windows_ran_it(run, tmp_path):
    """The staged plan, run by the wrapper on HEC's Linux engine, gives Windows HEC-RAS's own results."""
    from hecras_bmi import HecRasBmi

    s = S.stage(run, N, "02", tmp_path / "stage")
    cfg = tmp_path / "hyd.toml"   # hydraulics only: water quality needs Windows
    cfg.write_text(f'plan = "{s.plan}"\nengine = "{ENGINE}"\nrun_dir = "{tmp_path / "r"}"\ntime_step = 3600\n')
    m = HecRasBmi()
    m.initialize(str(cfg))
    with h5py.File(run / f"{N}.p02.hdf", "r") as h:
        ts = h[S.TIME.rsplit("/", 1)[0]]
        hours = np.round(ts["Time"][()] * 24, 6)
        wse, q = ts["Cross Sections/Water Surface"][()], ts["Cross Sections/Flow"][()]
    try:
        for hour in (24, 48, 96):
            m.update_until(hour * 3600.0)
            k = int(np.flatnonzero(hours == hour)[0])
            assert np.array_equal(m.get_value_ptr("cross_section_water_surface__elevation"), wse[k])
            assert np.array_equal(m.get_value_ptr("cross_section_water__volume_flow_rate"), q[k])
    finally:
        m.finalize()


# ---------------------------------------------------------------- series

@pytest.fixture
def bc() -> Bc:
    b = Bc.read(BC)
    b.fix()
    return b


def test_series_keys(bc):
    keys = S.series_keys(bc)
    lay = layout(bc)
    assert keys[0] == "Ap at: Chester Creek Upstream Reach 13.6" and UP in keys
    assert len(keys) == len(lay.boundaries) + 6 * len(lay.met_names)
    assert f"{lay.met_names[0]}: Air Temperature" in keys
    assert not any(k.startswith("Lateral") for k in keys)


def test_set_series_from_times_in_the_plans_clock(bc):
    start, end = bc.start, float(bc.get("Sim End   (days)"))
    hourly = [(start + timedelta(hours=h), 20 + h / 100) for h in range(-3, int(end * 24) + 2)]
    met = f"{layout(bc).met_names[0]}: Short Wave"
    assert S.set_series(bc, {UP: hourly, met: [(0.0, 0), (end, 0)]}) == [UP, met]
    up = next(s for s in bc.series() if s.label == UP).pairs(bc.lines)
    assert up[0] == (0.0, "20") and up[1] == (pytest.approx(1 / 24, abs=1e-8), "20.01") and len(up) == end * 24 + 2
    assert met_series(bc)[0]["Short Wave"].pairs(bc.lines) == [(0.0, "0"), (end, "0")]


def test_set_series_replaces_several_boundaries(bc):
    end = float(bc.get("Sim End   (days)"))
    keys = [k for k in S.series_keys(bc) if k.startswith("Water Temperature at: ")]
    assert len(keys) == 4   # upstream and three laterals
    hourly = [(h / 24, 10 + h / 100) for h in range(int(end * 24) + 1)]
    S.set_series(bc, {k: hourly if i % 2 else [(0, 5 + i), (end, 5 + i)] for i, k in enumerate(keys)})
    for i, k in enumerate(keys):
        got = next(s for s in bc.series() if s.label == k).pairs(bc.lines)
        want = [(round(d, 8), f"{v:.7g}") for d, v in hourly] if i % 2 else [(0.0, str(5 + i)), (end, str(5 + i))]
        assert got == want


def test_set_series_keeps_the_point_before_the_start(bc):
    end = float(bc.get("Sim End   (days)"))
    S.set_series(bc, {UP: [(-0.5, 18), (0.5, 19), (end, 20)]})
    assert next(s for s in bc.series() if s.label == UP).pairs(bc.lines) == [(-0.5, "18"), (0.5, "19"), (end, "20")]


@pytest.mark.parametrize("pairs, match", [([(0.1, 1), (9, 1)], "days 0.1 to 9"), ([(0, 1), (1, 1)], "days 0 to 1"),
                                          ([], "no points")])
def test_set_series_must_cover_the_run(bc, pairs, match):
    with pytest.raises(S.StageError, match=match):
        S.set_series(bc, {UP: pairs})


def test_set_series_names_the_keys_it_has(bc):
    with pytest.raises(S.StageError, match="Chester Creek Upstream Reach 13.6"):
        S.set_series(bc, {"Water Temperature at: Nowhere": [(0, 1)]})


def test_cli_stages_with_a_series_csv(run, tmp_path, capsys):
    b = Bc.read(BC)
    rows = ["time," + UP] + [f"{b.start + timedelta(hours=h):%Y-%m-%d %H:%M},{15 + h % 24 / 4}" for h in range(6 * 24)]
    (tmp_path / "s.csv").write_text("\n".join(rows) + "\n")
    assert S.main(["stage", str(run), N, "02", str(tmp_path / "st"), "--series", str(tmp_path / "s.csv")]) == 0
    assert "series replaced: 1" in capsys.readouterr().out
    got = Bc.read(tmp_path / "st" / f"{N}.bc02")
    assert next(s for s in got.series() if s.label == UP).pairs(got.lines)[:2] == [(0.0, "15"), (
        pytest.approx(1 / 24, abs=1e-8), "15.25")]
    assert S.main(["series", str(BC)]) == 0
    assert UP in capsys.readouterr().out.splitlines()
    assert S.main(["stage", str(run), N, "02", str(tmp_path / "st")]) == 1
    assert "pass overwrite (--force)" in capsys.readouterr().err


# ---------------------------------------------------------------- compute (Ras.exe), with a stand-in host

class FakeHost(WindowsHost):
    """Runs nothing: puts what Ras.exe would have written into the folder."""

    def __init__(self, write=True, results=True):
        self.runner, self.write, self.results, self.calls = "native", write, results, []

    def run(self, folder, commands, timeout=None, image=None):
        self.calls.append((Path(folder), commands, timeout, image))
        if self.write:
            for f in WIN.iterdir():
                Path(folder, f.name).write_bytes(f.read_bytes())
            Path(folder, f"{N}.bc02").write_bytes(BC.read_bytes())
            if not self.results:
                with h5py.File(Path(folder, f"{N}.p02.hdf"), "r+") as h:
                    del h["Results/Unsteady"]
        return "plan 02 Ras.exe exit 0\n", 0


@pytest.fixture
def project(tmp_path) -> Path:
    d = tmp_path / "project"
    d.mkdir()
    for f in PROJECT.iterdir():
        d.joinpath(f.name).write_bytes(f.read_bytes())
    return d


def test_compute_runs_ras_on_each_plan(project):
    (project / f"{N}.b02").write_text("stale")
    host = FakeHost()
    notes = S.compute(project, N, ["2"], host=host)
    folder, cmds, timeout, image = host.calls[0]
    assert folder == project.resolve() and image == "Ras.exe" and timeout == 7200
    assert f'"{S.RAS_EXE}" -c "{project.resolve()}\\{N}.prj" "{project.resolve()}\\{N}.p02"' in cmds
    assert "stopped on HEC-RAS 7.0.1's .bc fault" in notes["02"][0]
    assert (project / "ras_compute.log").exists()


def test_compute_removes_stale_outputs_and_reports_missing_ones(project):
    (project / f"{N}.b02").write_text("stale")
    with pytest.raises(S.StageError, match=r"wrote no WaterQualityExamp.p02.hdf, WaterQualityExamp.b02"):
        S.compute(project, N, ["02"], host=FakeHost(write=False))
    assert not (project / f"{N}.b02").exists()


def test_compute_stops_on_hydraulics_that_did_not_finish(project):
    with pytest.raises(S.StageError, match="stopped before the plan's end"):
        S.compute(project, N, ["02"], host=FakeHost(results=False))


def test_compute_checks_the_plan_first(project):
    with pytest.raises(S.StageError, match="no plan file WaterQualityExamp.p05"):
        S.compute(project, N, ["05"], host=FakeHost())
    with pytest.raises(S.StageError, match="unsteady flow is off"):   # p01 is HEC's steady plan
        S.compute(project, N, ["01"], host=FakeHost())


def test_build_leaves_the_project_alone(project, tmp_path):
    before = {f.name: f.read_bytes() for f in project.iterdir()}
    got = S.build(project / f"{N}.prj", ["02"], tmp_path / "out", host=FakeHost())
    assert got["02"].folder == tmp_path / "out" / "p02" and (tmp_path / "out" / "windows" / f"{N}.p02.hdf").exists()
    assert {f.name: f.read_bytes() for f in project.iterdir()} == before
    with pytest.raises(S.StageError, match="inside the project folder"):
        S.build(project / f"{N}.prj", ["02"], project / "out", host=FakeHost())


# ---------------------------------------------------------------- end to end, in Windows HEC-RAS

@pytest.mark.skipif(os.environ.get("HECRAS_BMI_WIN") != "1", reason="runs Windows HEC-RAS: set HECRAS_BMI_WIN=1")
def test_build_in_windows_hecras_matches_the_recorded_run(run, tmp_path):
    """Ras.exe on the project as built gives the files staged from the recorded run (the folder must be one the VM
    shares, so this works under the repository's work/)."""
    base = ROOT / "work" / "test-stage" / tmp_path.name
    got = S.build(PROJECT / f"{N}.prj", ["02"], base / "out", overwrite=True)["02"]
    ref = S.stage(run, N, "02", tmp_path / "ref")
    for ext in ("b02", "x01", "bc02"):
        assert (got.folder / f"{N}.{ext}").read_bytes() == (ref.folder / f"{N}.{ext}").read_bytes(), ext
    a, b = _objects(got.plan), _objects(ref.plan)
    assert set(a) == set(b)
    differ = [k for k in a if a[k] != b[k]]
    assert differ == [], differ
