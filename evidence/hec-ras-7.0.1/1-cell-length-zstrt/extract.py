"""Defect 1: take the proof out of a full probe folder (tools/wq_cell_length_probe.py --channel) into small files.

    uv run python evidence/hec-ras-7.0.1/1-cell-length-zstrt/extract.py <probe work folder> [<out folder>]

For each version (base, ch2, lr2, x3, dz-1500, dz+2000) and run (``engine``: Ras.exe's .p02.hdf as written;
``channel``: the same after hecras-bmi's ``cell_length = "channel"`` correction), it reads:

- from the plan HDF the engine ran on: ``Geometry/GeomPreprocess/XSEC Properties`` ZSTRT, ZMN, ZINC, SLGCH, SLGV and
  ``Geometry/Cross Sections/Attributes`` Len Left/Channel/Right (18 cross sections), and at each hourly results row
  the flow area at each cross section's water surface from its own property table (``XSEC Info``/``XSEC Value``,
  columns 1-3: left overbank, channel, right overbank);
- from the engine's binary output (.wq02): each cell's recorded length, and Volume, Surface Area, Depth, Flow and
  Water Temperature at every 15-minute row.

It writes ``extracts.npz`` (``<version>/<run>/<array>``), ``summary.csv`` (the table in README.md), the inputs and
messages that matter, and ``sources.sha256`` (SHA-256 of every full file the extracts came from). check.py re-reads
them; tests/test_evidence.py asserts them.
"""
from __future__ import annotations

import csv
import hashlib
import shutil
import sys
from pathlib import Path

import h5py
import numpy as np

from hecras_bmi.wq import TS, XSEC, Bc, layout, read_output

N = "WaterQualityExamp"
WIDTH = 12.5
VERSIONS = ["base", "ch2", "lr2", "x3", "dz-1500", "dz+2000"]
LABEL = {"base": "as HEC's example", "ch2": "channel lengths doubled", "lr2": "overbank lengths doubled",
         "x3": "all lengths tripled", "dz-1500": "every elevation 1,500 m lower",
         "dz+2000": "every elevation 2,000 m higher"}
