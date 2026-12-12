"""Saving a run and loading it in a new process (save_state, load_state) against the same run unbroken.

    uv run python scripts/save_state_test.py <plan .p##.tmp.hdf> [--windows 3] [--save-after 1]
        [--time-step 86400] [--wq [--bc <.bc##>] [--step 600] [--cell-length engine] [--runner auto]]
        [--work <folder; under home for the water quality engine's VM>] [--engine <HEC's Linux engine>]

Three processes, each a fresh Python:

- unbroken: every window in one model;
- first: the windows before --save-after, then the inputs for the next window set (held values with set_value,
  and a series with set_series, not yet run), then save_state;
- second: a new model in another run folder, load_state, then the rest of the windows.

The inputs, the same in both runs: before window --save-after, the first flow boundary gets its own series 10%
up and down as a series over the window (at the plan's output interval), the last flow boundary (the first if
there is one) is held at 1.2 times its value, the first stage, gate and groundwater boundary (where the plan has
one) are held at their values then, and with --wq the first temperature boundary is held at 15 C; before
the window after it, with --wq, the first temperature boundary gets 15 C plus and minus 3 C hourly as a series.

Checks, tolerance 0:
1. After load_state, every variable's values, the last window's flow and temperature series and, with --wq, the
   last window's water quality series, hydraulics and continuity summary are the saved model's.
2. At every window after the save, the same as the unbroken run's: every variable's values, every boundary's
   series and its volume, the window's HEC-RAS results (every dataset in the kept .p##.tmp.hdf, byte for byte),
   its .b##, and with --wq the water quality's series, hydraulics, continuity
   summary, kept cell output (every dataset), binary output and restart state.
3. The hydraulic restart file at the end is the same bytes.
Exits 1 if a check fails. Needs HEC's Linux engine ($HECRAS_ENGINE); --wq needs the Windows water quality engine.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import h5py
import numpy as np

QB, TB = "boundary_water__volume_flow_rate", "boundary_water__temperature"
HELD = ("boundary_water_surface__elevation", "structure_gate__opening_height",
        "groundwater_interflow_water_table__elevation")


def config(o, run_dir: Path, name: str) -> Path:
    toml = o.work / f"{name}.toml"
    lines = [f'plan = "{o.plan}"', f'engine = "{o.engine}"', f'run_dir = "{run_dir}"',
             f"time_step = {o.time_step}", "keep_results = true"]
    if o.wq:
        lines += ["[water_quality]", *([f'bc = "{o.bc}"'] if o.bc else []), *([f"step = {o.step}"] if o.step else []),
                  f'runner = "{o.runner}"', "keep_wq = true", "summary = true", f'cell_length = "{o.cell_length}"']
    toml.write_text("\n".join(lines) + "\n")
    return toml


def apply(m, k: int, o) -> None:
    """The inputs set before window k (the same in every run)."""
    t, dt = m.get_current_time(), o.time_step
    if k == o.save_after:
        oi = m._output_interval
        ts = np.arange(0.0, dt + 1e-6, oi)
        own = m.plan_series(QB, 0, t, t + dt)
        q = np.interp(t + ts, own.times, own.values) * (1 + 0.1 * np.sin(2 * np.pi * ts / dt))
        m.set_series(QB, [0], ts, q)
        last = len(m.object_ids(m.get_var_grid(QB))) - 1
        m.set_value_at_indices(QB, np.array([last]), np.array([1.2 * m.get_value(QB, np.empty(last + 1))[last]]))
        for name in HELD:      # each other boundary kind's first held at its value now
            if name in m.get_input_var_names():
                v = m.get_value_ptr(name)
                m.set_value_at_indices(name, np.array([0]), v[:1].copy())
        if o.wq:
            m.set_value_at_indices(TB, np.array([0]), np.array([15.0]))
    if k == o.save_after + 1 and o.wq:
        ts = np.arange(0.0, dt + 1e-6, 3600.0)
        m.set_series(TB, [0], ts, 15 + 3 * np.sin(2 * np.pi * ts / dt))


def snapshot(m, o) -> dict[str, np.ndarray]:
    out = {"time": np.array(m.get_current_time())}
    for name in sorted(set(m.get_output_var_names()) | set(m.get_input_var_names())):
        out[f"var.{name}"] = m.get_value_ptr(name).copy()
    if not m.windows:
        return out
    names = [QB] + ([TB] if o.wq and TB in m.get_input_var_names() else [])
    for name in names:
        for i in range(len(m.object_ids(m.get_var_grid(name)))):
            s = m.boundary_series(name, i)
            out[f"series.{name}.{i}.times"], out[f"series.{name}.{i}.values"] = s.times, s.values
            if s.volume is not None:
                out[f"series.{name}.{i}.volume"] = np.array(s.volume)
    if o.wq:
        out["wq.series.times"], out["wq.series.values"] = m.wq_series()
        t, h = m.wq_hydraulics()
        out["wq.hydraulics.times"] = t
        out.update({f"wq.hydraulics.{k}": v for k, v in h.items()})
        t, c = m.wq_summary()
        out["wq.summary.times"] = t
        out.update({f"wq.summary.{k}": v for k, v in c.items()})
        if m._wq.state is not None:
            out["wq.state"] = m._wq.state.copy()
    return out


def window_files(m, o, k: int) -> dict[str, str]:
    """Window k's kept files, and the .b## as written."""
    w = m.windows[k]
    files = {"results": str(w["results"])}
    if o.wq:
        files["wq"] = str(w["wq_results"])
        files["wq_output"] = str(w["wq_results"].with_name(m._wq.kept_name(w["start"], "output")))
    return files


