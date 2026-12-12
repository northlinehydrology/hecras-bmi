"""The water quality input (.bc##) and restart handling, against HEC-RAS 7.0.1's own files.

wq_nutrient_unsteady.bc02: written by Ras.exe 7.0.1 for an unsteady variant of HEC's Nutrient Example (HEC's
6.6 example data, Chester Creek, nine constituents; the variant adds a constant inflow and three uniform laterals
so the plan is unsteady; tools/nutrient_unsteady.py).
wq_nutrient_day1.wqrst: the engine's restart at day 1 of that model, run with fixed 600 s steps.
"""
from datetime import datetime, timedelta
from pathlib import Path

import h5py
import numpy as np
import pytest

from hecras_bmi.wq import (TS, Bc, WqEngineError, WqWindows, fmt8, layout, met_series, read_restart, read_series,
                           step_range)

DATA = Path(__file__).parent / "data"
NAMES = ["Ap", "NH4", "NO3", "OrgN", "TIP", "OrgP", "DO", "CBOD[1]", "Water Temperature"]


@pytest.fixture
def bc() -> Bc:
    return Bc.read(DATA / "wq_nutrient_unsteady.bc02")


def test_round_trip_is_byte_identical(bc):
    assert bc.text().encode("latin-1") == (DATA / "wq_nutrient_unsteady.bc02").read_bytes()


def test_fix_adds_step_increment_and_kinetics_frequency(bc):
    assert bc.fix() == ["added Step Increment = 1", "Kinetics Update Freq 0 -> 1"]
    i = bc.lines.index("Output All Steps       =        F")
    assert bc.lines[i + 1] == "Step Increment         = 1"
    assert bc.lines[i + 2].startswith("Write Restart")
    assert bc.get("Kinetics Update Freq") == "1"
    assert bc.fix() == []


def test_series_are_found_with_their_labels(bc):
    s = bc.series()
    labels = [x.label for x in s]
    assert "Water Temperature at: Chester Creek Upstream Reach 13.6" in labels
    assert labels.count("Air Temperature") == 1 and "Short Wave" in labels
    sw = next(x for x in s if x.label == "Short Wave")
    p = sw.pairs(bc.lines)
    assert len(p) == 577 and p[0][0] == 0.0 and p[-1][0] == 4.0
    lat = [x for x in s if x.label.startswith("Lateral Uniform Lateral")]
    assert len(lat) == 3 and lat[2].pairs(bc.lines)[0] == (0.0, "-1")


def test_window_shifts_series_and_sets_restart(bc):
    bc.fix()
    bc.window(datetime(2000, 8, 22), 1.0, 600)
    assert bc.get("Sim StartDate") == "22AUG2000" and bc.get("Sim StartTime") == "0000"
    assert float(bc.get("Sim End   (days)")) == pytest.approx(1 + 600 / 86400)
    assert float(bc.get("Restart SimTime")) == pytest.approx(1 - 300 / 86400)
    assert bc.get("Write Restart") == "T" and bc.get("Max time step(sec)") == "600"
    t = next(x for x in bc.series() if x.label == "Air Temperature").pairs(bc.lines)
    assert t[0] == (-1.0, "18.5") and t[-1] == (3.0, "18.5")


def test_set_series_rewrites_count_and_pairs(bc):
    s = next(x for x in bc.series() if x.label.startswith("Water Temperature at:") and x.label.endswith("13.6"))
    n0 = len(bc.lines)
    bc.set_series(s, [(0.0, 12.25), (4.0, 12.25)])
    s2 = next(x for x in bc.series() if x.label == s.label)
    assert s2.pairs(bc.lines) == [(0.0, "12.25"), (4.0, "12.25")]
    assert bc.lines[s2.count_line].strip() == "2"
    assert len(bc.lines) < n0


