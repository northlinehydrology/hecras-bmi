"""Re-read the saved evidence for the three HEC-RAS 7.0.1 water quality findings and print the key numbers.

    python evidence/hec-ras-7.0.1/check.py

Needs numpy only (no HEC-RAS, no HDF). tests/test_evidence.py asserts what this returns, so the pack can't drift.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent
D1, D2, D3 = ROOT / "1-cell-length-zstrt", ROOT / "2-bc-faults", ROOT / "3-wq-start-later"
VERSIONS = ["base", "ch2", "lr2", "x3", "dz-1500", "dz+2000"]
WIDTH = 12.5   # m, the Nutrient Example's rectangular channel


def defect1() -> dict:
    """Per version and run: the table's numbers, recomputed from the arrays, and the checks behind the finding."""
    z = np.load(D1 / "extracts.npz")
    out = {}
    for v in VERSIONS:
        out[v] = {}
        for run in ("engine", "channel"):
            g = lambda k: z[f"{v}/{run}/{k}"]
            L, zs, ch = g("engine_length"), g("ZSTRT"), g("SLGCH")
            n = len(L)
            vol, sa, t = g("volume").astype(float), g("surface_area").astype(float), g("temperature").astype(float)
            k = len(g("days")) // 2
            A = g("xs_flow_area_hourly")
            meanA = (A[:, :n] + A[:, 1:n + 1]) / 2
            rows = g("engine_rows_hourly")
            wet = (meanA > 0) & (vol[rows] > 0)      # the engine's first row (day 0) carries no hydraulics (0)
            rv = vol[rows][wet] / (meanA * zs[:n])[wet]
            live = sa[:, 0] > 0
            out[v][run] = dict(
                zstrt_first=float(zs[0]), slgch_first=float(ch[0]), engine_length_first=float(L[0]),
                engine_length_minus_zstrt_max=float(np.max(np.abs(L - zs[:n]))),
                engine_length_minus_slgch_max=float(np.max(np.abs(L - ch[:n]))),
                engine_length_total=float(L.sum()), channel_length_total=float(ch[:n].sum()),
                surface_area_over_width_first=float(sa[k, 0] / WIDTH),
                surface_area_over_width_zstrt_maxdev=float(np.max(np.abs(sa[live] / (WIDTH * zs[:n]) - 1))),
                engine_rows=len(vol), rows_compared=int(wet.sum()),
                depth_first=float(vol[k, 0] / sa[k, 0]),
                water_in_cells_day2=float(vol[k].sum()),
                volume_over_meanarea_zstrt_median_dev=float(np.median(np.abs(rv - 1))),
                volume_over_meanarea_zstrt_max_dev=float(np.max(np.abs(rv - 1))),
                zstrt_minus_zmn_first=float(zs[0] - g("ZMN")[0]), zinc_first=float(g("ZINC")[0]),
                last_cell_end_C=float(t[-1, -1]))
    with open(D1 / "summary.csv") as f:
        summary = list(csv.DictReader(f))
    return dict(runs=out, summary=summary)


def defect2() -> dict:
    r = json.loads((D2 / "results.json").read_text())
    m = {plan: {v: dict(exit_code=r[plan][v]["exit_code"], complete=r[plan][v]["complete"],
                        fatal_bc=any("Fatal Error - Opening reading input file" in l for l in r[plan][v]["console_tail"]),
                        divide_by_zero=any("integer divide by zero" in l for l in r[plan][v]["console_tail"]))
                for v in r[plan]} for plan in ("engine_p01", "engine_p02")}
    hec = (D2 / "ras_steady_p01" / "WaterQualityExamp.bc01.as_shipped_by_HEC").read_bytes().decode("latin-1")
    ras = (D2 / "ras_steady_p01" / "WaterQualityExamp.bc01.as_written_by_Ras.exe_7.0.1").read_bytes().decode("latin-1")
    head = lambda s, key: [l for l in s.split("\r\n") if l.startswith(key)]
    return dict(matrix=m, ras_engine_lines=r["ras"]["engine_lines"], ras_exit=r["ras"]["ras_exit_line"],
                hec_shipped=dict(step=head(hec, "Step Increment"), kin=head(hec, "Kinetics Update Freq")),
                ras_written=dict(step=head(ras, "Step Increment"), kin=head(ras, "Kinetics Update Freq")))


