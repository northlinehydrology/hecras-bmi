"""Series over an update (set_series) through both HEC-RAS engines: the hydraulics and the water quality engine.

    uv run python scripts/wq_series_test.py <plan .p##.tmp.hdf> --lateral "<RS up> to <RS down>" --q 0.043
        [--bc <.bc##>] [--step 60] [--days 2] [--cell-length engine] [--runner auto] [--work <folder under home>]

Four runs in daily windows, each with the upstream inflow, the lateral named and the upstream end's water
temperature set:

- held: each set once with set_value, a constant (the upstream inflow at its value at the plan's start, the lateral
  at --q, the temperature at 15 C);
- two: the same constants given each update through set_series as two points, the update's start and end;
- hourly: the same constants through set_series, a point an hour;
- varying: hourly series through set_series: the upstream inflow 30% up and down over the day, the lateral --q
  plus and minus 150% of it (a withdrawal part of the day, for a positive --q: the flow crosses zero), the
  temperature 15 C plus and minus 4 C.

Checks, and prints:
1. held, two and hourly are bit-identical: the water quality state at each window's end, its series, the
   engine's continuity summary and the hydraulics' results.
2. varying: each window's .bc## lateral series is its .b## series, converted (hours as days, cfs as m3 s-1 to the
   .bc##'s twelve characters), and its temperature series is the one set; HEC-RAS's flow at the upstream cross
   section at each output is the series; the engine's flow in the first cell is the hydraulics' at the same times;
   the engine books the lateral's water at each step as the series gives it (its continuity summary, against the
   held run: the series at the step's end less --q, times the step, to the summary's printed digits, from the
   first window's second hour); and
   the boundary's temperature changes the first cell's.
Exits 1 if a check fails. Needs HEC's Linux engine ($HECRAS_ENGINE) and the Windows water quality engine.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

import h5py
import numpy as np

from hecras_bmi import wq as WQ
from hecras_bmi.bmi import HecRasBmi
from hecras_bmi.plan import b_series

QB, TB = "boundary_water__volume_flow_rate", "boundary_water__temperature"
TS = "Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series"
DAY = 86400.0
H = np.arange(25) * 3600.0


def shapes(q_up: float, q_lat: float) -> dict[str, np.ndarray]:
    w = 2 * np.pi * H / DAY
    return {"up": q_up * (1 + 0.3 * np.sin(w)), "lat": q_lat * (1 + 1.5 * np.cos(w)), "temp": 15 + 4 * np.sin(w)}


def run(o, work: Path, name: str):
    toml = work / f"{name}.toml"
    toml.write_text("\n".join([
        f'plan = "{o.plan.resolve()}"', f'engine = "{o.engine}"', f'run_dir = "{work / name}"', "time_step = 86400",
        "keep_results = true", "[water_quality]", *([f'bc = "{o.bc.resolve()}"'] if o.bc else []),
        f"step = {o.step}", f'runner = "{o.runner}"', "keep_wq = true", "summary = true",
        f'cell_length = "{o.cell_length}"', ""]))
    m = HecRasBmi()
    m.initialize(str(toml))
    flows = m.object_ids(m.get_var_grid(QB))
    lat = next(k for k, x in enumerate(flows) if x.endswith(f"RS: {o.lateral}"))
    up = 0
    q_up = float(m.plan_series(QB, up, 0, 3600).values[0])
    shape = shapes(q_up, o.q)
    if name == "held":
        m.set_value_at_indices(QB, np.array([up, lat]), np.array([q_up, o.q]))
        m.set_value_at_indices(TB, np.array([0]), np.array([15.0]))
    files = []
    for k in range(o.days):
        if name == "two":
            m.set_series(QB, [up, lat], [0.0, DAY], np.array([[q_up, q_up], [o.q, o.q]]))
            m.set_series(TB, [0], [0.0, DAY], [15.0, 15.0])
        elif name == "hourly":
            m.set_series(QB, [up, lat], H, np.vstack([np.full(25, q_up), np.full(25, o.q)]))
            m.set_series(TB, [0], H, np.full(25, 15.0))
        elif name == "varying":
            m.set_series(QB, [up, lat], H, np.vstack([shape["up"], shape["lat"]]))
            m.set_series(TB, [0], H, shape["temp"])
        m.update()
        keep = work / f"{name}-files" / str(k)
        keep.mkdir(parents=True, exist_ok=True)
        for f in (m.run_dir / "wq" / f"{m.project}.bc{m.plan}", m.run_dir / f"{m.project}.b{m.plan}"):
            shutil.copy2(f, keep / f.name)
        files.append(keep)
    w = range(len(m.windows))
    out = {
        "files": files, "lat": lat, "flows": flows, "shape": shape, "q_up": q_up,
        "series": [m.wq_series(k) for k in w], "summary": [m.wq_summary(k) for k in w],
        "hyd": [m.wq_hydraulics(k) for k in w], "results": [m.windows[k]["results"] for k in w],
        "bseries": [(m.boundary_series(QB, up, k), m.boundary_series(QB, lat, k), m.boundary_series(TB, 0, k))
                    for k in w],
        "end_state": m._wq.state.copy(), "T": m.get_value_ptr("channel_water__temperature").copy(),
        "layout": m._wq.layout, "project": m.project, "plan": m.plan, "start": m.start_datetime,
        "lat_label": m._lat_of[lat], "t_label": "{} at: {}".format(*m._wq.layout.boundaries[m._wq_bnd[0]]),
        "b_key": m._bnd["flow"][lat].b_header, "si": m._bnd["flow"][lat].si,
        "xs": m.object_ids(m.get_var_grid("cross_section_water_surface__elevation")),
    }
    m.finalize()
    return out


def at_point(pts: list[tuple[float, float]], hour: float, want: float) -> bool:
    """Whether a .bc## series (days, values) gives ``want`` at ``hour``: its point there exactly, or, where a point
    inside a run of equal values was left out, the run's value."""
    on = [x for d, x in pts if abs(d * 24 - hour) < 1e-6]
    if on:
        return on[0] == want
    return bool(np.isclose(np.interp(hour / 24, [d for d, _ in pts], [x for _, x in pts]), want, rtol=1e-12))


