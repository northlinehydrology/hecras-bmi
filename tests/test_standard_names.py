"""docs/standard-names.md against the BMI: every name it can return, its units and role, and its CSDMS status.

The names come from the BMI itself, initialized on the staged models in tests/data/models (and those in
$HECRAS_BMI_MODELS, where staged) with HEC's engines stubbed out: initialize reads a preprocessed plan and runs
nothing. Variables those plans lack (2D cells, rain, internal lines) come from the BMI's own ``_define`` run on a
stand-in geometry with every part present, so the check needs no engine and no 2D model.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

import hecras_bmi.bmi as B
import hecras_bmi.wq as WQ

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "standard-names.md"
REGISTRY = ROOT / "tests" / "data" / "csdms_names.txt"
STAGED = ROOT / "tests" / "data" / "models"
LOCAL = Path(os.environ.get("HECRAS_BMI_MODELS", ROOT / "work" / "models"))

pytestmark = pytest.mark.skipif(not DOC.exists(),
                                reason="the source tree's docs/standard-names.md: not here when the wheel is tested alone")

# CSDMS Standard Names: <object>__<quantity> (csdms/standard_names_registry README, standard_names package)
CSN = re.compile(r"^[a-z]([a-zA-Z0-9~-]|_(?!_))*(__)[a-z0-9]([a-z0-9~-]|_(?!_))*[a-z0-9]$")


def _table() -> dict[str, dict[str, str]]:
    rows = {}
    for line in DOC.read_text().splitlines():
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        assert len(cells) == 7, f"a row of docs/standard-names.md hasn't seven columns: {line}"
        name = cells[0].strip("`")
        assert name not in rows, f"{name} is listed twice"
        rows[name] = {"role": cells[1], "units": cells[2], "status": cells[3], "closest": cells[4].strip("`")}
    return rows


def _registry() -> set[str]:
    return {s for s in (l.strip() for l in REGISTRY.read_text().splitlines()) if s and not s.startswith("#")}


class _Stub:
    """HEC's engines, which initialize only constructs."""
    DEFAULT_EXE = "RasWaterQuality.exe"

    def __init__(self, *args, **kwargs):
        self.path = Path("engine")
        self.threads = 1


def _returned(m: B.HecRasBmi) -> dict[str, tuple[str, str]]:
    ins = set(m.get_input_var_names())
    return {n: (m.get_var_units(n), "in, out" if n in ins else "out") for n in m.get_output_var_names()}


def _initialized(plan: Path, tmp: Path, monkeypatch) -> dict[str, tuple[str, str]]:
    monkeypatch.setattr(B, "Engine", _Stub)
    monkeypatch.setattr(WQ, "WqEngine", _Stub)
    lines = [f'plan = "{plan.as_posix()}"', 'engine = "engine"', f'run_dir = "{(tmp / "run").as_posix()}"']
    if any(plan.parent.glob("*.bc??")):
        lines.append("[water_quality]")
    cfg = tmp / "model.toml"
    cfg.write_text("\n".join(lines) + "\n")
    m = B.HecRasBmi()
    m.initialize(str(cfg))
    try:
        return _returned(m)
    finally:
        m.finalize()