def test_restart_layout_matches_hec_initial_conditions():
    names, st = read_restart(DATA / "wq_nutrient_day1.wqrst")
    assert names == NAMES and st.shape == (17, 9) and st.dtype == np.float64
    assert 5 < st[:, names.index("Water Temperature")].min() < st[:, names.index("Water Temperature")].max() < 30


def test_set_initial_writes_8_character_fields_ten_a_line(bc):
    names, st = read_restart(DATA / "wq_nutrient_day1.wqrst")
    bc.set_initial(names, st)
    ic = bc.initial()
    assert list(ic) == [f"{n}" for n in NAMES]
    for k, n in enumerate(NAMES):
        assert np.allclose(ic[n], st[:, k], rtol=1e-4, atol=1e-6)
    i = bc.lines.index("Constituent = Water Temperature C")
    assert len(bc.lines[i + 1]) == 80 and len(bc.lines[i + 2]) == 56
    assert np.abs(ic["Water Temperature"] - st[:, 8]).max() < 1e-5


@pytest.mark.parametrize("x", [14.26520402, 0.0914426696, 4.34576062e-13, -1.0, 1234567.8, 15.0, 0.1, 7.16327096])
def test_fmt8_is_closest_in_eight_characters(x):
    s = fmt8(x)
    assert len(s) == 8
    assert abs(float(s) - x) <= abs(x) * 5e-4 + 1e-12


def test_layout_reads_cells_boundaries_and_met(bc):
    L = layout(bc)
    assert L.n_cells == 17 and len(L.face_loc) == 18
    assert L.face_loc[0] == ("Chester Creek", "Upstream Reach", "13.6") and L.cell_faces[0] == (1, 2)
    assert len(L.boundaries) == 36 and L.boundaries[-1] == ("Water Temperature", "Chester Creek Upstream Reach 5.95 - 5.10")
    assert L.met_names == ["Happy Valley Fire Station"]
    met = met_series(bc)
    assert len(met) == 1 and met[0]["Humidity"].pairs(bc.lines)[0] == (0.0, "8.0755")


def test_step_range_reads_the_message_file(tmp_path):
    msg = tmp_path / "m.wq_msg02"
    msg.write_bytes(b"...\r\n Maximum Time Step =   10.000 min\r\n Minimum Time Step =   10.000 min\r\n")
    assert step_range(msg) == (600.0, 600.0)
    msg.write_bytes(b"Maximum Time Step =   101.13 sec\r\nMinimum Time Step =    27.29 sec\r\n")
    assert step_range(msg) == (27.29, 101.13)


def write_output(path, b: Bc, extra_row=True):
    """A .wq##.hdf as RasWaterQuality.exe 7.0.1 writes it (structure read from its output on the Saline and Bald
    Eagle models): hourly rows from the window's start, Time Date Stamp, per-reach groups named by the river padded
    to 16 characters and the reach, one dataset per cell '<RS up> to <RS down>' (time x constituents, float32),
    'US Boundary' and 'DS Boundary' series, and a Constituent List (name, units). A cell's value is its initial
    condition plus the row's hour / 1000. extra_row adds a row one step past the end, as the run goes on."""
    L, names = layout(b), b.constituents()
    ic = np.column_stack([b.initial()[n] for n in names])
    end, step = float(b.get("Sim End   (days)")), float(b.get("Max time step(sec)")) / 86400
    days = [k / 24 for k in range(int(round((end - step) * 24)) + 1)] + ([end] if extra_row else [])
    stamps = [(b.start + timedelta(days=d)).strftime("%d%b%Y %H:%M:%S").upper() for d in days]
    with h5py.File(path, "w") as h:
        c = h.create_group("Concentrations")
        c["Time"] = np.array(days)[:, None]
        c["Time Date Stamp"] = np.array([s.encode() for s in stamps], dtype="S18")[:, None]
        g = c.create_group("WQ Cells/Constituents")
        g["Constituent List"] = np.array([[n.encode(), b""] for n in names], dtype="S64")
        for k, (up, dn) in enumerate(L.cell_faces):
            river, reach, rs = L.face_loc[up - 1]
            rows = ic[k][None, :] + 24 * np.array(days)[:, None] / 1000
            g.create_dataset(f"{river:<16}{reach}/{rs} to {L.face_loc[dn - 1][2]}", data=rows.astype(np.float32))
        river, reach, rs = L.face_loc[0]
        g[f"{river:<16}{reach}/{rs}   US Boundary"] = np.full((len(days), len(names)), -9, np.float32)


