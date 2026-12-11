"""The water quality input (.bc##) and restart handling, against HEC-RAS 7.0.1's own files.

wq_nutrient_unsteady.bc02: written by Ras.exe 7.0.1 for an unsteady variant of HEC's Nutrient Example (HEC's
6.6 example data, Chester Creek, nine constituents; the variant adds a constant inflow and three uniform laterals
so the plan is unsteady; tools/nutrient_unsteady.py).
wq_nutrient_day1.wqrst: the engine's restart at day 1 of that model, run with fixed 600 s steps.
"""
from datetime import datetime
from pathlib import Path

import h5py
import numpy as np
import pytest

from hecras_bmi.wq import TS, Bc, WqEngineError, WqWindows, fmt8, layout, met_series, read_restart, step_range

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


class FakeEngine:
    """Stands in for RasWaterQuality.exe: checks the window's .bc and writes a restart one unit warmer."""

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
