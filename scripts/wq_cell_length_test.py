"""The water quality engine on the cells' channel lengths (cell_length = "channel") against HEC-RAS's own
(cell_length = "engine"), both in daily windows through the BMI.

    uv run python scripts/wq_cell_length_test.py <plan .p##.tmp.hdf> --days 3 [--step 60] [--bc <.bc##>]
        [--cell "<river>/<reach>/<RS up> - <RS down>" ...] [--work <folder under home>] [--runner parallels]

HEC-RAS 7.0.1's engine takes a cell's length as its upstream cross section's ZSTRT, a start elevation
(docs/water-quality.md, "Cell length"). Checks, and prints:
- the engine took each cell's channel length (the sum of the geometry's channel lengths between its faces);
- each cell's volume and surface area are HEC-RAS's own times its channel length over its ZSTRT (within 0.1%, at
  every cell and output);
- each cell's volume is the mean of its two faces' flow areas, at the window's water surfaces in its property
  tables, times the channel length (98% of values within 2%, and the reach's water within 1%; the share within
  0.1% falls at low water, in HEC-RAS's own run against ZSTRT just the same: cells with the water near the bottom
  of their tables interpolate differently);
- depth (volume over surface area) and flow are the same in both runs;
and the temperature each gives, at the cells named and over the reach. Saves both runs' series as
<work>/cell_length.npz. Exits 1 if a check fails. Needs HEC's Linux engine ($HECRAS_ENGINE) and the Windows water
quality engine.
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import h5py
import numpy as np

from hecras_bmi import wq as WQ
from hecras_bmi.bmi import HecRasBmi

TEMP = "channel_water__temperature"


def run(plan: Path, bc: Path | None, days: int, step_s: int, runner: str, work: Path, engine: str, length: str):
    toml = work / f"{length}.toml"
    toml.write_text("\n".join([
        f'plan = "{plan}"', f'engine = "{engine}"', f'run_dir = "{work / length}"', "time_step = 86400",
        "keep_results = true", "[water_quality]", *([f'bc = "{bc}"'] if bc else []), f"step = {step_s}",
        f'runner = "{runner}"', "keep_wq = true", f'cell_length = "{length}"', ""]))
    m = HecRasBmi()
    m.initialize(str(toml))
    while m.get_current_time() < days * 86400 - 1:
        m.update()
    k = range(len(m.windows))
    out = {"t": np.concatenate([m.wq_series(w)[0] for w in k]), "T": np.vstack([m.wq_series(w)[1] for w in k]),
           "hyd": [m.wq_hydraulics(w) for w in k], "results": [m.windows[w]["results"] for w in k],
           "start": m._wq.template.start, "cells": m.object_ids(m.get_var_grid(TEMP)), "layout": m._wq.layout,
           "lengths": m._wq.lengths}
    m.finalize()
    return out


def geometry_volumes(plan: Path, results: Path, lay: WQ.Layout, start: datetime, secs: np.ndarray,
                     length: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each cell's mean face flow area and top width, at the window's water surfaces in the property tables, times
    ``length``: (volume, surface area) at ``secs`` (seconds from the plan's start; each must be a results row).
    The j-th cross section's table is the j-th, its own, as the engine reads them (an inline structure's table comes
    after the cross sections': docs/water-quality.md)."""
    with h5py.File(plan) as h:
        at = WQ._xs_index(h)
        info, val = h[WQ.XSEC_TABLES]["XSEC Info"][:], h[WQ.XSEC_TABLES]["XSEC Value"][:].astype(float)
    with h5py.File(results) as h:
        ts = h[WQ.TS]
        stamps = [datetime.strptime(s.decode().strip(), "%d%b%Y %H:%M:%S") for s in ts["Time Date Stamp"][:]]
        ws = ts["Cross Sections/Water Surface"][:].astype(float)
        names = ts["Cross Sections/Cross Section Attributes"][:]
        cols = {at[(" ".join(WQ._names([r["River"]])[0].split()), " ".join(WQ._names([r["Reach"]])[0].split()),
                    WQ._names([r["Station"]])[0])]: c for c, r in enumerate(names)}
    row = {round((s - start).total_seconds()): i for i, s in enumerate(stamps)}
    rows = [row[round(x)] for x in secs]

    def at_ws(j: int, cols_: tuple[int, ...]) -> np.ndarray:
        s, n = int(info[j][0]), int(info[j][1])
        t = val[s:s + n]
        return sum(np.interp(ws[rows, cols[j]], t[:, 0], t[:, c]) for c in cols_)

    V, S = [], []
    for (up, dn), L in zip(lay.cell_faces, length):
        j = [at[(" ".join(lay.face_loc[f - 1][0].split()), " ".join(lay.face_loc[f - 1][1].split()),
                 lay.face_loc[f - 1][2])] for f in (up, dn)]
        V.append((at_ws(j[0], (1, 2, 3)) + at_ws(j[1], (1, 2, 3))) / 2 * L)
        S.append((at_ws(j[0], (16,)) + at_ws(j[1], (16,))) / 2 * L)
    return np.array(V).T, np.array(S).T


