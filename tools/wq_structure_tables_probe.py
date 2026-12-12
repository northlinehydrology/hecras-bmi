"""Which property table HEC-RAS 7.0.1's water quality engine reads for a cross section below an inline structure.

HEC's Nutrient Example made unsteady (tools/nutrient_unsteady.py; tests/data/projects/nutrient-unsteady): one reach,
18 cross sections, a rectangular channel 12.5 m wide. Each variant edits only the geometry text (.g01): it adds inline
weirs and widens the channel below each, so every cross section's own width is known and differs from its upstream
neighbour's across a weir. The geometry HDF is deleted, Windows HEC-RAS runs the whole plan (``Ras.exe -c``: geometry
preprocessor, unsteady hydraulics, the .bc02), and RasWaterQuality.exe runs on Ras.exe's own .p02.hdf with the
.bc02's two 7.0.1 faults repaired (``Bc.fix``):

- ``none``: no weir, every cross section 12.5 m wide (the check's control);
- ``weir``: an inline weir between RS 7.65 and 6.8, the channel 30 m wide from RS 6.8 down;
- ``two-weirs``: weirs between RS 9.35 and 8.5 and between RS 4.25 and 3.4; 12.5 m above the first, 25 m between,
  6 m below the second.

For each it prints the preprocessor's tables (one per cross section, then one per weir?) and checks each cross
section's table, by position, against its own geometry (lowest point and top width); then, for every cell, the
engine's surface area over its length (the mean of its two faces' top widths, as the engine looks them up)
against the mean of the two cross sections' own widths and against their upstream neighbours'. Results go to
<work>/probe.json.

    uv run python tools/wq_structure_tables_probe.py tests/data/projects/nutrient-unsteady <work under home>

Needs Windows HEC-RAS 7.0.1 (natively or a Parallels VM). Run Dec 12, 2026: docs/water-quality.md, "Property tables
below a structure".
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

import h5py
import numpy as np

from hecras_bmi.stage import compute
from hecras_bmi.wq import XS_ATTRIBUTES, XSEC, XSEC_TABLES, Bc, WqEngine, layout, read_output

N = "WaterQualityExamp"
HEAD = re.compile(r"^Type RM Length L Ch R = (\d+) ,([^,]*),")
# (river station of the cross section above the weir, width from the next cross section down)
VARIANTS = {"none": [], "weir": [("7.65", 30.0)], "two-weirs": [("9.35", 25.0), ("4.25", 6.0)]}


def _fields(line: str) -> list[float]:
    return [float(line[i:i + 8]) for i in range(0, len(line), 8) if line[i:i + 8].strip()]


def _f8(x: float) -> str:
    """x in an 8-character field, as many decimals as fit."""
    for d in range(4, -1, -1):
        t = f"{x:.{d}f}"
        t = t.rstrip("0").rstrip(".") if "." in t else t
        if len(t) <= 8:
            return t.rjust(8)
    raise ValueError(f"{x} doesn't fit 8 characters")


def _line(v: list[float]) -> str:
    return "".join(_f8(x) for x in v)


def edit(text: str, weirs: list[tuple[str, float]]) -> tuple[str, dict[str, float]]:
    """The .g01 with an inline weir after each named cross section and the channel widened below it; returns the text
    and every cross section's width."""
    lines, out, widths = text.split("\r\n"), [], {}
    after = dict(weirs)
    width, rs, bed, k = 12.5, None, None, 0
    while k < len(lines):
        line = lines[k]
        m = HEAD.match(line)
        if m and m.group(1) == "1":
            if rs in after:                                     # the weir goes after the cross section above it
                out[-1:-1] = _weir(bed, width)                  # before the blank line closing that block
                width = after[rs]
            rs = m.group(2).strip()
            widths[rs] = width
        elif line.startswith("#Sta/Elev="):
            out.append(line)
            v = _fields(lines[k + 1])
            bed = v[3]
            if width != v[4]:
                v[4] = v[6] = width
                out.append(_line(v))
            else:
                out.append(lines[k + 1])
            k += 2
            continue
        elif line.startswith("#Mann="):
            out.append(line)
            v = _fields(lines[k + 1])
            if width != v[6]:
                v[6] = width
                out.append(_line(v))
            else:
                out.append(lines[k + 1])
            k += 2
            continue
        elif line.startswith("Bank Sta=") and width != 12.5:
            line = f"Bank Sta=0,{width:g}"
        out.append(line)
        k += 1
    return "\r\n".join(out), widths


def _weir(bed: float, width: float) -> list[str]:
    """An inline weir 0.5 m above the bed of the cross section above it, across its width, 10 m below it."""
    crest, top = bed + 0.5, bed + 4.0
    return ["",
            "Type RM Length L Ch R = 5 ,weir    ,,,",
            "Node Last Edited Time=Dec/12/2026 12:00:00",
            "IW Pilot Flow=0",
            "#Inline Weir SE= 4 ",
            _line([0, top, 0, crest, width, crest, width, top]),
            "IW Dist,WD,Coef,Skew,MaxSub,Min_El,Is_Ogee,SpillHt,DesHd",
            "10.0,3,1.7,0,0.95,, 0 ,,,,"]


