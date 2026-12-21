"""The .b patcher against HEC-RAS 7.0.1's own files for Bald Eagle Creek (HEC example data).

base.b01: the full plan (18 Feb 00:00 to 24 Feb 05:00) as preprocessed by ras-commander on Windows.
oracle_W.b01: Windows HEC-RAS with the plan window set to day 1 and "write IC file at end" on.
oracle_R.b01: the same for day 2, starting from day 1's restart file.
"""
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest

from hecras_bmi.plan import Window, as_unbroken, interval_seconds, patch_b, rst_name, takes_next, window_days

DATA = Path(__file__).parent / "data"
ORIGIN = datetime(1999, 2, 18)
# ras-commander turns detailed logging on in the base plan; the GUI-made files have it off, as the patcher
# writes it unless asked (Window.detailed_log).
LOG_LINE = {"       T-3.4E+38 3.4E+38", "       F       0       0"}


def lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").split("\n")


def read(name: str) -> str:
    return (DATA / name).read_text(errors="replace")


def test_restart_name_uses_2400_for_midnight():
    assert rst_name("BaldEagle", "01", datetime(1999, 2, 19)) == "BaldEagle.p01.18FEB1999 2400.rst"
    assert rst_name("BaldEagle", "01", datetime(1999, 2, 19, 5)) == "BaldEagle.p01.19FEB1999 0500.rst"


def test_day_one_matches_windows():
    got = lines(patch_b(read("base.b01"), Window(datetime(1999, 2, 18), datetime(1999, 2, 19), ORIGIN)))
    ref = lines(read("oracle_W.b01"))
    assert got == ref  # line for line, the detailed-log line included


def test_day_two_matches_windows_outside_the_series():
    w = Window(datetime(1999, 2, 19), datetime(1999, 2, 20), ORIGIN,
               restart_file="BaldEagle.p01.19FEB1999 0000.rst")  # the name the GUI test used
    got = lines(patch_b(read("base.b01"), w))
    ref = lines(read("oracle_R.b01"))
    assert len(got) == len(ref)
    # Windows starts this flow file's hydrograph at each run's start (it replays day 1);
    # the patcher continues the series, so only series lines may differ.
    for g, r in zip(got, ref):
        if g != r and not {g, r} <= LOG_LINE:
            assert all(len(x) % 8 == 0 and x.strip()[:1].isdigit() for x in (g, r)), (g, r)


def test_day_two_continues_the_hydrograph():
    w = Window(datetime(1999, 2, 19), datetime(1999, 2, 20), ORIGIN)
    got = lines(patch_b(read("base.b01"), w))
    i = next(k for k, s in enumerate(got) if s.startswith("Upstream Flow Hydrograph"))
    assert got[i + 1].strip() == "25"
    # hour 24 of the full series becomes hour 0 of day 2
    assert got[i + 2][:16] == "       0" + "34875.74"


def test_fmt8_fits_hec_fields():
    from hecras_bmi.plan import fmt8
    assert [fmt8(x) for x in (1075.53, 25500, 0.0001, 34875.73828, -0.5)] == \
        [" 1075.53", "   25500", "   .0001", "34875.74", "     -.5"]


@pytest.mark.parametrize("x, want", [
    (2571050.4, " 2571050"), (-2571050.4, "-2571050"),          # whole after rounding: zeros kept (not 257105)
    (2571050.0000001, " 2571050"), (-2571049.9999999, "-2571050"),
    (100000000.5, "1.00E+08"), (-100000000.5, "-1.0E+08"),     # past eight characters
    (12345678.9, "12345679"), (-12345678.9, "-1.2E+07"),
    (1000000.25, " 1000000"), (-1000.5, " -1000.5"), (25500.04, "25500.04"),
])
def test_fmt8_keeps_whole_numbers_zeros_both_signs(x, want):
    from hecras_bmi.plan import fmt8
    s = fmt8(x)
    assert s == want and len(s) == 8
    assert abs(float(s) - x) <= max(0.5, abs(x) * 0.03)   # eight characters: -1.2E+07 is as close as fits


