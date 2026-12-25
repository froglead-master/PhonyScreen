"""Start PhonyScreen when the user logs in to Windows (Settings > General; off by default).

The tunnel needs admin rights, so a plain Startup shortcut would show Windows' admin prompt at every
login. Instead a scheduled task runs PhonyScreen at logon with the highest rights, no prompt. That means
Windows runs whatever file is at that path with admin rights, so it is only allowed when PhonyScreen is
installed where only admins can change files: under Program Files (owner's decision, 2026-12-09). From
Downloads or any other folder of the user's, malware could swap the exe and get admin rights silently.

The task's XML goes to PowerShell's Register-ScheduledTask on stdin: never through a file (the app runs
as admin; a temp file could be swapped between writing and reading). Windows' task defaults are wrong for
this, so the XML says: no stop on battery, no time limit (the default kills it after 72 h), normal
priority (the default 7 is below normal), and only one copy.

v0.4: the installed copy's window runs without admin rights (the PhonyScreen Tunnel service makes the
connection), so for it this is a plain entry in the user's Run key (``RUN_KEY``): no task, no admin rights.
The setup removes the old task; ``sync(previous=True)`` then writes the Run entry, so the choice carries over.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional
from xml.sax.saxutils import escape

from phonyscreen.secondstart import LOGIN

logger = logging.getLogger("phonyscreen.autostart")

TASK = "PhonyScreen"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "PhonyScreen"


def use_run_entry() -> bool:
    """The window runs without admin rights (tunnel service): a Run entry, not a task."""
    try:
        from phonyscreen import launcher

        return bool(launcher.USE_SERVICE)
    except Exception:  # noqa: BLE001
        return False


def run_command(exe: Path) -> str:
    return f'"{exe}" {LOGIN}'  # a PhonyScreen that's open already is left alone (0.9.2: Windows may be minutes late)


def _run_entry() -> Optional[str]:
    """The Run entry as it is, or None when there is none."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            value, _kind = winreg.QueryValueEx(k, RUN_VALUE)
    except OSError:
        return None
    return str(value).strip()


def registered_run() -> Optional[str]:
    """The exe the Run entry starts, or None when there is none."""
    entry = _run_entry()
    if entry is None:
        return None
    return entry[1:].split('"', 1)[0] if entry.startswith('"') else entry


def _set_run(exe: Optional[Path]) -> Optional[str]:
    import winreg

    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            if exe is None:
                try:
                    winreg.DeleteValue(k, RUN_VALUE)
                except FileNotFoundError:
                    pass
            else:
                winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, run_command(exe))
    except OSError as e:
        logger.warning("start with Windows: couldn't change the Run entry: %s", e)
        return f"Windows didn't accept it: {e}"
    logger.info("start with Windows: %s (Run entry)", f"on ({exe})" if exe else "off")
    return None


NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW


def _system32(name: str) -> str:
    root = os.environ.get("SystemRoot") or r"C:\Windows"
    return str(Path(root) / "System32" / name)


def powershell() -> str:
    return str(Path(_system32("WindowsPowerShell")) / "v1.0" / "powershell.exe")


def program_files_dirs() -> list[Path]:
    out = []
    for var in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        v = os.environ.get(var)
        if v:
            out.append(Path(v))
    return out