def role(o) -> None:
    from hecras_bmi.bmi import HecRasBmi
    out = o.work / o.role
    out.mkdir(parents=True, exist_ok=True)
    m = HecRasBmi()
    m.initialize(str(config(o, o.work / f"run_{o.role}", o.role)))
    first = 0
    if o.role == "second":
        m.load_state(o.work / "saved")
        np.savez(out / "loaded.npz", **snapshot(m, o))
        first = o.save_after
    last = o.save_after if o.role == "first" else o.windows
    files = {}
    for k in range(first, last):
        if not (o.role == "second" and k == o.save_after):
            apply(m, k, o)
        np.savez(out / f"pre{k}.npz", **snapshot(m, o))
        m.update()
        (out / f"b{k}.txt").write_text(m._bfile.read_text())
        np.savez(out / f"post{k}.npz", **snapshot(m, o))
        files[k] = window_files(m, o, k)
    if o.role == "first":
        apply(m, o.save_after, o)
        np.savez(out / "presave.npz", **snapshot(m, o))
        m.save_state(o.work / "saved")
    if m._restart:
        shutil.copy2(m.run_dir / m._restart, out / "restart.rst")
    (out / "files.json").write_text(json.dumps(files))
    m.finalize()


def same_npz(a: Path, b: Path, what: str) -> list[str]:
    bad = []
    with np.load(a) as x, np.load(b) as y:
        if set(x) != set(y):
            bad.append(f"{what}: different arrays {sorted(set(x) ^ set(y))}")
        for k in sorted(set(x) & set(y)):
            if x[k].shape != y[k].shape or not np.array_equal(x[k], y[k], equal_nan=True):
                d = np.nanmax(np.abs(x[k] - y[k])) if x[k].shape == y[k].shape else "shape"
                bad.append(f"{what}: {k} differs ({d})")
    return bad


def hdf_datasets(path: str) -> dict[str, np.ndarray]:
    out = {}
    with h5py.File(path) as h:
        h.visititems(lambda k, d: out.__setitem__(k, d[()]) if isinstance(d, h5py.Dataset) else None)
    return out