class FakeEngine:
    """Stands in for RasWaterQuality.exe: checks the window's .bc, writes a restart one unit warmer and the cell
    output (write_output)."""

    def __init__(self):
        self.bcs = []

    def run(self, folder, hdf_name):
        b = Bc.read(next(Path(folder).glob("*.bc02")))
        self.bcs.append(b)
        names = b.constituents()
        st = np.column_stack([b.initial()[n] for n in names]) + 1.0
        head = b"Version 4.0 March 2008\t\0\0\0" + b"".join(n.encode().ljust(32) for n in names)
        (Path(folder) / "WaterQualityExamp.p02.wqrst").write_bytes(
            head + np.int32(st.shape[0]).tobytes() + st.astype("<f8").tobytes())
        (Path(folder) / "WaterQualityExamp.wq_msg02").write_bytes(
            b"Maximum Time Step =    10.00 min\r\nMinimum Time Step =    10.00 min\r\n")
        write_output(Path(folder) / "WaterQualityExamp.wq02.hdf", b)
        return 0.0


def _hydraulics(path, laterals):
    with h5py.File(path, "w") as h:
        g = h.create_group(TS)
        g["Time"] = np.arange(len(laterals), dtype=float)
        g["Cross Sections/Flow Lateral"] = np.array(laterals, dtype=np.float32)
        g["Cross Sections/Flow Volume Cumulative"] = np.array(laterals, dtype=np.float32)
        h.create_group("Event Conditions/Water Quality/Kinetics Libraries")


def test_windows_chain_restarts_and_hold_inputs(tmp_path):
    eng = FakeEngine()
    w = WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq", eng, 600)
    assert w.fixes and w.step == 600
    k = w.layout.boundaries.index(("Water Temperature", "Chester Creek Upstream Reach 13.6"))
    w.held_bnd[k] = 21.5
    w.held_met[(0, "Air Temperature")] = 25.0
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1], [2, 2]])
    s1 = w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01")
    _hydraulics(hyd, [[0, 0], [3, 3], [4, 4]])   # a restarted window: lateral flow 0 in its first row
    s2 = w.run(datetime(2000, 8, 22), datetime(2000, 8, 23), hyd, tmp_path / "none.c01")
    b1, b2 = eng.bcs
    assert np.allclose(np.column_stack([b2.initial()[n] for n in w.names]), s1, atol=5e-6)
    assert np.allclose(s2 - s1, 1.0, atol=5e-6)
    assert b2.get("Sim StartDate") == "22AUG2000" and b2.restart_name() == "WaterQualityExamp.p02.wqrst"
    for b in (b1, b2):
        t = next(x for x in b.series() if x.label == "Water Temperature at: Chester Creek Upstream Reach 13.6")
        assert [v for _, v in t.pairs(b.lines)] == ["21.5", "21.5"]
        a = met_series(b)[0]["Air Temperature"].pairs(b.lines)
        assert [v for _, v in a] == ["25", "25"]
    with h5py.File(tmp_path / "wq" / "WaterQualityExamp.p02.hdf") as h:
        assert h[TS]["Cross Sections/Flow Lateral"][0].tolist() == [2, 2]          # from window 1's last row
        assert h[TS]["Cross Sections/Flow Volume Cumulative"][0].tolist() == [0, 0]  # left alone


