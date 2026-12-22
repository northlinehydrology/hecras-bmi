"""HEC-RAS water quality for one window: the ``.bc##`` input, the restart file and the Windows engine.

HEC-RAS 7.0.1 computes water quality in ``x64\\RasWaterQuality.exe``, a Windows program with no Linux build.
It takes one argument, the plan's results HDF (``<project>.p##.hdf``), and beside it reads
``<project>.bc##``, a text file that Ras.exe writes from the ``.w##`` file, the plan and the geometry:
run times, the cells and faces, initial conditions, boundary series, laterals and met data. It writes
``.wq_msg##`` (messages), ``.wq##`` (binary results), ``.wq##.hdf`` (cell concentrations) and, when asked,
``.p##.wqrst`` (a restart).

The hydraulics it reads come from the plan HDF, so they can come from HEC's Linux engine: on the same plan
they are bit-identical to Windows HEC-RAS's (``docs/water-quality.md``).

Formats were read from HEC-RAS 7.0.1's own ``.bc##`` files (``tests/data/wq_*``) and from the engine's
behaviour:

- Ras.exe 7.0.1 leaves out a ``Step Increment`` line after ``Output All Steps`` that the engine reads, and
  writes ``Kinetics Update Freq = 0``, which divides by zero. ``fix`` repairs both
  (``evidence/hec-ras-7.0.1/2-bc-faults``).
- Series are (day, value) pairs, a 20-character day (8 decimals) and a 12-character value, four pairs a line;
  days count from ``Sim StartDate``/``Sim StartTime``.
- The engine writes a restart at the first computation step that starts at or after the requested time, and
  only if the run goes on past it. Ras.exe starts a run from a restart by writing the state into the initial
  conditions as text, in 8-character fields, ten a line; ``set_initial`` does the same.
- Output rows for cells are step averages; the restart holds the state.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import h5py
import numpy as np

from .windows import GuestError, WindowsHost

TS = "Results/Unsteady/Output/Output Blocks/Base Output/Unsteady Time Series"
KINETICS = "Event Conditions/Water Quality"
_PAIR = re.compile(r"^( *-?\d+\.\d{8})(.{12})")
_INT = re.compile(r"^ *-?\d+$")


# ---------------------------------------------------------------- numbers

def fmt8(x: float) -> str:
    """The closest value to x that fits an 8-character field (right-aligned), as the engine reads ICs."""
    x = float(x)
    if x == 0 or not math.isfinite(x):
        return f"{0:8d}" if x == 0 else f"{x:8.1E}"
    cands = []
    for d in range(8):
        s = f"{x:.{d}f}"
        cands += [s, s.replace("0.", ".", 1) if s.startswith(("0.", "-0.")) else s]
    for d in range(5):
        s = f"{x:.{d}E}"
        cands += [s, re.sub(r"E([+-])0(\d)$", r"E\1\2", s)]
    cands = [s for s in cands if len(s) <= 8]
    best = min(cands, key=lambda s: (abs(float(s) - x), len(s)))
    return best.rjust(8)


def _pairs_line(pairs: list[tuple[float, str]]) -> list[str]:
    out = []
    for i in range(0, len(pairs), 4):
        out.append("".join(f"{d:20.8f}{v:>12}" for d, v in pairs[i:i + 4]))
    return out


def value12(v: float) -> str:
    s = f"{v:.7g}"
    if len(s) > 12:
        s = f"{v:.5E}"
    return s


# ---------------------------------------------------------------- .bc file

@dataclass
class Series:
    """One (day, value) series in a .bc file: its label line, count line and pair lines."""
    label: str
    count_line: int   # index of the line holding the number of pairs
    first: int        # first pair line
    end: int          # one past the last pair line

    def pairs(self, lines: list[str]) -> list[tuple[float, str]]:
        out = []
        for l in lines[self.first:self.end]:
            for i in range(0, len(l), 32):
                out.append((float(l[i:i + 20]), l[i + 20:i + 32].strip()))
        return out


class Bc:
    """A ``.bc##`` file as lines (CRLF on disk)."""

    def __init__(self, text: str):
        self.lines = text.replace("\r\n", "\n").split("\n")
        if self.lines and self.lines[-1] == "":
            self.lines.pop()

    @classmethod
    def read(cls, path: Path) -> "Bc":
        return cls(Path(path).read_bytes().decode("latin-1"))

    def text(self) -> str:
        return "\r\n".join(self.lines) + "\r\n"

    def write(self, path: Path) -> None:
        Path(path).write_bytes(self.text().encode("latin-1"))

    def copy(self) -> "Bc":
        b = Bc("")
        b.lines = list(self.lines)
        return b

    # header -------------------------------------------------------------
    def _find(self, key: str) -> int:
        for i, l in enumerate(self.lines):
            if l.startswith(key):
                return i
        raise KeyError(f".bc has no line starting {key!r}")

    def get(self, key: str) -> str:
        """Value of a header line 'Key = value' (key given up to its '=')."""
        l = self.lines[self._find(key)]
        return l.split("=", 1)[1].strip()

    def set(self, key: str, value: str) -> None:
        i = self._find(key)
        head = self.lines[i].split("=", 1)[0]
        self.lines[i] = f"{head}= {value}"

    def _set_flag(self, key: str, on: bool) -> None:
        i = self._find(key)
        head = self.lines[i].split("=", 1)[0]
        self.lines[i] = f"{head}=        {'T' if on else 'F'}"

    def fix(self) -> list[str]:
        """Repair Ras.exe 7.0.1's two .bc faults the engine trips on; returns what was changed."""
        done = []
        i = self._find("Output All Steps")
        if not self.lines[i + 1].startswith("Step Increment"):
            self.lines.insert(i + 1, "Step Increment         = 1")
            done.append("added Step Increment = 1")
        if float(self.get("Kinetics Update Freq")) == 0:
            self.set("Kinetics Update Freq   ", "1")
            done.append("Kinetics Update Freq 0 -> 1")
        return done

    @property
    def start(self) -> datetime:
        return datetime.strptime(self.get("Sim StartDate") + self.get("Sim StartTime").rjust(4, "0"), "%d%b%Y%H%M")

    # series -------------------------------------------------------------
    def series(self) -> list[Series]:
        out, ls, i = [], self.lines, 0
        while i < len(ls) - 1:
            if _INT.match(ls[i]) and _is_pairs(ls[i + 1]):
                n = int(ls[i])
                j, got = i + 1, 0
                while j < len(ls) and got < n and _is_pairs(ls[j]):
                    got += len(ls[j]) // 32
                    j += 1
                if got == n:
                    out.append(Series(ls[i - 1].strip(), i, i + 1, j))
                    i = j
                    continue
            i += 1
        return out

    def shift(self, days: float) -> None:
        """Subtract days from every series day (to start the file later in the same event)."""
        for k, l in enumerate(self.lines):
            if _is_pairs(l):
                self.lines[k] = "".join(f"{float(l[i:i + 20]) - days:20.8f}" + l[i + 20:i + 32]
                                        for i in range(0, len(l), 32))

    def set_series(self, s: Series, pairs: list[tuple[float, float]]) -> None:
        """Replace a series' pairs (day, value); later Series objects from this file are stale after this."""
        body = _pairs_line([(d, value12(v)) for d, v in pairs])
        self.lines[s.first:s.end] = body
        self.lines[s.count_line] = f"{len(pairs):8d}"

    # window -------------------------------------------------------------
    def window(self, start: datetime, days: float, step_s: float, write_restart: bool = True,
               hydro_start: datetime | None = None) -> None:
        """Set the run to [start, start + days] plus one computation step, with a restart at the end.

        The engine writes a restart at the first step starting at or after the requested time and only if
        the run goes on, so the run ends one step late and asks for the restart half a step early: with
        fixed steps the restart is the state at exactly start + days.
        """
        d0 = (start - self.start).total_seconds() / 86400
        if d0:
            self.shift(d0)
        e = step_s / 86400
        self.set("Sim Start (days)       ", "0")
        self.set("Sim End   (days)       ", f"{days + e:.12g}")
        self.set("Sim StartDate          ", f"{start:%d%b%Y}".upper())
        self.set("Sim StartTime          ", f"{start:%H%M}")
        self.set("Max time step(sec)     ", f"{step_s:g}")
        self._set_flag("Write Restart", write_restart)
        self.set("Restart SimTime   ", f"{days - e / 2:.12g}" if write_restart else "0")
        if hydro_start is not None:
            self.set("Hydrodynamics date diff ", f"{(start - hydro_start).total_seconds() / 86400:.12g}")

    def set_file(self, label: str, name: str) -> None:
        """Set the file name on the line after a label ('Hydrodynamics File', 'XS Property Tables File')."""
        i = self.lines.index(label)
        self.lines[i + 1] = name

    def restart_name(self) -> str:
        return self.lines[self._find("Restart SimTime") + 1].strip()

    def set_restart_name(self, name: str) -> None:
        self.lines[self._find("Restart SimTime") + 1] = name

    # initial conditions ---------------------------------------------------
    def constituents(self) -> list[str]:
        i0 = self.lines.index("Initial Conditions")
        out = []
        for l in self.lines[i0 + 1:]:
            if l.startswith("Boundary Conditions"):
                break
            if l.startswith("Constituent = "):
                out.append(l[len("Constituent = "):].rsplit(" ", 1)[0].strip())
        return out

    def set_initial(self, names: list[str], state: np.ndarray) -> None:
        """Initial conditions from a state (cells x constituents, in the order of names), 8-character fields."""
        if not np.all(np.isfinite(state)):
            raise ValueError("water quality state has NaN or infinite values; the engine can't start from it")
        i0 = self.lines.index("Initial Conditions")
        col = {n: k for k, n in enumerate(names)}
        i = i0 + 1
        while not self.lines[i].startswith("Boundary Conditions"):
            l = self.lines[i]
            if l.startswith("Constituent = "):
                name = l[len("Constituent = "):].rsplit(" ", 1)[0].strip()
                j = i + 1
                while not self.lines[j].startswith(("Constituent = ", "Boundary Conditions")):
                    j += 1
                vals = [fmt8(v) for v in state[:, col[name]]]
                body = ["".join(vals[k:k + 10]) for k in range(0, len(vals), 10)]
                self.lines[i + 1:j] = body
                i += 1 + len(body)
                continue
            i += 1

    def initial(self) -> dict[str, np.ndarray]:
        i0 = self.lines.index("Initial Conditions")
        out, name, vals = {}, None, []
        for l in self.lines[i0 + 1:]:
            if l.startswith(("Constituent = ", "Boundary Conditions")):
                if name is not None:
                    out[name] = np.array(vals)
                if l.startswith("Boundary Conditions"):
                    break
                name, vals = l[len("Constituent = "):].rsplit(" ", 1)[0].strip(), []
                continue
            vals += [float(l[k:k + 8]) for k in range(0, len(l), 8) if l[k:k + 8].strip()]
        return out


