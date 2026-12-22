"""A click on the pill while it fades in or out reaches PhonyScreen (owner 2026-12-18).

While the pill fades (pillfade.py) it isn't part of the window's shape: its motion plays in a click-through GPU
overlay, and the window takes it back only at ``SHAPE_AT`` of the way (~0.35 s). A click in that time went to the
window behind: with PhonyScreen inactive, the first click on the pill's Settings button did nothing, the second
opened it. ``Catcher`` is a tiny window owned by ours, practically invisible (layered, opacity 1 of 255: Windows
still sends it the mouse), laid over the pill's place only while the pill fades and is out of the shape
(``wanted``); a press there brings PhonyScreen forward, puts the pill back at once and hands the press, moves and
release to the window as ordinary mouse events (the button acts on release, as always). When the pill is fully
hidden the catcher isn't there: clicks pass through as before.

The window lives on the window thread: SDL's message pump dispatches its messages (any window of the thread).
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes as wt
from typing import Any, Callable, Optional

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x0200, 0x0201, 0x0202
WM_MOUSEACTIVATE, WM_CAPTURECHANGED = 0x0021, 0x0215
MA_NOACTIVATE = 3
WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x00080000, 0x00000080, 0x08000000
LWA_ALPHA = 0x2
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
SWP_NOACTIVATE, SWP_NOZORDER = 0x0010, 0x0004
CLASS_NAME = "PhonyScreen.PillCatch"


def wanted(state: str, in_shape: bool) -> bool:
    """The pill is on screen in its overlay but not in the window's shape: a click there would miss us."""
    return state in ("showing", "hiding") and not in_shape


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


_U32: Optional[ctypes.WinDLL] = None


def _user32() -> ctypes.WinDLL:
    global _U32
    if _U32 is None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetModuleHandleW.restype, k.GetModuleHandleW.argtypes = wt.HMODULE, [wt.LPCWSTR]
        u.DefWindowProcW.restype = LRESULT
        u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        u.RegisterClassW.restype, u.RegisterClassW.argtypes = wt.ATOM, [ctypes.POINTER(WNDCLASSW)]
        u.CreateWindowExW.restype = wt.HWND
        u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
        u.DestroyWindow.argtypes = [wt.HWND]
        u.SetLayeredWindowAttributes.argtypes = [wt.HWND, wt.DWORD, wt.BYTE, wt.DWORD]
        u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
        u.SetCapture.restype, u.SetCapture.argtypes = wt.HWND, [wt.HWND]
        u.ReleaseCapture.restype = wt.BOOL
        u.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
        u.LoadCursorW.restype, u.LoadCursorW.argtypes = wt.HANDLE, [wt.HINSTANCE, ctypes.c_void_p]
        u._k32 = k  # (kept with it)
        _U32 = u
    return _U32


_CATCHERS: dict[int, "Catcher"] = {}  # window -> its catcher
_CLASS: Any = None  # the window class as registered; it and its procedure stay for as long as the process


@WNDPROC
def _dispatch(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
    """The class's one window procedure, for every catcher (the bar's and its dot's): Windows keeps the one the class
    was registered with, so a catcher's own would get the others' messages too, and crash once that one was gone
    (2026-12-22, the first whole test run with the dot)."""
    c = _CATCHERS.get(hwnd)
    return c._wndproc(hwnd, msg, wparam, lparam) if c is not None else _user32().DefWindowProcW(hwnd, msg, wparam, lparam)


class Catcher:
    """The catcher over the pill's place (screen px) while ``place(rect)``; ``place(None)`` takes it away.
    ``on_mouse(kind, x, y)``: "down" / "move" / "up" at a screen point (a press holds the mouse until it's let go,
    wherever the pointer goes, as a press on the window itself would)."""

    def __init__(self, owner: Any, on_mouse: Callable[[str, int, int], None]) -> None:
        self.owner, self.on_mouse = owner, on_mouse
        self.hwnd: Optional[int] = None
        self.rect: Optional[tuple[int, int, int, int]] = None
        self.captured = False

    def window(self) -> Optional[int]:
        """The bare layered window with our mouse handling (the dot's too: bardot.py), hidden."""
        if sys.platform != "win32" or not self.owner:
            return None
        u = _user32()
        inst = u._k32.GetModuleHandleW(None)
        global _CLASS
        if _CLASS is None:
            _CLASS = WNDCLASSW(lpfnWndProc=_dispatch, hInstance=inst, lpszClassName=CLASS_NAME,
                               hCursor=u.LoadCursorW(None, ctypes.c_void_p(32512)))  # (IDC_ARROW)
            u.RegisterClassW(ctypes.byref(_CLASS))
        self.hwnd = u.CreateWindowExW(WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, CLASS_NAME, "", WS_POPUP,
                                      0, 0, 1, 1, self.owner, None, inst, None)
        if not self.hwnd:
            return None
        _CATCHERS[self.hwnd] = self
        return self.hwnd

    def _create(self) -> bool:
        if not self.window():
            return False
        u = _user32()
        u.SetLayeredWindowAttributes(self.hwnd, 0, 1, LWA_ALPHA)  # (invisible, still hit by the mouse)
        return True

    def place(self, rect: Optional[tuple[int, int, int, int]]) -> None:
        """Over ``rect`` (x, y, w, h, screen px), or away (None). Kept while a press it caught is held."""
        if rect is None and self.captured:
            return
        if rect == self.rect:
            return
        if rect is not None and self.hwnd is None and not self._create():
            return
        if self.hwnd is None:
            self.rect = None
            return
        u = _user32()
        if rect is None:
            u.ShowWindow(self.hwnd, SW_HIDE)
        else:
            x, y, w, h = rect
            u.SetWindowPos(self.hwnd, None, x, y, w, h, SWP_NOACTIVATE | SWP_NOZORDER)
            if self.rect is None:
                u.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        self.rect = rect

    def close(self) -> None:
        if self.hwnd:
            _user32().DestroyWindow(self.hwnd)
            _CATCHERS.pop(self.hwnd, None)
        self.hwnd, self.rect, self.captured = None, None, False

    def _screen(self, hwnd: int, lparam: int) -> tuple[int, int]:
        x, y = ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short((lparam >> 16) & 0xFFFF).value
        pt = wt.POINT(x, y)
        _user32().ClientToScreen(hwnd, ctypes.byref(pt))
        return pt.x, pt.y

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        u = _user32()
        try:
            if msg == WM_MOUSEACTIVATE:
                return MA_NOACTIVATE  # (PhonyScreen's own window comes forward, not this one)
            if msg == WM_LBUTTONDOWN:
                u.SetCapture(hwnd)
                self.captured = True
                self.on_mouse("down", *self._screen(hwnd, lparam))
                return 0
            if msg == WM_MOUSEMOVE and self.captured:
                self.on_mouse("move", *self._screen(hwnd, lparam))
                return 0
            if msg == WM_LBUTTONUP and self.captured:
                self.captured = False
                u.ReleaseCapture()
                self.on_mouse("up", *self._screen(hwnd, lparam))
                return 0
            if msg == WM_CAPTURECHANGED:
                self.captured = False
        except Exception:  # noqa: BLE001 - a callback error mustn't unwind through Windows
            import logging

            logging.getLogger(__name__).exception("pill catch: handling a mouse message failed")
        return u.DefWindowProcW(hwnd, msg, wparam, lparam)
