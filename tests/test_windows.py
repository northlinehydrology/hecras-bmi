"""The runner for HEC-RAS's Windows programs (Ras.exe, RasWaterQuality.exe), with a stand-in for prlctl."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from hecras_bmi.windows import GuestError, GuestTimeout, WindowsHost


@pytest.fixture
def prl(monkeypatch):
    """prlctl replaced: records each call and the batch file the guest would run."""
    import hecras_bmi.windows as W
    monkeypatch.setattr(W.shutil, "which", lambda name: "/usr/local/bin/prlctl")
    calls, replies = [], []

    def fake_run(cmd, **kw):
        bat = None
        if "type" in cmd[-1]:
            name = cmd[-1].split("\\")[-1].rstrip('"')
            bat = next(Path(p) for p in fake_run.folders if (Path(p) / name).exists()) / name
            bat = bat.read_bytes().decode()
        calls.append((cmd, kw, bat))
        r = replies.pop(0) if replies else (0, "done", "")
        if isinstance(r, Exception):
            raise r
        return subprocess.CompletedProcess(cmd, r[0], r[1], r[2])

    fake_run.folders = []
    monkeypatch.setattr(W.subprocess, "run", fake_run)
    monkeypatch.setattr(W.time, "sleep", lambda s: None)
    return calls, replies, fake_run.folders


def test_host_maps_paths_into_the_share(tmp_path, prl):
    h = WindowsHost("parallels", share_host=tmp_path)
    assert h.guest(tmp_path / "a" / "b c") == r"\\psf\Home\a\b c"
    with pytest.raises(GuestError, match="not under"):
        h.guest(Path("/elsewhere"))
    w1, w2 = h.work_dir(tmp_path / "x" / "wq"), h.work_dir(tmp_path / "y" / "wq")
    assert w1.startswith(r"C:\hecras-bmi\wq-") and w1 != w2   # two runs' folders never share a guest folder


def test_host_runs_a_batch_on_a_guest_copy(tmp_path, prl):
    calls, replies, folders = prl
    folders.append(tmp_path / "run")
    (tmp_path / "run").mkdir()
    h = WindowsHost("parallels", share_host=tmp_path)
    replies += [(1, "", "PrlJob_GetRetCode: failed"), (0, "ok\r\n", "")]   # a failed start is retried
    out, code = h.run(tmp_path / "run", ['"prog.exe" "%WORK%\\in.hdf"'])
    assert (out, code) == ("ok\n", 0) and len(calls) == 2
    cmd, _, bat = calls[1]
    assert cmd[:5] == ["prlctl", "exec", "Windows 11", "--current-user", "cmd.exe"]
    work = h.work_dir(tmp_path / "run")
    lines = bat.split("\r\n")[:-1]   # the file ends with CRLF
    assert f'xcopy /e /i /q /y "\\\\psf\\Home\\run" "{work}" > nul' in lines
    i = lines.index('"prog.exe" "%WORK%\\in.hdf"')
    assert lines[i - 2:i] == [f'set "WORK={work}"', f'cd /d "{work}"'] and lines[i + 1] == "set RC=%ERRORLEVEL%"
    assert lines[-4:] == [f'xcopy /e /i /q /y "{work}" "\\\\psf\\Home\\run" > nul', 'cd /d "%TEMP%"',
                          f'rmdir /s /q "{work}"', "exit /b %RC%"]
    assert not list((tmp_path / "run").glob("*.bat"))


def test_host_stops_its_own_program_on_timeout(tmp_path, prl):
    calls, replies, folders = prl
    folders.append(tmp_path / "run")
    (tmp_path / "run").mkdir()
    h = WindowsHost("parallels", share_host=tmp_path)
    work = h.work_dir(tmp_path / "run")
    listing = (f"ProcessId=4242 \"C:\\HEC\\Ras.exe\" -c \"{work}\\a.prj\" \"{work}\\a.p01\"\r\n"
               "ProcessId=99 \"C:\\HEC\\Ras.exe\" -c \"C:\\someone-else\\b.prj\"\r\n")
    replies += [subprocess.TimeoutExpired("prlctl", 5), (0, listing, ""), (0, "", "")]
    with pytest.raises(GuestTimeout, match="Ras.exe process\\(es\\) 4242 "):
        h.run(tmp_path / "run", ["Ras.exe -c a b"], timeout=5, image="Ras.exe")
    assert "Name='Ras.exe'" in calls[1][0][-1] and calls[2][0][-1] == "taskkill /pid 4242 /t /f" and len(calls) == 3


def test_host_runner_is_checked():
    with pytest.raises(ValueError, match="runner"):
        WindowsHost("wine")