def _is_pairs(l: str) -> bool:
    return len(l) >= 32 and len(l) % 32 == 0 and all(_PAIR.match(l[i:i + 32]) for i in range(0, len(l), 32))


# ---------------------------------------------------------------- restart file

def read_restart(path: Path) -> tuple[list[str], np.ndarray]:
    """A ``.wqrst``: 26-byte header, names in 32-byte fields, int32 cell count, then cells x constituents
    as float64 (cell by cell). Returns (names, state[cell, constituent])."""
    b = Path(path).read_bytes()
    if not b.startswith(b"Version 4.0"):
        raise ValueError(f"{path}: not a HEC-RAS water quality restart file")
    for n in range(1, 64):
        off = 26 + 32 * n
        if off + 4 > len(b):
            break
        ncell = int(np.frombuffer(b[off:off + 4], "<i4")[0])
        if ncell > 0 and len(b) - off - 4 == ncell * n * 8:
            names = [b[26 + 32 * k:58 + 32 * k].decode("latin-1").strip() for k in range(n)]
            return names, np.frombuffer(b[off + 4:], "<f8").reshape(ncell, n).copy()
    raise ValueError(f"{path}: unexpected restart layout ({len(b)} bytes)")


# ---------------------------------------------------------------- cell output (.wq##.hdf)

CELLS = "Concentrations/WQ Cells/Constituents"


def read_series(path: Path, lay: "Layout", constituent: str = "Water Temperature",
                after: datetime | None = None, until: datetime | None = None) -> tuple[list[datetime], np.ndarray]:
    """One constituent's output series at every water quality cell, from the engine's ``.wq##.hdf``.

    Returns (times, values[time, cell]), cells in the order of ``lay`` (the BMI's cell grid), values as float64
    (the file holds float32) in the ``.bc``'s units (deg C for temperature). Each cell's series is read by name,
    ``Concentrations/WQ Cells/Constituents/<river> <reach>/<RS up> to <RS down>``, its column from the
    ``Constituent List`` beside it. Rows are the engine's output at its output times (``Output Interval`` in the
    ``.bc``): step averages, not states. Only rows with after < time <= until are kept, when given.
    """
    with h5py.File(path, "r") as h:
        if "Concentrations/Time Date Stamp" not in h or CELLS not in h:
            raise ValueError(f"{path}: not a HEC-RAS water quality output file (no {CELLS})")
        stamps = [datetime.strptime((r[0] if np.ndim(r) else r).decode().strip(), "%d%b%Y %H:%M:%S")
                  for r in h["Concentrations/Time Date Stamp"][:]]
        g = h[CELLS]
        names = [(r[0] if np.ndim(r) else r).decode("latin-1").strip() for r in g["Constituent List"][:]]
        if constituent not in names:
            raise KeyError(f"{path}: no {constituent!r} in its output ({names})")
        col = names.index(constituent)
        reaches = {" ".join(k.split()): g[k] for k in g if isinstance(g[k], h5py.Group)}
        cols = []
        for up, dn in lay.cell_faces:
            (river, reach, rs_up), rs_dn = lay.face_loc[up - 1], lay.face_loc[dn - 1][2]
            grp = reaches.get(" ".join(f"{river} {reach}".split()))
            name = f"{rs_up} to {rs_dn}"
            if grp is None or name not in grp:
                raise KeyError(f"{path}: no series for cell {river}/{reach}/{rs_up} - {rs_dn}")
            d = grp[name]
            if d.ndim != 2 or d.shape[1] != len(names):
                raise ValueError(f"{path}: {d.name} has shape {d.shape}, not (time, {len(names)} constituents)")
            cols.append(d[:, col])
    values = np.column_stack(cols).astype(np.float64) if cols else np.empty((len(stamps), 0))
    keep = [k for k, t in enumerate(stamps) if (after is None or t > after) and (until is None or t <= until)]
    return [stamps[k] for k in keep], values[keep]


