"""HEC's Linux HEC-RAS engines (``RasGeomPreprocess``, ``RasUnsteady``), run on one plan folder.

HEC ships these with HEC-RAS (in the Windows installer "with Linux", and as a separate Linux download for
6.x). They are x86-64 Linux programs. On Linux x86-64 they run directly. Elsewhere (macOS, Linux on ARM)
they run in an x86-64 Linux container through Docker, which on Apple silicon uses Rosetta.

The engine folder is the one holding ``RasUnsteady`` and ``libs/`` (``libs/mkl``, ``libs/rhel_8``).
Following HEC's Linux convention (as ras-commander's ``compute_plan_linux`` does), the plan's text files
get LF line endings and ``io.*`` links, and results are written into ``<project>.p##.tmp.hdf``.
"""

from __future__ import annotations

import os
import platform
import shlex
import shutil
import subprocess
import time
from pathlib import Path

DEFAULT_IMAGE = "rockylinux:8"

_SCRIPT = r"""
set -euo pipefail
cd "$RUN"
for f in "$NAME.b$PLAN" "$NAME.x$GEOM"; do sed -i 's/\r$//' "$f"; done
ln -sfn "$NAME.b$PLAN" io.b; ln -sfn "$NAME.x$GEOM" io.X; ln -sfn "$NAME.x$GEOM" io.x
for f in "$NAME".*; do s=${f#"$NAME".}; [ -e "io.$s" ] || ln -sfn "$f" "io.$s"; done
rm -f io.tmp.hdf
export LD_LIBRARY_PATH="$ENG/libs:$ENG/libs/mkl:$ENG/libs/rhel_8"
export OMP_NUM_THREADS=$THREADS MKL_NUM_THREADS=$THREADS
"$ENG/$PROG" "$NAME.p$PLAN.tmp.hdf" "x$GEOM" > "$LOG" 2>&1 || rc=$?
rm -f io.*
exit ${rc:-0}
"""


class EngineError(RuntimeError):
    pass


class Engine:
    """HEC's Linux engine, run natively or in a container.

    ``runner``: ``"native"`` (Linux x86-64), ``"docker"`` (any Docker host), or ``"auto"`` (native on Linux
    x86-64, Docker elsewhere).
    """

    def __init__(self, path: str | os.PathLike, runner: str = "auto", image: str = DEFAULT_IMAGE,
                 threads: int = 1):
        self.path = Path(path).expanduser().resolve()
        if not (self.path / "RasUnsteady").is_file():
            raise FileNotFoundError(f"no RasUnsteady in {self.path}: give the folder of HEC's Linux engine")
        native_ok = platform.system() == "Linux" and platform.machine() in ("x86_64", "AMD64")
        if runner == "auto":
            runner = "native" if native_ok else "docker"
        if runner not in ("native", "docker"):
            raise ValueError(f"runner must be native, docker or auto, not {runner!r}")
        if runner == "native" and not native_ok:
            raise EngineError("HEC's Linux engine runs natively only on Linux x86-64; use runner = \"docker\"")
        if runner == "docker" and shutil.which("docker") is None:
            raise EngineError("runner \"docker\" needs Docker on the PATH")
        self.runner, self.image, self.threads = runner, image, int(threads)

    def run(self, folder: Path, name: str, plan: str, geom: str, program: str = "RasUnsteady") -> float:
        """Run ``program`` on the plan in ``folder``; returns wall seconds. Raises EngineError on failure."""
        folder = Path(folder).resolve()
        log = f"{'compute' if program == 'RasUnsteady' else 'geompre'}_{plan}.log"
        env = {"NAME": name, "PLAN": plan, "GEOM": geom, "PROG": program, "LOG": log,
               "THREADS": str(self.threads)}
        if self.runner == "native":
            cmd = ["bash", "-c", _SCRIPT]
            env = dict(os.environ, RUN=str(folder), ENG=str(self.path), **env)
        else:
            cmd = ["docker", "run", "--rm", "--platform", "linux/amd64",
                   "-v", f"{self.path}:/eng:ro", "-v", f"{folder}:/run"]
            for k, v in dict(RUN="/run", ENG="/eng", **env).items():
                cmd += ["-e", f"{k}={v}"]
            cmd += [self.image, "bash", "-c", _SCRIPT]
            env = None
        t0 = time.time()
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        dt = time.time() - t0
        if r.returncode != 0:
            tail = ""
            if (folder / log).exists():
                tail = "\n".join((folder / log).read_text(errors="replace").splitlines()[-25:])
            raise EngineError(f"{program} failed (exit {r.returncode}) in {folder}:\n{r.stderr.strip()}\n{tail}")
        return dt

    def __repr__(self) -> str:
        return f"Engine({shlex.quote(str(self.path))}, runner={self.runner!r})"
