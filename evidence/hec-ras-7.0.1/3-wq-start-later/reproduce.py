"""Defect 3 (to check): does Ras.exe 7.0.1 honour a water quality start later than the hydraulics' start?

HEC's Nutrient Example made unsteady (hecras-bmi's tools/nutrient_unsteady.py; tests/data/projects/nutrient-unsteady:
hydraulics 21AUG2000 0000 to 25AUG2000 0000). Each version edits only the plan's ``WQ StartDate``/``WQ StartTime``
and ``WQ EndDate``/``WQ EndTime`` lines, then Windows HEC-RAS runs the plan (``Ras.exe -c``, as
hecras_bmi.stage.compute: geometry preprocessor, unsteady hydraulics, the .bc02). Then RasWaterQuality.exe runs on
Ras.exe's own .p02.hdf with the .bc02's two 7.0.1 faults repaired (defect 2; ``Bc.fix``), to see what period the
engine itself simulates.

- ``control``: water quality 21AUG2000 0000 to 25AUG2000 0000 (as the hydraulics);
- ``later_start``: 22AUG2000 0000 to 25AUG2000 0000;
- ``earlier_end``: 21AUG2000 0000 to 24AUG2000 0000;
- ``later_start_earlier_end``: 22AUG2000 0000 to 24AUG2000 0000;
- ``later_start_1200``: 22AUG2000 1200 to 25AUG2000 0000.

    uv run python evidence/hec-ras-7.0.1/3-wq-start-later/reproduce.py tests/data/projects/nutrient-unsteady <work under home>

Writes <work>/results.json: each version's plan lines as run (and as Ras.exe left them), the .bc02 header and the
period of the engine's output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

from hecras_bmi.stage import compute
from hecras_bmi.wq import Bc, WqEngine, layout, read_output

N = "WaterQualityExamp"
VERSIONS = {"control": ("21AUG2000", "0000", "25AUG2000", "0000"),
            "later_start": ("22AUG2000", "0000", "25AUG2000", "0000"),
            "earlier_end": ("21AUG2000", "0000", "24AUG2000", "0000"),
            "later_start_earlier_end": ("22AUG2000", "0000", "24AUG2000", "0000"),
            "later_start_1200": ("22AUG2000", "1200", "25AUG2000", "0000")}
HEAD = ("Sim Start (days)", "Sim End   (days)", "Sim StartDate", "Sim StartTime", "Max time step(sec)",
        "Hydrodynamics date diff")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def plan_lines(p: Path) -> list[str]:
    return [l for l in p.read_bytes().decode("latin-1").split("\r\n")
            if l.startswith(("Simulation Date", "WQ StartDate", "WQ StartTime", "WQ EndDate", "WQ EndTime"))]


def main(argv=None) -> int:
    a = argparse.ArgumentParser()
    a.add_argument("project", type=Path, help="the unsteady Nutrient project (tools/nutrient_unsteady.py)")
    a.add_argument("work", type=Path, help="a folder under the home folder (the VM shares it)")
    a.add_argument("--only", nargs="*", default=list(VERSIONS))
    o = a.parse_args(argv)
    work = o.work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    out = {}
    for name in o.only:
        sd, st, ed, et = VERSIONS[name]
        d = work / name
        if d.exists():
            shutil.rmtree(d)
        shutil.copytree(o.project, d)
        p = d / f"{N}.p02"
        t = p.read_bytes().decode("latin-1")
        for key, val in (("WQ StartDate", sd), ("WQ StartTime", st), ("WQ EndDate", ed), ("WQ EndTime", et)):
            t, n = re.subn(rf"^{key}=[^\r\n]*", f"{key}={val}", t, count=1, flags=re.M)
            assert n == 1, key
        p.write_bytes(t.encode("latin-1"))
        as_run = plan_lines(p)
        (d / "plan_as_run.txt").write_text("\n".join(as_run) + "\n")
        compute(d, N, ["02"])
        bc = Bc.read(d / f"{N}.bc02")
        head = {k: bc.get(k) for k in HEAD if any(l.startswith(k) for l in bc.lines)}
        e = d / "wq"
        e.mkdir()
        shutil.copy2(d / f"{N}.p02.hdf", e)
        b = Bc.read(d / f"{N}.bc02")
        fixed = b.fix()
        b.write(e / f"{N}.bc02")
        WqEngine().run(e, f"{N}.p02.hdf")
        w = read_output(e / f"{N}.wq02", layout(b))
        out[name] = dict(wq_period=[f"{sd} {st}", f"{ed} {et}"], plan_as_run=as_run, plan_after_ras=plan_lines(p),
                         bc02_header=head, bc02_sha256=sha(d / f"{N}.bc02"), bc_fix=fixed,
                         engine_first_day=round(float(w.days[0]), 6), engine_last_day=round(float(w.days[-1]), 6),
                         engine_rows=len(w.days), wq02_sha256=sha(e / f"{N}.wq02"))
        print(name, out[name]["wq_period"], head, "engine days", out[name]["engine_first_day"], "to",
              out[name]["engine_last_day"], flush=True)
    (work / "results.json").write_text(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
