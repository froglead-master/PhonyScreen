"""Windows' own lock, for "Lock the iPhone when Windows locks" (v0.6 R12).

A hidden window on a thread of its own registers for session notifications (WTSRegisterSessionNotification)
and calls ``on_change("lock")`` / ``on_change("unlock")`` as Windows locks and unlocks (Win + L, sleep with
sign-in on wake, a timeout), ``"disconnect"`` when another user takes the screen and ``"suspend"`` as the PC
goes to sleep (WM_POWERBROADCAST reaches hidden top-level windows; v0.7 R13: Windows Hello asks again after
both). Never inferred from the input desktop: a UAC prompt switches desktops too.
Every Win32 call has a full prototype on private DLL handles (CLAUDE.md: the 64-bit truncation trap).
"""

from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes as wt
from typing import Callable, Optional

logger = logging.getLogger("phonyscreen.session")

WM_CLOSE = 0x0010
WM_WTSSESSION_CHANGE = 0x02B1
WTS_CONSOLE_DISCONNECT, WTS_REMOTE_DISCONNECT = 0x2, 0x4
WTS_SESSION_LOCK, WTS_SESSION_UNLOCK = 0x7, 0x8
NOTIFY_FOR_THIS_SESSION = 0
CHANGES = {WTS_SESSION_LOCK: "lock", WTS_SESSION_UNLOCK: "unlock",
           WTS_CONSOLE_DISCONNECT: "disconnect", WTS_REMOTE_DISCONNECT: "disconnect"}
WM_POWERBROADCAST, PBT_APMSUSPEND = 0x0218, 0x4

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


def _dlls() -> tuple[ctypes.WinDLL, ctypes.WinDLL, ctypes.WinDLL]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)
    kernel32.GetModuleHandleW.restype, kernel32.GetModuleHandleW.argtypes = wt.HMODULE, [wt.LPCWSTR]
    user32.DefWindowProcW.restype = LRESULT
    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.RegisterClassW.restype, user32.RegisterClassW.argtypes = wt.ATOM, [ctypes.POINTER(WNDCLASSW)]
    user32.CreateWindowExW.restype = wt.HWND
    user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.DispatchMessageW.restype = LRESULT
    wtsapi32.WTSRegisterSessionNotification.restype = wt.BOOL
    wtsapi32.WTSRegisterSessionNotification.argtypes = [wt.HWND, wt.DWORD]
    wtsapi32.WTSUnRegisterSessionNotification.restype = wt.BOOL
    wtsapi32.WTSUnRegisterSessionNotification.argtypes = [wt.HWND]
    return user32, kernel32, wtsapi32


class SessionWatcher:
    """``on_change(name)`` ("lock" / "unlock" / "disconnect" / "suspend") runs on the watcher's thread."""

    def __init__(self, on_change: Callable[[str], None]) -> None:
        self.on_change = on_change
        self.ok = False
        self.hwnd: Optional[int] = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="session")

    def start(self, timeout: float = 3.0) -> bool:
        self._thread.start()
        self._ready.wait(timeout)
        return self.ok

    def stop(self) -> None:
        if self.hwnd:
            u = ctypes.WinDLL("user32")
            u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        self._thread.join(timeout=2.0)

    def _run(self) -> None:
        try:
            user32, kernel32, wtsapi32 = _dlls()
        except Exception as e:  # not Windows
            logger.info("Windows lock watch off: %s", e)
            self._ready.set()
            return

        def proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            try:
                if msg == WM_WTSSESSION_CHANGE:
                    name = CHANGES.get(wparam)
                    if name:
                        self.on_change(name)
                    return 0
                if msg == WM_POWERBROADCAST and wparam == PBT_APMSUSPEND:
                    self.on_change("suspend")
                    return 1
                if msg == WM_CLOSE:
                    wtsapi32.WTSUnRegisterSessionNotification(hwnd)
                    user32.DestroyWindow(hwnd)
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                logger.exception("session message %#x", msg)
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._proc = WNDPROC(proc)  # keep a reference: Windows calls it
        try:
            hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSW(lpfnWndProc=self._proc, hInstance=hinst, lpszClassName="PhonyScreenSession")
            user32.RegisterClassW(ctypes.byref(wc))
            self.hwnd = user32.CreateWindowExW(0, "PhonyScreenSession", "PhonyScreen session", 0, 0, 0, 0, 0,
                                               None, None, hinst, None)
            if not self.hwnd:
                raise OSError(f"CreateWindowEx failed ({ctypes.get_last_error()})")
            self.ok = bool(wtsapi32.WTSRegisterSessionNotification(self.hwnd, NOTIFY_FOR_THIS_SESSION))
            if not self.ok:
                logger.info("Windows lock watch off: WTSRegisterSessionNotification failed (%d)", ctypes.get_last_error())
        except Exception as e:
            logger.info("Windows lock watch off: %s", e)
            self._ready.set()
            return
        self._ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
