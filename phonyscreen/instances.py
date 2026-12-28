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
NOT_A_VIEWER = ("pmd3", "pymobiledevice3", "setup", "selftest", "devdrive", "analyze", "--version", "--help",
                "--apply-update",  # the update helper (updater.py) waits for the new version: never close it
                "close",  # the uninstaller's "close the running PhonyScreen" (launcher.cmd_close)
                "tunnel-service",  # v0.4: the PhonyScreen Tunnel service (tunnelsvc.py): never close it
                # a test or lint run from the project folder (2026-12-13: a launch from source ended pytest's run)
                "pytest", "pyflakes",
                "--install-setup")  # v0.4: an update's elevated step (updater.elevated_setup_main)
CLOSE_WAIT = 10.0  # seconds an earlier instance gets to close by itself
HUNG_WAIT = 3.0  # ... when its window didn't answer the question before (secondstart.py)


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
    return {pid for pid, _name in _snapshot()}


def running_names() -> set[str]:
    """The exe names of every live process, lower case (Toolhelp snapshot; cheap)."""
    return {name.lower() for _pid, name in _snapshot()}


def _snapshot() -> list[tuple[int, str]]:
    if sys.platform != "win32":
        return []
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
    procs: list[tuple[int, str]] = []
    if not snap or snap == wintypes.HANDLE(-1).value:
        return procs
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            procs.append((int(e.th32ProcessID), e.szExeFile))
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return procs


def _is_ours(cmd: str, markers: tuple[str, ...]) -> bool:
    low = cmd.lower()
    return any(m and m.lower() in low for m in markers)


def _looks_like_viewer(cmd: str) -> bool:
    """A PhonyScreen command line even when started with relative paths from its folder
    (`.venv/Scripts/python phonyscreen.py -v`), which contains no marker."""
    words = cmd.lower().replace('"', " ").replace("\\", "/").split()
    return any(w == "phonyscreen.py" or w.endswith("/phonyscreen.py") for w in words) or (
        "-m" in words and "phonyscreen" in words)


def classify(procs: list[dict], me: int, live: set[int], markers: tuple[str, ...],
             window_pids: frozenset[int] = frozenset(),
             setup_too: bool = False) -> tuple[list[dict], list[dict]]:
    """Split into earlier PhonyScreen viewers and tunnel helpers to end.

    ``markers``: strings only PhonyScreen command lines contain (its folder, its exe).
    ``window_pids``: processes that own a PhonyScreen window (the surest sign: on 2026-12-01 a viewer
    started as `.venv/Scripts/python phonyscreen.py` wasn't recognised by its command line, and the
    new launch ended its live tunnel instead). Our own process tree (ancestors: the venv launcher,
    the non-elevated copy that asked for admin; descendants) is never touched. A helper is ended
    only when the process that started it (a helper's own launcher counts as the helper) is gone
    or is an earlier viewer being closed: a parent that still runs, e.g. a terminal or a viewer we
    don't close, keeps it. ``setup_too``: the setup checklist (``PhonyScreen.exe setup``) is closed too: the
    setup and the uninstaller replace or remove its files (a new launch leaves it: Open setup starts it)."""
    not_a_viewer = tuple(w for w in NOT_A_VIEWER if not (setup_too and w == "setup"))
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
        if p["pid"] in mine:
            continue
        words = p["cmd"].lower().replace('"', " ").split()
        is_helper = (any(w in words for w in TUNNEL_WORDS) and ("pmd3" in words or "pymobiledevice3" in words)
                     or "pmd3-wait" in words)  # a helper started ahead of time (standby.py): its tunnel isn't named
        if is_helper and _is_ours(p["cmd"], markers):
            helpers.append(p)
        elif not is_helper and (p["pid"] in window_pids or (
                (_is_ours(p["cmd"], markers) or _looks_like_viewer(p["cmd"]))
                and not any(w in words for w in not_a_viewer))):
            viewers.append(p)
    closing = {p["pid"] for p in viewers}
    helper_pids = {h["pid"] for h in helpers}

    def starter(h: dict) -> int:
        """The process that started this helper (past the helper's own venv launcher)."""
        ppid = h["ppid"]
        for _ in range(8):
            if ppid not in helper_pids:
                return ppid
            ppid = by_pid[ppid]["ppid"]
        return ppid

    helpers = [h for h in helpers if starter(h) not in live or starter(h) in closing]
    return viewers, helpers


VIEWER_TITLE = "PhonyScreen"
VIEWER_CLASSES = ("pygame", "SDL_app")  # pygame's window class (seen: "pygame"); an Explorer window on a folder named PhonyScreen isn't one


def viewer_window_pids() -> frozenset[int]:
    """Processes that own a top-level PhonyScreen window."""
    if sys.platform != "win32":
        return frozenset()
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [proto, wintypes.LPARAM]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    found: set[int] = set()

    def cb(hwnd: int, _lp: int) -> bool:
        title = ctypes.create_unicode_buffer(64)
        cls = ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(hwnd, title, 64)
        user32.GetClassNameW(hwnd, cls, 64)
        if title.value == VIEWER_TITLE and cls.value in VIEWER_CLASSES:
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            found.add(int(owner.value))
        return True

    with contextlib.suppress(Exception):
        user32.EnumWindows(proto(cb), 0)
    return frozenset(found)


