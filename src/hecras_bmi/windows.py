"""HEC-RAS's Windows programs (``Ras.exe``, ``RasWaterQuality.exe``), run natively on Windows or in a Parallels VM.

From a macOS host, ``prlctl exec <vm> --current-user`` runs a batch file in the guest as the signed-in user. The run
folder must be under ``share_host`` (by default the home folder), which the guest sees as ``share_guest``
(``\\\\psf\\Home``). The guest copies the folder to its own disk, runs there, copies everything back and removes its
copy. Each folder gets its own guest folder and batch file, named for the host path, so runs of different folders
can share the VM.

Found on a shared Parallels VM (``docs/water-quality.md``, ``docs/staging.md``):

- ``prlctl exec`` fails at random before the guest command starts ("PrlJob_..."), more often under load; those
  starts are retried.
- PowerShell started this way can hang and wedge the exec channel, so the guest runs ``cmd.exe`` batch files.
- A program that outlives a timeout is stopped by its process id, found from its command line (which holds this
  run's own guest folder), never by its name: other runs may be using the same VM.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import time
from pathlib import Path, PurePosixPath, PureWindowsPath


class GuestError(RuntimeError):
    pass


class GuestTimeout(GuestError):
    pass


class WindowsHost:
    """Where HEC-RAS's Windows programs run: ``"native"`` (on Windows), ``"parallels"`` (a VM from macOS), or
    ``"auto"`` (native on Windows, Parallels elsewhere)."""

    def __init__(self, runner: str = "auto", vm: str = "Windows 11", share_host: str | os.PathLike | None = None,
                 share_guest: str = r"\\psf\Home", guest_dir: str = r"C:\hecras-bmi", retries: int = 10):
        if runner == "auto":
            runner = "native" if os.name == "nt" else "parallels"
        if runner not in ("native", "parallels"):
            raise ValueError(f"runner must be native, parallels or auto, not {runner!r}")
        if runner == "parallels" and shutil.which("prlctl") is None:
            raise GuestError("runner \"parallels\" needs prlctl (Parallels Desktop) on the PATH")
        self.runner, self.vm = runner, vm
        self.share_host = Path(share_host or Path.home()).resolve()
        self.share_guest, self.guest_dir, self.retries = share_guest, guest_dir, retries

    def guest(self, p: str | os.PathLike) -> str:
        """The guest's path for a host path under ``share_host``."""
        try:
            rel = Path(p).resolve().relative_to(self.share_host)
        except ValueError:
            raise GuestError(f"{p} is not under {self.share_host}, the folder the VM shares as {self.share_guest}: "
                             "run from a folder under it") from None
        return str(PureWindowsPath(self.share_guest, *PurePosixPath(rel.as_posix()).parts))

    def work_dir(self, folder: str | os.PathLike) -> str:
        """The guest's own folder for a host folder: ``<guest_dir>\\<name>-<hash of the host path>``."""
        folder = Path(folder).resolve()
        if self.runner == "native":
            return str(folder)
        tag = hashlib.sha1(str(folder).encode()).hexdigest()[:8]
        return f"{self.guest_dir}\\{folder.name}-{tag}"

    def run(self, folder: str | os.PathLike, commands: list[str], timeout: float | None = None,
            image: str | None = None) -> tuple[str, int]:
        """Run batch ``commands`` on a copy of ``folder`` (in place, natively); returns (output, exit code).

        The commands run in the work folder, which they can name as ``%WORK%``; the exit code is the last command's.
        After ``timeout`` seconds the run is stopped (``image``, the program's file name, is what is looked for in
        the guest) and GuestTimeout raised. A folder's files come back whether its commands succeeded or not.
        """
        folder = Path(folder).resolve()
        work = self.work_dir(folder)
        lines = ["@echo off"]
        if self.runner == "parallels":
            src = self.guest(folder)
            lines += [f'if exist "{work}" rmdir /s /q "{work}"', f'mkdir "{work}"',
                      f'xcopy /e /i /q /y "{src}" "{work}" > nul']
        lines += [f'set "WORK={work}"', f'cd /d "{work}"', *commands, "set RC=%ERRORLEVEL%"]
        if self.runner == "parallels":
            lines += [f'xcopy /e /i /q /y "{work}" "{src}" > nul', 'cd /d "%TEMP%"', f'rmdir /s /q "{work}"']
        lines += ["exit /b %RC%", ""]
        bat_name = f"_run_{PureWindowsPath(work).name}.bat"
        bat = folder / bat_name
        bat.write_bytes("\r\n".join(lines).encode())
        try:
            if self.runner == "native":
                return self._native(folder, bat, timeout)
            return self._parallels(bat_name, src, work, timeout, image)
        finally:
            bat.unlink(missing_ok=True)

    def _native(self, folder: Path, bat: Path, timeout: float | None) -> tuple[str, int]:
        p = subprocess.Popen(["cmd.exe", "/c", str(bat)], cwd=folder, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
        try:
            out, _ = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/pid", str(p.pid), "/t", "/f"], capture_output=True)
            p.communicate()
            raise GuestTimeout(f"stopped after {timeout:g} s (process {p.pid} and its children)") from None
        return (out or "").replace("\r", ""), p.returncode

    def _parallels(self, bat_name: str, src: str, work: str, timeout: float | None,
                   image: str | None) -> tuple[str, int]:
        guest_bat = f"{self.guest_dir}\\{bat_name}"
        cmd = f'mkdir {self.guest_dir} 2>nul & type "{src}\\{bat_name}" > "{guest_bat}" & "{guest_bat}"'
        out, code, t0 = "", -1, time.time()
        for _ in range(self.retries):
            t = time.time()
            left = None if timeout is None else max(timeout - (t - t0), 1)
            try:
                r = subprocess.run(["prlctl", "exec", self.vm, "--current-user", "cmd.exe", "/c", cmd],
                                   capture_output=True, text=True, timeout=left)
            except subprocess.TimeoutExpired:
                stopped = self.stop(work, image) if image else []
                raise GuestTimeout(
                    f"stopped after {timeout:g} s; "
                    + (f"{image} process(es) {', '.join(stopped)} in {work} stopped" if stopped else
                       f"check the VM for a program still running in {work} (tasklist /v) and stop it by its "
                       "process id (taskkill /pid)")) from None
            out, code = (r.stdout or "").replace("\r", ""), r.returncode
            # prlctl fails at random before the guest command starts ("PrlJob_..."); retry those
            if code == 0 or (time.time() - t > 3 and "PrlJob" not in (r.stderr or "")):
                break
            time.sleep(2)
        return out, code

    def stop(self, work: str, image: str) -> list[str]:
        """Stop the guest's ``image`` processes whose command line holds ``work``, and their children, by process id;
        returns the ids.

        Windows 11 25H2 has no ``wmic``; PowerShell's CIM query lists them (with its input closed, so that it can't
        wait on the exec channel)."""
        q = (f"powershell -NoProfile -NonInteractive -Command \"Get-CimInstance Win32_Process -Filter "
             f"\\\"Name='{image}'\\\" | ForEach-Object {{ 'ProcessId=' + $_.ProcessId + ' ' + $_.CommandLine }}\""
             " < NUL")
        r = subprocess.run(["prlctl", "exec", self.vm, "--current-user", "cmd.exe", "/c", q],
                           capture_output=True, text=True, timeout=120)
        pids = []
        for line in (r.stdout or "").replace("\r", "").splitlines():
            if line.startswith("ProcessId=") and work.lower() in line.lower():
                pids.append(line[len("ProcessId="):].split(" ", 1)[0])
        for pid in pids:
            subprocess.run(["prlctl", "exec", self.vm, "--current-user", "cmd.exe", "/c", f"taskkill /pid {pid} /t /f"],
                           capture_output=True, text=True, timeout=120)
        return pids