MESSAGES = "Results/Summary/Compute Messages (text)"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def plan_arrays(hdf: Path, out_days: np.ndarray) -> dict:
    with h5py.File(hdf, "r") as h:
        x = h[XSEC]
        a = {k: x[k][()].astype(float) for k in ("ZSTRT", "ZMN", "ZINC", "SLGCH", "SLGV")}
        att = h["Geometry/Cross Sections/Attributes"][()]
        for k, f in (("len_left", "Len Left"), ("len_channel", "Len Channel"), ("len_right", "Len Right")):
            a[k] = att[f].astype(float)
        pt = h["Geometry/GeomPreprocess/Property Tables"]
        info, val = pt["XSEC Info"][()], pt["XSEC Value"][()].astype(float)
        ws = h[TS + "/Cross Sections/Water Surface"][()].astype(float)
        t = h[TS + "/Time"][()].astype(float)
    rows = [(i, int(np.argmin(np.abs(t - d)))) for i, d in enumerate(out_days) if np.min(np.abs(t - d)) < 1e-6]
    area = np.empty((len(rows), len(info)))
    for r, (_, k) in enumerate(rows):
        for j in range(len(info)):
            s, n = int(info[j][0]), int(info[j][1])
            tab = val[s:s + n]
            area[r, j] = sum(np.interp(ws[k, j], tab[:, 0], tab[:, c]) for c in (1, 2, 3))
    a["xs_flow_area_hourly"] = area
    a["engine_rows_hourly"] = np.array([i for i, _ in rows])
    a["water_surface_hourly"] = ws[[k for _, k in rows]]
    return a


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    probe = Path(argv[0]).resolve()
    out = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent
    arrays, rows, sums = {}, [], []
    for v in VERSIONS:
        d = probe / v
        for run, sub in (("engine", "wq"), ("channel", "wq_channel")):
            e = d / sub
            o = read_output(e / f"{N}.wq02", layout(Bc.read(e / f"{N}.bc02")))
            p = plan_arrays(e / f"{N}.p02.hdf", o.days)
            pre = f"{v}/{run}/"
            for k, val in p.items():
                arrays[pre + k] = val
            arrays[pre + "engine_length"] = o.lengths.astype(float)
            arrays[pre + "days"] = o.days.astype(float)
            for name, key in (("Volume", "volume"), ("Surface Area", "surface_area"), ("Depth", "depth"),
                              ("Flow", "flow"), ("Water Temperature", "temperature")):
                arrays[pre + key] = o.column(name).astype(np.float32)
            for f in (e / f"{N}.wq02", e / f"{N}.wq02.hdf", e / f"{N}.p02.hdf", e / f"{N}.bc02"):
                sums.append((sha(f), f.relative_to(probe).as_posix(), f.stat().st_size))
            if run == "engine":
                k = len(o.days) // 2
                vol, sa, t = o.column("Volume"), o.column("Surface Area"), o.column("Water Temperature")
                rows.append(dict(version=v, label=LABEL[v], zstrt_first_m=round(p["ZSTRT"][0], 2),
                                 channel_length_first_m=round(p["SLGCH"][0], 2),
                                 engine_length_first_m=round(float(o.lengths[0]), 2),
                                 surface_area_over_width_first_m=round(float(sa[k, 0] / WIDTH), 2),
                                 depth_first_m=round(float(vol[k, 0] / sa[k, 0]), 3),
                                 water_in_cells_day2_m3=round(float(vol[k].sum())),
                                 last_cell_end_C=round(float(t[-1, -1]), 2)))
            else:
                rows[-1]["last_cell_end_channel_C"] = round(float(o.column("Water Temperature")[-1, -1]), 2)
        for f in (d / f"{N}.p02.hdf",):
            sums.append((sha(f), f.relative_to(probe).as_posix(), f.stat().st_size))
    np.savez_compressed(out / "extracts.npz", **arrays)
    with open(out / "summary.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    (out / "sources.sha256").write_text("".join(f"{s}  {n}  ({b} bytes)\n" for s, n, b in sums))

    # the inputs and messages that matter, as written
    inp = out / "inputs"
    inp.mkdir(exist_ok=True)
    base = probe / "base"
    for name in ("prj", "p02", "u01", "f01", "w01"):
        shutil.copy2(base / f"{N}.{name}", inp / f"{N}.{name}")
    shutil.copy2(base / f"{N}.bc02", inp / f"{N}.bc02.as_written_by_Ras.exe")
    shutil.copy2(base / "wq" / f"{N}.bc02", inp / f"{N}.bc02.as_run_Bc.fix")
    for v in VERSIONS:
        vd = out / "versions" / v
        vd.mkdir(parents=True, exist_ok=True)
        d = probe / v
        for name in ("g01", "x01", "b02"):
            shutil.copy2(d / f"{N}.{name}", vd / f"{N}.{name}")
        shutil.copy2(d / "ras_compute.log", vd / "ras_compute.log")
        shutil.copy2(d / f"{N}.wq_msg02", vd / f"{N}.wq_msg02.Ras.exe_own_run")
        with h5py.File(d / f"{N}.p02.hdf", "r") as h:
            m = h[MESSAGES][()]
        m = m[0] if getattr(m, "ndim", 0) else m
        (vd / "compute_messages.txt").write_text(m.decode("latin-1").replace("\r", ""))
        for run, sub in (("engine", "wq"), ("channel", "wq_channel")):
            shutil.copy2(d / sub / f"{N}.wq_msg02", vd / f"{N}.wq_msg02.{run}")
            shutil.copy2(d / sub / "wq_engine.log", vd / f"wq_engine.{run}.log")
    shutil.copy2(probe / "probe.json", out / "probe.json")
    for r in rows:
        print(r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
