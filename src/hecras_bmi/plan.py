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
from dataclasses import dataclass, field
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
                      r"|Lateral Inflow Time Series|Uniform Lateral Inflow|Stage and Flow Hydrograph"
                      r"|Groundwater Interflow)", line):
            out.append(_series_after(lines, i, 0))
    return out


def fmt8(v: float) -> str:
    """A value in an 8-character .b field, with as many decimals as fit (HEC writes 1075.53, 25500, .0001)."""
    if abs(v - round(v)) < 1e-9 and len(str(int(round(v)))) <= W:
        return str(int(round(v))).rjust(W)
    for d in range(6, -1, -1):
        t = f"{v:.{d}f}".rstrip("0").rstrip(".")
        t = t.replace("0.", ".", 1) if t.startswith("0.") else t.replace("-0.", "-.", 1)
        if len(t) <= W:
            return t.rjust(W)
    return f"{v:.2E}".rjust(W)


def window_pairs(pairs: list[tuple[float, float]], t0: float, t1: float) -> list[tuple[float, float, bool]]:
    """Points of a linearly interpolated series inside [t0, t1], with values interpolated at either edge
    that falls between points. Each item is (t, value, copied) where copied marks an original point."""
    inside = [(t, v, True) for t, v in pairs if t0 - 1e-9 <= t <= t1 + 1e-9]
    out = list(inside)
    for edge in (t0, t1):
        if any(abs(t - edge) < 1e-9 for t, _, _ in inside):
            continue
        before = [(t, v) for t, v in pairs if t < edge]
        after = [(t, v) for t, v in pairs if t > edge]
        if before and after:
            (ta, va), (tb, vb) = before[-1], after[0]
            out.append((edge, va + (vb - va) * (edge - ta) / (tb - ta), False))
        elif before:  # past the series' end: hold the last value, as HEC-RAS does
            out.append((edge, before[-1][1], False))
        elif after:
            out.append((edge, after[0][1], False))
    return sorted(out)


def _slice_pairs(tokens: list[str], h0: float, h1: float) -> list[tuple[float, str]]:
    raw = {float(tokens[k]): tokens[k + 1] for k in range(0, len(tokens) - 1, 2)}
    pairs = [(h, float(v)) for h, v in raw.items()]
    return [(h - h0, raw[h] if copied else fmt8(v)) for h, v, copied in window_pairs(pairs, h0, h1)]


def _hour_field(h: float) -> str:
    return fmt8(h)  # HEC's own style: 0, 24, .25, 1.25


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
    # series held constant over the window, in the model's units: .b header line -> value, HDF name -> value
    constant_b: dict[str, float] = field(default_factory=dict)
    constant_hdf: dict[str, float] = field(default_factory=dict)
    # HEC-RAS's detailed computation log (.bco##): off unless asked for. ras-commander's preprocessing turns it
    # on, and for a 1D/2D model it is over 100 MB a window.
    detailed_log: bool = False


def patch_b(text: str, w: Window) -> str:
    lines = text.replace("\r\n", "\n").split("\n")
    h0 = (w.start - w.origin).total_seconds() / 3600
    h1 = (w.end - w.origin).total_seconds() / 3600

    # series first (line counts change), from the bottom up so indices stay valid
    series = sorted(find_series(lines), key=lambda s: s.count_idx, reverse=True)
    gate_lengths = []
    for s in series:
        tokens = []
        for line in lines[s.count_idx + 1: s.count_idx + 1 + s.data_lines]:
            tokens += _fields(line)
        header = lines[s.count_idx - 1].strip()
        if header in w.constant_b:
            v = fmt8(w.constant_b[header])
            pairs = [(0.0, v), (h1 - h0, v)]
        else:
            pairs = _slice_pairs(tokens[: 2 * s.n], h0, h1)
        lines[s.count_idx] = str(len(pairs)).rjust(W)
        lines[s.count_idx + 1: s.count_idx + 1 + s.data_lines] = _format_pairs(pairs)
        if lines[s.count_idx - 1].startswith("Gate:"):
            gate_lengths.append(len(pairs))

    for i, line in enumerate(lines):
        if line.startswith("Number of Gate Groups"):
            f = lines[i + 1].split()
            if int(f[0]) > 0:
                f[1] = str(max(gate_lengths)) if gate_lengths else f[1]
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
        elif line.startswith("Log File Information") and i + 1 < len(lines):
            out.append(line)
            i += 1
            out.append(lines[i] if w.detailed_log else "       F       0       0")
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
            if full.ndim != 2 or full.shape[1] != 2:
                continue
            if name.split("/")[-1] in w.constant_hdf:
                v = w.constant_hdf[name.split("/")[-1]]
                keep = np.array([(0.0, v), (d1 - d0, v)], dtype=np.float64)
            else:
                pts = window_pairs([(float(t), float(v)) for t, v in full], d0, d1)
                keep = np.array([(t - d0, v) for t, v, _ in pts], dtype=np.float64)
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