def test_kinetics_come_from_the_windows_run_when_the_plan_lacks_them(tmp_path):
    w = WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq",
                  FakeEngine(), 600)
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    with h5py.File(hyd, "r+") as h:
        del h["Event Conditions"]
    with pytest.raises(WqEngineError, match="set kinetics"):
        w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01")
    win = tmp_path / "win.hdf"
    with h5py.File(win, "w") as h:
        h.create_dataset("Event Conditions/Water Quality/Kinetics Libraries/TemperatureEnergyBudget/x", data=[1.0])
    w.kinetics = win
    w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01")
    with h5py.File(tmp_path / "wq" / "WaterQualityExamp.p02.hdf") as h:
        assert h["Event Conditions/Water Quality/Kinetics Libraries/TemperatureEnergyBudget/x"][0] == 1.0


def test_windows_stop_when_steps_were_not_fixed(tmp_path):
    class Cut(FakeEngine):
        def run(self, folder, hdf_name):
            super().run(folder, hdf_name)
            (Path(folder) / "WaterQualityExamp.wq_msg02").write_bytes(
                b"Maximum Time Step =    10.00 min\r\nMinimum Time Step =     6.50 min\r\n")
    w = WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq", Cut(), 600)
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    with pytest.raises(WqEngineError, match="not a fixed 600 s"):
        w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01")


def test_restart_through_the_bmi_matches_the_unbroken_run(tmp_path):
    """Needs HEC's Linux engine, the Windows water quality engine (natively or the Parallels VM), and the unsteady
    Nutrient model staged as `nutrient-wq` (tools/nutrient_unsteady.py; docs/water-quality.md). Set HECRAS_BMI_WQ=1."""
    import os
    import sys
    if os.environ.get("HECRAS_BMI_WQ") != "1":
        pytest.skip("needs the Windows water quality engine: set HECRAS_BMI_WQ=1")
    from conftest import ENGINE, _plan
    plan = _plan("nutrient-wq")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from wq_restart_test import main
    work = Path.home() / ".cache" / "hecras-bmi-wq-test"   # under the home folder, which the VM shares
    import shutil
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        assert main([str(plan), "--days", "3", "--work", str(work), "--engine", str(ENGINE)]) == 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_bmi_offers_temperature_and_met(tmp_path):
    """The variables, grids and input round trip on the staged Nutrient model (no water quality run)."""
    from conftest import ENGINE, _plan

    from hecras_bmi import HecRasBmi
    plan = _plan("nutrient-wq")
    toml = tmp_path / "m.toml"
    toml.write_text(f'plan = "{plan}"\nengine = "{ENGINE}"\nrun_dir = "{tmp_path / "run"}"\n'
                    '[water_quality]\nstep = 600\nrunner = "native"\n')
    m = HecRasBmi()
    m.initialize(str(toml))
    assert "channel_water__temperature" in m.get_output_var_names()
    assert {"boundary_water__temperature", "atmosphere_bottom_air__temperature",
            "atmosphere_bottom_air_water~vapor__partial_pressure"} <= set(m.get_input_var_names())
    g = m.get_var_grid("channel_water__temperature")
    assert m.get_grid_size(g) == 17 and m.object_ids(g)[0] == "Chester Creek/Upstream Reach/13.6 - 13.18"
    x = np.empty(17)
    assert np.all(np.isfinite(m.get_grid_x(g, x)))
    gb = m.get_var_grid("boundary_water__temperature")
    assert m.object_ids(gb) == ["Chester Creek/Upstream Reach/13.6", "Chester Creek/Upstream Reach/13.18 - 12.75",
                                "Chester Creek/Upstream Reach/10.2 - 9.35", "Chester Creek/Upstream Reach/5.95 - 5.10"]
    t = m.get_value_ptr("boundary_water__temperature")
    own = t[1]
    m.set_value_at_indices("boundary_water__temperature", np.array([1]), np.array([30.123456789]))
    assert t[1] == pytest.approx(30.12346) and m._wq.held_bnd[m._wq_bnd[1]] == t[1]
    m.set_value_at_indices("boundary_water__temperature", np.array([1]), np.array([np.nan]))
    assert t[1] == own and np.isnan(m._wq.held_bnd[m._wq_bnd[1]])
    # humidity: the .bc's vapour pressure in mb (8.0755, Ras.exe's for a 3.9 deg C dew point), the input in Pa
    vp = "atmosphere_bottom_air_water~vapor__partial_pressure"
    assert m.get_var_units(vp) == "Pa" and m.get_value_ptr(vp)[0] == pytest.approx(807.55)
    m.set_value(vp, np.array([1705.35]))
    assert m._wq.held_met[(0, "Humidity")] == 17.0535
    with pytest.raises(ValueError, match="at least 0"):
        m.set_value(vp, np.array([-1.0]))
    m.set_value("atmosphere_bottom_air__pressure", np.array([101325.0]))
    assert m._wq.held_met[(0, "Barometric Pressure")] == 1013.25
    assert m._wq.keep is None
    m.finalize()
    toml.write_text(toml.read_text() + 'keep_wq = "yes"\n')
    with pytest.raises(ValueError, match="keep_wq must be true or false"):
        HecRasBmi().initialize(str(toml))
    toml.write_text(toml.read_text().replace('"yes"', "true"))
    m = HecRasBmi()
    m.initialize(str(toml))
    assert m._wq.keep == tmp_path / "run" / "wq_results"
    m.finalize()


