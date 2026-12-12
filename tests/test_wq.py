"""The water quality input (.bc##) and restart handling, against HEC-RAS 7.0.1's own files.

wq_nutrient_unsteady.bc02: written by Ras.exe 7.0.1 for an unsteady variant of HEC's Nutrient Example (HEC's
6.6 example data, Chester Creek, nine constituents; the variant adds a constant inflow and three uniform laterals
so the plan is unsteady; tools/nutrient_unsteady.py).
wq_nutrient_day1.wqrst: the engine's restart at day 1 of that model, run with fixed 600 s steps.
"""
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import h5py
import numpy as np
import pytest

from hecras_bmi.wq import (TS, Bc, WqEngineError, WqWindows, fmt8, layout, met_series, read_output, read_restart,
                           read_series, step_range, value12)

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
    kept = sorted(p.name for p in (tmp_path / "kept").iterdir() if p.suffix == ".hdf")
    assert kept == ["WaterQualityExamp.wq02.20000821T0000.hdf", "WaterQualityExamp.wq02.20000822T0000.hdf"]
    # the message files beside them (the engine's binary output too, when it writes one)
    assert sorted(p.name for p in (tmp_path / "kept").iterdir() if p.suffix != ".hdf") == [
        "WaterQualityExamp.wq_msg02.20000821T0000", "WaterQualityExamp.wq_msg02.20000822T0000"]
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


# ---------------------------------------------------------------- the engine's own outputs (0.6.0)
#
# wq_nutrient_day1.wq02 and .wq_msg02: RasWaterQuality.exe 7.0.1's binary output and message file for day 1 of the
# unsteady Nutrient model run through the BMI with pathways (q_net and its five parts), the summary and output at
# every 600 s step (scripts/wq_outputs_test.py), cut to the header and the first seven rows (the message file to
# its first eight summary rows and its closing lines).

def _out():
    from hecras_bmi.wq import read_output
    return read_output(DATA / "wq_nutrient_day1.wq02", layout(Bc.read(DATA / "wq_nutrient_unsteady.bc02")))


def test_read_output_reads_the_engines_binary():
    o = _out()
    assert o.start == datetime(2000, 8, 21)
    assert np.allclose(o.days * 86400, [0, 600, 1200, 1800, 2400, 3000, 3600], atol=1e-6)
    assert o.cells.shape == (7, 17, 49)
    assert o.names[:9] == NAMES[:8] + ["Water Temperature"] and o.names[9:17] == [
        "Depth", "Velocity", "Shear Velocity", "Flow", "Slope", "Top Width", "Surface Area", "Volume"]
    assert o.units[o.names.index("Volume")] == "m3" and o.units[o.names.index("Flow")] == "m3/s"
    assert o.names.count("q_net") == 2           # each pathway twice; the first holds the values
    # the boundary records carry the constituents, not the hydraulics
    assert sorted(o.boundaries) == ["Chester Creek/Upstream Reach/0 DS Boundary",
                                    "Chester Creek/Upstream Reach/13.6 US Boundary"]
    us = o.boundaries["Chester Creek/Upstream Reach/13.6 US Boundary"]
    assert np.all(np.isfinite(us[:, o.names.index("Water Temperature")]))
    assert np.all(np.isnan(us[:, o.names.index("Volume")]))


def test_read_output_hydraulics_and_pathways_hold_together():
    from hecras_bmi.wq import hydraulics, pathways
    o = _out()
    h = hydraulics(o)
    r = slice(1, None)                            # row 0, the run's start, has no hydraulics yet (0)
    assert np.all(h["volume"][0] == 0)
    assert np.allclose(h["depth"][r], h["volume"][r] / h["surface_area"][r], rtol=1e-6)
    assert np.all(h["flow"][r] > 0)
    p = pathways(o, ["q_net", "q_solar0", "q_longwave_down", "q_longwave_up", "q_latent", "q_sensible"])
    parts = p["q_solar0"] + p["q_longwave_down"] + p["q_longwave_up"] + p["q_latent"] + p["q_sensible"]
    assert np.allclose(parts, p["q_net"], atol=1e-3)
    # the engine's shortwave, in W m-2, is the solar term
    assert np.array_equal(p["q_solar0"], o.column("Solar Radiation"))
    with pytest.raises(KeyError, match="output flag"):
        pathways(o, ["TeqC"])