MARKER_NAME = "Local\\PhonyScreen.Viewer"


class InstanceMarker:
    """A named mutex that exists while a PhonyScreen viewer (launcher path) runs: a new launch
    waits for the earlier one's to go away before it opens a tunnel. Two PhonyScreens each opening
    tunnels to the phone knock each other's tunnel down (the phone keeps one), so they must never
    run side by side."""

    def __init__(self) -> None:
        self.handle: Optional[int] = None

    @staticmethod
    def _k32() -> Any:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        k32.OpenMutexW.restype = wintypes.HANDLE
        k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        return k32

    def other_running(self) -> bool:
        if sys.platform != "win32" or self.handle is not None:
            return False
        import ctypes

        k32 = self._k32()
        h = k32.OpenMutexW(0x00100000, False, MARKER_NAME)  # SYNCHRONIZE
        if h:
            k32.CloseHandle(h)
            return True
        return ctypes.get_last_error() == 5  # exists, but made by an elevated copy: access denied

    def wait_gone(self, seconds: float) -> bool:
        end = time.perf_counter() + seconds
        while self.other_running():
            if time.perf_counter() > end:
                return False
            time.sleep(0.25)
        return True

    def claim(self) -> None:
        if sys.platform == "win32" and self.handle is None:
            with contextlib.suppress(Exception):
                self.handle = self._k32().CreateMutexW(None, False, MARKER_NAME) or None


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
    """Ask PhonyScreen to close (``secondstart.close``, which also reaches a copy running as administrator; WM_CLOSE to one that
    doesn't know it: it quits as from its tray menu), wait up to ``graceful`` seconds, then terminate it. Returns what happened."""
    import ctypes

    from phonyscreen import secondstart

    asked = graceful > 0 and sys.platform == "win32" and secondstart.close(pid)
    handle = _open(pid)
    if handle is None:
        end = time.monotonic() + (graceful if asked else 0.0)  # (asked, but Windows doesn't let us wait for it)
        while pid in all_pids():
            if time.monotonic() >= end:
                return "access denied"
            time.sleep(0.2)
        return "closed" if asked else "gone"
    try:
        if graceful > 0:
            wins = _windows_of(pid)
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            for hwnd in () if asked else wins:
                user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            # No window: e.g. the venv's python.exe launcher, which exits once its child has closed
            if _wait(handle, graceful if wins else min(graceful, 2.0)):
                return "closed"
            if graceful < CLOSE_WAIT and secondstart.is_leaving(pid) and _wait(handle, CLOSE_WAIT - graceful):
                return "closed"  # (its window woke up after all: it's letting go of the iPhone)
        if _wait(handle, 0):
            return "closed"
        if _terminate(handle):
            _wait(handle, 3.0)
            return "ended"
        return "couldn't end"
    finally:
        _close_handle(handle)


# The setup closes a running PhonyScreen ("close --setup", installer/PhonyScreen.iss) as part of an update: that
# quit mustn't lock the iPhone (Settings › Privacy › "Lock when PhonyScreen quits" is for the user quitting; the
# in-app updater skips it the same way). It leaves this marker next to the exe while it closes; the closing window
# reads it (owner 2026-12-19). The uninstaller's plain "close" leaves none: quitting for good may lock.
SETUP_CLOSE_MARKER = "closing-for-setup"
SETUP_CLOSE_FRESH = 120.0  # s: an older marker (a setup that died) means nothing


def setup_close_marker(folder: Optional[Path] = None) -> Path:
    return (folder or Path(sys.executable).resolve().parent) / SETUP_CLOSE_MARKER


@contextlib.contextmanager
def closing_for_setup(folder: Optional[Path] = None) -> Any:
    """While the setup closes PhonyScreen: the marker is there (removed after, whatever happens)."""
    marker = setup_close_marker(folder)
    try:
        marker.write_text(str(time.time()), encoding="utf-8")
    except OSError as e:
        logger.info("close: couldn't leave the setup's marker (%s): the iPhone may lock", e)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            marker.unlink()


def closed_by_setup(folder: Optional[Path] = None, now: Optional[float] = None) -> bool:
    """The setup is closing this copy (a fresh marker next to its exe): an update, so no Lock on quit."""
    try:
        age = (time.time() if now is None else now) - setup_close_marker(folder).stat().st_mtime
    except OSError:
        return False
    return -5.0 <= age <= SETUP_CLOSE_FRESH


def take_over(say: Callable[[str], None] = lambda m: None, setup_too: bool = False) -> int:
    """Close earlier PhonyScreen viewers and end leftover tunnel helpers. Returns how many. ``setup_too``: the
    setup checklist too ("close": the setup and the uninstaller)."""
    if sys.platform != "win32":
        return 0
    from phonyscreen import secondstart

    t0 = time.perf_counter()
    procs = list_processes()
    viewers, helpers = classify(procs, os.getpid(), all_pids(), markers(), viewer_window_pids(), setup_too)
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
        what = end_process(p["pid"], graceful=HUNG_WAIT if secondstart.hung else CLOSE_WAIT)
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
