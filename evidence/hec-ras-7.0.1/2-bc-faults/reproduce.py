"""Defect 2: RasWaterQuality.exe 7.0.1 stops on the .bc## that Ras.exe 7.0.1 writes for HEC's own Nutrient Example.

Two steps, both run in Windows HEC-RAS 7.0.1 (natively or in a Parallels VM, through hecras_bmi.windows):

1. ``ras``: Ras.exe -c on HEC's Nutrient Example as HEC ships it (steady plan p01, ``Program Version=6.00``), in a
   copy with the plan's old results (.p01.hdf, .bc01, .wq01, .wq_msg01, .wqo) removed, so everything after is
   Ras.exe 7.0.1's. Ras.exe writes the .bc01 and runs RasWaterQuality.exe on it itself.
2. ``engine``: RasWaterQuality.exe directly on a Ras.exe-written plan HDF with four versions of its .bc##:
   ``as_written`` (Ras.exe's file), ``step_increment_only`` (``Step Increment = 1`` added after ``Output All
   Steps``), ``kinetics_only`` (``Kinetics Update Freq`` 0 -> 1) and ``both`` (hecras_bmi's ``Bc.fix()``).

    uv run python evidence/hec-ras-7.0.1/2-bc-faults/reproduce.py <HEC's Nutrient Example folder> <work under home> \\
        [--unsteady <folder with Ras.exe's WaterQualityExamp.p02.hdf and .bc02>]

Writes <work>/results.json. Everything the engine printed (stdout and stderr), its exit code, its .wq_msg## and the
files it wrote are kept in each run's folder.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

import h5py

from hecras_bmi.stage import RAS_EXE
from hecras_bmi.windows import WindowsHost
from hecras_bmi.wq import WqEngine

N = "WaterQualityExamp"
MESSAGES = "Results/Summary/Compute Messages (text)"
EXE = WqEngine.DEFAULT_EXE


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def variant(text: str, step: bool, kinetics: bool) -> str:
    """Ras.exe's .bc## text with either or both faults repaired (the same edits as hecras_bmi.wq.Bc.fix)."""
    lines = text.split("\r\n")
    if step:
        i = next(k for k, l in enumerate(lines) if l.startswith("Output All Steps"))
        assert not lines[i + 1].startswith("Step Increment"), "Ras.exe's file already has Step Increment"
        lines.insert(i + 1, "Step Increment         = 1")
    if kinetics:
        i = next(k for k, l in enumerate(lines) if l.startswith("Kinetics Update Freq"))
        assert lines[i].split("=", 1)[1].strip() == "0", lines[i]
        lines[i] = lines[i].split("=", 1)[0] + "= 1"
    return "\r\n".join(lines)


def compute_messages(hdf: Path) -> str:
    with h5py.File(hdf, "r") as h:
        m = h[MESSAGES][()]
    t = m[0] if getattr(m, "ndim", 0) else m
    return (t.decode("latin-1") if isinstance(t, bytes) else str(t)).replace("\r", "")


def ras_run(example: Path, work: Path) -> dict:
    d = work / "ras_steady_p01"
    if d.exists():
        shutil.rmtree(d)
    shutil.copytree(example, d)
    for ext in ("p01.hdf", "bc01", "wq01", "wq_msg01", "wqo"):
        (d / f"{N}.{ext}").unlink(missing_ok=True)
    host = WindowsHost(guest_dir=r"C:\hecras-bmi-ras")
    w = host.work_dir(d)
    out, code = host.run(d, [f'"{RAS_EXE}" -c "{w}\\{N}.prj" "{w}\\{N}.p01"', "echo Ras.exe exit code %ERRORLEVEL%"],
                         timeout=900, image="Ras.exe")
    (d / "ras_compute.log").write_text(out)
    msgs = compute_messages(d / f"{N}.p01.hdf")
    (d / "compute_messages.txt").write_text(msgs)
    return dict(folder=d.name, ras_exit_line=[l for l in out.splitlines() if "exit code" in l],
                bc=f"{N}.bc01", bc_sha256=sha(d / f"{N}.bc01"),
                wq_msg=(d / f"{N}.wq_msg01").read_text(errors="replace") if (d / f"{N}.wq_msg01").exists() else None,
                engine_lines=[l for l in msgs.splitlines() if "Fatal" in l or "terminated" in l],
                wrote=sorted(p.name for p in d.iterdir()))


def engine_runs(src: Path, plan: str, work: Path) -> dict:
    """The engine on src's <N>.p<plan>.hdf with each version of src's <N>.bc<plan>."""
    text = (src / f"{N}.bc{plan}").read_bytes().decode("latin-1")
    host = WindowsHost(guest_dir=r"C:\hecras-bmi-wq")
    res = {}
    for name, step, kin in (("as_written", False, False), ("step_increment_only", True, False),
                            ("kinetics_only", False, True), ("both", True, True)):
        d = work / f"engine_p{plan}" / name
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
        shutil.copy2(src / f"{N}.p{plan}.hdf", d)
        (d / f"{N}.bc{plan}").write_bytes(variant(text, step, kin).encode("latin-1"))
        out, code = host.run(d, [f'"{EXE}" "%WORK%\\{N}.p{plan}.hdf" 2>&1',
                                 "echo RasWaterQuality.exe exit code %ERRORLEVEL%"],
                             timeout=600, image="RasWaterQuality.exe")
        (d / "engine_console.log").write_text(out)
        exit_line = [l for l in out.splitlines() if l.startswith("RasWaterQuality.exe exit code")]
        msg = d / f"{N}.wq_msg{plan}"
        res[name] = dict(
            step_increment_added=step, kinetics_update_freq_fixed=kin,
            bc_sha256=sha(d / f"{N}.bc{plan}"),
            exit_code=int(exit_line[-1].split()[-1]) if exit_line else None,
            complete="Water Quality Simulation Complete" in out,
            console_tail=[l for l in out.splitlines() if l.strip()][-12:],
            wq_msg_tail=[l for l in msg.read_text(errors="replace").splitlines() if l.strip()][-8:] if msg.exists() else None,
            wrote=sorted(p.name for p in d.iterdir()))
        print(plan, name, "exit", res[name]["exit_code"], "complete", res[name]["complete"], flush=True)
    return res


def main(argv=None) -> int:
    a = argparse.ArgumentParser()
    a.add_argument("example", type=Path, help="HEC's Nutrient Example folder, as HEC ships it")
    a.add_argument("work", type=Path, help="a folder under the home folder (the VM shares it)")
    a.add_argument("--unsteady", type=Path, help="a folder with Ras.exe's WaterQualityExamp.p02.hdf and .bc02")
    o = a.parse_args(argv)
    work = o.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    out = {"ras": ras_run(o.example.resolve(), work)}
    print("Ras.exe", out["ras"]["ras_exit_line"], out["ras"]["engine_lines"], flush=True)
    out["engine_p01"] = engine_runs(work / "ras_steady_p01", "01", work)
    if o.unsteady:
        out["engine_p02"] = engine_runs(o.unsteady.resolve(), "02", work)
    (work / "results.json").write_text(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