def test_engine_cell_length_is_the_cross_sections_zstrt():
    """HEC-RAS 7.0.1's engine takes a cell's length as its upstream cross section's ZSTRT (the start elevation of
    its property tables), not the reach length; its volume and surface area follow (docs/water-quality.md)."""
    o = _out()
    with h5py.File(DATA / "models" / "nutrient-si" / "WaterQualityExamp.p02.tmp.hdf") as h:
        x = h["Geometry/GeomPreprocess/XSEC Properties"]
        zstrt, length = x["ZSTRT"][:17].astype(float), x["SLGCH"][:17].astype(float)
    assert np.allclose(o.lengths, zstrt, rtol=1e-6)
    assert not np.allclose(o.lengths, length, rtol=0.5)       # 1676 m against 420-850 m


def test_property_tables_are_the_cross_sections_in_order_then_inline_structures():
    """HEC-RAS's preprocessor writes one property table per cross section, in the cross sections' order, then one per
    inline structure; bridges get none. So the j-th table is the j-th cross section's own, below a structure too, which
    is how the water quality engine reads them and what set_cell_lengths relies on (docs/water-quality.md, "Property
    tables below a structure"). HEC's Bald Eagle: 178 cross sections, 10 bridges, an inline weir at RS 81500."""
    with h5py.File(DATA / "models" / "baldeagle-1d" / "BaldEagle.p01.tmp.hdf") as h:
        info = h["Geometry/GeomPreprocess/Property Tables/XSEC Info"][:]
        val = h["Geometry/GeomPreprocess/Property Tables/XSEC Value"][:]
        se = h["Geometry/Cross Sections/Station Elevation Values"][:]
        si = h["Geometry/Cross Sections/Station Elevation Info"][:]
        nodes = [t.decode().strip() for t in h["Geometry/GeomPreprocess/Node Info/Node Attributes"]["Type"]]
        kinds = [s["Type"].decode().strip() for s in h["Geometry/Structures/Attributes"][:]]
        row = h["Geometry/Structures/Table Info"][kinds.index("Inline")]
        i0, n = row["Centerline Profile (Index)"], row["Centerline Profile (Count)"]
        crest = h["Geometry/Structures/Profile Data"][i0:i0 + n, 1].min()     # the weir's centerline profile
    low = np.array([se[s:s + n, 1].min() for s, n in si])
    start = val[info[:, 0], 0]
    assert nodes.count("Bridge") == 10 and nodes.count("Inline Weir") == 1
    assert len(info) == len(low) + 1
    assert np.array_equal(start[:len(low)], low)                    # each table starts at its own lowest point
    assert np.sum(np.abs(start[1:len(low) + 1] - low) < 1e-3) < 5     # not the next node's
    assert kinds.count("Inline") == 1 and start[-1] == crest == 657.0   # the weir's table, last, from its crest


def test_read_output_cuts_rows_and_follows_the_layout(tmp_path):
    from hecras_bmi.wq import read_output
    o = _out()
    c = o.cut(datetime(2000, 8, 21), datetime(2000, 8, 21, 0, 30))
    assert [t.minute for t in c.times()] == [10, 20, 30] and c.cells.shape[0] == 3
    lay = layout(Bc.read(DATA / "wq_nutrient_unsteady.bc02"))
    lay.cell_faces = lay.cell_faces[::-1]                          # another grid order
    r = read_output(DATA / "wq_nutrient_day1.wq02", lay)
    assert np.array_equal(r.cells, o.cells[:, ::-1], equal_nan=True)
    lay.cell_faces = [(1, 3)]
    with pytest.raises(KeyError, match="no record for cell"):
        read_output(DATA / "wq_nutrient_day1.wq02", lay)