# ---------------------------------------------------------------- edge cases

def _windows(tmp_path, engine=None, step=600):
    return WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq",
                     engine or FakeEngine(), step)


def test_us_units_bc_is_refused(tmp_path, bc):
    bc.set("SI Units", "F")
    us = tmp_path / "us.bc02"
    bc.write(us)
    with pytest.raises(NotImplementedError, match="U.S. customary"):
        WqWindows(us, "WaterQualityExamp", "02", "01", tmp_path / "wq", FakeEngine(), 600)


@pytest.mark.parametrize("step", [0, -600, 700])
def test_step_must_divide_a_day(tmp_path, step):
    with pytest.raises(ValueError, match="must divide a day"):
        _windows(tmp_path, step=step)


@pytest.mark.parametrize("hours", [0, 0.25, 1.05])
def test_window_must_be_whole_steps(tmp_path, hours):
    from datetime import timedelta
    w = _windows(tmp_path)
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    t0 = datetime(2000, 8, 21)
    with pytest.raises(ValueError, match="whole number"):
        w.run(t0, t0 + timedelta(hours=hours), hyd, tmp_path / "none.c01")


def test_short_window_of_whole_steps_runs(tmp_path):
    from datetime import timedelta
    eng = FakeEngine()
    w = _windows(tmp_path, eng)
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    t0 = datetime(2000, 8, 21)
    w.run(t0, t0 + timedelta(hours=1), hyd, tmp_path / "none.c01")
    b = eng.bcs[0]
    assert float(b.get("Sim End   (days)")) == pytest.approx(4200 / 86400)
    assert float(b.get("Restart SimTime")) == pytest.approx(3300 / 86400)


def test_set_initial_refuses_nan(bc):
    names = bc.constituents()
    st = np.column_stack([bc.initial()[n] for n in names])
    st[3, -1] = np.nan
    with pytest.raises(ValueError, match="NaN"):
        bc.set_initial(names, st)


def test_read_restart_refuses_other_files(tmp_path):
    p = tmp_path / "x.wqrst"
    p.write_bytes(b"not a restart")
    with pytest.raises(ValueError, match="not a HEC-RAS"):
        read_restart(p)
    good = (DATA / "wq_nutrient_day1.wqrst").read_bytes()
    p.write_bytes(good[:-8])   # one value short
    with pytest.raises(ValueError, match="unexpected restart layout"):
        read_restart(p)


def test_step_range_needs_the_summary(tmp_path):
    msg = tmp_path / "m.wq_msg02"
    msg.write_bytes(b"run stopped\r\n")
    with pytest.raises(ValueError, match="no time step summary"):
        step_range(msg)