def test_window_pairs_interpolates_edges():
    from hecras_bmi.plan import window_pairs
    # a two-point series spanning a year (HEC's 2D example): a day inside it gets both ends interpolated
    assert window_pairs([(0, 100), (8760, 100)], 24, 48) == [(24, 100.0, False), (48, 100.0, False)]
    # points on an edge are copied as they are
    assert window_pairs([(0, 0), (1, 10), (2, 20)], 1, 1.5) == [(1, 10, True), (1.5, 15.0, False)]


def test_constant_series_in_b():
    from hecras_bmi.plan import Window, patch_b
    w = Window(datetime(1999, 2, 19), datetime(1999, 2, 20), datetime(1999, 2, 18),
               constant_b={"Upstream Flow Hydrograph - River: Bald Eagle  Reach: Loc Hav  RS: 138154.4": 1234.5678})
    lines = patch_b(read("base.b01"), w).split("\r\n")
    i = next(k for k, l in enumerate(lines) if l.startswith("Upstream Flow Hydrograph"))
    assert lines[i + 1] == "       2"
    assert lines[i + 2] == "       0" + "1234.568" + "      24" + "1234.568"  # full 8-character fields touch


def test_flow_boundaries_1d():
    from hecras_bmi.plan import flow_boundaries
    (b,) = flow_boundaries(read("base.b01"))
    assert b.id == "River: Bald Eagle  Reach: Loc Hav  RS: 138154.4"
    assert b.b_header is not None and b.hdf_name is None
    # volume of a linear series: trapezoids between points, in flow x hours
    t0, t1 = b.pairs[0][0], b.pairs[2][0]
    assert b.volume(t0, t1) == pytest.approx((b.pairs[0][1] + 2 * b.pairs[1][1] + b.pairs[2][1]) / 2)


def test_series_keys_and_kinds():
    from hecras_bmi.plan import find_series
    got = [(s.kind, s.key) for s in find_series(lines(read("base.b01")))]
    assert got == [("gate", "Gate: Bald Eagle Loc Hav 81500 / Gate #1"),
                   ("flow", "Upstream Flow Hydrograph - River: Bald Eagle  Reach: Loc Hav  RS: 138154.4")]


def test_stage_and_groundwater_series_are_found():
    from hecras_bmi.plan import find_series
    text = ["Downstream Stage Hydrograph - River: R  Reach: A  RS: 0", "       2", "       0    59.3       1   59.67",
            "Ground Water Interflows", "       1", "      10      16       2     .15", "Ground Water Stage Time Series",
            "       2", "       0      65       1   65.04"]
    got = [(s.kind, s.key, s.n) for s in find_series(text)]
    assert got == [("stage", "Downstream Stage Hydrograph - River: R  Reach: A  RS: 0", 2),
                   ("groundwater", "Ground Water Stage Time Series [10 16 2 .15]", 2)]


def test_constant_gate_opening_sets_the_group_length():
    key = "Gate: Bald Eagle Loc Hav 81500 / Gate #1"
    w = Window(datetime(1999, 2, 19), datetime(1999, 2, 20), ORIGIN, constant_b={key: 1.64042})
    got = lines(patch_b(read("base.b01"), w))
    g = next(k for k, l in enumerate(got) if l.startswith("Gate:Gate #1"))
    assert got[g + 1] == "       2"
    assert got[g + 2] == "       0 1.64042      24 1.64042"
    n = next(k for k, l in enumerate(got) if l.startswith("Number of Gate Groups"))
    assert got[n + 1].split()[1] == "2"   # the longest gate series in the window


def test_window_days_snaps_single_precision_times_to_seconds():
    import numpy as np
    stored = np.float32(361 / 1440)                 # 06:01 as a plan HDF holds it: a few ms off
    assert abs((float(stored) - 0.25) * 86400 - 60) > 1e-4
    got = window_days(float(stored), 0.25)
    assert got * 86400 == pytest.approx(60, abs=1e-9)
    assert np.float32(got) == np.float32(1 / 1440)  # stored as the window's own 06:01 would be


def test_takes_next_matches_the_probe():
    # measured on HEC-RAS 7.0.1 (docs/real-models.md): with a point every 30 s from the run's start, the steps ending
    # on points 47, 55 and 65 take the next interval and the ones between don't
    got = [k for k in range(1, 70) if takes_next(30 * k)]
    assert got == [47, 55, 65]
    assert [takes_next(60 * j) for j in (47, 55, 65)] == [True] * 3     # the same points at 1 minute


