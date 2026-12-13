"""Start with Windows (v0.2, owner's decisions 2026-12-09): off by default, only from Program Files."""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from phonyscreen import autostart, panel


@pytest.fixture
def program_files(monkeypatch, tmp_path):
    pf = tmp_path / "Program Files"
    (pf / "PhonyScreen").mkdir(parents=True)
    for var in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ProgramFiles", str(pf))
    return pf


def test_only_from_program_files(program_files, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    inside = program_files / "PhonyScreen" / "PhonyScreen.exe"
    downloads = tmp_path / "Downloads" / "PhonyScreen" / "PhonyScreen.exe"
    assert autostart.installed_safely(inside)
    assert not autostart.installed_safely(downloads)
    assert autostart.unavailable_reason(inside) is None
    assert "Program Files" in autostart.unavailable_reason(downloads)
    monkeypatch.setattr(autostart, "app_exe", lambda: None)
    assert "installed app" in autostart.unavailable_reason()


def test_task_xml(program_files):
    exe = program_files / "PhonyScreen" / "PhonyScreen.exe"
    user = "PC" + chr(92) + "User & Co <x>"  # DOMAIN\name, with characters XML must escape
    xml = autostart.task_xml(exe, user)
    root = ET.fromstring(xml)  # well-formed, names escaped
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    assert root.find("t:Triggers/t:LogonTrigger/t:UserId", ns).text == user
    assert root.find("t:Principals/t:Principal/t:RunLevel", ns).text == "HighestAvailable"
    s = root.find("t:Settings", ns)
    assert s.find("t:DisallowStartIfOnBatteries", ns).text == "false"
    assert s.find("t:StopIfGoingOnBatteries", ns).text == "false"
    assert s.find("t:ExecutionTimeLimit", ns).text == "PT0S"  # the default stops it after 72 h
    assert s.find("t:Priority", ns).text == "4"  # the default 7 is below normal
    assert s.find("t:MultipleInstancesPolicy", ns).text == "IgnoreNew"
    assert root.find("t:Actions/t:Exec/t:Command", ns).text == str(exe)


def test_enable_sends_the_xml_on_stdin_never_a_file(program_files, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    exe = program_files / "PhonyScreen" / "PhonyScreen.exe"
    calls = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(autostart, "_run", lambda args, stdin=None, timeout=30.0: calls.append((args, stdin)) or Done())
    assert autostart.enable(exe) is None
    args, stdin = calls[0]
    assert args[0].lower().endswith(r"system32\windowspowershell\v1.0\powershell.exe")  # absolute: no PATH lookup
    assert "Register-ScheduledTask" in args[-1] and "-Xml $x" in args[-1]
    assert stdin.startswith("<Task") and str(exe) in stdin
    assert not any(a.lower().endswith(".xml") for a in args)
    calls.clear()
    downloads = Path("C:/Users/x/Downloads/PhonyScreen/PhonyScreen.exe")
    assert "Program Files" in autostart.enable(downloads)
    assert calls == []  # refused before asking Windows


def test_disable_and_sync(program_files, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    exe = program_files / "PhonyScreen" / "PhonyScreen.exe"
    state = {"cmd": None}
    calls = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(autostart, "registered_command", lambda: state["cmd"])
    monkeypatch.setattr(autostart, "_run", lambda args, stdin=None, timeout=30.0: calls.append(args) or Done())
    assert autostart.disable() is None and calls == []  # no task: nothing to delete
    state["cmd"] = str(exe)
    assert autostart.disable() is None and "/Delete" in calls[-1]
    monkeypatch.setattr(autostart, "app_exe", lambda: exe)
    calls.clear()
    assert autostart.sync() is True and calls == []  # already this copy
    state["cmd"] = r"C:\Program Files\Old\PhonyScreen.exe"
    assert autostart.sync() is True and "Register-ScheduledTask" in calls[-1][-1]  # pointed at this copy
    state["cmd"] = None
    assert autostart.sync() is False


def test_settings_row():
    row = next(r for r in panel.page_rows("General", {"autostart_hint": "x"}) if r.key == "autostart")
    assert row.kind == "toggle" and row.hint == "x"
    from phonyscreen import viewer

    assert viewer.load_settings({})["autostart"] is False  # off by default