def test_read_output_refuses_what_it_cannot_read(tmp_path):
    from hecras_bmi.wq import read_output
    b = (DATA / "wq_nutrient_day1.wq02").read_bytes()
    (tmp_path / "cut.wq02").write_bytes(b[:-100])
    with pytest.raises(ValueError, match="whole number"):
        read_output(tmp_path / "cut.wq02")
    (tmp_path / "other.wq02").write_bytes(b"Version 4.0 March 2008" + b[22:])
    with pytest.raises(ValueError, match="not a HEC-RAS water quality output"):
        read_output(tmp_path / "other.wq02")
    k = b.index(b"NUMBER OF STORAGE AREAS (SA)") + 32
    (tmp_path / "sa.wq02").write_bytes(b[:k] + np.int32(2).tobytes() + b[k + 4:])
    with pytest.raises(NotImplementedError, match="storage area"):
        read_output(tmp_path / "sa.wq02")


def test_read_summary_reads_the_continuity_table(tmp_path):
    from hecras_bmi.wq import read_summary
    days, c = read_summary(DATA / "wq_nutrient_day1.wq_msg02")
    assert np.allclose(days * 86400, np.arange(1, 9) * 600, atol=0.1)
    assert c["cells"][0] == 141634.0 and c["reach_in"][0] == 450.0 and c["error"][0] == 444.1
    assert c["lateral_out"][5] == 600.0          # the model's -1 m3 s-1 lateral: 600 m3 a 600 s step
    (tmp_path / "m").write_bytes(b"Maximum Time Step =   10.00 min\r\n")
    with pytest.raises(ValueError, match="no system summary"):
        read_summary(tmp_path / "m")


def test_windows_write_the_output_flags(tmp_path):
    eng = FakeEngine()
    w = WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq", eng, 600,
                  pathways=["q_net", "TeqC"], summary=True, every_step=True)
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    with h5py.File(hyd, "r+") as h:
        del h["Event Conditions"]
    with h5py.File(DATA / "models" / "nutrient-si" / "WaterQualityExamp.p02.tmp.hdf") as k, h5py.File(hyd, "r+") as h:
        h.require_group("Event Conditions")
        k.copy(k["Event Conditions/Water Quality"], h["Event Conditions"], "Water Quality")
    w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01")
    b = eng.bcs[0]
    assert b.get("System Summary") == "T"
    assert float(b.get("Output Interval")) == 600 / 86400 and b.get("Output Interval") == repr(600 / 86400)
    assert float(b.get("Pathway Time Step(d)")) == 600 / 86400
    with h5py.File(tmp_path / "wq" / "WaterQualityExamp.p02.hdf") as h:
        x = h["Event Conditions/Water Quality/Kinetics Libraries/TemperatureEnergyBudget/Pathways"][()]
        on = {n.decode().strip(): int(v) for n, v in zip(x["Pathway Name"], x["Output"])}
    assert on["q_net"] == 1 and on["TeqC"] == 1 and on["q_latent"] == 0
    w.pathways = ["q_nett"]
    with pytest.raises(WqEngineError, match="no pathway"):
        w.run(datetime(2000, 8, 22), datetime(2000, 8, 23), hyd, tmp_path / "none.c01")


def test_windows_leave_the_template_flags_alone_by_default(tmp_path):
    eng = FakeEngine()
    w = WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq", eng, 600)
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01")
    t = w.template
    assert [eng.bcs[0].get(k) for k in ("System Summary", "Output Interval", "Pathway Time Step(d)")] == \
        [t.get(k) for k in ("System Summary", "Output Interval", "Pathway Time Step(d)")]