# ---------------------------------------------------------------- binary output (.wq##)

MISSING = float(np.finfo(np.float32).max)   # the engine's "no value" (a boundary record's hydraulics)
HYDRAULICS = {"volume": ("Volume", "m3"), "surface_area": ("Surface Area", "m2"), "flow": ("Flow", "m3/s"),
              "depth": ("Depth", "m")}


@dataclass
class Output:
    """The engine's binary output (``.wq##``) for one run, cells in a layout's order.

    ``days`` is each row's time in days from ``start`` (the run's start); ``cells[row, cell, variable]`` and
    ``boundaries[name][row, variable]`` are the engine's single-precision values, NaN where it wrote none (the
    boundary records carry the constituents only). ``names`` and ``units`` are the variables as the file lists them;
    a pathway's name appears twice, and its first column holds the values. ``lengths`` is what the engine took as each
    cell's length: in HEC-RAS 7.0.1 its upstream cross section's ``ZSTRT`` (docs/water-quality.md)."""
    start: datetime
    days: np.ndarray
    names: list[str]
    units: list[str]
    cells: np.ndarray
    boundaries: dict[str, np.ndarray]
    lengths: np.ndarray

    def column(self, name: str) -> np.ndarray:
        """A variable at every row and cell, float64 (the first column of that name)."""
        if name not in self.names:
            raise KeyError(f"no {name!r} in the engine's output ({self.names})")
        return self.cells[:, :, self.names.index(name)].astype(np.float64)

    def cut(self, after: datetime | None = None, until: datetime | None = None) -> "Output":
        """Only the rows with after < time <= until (to a millisecond)."""
        t = np.round(self.days * 86400, 3)
        keep = np.ones(len(t), bool)
        if after is not None:
            keep &= t > round((after - self.start).total_seconds(), 3)
        if until is not None:
            keep &= t <= round((until - self.start).total_seconds(), 3)
        return Output(self.start, self.days[keep], self.names, self.units, self.cells[keep],
                      {k: v[keep] for k, v in self.boundaries.items()}, self.lengths)

    def times(self) -> list[datetime]:
        return [self.start + timedelta(seconds=float(s)) for s in np.round(self.days * 86400, 3)]


def read_output(path: Path, lay: "Layout | None" = None) -> Output:
    """The engine's binary output, ``.wq##`` (read from HEC-RAS 7.0.1's own files; docs/water-quality.md).

    Little-endian. A header of 32-character labels, each followed by its value: the first row's position and the
    row length (4-byte words, counted from 1), the version, the start date and time, the numbers of storage areas,
    reaches and variable groups; then each group's variables (32-character name, 32-character units), each reach
    (river and reach, 16 characters each, and its record count) and its records (a label, the cell number, the
    upstream and downstream station, 16 characters each, 32 empty bytes and a float32 length); then the rows: the
    time in days (float64) and every record's variables (float32). A reach's records are its upstream boundary, its
    cells in order and its downstream boundary. With ``lay``, cells come in the layout's order (the BMI's grid)."""
    b = Path(path).read_bytes()
    pos = 0

    def label() -> str:
        nonlocal pos
        pos += 32
        return b[pos - 32:pos].decode("latin-1").strip()

    def i4() -> int:
        nonlocal pos
        pos += 4
        return int(np.frombuffer(b, "<i4", 1, pos - 4)[0])

    def text(n: int) -> str:
        nonlocal pos
        pos += n
        return b[pos - n:pos].decode("latin-1").strip("\0 ")

    if not b.startswith(b"FIRST TIME SERIES POINTER"):
        raise ValueError(f"{path}: not a HEC-RAS water quality output file (.wq##)")
    head: dict = {}
    for _ in range(2):
        k = label()
        head[k] = i4()
    k = label()
    head[k] = (i4(), i4(), i4())
    k = label()
    head[k] = text(12)
    k = label()
    head[k] = text(4)
    for _ in range(3):
        k = label()
        head[k] = i4()
    if head.get("NUMBER OF STORAGE AREAS (SA)"):
        raise NotImplementedError(f"{path}: storage area records in the water quality output aren't read yet")
    groups: dict[str, list[tuple[str, str]]] = {}
    while b[pos:pos + 3] == b"VG ":
        k, n = label(), i4()
        groups[k] = [(text(32), text(32)) for _ in range(n)]
    over, xs = groups.get("VG TIME SERIES OVERALL"), groups.get("VG CROSS SECTIONS (XS)")
    if over != [("Time", "DOUBLE PRECISION DAYS")] or not xs:
        raise ValueError(f"{path}: unexpected variable groups {list(groups)}")
    recs = []   # (river, reach, cell number, upstream station, downstream station or boundary, length)
    for _ in range(head["NUMBER OF REACHES"]):
        if not label().startswith("RIVER NAME"):
            raise ValueError(f"{path}: expected a reach at byte {pos - 32}")
        river, reach, n = text(16), text(16), i4()
        for _ in range(n):
            label()
            idx, up, dn = i4(), text(16), text(16)
            pos += 32
            recs.append((river, reach, idx, up, dn, float(np.frombuffer(b, "<f4", 1, pos)[0])))
            pos += 4
    first, words = head["FIRST TIME SERIES POINTER"], head["TIME SERIES POINTER OFFSET"]
    nv = len(xs)
    size = 8 + 4 * len(recs) * nv
    if size != 4 * (words - 1) or label() != "START OF TIME SERIES DATA" or pos != 4 * (first - 1):
        raise ValueError(f"{path}: the rows don't start or measure as its header says")
    if (len(b) - pos) % size:
        raise ValueError(f"{path}: {len(b) - pos} bytes of rows isn't a whole number of {size}-byte rows "
                         "(did the engine stop while writing?)")
    rows = np.frombuffer(b, np.dtype([("t", "<f8"), ("v", "<f4", (len(recs), nv))]), offset=pos)
    vals = rows["v"].astype(np.float32)
    vals[vals == np.float32(MISSING)] = np.nan
    bnd = {f"{r[0]}/{r[1]}/{r[3]} {r[4]}": vals[:, k, :] for k, r in enumerate(recs) if r[4].endswith("Boundary")}
    cell = [k for k, r in enumerate(recs) if not r[4].endswith("Boundary")]
    if lay is not None:
        at = {(" ".join(r[0].split()), " ".join(r[1].split()), r[3], r[4]): k for k, r in enumerate(recs)}
        cell = []
        for up, dn in lay.cell_faces:
            (river, reach, rs_up), rs_dn = lay.face_loc[up - 1], lay.face_loc[dn - 1][2]
            key = (" ".join(river.split()), " ".join(reach.split()), rs_up, rs_dn)
            if key not in at:
                raise KeyError(f"{path}: no record for cell {river}/{reach}/{rs_up} - {rs_dn}")
            cell.append(at[key])
    start = datetime.strptime(head["STARTING DATE"] + head["STARTING TIME"].rjust(4, "0"), "%d%b%Y%H%M")
    return Output(start, rows["t"].astype(np.float64), [n for n, _ in xs], [u for _, u in xs], vals[:, cell, :], bnd,
                  np.array([recs[k][5] for k in cell], dtype=np.float64))