def same_hdf(a: str, b: str, what: str) -> tuple[list[str], int]:
    x, y = hdf_datasets(a), hdf_datasets(b)
    bad = []
    if set(x) != set(y):
        bad.append(f"{what}: different datasets {sorted(set(x) ^ set(y))[:5]}")
    for k in sorted(set(x) & set(y)):
        u, v = np.asarray(x[k]), np.asarray(y[k])
        if u.dtype != v.dtype or u.shape != v.shape or u.tobytes() != v.tobytes():   # bit for bit
            bad.append(f"{what}: {k} differs")
    return bad, len(x)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("plan", type=Path)
    ap.add_argument("--windows", type=int, default=3)
    ap.add_argument("--save-after", type=int, default=1)
    ap.add_argument("--time-step", type=float, default=86400.0)
    ap.add_argument("--wq", action="store_true")
    ap.add_argument("--bc", type=Path)
    ap.add_argument("--step", type=float)
    ap.add_argument("--cell-length", default="engine")
    ap.add_argument("--runner", default="auto")
    ap.add_argument("--work", type=Path, default=Path.home() / ".cache" / "hecras-bmi-save-state")
    ap.add_argument("--engine", default=os.environ.get("HECRAS_ENGINE", ""))
    ap.add_argument("--role", choices=("unbroken", "first", "second"), help=argparse.SUPPRESS)
    o = ap.parse_args(argv)
    o.plan, o.work = o.plan.resolve(), o.work.resolve()
    if o.bc:
        o.bc = o.bc.resolve()
    if not 1 <= o.save_after < o.windows:
        ap.error("--save-after must be at least 1 and less than --windows")
    if o.role:
        role(o)
        return 0
    if o.work.exists():
        shutil.rmtree(o.work)
    o.work.mkdir(parents=True)
    args = [sys.executable, str(Path(__file__).resolve()), *argv]
    for r in ("unbroken", "first", "second"):
        print(f"{r} ...", flush=True)
        subprocess.run([*args, "--role", r], check=True)
    U, F, S = (o.work / r for r in ("unbroken", "first", "second"))
    bad: list[str] = []
    n = o.save_after
    # 1. the loaded model is the saved one
    bad += same_npz(F / "presave.npz", S / "loaded.npz", "after load_state, against the model saved")
    bad += same_npz(U / f"pre{n}.npz", S / "loaded.npz", "after load_state, against the unbroken run")
    # 2. every later window
    fu, fs = json.loads((U / "files.json").read_text()), json.loads((S / "files.json").read_text())
    counted = 0
    for k in range(n, o.windows):
        bad += same_npz(U / f"post{k}.npz", S / f"post{k}.npz", f"window {k}")
        if k > n:
            bad += same_npz(U / f"pre{k}.npz", S / f"pre{k}.npz", f"before window {k}")
        if (U / f"b{k}.txt").read_text() != (S / f"b{k}.txt").read_text():
            bad.append(f"window {k}: the .b## differs")
        for kind, path in fu[str(k)].items():
            other = fs[str(k)][kind]
            if kind == "wq_output":
                if Path(path).read_bytes() != Path(other).read_bytes():
                    bad.append(f"window {k}: the water quality binary output differs")
                continue
            b, c = same_hdf(path, other, f"window {k} {kind}")
            bad += b
            counted += c
    # 3. the hydraulic restart at the end
    if (U / "restart.rst").read_bytes() != (S / "restart.rst").read_bytes():
        bad.append("the hydraulic restart file at the end differs")
    print(f"{o.plan.name}: {o.windows} windows of {o.time_step:g} s, saved after {n}, water quality "
          f"{'on (' + o.cell_length + ')' if o.wq else 'off'}")
    print(f"compared: every variable, every boundary's series, {counted} HDF datasets byte for byte")
    for b in bad:
        print("  " + b)
    print("PASS" if not bad else "FAIL")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