def test_saline_output_volumes_from_the_geometry():
    """The engine's cell volumes on the Saline-Raisin study's 99-day run (its plan 03, kept by the study): each
    cell's volume is the mean of its two faces' flow areas, at the plan HDF's water surfaces, times the engine's
    length (ZSTRT), and their sum is the reach's water as the engine holds it (HECRAS_BMI_SALINE=<study>/data/ras/stage)."""
    import os
    stage = os.environ.get("HECRAS_BMI_SALINE")
    if not stage:
        pytest.skip("needs the Saline-Raisin study: set HECRAS_BMI_SALINE=<study>/data/ras/stage")
    from hecras_bmi.wq import hydraulics, read_output
    run = Path(stage).parent / "runs" / "p03_unbroken" / "run" / "wq"
    o = read_output(run / "Saline.wq03", layout(Bc.read(run / "Saline.bc03")))
    h = hydraulics(o)
    assert o.cells.shape == (2378, 126, 16)
    with h5py.File(run / "Saline.p03.hdf") as f:
        pt = f["Geometry/Cross Sections/Property Tables"]
        info, val = pt["XSEC Info"][:], pt["XSEC Value"][:].astype(float)
        ts = f[TS]
        ws = ts["Cross Sections/Water Surface"][:].astype(float)
        zstrt = f["Geometry/GeomPreprocess/XSEC Properties/ZSTRT"][:].astype(float)
    k = 1500                                     # a row the plan HDF and the engine share (hourly)
    area = []
    for j in range(127):
        s, n, _ = info[j]
        t = val[s:s + n]
        area.append(sum(np.interp(ws[k, j], t[:, 0], t[:, c]) for c in (1, 2, 3)))
    area = np.array(area)
    want = (area[:-1] + area[1:]) / 2 * zstrt[:126]
    assert np.allclose(o.lengths, zstrt[:126], rtol=1e-6)
    r = np.abs(h["volume"][k] / want - 1)
    # a few cells, where the water sits near the bottom of their property tables, interpolate them a little
    # differently (one, 4297 - 4147, by 12%)
    assert (r < 1e-3).sum() >= 115 and (r < 0.02).sum() >= 125
    assert h["volume"][k].sum() == pytest.approx(want.sum(), rel=1e-2)


# ---------------------------------------------------------------- cell length (cell_length = "channel")

WIN = DATA / "projects" / "nutrient-unsteady-win" / "WaterQualityExamp.p02.hdf"   # Windows HEC-RAS 7.0.1's own


def _datasets(path) -> dict:
    out = {}
    with h5py.File(path) as h:
        h.visititems(lambda k, o: out.__setitem__(k, o[()]) if isinstance(o, h5py.Dataset) else None)
    return out


def _same(x, y) -> bool:
    x, y = np.asarray(x), np.asarray(y)
    return x.dtype == y.dtype and x.shape == y.shape and x.tobytes() == y.tobytes()


def test_cell_lengths_are_zstrt_for_the_engine_and_slgch_for_the_channel():
    from hecras_bmi.wq import cell_lengths
    lay = layout(Bc.read(DATA / "wq_nutrient_unsteady.bc02"))
    eng, ch = cell_lengths(WIN, lay)
    with h5py.File(WIN) as h:
        x = h["Geometry/GeomPreprocess/XSEC Properties"]
        assert np.array_equal(eng, x["ZSTRT"][:17].astype(float))
        assert np.array_equal(ch, x["SLGCH"][:17].astype(float))
    assert ch[:3].round(3).tolist() == [420.0, 430.0, 850.0] and eng[0] == pytest.approx(1676.15, abs=1e-3)
    merged = layout(Bc.read(DATA / "wq_nutrient_unsteady.bc02"))
    merged.cell_faces = [(1, 3)] + merged.cell_faces[2:]           # a cell over two reach lengths
    assert cell_lengths(WIN, merged)[1][0] == pytest.approx(850.0, abs=1e-3)
    merged.cell_faces = [(3, 1)]
    with pytest.raises(ValueError, match="upstream first"):
        cell_lengths(WIN, merged)


