"""Is a PhonyScreen running? Tests never run beside one (the owner's rule): it is in use, and it can be the one with the
owner's iPhone on it. ``tests/conftest.py`` asks before every run and refuses to start.

However it was started, a PhonyScreen shows itself in at least one of these:
- **its lock:** every PhonyScreen holds the named mutex ``instances.MARKER_NAME`` while it runs ("access denied"
  means it's there too);
- **its window** (title "PhonyScreen", class "pygame"), also while hidden in the tray;
- **its process:** ``PhonyScreen.exe`` (not the Tunnel service, which runs in session 0), or a Python that runs
  ``phonyscreen.py`` or ``-m phonyscreen``. This also finds one that is still starting, and setup.

A Python whose command line can't be read (as administrator) can't be told apart from a PhonyScreen from source: it counts
as running (owner 2026-12-23: a check by process name alone had missed such a build, and tests ran beside it). Not on
GitHub's machines, where nobody uses a PhonyScreen and other programs mustn't stop the tests."""

from __future__ import annotations

import ctypes
import os
import re
import sys
import time
from ctypes import wintypes as wt
from typing import Optional

from phonyscreen.instances import MARKER_NAME

ACCESS_DENIED, NOT_FOUND = 5, 2
FROM_SOURCE = re.compile(r"phonyscreen\.py\b|-m\s+phonyscreen\b", re.IGNORECASE)


class _Entry(ctypes.Structure):  # PROCESSENTRY32W
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("pid", wt.DWORD), ("heap", ctypes.c_size_t),
                ("module", wt.DWORD), ("threads", wt.DWORD), ("parent", wt.DWORD), ("pri", wt.LONG), ("flags", wt.DWORD),
                ("exe", wt.WCHAR * 260)]


class _Process(ctypes.Structure):  # WTS_PROCESS_INFOW
    _fields_ = [("session", wt.DWORD), ("pid", wt.DWORD), ("exe", wt.LPWSTR), ("user", ctypes.c_void_p)]


def _k32() -> ctypes.WinDLL:
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenMutexW.argtypes, k.OpenMutexW.restype = [wt.DWORD, wt.BOOL, wt.LPCWSTR], wt.HANDLE
    k.CloseHandle.argtypes = [wt.HANDLE]
    k.CreateToolhelp32Snapshot.argtypes, k.CreateToolhelp32Snapshot.restype = [wt.DWORD, wt.DWORD], wt.HANDLE
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_Entry)]
    k.OpenProcess.argtypes, k.OpenProcess.restype = [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE
    return k


def lock_error() -> int:
    """0: the lock is there; else Windows' error from looking for it."""
    k = _k32()
    h = k.OpenMutexW(0x00100000, False, MARKER_NAME)  # SYNCHRONIZE
    if h:
        k.CloseHandle(h)
        return 0
    return ctypes.get_last_error()


def window_of() -> int:
    """The process with PhonyScreen's window; 0 = there is none."""
    u, pid = ctypes.WinDLL("user32"), wt.DWORD(0)
    u.FindWindowW.argtypes, u.FindWindowW.restype = [wt.LPCWSTR, wt.LPCWSTR], wt.HWND
    u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    hwnd = u.FindWindowW("pygame", "PhonyScreen")
    if hwnd:
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def processes() -> list[tuple[int, int, str]]:
    """(pid, its parent, its program), all of them."""
    k = _k32()
    snap = k.CreateToolhelp32Snapshot(2, 0)
    out, e = [], _Entry(dwSize=ctypes.sizeof(_Entry))
    ok = k.Process32FirstW(snap, ctypes.byref(e))
    while ok:
        out.append((e.pid, e.parent, e.exe))
        ok = k.Process32NextW(snap, ctypes.byref(e))
    k.CloseHandle(snap)
    return out


def command_line(pid: int) -> Optional[str]:
    """A process's command line; None if it can't be read."""
    k, nt = _k32(), ctypes.WinDLL("ntdll")
    nt.NtQueryInformationProcess.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG)]
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        size = wt.ULONG(0)
        buf = ctypes.create_string_buffer(70000)
        if nt.NtQueryInformationProcess(h, 60, buf, len(buf), ctypes.byref(size)) != 0:  # ProcessCommandLineInformation
            return None
        length = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ushort))[0]
        text = ctypes.cast(ctypes.addressof(buf) + ctypes.sizeof(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p))[0]
        return ctypes.wstring_at(text, length // 2) if text else ""
    finally:
        k.CloseHandle(h)


def session_of(pid: int) -> Optional[int]:
    """The Windows session a process runs in (0: services); None = Windows doesn't say. Asked of the whole list:
    ProcessIdToSessionId fails for the system's processes without administrator rights, so the running Tunnel service
    counted as a PhonyScreen and stopped the test that had started it (2026-12-24)."""
    w = ctypes.WinDLL("wtsapi32")
    w.WTSEnumerateProcessesW.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.POINTER(_Process)),
                                         ctypes.POINTER(wt.DWORD)]
    w.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    rows, count = ctypes.POINTER(_Process)(), wt.DWORD(0)
    if not w.WTSEnumerateProcessesW(None, 0, 1, ctypes.byref(rows), ctypes.byref(count)):
        return None
    try:
        return next((rows[i].session for i in range(count.value) if rows[i].pid == pid), None)
    finally:
        w.WTSFreeMemory(rows)


