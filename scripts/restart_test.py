"""Restart test: Bald Eagle Creek (HEC-RAS 7.0.1 example, 1D unsteady with bridges and a gated dam)
run once unbroken, then as daily pieces, each started from the previous piece's restart file.

usage: [CASE=1d|2d] uv run python scripts/restart_test.py
Needs work/$PRISTINE (default pristine) (preprocessed plan with Linux geometry tables) and work/engines/7.0.1.
Writes work/$RESTART_OUT (default restart)/{unbroken,day0..}/ and work/restart/summary.json.
"""
import json
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

from hecras_bmi.plan import Window, patch_b, patch_hdf, rst_name

REPO = Path(__file__).resolve().parents[1]
WORK = REPO / "work"
import os

CASES = {
    # HEC's 1D example: 178 cross sections, 10 bridges, a gated inline dam
    "1d": dict(name="BaldEagle", plan="01", geom="01", origin=datetime(1999, 2, 18), end=datetime(1999, 2, 24, 5),
               pristine="pristine", out="restart"),
    # HEC's 2D example, plan p03 with its dam breach off: one 2D area (~18,000 cells), a gated dam
    "2d": dict(name="BaldEagleDamBrk", plan="03", geom="09", origin=datetime(1999, 1, 1, 12),
               end=datetime(1999, 1, 4, 12), pristine="pristine2d", out="restart2d"),
}
CASE = CASES[os.environ.get("CASE", "1d")]
NAME, PLAN, GEOM = CASE["name"], CASE["plan"], CASE["geom"]
ORIGIN, END = CASE["origin"], CASE["end"]
OUT = WORK / os.environ.get("RESTART_OUT", CASE["out"])
PRISTINE = WORK / os.environ.get("PRISTINE", CASE["pristine"])


def solve(folder: Path) -> dict:
    rel = folder.relative_to(REPO)
    t0 = time.time()
    r = subprocess.run(["docker", "run", "--rm", "--platform", "linux/amd64", "-v", f"{REPO}:/r", "rockylinux:8",
                        "/r/scripts/rasunsteady.sh", "/r/work/engines/7.0.1", f"/r/{rel}", NAME, PLAN, GEOM],
                       capture_output=True, text=True)
    wall = time.time() - t0
    if r.returncode != 0:
        raise SystemExit(f"{folder.name}: {r.stdout}\n{r.stderr}")
    solver = float(r.stdout.strip().split()[-1])
    for link in folder.glob("io.*"):
        link.unlink()
    return {"solver_s": solver, "wall_s": round(wall, 2)}


def fresh(folder: Path) -> Path:
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(PRISTINE, folder, ignore=shutil.ignore_patterns("io.*", "*.log"))
    return folder


def main():
    OUT.mkdir(exist_ok=True)
    if os.environ.get("SKIP_UNBROKEN") and (OUT / "unbroken").exists():
        summary = {"unbroken": "kept", "days": []}
    else:
        summary = {"unbroken": solve(fresh(OUT / "unbroken")), "days": []}

    full_b = (PRISTINE / f"{NAME}.b{PLAN}").read_text(errors="replace")
    full_hdf = PRISTINE / f"{NAME}.p{PLAN}.tmp.hdf"
    t, prev = ORIGIN, None
    k = 0
    while t < END:
        t1 = min(t + timedelta(days=1), END)
        d = fresh(OUT / f"day{k}")
        restart = rst_name(NAME, PLAN, t) if prev else None
        if prev:
            shutil.copy2(prev / restart, d / restart)
        w = Window(start=t, end=t1, origin=ORIGIN, write_restart=t1 < END, restart_file=restart)
        (d / f"{NAME}.b{PLAN}").write_text(patch_b(full_b, w), errors="replace")
        patch_hdf(d / f"{NAME}.p{PLAN}.tmp.hdf", w, source=full_hdf)
        timing = solve(d)
        written = sorted(p.name for p in d.glob("*.rst"))
        summary["days"].append({"window": [str(t), str(t1)], "restart_in": restart, "rst_files": written, **timing})
        print(summary["days"][-1], flush=True)
        prev, t, k = d, t1, k + 1

    (OUT / "summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary["unbroken"]))


if __name__ == "__main__":
    main()