def test_set_cell_lengths_moves_elevations_and_keeps_every_depth(tmp_path):
    """ZSTRT becomes the channel length at each cell's upstream cross section, and every elevation the engine reads
    there moves with it: depths, and so flow areas and top widths, stay as they were (to single precision)."""
    from hecras_bmi.wq import XSEC, XSEC_TABLES, set_cell_lengths
    hdf = tmp_path / "p.hdf"
    shutil.copy2(WIN, hdf)
    lay = layout(Bc.read(DATA / "wq_nutrient_unsteady.bc02"))
    got = set_cell_lengths(hdf, lay)
    a, b = _datasets(WIN), _datasets(hdf)
    ws = f"{TS}/Cross Sections/Water Surface"
    moved = {f"{XSEC}/{k}" for k in ("ELV", "ZMN", "ZSTRT")} | {f"{XSEC_TABLES}/XSEC Value", ws}
    # nothing else changes, byte for byte (HEC-RAS links the property tables under Geometry/Cross Sections too)
    changed = {k.replace("Geometry/Cross Sections/Property Tables", XSEC_TABLES) for k in a if not _same(a[k], b[k])}
    assert changed == moved
    zs = b[f"{XSEC}/ZSTRT"].astype(float)
    assert np.allclose(zs[:17], got, rtol=1e-6) and np.allclose(got[:3], [420, 430, 850], atol=1e-3)
    assert zs[17] == a[f"{XSEC}/ZSTRT"][17]                      # the last section starts no cell: left alone
    d = zs - a[f"{XSEC}/ZSTRT"].astype(float)
    for k in ("ELV", "ZMN"):
        assert np.allclose(b[f"{XSEC}/{k}"].astype(float) - a[f"{XSEC}/{k}"].astype(float), d, atol=2e-4)
    depth0 = a[ws].astype(float) - a[f"{XSEC}/ZMN"].astype(float)
    depth1 = b[ws].astype(float) - b[f"{XSEC}/ZMN"].astype(float)
    assert np.abs(depth1 - depth0).max() < 2e-4
    with h5py.File(WIN) as h0, h5py.File(hdf) as h1:
        info, v0, v1 = (h0[f"{XSEC_TABLES}/XSEC Info"][:], h0[f"{XSEC_TABLES}/XSEC Value"][:],
                        h1[f"{XSEC_TABLES}/XSEC Value"][:])
    for j in range(18):
        s, n = info[j][0], info[j][1]
        for c in (2, 16):                                         # channel flow area, top width
            x0 = np.interp(a[ws][:, j], v0[s:s + n, 0], v0[s:s + n, c])
            x1 = np.interp(b[ws][:, j], v1[s:s + n, 0], v1[s:s + n, c])
            assert np.allclose(x1, x0, rtol=2e-3, atol=1e-6)
        assert np.array_equal(v1[s:s + n, 1:], v0[s:s + n, 1:])   # only elevations move


class ZstrtEngine(FakeEngine):
    """FakeEngine that also writes the binary output, its cell lengths taken as HEC-RAS 7.0.1's engine takes
    them: each cell's upstream cross section's ZSTRT in the plan HDF it was given."""

    def __init__(self, length=None):
        super().__init__()
        self.length = length

    def run(self, folder, hdf_name):
        super().run(folder, hdf_name)
        from hecras_bmi.wq import cell_lengths
        lay = layout(self.bcs[-1])
        new = cell_lengths(Path(folder) / hdf_name, lay)[0] if self.length is None else self.length
        b = (DATA / "wq_nutrient_day1.wq02").read_bytes()
        for old, x in zip(read_output(DATA / "wq_nutrient_day1.wq02", lay).lengths, new):
            k = b.index(np.float32(old).tobytes())
            b = b[:k] + np.float32(x).tobytes() + b[k + 4:]
        (Path(folder) / "WaterQualityExamp.wq02").write_bytes(b)
        return 0.0