@pytest.mark.parametrize("change, match", [("names", "constituents"), ("cells", "cells")])
def test_windows_check_the_restart_against_the_bc(tmp_path, change, match):
    class Wrong(FakeEngine):
        def run(self, folder, hdf_name):
            super().run(folder, hdf_name)
            p = Path(folder) / "WaterQualityExamp.p02.wqrst"
            names, st = read_restart(p)
            if change == "names":
                names = names[::-1]
            else:
                st = st[:-1]
            head = b"Version 4.0 March 2008\t\0\0\0" + b"".join(n.encode().ljust(32) for n in names)
            p.write_bytes(head + np.int32(st.shape[0]).tobytes() + st.astype("<f8").tobytes())
    w = _windows(tmp_path, Wrong())
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    with pytest.raises(WqEngineError, match=match):
        w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01")
    assert w.state is None   # a bad restart is not carried to the next window


def test_engine_runner_is_checked():
    from hecras_bmi.wq import WqEngine
    with pytest.raises(ValueError, match="runner"):
        WqEngine(runner="wine")


# ---------------------------------------------------------------- each window's series (.wq##.hdf)

def test_read_series_reads_each_cell_by_name_in_the_grid_order(tmp_path, bc):
    bc.fix()
    bc.window(datetime(2000, 8, 22), 1.0, 600)
    f = tmp_path / "x.wq02.hdf"
    write_output(f, bc)
    L = layout(bc)
    times, v = read_series(f, L)
    assert len(times) == 26 and times[0] == datetime(2000, 8, 22) and times[-1] == datetime(2000, 8, 23, 0, 10)
    assert v.shape == (26, 17) and v.dtype == np.float64
    t0 = bc.initial()["Water Temperature"]
    assert np.allclose(v[0], t0, atol=1e-5) and np.allclose(v[24], t0 + 0.024, atol=1e-5)
    _, do = read_series(f, L, "DO")
    assert np.allclose(do[0], bc.initial()["DO"], atol=1e-5)
    # rows after the window's start, up to and including its end: the start row and the step past the end go
    t, w = read_series(f, L, after=datetime(2000, 8, 22), until=datetime(2000, 8, 23))
    assert len(t) == 24 and t[0] == datetime(2000, 8, 22, 1) and t[-1] == datetime(2000, 8, 23)
    assert np.array_equal(w, v[1:25])


def test_read_series_refuses_what_it_cannot_find(tmp_path, bc):
    bc.fix()
    f = tmp_path / "x.wq02.hdf"
    write_output(f, bc)
    L = layout(bc)
    with pytest.raises(KeyError, match="no 'Salinity'"):
        read_series(f, L, "Salinity")
    L.face_loc[0] = ("Chester Creek", "Upstream Reach", "99")
    with pytest.raises(KeyError, match="no series for cell Chester Creek/Upstream Reach/99 - 13.18"):
        read_series(f, L)
    with h5py.File(tmp_path / "other.hdf", "w") as h:
        h["x"] = [1]
    with pytest.raises(ValueError, match="not a HEC-RAS water quality output"):
        read_series(tmp_path / "other.hdf", layout(bc))


def test_windows_keep_each_series_under_its_date_and_join_without_repeats(tmp_path):
    w = WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq",
                  FakeEngine(), 600, keep=tmp_path / "kept")
    hyd = tmp_path / "h.hdf"
    days = [datetime(2000, 8, 21), datetime(2000, 8, 22), datetime(2000, 8, 23)]
    for a, b in zip(days, days[1:]):
        _hydraulics(hyd, [[0, 0], [1, 1]])
        w.run(a, b, hyd, tmp_path / "none.c01")
    kept = sorted(p.name for p in (tmp_path / "kept").iterdir())
    assert kept == ["WaterQualityExamp.wq02.20000821T0000.hdf", "WaterQualityExamp.wq02.20000822T0000.hdf"]
    first = w.series(days[0], days[1], path=tmp_path / "kept" / kept[0])
    last = w.series(days[1], days[2])                       # the run folder's: the last window's
    assert np.array_equal(last[1], w.series(days[1], days[2], path=tmp_path / "kept" / kept[1])[1])
    times = first[0] + last[0]
    assert times == [days[0] + timedelta(hours=h) for h in range(1, 49)]
    assert not np.array_equal(first[1][-1], last[1][0])     # each window's own output, not the other's