def results(path: Path) -> dict:
    got = {}
    with h5py.File(path, "r") as h:
        h[TS].visititems(lambda k, x: got.__setitem__(k, x[()]) if isinstance(x, h5py.Dataset) else None)
    return got


def same(a: dict, b: dict) -> bool:
    return a.keys() == b.keys() and all(np.array_equal(a[k], b[k]) for k in a)


def main(argv=None) -> int:
    a = argparse.ArgumentParser()
    a.add_argument("plan", type=Path)
    a.add_argument("--lateral", required=True, help="the lateral, as its id ends: '<RS up> to <RS down>'")
    a.add_argument("--q", type=float, required=True, help="the lateral's held flow, m3 s-1")
    a.add_argument("--bc", type=Path)
    a.add_argument("--step", type=int, default=600)
    a.add_argument("--days", type=int, default=2)
    a.add_argument("--cell-length", default="engine", choices=WQ.CELL_LENGTHS)
    a.add_argument("--runner", default="auto")
    a.add_argument("--engine", default=os.environ.get("HECRAS_ENGINE"))
    a.add_argument("--work", type=Path, help="run folder under the home folder (the VM shares it)")
    o = a.parse_args(argv)
    if not o.engine:
        a.error("no HEC-RAS Linux engine: --engine or HECRAS_ENGINE")
    work = o.work or Path(tempfile.mkdtemp(prefix="wq-series-", dir=Path.home() / ".cache"))
    work.mkdir(parents=True, exist_ok=True)
    print(f"{o.plan.name}, cell_length = {o.cell_length!r}, {o.days} daily windows, {o.step} s steps")
    runs = {n: run(o, work, n) for n in ("held", "two", "hourly", "varying")}
    np.savez(work / "series_runs.npz", **{f"{n}_{key}": np.asarray(val) for n, r in runs.items()
                                           for key, val in (("state", r["end_state"]), ("T", r["T"]))},
             **{f"{n}_summary{k}_{c}": r["summary"][k][1][c] for n, r in runs.items()
                for k in range(o.days) for c in r["summary"][k][1]},
             **{f"{n}_summary{k}_t": r["summary"][k][0] for n, r in runs.items() for k in range(o.days)},
             **{f"varying_lat{k}": runs["varying"]["bseries"][k][1].values for k in range(o.days)})
    ok = True

    # 1. constants as series
    held = runs["held"]
    for n in ("two", "hourly"):
        r = runs[n]
        st = np.array_equal(r["end_state"], held["end_state"])
        se = all(np.array_equal(x[0], y[0]) and np.array_equal(x[1], y[1]) for x, y in zip(r["series"], held["series"]))
        su = all(np.array_equal(x[1][c], y[1][c]) for x, y in zip(r["summary"], held["summary"]) for c in x[1])
        hy = all(same(results(x), results(y)) for x, y in zip(r["results"], held["results"]))
        print(f"1. {n} against held: water quality state {st} (largest difference "
              f"{np.abs(r['end_state'] - held['end_state']).max():.3g}), series {se}, summary {su}, hydraulics {hy} "
              "(bit-identical)")
        ok &= st and se and su and hy

    # 2. a varying series
    v = runs["varying"]
    lay = v["layout"]
    for k, f in enumerate(v["files"]):
        bc = WQ.Bc.read(f / f"{v['project']}.bc{v['plan']}")
        bcs = {s.label: s.pairs(bc.lines) for s in bc.series()}
        b = b_series((f / f"{v['project']}.b{v['plan']}").read_text())[v["b_key"]]
        lat_bc = [(d, float(x)) for d, x in bcs[v["lat_label"]]]
        t_bc = [(d, float(x)) for d, x in bcs[v["t_label"]]]
        match = all(any(abs(d * 24 - h) < 1e-6 for h, _ in b) for d, _ in lat_bc if d <= 1 + 1e-9) and all(
            at_point(lat_bc, h, float(WQ.value12(q * v["si"]))) for h, q in b)
        tmatch = all(at_point(t_bc, h, float(WQ.value12(x))) for h, x in zip(H / 3600, v["shape"]["temp"]))
        print(f"2. window {k + 1}: the .bc## lateral is the .b##'s, converted: {match} ({len(b)} points, "
              f"{min(q for _, q in b) * v['si']:.5g} to {max(q for _, q in b) * v['si']:.5g} m3 s-1); "
              f"the temperature series as set: {tmatch}")
        ok &= match and tmatch

        res = results(v["results"][k])
        xs0 = res["Cross Sections/Flow"][:, 0].astype(float)
        sup = v["bseries"][k][0].values
        up_ok = np.allclose(xs0, sup, rtol=1e-6)
        t_eng, hyd = v["hyd"][k]
        t_res = (np.round(res["Time"][()].astype(float) * DAY) + k * DAY)
        cell0 = lay.face_loc[lay.cell_faces[0][1] - 1]
        col = v["xs"].index("/".join(cell0))
        rows = {round(t): r for r, t in enumerate(t_res)}
        common = [(i, rows[round(t)]) for i, t in enumerate(t_eng) if round(t) in rows]
        e = np.array([hyd["flow"][i, 0] for i, _ in common])
        h = np.array([res["Cross Sections/Flow"][r, col] for _, r in common], dtype=float)
        eng_ok = len(common) > 0 and np.allclose(e, h, rtol=1e-5, atol=1e-6)
        print(f"   HEC-RAS's flow at the upstream cross section is the series at each output: {up_ok} "
              f"({xs0.min():.5g} to {xs0.max():.5g} m3 s-1); the engine's flow in the first cell is the hydraulics' "
              f"at {len(common)} shared times: {eng_ok} (largest difference {np.abs(e - h).max():.2g} m3 s-1)")
        ok &= up_ok and eng_ok

        # the engine's lateral water a step, against the held run's
        ts, sv = v["summary"][k]
        _, sh = held["summary"][k]
        net = (sv["lateral_in"] - sv["lateral_out"]) - (sh["lateral_in"] - sh["lateral_out"])
        # the engine books a step's water at the flow at the step's end; its summary prints four to six digits
        want = (np.interp(ts - k * DAY, H, v["bseries"][k][1].values) - o.q) * o.step
        ulp = sum(np.where(x == 0, 0, 0.5 * 10.0 ** (np.floor(np.log10(np.abs(np.where(x == 0, 1, x)))) - 3))
                  for x in (sv["lateral_in"], sv["lateral_out"], sh["lateral_in"], sh["lateral_out"]))
        keep = slice(3600 // o.step if k == 0 else 0, None)
        d = np.abs(net - want)[keep]
        lat_ok = bool(np.all(d <= ulp[keep] + 1e-9))
        print(f"   the engine's lateral water a step, less the held run's: the series at the step's end less "
              f"{o.q:g}, times {o.step} s, within {d.max():.3g} m3 (the summary's printed digits allow "
              f"{ulp[keep].min():.3g} to {ulp[keep].max():.3g}; up to {np.abs(want).max():.4g} m3): {lat_ok}")
        ok &= lat_ok
    dT = np.abs(np.vstack([s for _, s in v["series"]])[:, 0] - np.vstack([s for _, s in held["series"]])[:, 0])
    t_ok = dT.max() > 0.05
    print(f"   the first cell's temperature moves with the boundary's: up to {dT.max():.3g} C from the held run's "
          f"({t_ok}); over the reach at the end, {np.abs(v['T'] - held['T']).max():.3g} C at the most")
    ok &= t_ok
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
