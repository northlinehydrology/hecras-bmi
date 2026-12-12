"""Defect 3: copy the small files that carry the proof out of reproduce.py's work folder.

    uv run python evidence/hec-ras-7.0.1/3-wq-start-later/collect.py <work folder> [<out>]

Keeps each version's plan (.p02, as run), Ras.exe's log and compute messages, one .bc02 as Ras.exe wrote it (every
version's is byte-identical: results.json has each one's SHA-256), results.json and ``sources.sha256`` (SHA-256 of
every file in the work folder).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import h5py

N = "WaterQualityExamp"
MESSAGES = "Results/Summary/Compute Messages (text)"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    work = Path(argv[0]).resolve()
    out = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent
    res = json.loads((work / "results.json").read_text())
    for v in res:
        s, t = work / v, out / "versions" / v
        t.mkdir(parents=True, exist_ok=True)
        shutil.copy2(s / f"{N}.p02", t / f"{N}.p02")
        shutil.copy2(s / "ras_compute.log", t / "ras_compute.log")
        with h5py.File(s / f"{N}.p02.hdf", "r") as h:
            m = h[MESSAGES][()]
        m = m[0] if getattr(m, "ndim", 0) else m
        (t / "compute_messages.txt").write_text(m.decode("latin-1").replace("\r", ""))
    shutil.copy2(work / "control" / f"{N}.bc02", out / f"{N}.bc02.as_written_by_Ras.exe_every_version")
    shutil.copy2(work / "results.json", out / "results.json")
    lines = [f"{sha(p)}  {p.relative_to(work).as_posix()}  ({p.stat().st_size} bytes)\n"
             for p in sorted(work.rglob("*")) if p.is_file()]
    (out / "sources.sha256").write_text("".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