def test_windows_leave_hec_ras_files_alone_by_default(tmp_path):
    eng = ZstrtEngine()
    w = WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq", eng, 600)
    assert w.cell_length == "engine"
    w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), WIN, tmp_path / "none.c01")
    a, b = _datasets(WIN), _datasets(tmp_path / "wq" / "WaterQualityExamp.p02.hdf")
    assert all(_same(a[k], b[k]) for k in a) and w.lengths is None
    assert read_output(w.binary, w.layout).lengths[0] == pytest.approx(1676.15, abs=1e-3)


def test_windows_set_the_channel_length_and_check_the_engine_took_it(tmp_path):
    w = WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq",
                  ZstrtEngine(), 600, cell_length="channel")
    w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), WIN, tmp_path / "none.c01")
    assert np.allclose(read_output(w.binary, w.layout).lengths, w.lengths, rtol=1e-6)
    assert w.lengths[:3].round(3).tolist() == [420.0, 430.0, 850.0]
    with h5py.File(WIN) as h:                                     # the source is untouched
        assert h["Geometry/GeomPreprocess/XSEC Properties/ZSTRT"][0] == pytest.approx(1676.15, abs=1e-3)
    w2 = WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq2",
                   ZstrtEngine(length=np.full(17, 1676.0)), 600, cell_length="channel")
    with pytest.raises(WqEngineError, match="doesn't read the cell length as 7.0.1"):
        w2.run(datetime(2000, 8, 21), datetime(2000, 8, 22), WIN, tmp_path / "none.c01")
    with pytest.raises(ValueError, match="cell_length must be one of"):
        WqWindows(DATA / "wq_nutrient_unsteady.bc02", "WaterQualityExamp", "02", "01", tmp_path / "wq3",
                  ZstrtEngine(), 600, cell_length="reach")


# ---------------------------------------------------------------- series over a window (0.8.0)

def test_a_series_for_one_window_replaces_the_held_value_and_reads_back(tmp_path):
    eng = FakeEngine()
    w = _si_windows(tmp_path, eng)
    k = w.layout.boundaries.index(("Water Temperature", "Chester Creek Upstream Reach 13.6"))
    w.held_bnd[k] = 21.5
    w.held_lat[LATS[2]] = [(0.0, 0.5)]
    hyd = tmp_path / "h.hdf"
    _hydraulics(hyd, [[0, 0], [1, 1]])
    lat = [(h / 24, 0.05 * (1 + 1.5 * np.cos(np.pi * h / 12))) for h in range(25)]
    temp = [(h / 24, float(value12(15 + 4 * np.sin(np.pi * h / 12)))) for h in range(25)]
    w.run(datetime(2000, 8, 21), datetime(2000, 8, 22), hyd, tmp_path / "none.c01", series_lat={LATS[2]: lat},
          series_bnd={k: temp})
    b = eng.bcs[0]
    s = {x.label: x.pairs(b.lines) for x in b.series()}
    last = round(1 + 2 * 600 / 86400, 8)
    assert s[LATS[2]] == [(round(d, 8), value12(q)) for d, q in lat] + [(last, value12(lat[-1][1]))]
    assert s["Water Temperature at: Chester Creek Upstream Reach 13.6"] == \
        [(round(d, 8), value12(x)) for d, x in temp] + [(last, value12(temp[-1][1]))]
    assert w.bc is not None
    w.run(datetime(2000, 8, 22), datetime(2000, 8, 23), hyd, tmp_path / "none.c01")    # the next: held again
    s = {x.label: x.pairs(eng.bcs[1].lines) for x in eng.bcs[1].series()}
    assert s[LATS[2]] == [(0.0, "0.5"), (last, "0.5")]
    assert s["Water Temperature at: Chester Creek Upstream Reach 13.6"] == [(0.0, "21.5"), (last, "21.5")]