def defect3() -> dict:
    r = json.loads((D3 / "results.json").read_text())
    return {v: dict(wq_period=x["wq_period"], sim_startdate=x["bc02_header"]["Sim StartDate"],
                    sim_starttime=x["bc02_header"]["Sim StartTime"], sim_start=x["bc02_header"]["Sim Start (days)"],
                    sim_end=x["bc02_header"]["Sim End   (days)"], bc02_sha256=x["bc02_sha256"],
                    engine_days=[x["engine_first_day"], x["engine_last_day"]], wq02_sha256=x["wq02_sha256"])
            for v, x in r.items()}


def main() -> int:
    d1 = defect1()
    print("Defect 1: the engine's cell length is ZSTRT (HEC's Nutrient Example, unsteady; first cell)")
    print(f"{'version':9} {'ZSTRT':>9} {'channel':>8} {'engine L':>9} {'SA/12.5':>9} {'depth':>6} {'water d2':>9} "
          f"{'T end':>6} {'T end, channel L':>17} {'max|L-ZSTRT|':>12}")
    for v in VERSIONS:
        e, c = d1["runs"][v]["engine"], d1["runs"][v]["channel"]
        print(f"{v:9} {e['zstrt_first']:9.2f} {e['slgch_first']:8.1f} {e['engine_length_first']:9.2f} "
              f"{e['surface_area_over_width_first']:9.2f} {e['depth_first']:6.3f} {e['water_in_cells_day2']:9.0f} "
              f"{e['last_cell_end_C']:6.2f} {c['last_cell_end_C']:17.2f} {e['engine_length_minus_zstrt_max']:12.3g}")
    b = d1["runs"]["base"]["engine"]
    print(f"  base: cells sum to {b['engine_length_total']:.0f} m in the engine against {b['channel_length_total']:.0f}"
          f" m of channel; volume / (mean face area x ZSTRT): median |dev| {b['volume_over_meanarea_zstrt_median_dev']:.2e},"
          f" max {b['volume_over_meanarea_zstrt_max_dev']:.2e}; ZSTRT - ZMN = {b['zstrt_minus_zmn_first']:.3f} m,"
          f" ZINC = {b['zinc_first']:.3f} m")
    d2 = defect2()
    print("\nDefect 2: RasWaterQuality.exe on the .bc## Ras.exe 7.0.1 writes")
    print(f"  HEC's shipped .bc01: {d2['hec_shipped']}; Ras.exe 7.0.1's: {d2['ras_written']}")
    print(f"  Ras.exe's own run of the engine: {d2['ras_engine_lines']} ({d2['ras_exit']})")
    for plan, m in d2["matrix"].items():
        for v, x in m.items():
            print(f"  {plan} {v:20} exit {x['exit_code']:>4}  complete {x['complete']!s:5}  fatal .bc read "
                  f"{x['fatal_bc']!s:5}  integer divide by zero {x['divide_by_zero']}")
    print("\nDefect 3: Ras.exe 7.0.1 -c and the plan's water quality start and end")
    for v, x in defect3().items():
        print(f"  {v:24} WQ {x['wq_period'][0]} to {x['wq_period'][1]} -> .bc02 Sim StartDate {x['sim_startdate']} "
              f"{x['sim_starttime']}, days {x['sim_start']} to {x['sim_end']}; engine ran days {x['engine_days']}; "
              f".bc02 {x['bc02_sha256'][:12]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