def _named(text: str) -> str:
    """Give each weir its river station: halfway between its cross sections."""
    out, prev = [], None
    lines = text.split("\r\n")
    for k, line in enumerate(lines):
        m = HEAD.match(line)
        if m and m.group(1) == "1":
            prev = float(m.group(2))
        elif line.startswith("Type RM Length L Ch R = 5 ,weir"):
            nxt = next(float(HEAD.match(x).group(2)) for x in lines[k + 1:] if HEAD.match(x))
            line = f"Type RM Length L Ch R = 5 ,{(prev + nxt) / 2:<8g},,,"
        out.append(line)
    return "\r\n".join(out)


def tables(hdf: Path, widths: dict[str, float]) -> dict:
    """The preprocessor's property tables: each cross section's table by position against its own geometry."""
    with h5py.File(hdf) as h:
        a = h[XS_ATTRIBUTES][:]
        nodes = h["Geometry/GeomPreprocess/Node Info/Node Attributes"][:]
        info, val = h[f"{XSEC_TABLES}/XSEC Info"][:], h[f"{XSEC_TABLES}/XSEC Value"][:]
        zmn = h[XSEC]["ZMN"][()]
        se, si = h["Geometry/Cross Sections/Station Elevation Values"][:], h["Geometry/Cross Sections/Station Elevation Info"][:]
    rows = []
    for j, r in enumerate(a):
        rs = r["RS"].decode().strip()
        s, n = si[j]
        lo = float(se[s:s + n, 1].min())
        t0, tn, _ = info[j]
        tw = val[t0 + 3, 16]                  # a row with water in it
        rows.append(dict(rs=rs, own_width=widths[rs], table_width=round(float(tw), 3),
                         table_start_minus_own_low=round(float(val[t0, 0]) - lo, 4), zmn_minus_own_low=round(float(zmn[j]) - lo, 4)))
    extra = [dict(table=int(k), starts=round(float(val[info[k][0], 0]), 3), rows=int(info[k][1])) for k in range(len(a), len(info))]
    kinds = [(x["Station"].decode().strip(), x["Type"].decode().strip()) for x in nodes]
    return dict(n_nodes=len(nodes), n_tables=len(info), n_xs=len(a), structures=[k for k in kinds if k[1] != "Cross Section"],
                own_by_position=sum(abs(r["table_width"] - r["own_width"]) < 1e-3 and abs(r["table_start_minus_own_low"]) < 0.01
                                    for r in rows), xs=rows, extra_tables=extra)


def cells(folder: Path, widths: dict[str, float]) -> list[dict]:
    """Each cell's mean top width as the engine had it (surface area over its length, mid-run) against its two
    cross sections' own widths and their upstream neighbours'."""
    lay = layout(Bc.read(folder / f"{N}.bc02"))
    o = read_output(folder / f"{N}.wq02", lay)
    k = len(o.days) // 2
    s = o.column("Surface Area")[k]
    order = list(widths)
    out = []
    for c, (up, dn) in enumerate(lay.cell_faces):
        a, b = lay.face_loc[up - 1][2], lay.face_loc[dn - 1][2]
        ia, ib = order.index(a), order.index(b)
        own = (widths[a] + widths[b]) / 2
        above = (widths[order[max(ia - 1, 0)]] + widths[order[max(ib - 1, 0)]]) / 2
        out.append(dict(cell=f"{a} - {b}", engine=round(float(s[c] / o.lengths[c]), 4), own=own, one_up=above))
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("project", type=Path, help="the unsteady Nutrient project (tools/nutrient_unsteady.py)")
    p.add_argument("work", type=Path, help="a folder under the home folder (the VM shares it)")
    p.add_argument("--only", nargs="*", default=list(VARIANTS))
    o = p.parse_args(argv)
    o.work.mkdir(parents=True, exist_ok=True)
    out = {}
    for name in o.only:
        d = (o.work / name).resolve()
        if d.exists():
            shutil.rmtree(d)
        shutil.copytree(o.project, d)
        g = d / f"{N}.g01"
        text, widths = edit(g.read_bytes().decode("latin-1"), VARIANTS[name])
        g.write_bytes(_named(text).encode("latin-1"))
        (d / f"{N}.g01.hdf").unlink(missing_ok=True)       # HEC-RAS rebuilds it from the text
        compute(d, N, ["02"], timeout=900)
        e = d / "wq"
        e.mkdir()
        shutil.copy2(d / f"{N}.p02.hdf", e)
        b = Bc.read(d / f"{N}.bc02")
        b.fix()
        b.write(e / f"{N}.bc02")
        WqEngine().run(e, f"{N}.p02.hdf")
        out[name] = dict(tables=tables(d / f"{N}.p02.hdf", widths), cells=cells(e, widths))
        c = out[name]["cells"]
        t = out[name]["tables"]
        print(name, f"nodes {t['n_nodes']}, tables {t['n_tables']}, cross sections {t['n_xs']}, structures {t['structures']},",
              f"own table by position {t['own_by_position']}/{t['n_xs']}, extra tables {t['extra_tables']};",
              f"cells with the engine's width = own {sum(abs(x['engine'] - x['own']) < 0.01 for x in c)}/{len(c)},",
              f"= one node up {sum(abs(x['engine'] - x['one_up']) < 0.01 and x['own'] != x['one_up'] for x in c)}", flush=True)
        for x in c:
            print("  ", x, flush=True)
    (o.work / "probe.json").write_text(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
