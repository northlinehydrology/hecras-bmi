"""Make RasUnsteady's inputs (.p##.tmp.hdf, .b##, .x##) for one plan, once, with ras-commander's
Wine precompute image (HEC-RAS 7.0.1, digest-pinned in ras-commander 0.126.0's catalog).

usage: uv run python scripts/preprocess.py <project.prj> <plan number>
"""
import json
import shutil
import sys
import time
from pathlib import Path

from ras_commander.RasDocker import RasDocker

prj, plan = Path(sys.argv[1]).resolve(), sys.argv[2]
t0 = time.time()
res = RasDocker.preprocess_plan(prj, plan, version="7.0.1", timeout=1800, num_cores=2)
print(json.dumps({"success": res.success, "error": res.error, "returncode": res.returncode,
                  "seconds": round(time.time() - t0, 1), "receipt": str(res.receipt_path)}, indent=2))
print("--- stdout tail\n" + res.stdout[-3000:])
print("--- stderr tail\n" + res.stderr[-3000:])