def hydraulics(out: Output) -> dict[str, np.ndarray]:
    """Each cell's volume (m3), surface area (m2), flow (m3 s-1) and depth (m) at every row, as the engine wrote
    them (an SI .bc##'s output)."""
    got = {}
    for key, (name, unit) in HYDRAULICS.items():
        k = out.names.index(name) if name in out.names else None
        if k is None or out.units[k] != unit:
            raise ValueError(f"the engine's output has no {name} in {unit} ({list(zip(out.names, out.units))})")
        got[key] = out.column(name)
    return got


def pathways(out: Output, names: list[str]) -> dict[str, np.ndarray]:
    """Each named pathway at every row and cell (the first of its two columns; the second is written as 0)."""
    missing = [n for n in names if n not in out.names]
    if missing:
        raise KeyError(f"no pathway {missing} in the engine's output: was its output flag set?")
    return {n: out.column(n) for n in names}


# ---------------------------------------------------------------- the engine's water continuity summary

SUMMARY = ("cells", "reach_in", "reach_out", "lateral_in", "lateral_out", "error")
_SUMMARY_ROW = re.compile(r"^\s*([-\d.Ee+]+)\|\s*" + r"\s+".join([r"([-\d.Ee+]+)"] * 6) + r"\|\s*$", re.M)


def read_summary(msg: Path) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """The engine's water continuity summary from its message file (``System Summary = T`` in the .bc##).

    Returns (days from the run's start, columns), one row per computation step, every column in m3 as the engine
    prints it (six or four significant digits): ``cells``, the water in all cells; ``reach_in`` and ``reach_out``,
    over the step at the reaches' ends; ``lateral_in`` and ``lateral_out``, over the step through lateral inflows
    and withdrawals; ``error``, the engine's continuity error over the step."""
    t = Path(msg).read_bytes().decode("latin-1")
    if "System summary information" not in t:
        raise ValueError(f"{msg}: no system summary (set System Summary = T in the .bc##)")
    rows = np.array([[float(x) for x in m.groups()] for m in _SUMMARY_ROW.finditer(t)], dtype=np.float64)
    if rows.size == 0:
        raise ValueError(f"{msg}: the system summary has no rows")
    return rows[:, 0], {k: rows[:, j + 1] for j, k in enumerate(SUMMARY)}


def step_range(msg: Path) -> tuple[float, float]:
    """(min, max) computation step in seconds, from the engine's message file (in min, or sec under a minute)."""
    t = Path(msg).read_bytes().decode("latin-1")
    out = []
    for key in ("Minimum", "Maximum"):
        m = re.search(rf"{key} Time Step =\s*([\d.]+) (min|sec)", t)
        if not m:
            raise ValueError(f"{msg}: no time step summary (did the run finish?)")
        out.append(float(m.group(1)) * (60 if m.group(2) == "min" else 1))
    return out[0], out[1]


# ---------------------------------------------------------------- engine

class WqEngineError(RuntimeError):
    pass


class WqEngine:
    """HEC-RAS's ``RasWaterQuality.exe``, run natively on Windows or in a Parallels Windows VM.

    ``runner``: ``"native"`` (on Windows) or ``"parallels"`` (macOS host: ``prlctl exec <vm>`` as the logged-in
    user; the run folder must be under ``share_host``, which the guest sees as ``share_guest``, by default the
    home folder as ``\\\\psf\\Home``). The guest copies the folder to its own disk, runs there and copies back
    (``windows.WindowsHost``, which ``Ras.exe`` runs through too).
    """

    DEFAULT_EXE = r"C:\Program Files (x86)\HEC\HEC-RAS\7.0.1\x64\RasWaterQuality.exe"

    def __init__(self, exe: str = DEFAULT_EXE, runner: str = "auto", vm: str = "Windows 11",
                 share_host: str | os.PathLike | None = None, share_guest: str = r"\\psf\Home",
                 guest_dir: str = r"C:\hecras-bmi-wq", retries: int = 10):
        try:
            self.host = WindowsHost(runner, vm, share_host, share_guest, guest_dir, retries)
        except GuestError as e:
            raise WqEngineError(str(e)) from None
        self.exe, self.runner, self.vm = exe.replace("/", "\\"), self.host.runner, vm

    def _guest(self, p: Path) -> str:
        return self.host.guest(p)

    def run(self, folder: Path, hdf_name: str) -> float:
        """Run the engine on ``folder/hdf_name``; returns wall seconds. Outputs land in folder."""
        folder = Path(folder).resolve()
        t0 = time.time()
        out, code = self.host.run(folder, [f'"{self.exe}" "%WORK%\\{hdf_name}"'])
        (folder / "wq_engine.log").write_text(out)
        if code != 0 or "Water Quality Simulation Complete" not in out:
            tail = "\n".join(l for l in out.splitlines()[-30:] if l.strip())
            raise WqEngineError(f"RasWaterQuality failed (exit {code}) in {folder}:\n{tail}")
        return time.time() - t0


# ---------------------------------------------------------------- the model's layout, from the .bc

MET = ("Air Temperature", "Humidity", "Short Wave", "Cloudiness", "Wind Speed", "Barometric Pressure")


@dataclass
class Layout:
    """Water quality cells, boundaries and met datasets, as the .bc lists them."""
    face_loc: list[tuple[str, str, str]]     # (river, reach, RS) of each face
    cell_faces: list[tuple[int, int]]        # (upstream face, downstream face), 1-based
    boundaries: list[tuple[str, str]]        # (constituent, location label) of each boundary series, in order
    met_names: list[str]                     # met dataset names
    laterals: list[str] = field(default_factory=list)   # each lateral inflow's flow series, by its label

    @property
    def n_cells(self) -> int:
        return len(self.cell_faces)


