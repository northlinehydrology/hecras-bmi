"""HEC-RAS's Windows programs (``Ras.exe``, ``RasWaterQuality.exe``), run natively on Windows or in a Parallels VM.

From a macOS host, ``prlctl exec <vm> --current-user`` runs a batch file in the guest as the signed-in user. The run
folder must be under ``share_host`` (by default the home folder), which the guest sees as ``share_guest``
(``\\\\psf\\Home``). The guest copies the folder to its own disk, runs there, copies everything back and removes its
copy. Each folder gets its own guest folder and batch file, named for the host path, so runs of different folders
can share the VM.

Found on a shared Parallels VM (``docs/water-quality.md``, ``docs/staging.md``):

- ``prlctl exec`` fails at random before the guest command starts ("PrlJob_..."), more often under load: 66 of 80
  calls on a busy Mac (Dec 26, 2026), each within 0.4 s. Those starts are tried again, up to ``retries`` times. With
  the VM off the error is a PrlJob one too (``PRL_ERR_IO_STOPPED``); that and any other failure to start is tried 10
  times, then reported.
- It also drops partway through a run, leaving the guest's copy behind. The batch file's last line says that it
  finished and with what exit code, so a run without that line was cut off: it is run again from its beginning, on a
  fresh copy, up to ``reruns`` times. A run cut off while its files were coming back is not run again, because the
  folder it would start from may be half written. A program's own failure is never run again.
- PowerShell started this way can hang and wedge the exec channel, so the guest runs ``cmd.exe`` batch files.
- A program that outlives a timeout is stopped by its process id, found from its command line (which holds this
  run's own guest folder), never by its name: other runs may be using the same VM.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import time
from pathlib import Path, PurePosixPath, PureWindowsPath


DONE = "hecras-bmi-exit="              # the batch file's last line, with the program's exit code
COPYING = "hecras-bmi-copying-back"    # printed before the results are copied to the host
OTHER_TRIES = 10                       # tries for a start that fails in a way not known to be random


class GuestError(RuntimeError):
    pass


class GuestTimeout(GuestError):
    pass


class WindowsHost:
    """Where HEC-RAS's Windows programs run: ``"native"`` (on Windows), ``"parallels"`` (a VM from macOS), or
    ``"auto"`` (native on Windows, Parallels elsewhere)."""

    def __init__(self, runner: str = "auto", vm: str = "Windows 11", share_host: str | os.PathLike | None = None,
                 share_guest: str = r"\\psf\Home", guest_dir: str = r"C:\hecras-bmi", retries: int = 200,
                 reruns: int = 3):
        if runner == "auto":
            runner = "native" if os.name == "nt" else "parallels"
        if runner not in ("native", "parallels"):
            raise ValueError(f"runner must be native, parallels or auto, not {runner!r}")
        if runner == "parallels" and shutil.which("prlctl") is None:
            raise GuestError("runner \"parallels\" needs prlctl (Parallels Desktop) on the PATH")
        self.runner, self.vm = runner, vm
        self.share_host = Path(share_host or Path.home()).resolve()
        self.share_guest, self.guest_dir, self.retries, self.reruns = share_guest, guest_dir, retries, reruns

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
            lines += [f'if exist "{work}" rmdir /s /q "{work}"',
                      f'if exist "{work}" echo still in use: "{work}"', f'if exist "{work}" exit /b 1',
                      f'mkdir "{work}"', f'xcopy /e /i /q /y "{src}" "{work}" > nul']
        lines += [f'set "WORK={work}"', f'cd /d "{work}"', *commands, "set RC=%ERRORLEVEL%"]
        if self.runner == "parallels":
            lines += [f"echo {COPYING}", f'xcopy /e /i /q /y "{work}" "{src}" > nul', 'cd /d "%TEMP%"',
                      f'rmdir /s /q "{work}"', f"echo {DONE}%RC%"]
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
        t0, starts, others, cut = time.time(), 0, 0, 0
        while True:
            left = None if timeout is None else max(timeout - (time.time() - t0), 1)
            try:
                r = self._exec(cmd, left)
            except subprocess.TimeoutExpired:
                stopped = self.stop(work, image) if image else []
                raise GuestTimeout(
                    f"stopped after {timeout:g} s; "
                    + (f"{image} process(es) {', '.join(stopped)} in {work} stopped" if stopped else
                       f"check the VM for a program still running in {work} (tasklist /v) and stop it by its "
                       "process id (taskkill /pid)")) from None
            out, err = (r.stdout or "").replace("\r", ""), (r.stderr or "").strip()
            done = re.search(rf"{DONE}(-?\d+)\s*$", out)
            if done:
                return re.sub(rf"{COPYING}\n", "", out[:done.start()]), int(done.group(1))
            if out.strip():   # it started, and was cut off
                cut += 1
                copying = COPYING in out
                if copying or cut > self.reruns:
                    why = ("while its files were being copied back, so the folder may be half written" if copying
                           else f"{cut} times")
                    said = f"The connection to {self.vm} dropped partway through the run, {why}. {err}"
                    return f"{out.rstrip()}\n{said}", r.returncode or 1
                time.sleep(10)
                continue
            random = "PrlJob" in err and "PRL_ERR_IO_STOPPED" not in err
            starts, others = starts + random, others + (not random)
            if starts >= self.retries or others >= min(OTHER_TRIES, self.retries):
                return f"prlctl exec couldn't start the run in {self.vm} in {starts + others} tries (is the VM on, " \
                       f"with a user signed in?). {err}", r.returncode or 1
            time.sleep(0.5 if random else 2)

    def _exec(self, cmd: str, timeout: float | None) -> subprocess.CompletedProcess:
        return subprocess.run(["prlctl", "exec", self.vm, "--current-user", "cmd.exe", "/c", cmd],
                              capture_output=True, text=True, timeout=timeout)

    def _ask(self, cmd: str) -> str:
        """A short guest command's output, its random failures to start tried again."""
        for _ in range(self.retries):
            r = self._exec(cmd, 120)
            if r.returncode == 0 or "PrlJob" not in (r.stderr or "") or "PRL_ERR_IO_STOPPED" in r.stderr:
                break
            time.sleep(0.5)
        return (r.stdout or "").replace("\r", "")

    def stop(self, work: str, image: str) -> list[str]:
        """Stop the guest's ``image`` processes whose command line holds ``work``, and their children, by process id;
        returns the ids.

        Windows 11 25H2 has no ``wmic``; PowerShell's CIM query lists them (with its input closed, so that it can't
        wait on the exec channel)."""
        q = (f"powershell -NoProfile -NonInteractive -Command \"Get-CimInstance Win32_Process -Filter "
             f"\\\"Name='{image}'\\\" | ForEach-Object {{ 'ProcessId=' + $_.ProcessId + ' ' + $_.CommandLine }}\""
             " < NUL")
        pids = []
        for line in self._ask(q).splitlines():
            if line.startswith("ProcessId=") and work.lower() in line.lower():
                pids.append(line[len("ProcessId="):].split(" ", 1)[0])
        for pid in pids:
            self._ask(f"taskkill /pid {pid} /t /f")
        return pids