def test_windows_choose_as_the_unbroken_run():
    step, h0 = 30, 6
    for j in range(1, 361):                       # 1-minute points in a 6-12 h window
        sec_abs = h0 * 3600 + 60 * j
        t = as_unbroken(60 * j / 86400, h0 / 24, step)
        sec = round(t * 86400)
        if sec % step == 0:
            chose = takes_next(sec)
        else:                                     # moved a second: the step ending at 60 j now lies past it or before it
            chose = sec < 60 * j
        assert chose == takes_next(sec_abs)
        assert abs(sec - 60 * j) <= 1


def test_interval_seconds():
    assert interval_seconds("30SEC") == 30 and interval_seconds("1HOUR") == 3600 and interval_seconds("2MIN") == 120


# ---------------------------------------------------------------- units in the .b## (an SI plan)

SI = DATA / "models" / "nutrient-si"   # tools/si_units_probe.py, as Ras.exe 7.0.1 wrote it, staged


def test_b_holds_us_customary_units_in_an_si_plan():
    """Ras.exe 7.0.1 wrote the SI plan's 0.75 m3/s inflow as 26.486 cfs, 1 and 0.5 m3/s laterals as 35.31467 and
    17.65733 cfs, and the 1631 m stage as 5351.05 ft; boundaries() gives each its factor to SI and its HEC-RAS name."""
    from hecras_bmi.plan import boundaries
    from hecras_bmi.units import FT, FT3

    found = boundaries((SI / "WaterQualityExamp.b02").read_text(), SI / "WaterQualityExamp.p02.tmp.hdf")
    by = {b.id: b for b in found}
    up = by["River: Chester Creek  Reach: Upstream Reach  RS: 13.6"]
    assert up.b_header and up.hdf_name == up.id and up.si == FT3 and up.hdf_si == 1.0
    assert up.value_at(0) == 26.486 and up.value_at(0) * up.si == pytest.approx(0.75, rel=1e-5)
    lat = by["River: Chester Creek  Reach: Upstream Reach  RS: 8.5 to 7.65"]
    assert lat.si == FT3 and lat.value_at(0) * lat.si == pytest.approx(0.5, rel=1e-6)
    uni = by["River: Chester Creek  Reach: Upstream Reach  RS: 5.95 to 5.10"]
    assert uni.value_at(0) * uni.si == pytest.approx(-1.0, rel=1e-5)
    st = by["River: Chester Creek  Reach: Upstream Reach  RS: 0"]
    assert st.kind == "stage" and st.si == FT and st.value_at(0) * st.si == pytest.approx(1631.0, abs=2e-3)
    # the groundwater stage: Ras.exe copied 1641 (m) unconverted and the engine reads it as feet (500.18 m in its
    # results); matched to its HDF copy as the same number, and given as the engine takes it
    gw = by["River: Chester Creek  Reach: Upstream Reach  RS: 4.25 to 3.4"]
    assert gw.kind == "groundwater" and gw.si == FT and gw.value_at(0) == 1641.0
    assert gw.value_at(0) * gw.si == pytest.approx(500.1768)


def test_b_units_in_a_us_plan_are_the_plans():
    from hecras_bmi.plan import boundaries
    from hecras_bmi.units import FT, FT3

    m = DATA / "models" / "baldeagle-1d"
    found = boundaries((m / "BaldEagle.b01").read_text(), m / "BaldEagle.p01.tmp.hdf")
    assert {b.kind: (b.si, b.hdf_si) for b in found} == {"flow": (FT3, FT3), "gate": (FT, FT)}
    assert next(b for b in found if b.kind == "flow").hdf_name is not None


# ---------------------------------------------------------------- series over a window (0.8.0)

KEY = "Upstream Flow Hydrograph - River: Bald Eagle  Reach: Loc Hav  RS: 138154.4"