def test_windows_keep_nothing_by_default(tmp_path):
    w = _windows(tmp_path)
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    with pytest.raises(FileNotFoundError, match="no water quality output"):
        w.series(datetime(2000, 8, 21), datetime(2000, 8, 22))
    w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01")
    assert w.keep is None and sorted(p.name for p in tmp_path.iterdir()) == ["h.hdf", "wq"]
    assert len(w.series(datetime(2000, 8, 21), datetime(2000, 8, 22))[0]) == 24


def _bmi_with(w, windows):
    """A HecRasBmi holding water quality windows that have run, without HEC-RAS (wq_series reads only these)."""
    from hecras_bmi import HecRasBmi
    m = HecRasBmi()
    m._open, m._wq, m.windows, m.start_datetime = True, w, windows, datetime(2000, 8, 21)
    return m


def test_bmi_wq_series_gives_seconds_and_needs_keep_wq_for_earlier_windows(tmp_path):
    hyd = tmp_path / "h.hdf"
    days = [datetime(2000, 8, 21), datetime(2000, 8, 22), datetime(2000, 8, 23)]
    for keep in (None, tmp_path / "kept"):
        w = WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq",
                      FakeEngine(), 600, keep=keep)
        windows = []
        m = _bmi_with(w, windows)
        with pytest.raises(ValueError, match="no window has run"):
            m.wq_series()
        for a, b in zip(days, days[1:]):
            _hydraulics(hyd, [[0, 0], [1, 1]])
            w.run(a, b, hyd, tmp_path / "none.c01")
            windows.append({"start": a, "end": b} | ({"wq_results": keep / w.kept_name(a)} if keep else {}))
        t, v = m.wq_series()
        assert t[0] == 86400 + 3600 and t[-1] == 2 * 86400 and v.shape == (24, 17)
        assert np.array_equal(m.wq_series(1)[1], v)
        if keep is None:
            with pytest.raises(ValueError, match="keep_wq = true"):
                m.wq_series(0)
        else:
            t0, v0 = m.wq_series(0, "DO")
            assert t0[0] == 3600 and t0[-1] == 86400 and v0.shape == (24, 17)
    m._wq = None
    with pytest.raises(ValueError, match="no water quality"):
        m.wq_series()


# ---------------------------------------------------------------- lateral inflows in the .bc## (fix of 0.5.0)

SI = DATA / "models" / "nutrient-si"   # tools/si_units_probe.py: a point lateral, three uniform ones, SI units
LATS = ["Lateral Uniform Lateral: Chester Creek Upstream Reach 13.18 - 12.75",
        "Lateral Uniform Lateral: Chester Creek Upstream Reach 10.2 - 9.35",
        "Lateral Point Lateral: Chester Creek Upstream Reach 8.5",
        "Lateral Uniform Lateral: Chester Creek Upstream Reach 5.95 - 5.10"]


def test_layout_lists_the_lateral_flow_series():
    b = Bc.read(SI / "WaterQualityExamp.bc02")
    L = layout(b)
    assert L.laterals == LATS
    # an SI .bc## holds them in m3 s-1, as the .u## gave them (the .b## has cfs)
    s = {x.label: x for x in b.series()}
    assert [s[k].pairs(b.lines)[0][1] for k in LATS] == ["1", "1", ".5", "-1"]


