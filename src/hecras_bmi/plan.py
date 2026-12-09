"""Patch a preprocessed HEC-RAS unsteady plan for one run window, without HEC-RAS on Windows.

A plan preprocessed once (``<proj>.p##.tmp.hdf``, ``<proj>.b##``, ``<proj>.x##``) is rewritten for a
window [t0, t1] inside its original simulation: the computational time window, the restart flags
(write a restart at the end, start from a restart file) and every time series cut to the window,
with hours relabelled from the window's start. The full-length files stay the source; each window is
written from them, so values are copied as HEC-RAS wrote them, never reformatted.

Formats were read from HEC-RAS 7.0.1's own output for the same plan with the restart options set in
the GUI's files (``tests/data/oracle_*``): the ``.b##`` is fixed-width text in labelled sections, with
series as (hour, value) pairs in 8-character fields, ten fields a line.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import h5py
import numpy as np

W = 8  # field width in the .b file


# ---------------------------------------------------------------- dates

def ras_date(t: datetime) -> str:
    """'17Feb1999 2400' style: HEC writes midnight as 2400 of the day before."""
    if t.hour == 0 and t.minute == 0:
        p = t - timedelta(days=1)
        return f"{p:%d%b%Y} 2400"
    return f"{t:%d%b%Y %H%M}"


def rst_name(project: str, plan: str, t: datetime) -> str:
    """Restart file name HEC-RAS writes at t: 'BaldEagle.p01.18FEB1999 2400.rst' (midnight as 2400)."""
    day, hm = ras_date(t).split()
    return f"{project}.p{plan}.{day.upper()} {hm}.rst"


def parse_ras_date(s: str) -> datetime:
    s = s.strip()
    d, hm = s.split()
    if hm == "2400":
        return datetime.strptime(d, "%d%b%Y") + timedelta(days=1)
    return datetime.strptime(f"{d} {hm}", "%d%b%Y %H%M")


# ---------------------------------------------------------------- .b file

def _fields(line: str) -> list[str]:
    return [line[i:i + W] for i in range(0, len(line), W) if line[i:i + W].strip() != ""]


@dataclass
class Series:
    """A (hour, value) series block: the count line and the data lines after it."""
    count_idx: int
    n: int

    @property
    def data_lines(self) -> int:
        return math.ceil(2 * self.n / 10)


def _series_after(lines: list[str], header_idx: int, skip: int) -> Series:
    i = header_idx + 1 + skip
    return Series(i, int(lines[i].split()[0]))


def find_series(lines: list[str]) -> list[Series]:
    """Every timed series in the .b file: gate openings and boundary hydrographs."""
    out = []
    for i, line in enumerate(lines):
        if line.startswith("Time Series of Gate Opening Data for:"):
            # flag line, then one 'Gate:' line per gate followed by its series
            j = i + 2
            while j < len(lines) and lines[j].startswith("Gate:"):
                s = _series_after(lines, j, 0)
                out.append(s)
                j = s.count_idx + 1 + s.data_lines
        elif re.match(r"^(Upstream Flow Hydrograph|Stage Hydrograph|Flow Hydrograph|Lateral Inflow Hydrograph"
                      r"|Uniform Lateral Inflow|Stage and Flow Hydrograph|Groundwater Interflow)", line):
            out.append(_series_after(lines, i, 0))
    return out


def _slice_pairs(tokens: list[str], h0: float, h1: float) -> list[tuple[float, str]]:
    pairs = [(float(tokens[k]), tokens[k + 1]) for k in range(0, len(tokens) - 1, 2)]
    return [(h - h0, v) for h, v in pairs if h0 - 1e-9 <= h <= h1 + 1e-9]


def _hour_field(h: float) -> str:
    s = f"{int(round(h))}" if abs(h - round(h)) < 1e-9 else f"{h:g}"
    return s.rjust(W)


def _format_pairs(pairs: list[tuple[float, str]]) -> list[str]:
    flat = []
    for h, v in pairs:
        flat += [_hour_field(h), v]
    return ["".join(flat[k:k + 10]) for k in range(0, len(flat), 10)]


@dataclass
class Window:
    start: datetime  # window start
    end: datetime    # window end
    origin: datetime  # start of the plan's full simulation (hour 0 of the source series)
    write_restart: bool = True
    restart_file: str | None = None  # read initial conditions from this restart file


def patch_b(text: str, w: Window) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    h0 = (w.start - w.origin).total_seconds() / 3600
    h1 = (w.end - w.origin).total_seconds() / 3600

    # series first (line counts change), from the bottom up so indices stay valid
    series = sorted(find_series(lines), key=lambda s: s.count_idx, reverse=True)
    new_lengths = {}
    for s in series:
        tokens = []
        for line in lines[s.count_idx + 1: s.count_idx + 1 + s.data_lines]:
            tokens += _fields(line)
        pairs = _slice_pairs(tokens[: 2 * s.n], h0, h1)
        lines[s.count_idx] = str(len(pairs)).rjust(W)
        lines[s.count_idx + 1: s.count_idx + 1 + s.data_lines] = _format_pairs(pairs)
        new_lengths[s.count_idx] = len(pairs)

    for i, line in enumerate(lines):
        if line.startswith("Number of Gate Groups"):
            f = lines[i + 1].split()
            if int(f[0]) > 0:
                gate_n = [n for idx, n in new_lengths.items()
                          if any(lines[k].startswith("Gate:") for k in range(max(0, idx - 1), idx))]
                f[1] = str(max(gate_n)) if gate_n else f[1]
                lines[i + 1] = "".join(x.rjust(W) for x in f)
            break

    out = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("  Write Restart File"):
            flag = "T" if w.write_restart else "F"
            out.append(f"  Write Restart File    = {flag.rjust(W)}{flag.rjust(W)}")
            if i + 1 < len(lines) and lines[i + 1].startswith("  Time to write IC"):
                i += 1
            if w.write_restart:
                out.append(f"  Time to write IC      = {f'{h1 - h0:g}.'.rjust(W)}{'0'.rjust(W)}")
        elif line.startswith("  Start Date/Time"):
            out.append(f"  Start Date/Time       = {ras_date(w.start)}")
        elif line.startswith("  End Date/Time"):
            out.append(f"  End Date/Time         = {ras_date(w.end)}")
        elif line.startswith("Initial Conditions (use restart file?)"):
            out.append(line)
            i += 1  # flag line
            if i + 1 < len(lines) and lines[i + 1] == "Restart File":
                i += 2
            if w.restart_file:
                out += ["       T", "Restart File", w.restart_file]
            else:
                out.append("       F")
        else:
            out.append(line)
        i += 1
    return "\r\n".join(out)


# ---------------------------------------------------------------- plan HDF

def patch_hdf(path: Path, w: Window, source: Path | None = None) -> None:
    """Rewrite the plan HDF's window, initial conditions and boundary series for w.

    Series are cut from ``source`` (the full-length plan HDF) when given, else from ``path`` itself.
    """
    src = h5py.File(source, "r") if source else None
    with h5py.File(path, "r+") as h:
        pi = h["Plan Data/Plan Information"].attrs
        pi["Simulation Start Time"] = np.bytes_(f"{w.start:%d%b%Y %H:%M:%S}")
        pi["Simulation End Time"] = np.bytes_(f"{w.end:%d%b%Y %H:%M:%S}")
        pi["Time Window"] = np.bytes_(f"{w.start:%d%b%Y %H:%M:%S} to {w.end:%d%b%Y %H:%M:%S}")

        ic = h["Event Conditions/Unsteady/Initial Conditions"].attrs
        if w.restart_file:
            ic["Startup Mode"] = np.bytes_("Restart File")
            ic["Restart Filename"] = np.bytes_(w.restart_file)
        else:
            ic["Startup Mode"] = np.bytes_("Computed")
            if "Restart Filename" in ic:
                del ic["Restart Filename"]

        d0 = (w.start - w.origin).total_seconds() / 86400
        d1 = (w.end - w.origin).total_seconds() / 86400
        bc = h["Event Conditions/Unsteady/Boundary Conditions"]
        timed = []
        bc.visititems(lambda n, o: timed.append(n) if isinstance(o, h5py.Dataset) and "Start Date" in o.attrs else None)
        for name in timed:
            ds = bc[name]
            full = (src["Event Conditions/Unsteady/Boundary Conditions"][name] if src else ds)[()]
            keep = full[(full[:, 0] >= d0 - 1e-6) & (full[:, 0] <= d1 + 1e-6)].copy()
            keep[:, 0] -= d0
            attrs = dict(ds.attrs)
            del bc[name]
            nd = bc.create_dataset(name, data=keep.astype(full.dtype), maxshape=(None, full.shape[1]),
                                   chunks=True)
            for k, v in attrs.items():
                nd.attrs[k] = v
            nd.attrs["Start Date"] = np.bytes_(ras_date(w.start))
            nd.attrs["End Date"] = np.bytes_(ras_date(w.end))
    if src:
        src.close()