def test_equal_points_inside_a_series_are_left_out():
    """A constant as many points is the constant as two (the engine interpolates between equal values with a
    rounding that differs per segment); a series' changing points are all kept."""
    last = 1 + 2 * 600 / 86400
    assert WqWindows._window_points([(h / 24, 15.0) for h in range(25)], last) == [(0.0, 15.0), (last, 15.0)]
    assert WqWindows._window_points([(0.0, 15.0), (1.0, 15.0)], last) == [(0.0, 15.0), (last, 15.0)]
    pts = [(0.0, 1.0), (0.25, 1.0), (0.5, 1.0), (0.75, 2.0), (1.0, 2.0)]
    assert WqWindows._window_points(pts, last) == [(0.0, 1.0), (0.5, 1.0), (0.75, 2.0), (last, 2.0)]
    # equal as the .bc## writes them (twelve characters), not as given
    assert WqWindows._window_points([(0.0, 1.0), (0.5, 1.00000001), (1.0, 1.0)], last) == [(0.0, 1.0), (last, 1.0)]


def test_series_through_both_engines(tmp_path):
    """scripts/wq_series_test.py on the SI Nutrient plan, cell_length "engine" and "channel": constants given as
    series run bit-identical to set_value's, and a varying series reaches the .bc## and the engine. Needs HEC's Linux
    engine and the Windows water quality engine (HECRAS_BMI_WQ=1); with HECRAS_BMI_SALINE=<study>/data/ras/stage, the
    Saline-Raisin study's plan 01 too."""
    import os
    import shutil
    import sys
    if os.environ.get("HECRAS_BMI_WQ") != "1":
        pytest.skip("needs the Windows water quality engine: set HECRAS_BMI_WQ=1")
    from conftest import ENGINE
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from wq_series_test import main
    cases = [(SI / "WaterQualityExamp.p02.tmp.hdf", "8.5 to 7.65", "0.05", "600")]
    stage = os.environ.get("HECRAS_BMI_SALINE")
    if stage:
        cases.append((Path(stage) / "p01" / "Saline.p01.tmp.hdf", "18247 to 18097", "0.04296", "60"))
    work = Path.home() / ".cache" / "hecras-bmi-series-test"   # under the home folder, which the VM shares
    try:
        for plan, lat, q, step in cases:
            for length in ("engine", "channel"):
                shutil.rmtree(work, ignore_errors=True)
                assert main([str(plan), "--lateral", lat, "--q", q, "--step", step, "--days", "2",
                             "--cell-length", length, "--work", str(work), "--engine", str(ENGINE)]) == 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_a_saved_run_with_water_quality_continues_bit_identical(tmp_path):
    """scripts/save_state_test.py with water quality on the SI Nutrient plan, cell_length "engine" and "channel": a
    run saved after a window and loaded in a new process continues bit-identical to the run unbroken. Needs HEC's
    Linux engine and the Windows water quality engine (HECRAS_BMI_WQ=1); with HECRAS_BMI_SALINE=<study>/data/ras/stage,
    the Saline-Raisin study's plan 01 too."""
    import os
    import shutil
    import sys
    if os.environ.get("HECRAS_BMI_WQ") != "1":
        pytest.skip("needs the Windows water quality engine: set HECRAS_BMI_WQ=1")
    from conftest import ENGINE
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from save_state_test import main
    cases = [(SI / "WaterQualityExamp.p02.tmp.hdf", "600")]
    stage = os.environ.get("HECRAS_BMI_SALINE")
    if stage:
        cases.append((Path(stage) / "p01" / "Saline.p01.tmp.hdf", "60"))
    work = Path.home() / ".cache" / "hecras-bmi-save-state-test"   # under the home folder, which the VM shares
    try:
        for plan, step in cases:
            for length in ("engine", "channel"):
                assert main([str(plan), "--wq", "--step", step, "--cell-length", length, "--work", str(work),
                             "--engine", str(ENGINE)]) == 0
    finally:
        shutil.rmtree(work, ignore_errors=True)