def _every_part(monkeypatch) -> dict[str, tuple[str, str]]:
    """The BMI's own variable definitions on a stand-in plan with every hydraulic part: cross sections, 2D cells
    with gridded rain and infiltration, storage areas, structures, and flow (one on an internal 2D line), stage,
    gate and groundwater boundaries. Water quality's variables come from the staged nutrient models."""
    one = np.zeros(1)
    pts = SimpleNamespace(ids=["a"], x=one, y=one)
    mesh = SimpleNamespace(areas=["A"], cell_count=[1], node_x=one, node_y=one, n_cells=1, n_faces=1,
                           cell_min_elevation=one, cell_area=one, area_x=one, area_y=one)
    bnd = lambda name: SimpleNamespace(id=name, hdf_name=name, si=1.0, value_at=lambda t: 0.0)  # noqa: E731

    class _File:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False

    m = B.HecRasBmi()
    m.units = SimpleNamespace(length=1.0)
    m._source = Path("plan.hdf")
    m._xs, m._mesh, m._sa, m._st = pts, mesh, pts, pts
    m._bnd = {"flow": [bnd("line")], "stage": [bnd("s")], "gate": [bnd("g")], "groundwater": [bnd("w")]}
    m._lines = {"line": object()}
    m._gate_points = lambda items: ([b.id for b in items], np.zeros(len(items)), np.zeros(len(items)))
    m._wq = None
    m._rain_out, m._rain_depth, m._infiltration = True, 0.001, True
    with monkeypatch.context() as mp:
        mp.setattr(B.h5py, "File", _File)
        mp.setattr(B.G, "boundary_points", lambda h, ids, *a, **k: (np.zeros(len(ids)), np.zeros(len(ids))))
        m._define()
    return _returned(m)


def _plans(folder: Path) -> list[Path]:
    return sorted(p for d in sorted(folder.glob("*")) if d.is_dir() for p in sorted(d.glob("*.p??.tmp.hdf"))[:1])


def test_names_follow_the_csn_pattern():
    bad = [n for n in _table() if not CSN.match(n)]
    assert not bad, f"not CSDMS Standard Names: {bad}"


def test_status_matches_the_registry():
    reg = _registry()
    assert len(reg) == 3066
    wrong = {n: r["status"] for n, r in _table().items() if r["status"] != ("registry" if n in reg else "new")}
    assert not wrong, f"status doesn't match the pinned registry: {wrong}"


def test_closest_names_are_on_the_registry():
    reg = _registry()
    rows = _table()
    off = {n: r["closest"] for n, r in rows.items() if r["closest"] and r["closest"] not in reg}
    assert not off, f"closest names not on the registry: {off}"
    assert not [n for n, r in rows.items() if r["status"] == "registry" and r["closest"]]


def test_counts_in_the_page():
    rows = _table()
    reg = sum(r["status"] == "registry" for r in rows.values())
    assert f"{len(rows)} names: {reg} on the registry, {len(rows) - reg} new." in DOC.read_text()


def test_the_page_lists_exactly_the_names_the_bmi_returns(tmp_path, monkeypatch):
    found = _every_part(monkeypatch)
    plans = _plans(STAGED)
    assert plans, "no staged models in tests/data/models"
    for i, plan in enumerate(plans):
        (tmp_path / str(i)).mkdir()
        for n, v in _initialized(plan, tmp_path / str(i), monkeypatch).items():
            assert found.setdefault(n, v) == v, f"{n}: {v} on {plan.name}, {found[n]} elsewhere"
    for n in found:
        assert CSN.match(n), f"{n} isn't a CSDMS Standard Name"
    rows = _table()
    assert set(rows) == set(found), (f"missing from docs/standard-names.md: {sorted(set(found) - set(rows))}; "
                                     f"listed but not returned: {sorted(set(rows) - set(found))}")
    for n, (units, role) in found.items():
        assert (rows[n]["units"], rows[n]["role"]) == (units, role), n


@pytest.mark.parametrize("plan", _plans(LOCAL) if LOCAL.is_dir() else [], ids=lambda p: p.parent.name)
def test_every_staged_model_returns_only_listed_names(plan, tmp_path, monkeypatch):
    with B.h5py.File(plan, "r") as h:
        if "GeomPreprocess" not in h["Geometry"]:
            pytest.skip(f"{plan.name} has no geometry tables: initialize would run HEC's preprocessor")
    rows = _table()
    for n, (units, role) in _initialized(plan, tmp_path, monkeypatch).items():
        assert n in rows, f"{n} ({plan.parent.name}) isn't in docs/standard-names.md"
        assert (rows[n]["units"], rows[n]["role"]) == (units, role), n