def main(argv=None) -> int:
    a = argparse.ArgumentParser()
    a.add_argument("plan", type=Path)
    a.add_argument("--bc", type=Path)
    a.add_argument("--days", type=int, default=3)
    a.add_argument("--step", type=int, default=600)
    a.add_argument("--runner", default="auto")
    a.add_argument("--cell", action="append", default=[], help="a cell to report, as the BMI names it")
    a.add_argument("--engine", default=os.environ.get("HECRAS_ENGINE"), help="HEC's Linux engine folder")
    a.add_argument("--work", type=Path, help="run folder under the home folder (the VM shares it)")
    o = a.parse_args(argv)
    if not o.engine:
        a.error("no HEC-RAS Linux engine: --engine or HECRAS_ENGINE")
    plan = o.plan.resolve()
    work = o.work or Path(tempfile.mkdtemp(prefix="wq-cell-length-", dir=Path.home() / ".cache"))
    work.mkdir(parents=True, exist_ok=True)
    bc = o.bc.resolve() if o.bc else None
    eng = run(plan, bc, o.days, o.step, o.runner, work, o.engine, "engine")
    ch = run(plan, bc, o.days, o.step, o.runner, work, o.engine, "channel")
    lay = ch["layout"]
    z, L = WQ.cell_lengths(plan, lay)
    ok = True

    took = np.allclose(ch["lengths"], L, rtol=1e-6)
    print(f"{lay.n_cells} cells: the engine's lengths (ZSTRT) {z.min():.1f} to {z.max():.1f} m, {z.sum():.0f} m in "
          f"all; the channel's {L.min():.1f} to {L.max():.1f} m, {L.sum():.0f} m; taken: {took}")
    ok &= took

    for k, ((te, he), (tc, hc), res) in enumerate(zip(eng["hyd"], ch["hyd"], ch["results"])):
        with h5py.File(res) as h:
            have = {round((datetime.strptime(s.decode().strip(), "%d%b%Y %H:%M:%S") - ch["start"]).total_seconds())
                    for s in h[WQ.TS]["Time Date Stamp"][:]}
        keep = np.array([round(x) in have for x in tc])
        V, S = geometry_volumes(plan, res, lay, ch["start"], tc[keep], L)
        vol, area = hc["volume"][keep], hc["surface_area"][keep]
        rv, rs = np.abs(vol / V - 1), np.abs(area / S - 1)
        tot = abs(vol.sum(axis=1) / V.sum(axis=1) - 1).max()
        share = float((rv < 1e-3).mean())
        dd = float(np.nanmax(np.abs(hc["depth"] / he["depth"] - 1)))
        dq = float(np.nanmax(np.abs(hc["flow"] - he["flow"])))
        with np.errstate(invalid="ignore", divide="ignore"):
            sv = float(np.nanmax(np.abs(hc["volume"] / he["volume"] / (L / z) - 1)))
            ss = float(np.nanmax(np.abs(hc["surface_area"] / he["surface_area"] / (L / z) - 1)))
        print(f"window {k}: volume against mean face area x channel length: {share:.1%} of {rv.size} within 0.1%, "
              f"{(rv < 0.02).mean():.1%} within 2%, largest {rv.max():.2%}; surface area: {(rs < 1e-3).mean():.1%} "
              f"within 0.1%; reach total within {tot:.2%}; reach water {hc['volume'][-1].sum():,.0f} m3 "
              f"(HEC-RAS's own engine: {he['volume'][-1].sum():,.0f}); depth vs HEC-RAS's own within {dd:.2e}, "
              f"flow within {dq:.2e} m3/s; volume and surface area against HEC-RAS's own x length / ZSTRT within "
              f"{sv:.3%} and {ss:.3%}")
        ok &= (keep.sum() > 0 and np.array_equal(tc, te) and sv < 1e-3 and ss < 1e-3 and (rv < 0.02).mean() >= 0.98
               and tot < 0.01 and dd < 2e-3)

    d = ch["T"] - eng["T"]
    print(f"temperature, channel lengths against HEC-RAS's own, {len(ch['t'])} rows x {lay.n_cells} cells: mean "
          f"{d.mean():+.3f} C, from {d.min():+.3f} to {d.max():+.3f} C; reach mean {eng['T'].mean():.3f} -> "
          f"{ch['T'].mean():.3f} C")
    for c in o.cell:
        j = ch["cells"].index(c)
        print(f"  {c}: mean {eng['T'][:, j].mean():.3f} -> {ch['T'][:, j].mean():.3f} C, at the end "
              f"{eng['T'][-1, j]:.3f} -> {ch['T'][-1, j]:.3f} C, difference {d[:, j].min():+.3f} to "
              f"{d[:, j].max():+.3f} C")
    np.savez(work / "cell_length.npz", t=ch["t"], engine=eng["T"], channel=ch["T"], cells=np.array(ch["cells"]),
             zstrt=z, length=L)
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
