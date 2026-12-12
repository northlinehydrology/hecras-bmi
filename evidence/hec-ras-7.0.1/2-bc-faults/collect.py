"""Defect 2: copy the small files that carry the proof out of reproduce.py's work folder.

    uv run python evidence/hec-ras-7.0.1/2-bc-faults/collect.py <work folder> <HEC's Nutrient Example folder> [<out>]

Keeps each run's .bc## exactly as the engine read it, the engine's console output (stdout and stderr) and message
file, Ras.exe's own compute messages and .bc01, HEC's shipped .bc01 for comparison, results.json, and
``sources.sha256`` (SHA-256 of every file in the work folder, the HDFs and the engine's outputs included).
"""
from __future__ import annotations

import hashlib
import shutil
import sys
from pathlib import Path

N = "WaterQualityExamp"


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    work, example = Path(argv[0]).resolve(), Path(argv[1]).resolve()
    out = Path(argv[2]) if len(argv) > 2 else Path(__file__).resolve().parent
    r = work / "ras_steady_p01"
    d = out / "ras_steady_p01"
    d.mkdir(parents=True, exist_ok=True)
    for f in (f"{N}.p01", f"{N}.prj", "compute_messages.txt", "ras_compute.log"):
        shutil.copy2(r / f, d / f)
    shutil.copy2(r / f"{N}.bc01", d / f"{N}.bc01.as_written_by_Ras.exe_7.0.1")
    shutil.copy2(r / f"{N}.wq_msg01", d / f"{N}.wq_msg01.Ras.exe_own_run")
    shutil.copy2(example / f"{N}.bc01", d / f"{N}.bc01.as_shipped_by_HEC")
    for plan in ("01", "02"):
        for v in ("as_written", "step_increment_only", "kinetics_only", "both"):
            s, t = work / f"engine_p{plan}" / v, out / f"engine_p{plan}" / v
            t.mkdir(parents=True, exist_ok=True)
            for f in (f"{N}.bc{plan}", f"{N}.wq_msg{plan}"):
                shutil.copy2(s / f, t / f)
            log = (s / "engine_console.log").read_text()
            if len(log) > 20000:      # a complete run prints a progress line per step: keep the head and the tail
                ls = log.splitlines()
                log = "\n".join(ls[:40] + [f"... ({len(ls) - 80} progress lines left out; full log in the archive)"]
                                + ls[-40:]) + "\n"
            (t / "engine_console.log").write_text(log)
    shutil.copy2(work / "results.json", out / "results.json")
    lines = [f"{sha(p)}  {p.relative_to(work).as_posix()}  ({p.stat().st_size} bytes)\n"
             for p in sorted(work.rglob("*")) if p.is_file()]
    (out / "sources.sha256").write_text("".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