def layout(b: Bc) -> Layout:
    ls = b.lines
    i = ls.index("WQ Faces and Cells")
    n = int(ls[i + 1])
    head = ls[i + 2]
    cols = [head.index(k) for k in ("River", "Reach", "RS", "FUpCell")]
    faces = []
    for l in ls[i + 3:i + 3 + n]:
        faces.append((l[cols[0]:cols[1]].strip(), l[cols[1]:cols[2]].strip(), l[cols[2]:cols[3]].strip()))
    j = ls.index("WQ Cell")
    m = int(ls[j + 1])
    cells = []
    for l in ls[j + 3:j + 3 + m]:
        _, up, dn = (int(x) for x in l.split()[:3])
        cells.append((up, dn))
    k0, k1 = ls.index("Boundary Conditions"), ls.index("Lateral Boundary Conditions")
    found = b.series()
    bnds = [tuple(s.label.split(" at: ", 1)) for s in found if k0 < s.count_line < k1 and " at: " in s.label]
    m0 = ls.index("Meteorological Datasets")
    lats = [s.label for s in found if k1 < s.count_line < m0 and s.label.startswith("Lateral ")]
    nm = int(ls[m0 + 1])
    met_names, k = [], m0 + 2
    for _ in range(nm):
        met_names.append(ls[k].strip())
        k = next(q for q in range(k + 1, len(ls)) if ls[q] == MET[-1]) + 1
        k = next(q for q in range(k, len(ls)) if not _INT.match(ls[q]) and not _is_pairs(ls[q]))
    return Layout(faces, cells, bnds, met_names, lats)


def met_series(b: Bc) -> list[dict[str, Series]]:
    """Per met dataset, its six series by name."""
    m0 = b.lines.index("Meteorological Datasets")
    found = [s for s in b.series() if s.count_line > m0 and s.label in MET]
    if len(found) % len(MET):
        raise ValueError(f".bc met data: {len(found)} series, not a multiple of {len(MET)}")
    return [{s.label: s for s in found[k:k + len(MET)]} for k in range(0, len(found), len(MET))]


_B_LATERAL = re.compile(r"^(Uniform )?Lateral Inflow (?:Time Series|Hydrograph) - River: (.*?)  Reach: (.*?)  RS: (.*?)"
                        r" to (.*)$")


def lateral_label(b_key: str, lay: Layout) -> str | None:
    """The .bc## flow series of the lateral inflow a .b## series feeds, by its label, or None if the .b## series isn't
    a lateral inflow or the .bc## has no series for it.

    Found on HEC-RAS 7.0.1 (``tools/si_units_probe.py``): the .b##'s ``Uniform Lateral Inflow Time Series - River:
    <river>  Reach: <reach>  RS: <from> to <to>`` is the .bc##'s ``Lateral Uniform Lateral: <river> <reach> <from> -
    <to>``, and a point lateral's ``Lateral Inflow Time Series - ... RS: <at> to <next>`` its ``Lateral Point Lateral:
    <river> <reach> <at>``. An upstream flow hydrograph or a groundwater interflow has no .bc## flow series: the engine
    takes an upstream inflow from the hydraulics."""
    m = _B_LATERAL.match(b_key.strip())
    if not m:
        return None
    uniform, river, reach, rs1, rs2 = m.groups()
    loc = f"{river} {reach} {rs1} - {rs2}" if uniform else f"{river} {reach} {rs1}"
    want = ("Lateral Uniform Lateral: " if uniform else "Lateral Point Lateral: ") + " ".join(loc.split())
    hits = [x for x in lay.laterals if " ".join(x.split()) == want]
    if len(hits) > 1:
        raise ValueError(f"{len(hits)} .bc## lateral series match {b_key!r}: {hits}")
    return hits[0] if hits else None


# ---------------------------------------------------------------- kinetics pathways

def _names(a) -> list[str]:
    return [(n.decode("latin-1") if isinstance(n, bytes) else str(n)).strip() for n in a]


def _selected_libraries(h: h5py.File) -> list[h5py.Group]:
    out = []
    for g in h[f"{KINETICS}/Kinetics Libraries"].values():
        sel = g.attrs.get("Is Selected", b"False")
        if (sel.decode() if isinstance(sel, bytes) else str(sel)).strip() == "True" and "Pathways" in g:
            out.append(g)
    return out


def pathway_names(hdf: Path) -> set[str] | None:
    """The pathways of a plan HDF's selected kinetics libraries, or None if it has no kinetics."""
    with h5py.File(hdf, "r") as h:
        if KINETICS not in h:
            return None
        return {n for g in _selected_libraries(h) for n in _names(g["Pathways"]["Pathway Name"][()])}


# ---------------------------------------------------------------- cell lengths

XSEC = "Geometry/GeomPreprocess/XSEC Properties"
XSEC_TABLES = "Geometry/GeomPreprocess/Property Tables"
XS_ATTRIBUTES = "Geometry/Cross Sections/Attributes"
# a cross section's elevations in XSEC Properties; the preprocessor writes 1.03632e38 where one has none
XSEC_ELEVATIONS = ("ELV", "ZMN", "ZSTRT", "Z_OB_Store", "Priessman Elevation", "Top of Pilot Channel")
CELL_LENGTHS = ("engine", "channel")


def _xs_index(h: h5py.File) -> dict[tuple[str, str, str], int]:
    a = h[XS_ATTRIBUTES][:]
    rs = "RS" if "RS" in a.dtype.names else "Station"
    return {(" ".join(_names([r["River"]])[0].split()), " ".join(_names([r["Reach"]])[0].split()),
             _names([r[rs]])[0]): j for j, r in enumerate(a)}


def cell_lengths(hdf: Path, lay: "Layout") -> tuple[np.ndarray, np.ndarray]:
    """Each water quality cell's length (m in an SI plan), in the layout's order: (the engine's, the channel's).

    The engine's is what HEC-RAS 7.0.1's engine takes: the ``ZSTRT`` of the cell's upstream cross section, the
    start elevation of the property table it reads there (docs/water-quality.md). The channel's is the channel reach length from the
    cell's upstream face to its downstream face, the sum of ``SLGCH`` (the geometry's channel lengths, as the
    preprocessor holds them) over the cross sections between them. A cell must lie within one reach."""
    with h5py.File(hdf, "r") as h:
        at = _xs_index(h)
        xp = h[XSEC]
        z, lch = xp["ZSTRT"][()].astype(np.float64), xp["SLGCH"][()].astype(np.float64)
        if len(z) != len(at):
            raise ValueError(f"{hdf}: {len(z)} cross sections in {XSEC}, {len(at)} in {XS_ATTRIBUTES}")
    eng, ch = [], []
    for up, dn in lay.cell_faces:
        (river, reach, rs_up), (river2, reach2, rs_dn) = lay.face_loc[up - 1], lay.face_loc[dn - 1]
        k = [at.get((" ".join(r.split()), " ".join(c.split()), s)) for r, c, s in
             ((river, reach, rs_up), (river2, reach2, rs_dn))]
        if None in k or (river2, reach2) != (river, reach) or k[1] <= k[0]:
            raise ValueError(f"water quality cell {river}/{reach}/{rs_up} - {river2}/{reach2}/{rs_dn}: not two "
                             "cross sections of one reach, upstream first (a cell across a junction isn't handled)")
        eng.append(z[k[0]])
        ch.append(lch[k[0]:k[1]].sum())
    return np.array(eng), np.array(ch)