def test_a_series_replaces_the_window_and_a_constant():
    from hecras_bmi.plan import b_series
    pts = [(0.0, 1000.0), (1.0, 1234.5678), (2.5, -0.25), (24.0, 2571050.4)]
    w = Window(datetime(1999, 2, 19), datetime(1999, 2, 20), ORIGIN, constant_b={KEY: 5.0}, series_b={KEY: pts})
    text = patch_b(read("base.b01"), w)
    got = lines(text)
    i = next(k for k, l in enumerate(got) if l.startswith("Upstream Flow Hydrograph"))
    assert got[i + 1] == "       4"
    assert got[i + 2] == "       0    1000       11234.568     2.5    -.25      24 2571050"
    assert b_series(text)[KEY] == [(0.0, 1000.0), (1.0, 1234.568), (2.5, -0.25), (24.0, 2571050.0)]


def test_a_series_replaces_a_plan_hdf_series(tmp_path):
    import shutil

    import numpy as np

    from hecras_bmi.plan import boundaries, hdf_pairs, patch_hdf
    m = DATA / "models" / "baldeagle-1d"
    hdf = tmp_path / "p.hdf"
    shutil.copy2(m / "BaldEagle.p01.tmp.hdf", hdf)
    name = next(b.hdf_name for b in boundaries((m / "BaldEagle.b01").read_text(), hdf) if b.kind == "flow")
    pts = [(0.0, 1000.0), (1 / 24, 1234.5678), (1.0, 1500.0)]
    patch_hdf(hdf, Window(datetime(1999, 2, 19), datetime(1999, 2, 20), ORIGIN, series_hdf={name: pts}),
              source=m / "BaldEagle.p01.tmp.hdf")
    got = hdf_pairs(hdf, name)
    assert got == [(float(np.float32(d)), float(np.float32(q))) for d, q in pts]


def test_internal_lines_and_their_shares(tmp_path):
    """An internal line's cells and shares come from Internal Cells: the line's length in each cell over its length,
    a cell it only touches left out, cells numbered across the mesh's areas; its faces to the rest of the area from
    the mesh's faces; outer lines aren't internal."""
    import h5py
    from hecras_bmi import geometry as G

    f = tmp_path / "lines.hdf"
    attrs = np.array([(b"Outer", b"B", b"External", 100.0), (b"Inner", b"B", b"Internal", 400.0)],
                     dtype=[("Name", "S32"), ("SA-2D", "S16"), ("Type", "S16"), ("Length", "<f4")])
    ic = np.array([(1, 5, 0.0, 100.0), (1, 6, 100.0, 100.0), (1, 7, 100.0, 400.0)],
                  dtype=[("BC Line ID", "<i4"), ("Cell Index", "<i4"), ("Station Start", "<f4"),
                         ("Station End", "<f4")])
    with h5py.File(f, "w") as h:
        h["Geometry/Boundary Condition Lines/Attributes"] = attrs
        h["Geometry/Boundary Condition Lines/Internal Cells"] = ic
        b = h.create_group("Geometry/2D Flow Areas/B")
        b["Faces Cell Indexes"] = np.array([[4, 5], [5, 7], [7, 8], [9, 7]], np.int32)
        info = np.zeros((20, 2), np.int32)
        info[5], info[7] = (0, 2), (2, 3)
        b["Cells Face and Orientation Info"] = info
        b["Cells Face and Orientation Values"] = np.array([[0, 1], [1, 1], [1, -1], [2, 1], [3, -1]], np.int32)
    me = G.Mesh(["A", "B"], [10, 20], [0, 0], *[np.zeros(0)] * 3, [], [], *[np.zeros(0)] * 3)
    with h5py.File(f) as h:
        got = G.internal_lines(h, me)
    assert list(got) == ["2D: B BCLine: Inner"]
    assert got["2D: B BCLine: Inner"].cells.tolist() == [15, 17]
    assert got["2D: B BCLine: Inner"].shares.tolist() == [0.25, 0.75]
    # faces to the area's other cells (not 1, between the line's own cells), signed for a flow into the line's cells
    assert got["2D: B BCLine: Inner"].faces.tolist() == [0, 2, 3]
    assert got["2D: B BCLine: Inner"].signs.tolist() == [1.0, -1.0, 1.0]
    with h5py.File(f) as h:
        assert G.internal_lines(h, None) == {}
