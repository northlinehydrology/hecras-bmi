"""What load_state compares (hecras_bmi.state): fingerprints without the end, and series over the saved span."""
from pathlib import Path

import numpy as np

from hecras_bmi import state as S

DATA = Path(__file__).parent / "data" / "models"
N = "WaterQualityExamp"
DAY = 86400.0


def _pts(*p):
    a = np.array(p, dtype=float)
    return a[:, 0], a[:, 1]


def test_the_same_series_over_the_span():
    saved = _pts((0, 1), (DAY, 2), (2 * DAY, 3))
    assert S.same_over(saved, _pts((0, 1), (DAY, 2), (2 * DAY, 3), (3 * DAY, 9)), 2 * DAY) is None


def test_a_constant_over_the_end_written_as_two_points():
    """Ras.exe writes a constant as a point at the plan's start and one at its end."""
    assert S.same_over(_pts((0, 10), (2 * DAY, 10)), _pts((0, 10), (4 * DAY, 10)), 2 * DAY) is None
    # not a constant across the end: refused
    assert S.same_over(_pts((0, 10), (2 * DAY, 10)), _pts((0, 10), (4 * DAY, 12)), 2 * DAY) is not None
    assert S.same_over(_pts((0, 10), (2 * DAY, 11)), _pts((0, 10), (4 * DAY, 12)), 2 * DAY) is not None


def test_series_that_differ_inside_the_span_are_named():
    why = S.same_over(_pts((0, 1), (DAY, 2), (2 * DAY, 3)), _pts((0, 1), (DAY, 2.5), (2 * DAY, 3)), 2 * DAY)
    assert why.startswith("at 86400 s: 2.0 at 86400 s saved, 2.5")
    why = S.same_over(_pts((0, 1), (2 * DAY, 3)), _pts((0, 1), (DAY, 2), (2 * DAY, 3)), 2 * DAY)
    assert why.startswith("at 86400 s: 3.0 at 172800 s saved, 2.0 at 86400 s here")
    why = S.same_over(_pts((0, 1), (DAY, 2)), _pts((0, 1), (DAY, 2), (2 * DAY, 3)), 2 * DAY)
    assert why.startswith("here has a point at 172800 s the other lacks")


def test_two_ends_staged_by_ras_exe_differ_only_in_the_end_and_the_series():
    """Nutrient staged by Ras.exe 7.0.1 to 2 days and to 4: the same fingerprints; every series the same over the
    first 2 days."""
    e, l = DATA / "nutrient-early", DATA / "nutrient-late"
    start = S._start(e / f"{N}.p02.tmp.hdf")
    for f in (lambda d: S.plan_contents(d / f"{N}.p02.tmp.hdf"), lambda d: S.b_contents(d / f"{N}.b02"),
              lambda d: S.bc_contents(d / f"{N}.bc02", start)):
        (fe, se), (fl, sl) = f(e), f(l)
        assert fe == fl
        assert set(se) == set(sl) and se
        saved = S.over(se, 2 * DAY)
        assert all(S.same_over(saved[k], sl[k], 2 * DAY) is None for k in saved)
    assert (e / f"{N}.p02.tmp.hdf").read_bytes() != (l / f"{N}.p02.tmp.hdf").read_bytes()


def test_the_gate_groups_longest_count_is_not_in_the_fingerprint(tmp_path):
    """The line after ``Number of Gate Groups`` carries the longest gate series' count, which a later end changes;
    its other fields stay in the fingerprint."""
    src = (DATA / "baldeagle-1d" / "BaldEagle.b01").read_bytes()
    assert b"       1     150       1       0" in src
    fp = S.b_contents(DATA / "baldeagle-1d" / "BaldEagle.b01")[0]
    for new, same in ((b"       1      73       1       0", True), (b"       1     150       2       0", False)):
        f = tmp_path / "BaldEagle.b01"
        f.write_bytes(src.replace(b"       1     150       1       0", new, 1))
        assert (S.b_contents(f)[0] == fp) is same