def set_cell_lengths(hdf: Path, lay: "Layout") -> np.ndarray:
    """Make HEC-RAS 7.0.1's engine take each cell's channel length (``cell_lengths``) instead of ``ZSTRT``, in
    ``hdf`` (a run's copy of the plan HDF, with its results); returns those lengths, in the layout's order.

    The engine takes ``ZSTRT`` both as the start elevation of the property tables, to look up a cross section's
    flow area and top width at its water surface, and as the cell's length. So every elevation the engine reads
    at the cell's upstream cross section moves by the same amount, d = length - ``ZSTRT``: its ``XSEC
    Properties`` elevations, the elevation column of the property table it reads there (the j-th for the j-th
    cross section, its own) and its water surface at every row. Its depths, areas and widths stay
    as the engine had them (to single precision), and its cell volume and surface area become the mean of the two
    faces' flow areas and top widths times the channel length (tested on HEC's Nutrient Example and the
    Saline-Raisin study's reach: docs/water-quality.md). Nothing else in the file changes. Never use it on a plan HDF that
    anything other than the water quality engine reads afterwards: its elevations no longer describe the river."""
    eng, ch = cell_lengths(hdf, lay)
    with h5py.File(hdf, "r") as h:
        at = _xs_index(h)
    d = np.zeros(len(at))
    for (up, _), e, c in zip(lay.cell_faces, eng, ch):
        river, reach, rs = lay.face_loc[up - 1]
        d[at[(" ".join(river.split()), " ".join(reach.split()), rs)]] = c - e
    with h5py.File(hdf, "r+") as h:
        xp = h[XSEC]
        for k in XSEC_ELEVATIONS:
            if k in xp:
                v = xp[k][()]
                real = np.abs(v.astype(np.float64)) < 1e30
                xp[k][...] = np.where(real, v.astype(np.float64) + d, v).astype(v.dtype)
        info, val = h[XSEC_TABLES]["XSEC Info"][:], h[XSEC_TABLES]["XSEC Value"][:]
        if len(info) < len(d):
            raise ValueError(f"{hdf}: {len(info)} property tables for {len(d)} cross sections")
        # the j-th table is the j-th cross section's own, as the engine reads it; HEC-RAS writes an inline
        # structure's table after the cross sections': docs/water-quality.md, "Property tables below a structure"
        for j, row in enumerate(info[:len(d)]):
            s, n = int(row[0]), int(row[1])
            val[s:s + n, 0] = (val[s:s + n, 0].astype(np.float64) + d[j]).astype(val.dtype)
        h[XSEC_TABLES]["XSEC Value"][...] = val
        names = next((h[k][:] for k in (f"{TS}/Cross Sections/Cross Section Attributes",
                                          "Results/Unsteady/Geometry Info/Cross Section Attributes") if k in h), None)
        if names is None:
            raise ValueError(f"{hdf}: no results' cross section names to place the water surfaces by")
        cols = [at[(" ".join(_names([r["River"]])[0].split()), " ".join(_names([r["Reach"]])[0].split()),
                    _names([r["Station"]])[0])] for r in names]
        ws = h[f"{TS}/Cross Sections/Water Surface"]
        w = ws[:]
        ws[...] = (w.astype(np.float64) + d[cols][None, :]).astype(w.dtype)
        if not np.allclose(xp["ZSTRT"][()][[at[(" ".join(lay.face_loc[u - 1][0].split()),
                                                 " ".join(lay.face_loc[u - 1][1].split()), lay.face_loc[u - 1][2])]
                                             for u, _ in lay.cell_faces]], ch, rtol=1e-6, atol=1e-3):
            raise RuntimeError(f"{hdf}: ZSTRT doesn't read back as the cells' channel lengths")
    return ch


# ---------------------------------------------------------------- windows

# the .bc's met series: (BMI input name, units, factor from .bc units to SI). An SI .bc holds deg C, mb and W m-2.
# Humidity in the .bc is vapour pressure in mb, whatever humidity unit the .w## file states: Ras.exe converts it
# (a dew point of 3.9 deg C, "Constant Units= 4", is written as 8.0755 mb, Tetens' saturation vapour pressure at
# 3.9 deg C; 15 deg C as 17.0535), in U.S. customary plans too. The BMI input is that vapour pressure in Pa.
MET_INPUTS = {
    "Air Temperature": ("atmosphere_bottom_air__temperature", "deg_C", 1.0),
    "Humidity": ("atmosphere_bottom_air_water~vapor__partial_pressure", "Pa", 100.0),
    "Short Wave": ("land_surface_radiation~incoming~shortwave__energy_flux", "W m-2", 1.0),
    "Cloudiness": ("atmosphere_clouds__area_fraction", "1", 1.0),
    "Wind Speed": ("atmosphere_bottom_air_flow__reference_height_speed", "m s-1", 1.0),
    "Barometric Pressure": ("atmosphere_bottom_air__pressure", "Pa", 100.0),
}
TEMPERATURE = "Water Temperature"


