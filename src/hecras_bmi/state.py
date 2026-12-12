"""What a saved run compares to decide whether a model is the one it was saved from (``save_state``, ``load_state``).

A plan staged again with a later end (Ras.exe run on the same project with only the plan's end date changed) differs
from the one a run was saved under in four places only (found on HEC's Nutrient Example, Bald Eagle and the
Saline-Raisin study's plans, each run in Windows HEC-RAS 7.0.1 with two end dates; docs/restart-tests.md):

- the end itself: the plan HDF's ``Simulation End Time`` and ``Time Window``, the ``.b##``'s ``End Date/Time`` and the
  ``.bc##``'s ``Sim End``;
- the boundary series, which run to the end: the ``.b##``'s series (and, with gates, the gate groups' header's
  count of the longest gate series), the plan HDF's series under ``Event Conditions/Unsteady/Boundary Conditions``
  (with their ``End Date``) and the ``.bc##``'s series;
- two attributes Ras.exe writes whenever it processes a plan: ``Event Conditions/Date Processed`` and the plan's
  ``Project Filename`` (the folder it ran in).

So each of the three files is compared as a fingerprint (SHA-256 of everything else in it, byte for byte or dataset
for dataset) and its series over the saved plan's span, point for point.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path

import h5py
import numpy as np

from .plan import _fields, find_series, parse_ras_date
from .wq import Bc

BC_GROUP = "Event Conditions/Unsteady/Boundary Conditions"
INFO = "Plan Data/Plan Information"
# attributes a later end changes (compared as the end) and attributes Ras.exe writes at every run (left out)
PLAN_END = {(INFO, "Simulation End Time"), (INFO, "Time Window")}
PLAN_BOOKKEEPING = {("Event Conditions", "Date Processed"), (INFO, "Project Filename")}
SERIES_END = "End Date"
_EPS = 1e-3      # seconds: two times this close are the same time


def _start(path: Path) -> datetime:
    with h5py.File(path, "r") as h:
        v = h[INFO].attrs["Simulation Start Time"]
    return datetime.strptime((v.decode() if isinstance(v, bytes) else str(v)).strip(), "%d%b%Y %H:%M:%S")


def _is_series(name: str, o) -> bool:
    return (isinstance(o, h5py.Dataset) and name.startswith(BC_GROUP + "/") and o.ndim == 2 and o.shape[1] == 2
            and "Start Date" in o.attrs)


def plan_contents(path: Path) -> tuple[str, dict[str, tuple[np.ndarray, np.ndarray]]]:
    """A plan HDF's fingerprint (every group, dataset and attribute but the end, the bookkeeping and the boundary
    series' points and ``End Date``) and its boundary series by dataset path, times in seconds from the plan's
    start."""
    start = _start(path)
    h_ = hashlib.sha256()
    series: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    with h5py.File(path, "r") as h:
        names: list[str] = [""]
        h.visit(names.append)
        for name in sorted(names):
            o = h[name] if name else h
            ser = _is_series(name, o)
            h_.update(f"\0obj {name} {type(o).__name__}".encode())
            for k in sorted(o.attrs):
                if (name, k) in PLAN_END | PLAN_BOOKKEEPING or (ser and k == SERIES_END):
                    continue
                v = np.asarray(o.attrs[k])
                h_.update(f"\0attr {k} {v.dtype.str} {v.shape}".encode() + v.tobytes())
            if isinstance(o, h5py.Dataset):
                h_.update(f"\0data {o.dtype.str} {o.shape if not ser else ('n', 2)}".encode())
                if ser:
                    a = o[()].astype(np.float64)
                    t0 = (parse_ras_date(_s(o.attrs["Start Date"])) - start).total_seconds()
                    series[name] = (t0 + a[:, 0] * 86400.0, a[:, 1].copy())
                elif o.size:
                    h_.update(np.ascontiguousarray(o[()]).tobytes())
    return h_.hexdigest(), series


def b_contents(path: Path) -> tuple[str, dict[str, tuple[np.ndarray, np.ndarray]]]:
    """A ``.b##``'s fingerprint (its text without ``End Date/Time``, the series' count and point lines and the gate
    groups' longest count) and its
    series by key, times in seconds from the plan's start (the ``.b##``'s hour 0)."""
    lines = Path(path).read_bytes().decode("latin-1").replace("\r\n", "\n").split("\n")
    drop, series = set(), {}
    for s in find_series(lines):
        tokens: list[str] = []
        rows = range(s.count_idx, s.count_idx + 1 + s.data_lines)
        drop.update(rows)
        for line in lines[s.count_idx + 1:s.count_idx + 1 + s.data_lines]:
            tokens += _fields(line)
        a = np.array([float(x) for x in tokens[:2 * s.n]], dtype=np.float64).reshape(-1, 2)
        series[s.key] = (a[:, 0] * 3600.0, a[:, 1].copy())
    for i, line in enumerate(lines[:-1]):
        if line.startswith("Number of Gate Groups"):
            # the gate groups' header carries the longest gate series' count, which a later end changes
            f = lines[i + 1].split()
            if len(f) > 1 and f[0] != "0":
                lines[i + 1] = " ".join([f[0], "n", *f[2:]])
            break
    keep = [l for k, l in enumerate(lines) if k not in drop and not l.strip().startswith("End Date/Time")]
    return hashlib.sha256("\n".join(keep).encode("latin-1")).hexdigest(), series


def bc_contents(path: Path, start: datetime) -> tuple[str, dict[str, tuple[np.ndarray, np.ndarray]]]:
    """A ``.bc##``'s fingerprint (its text without ``Sim End`` and the series' count and point lines) and its series
    by label (with its occurrence, ``#k``: the met datasets repeat their labels), times in seconds from ``start``
    (the plan's), values as the file holds them."""
    b = Bc.read(path)
    off = (b.start - start).total_seconds()
    drop, series, seen = set(), {}, {}
    for s in b.series():
        k = seen[s.label] = seen.get(s.label, -1) + 1
        drop.update(range(s.count_line, s.end))
        p = s.pairs(b.lines)
        series[f"{s.label} #{k}"] = (off + np.array([d for d, _ in p], dtype=np.float64) * 86400.0,
                                     np.array([float(v) for _, v in p], dtype=np.float64))
    keep = [l for k, l in enumerate(b.lines) if k not in drop and not l.startswith("Sim End")]
    return hashlib.sha256("\n".join(keep).encode("latin-1")).hexdigest(), series


def over(series: dict[str, tuple[np.ndarray, np.ndarray]], end: float) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Each series' points at or before ``end`` (seconds)."""
    return {k: (t[t <= end + _EPS], v[t <= end + _EPS]) for k, (t, v) in series.items()}


def same_over(saved: tuple[np.ndarray, np.ndarray], here: tuple[np.ndarray, np.ndarray], end: float) -> str | None:
    """None if ``here`` (a series of the plan now) is ``saved`` (the saved plan's points up to its end) over
    [start, end]: the same points, times and values as the files hold them. One allowance: a saved point at the end
    that ``here`` lacks, where ``here`` holds that value from its point before the end to its point after (a constant
    Ras.exe writes as two points, at the plan's start and its end). Otherwise where they first differ."""
    (ts, vs), (th, vh) = saved, here
    k = th <= end + _EPS
    a, b = (ts, vs), (th[k], vh[k])
    n = min(len(a[0]), len(b[0]))
    for j in range(n):
        if abs(a[0][j] - b[0][j]) > _EPS or a[1][j] != b[1][j]:
            return f"at {min(a[0][j], b[0][j]):g} s: {float(a[1][j])!r} at {a[0][j]:g} s saved, {float(b[1][j])!r} at {b[0][j]:g} s here"
    if len(a[0]) == len(b[0]):
        return None
    if len(a[0]) == len(b[0]) + 1 and abs(a[0][-1] - end) <= _EPS and len(b[0]) and len(th) > len(b[0]):
        nxt = vh[len(b[0])]
        if a[1][-1] == b[1][-1] == nxt:
            return None
    longer = a if len(a[0]) > len(b[0]) else b
    return (f"{'saved' if longer is a else 'here'} has a point at {longer[0][n]:g} s the other lacks "
            f"({len(a[0])} points saved up to the end, {len(b[0])} here)")


def _s(v) -> str:
    return (v.decode() if isinstance(v, bytes) else str(v)).strip()

