"""The corner window for PhonyScreen's own notification cards (v0.4, style "cards" / "mixed").

An always-on-top layered window that never takes the focus (WS_EX_NOACTIVATE, a tool window: no taskbar
button), on a thread of its own with its message loop, like ``tray.py``. The window thread of the viewer
draws the cards (pygame, the same fonts as the rest of the app) and hands over a premultiplied BGRA
picture with where it goes and its hit rectangles; this thread shows it (UpdateLayeredWindow) and
reports mouse moves and clicks: ``on_event(kind, target)`` with kind "hover" / "click" and target the
hit's name (or None), called on this thread.
"""

from __future__ import annotations

import ctypes
import logging
import threading
from ctypes import wintypes as wt
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
WM_CLOSE, WM_MOUSEMOVE, WM_LBUTTONUP, WM_MOUSELEAVE, WM_MOUSEACTIVATE, WM_SETCURSOR = 0x10, 0x200, 0x202, 0x2A3, 0x21, 0x20
WM_APP_SHOW, WM_APP_HIDE = 0x8000 + 21, 0x8000 + 22
MA_NOACTIVATE = 3
WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_NOACTIVATE = 0x80000, 0x80, 0x8, 0x08000000
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
TME_LEAVE = 2
IDC_ARROW, IDC_HAND = 32512, 32649


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("dwFlags", wt.DWORD), ("hwndTrack", wt.HWND), ("dwHoverTime", wt.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


def _dlls() -> tuple[Any, Any, Any]:
    u = ctypes.WinDLL("user32", use_last_error=True)
    g = ctypes.WinDLL("gdi32")
    k = ctypes.WinDLL("kernel32")
    k.GetModuleHandleW.restype, k.GetModuleHandleW.argtypes = wt.HMODULE, [wt.LPCWSTR]
    u.DefWindowProcW.restype = LRESULT
    u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.RegisterClassW.restype, u.RegisterClassW.argtypes = wt.ATOM, [ctypes.POINTER(WNDCLASSW)]
    u.CreateWindowExW.restype = wt.HWND
    u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    u.DestroyWindow.argtypes = [wt.HWND]
    u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.PostQuitMessage.argtypes = [ctypes.c_int]
    u.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    u.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    u.DispatchMessageW.restype = LRESULT
    u.GetDC.argtypes, u.GetDC.restype = [wt.HWND], wt.HDC
    u.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    u.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE), wt.HDC,
                                      ctypes.POINTER(wt.POINT), wt.COLORREF, ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
    u.UpdateLayeredWindow.restype = wt.BOOL
    u.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
    u.LoadCursorW.argtypes, u.LoadCursorW.restype = [wt.HINSTANCE, ctypes.c_void_p], wt.HANDLE
    u.SetCursor.argtypes = [wt.HANDLE]
    u.SetWindowPos.argtypes = [wt.HWND, wt.HWND] + [ctypes.c_int] * 4 + [wt.UINT]
    g.CreateCompatibleDC.argtypes, g.CreateCompatibleDC.restype = [wt.HDC], wt.HDC
    g.DeleteDC.argtypes = [wt.HDC]
    g.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
    g.CreateDIBSection.restype = wt.HBITMAP
    g.SelectObject.argtypes, g.SelectObject.restype = [wt.HDC, wt.HGDIOBJ], wt.HGDIOBJ
    g.DeleteObject.argtypes = [wt.HGDIOBJ]
    return u, g, k


def hit_at(hits: list[tuple[tuple[int, int, int, int], str]], x: int, y: int) -> Optional[str]:
    """The name of the last (topmost) hit rectangle (x, y, w, h) under the point, in window pixels."""
    for (rx, ry, rw, rh), name in reversed(hits):
        if rx <= x < rx + rw and ry <= y < ry + rh:
            return name
    return None