class WqWindows:
    """Water quality run window by window on the hydraulics of each window, chained through the engine's restarts.

    ``template`` is Ras.exe's ``.bc##`` for the plan over its full simulation. Each window is written from it:
    the run times (one fixed step past the window's end, restart half a step before it, so the restart is the
    state at the window's end), the initial conditions (from the previous window's restart; the first window keeps
    the template's), the series shifted to the window's start, and any held inputs.

    The engine's own outputs, which change no result (docs/water-quality.md): ``pathways`` names kinetics pathways
    whose output flags are set in each window's plan HDF (the energy budget's heat terms, ``q_net`` and its parts),
    with the pathway step set to the computation step; ``summary`` sets ``System Summary`` (the water continuity
    table in the message file); ``every_step`` sets ``Output Interval`` to the computation step.

    ``cell_length``: ``"engine"`` (the default) leaves HEC-RAS's files as they are, so the engine takes each cell's
    length as HEC-RAS 7.0.1's does (``ZSTRT``, a cross section's start elevation: docs/water-quality.md);
    ``"channel"`` makes it take the cell's channel length (``set_cell_lengths``, in each window's copy of the plan
    HDF only), and checks the engine's output for it.
    """

    def __init__(self, template: Path, project: str, plan: str, geom: str, folder: Path, engine: WqEngine,
                 step: float | None = None, kinetics: Path | None = None, keep: Path | None = None,
                 pathways: list[str] | None = None, summary: bool = False, every_step: bool = False,
                 cell_length: str = "engine"):
        if cell_length not in CELL_LENGTHS:
            raise ValueError(f"cell_length must be one of {', '.join(CELL_LENGTHS)}, not {cell_length!r}")
        self.cell_length = cell_length
        self.lengths: np.ndarray | None = None     # the lengths set (cell_length = "channel"), layout order
        self.template = Bc.read(template)
        self.pathways = list(pathways or [])
        self.summary, self.every_step = bool(summary), bool(every_step)
        # where to keep each window's cell output (.wq##.hdf) under a dated name; None: only the last window's
        self.keep = Path(keep) if keep else None
        # the kinetics (Event Conditions/Water Quality) the engine reads from the plan HDF; a plan preprocessed
        # without water quality lacks them, and the Windows run that wrote the .bc## has them
        self.kinetics = Path(kinetics) if kinetics else None
        self.fixes = self.template.fix()
        if self.template.get("SI Units").upper() != "T":
            raise NotImplementedError(f"{Path(template).name}: water quality in U.S. customary units isn't "
                                      "supported yet (the .bc's units haven't been checked against HEC-RAS)")
        self.project, self.plan, self.geom = project, plan, geom
        self.folder, self.engine = Path(folder), engine
        self.layout = layout(self.template)
        self.names = self.template.constituents()
        self.step = float(step if step is not None else self.template.get("Max time step(sec)"))
        if self.step <= 0 or 86400 % self.step:
            raise ValueError(f"water quality step {self.step} s: must divide a day")
        self.state: np.ndarray | None = None
        self.state_start = np.column_stack([self.template.initial()[n] for n in self.names])
        # held inputs: boundary series (index in layout.boundaries) and met (dataset, series name) -> .bc value
        self.held_bnd = np.full(len(self.layout.boundaries), np.nan)
        self.held_met = {(k, m): np.nan for k in range(len(self.layout.met_names)) for m in MET}
        # held lateral inflows: .bc lateral label -> (day from the window's start, flow in the .bc's units) points,
        # the last held to the window's end; a flow held over the window is one point at day 0. An SI .bc## holds
        # lateral flows in m3 s-1 (Ras.exe writes the .u##'s 1 m3/s as 1, while the .b## has 35.31467 cfs). Values
        # are written with their sign: a negative lateral is a withdrawal.
        self.held_lat: dict[str, list[tuple[float, float]]] = {}
        self.steps: list[tuple[float, float]] = []
        self._last_row: dict[str, np.ndarray] = {}
        self.bc: Bc | None = None

    @property
    def hdf(self) -> str:
        return f"{self.project}.p{self.plan}.hdf"

    @property
    def restart(self) -> str:
        return f"{self.project}.p{self.plan}.wqrst"

    @property
    def output(self) -> Path:
        """The last window's cell output, ``<project>.wq##.hdf`` in the run folder (replaced by the next window)."""
        return self.folder / f"{self.project}.wq{self.plan}.hdf"

    def kept_name(self, start: datetime, kind: str = "hdf") -> str:
        """A kept window file's name: ``hdf`` the cell output (.wq##.hdf), ``output`` the binary output (.wq##),
        ``messages`` the message file (.wq_msg##)."""
        stamp = f"{start:%Y%m%dT%H%M}"
        return {"hdf": f"{self.project}.wq{self.plan}.{stamp}.hdf", "output": f"{self.project}.wq{self.plan}.{stamp}",
                "messages": f"{self.project}.wq_msg{self.plan}.{stamp}"}[kind]

    @property
    def binary(self) -> Path:
        """The last window's binary output, ``<project>.wq##``."""
        return self.folder / f"{self.project}.wq{self.plan}"

    @property
    def messages(self) -> Path:
        """The last window's message file, ``<project>.wq_msg##``."""
        return self.folder / f"{self.project}.wq_msg{self.plan}"

    def outputs(self, start: datetime, end: datetime, path: Path | None = None) -> Output:
        """A window's binary output (``read_output``), rows after start up to and including end; from ``path`` (a
        kept file) or the last window's."""
        f = Path(path) if path is not None else self.binary
        if not f.exists():
            raise FileNotFoundError(f"{f}: no water quality output (no window has run, or the engine wrote none)")
        return read_output(f, self.layout).cut(start, end)

    def summaries(self, start: datetime, end: datetime,
                  path: Path | None = None) -> tuple[list[datetime], dict[str, np.ndarray]]:
        """A window's water continuity summary (``read_summary``), rows after start up to and including end."""
        if not self.summary:
            raise ValueError("no summary: set summary = true in [water_quality]")
        f = Path(path) if path is not None else self.messages
        days, cols = read_summary(f)
        # days from the window's start, printed to six decimals (0.09 s): put on the step they round from
        secs = np.round(days * 86400 / self.step) * self.step
        keep = (secs > 0) & (secs <= (end - start).total_seconds() + 1e-6)
        return [start + timedelta(seconds=float(x)) for x in secs[keep]], {k: v[keep] for k, v in cols.items()}

    def series(self, start: datetime, end: datetime, constituent: str = TEMPERATURE,
               path: Path | None = None) -> tuple[list[datetime], np.ndarray]:
        """A window's output series at every cell, rows after start up to and including end (``read_series``);
        from ``path`` (a kept file) or the last window's output."""
        if self.every_step:
            # at every step the engine's .wq##.hdf leaves a row out and its stamps run a row ahead; its binary output
            # has every row at its time (docs/water-quality.md)
            o = self.outputs(start, end, None if path is None else Path(str(path)[:-len(".hdf")]))
            return o.times(), o.column(constituent)
        f = Path(path) if path is not None else self.output
        if not f.exists():
            raise FileNotFoundError(f"{f}: no water quality output (no window has run, or the engine wrote none)")
        return read_series(f, self.layout, constituent, after=start, until=end)

    def value_at_start(self, label: str) -> float:
        s = next(x for x in self.template.series() if x.label == label)
        return float(s.pairs(self.template.lines)[0][1])

    def run(self, start: datetime, end: datetime, hydraulics: Path, xs_tables: Path,
            series_lat: dict[str, list[tuple[float, float]]] | None = None,
            series_bnd: dict[int, list[tuple[float, float]]] | None = None) -> np.ndarray:
        """One window on hydraulics computed for exactly [start, end]; returns the state at end (cells x
        constituents) and keeps it for the next window.

        ``series_lat`` (lateral label) and ``series_bnd`` (index in ``layout.boundaries``) are series for this window
        only, (day from the window's start, value in the .bc's units) points from day 0 to the window's end, values
        as the .bc's twelve characters hold them; they replace the held value or the template's series, and the last
        value is held over the run's extra steps past the end."""
        secs = (end - start).total_seconds()
        if secs <= 0 or secs % self.step:
            raise ValueError(f"water quality window of {secs:g} s: must be a whole number of {self.step:g} s steps "
                             "(the restart falls on a step)")
        days = secs / 86400
        b = self.template.copy()
        b.window(start, days, self.step, hydro_start=start)
        if self.summary:
            b._set_flag("System Summary", True)
        if self.every_step:
            b.set("Output Interval", repr(self.step / 86400))
        if self.pathways:
            b.set("Pathway Time Step(d)", repr(self.step / 86400))
        b.set_file("Hydrodynamics File", self.hdf)
        b.set_file("XS Property Tables File", xs_tables.name)
        b.set_restart_name(self.restart)
        if self.state is not None:
            b.set_initial(self.names, self.state)
        last = days + 2 * self.step / 86400
        series_bnd = series_bnd or {}
        bnd, checked = {}, {}
        for k, ((c, loc), v) in enumerate(zip(self.layout.boundaries, self.held_bnd)):
            if k in series_bnd:
                bnd[f"{c} at: {loc}"] = checked[f"{c} at: {loc}"] = self._window_points(series_bnd[k], last)
            elif not np.isnan(v):
                bnd[f"{c} at: {loc}"] = [(0.0, v), (last, v)]
        for label, pts in bnd.items():
            s = next(x for x in b.series() if x.label == label)
            b.set_series(s, pts)
        for (k, m), v in self.held_met.items():
            if not np.isnan(v):
                b.set_series(met_series(b)[k][m], [(0.0, v), (last, v)])
        lats = {label: self._window_points(pts, last) for label, pts in {**self.held_lat, **(series_lat or {})}.items()}
        for label, pts in lats.items():
            s = next((x for x in b.series() if x.label == label), None)
            if s is None:
                raise WqEngineError(f"the .bc has no lateral series {label!r}")
            b.set_series(s, pts)

        f = self.folder
        if f.exists():
            shutil.rmtree(f)
        f.mkdir(parents=True)
        b.write(f / f"{self.project}.bc{self.plan}")
        self._check_written(f / f"{self.project}.bc{self.plan}", {**lats, **checked})
        self.bc = b     # the window's .bc## as written (boundary_series reads its temperatures)
        shutil.copy2(hydraulics, f / self.hdf)
        self._carry_start(f / self.hdf)
        self._add_kinetics(f / self.hdf)
        if self.pathways:
            self.set_pathways(f / self.hdf)
        if xs_tables.exists():   # steady hydraulics' property tables; unsteady runs read the plan HDF
            if self.cell_length != "engine":
                raise WqEngineError(f"cell_length = {self.cell_length!r} is for unsteady hydraulics; this plan's "
                                    f"water quality reads steady property tables ({xs_tables.name})")
            shutil.copy2(xs_tables, f / xs_tables.name)
        if self.cell_length == "channel":
            self.lengths = set_cell_lengths(f / self.hdf, self.layout)
        self.engine.run(f, self.hdf)
        if self.lengths is not None:
            got = read_output(self.binary, self.layout).lengths
            if not np.allclose(got, self.lengths, rtol=1e-6, atol=1e-3):
                k = int(np.argmax(np.abs(got - self.lengths)))
                raise WqEngineError(f"the engine took cell {k + 1}'s length as {got[k]:g}, not the channel's "
                                    f"{self.lengths[k]:g}: HEC-RAS's engine doesn't read the cell length as 7.0.1 "
                                    "does (docs/water-quality.md)")
        lo, hi = step_range(f / f"{self.project}.wq_msg{self.plan}")
        self.steps.append((lo, hi))
        if abs(lo - self.step) > 1e-6 or abs(hi - self.step) > 1e-6:
            raise WqEngineError(f"water quality steps ran {lo:g}-{hi:g} s, not a fixed {self.step:g} s (the "
                                "Courant limit cut them): the restart would not fall on the window's end. Use a "
                                "smaller step.")
        names, st = read_restart(f / self.restart)
        if names != self.names:
            raise WqEngineError(f"restart constituents {names} differ from the .bc's {self.names}")
        if st.shape[0] != self.layout.n_cells:
            raise WqEngineError(f"restart has {st.shape[0]} cells, the .bc {self.layout.n_cells}")
        self.state = st
        if self.keep is not None and self.output.exists():
            self.keep.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.output, self.keep / self.kept_name(start))
            for kind, src in (("output", self.binary), ("messages", self.messages)):
                if src.exists():
                    shutil.copy2(src, self.keep / self.kept_name(start, kind))
        return st

    @staticmethod
    def _window_points(pts: list[tuple[float, float]], last: float) -> list[tuple[float, float]]:
        """A held series' points inside the window's run, [0, last] in days, the value at the last point held to
        ``last``. A point inside a run of equal values (as the .bc's twelve characters write them) is left out: the
        series is the same, and the engine, interpolating between equal values, rounds differently on every
        segment (a constant written as 25 points ran 1e-13 deg C off the same constant written as two, on HEC's
        Nutrient model; docs/water-quality.md)."""
        if not pts:
            raise ValueError("a held series needs at least one point")
        keep = [(float(d), float(v)) for d, v in sorted(pts) if d < last]
        if not keep or keep[0][0] > 0:
            raise ValueError(f"a held series must start at the window's start (day 0), not day {sorted(pts)[0][0]:g}")
        keep.append((last, keep[-1][1]))
        text = [value12(v) for _, v in keep]
        return [p for k, p in enumerate(keep) if k in (0, len(keep) - 1) or not text[k - 1] == text[k] == text[k + 1]]

    def _check_written(self, path: Path, lats: dict[str, list[tuple[float, float]]]) -> None:
        """Read the window's .bc back: each held lateral and each series as set, to the 12 characters it holds."""
        w = Bc.read(path)
        got = {s.label: s for s in w.series() if s.label in lats}
        for label, pts in lats.items():
            have = got[label].pairs(w.lines) if label in got else []
            want = [(round(d, 8), value12(v).strip()) for d, v in pts]
            if [(round(d, 8), v) for d, v in have] != want:
                raise WqEngineError(f"{path.name}: series {label!r} reads back as {have}, not {want}")

    def _add_kinetics(self, hdf: Path) -> None:
        with h5py.File(hdf, "r+") as h:
            if KINETICS in h:
                return
            if self.kinetics is None:
                raise WqEngineError(f"the plan HDF has no {KINETICS} (water quality kinetics): set kinetics in "
                                    "[water_quality] to the .p##.hdf of the Windows run that wrote the .bc##")
            with h5py.File(self.kinetics, "r") as k:
                if KINETICS not in k:
                    raise WqEngineError(f"{self.kinetics} has no {KINETICS}")
                h.require_group("Event Conditions")
                k.copy(k[KINETICS], h["Event Conditions"], "Water Quality")

    def set_pathways(self, hdf: Path) -> None:
        """Set the output flag of each of ``pathways`` in the plan HDF's selected kinetics libraries."""
        with h5py.File(hdf, "r+") as h:
            if KINETICS not in h:
                raise WqEngineError(f"{hdf}: no {KINETICS} (water quality kinetics) to set pathways in")
            found = set()
            for g in _selected_libraries(h):
                x = g["Pathways"][()]
                for k, n in enumerate(_names(x["Pathway Name"])):
                    found.add(n)
                    if n in self.pathways:
                        x["Output"][k] = 1
                g["Pathways"][...] = x
        missing = [n for n in self.pathways if n not in found]
        if missing:
            raise WqEngineError(f"no pathway {missing} in the plan's selected kinetics; it has {sorted(found)}")

    def _carry_start(self, hdf: Path) -> None:
        """Give a restarted window's first output row the previous window's last: the same instant.

        HEC-RAS starts a window from its restart file with water surface and flow, but writes the first row's
        lateral flows and velocities as not yet computed (lateral flow 0 where the unbroken run has the inflow).
        The water quality engine reads that row, so it is taken from the window that ended there. Cumulative
        series count from each run's start and are left alone.
        """
        with h5py.File(hdf, "r+") as h:
            ts = h[TS]
            n = len(ts["Time"])
            names: list[str] = []
            ts.visititems(lambda k, o: names.append(k) if isinstance(o, h5py.Dataset) and o.ndim >= 1
                          and o.shape[0] == n and o.dtype.kind == "f" and k.split("/")[-1] not in ("Time", "Time Step")
                          and "Cumulative" not in k else None)
            for k in names:
                if k in self._last_row and ts[k].shape[1:] == self._last_row[k].shape:
                    ts[k][0] = self._last_row[k]
            self._last_row = {k: ts[k][-1].copy() for k in names}