# ---------------------------------------------------------------- flow boundaries

FLOW_KINDS = ("Upstream Flow Hydrograph", "Flow Hydrograph", "Lateral Inflow Hydrograph", "Lateral Inflow Time Series",
              "Uniform Lateral Inflow")


@dataclass
class Boundary:
    """A flow boundary: where the engine reads it (its .b header, its plan-HDF dataset, or both) and its series."""
    b_header: str | None
    hdf_name: str | None
    pairs: list[tuple[float, float]]   # (hours from the plan's start, flow in model units)

    @property
    def id(self) -> str:
        if self.hdf_name:
            return self.hdf_name
        return self.b_header.split(" - ", 1)[-1].strip()

    def value_at(self, hour: float) -> float:
        return float(np.interp(hour, [t for t, _ in self.pairs], [q for _, q in self.pairs]))

    def volume(self, h0: float, h1: float) -> float:
        """Integral of the series (linear between points, held past its ends) over [h0, h1], in flow x hours."""
        pts = window_pairs(self.pairs, h0, h1)
        t = np.array([p[0] for p in pts])
        q = np.array([p[1] for p in pts])
        return float(np.sum((q[1:] + q[:-1]) / 2 * np.diff(t)))


PLACEHOLDER = "River: Fake River"  # HEC-RAS's stand-in .b entry for a 2D boundary line, whose series is in the HDF


def flow_boundaries(b_text: str, hdf_path: Path | None = None) -> list[Boundary]:
    """The plan's flow boundaries, each with where RasUnsteady reads it.

    Tested on 7.0.1: a 1D boundary's series is read from the .b file (a change made only in the plan HDF has no
    effect); a 2D boundary line's series is read from the plan HDF, and the .b holds a placeholder for it
    ("River: Fake River", a constant). A .b series is matched to its HDF copy by its values, so both can be kept
    in step and the boundary takes HEC-RAS's own name.
    """
    lines = b_text.replace("\r\n", "\n").split("\n")
    out = []
    for s in find_series(lines):
        header = lines[s.count_idx - 1].strip()
        if not header.startswith(FLOW_KINDS) or PLACEHOLDER in header:
            continue
        tokens = []
        for line in lines[s.count_idx + 1: s.count_idx + 1 + s.data_lines]:
            tokens += _fields(line)
        pairs = [(float(tokens[k]), float(tokens[k + 1])) for k in range(0, 2 * s.n, 2)]
        out.append(Boundary(header, None, pairs))
    if hdf_path is None:
        return out
    cands = {}
    with h5py.File(hdf_path, "r") as h:
        g = h.get("Event Conditions/Unsteady/Boundary Conditions")
        if g is not None:
            for grp in g:
                if "Flow Hydrograph" not in grp and "Inflow" not in grp:
                    continue
                for name, ds in g[grp].items():
                    a = ds[()]
                    if a.ndim == 2 and a.shape[1] == 2:
                        cands[name] = a.astype(np.float64)
    used = set()
    for b in out:
        t = np.array([p[0] for p in b.pairs])
        v = np.array([p[1] for p in b.pairs])
        for name, a in cands.items():
            if name in used or len(a) != len(t):
                continue
            if np.allclose(a[:, 0] * 24, t, atol=1e-3) and np.allclose(a[:, 1], v, rtol=1e-4, atol=1e-3):
                b.hdf_name = name
                used.add(name)
                break
    for name, a in cands.items():
        if name not in used:
            out.append(Boundary(None, name, [(float(d) * 24, float(q)) for d, q in a]))
    return out