class CardWindow:
    def __init__(self, on_event: Callable[[str, Optional[str]], None]) -> None:
        self.on_event = on_event
        self.hwnd: Optional[int] = None
        self.ok = False
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._frame: Optional[tuple[bytes, int, int, int, int]] = None  # bgra, w, h, x, y
        self._hits: list[tuple[tuple[int, int, int, int], str]] = []
        self._hover: Optional[str] = None
        self._tracking = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="cards")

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

    def show(self, premul_bgra: bytes, w: int, h: int, x: int, y: int,
             hits: list[tuple[tuple[int, int, int, int], str]]) -> None:
        """A new picture (premultiplied BGRA, top row first) at (x, y) on screen, with its hit rectangles."""
        with self._lock:
            self._frame = (premul_bgra, w, h, x, y)
            self._hits = list(hits)
        self._post(WM_APP_SHOW)

    def hide(self) -> None:
        with self._lock:
            self._frame = None
            self._hits = []
        self._post(WM_APP_HIDE)

    def _post(self, msg: int) -> None:
        if self.hwnd:
            u = ctypes.WinDLL("user32")
            u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            u.PostMessageW(self.hwnd, msg, 0, 0)

    # -- the thread ----------------------------------------------------------------------------------
    def _run(self) -> None:
        try:
            u, g, k = _dlls()
        except Exception as e:  # noqa: BLE001 - not Windows
            logger.info("cards off: %s", e)
            self._ready.set()
            return
        arrow, hand = u.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW)), u.LoadCursorW(None, ctypes.c_void_p(IDC_HAND))
        screen_dc = u.GetDC(None)
        mem_dc = g.CreateCompatibleDC(screen_dc)
        shown = False

        def paint(hwnd: int) -> None:
            nonlocal shown
            with self._lock:
                frame = self._frame
            if frame is None:
                u.ShowWindow(hwnd, SW_HIDE)
                shown = False
                return
            data, w, h, x, y = frame
            bmi = BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.biWidth, bmi.biHeight, bmi.biPlanes, bmi.biBitCount = w, -h, 1, 32
            bits = ctypes.c_void_p()
            bmp = g.CreateDIBSection(mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
            if not bmp:
                return
            ctypes.memmove(bits, data, w * h * 4)
            old = g.SelectObject(mem_dc, bmp)
            blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, per-pixel alpha
            u.UpdateLayeredWindow(hwnd, screen_dc, ctypes.byref(wt.POINT(x, y)), ctypes.byref(wt.SIZE(w, h)),
                                  mem_dc, ctypes.byref(wt.POINT(0, 0)), 0, ctypes.byref(blend), 2)  # ULW_ALPHA
            g.SelectObject(mem_dc, old)
            g.DeleteObject(bmp)
            if not shown:
                u.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                u.SetWindowPos(hwnd, wt.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # topmost, no size/move/activate
                shown = True

        def target(lparam: int) -> Optional[str]:
            x, y = ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short((lparam >> 16) & 0xFFFF).value
            with self._lock:
                return hit_at(self._hits, x, y)

        def proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            try:
                if msg == WM_MOUSEACTIVATE:
                    return MA_NOACTIVATE  # a click never takes the focus from what the user is doing
                if msg == WM_MOUSEMOVE:
                    if not self._tracking:
                        tme = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), TME_LEAVE, hwnd, 0)
                        u.TrackMouseEvent(ctypes.byref(tme))
                        self._tracking = True
                    t = target(lparam)
                    if t != self._hover:
                        self._hover = t
                        self.on_event("hover", t)
                    return 0
                if msg == WM_MOUSELEAVE:
                    self._tracking = False
                    self._hover = None
                    self.on_event("leave", None)
                    return 0
                if msg == WM_SETCURSOR:
                    u.SetCursor(hand if self._hover and ":" in self._hover else arrow)
                    return 1
                if msg == WM_LBUTTONUP:
                    self.on_event("click", target(lparam))
                    return 0
                if msg in (WM_APP_SHOW, WM_APP_HIDE):
                    paint(hwnd)
                    return 0
                if msg == WM_CLOSE:
                    u.DestroyWindow(hwnd)
                    u.PostQuitMessage(0)
                    return 0
            except Exception:  # noqa: BLE001
                logger.exception("cards: window message failed")
            return u.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._proc = WNDPROC(proc)  # kept referenced
        hinst = k.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = "PhonyScreenCards"
        u.RegisterClassW(ctypes.byref(wc))
        ex = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE
        self.hwnd = u.CreateWindowExW(ex, "PhonyScreenCards", "PhonyScreen notifications", WS_POPUP,
                                      0, 0, 1, 1, None, None, hinst, None)
        self.ok = bool(self.hwnd)
        self._ready.set()
        if not self.ok:
            logger.warning("cards: couldn't create the window (%d)", ctypes.get_last_error())
            return
        msg = wt.MSG()
        while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u.TranslateMessage(ctypes.byref(msg))
            u.DispatchMessageW(ctypes.byref(msg))
        g.DeleteDC(mem_dc)
        u.ReleaseDC(None, screen_dc)
        self.hwnd = None