def test_lateral_label_matches_the_b_series():
    from hecras_bmi.plan import find_series
    from hecras_bmi.wq import lateral_label

    L = layout(Bc.read(SI / "WaterQualityExamp.bc02"))
    keys = [s.key for s in find_series((SI / "WaterQualityExamp.b02").read_text().split("\n")) if s.kind == "flow"]
    got = {k: lateral_label(k, L) for k in keys}
    assert got == {
        "Upstream Flow Hydrograph - River: Chester Creek  Reach: Upstream Reach  RS: 13.6": None,
        "Uniform Lateral Inflow Time Series - River: Chester Creek  Reach: Upstream Reach  RS: 13.18 to 12.75": LATS[0],
        "Uniform Lateral Inflow Time Series - River: Chester Creek  Reach: Upstream Reach  RS: 10.2 to 9.35": LATS[1],
        "Uniform Lateral Inflow Time Series - River: Chester Creek  Reach: Upstream Reach  RS: 5.95 to 5.10": LATS[3],
        "Lateral Inflow Time Series - River: Chester Creek  Reach: Upstream Reach  RS: 8.5 to 7.65": LATS[2]}


def _si_windows(tmp_path, engine):
    return WqWindows(SI / "WaterQualityExamp.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq", engine, 600)


def test_held_laterals_are_written_with_their_sign_and_read_back(tmp_path):
    eng = FakeEngine()
    w = _si_windows(tmp_path, eng)
    w.held_lat[LATS[2]] = [(0.0, 0.0429644)]                    # a flow held over the window
    w.held_lat[LATS[3]] = [(0.0, -2.5), (0.5, -1.25)]          # a withdrawal, as a series: kept as given
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01")
    b = eng.bcs[0]
    s = {x.label: x.pairs(b.lines) for x in b.series()}
    last = round(1 + 2 * 600 / 86400, 8)
    assert s[LATS[2]] == [(0.0, "0.0429644"), (last, "0.0429644")]
    assert s[LATS[3]] == [(0.0, "-2.5"), (0.5, "-1.25"), (last, "-1.25")]
    assert s[LATS[0]] == [(d, "1") for d in (0.0, 1.0, 2.0, 3.0, 4.0)]   # not held: the plan's own, shifted


def test_held_lateral_must_start_at_the_window(tmp_path):
    w = _si_windows(tmp_path, FakeEngine())
    w.held_lat[LATS[0]] = [(0.25, 1.0)]
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    with pytest.raises(ValueError, match="day 0"):
        w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01")


def test_a_lateral_that_does_not_read_back_stops_the_window(tmp_path, monkeypatch):
    w = _si_windows(tmp_path, FakeEngine())
    w.held_lat[LATS[0]] = [(0.0, 3.0)]
    real = Bc.write

    def bad(self, path):   # a writer that drops the change
        for k, l in enumerate(self.lines):
            self.lines[k] = l.replace("           3", "           1")
        real(self, path)
    monkeypatch.setattr(Bc, "write", bad)
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    with pytest.raises(WqEngineError, match="reads back as"):
        w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01")


def test_saline_lateral_set_through_the_bmi_matches_the_studys_plan():
    """The Saline-Raisin study's dewatering set on plan 01's empty lateral through the BMI, against the study's plan 03
    with the same flow in its .u## (scripts/saline_lateral_test.py). Needs the study's staged plans
    (HECRAS_BMI_SALINE=<study>/data/ras/stage), HEC's Linux engine and the Windows water quality engine."""
    import os
    import shutil
    import sys
    stage = os.environ.get("HECRAS_BMI_SALINE")
    if not stage:
        pytest.skip("needs the Saline-Raisin study's staged plans: set HECRAS_BMI_SALINE=<study>/data/ras/stage")
    from conftest import ENGINE
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from saline_lateral_test import main
    work = Path.home() / ".cache" / "hecras-bmi-saline-test"   # under the home folder, which the VM shares
    shutil.rmtree(work, ignore_errors=True)
    try:
        assert main([stage, "--days", "2", "--work", str(work), "--engine", str(ENGINE)]) == 0
    finally:
        shutil.rmtree(work, ignore_errors=True)
