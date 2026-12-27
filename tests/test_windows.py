"""The runner for HEC-RAS's Windows programs (Ras.exe, RasWaterQuality.exe), with a stand-in for prlctl."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from hecras_bmi.windows import GuestError, GuestTimeout, WindowsHost


OK = "hecras-bmi-copying-back\r\nhecras-bmi-exit=0\r\n"
PRLJOB = (255, "", "PrlJob_Wait: Invalid argument. An invalid argument was passed.")   # as Parallels 27.1 says it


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
        r = replies.pop(0) if replies else (0, OK, "")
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
    replies += [(1, "", "PrlJob_GetRetCode: failed"), (0, "ok\r\n" + OK, "")]   # a failed start is retried
    out, code = h.run(tmp_path / "run", ['"prog.exe" "%WORK%\\in.hdf"'])
    assert (out, code) == ("ok\n", 0) and len(calls) == 2
    cmd, _, bat = calls[1]
    assert cmd[:5] == ["prlctl", "exec", "Windows 11", "--current-user", "cmd.exe"]
    work = h.work_dir(tmp_path / "run")
    lines = bat.split("\r\n")[:-1]   # the file ends with CRLF
    assert f'xcopy /e /i /q /y "\\\\psf\\Home\\run" "{work}" > nul' in lines
    i = lines.index('"prog.exe" "%WORK%\\in.hdf"')
    assert lines[i - 2:i] == [f'set "WORK={work}"', f'cd /d "{work}"'] and lines[i + 1] == "set RC=%ERRORLEVEL%"
    assert lines[-6:] == ["echo hecras-bmi-copying-back", f'xcopy /e /i /q /y "{work}" "\\\\psf\\Home\\run" > nul',
                          'cd /d "%TEMP%"', f'rmdir /s /q "{work}"', "echo hecras-bmi-exit=%RC%", "exit /b %RC%"]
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


@pytest.fixture
def host(tmp_path, prl):
    calls, replies, folders = prl
    folders.append(tmp_path / "run")
    (tmp_path / "run").mkdir()
    return WindowsHost("parallels", share_host=tmp_path), tmp_path / "run", calls, replies


def test_host_outlasts_a_busy_macs_failed_starts(host):
    h, run, calls, replies = host
    replies += [PRLJOB] * 60 + [(0, "ok\r\n" + OK, "")]
    assert h.run(run, ["prog.exe"]) == ("ok\n", 0) and len(calls) == 61


def test_host_runs_a_cut_off_run_again(host):
    h, run, calls, replies = host
    replies += [(255, "Progress= 0.4\r\n", ""), PRLJOB, (0, "Progress= 1.0\r\n" + OK, "")]
    assert h.run(run, ["prog.exe"]) == ("Progress= 1.0\n", 0) and len(calls) == 3
    calls.clear()
    replies += [(255, "Progress= 0.4\r\n", "")] * 9
    out, code = h.run(run, ["prog.exe"])
    assert code == 255 and "Progress= 0.4" in out and "dropped partway through the run, 4 times" in out
    assert len(calls) == 4


def test_host_leaves_a_run_cut_off_while_copying_back(host):
    h, run, calls, replies = host
    replies += [(255, "Progress= 1.0\r\nhecras-bmi-copying-back\r\n", "")]
    out, code = h.run(run, ["prog.exe"])
    assert code == 255 and "may be half written" in out and len(calls) == 1


def test_host_takes_the_programs_own_exit_code(host):
    """A program's failure is never run again, and a finished run counts even when prlctl loses its exit code."""
    h, run, calls, replies = host
    replies += [(3, "bad input\r\nhecras-bmi-copying-back\r\nhecras-bmi-exit=3\r\n", "")]
    assert h.run(run, ["prog.exe"]) == ("bad input\n", 3) and len(calls) == 1
    replies += [(255, "ok\r\n" + OK, "PrlJob_GetRetCode: Invalid argument.")]
    assert h.run(run, ["prog.exe"]) == ("ok\n", 0) and len(calls) == 2


def test_host_says_soon_that_the_vm_is_off(host):
    h, run, calls, replies = host
    replies += [(255, "", "PrlVm_TerminalConnect: PrlJob_Wait: PRL_ERR_IO_STOPPED")] * 300
    out, code = h.run(run, ["prog.exe"])
    assert code == 255 and "is the VM on" in out and "PRL_ERR_IO_STOPPED" in out and len(calls) == 10


def test_host_stop_outlasts_failed_starts(host):
    h, run, calls, replies = host
    work = h.work_dir(run)
    replies += [PRLJOB] * 12 + [(0, f"ProcessId=7 Ras.exe {work}\r\n", "")] + [PRLJOB] * 12 + [(0, "", "")]
    assert h.stop(work, "Ras.exe") == ["7"] and calls[-1][0][-1] == "taskkill /pid 7 /t /f" and len(calls) == 26


def test_host_runner_is_checked():
    with pytest.raises(ValueError, match="runner"):
        WindowsHost("wine")