def _own(procs: list[tuple[int, int, str]]) -> set[int]:
    """This process, what started it and what it started."""
    parent = {pid: up for pid, up, _exe in procs}
    mine, up = {os.getpid()}, parent.get(os.getpid())
    while up and up not in mine:
        mine.add(up)
        up = parent.get(up)
    below = {os.getpid()}
    while True:
        more = {pid for pid, up, _exe in procs if up in below} - below
        if not more:
            return mine | below
        below |= more


def started(pid: int) -> str:
    """When a process started, as "2026-12-23 10:03:29" (readable for an administrator's too)."""
    import psutil

    try:
        return "started " + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(psutil.Process(pid).create_time()))
    except (psutil.Error, OSError):
        return "start time unknown"


def running() -> list[str]:
    """Every running PhonyScreen, and every program that may be one, by name, process number and start time; [] = none.
    On GitHub's machines a Python that can't be read is somebody else's and doesn't count; every other sign does."""
    if sys.platform != "win32":
        return []
    found = []
    procs = processes()
    names, own = {pid: exe for pid, _up, exe in procs}, _own(procs)

    def add(pid: int, what: str) -> None:
        found.append(f"{names.get(pid, 'a program')}, process {pid}, {started(pid)}: {what}")

    for pid, _up, exe in procs:
        name = exe.lower()
        if pid in own:
            continue
        if name == "phonyscreen.exe":
            if session_of(pid) != 0:  # (0: the Tunnel service)
                add(pid, "PhonyScreen, installed or from the zip")
        elif re.fullmatch(r"py(thon)?w?[\d.]*\.exe", name):
            line = command_line(pid)
            if line is None:
                if not os.environ.get("GITHUB_ACTIONS"):
                    add(pid, "can't be read, so it may be PhonyScreen from source, started as administrator")
            elif FROM_SOURCE.search(line):
                add(pid, "PhonyScreen from source")
    pid = window_of()
    if pid:
        add(pid, "has PhonyScreen's window (it may be hidden in the tray)")
    err = lock_error()
    if err != NOT_FOUND:  # (Windows doesn't say who holds it)
        what = {0: "is held", ACCESS_DENIED: "is held (access denied)"}.get(
            err, f"may be held (Windows error {err})")
        found.append(f"the lock of a running PhonyScreen {what}" + ("" if found else "; no program found that holds it"))
    return found


if __name__ == "__main__":
    signs = running()
    print("\n".join(signs) or "no PhonyScreen is running")
    sys.exit(3 if signs else 0)
