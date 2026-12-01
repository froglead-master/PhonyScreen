"""Earlier PhonyScreen instances and tunnel helpers (Windows).

A new launch takes over: an earlier PhonyScreen window is asked to close (it then gives the
phone its sound back and stops its streams), and is ended if it doesn't within a few seconds;
tunnel helpers (``pymobiledevice3 lockdown start-tunnel`` / ``remote tunneld``) left behind by a
PhonyScreen that is gone are ended too. A tunnel the user started by hand (its parent still
runs) is left alone.

Tunnel helpers started from now on are put in a Job Object that ends them when PhonyScreen ends,
however it ends (crash, Task Manager), so they can't be left behind any more.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger("phonyscreen.instances")

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
TUNNEL_WORDS = ("start-tunnel", "tunneld")
NOT_A_VIEWER = ("pmd3", "pymobiledevice3", "setup", "selftest", "devdrive", "analyze", "--version", "--help")
CLOSE_WAIT = 10.0  # seconds an earlier instance gets to close by itself


# -- finding them ---------------------------------------------------------------------------------
def list_processes() -> list[dict]:
    """pid, parent pid, name, command line of every process (one PowerShell/CIM call, ~1 s)."""
    if sys.platform != "win32":
        return []
    script = (
        "Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe' or Name='PhonyScreen.exe'\""
        " | Select-Object ProcessId,ParentProcessId,Name,CommandLine | ConvertTo-Json -Compress"
    )
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW).stdout
        rows = json.loads(out or "[]")
    except Exception as e:
        logger.info("couldn't list processes: %s", e)
        return []
    rows = rows if isinstance(rows, list) else [rows]
    return [{"pid": int(r.get("ProcessId") or 0), "ppid": int(r.get("ParentProcessId") or 0),
             "name": r.get("Name") or "", "cmd": r.get("CommandLine") or ""} for r in rows]


def all_pids() -> set[int]:
    """Every live process id (Toolhelp snapshot; cheap)."""
    if sys.platform != "win32":
        return set()
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", wintypes.WCHAR * 260)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    pids: set[int] = set()
    if not snap or snap == wintypes.HANDLE(-1).value:
        return pids
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            pids.add(int(e.th32ProcessID))
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return pids


def _is_ours(cmd: str, markers: tuple[str, ...]) -> bool:
    low = cmd.lower()
    return any(m and m.lower() in low for m in markers)


def classify(procs: list[dict], me: int, live: set[int], markers: tuple[str, ...]) -> tuple[list[dict], list[dict]]:
    """Split into earlier PhonyScreen viewers and tunnel helpers to end.

    ``markers``: strings only PhonyScreen command lines contain (its folder, its exe). Our own
    process tree (ancestors: the venv launcher, the non-elevated copy that asked for admin;
    descendants) is never touched. A helper is ended when its parent is gone or is an earlier
    viewer being closed (a parent that still runs, e.g. a terminal, means someone started it by hand)."""
    by_pid = {p["pid"]: p for p in procs}
    mine = {me}
    pid = me
    for _ in range(16):  # ancestors
        parent = by_pid.get(pid, {}).get("ppid")
        if not parent or parent in mine or parent not in by_pid:  # only our own kind (python / PhonyScreen.exe)
            break
        mine.add(parent)
        pid = parent
    grew = True
    while grew:  # descendants
        grew = False
        for p in procs:
            if p["ppid"] in mine and p["pid"] not in mine and p["ppid"] != p["pid"]:
                mine.add(p["pid"])
                grew = True
    viewers, helpers = [], []
    for p in procs:
        if p["pid"] in mine or not _is_ours(p["cmd"], markers):
            continue
        words = p["cmd"].lower().replace('"', " ").split()
        if any(w in words for w in TUNNEL_WORDS) and ("pmd3" in words or "pymobiledevice3" in words):
            helpers.append(p)
        elif not any(w in words for w in NOT_A_VIEWER):
            viewers.append(p)
    closing = {p["pid"] for p in viewers}
    helpers = [h for h in helpers if h["ppid"] not in live or h["ppid"] in closing or h["ppid"] in {
        h2["pid"] for h2 in helpers}]
    return viewers, helpers


def markers() -> tuple[str, ...]:
    if getattr(sys, "frozen", False):
        return (sys.executable,)
    root = str(Path(__file__).resolve().parent.parent)  # the project folder (its .venv, phonyscreen.py)
    return (root,)


# -- ending them ----------------------------------------------------------------------------------
def _windows_of(pid: int) -> list[int]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    found: list[int] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd: int, _lp: int) -> bool:
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            found.append(hwnd)
        return True

    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.EnumWindows.argtypes = [proto, wintypes.LPARAM]
    user32.EnumWindows(proto(cb), 0)
    return found


def _open(pid: int) -> Optional[int]:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x00100000 | 0x0001 | 0x1000, False, pid)  # SYNCHRONIZE | TERMINATE | QUERY_LIMITED
    return h or None


def _wait(handle: int, seconds: float) -> bool:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    return k32.WaitForSingleObject(handle, int(seconds * 1000)) == 0  # WAIT_OBJECT_0


def _terminate(handle: int) -> bool:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    return bool(k32.TerminateProcess(handle, 1))


def _close_handle(handle: int) -> None:
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle(handle)


def end_process(pid: int, graceful: float = 0.0) -> str:
    """Ask the process's windows to close (WM_CLOSE: PhonyScreen quits as if its close button was
    clicked), wait up to ``graceful`` seconds, then terminate it. Returns what happened."""
    import ctypes

    handle = _open(pid)
    if handle is None:
        return "gone" if pid not in all_pids() else "access denied"
    try:
        if graceful > 0:
            wins = _windows_of(pid)
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            for hwnd in wins:
                user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            # No window: e.g. the venv's python.exe launcher, which exits once its child has closed
            if _wait(handle, graceful if wins else min(graceful, 2.0)):
                return "closed"
        if _wait(handle, 0):
            return "closed"
        if _terminate(handle):
            _wait(handle, 3.0)
            return "ended"
        return "couldn't end"
    finally:
        _close_handle(handle)


def take_over(say: Callable[[str], None] = lambda m: None) -> int:
    """Close earlier PhonyScreen viewers and end leftover tunnel helpers. Returns how many."""
    if sys.platform != "win32":
        return 0
    t0 = time.perf_counter()
    procs = list_processes()
    viewers, helpers = classify(procs, os.getpid(), all_pids(), markers())
    logger.info("instance check: %d viewer(s), %d leftover tunnel helper(s) (%.1f s)", len(viewers), len(helpers),
                time.perf_counter() - t0)
    if viewers:
        say("Closing the PhonyScreen that was already running...")
    # The process with the window first: its parent may be a launcher (the venv's python.exe) that
    # ends its child when it is ended itself
    parents = {p["ppid"] for p in viewers}
    viewers.sort(key=lambda p: p["pid"] in parents)
    n = 0
    for p in viewers:
        what = end_process(p["pid"], graceful=CLOSE_WAIT)
        logger.info("earlier PhonyScreen (pid %d): %s  [%s]", p["pid"], what, p["cmd"][:200])
        n += what in ("closed", "ended")
    for p in helpers:
        what = end_process(p["pid"])
        logger.info("leftover tunnel helper (pid %d, parent %d): %s  [%s]", p["pid"], p["ppid"], what, p["cmd"][:200])
        n += what in ("closed", "ended")
    return n


# -- helpers end with us ----------------------------------------------------------------------------
class KillOnCloseJob:
    """A Job Object whose processes end when this process ends (its handle closes)."""

    def __init__(self) -> None:
        self.handle: Optional[int] = None
        if sys.platform != "win32":
            return
        import ctypes
        from ctypes import wintypes

        class IO_COUNTERS(ctypes.Structure):  # noqa: N801 (Win32 name)
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("r_ops", "w_ops", "o_ops", "r_bytes", "w_bytes", "o_bytes")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class EXTENDED(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self._k32 = k32
        with contextlib.suppress(Exception):
            job = k32.CreateJobObjectW(None, None)
            if not job:
                return
            info = EXTENDED()
            info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):  # ExtendedLimitInformation
                self.handle = job

    def add(self, proc: Any) -> bool:
        handle = getattr(proc, "_handle", None)
        if self.handle is None or handle is None:
            return False
        try:
            return bool(self._k32.AssignProcessToJobObject(self.handle, int(handle)))
        except Exception:
            return False
