"""No test run beside a running PhonyScreen (tests/running.py): installed, from source, or started as administrator."""

import sys

import pytest

from tests import conftest, running

windows = pytest.mark.skipif(sys.platform != "win32", reason="Windows processes")
ME = 100


@pytest.fixture
def pc(monkeypatch):
    """A made-up PC with nothing of PhonyScreen on it: change what a test needs."""

    class Pc:
        lock, window = running.NOT_FOUND, 0
        procs: list = [(ME, 1, "python.exe"), (7, 1, "explorer.exe")]
        lines: dict = {}
        sessions: dict = {}

    pc = Pc()
    monkeypatch.setattr(running.sys, "platform", "win32")
    monkeypatch.setattr(running.os, "getpid", lambda: ME)
    monkeypatch.setattr(running, "lock_error", lambda: pc.lock)
    monkeypatch.setattr(running, "window_of", lambda: pc.window)
    monkeypatch.setattr(running, "processes", lambda: pc.procs)
    monkeypatch.setattr(running, "command_line", lambda pid: pc.lines.get(pid))
    monkeypatch.setattr(running, "started", lambda pid: f"started 10:{pid:02d}")
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(running, "session_of", lambda pid: pc.sessions.get(pid, 1))
    return pc


def test_nothing_running(pc):
    pc.procs = pc.procs + [(20, 7, "python.exe"), (21, 7, "pythonw.exe")]
    pc.lines = {20: "python.exe -m http.server", 21: r"pythonw.exe C:\tools\backup.py"}
    assert running.running() == []


@pytest.mark.parametrize("lock, words", [(0, "PhonyScreen is held"), (running.ACCESS_DENIED, "access denied"), (87, "may be held")])
def test_its_lock(pc, lock, words):
    pc.lock = lock
    assert words in running.running()[0]


def test_its_window_also_hidden_in_the_tray(pc):
    pc.procs, pc.lines, pc.window = pc.procs + [(60, 7, "python.exe")], {60: "python.exe"}, 60
    assert running.running() == ["python.exe, process 60, started 10:60: has PhonyScreen's window (it may be hidden in the tray)"]


def test_the_installed_app_but_not_its_tunnel_service(pc):
    pc.procs = pc.procs + [(30, 7, "PhonyScreen.exe"), (31, 2, "PhonyScreen.exe")]
    pc.sessions = {31: 0}
    assert running.running() == ["PhonyScreen.exe, process 30, started 10:30: PhonyScreen, installed or from the zip"]


@pytest.mark.parametrize("line", [r'"C:\x\.venv\Scripts\python.exe" "C:\x\phonyscreen.py"', "python phonyscreen.py -v",
                                  "python phonyscreen.py setup", "python -m phonyscreen.viewer --userspace"])
def test_a_build_from_source(pc, line):
    pc.procs, pc.lines = pc.procs + [(40, 7, "python.exe")], {40: line}
    assert running.running() == ["python.exe, process 40, started 10:40: PhonyScreen from source"]


def test_a_python_that_cant_be_read_counts_as_running(pc):
    """2026-12-23: PhonyScreen from source, started as administrator, was missed, and tests ran beside it."""
    pc.procs = pc.procs + [(50, 7, "python.exe")]
    (found,) = running.running()
    assert found.startswith("python.exe, process 50, started 10:50: can't be read")


def test_on_github_another_program_doesnt_stop_the_tests(pc, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    pc.procs = pc.procs + [(50, 7, "python.exe")]
    assert running.running() == []
    pc.procs, pc.lines = pc.procs + [(40, 7, "python.exe")], {40: "python phonyscreen.py"}  # a real one still does
    assert len(running.running()) == 1


def test_the_test_run_itself_doesnt_count(pc):
    pc.procs = [(5, 1, "python.exe"), (ME, 5, "python.exe"), (101, ME, "python.exe"), (102, 101, "python.exe")]
    assert running.running() == []


def test_a_run_refuses_to_start(monkeypatch):
    monkeypatch.setattr(running, "running", lambda: ["PhonyScreen.exe, process 30"])
    with pytest.raises(pytest.exit.Exception, match="(?s)No tests run beside.*process 30") as e:
        conftest.pytest_sessionstart(None)
    assert e.value.returncode == 3
    monkeypatch.setattr(running, "running", lambda: [])
    conftest.pytest_sessionstart(None)


@windows
def test_a_system_process_is_in_session_0_without_administrator_rights():
    """2026-12-24: Windows didn't say it for the Tunnel service, which then counted as a running PhonyScreen."""
    pids = [pid for pid, _up, exe in running.processes() if exe.lower() in ("services.exe", "lsass.exe")]
    assert pids and {running.session_of(pid) for pid in pids} == {0}
    assert running.session_of(0xFFFFFFF0) is None  # (no such process)


def test_a_phonyscreen_windows_says_nothing_about_counts(pc):
    pc.procs, pc.sessions = pc.procs + [(30, 7, "PhonyScreen.exe")], {30: None}
    assert running.running()


@windows
def test_the_real_questions_get_answers():
    import os

    procs = running.processes()
    assert os.getpid() in [pid for pid, _up, _exe in procs]
    assert "py" in running.command_line(os.getpid()).lower()
    assert running.started(os.getpid()).startswith("started 20")
    assert running.command_line(4) is None  # Windows' own System process: can't be read, as one of an administrator
    assert isinstance(running.lock_error(), int) and isinstance(running.window_of(), int)
