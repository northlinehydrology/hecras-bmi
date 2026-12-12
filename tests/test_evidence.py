"""The saved evidence for HEC-RAS 7.0.1's water quality findings (evidence/hec-ras-7.0.1) still says what its
READMEs say: the numbers are re-read from the saved extracts and run records, and the files the engine read are the
bytes recorded when it ran."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "evidence" / "hec-ras-7.0.1"
pytestmark = pytest.mark.skipif(not (ROOT / "check.py").exists(),
                                reason="the source tree's evidence folder: not here when the wheel is tested alone")


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location("evidence_check", ROOT / "check.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


VERSIONS = ["base", "ch2", "lr2", "x3", "dz-1500", "dz+2000"]
ZSTRT = [1676.15, 1676.15, 1676.15, 1676.15, 176.15, 3676.15]
CHANNEL = [420.0, 840.0, 420.0, 1260.0, 420.0, 420.0]
DEPTH = [0.211, 0.264, 0.211, 0.305, 0.211, 0.211]
WATER = [140044, 171346, 140055, 193945, 12967, 309435]
T_END = [17.90, 17.82, 17.90, 17.92, 13.49, 20.04]
T_END_CHANNEL = [14.84, 17.89, 14.84, 19.72, 14.84, 14.84]


def test_defect1_engine_length_is_zstrt(check):
    d = check.defect1()
    for i, v in enumerate(VERSIONS):
        e, c = d["runs"][v]["engine"], d["runs"][v]["channel"]
        # every cell's recorded length is its upstream cross section's ZSTRT, never the channel length
        assert e["engine_length_minus_zstrt_max"] < 0.01
        assert e["engine_length_minus_slgch_max"] > 700
        assert e["zstrt_first"] == pytest.approx(ZSTRT[i], abs=0.005)
        assert e["slgch_first"] == pytest.approx(CHANNEL[i], abs=0.005)
        assert e["engine_length_first"] == pytest.approx(ZSTRT[i], abs=0.005)
        assert e["surface_area_over_width_first"] == pytest.approx(ZSTRT[i], abs=0.05)
        assert round(e["depth_first"], 3) == DEPTH[i]
        assert round(e["water_in_cells_day2"]) == WATER[i]
        assert round(e["last_cell_end_C"], 2) == T_END[i]
        # volume = mean face flow area x ZSTRT; surface area = width x ZSTRT
        assert e["volume_over_meanarea_zstrt_median_dev"] < 2e-4
        assert e["volume_over_meanarea_zstrt_max_dev"] < 6e-3
        assert e["surface_area_over_width_zstrt_maxdev"] < 1e-4
        # with hecras-bmi's correction the engine takes the channel lengths and the datum no longer matters
        assert c["engine_length_minus_slgch_max"] < 0.01
        assert round(c["last_cell_end_C"], 2) == T_END_CHANNEL[i]
    b = d["runs"]["base"]["engine"]
    assert round(b["engine_length_total"]) == 28122 and round(b["channel_length_total"]) == 13600
    # ZSTRT is an elevation: it moves metre for metre with the datum
    assert d["runs"]["dz+2000"]["engine"]["zstrt_first"] - d["runs"]["dz-1500"]["engine"]["zstrt_first"] == \
        pytest.approx(3500, abs=0.01)
    # the saved table agrees with the arrays
    for row, v in zip(d["summary"], VERSIONS):
        e = d["runs"][v]["engine"]
        assert row["version"] == v
        assert float(row["engine_length_first_m"]) == pytest.approx(e["engine_length_first"], abs=0.006)
        assert int(row["water_in_cells_day2_m3"]) == round(e["water_in_cells_day2"])
        assert float(row["last_cell_end_C"]) == round(e["last_cell_end_C"], 2)
        assert float(row["last_cell_end_channel_C"]) == round(d["runs"][v]["channel"]["last_cell_end_C"], 2)


def test_defect1_probe_json_agrees(check):
    p = json.loads((ROOT / "1-cell-length-zstrt" / "probe.json").read_text())
    d = check.defect1()["runs"]
    for v in VERSIONS:
        for run in ("engine", "channel"):
            assert p[v][run]["reach_water_m3"] == round(d[v][run]["water_in_cells_day2"])
            assert p[v][run]["last_cell_end_C"] == round(d[v][run]["last_cell_end_C"], 3)


def test_defect2_bc_faults(check):
    d = check.defect2()
    want = {"as_written": (0, False, True, False), "step_increment_only": (164, False, False, True),
            "kinetics_only": (0, False, True, False), "both": (0, True, False, False)}
    for plan in ("engine_p01", "engine_p02"):
        for v, (code, complete, fatal, div0) in want.items():
            x = d["matrix"][plan][v]
            assert (x["exit_code"], x["complete"], x["fatal_bc"], x["divide_by_zero"]) == (code, complete, fatal, div0)
    assert any("Fatal Error - Opening reading input file" in l for l in d["ras_engine_lines"])
    assert d["ras_exit"] == ["Ras.exe exit code 0"]
    assert d["hec_shipped"]["step"] == ["Step Increment         = 1"]
    assert d["ras_written"] == {"step": [], "kin": ["Kinetics Update Freq   = 0"]}


def test_defect2_saved_bc_files_are_what_the_engine_read():
    r = json.loads((ROOT / "2-bc-faults" / "results.json").read_text())
    for plan, ext in (("engine_p01", "bc01"), ("engine_p02", "bc02")):
        for v, x in r[plan].items():
            f = ROOT / "2-bc-faults" / plan / v / f"WaterQualityExamp.{ext}"
            assert hashlib.sha256(f.read_bytes()).hexdigest() == x["bc_sha256"], f
    f = ROOT / "2-bc-faults" / "ras_steady_p01" / "WaterQualityExamp.bc01.as_written_by_Ras.exe_7.0.1"
    assert hashlib.sha256(f.read_bytes()).hexdigest() == r["ras"]["bc_sha256"]


def test_defect3_wq_window_not_in_bc(check):
    d = check.defect3()
    assert set(d) == {"control", "later_start", "earlier_end", "later_start_earlier_end", "later_start_1200"}
    assert len({x["bc02_sha256"] for x in d.values()}) == 1
    assert len({x["wq02_sha256"] for x in d.values()}) == 1
    for x in d.values():
        assert (x["sim_startdate"], x["sim_starttime"], x["sim_start"], x["sim_end"]) == ("21AUG2000", "0000", "0", "4")
        assert x["engine_days"] == [0.0, 4.0]
    f = ROOT / "3-wq-start-later" / "WaterQualityExamp.bc02.as_written_by_Ras.exe_every_version"
    assert hashlib.sha256(f.read_bytes()).hexdigest() == d["control"]["bc02_sha256"]


def test_ras_writes_the_same_bc02_each_time(check):
    """Defect 1's probe (08:38) and defect 3's control (15:27), both Ras.exe 7.0.1 on the same plan, Dec 12, 2026."""
    f = ROOT / "1-cell-length-zstrt" / "inputs" / "WaterQualityExamp.bc02.as_written_by_Ras.exe"
    assert hashlib.sha256(f.read_bytes()).hexdigest() == check.defect3()["control"]["bc02_sha256"]
