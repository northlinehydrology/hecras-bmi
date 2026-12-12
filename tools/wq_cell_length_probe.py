"""Which length HEC-RAS 7.0.1's water quality engine takes for a cell, with every variant preprocessed by HEC-RAS.

HEC's Nutrient Example made unsteady (tools/nutrient_unsteady.py; tests/data/projects/nutrient-unsteady): one
reach, 18 cross sections, a rectangular channel 12.5 m wide, 17 water quality cells, 420 to 850 m apart, its bed at
about 1,630 to 1,676 m. Each variant edits only the geometry text (.g01) and deletes the geometry HDF, then Windows
HEC-RAS runs the whole plan (``Ras.exe -c``: geometry preprocessor, unsteady hydraulics, the .bc02), then
RasWaterQuality.exe runs on Ras.exe's own .p02.hdf with the .bc02's two 7.0.1 faults repaired (``Bc.fix``):

- ``base``: as HEC's example;
- ``ch2``: channel lengths doubled (overbank lengths as they were);
- ``lr2``: overbank lengths doubled (channel as it was);
- ``x3``: all three lengths tripled;
- ``dz-1500``, ``dz+2000``: every elevation 1,500 m lower, 2,000 m higher (the same river on another datum).

For each it prints the preprocessor's ZSTRT and channel length (SLGCH), the length the engine wrote for the first
cells, their surface area over the channel width, depth, the reach's water and the last cell's temperature at the
end. With ``--channel`` it runs the engine again on a copy of each .p02.hdf after ``wq.set_cell_lengths``
(cell_length = "channel") and prints the same. Results go to <work>/probe.json.

    uv run python tools/wq_cell_length_probe.py tests/data/projects/nutrient-unsteady <work under home> [--channel]

Needs Windows HEC-RAS 7.0.1 (natively or a Parallels VM). Found Dec 12, 2026: docs/water-quality.md, "Cell length".
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import h5py

from hecras_bmi.stage import compute
from hecras_bmi.wq import XSEC, Bc, WqEngine, layout, read_output, set_cell_lengths

N = "WaterQualityExamp"
WIDTH = 12.5   # m, the example's rectangular channel
RM = re.compile(r"^(Type RM Length L Ch R = 1 ,[^,]*,)([^,]*),([^,]*),([^,\r\n]*)$")
VARIANTS = {"base": {}, "ch2": dict(fc=2), "lr2": dict(fl=2, fr=2), "x3": dict(fl=3, fc=3, fr=3),
            "dz-1500": dict(dz=-1500.0), "dz+2000": dict(dz=2000.0)}


def edit(text: str, fl: float = 1, fc: float = 1, fr: float = 1, dz: float = 0.0) -> str:
    """The .g01 with its reach lengths scaled (left, channel, right) and its station-elevation points moved by dz."""
    out, left = [], 0
    for line in text.split("\r\n"):
        m = RM.match(line)
        if m:
            a, c, b = (float(x) for x in m.groups()[1:])
            line = f"{m.group(1)}{a * fl:g},{c * fc:g},{b * fr:g}"
        elif line.startswith("#Sta/Elev="):
            left = int(line.split("=")[1])
        elif left > 0:
            v = [float(line[i:i + 8]) for i in range(0, len(line), 8) if line[i:i + 8].strip()]
            for k in range(1, len(v), 2):
                v[k] += dz
            left -= len(v) // 2
            line = "".join(f"{x:>8g}" for x in v)
        out.append(line)
    return "\r\n".join(out)


def summary(hdf: Path, folder: Path) -> dict:
    with h5py.File(hdf) as h:
        z, lch = h[XSEC]["ZSTRT"][()].astype(float), h[XSEC]["SLGCH"][()].astype(float)
    o = read_output(folder / f"{N}.wq02", layout(Bc.read(folder / f"{N}.bc02")))
    k = len(o.days) // 2
    v, s, t = o.column("Volume"), o.column("Surface Area"), o.column("Water Temperature")
    return dict(zstrt=z[:3].round(2).tolist(), slgch=lch[:3].round(2).tolist(), engine_length=o.lengths[:3].round(2).tolist(),
                area_over_width=(s[k, :3] / WIDTH).round(2).tolist(), depth=(v[k, :3] / s[k, :3]).round(4).tolist(),
                reach_water_m3=round(float(v[k].sum())), last_cell_end_C=round(float(t[-1, -1]), 3))


def main(argv=None) -> int:
    a = argparse.ArgumentParser()
    a.add_argument("project", type=Path, help="the unsteady Nutrient project (tools/nutrient_unsteady.py)")
    a.add_argument("work", type=Path, help="a folder under the home folder (the VM shares it)")
    a.add_argument("--channel", action="store_true", help="also run each on the cells' channel lengths")
    a.add_argument("--only", nargs="*", default=list(VARIANTS))
    o = a.parse_args(argv)
    o.work.mkdir(parents=True, exist_ok=True)
    out = {}
    for name in o.only:
        d = (o.work / name).resolve()
        if d.exists():
            shutil.rmtree(d)
        shutil.copytree(o.project, d)
        g = d / f"{N}.g01"
        g.write_bytes(edit(g.read_bytes().decode("latin-1"), **VARIANTS[name]).encode("latin-1"))
        (d / f"{N}.g01.hdf").unlink(missing_ok=True)      # HEC-RAS rebuilds it from the text
        compute(d, N, ["02"])
        runs = {"engine": d / "wq"}
        if o.channel:
            runs["channel"] = d / "wq_channel"
        out[name] = {}
        for kind, e in runs.items():
            e.mkdir()
            shutil.copy2(d / f"{N}.p02.hdf", e)
            b = Bc.read(d / f"{N}.bc02")
            b.fix()
            b.write(e / f"{N}.bc02")
            if kind == "channel":
                set_cell_lengths(e / f"{N}.p02.hdf", layout(b))
            WqEngine().run(e, f"{N}.p02.hdf")
            out[name][kind] = summary(d / f"{N}.p02.hdf", e)
            print(name, kind, out[name][kind], flush=True)
    (o.work / "probe.json").write_text(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