def installed_safely(exe: Path) -> bool:
    """Under Program Files: only admins can change the files there."""
    try:
        p = exe.resolve()
    except OSError:
        return False
    for root in program_files_dirs():
        try:
            p.relative_to(root.resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def app_exe() -> Optional[Path]:
    """The installed PhonyScreen.exe; None for a development run (python phonyscreen.py)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable)
    return None


def unavailable_reason(exe: Optional[Path] = None) -> Optional[str]:
    """Why the switch can't be turned on here, or None."""
    exe = exe if exe is not None else app_exe()
    if sys.platform != "win32":
        return "Only on Windows."
    if exe is None:
        return "Only in the installed app (not when started with Python)."
    if not installed_safely(exe):
        return ("PhonyScreen needs to be in Program Files for this: only admins can change files there, so "
                "nothing else can swap it before it starts with admin rights. Move the PhonyScreen folder there first.")
    return None


def task_xml(exe: Path, user: str) -> str:
    """The scheduled task: at this user's logon, highest rights, the right settings (see the module doc)."""
    e = escape
    return f"""<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Starts PhonyScreen when you log in (PhonyScreen: Settings, Window).</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>{e(user)}</UserId><Delay>PT5S</Delay></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{e(user)}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings><StopOnIdleEnd>false</StopOnIdleEnd><RestartOnIdle>false</RestartOnIdle></IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>4</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{e(str(exe))}</Command><Arguments>{LOGIN}</Arguments><WorkingDirectory>{e(str(exe.parent))}</WorkingDirectory></Exec></Actions>
</Task>"""


def current_user() -> str:
    dom, name = os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")
    return f"{dom}\\{name}" if dom else name


def _run(args: list[str], stdin: Optional[str] = None, timeout: float = 30.0) -> subprocess.CompletedProcess:
    return subprocess.run(args, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, creationflags=NO_WINDOW if sys.platform == "win32" else 0)


def registered_command() -> Optional[str]:
    """The exe the task starts, or None when there is no task."""
    res = _run([_system32("schtasks.exe"), "/Query", "/TN", TASK, "/XML"])
    if res.returncode != 0:
        return None
    import re

    m = re.search(r"<Command>(.*?)</Command>", res.stdout, re.S)
    if not m:
        return ""
    from xml.sax.saxutils import unescape

    return unescape(m.group(1).strip().strip('"'))


def enable(exe: Optional[Path] = None) -> Optional[str]:
    """Register the task; returns an error message, or None when it worked."""
    exe = exe if exe is not None else app_exe()
    why = unavailable_reason(exe)
    if why:
        return why
    assert exe is not None
    if use_run_entry():
        return _set_run(exe)
    script = ("[Console]::InputEncoding = [Text.Encoding]::UTF8; $x = [Console]::In.ReadToEnd(); "
              f"Register-ScheduledTask -TaskName '{TASK}' -Xml $x -Force | Out-Null")
    res = _run([powershell(), "-NoProfile", "-NonInteractive", "-Command", script], stdin=task_xml(exe, current_user()))
    if res.returncode != 0:
        msg = (res.stderr or res.stdout).strip().splitlines()
        logger.warning("start with Windows: couldn't register the task: %s", " / ".join(msg[:3]))
        return "Windows didn't accept it" + (f": {msg[0][:160]}" if msg else ".")
    logger.info("start with Windows: on (%s)", exe)
    return None


def disable() -> Optional[str]:
    if use_run_entry():
        return _set_run(None)
    if registered_command() is None:
        return None
    res = _run([_system32("schtasks.exe"), "/Delete", "/TN", TASK, "/F"])
    if res.returncode != 0:
        msg = (res.stderr or res.stdout).strip()
        logger.warning("start with Windows: couldn't remove the task: %s", msg[:200])
        return "Windows didn't let PhonyScreen remove it" + (f": {msg[:160]}" if msg else ".")
    logger.info("start with Windows: off")
    return None


def sync(previous: bool = False) -> bool:
    """At start: is it on? A task that starts another copy (an older install folder) is pointed at this one,
    if this one may be started with admin rights. With a Run entry (no admin rights): the same for the entry,
    and ``previous`` (the saved setting) turns it on when the setup removed the old task."""
    if use_run_entry():
        exe = app_exe()
        cmd = registered_run()
        if cmd is None:
            if previous and exe is not None and unavailable_reason(exe) is None and registered_command() is None:
                logger.info("start with Windows: was on (a task before v0.4): now a Run entry")
                return _set_run(exe) is None
            return False
        if exe is not None and os.path.normcase(_run_entry() or "") != os.path.normcase(run_command(exe)):  # (0.9.1's had no --login)
            if unavailable_reason(exe) is None:  # only a copy in Program Files takes the entry over (as the task)
                _set_run(exe)
        return True
    try:
        cmd = registered_command()
    except Exception as e:
        logger.debug("start with Windows: couldn't read the task: %s", e)
        return False
    if cmd is None:
        return False
    exe = app_exe()
    if exe is not None and unavailable_reason(exe) is None and os.path.normcase(cmd) != os.path.normcase(str(exe)):
        logger.info("start with Windows: the task started %s; now %s", cmd, exe)
        enable(exe)
    return True
