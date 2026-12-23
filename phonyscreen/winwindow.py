"""Win32 window helpers for the viewer: DPI, the monitor's work area and physical size, the cursor,
moving the window, and its shape. Every call has a full prototype on private WinDLL handles (a
truncated 64-bit handle once caused access violations). Off Windows, sensible defaults."""

from __future__ import annotations

import contextlib
import os
import sys
import threading
from typing import Any, Optional, Sequence

Rect = tuple[int, int, int, int]  # left, top, right, bottom

_user32 = _gdi32 = _shcore = None
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
                    ("ptMinPosition", wintypes.POINT), ("ptMaxPosition", wintypes.POINT),
                    ("rcNormalPosition", wintypes.RECT)]

    with contextlib.suppress(OSError):
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        _user32.GetDpiForWindow.argtypes = [wintypes.HWND]
        _user32.GetDpiForWindow.restype = wintypes.UINT
        _user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        _user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        _user32.MonitorFromPoint.restype = wintypes.HMONITOR
        _user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
        _user32.GetWindowPlacement.restype = wintypes.BOOL
        _user32.SetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(WINDOWPLACEMENT)]
        _user32.SetWindowPlacement.restype = wintypes.BOOL
        _user32.MonitorFromWindow.restype = wintypes.HMONITOR
        _user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
        _user32.GetMonitorInfoW.restype = wintypes.BOOL
        _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        _user32.GetWindowRect.restype = wintypes.BOOL
        _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        _user32.GetCursorPos.restype = wintypes.BOOL
        _user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                         ctypes.c_int, wintypes.UINT]
        _user32.SetWindowPos.restype = wintypes.BOOL
        _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        _user32.ShowWindow.restype = wintypes.BOOL
        _user32.IsWindowVisible.argtypes = [wintypes.HWND]
        _user32.IsWindowVisible.restype = wintypes.BOOL
        _user32.IsIconic.argtypes = [wintypes.HWND]
        _user32.IsIconic.restype = wintypes.BOOL
        _user32.GetForegroundWindow.argtypes = []
        _user32.GetForegroundWindow.restype = wintypes.HWND
        _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        _user32.SetForegroundWindow.restype = wintypes.BOOL
        _user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        _user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
        _user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
        _user32.SetWindowRgn.restype = ctypes.c_int
        _user32.ReleaseCapture.argtypes = []
        _user32.ReleaseCapture.restype = wintypes.BOOL
        _user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        _user32.SendMessageW.restype = wintypes.LPARAM
        _user32.ChangeWindowMessageFilterEx.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.DWORD, ctypes.c_void_p]
        _user32.ChangeWindowMessageFilterEx.restype = wintypes.BOOL
        _user32.WindowFromPoint.argtypes = [wintypes.POINT]
        _user32.WindowFromPoint.restype = wintypes.HWND
        _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        _user32.GetAncestor.restype = wintypes.HWND
        _user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        _user32.GetWindow.restype = wintypes.HWND
        _user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        _user32.ScreenToClient.restype = wintypes.BOOL
        _user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        _user32.ClientToScreen.restype = wintypes.BOOL
        _gdi32.CreateRoundRectRgn.argtypes = [ctypes.c_int] * 6
        _gdi32.CreateRoundRectRgn.restype = wintypes.HRGN
        _gdi32.CombineRgn.argtypes = [wintypes.HRGN, wintypes.HRGN, wintypes.HRGN, ctypes.c_int]
        _gdi32.CombineRgn.restype = ctypes.c_int
        _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        _gdi32.DeleteObject.restype = wintypes.BOOL
    with contextlib.suppress(OSError, AttributeError):
        _shcore = ctypes.WinDLL("shcore")
        _shcore.GetDpiForMonitor.argtypes = [wintypes.HMONITOR, ctypes.c_int, ctypes.POINTER(wintypes.UINT),
                                             ctypes.POINTER(wintypes.UINT)]
        _shcore.GetDpiForMonitor.restype = ctypes.c_long

MONITOR_DEFAULTTONEAREST = 2
MDT_RAW_DPI = 2
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
_dpi_mode: Optional[str] = None


def sdl_click_through() -> None:
    """Before pygame.init(): the click that brings a PhonyScreen window forward also does what it clicked
    (owner 2026-12-12: in mini mode beside another app, the X needed two clicks, the first only picked
    the window; the same for every button). SDL on Windows drops that click unless this hint is on."""
    os.environ.setdefault("SDL_MOUSE_FOCUS_CLICKTHROUGH", "1")


def make_dpi_aware() -> str:
    """Draw at the screen's real pixels in every PhonyScreen window: per-monitor DPI aware (V2),
    before any window exists. Without it Windows draws a window at 100 % and stretches the picture
    (blurry at 125 / 150 %): the setup window opened before the viewer set this (2026-12-02).
    Returns how it went ("per-monitor-v2", "per-monitor", "system", "already", "unavailable")."""
    global _dpi_mode
    if _dpi_mode is not None:
        return _dpi_mode
    mode = "unavailable"
    if sys.platform == "win32":
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        with contextlib.suppress(Exception):
            fn = user32.SetProcessDpiAwarenessContext
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = wintypes.BOOL
            if fn(ctypes.c_void_p(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)):
                mode = "per-monitor-v2"
            elif ctypes.get_last_error() == 5:  # ERROR_ACCESS_DENIED: set already (manifest or earlier call)
                mode = "already"
        if mode == "unavailable":
            with contextlib.suppress(Exception):
                shcore = ctypes.WinDLL("shcore")
                shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
                shcore.SetProcessDpiAwareness.restype = ctypes.c_long
                hr = shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE (Windows 8.1)
                mode = "per-monitor" if hr == 0 else "already" if hr == -2147024891 else mode
        if mode == "unavailable":
            with contextlib.suppress(Exception):
                user32.SetProcessDPIAware.restype = wintypes.BOOL
                if user32.SetProcessDPIAware():
                    mode = "system"
    _dpi_mode = mode
    return mode


def dpi(hwnd: Optional[int]) -> int:
    """The window's DPI (96 = 100 % Windows scaling)."""
    if _user32 is None or not hwnd:
        return 96
    with contextlib.suppress(Exception):
        return int(_user32.GetDpiForWindow(hwnd)) or 96
    return 96


def ui_scale(hwnd: Optional[int]) -> float:
    return dpi(hwnd) / 96.0


def _monitor_info(hwnd: Optional[int]) -> Optional["MONITORINFO"]:
    if _user32 is None or not hwnd:
        return None
    with contextlib.suppress(Exception):
        mon = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if mon and _user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return mi
    return None


def work_area(hwnd: Optional[int], fallback: tuple[int, int] = (1920, 1080)) -> Rect:
    """The monitor's area without the taskbar, in physical pixels (the viewer is per-monitor DPI aware)."""
    mi = _monitor_info(hwnd)
    if mi is None:
        return (0, 0, fallback[0], fallback[1])
    r = mi.rcWork
    return (r.left, r.top, r.right, r.bottom)


def raw_dpi(hwnd: Optional[int]) -> Optional[float]:
    """Physical pixels per inch of the window's monitor, from the size it reports (EDID); None if it
    doesn't report a believable one (projectors, some TVs and capture devices)."""
    if _user32 is None or _shcore is None or not hwnd:
        return None
    with contextlib.suppress(Exception):
        mon = _user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        x, y = wintypes.UINT(), wintypes.UINT()
        if _shcore.GetDpiForMonitor(mon, MDT_RAW_DPI, ctypes.byref(x), ctypes.byref(y)) == 0:
            v = (x.value + y.value) / 2
            if 60 <= v <= 700:
                return float(v)
    return None


def window_rect(hwnd: Optional[int]) -> Optional[Rect]:
    if _user32 is None or not hwnd:
        return None
    with contextlib.suppress(Exception):
        r = wintypes.RECT()
        if _user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return (r.left, r.top, r.right, r.bottom)
    return None


def set_topmost(hwnd: Optional[int], on: bool) -> bool:
    """Keep the window above all others (or not). Needs the prototypes: through ``ctypes.windll`` the
    call failed silently (HWND_TOPMOST is the pointer -1; tested 2026-12-09)."""
    if _user32 is None or not hwnd:
        return False
    with contextlib.suppress(Exception):
        after = wintypes.HWND(-1 if on else -2)  # HWND_TOPMOST / HWND_NOTOPMOST
        return bool(_user32.SetWindowPos(hwnd, after, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0010))  # NOMOVE|NOSIZE|NOACTIVATE
    return False


def allow_drops(hwnd: Optional[int]) -> bool:
    """Let file drops from Explorer reach an elevated window: PhonyScreen runs as admin, Explorer
    doesn't, and Windows (UIPI) filters the drop's messages from a lower-privileged process."""
    if _user32 is None or not hwnd:
        return False
    ok = True
    with contextlib.suppress(Exception):
        for msg in (0x0233, 0x004A, 0x0049):  # WM_DROPFILES, WM_COPYDATA, WM_COPYGLOBALDATA
            ok = bool(_user32.ChangeWindowMessageFilterEx(hwnd, msg, 1, None)) and ok  # MSGFLT_ALLOW
        return ok
    return False


def is_topmost(hwnd: Optional[int]) -> Optional[bool]:
    if _user32 is None or not hwnd:
        return None
    with contextlib.suppress(Exception):
        return bool(_user32.GetWindowLongPtrW(hwnd, -20) & 0x8)  # GWL_EXSTYLE, WS_EX_TOPMOST
    return None


def cursor_pos() -> Optional[tuple[int, int]]:
    if _user32 is None:
        return None
    with contextlib.suppress(Exception):
        p = wintypes.POINT()
        if _user32.GetCursorPos(ctypes.byref(p)):
            return (p.x, p.y)
    return None


def is_above(other: int, hwnd: int, limit: int = 4096) -> bool:
    """Is window ``other`` above ``hwnd`` (nearer the top of the z-order)?"""
    if _user32 is None:
        return False
    with contextlib.suppress(Exception):
        w = hwnd
        for _ in range(limit):
            w = _user32.GetWindow(w, 3)  # GW_HWNDPREV: the next one up
            if not w:
                return False
            if w == other:
                return True
    return False


def pointer_client(hwnd: Optional[int], also: tuple = ()) -> Optional[tuple[int, int, bool]]:
    """The pointer in ``hwnd``'s client coordinates, and whether nothing covers ``hwnd`` there: the window under it
    is ours (or one of ``also``: the pill's click catcher), or one below ours (a spot outside our window's shape,
    such as the pill's place while it has faded away: v0.7 R7). None off Windows or when it can't be read."""
    if _user32 is None or not hwnd:
        return None
    with contextlib.suppress(Exception):
        p = wintypes.POINT()
        if not _user32.GetCursorPos(ctypes.byref(p)):
            return None
        under = _user32.WindowFromPoint(p)
        root = (_user32.GetAncestor(under, 2) or under) if under else None  # GA_ROOT
        clear = root is None or root == hwnd or root in also or not is_above(root, hwnd)
        if not _user32.ScreenToClient(hwnd, ctypes.byref(p)):
            return None
        return p.x, p.y, clear
    return None


def screen_to_client(hwnd: Optional[int], x: int, y: int) -> Optional[tuple[int, int]]:
    if _user32 is None or not hwnd:
        return None
    with contextlib.suppress(Exception):
        p = wintypes.POINT(x, y)
        if _user32.ScreenToClient(hwnd, ctypes.byref(p)):
            return p.x, p.y
    return None


def client_to_screen(hwnd: Optional[int], x: int, y: int) -> Optional[tuple[int, int]]:
    if _user32 is None or not hwnd:
        return None
    with contextlib.suppress(Exception):
        p = wintypes.POINT(x, y)
        if _user32.ClientToScreen(hwnd, ctypes.byref(p)):
            return p.x, p.y
    return None


def bring_forward(hwnd: Optional[int]) -> None:
    """In front and active (allowed: the user just clicked a window of this process)."""
    if _user32 is not None and hwnd:
        with contextlib.suppress(Exception):
            _user32.SetForegroundWindow(hwnd)


def is_foreground(hwnd: Optional[int]) -> Optional[bool]:
    """Our window is the one in front (it has the keyboard); None: can't tell."""
    if _user32 is None or not hwnd:
        return None
    with contextlib.suppress(Exception):
        return _user32.GetForegroundWindow() == hwnd
    return None


def enable(hwnd: Optional[int]) -> None:
    """Our window takes input again. Windows' own dialogs switch their owner off; one that closes while the owner is still
    off leaves some other window in front (measured 2026-12-23)."""
    if _user32 is not None and hwnd:
        with contextlib.suppress(Exception):
            _user32.EnableWindow(wintypes.HWND(hwnd), True)


HELD = threading.Event()  # our window is on but must not react (``hold_ready``): Windows Hello's dialog is in front of it
_HOLD_PROC: list = []  # (kept: Windows calls it)


def hold_ready(hwnd: Optional[int]) -> None:
    """While ``HELD`` is set, a click or a touch on our window neither brings it to the front nor does anything. From the
    window's own thread, once per window. Needed because our window is switched on again while Windows' dialog is still up
    (hello.py): only then does Windows go straight back to it."""
    if _user32 is None or not hwnd:
        return
    with contextlib.suppress(Exception):
        c32 = ctypes.WinDLL("comctl32")
        proto = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                   ctypes.c_size_t, ctypes.c_size_t)
        c32.SetWindowSubclass.argtypes = [wintypes.HWND, proto, ctypes.c_size_t, ctypes.c_size_t]
        c32.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        c32.DefSubclassProc.restype = ctypes.c_ssize_t
        if not _HOLD_PROC:
            @proto
            def proc(h, msg, wp, lp, uid, ref):  # noqa: ANN001
                if msg == 0x0021 and HELD.is_set():  # WM_MOUSEACTIVATE
                    return 4  # MA_NOACTIVATEANDEAT
                if msg == 0x024B and HELD.is_set():  # WM_POINTERACTIVATE (touch, pen)
                    return 3  # PA_NOACTIVATE
                return c32.DefSubclassProc(h, msg, wp, lp)

            _HOLD_PROC.append(proc)
        c32.SetWindowSubclass(hwnd, _HOLD_PROC[0], 0x5054, 0)


def is_enabled(hwnd: Optional[int]) -> bool:
    if _user32 is None or not hwnd:
        return True
    with contextlib.suppress(Exception):
        return bool(_user32.IsWindowEnabled(wintypes.HWND(hwnd)))
    return True


def take_front(hwnd: Optional[int]) -> bool:
    """Our window to the front although another program's is there. Windows refuses ``SetForegroundWindow`` then, unless our
    input is joined with that window's for the moment. Only for a front we just lost to nobody's choice (hello.py)."""
    if _user32 is None or not hwnd:
        return False
    with contextlib.suppress(Exception):
        front = _user32.GetForegroundWindow()
        its = _user32.GetWindowThreadProcessId(wintypes.HWND(front), None) if front else 0
        # our window's thread, and this one (hello.py's own has no window: alone, Windows ignores it)
        threads = {_user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), None),
                   ctypes.WinDLL("kernel32").GetCurrentThreadId()} - {0, its}
        joined = [t for t in threads if its and _user32.AttachThreadInput(t, its, True)]
        try:
            _user32.SetForegroundWindow(hwnd)
        finally:
            for t in joined:
                _user32.AttachThreadInput(t, its, False)
        return bool(_user32.GetForegroundWindow() == hwnd)
    return False


def is_shown(hwnd: Optional[int]) -> bool:
    """Visible, not minimized and in front: what the show / hide hotkey hides (anything else, it shows)."""
    if _user32 is None or not hwnd:
        return True
    with contextlib.suppress(Exception):
        return bool(_user32.IsWindowVisible(hwnd)) and not _user32.IsIconic(hwnd) and _user32.GetForegroundWindow() == hwnd
    return True


def is_minimized(hwnd: Optional[int]) -> bool:
    """Minimized to the taskbar (False when unknown). pygame's ``set_mode`` on a minimized window gives a surface
    the minimized window's size (237 x 39 at 150 %), and Windows restores the size from before (2026-12-15)."""
    if _user32 is None or not hwnd:
        return False
    with contextlib.suppress(Exception):
        return bool(_user32.IsIconic(hwnd))
    return False


def is_on_screen(hwnd: Optional[int]) -> bool:
    """Visible and not minimized, in front or not (a click on the tray icon gives the taskbar the foreground)."""
    if _user32 is None or not hwnd:
        return True
    with contextlib.suppress(Exception):
        return bool(_user32.IsWindowVisible(hwnd)) and not _user32.IsIconic(hwnd)
    return True


def hide_window(hwnd: Optional[int]) -> None:
    if _user32 is not None and hwnd:
        with contextlib.suppress(Exception):
            _user32.ShowWindow(hwnd, 0)  # SW_HIDE: no taskbar button either


def show_window(hwnd: Optional[int]) -> None:
    """Back from the tray (or from behind other windows): shown and in front. A minimized window is
    restored, so the minimize animation's restore path reveals it as usual."""
    if _user32 is None or not hwnd:
        return
    with contextlib.suppress(Exception):
        if _user32.IsIconic(hwnd):
            _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        else:
            _user32.ShowWindow(hwnd, 5)  # SW_SHOW
        _user32.SetForegroundWindow(hwnd)  # allowed: the hotkey / tray click gave this process the foreground


def _workspace_offset() -> tuple[int, int]:
    """Where workspace coordinates (a window placement's) start in screen coordinates: the primary monitor's work
    area (they differ only with a taskbar at its top or left)."""
    with contextlib.suppress(Exception):
        mon = _user32.MonitorFromPoint(wintypes.POINT(0, 0), 1)  # MONITOR_DEFAULTTOPRIMARY
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if mon and _user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return mi.rcWork.left - mi.rcMonitor.left, mi.rcWork.top - mi.rcMonitor.top
    return 0, 0


def restored_rect(hwnd: Optional[int]) -> Optional[Rect]:
    """Where a minimized window comes back to (screen coordinates; its own rect while not minimized)."""
    if _user32 is None or not hwnd:
        return None
    with contextlib.suppress(Exception):
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        if _user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
            dx, dy = _workspace_offset()
            r = wp.rcNormalPosition
            return (r.left + dx, r.top + dy, r.right + dx, r.bottom + dy)
    return None


def set_restored_rect(hwnd: Optional[int], x: int, y: int, w: int, h: int) -> bool:
    """While minimized: the size and place it comes back to (Windows' restore animation then opens to it), without
    showing it. pygame can't resize a minimized window: its set_mode gives a surface the minimized window's size
    (2026-12-15)."""
    if _user32 is None or not hwnd:
        return False
    with contextlib.suppress(Exception):
        if not _user32.IsWindowVisible(hwnd):  # SetWindowPlacement can show a hidden window (hidden in the tray)
            return False
        wp = WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(WINDOWPLACEMENT)
        if not _user32.GetWindowPlacement(hwnd, ctypes.byref(wp)):
            return False
        dx, dy = _workspace_offset()
        wp.rcNormalPosition = wintypes.RECT(int(x) - dx, int(y) - dy, int(x + w) - dx, int(y + h) - dy)
        wp.flags = 0
        if _user32.IsIconic(hwnd):
            # minimized, and never activated: GetWindowPlacement reports SW_SHOWMINIMIZED, which Windows defines as
            # activating; SW_SHOWMINNOACTIVE is documented not to (review of #233: typing elsewhere goes on)
            wp.showCmd = 7
        return bool(_user32.SetWindowPlacement(hwnd, ctypes.byref(wp)))
    return False


def move_window(hwnd: Optional[int], x: int, y: int) -> None:
    if _user32 is None or not hwnd:
        return
    with contextlib.suppress(Exception):
        # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
        _user32.SetWindowPos(hwnd, None, int(x), int(y), 0, 0, 0x0001 | 0x0004 | 0x0010)


def start_drag(hwnd: Optional[int]) -> None:
    """Let Windows move the window with the mouse (as if its title bar were pressed)."""
    if _user32 is None or not hwnd:
        return
    with contextlib.suppress(Exception):
        _user32.ReleaseCapture()
        _user32.SendMessageW(hwnd, 0xA1, 2, 0)  # WM_NCLBUTTONDOWN, HTCAPTION


def _region_of(rects: Sequence[tuple[int, int, int, int]]) -> Any:
    """A region out of plain rectangles (x, y, w, h), one call (``ExtCreateRegion``)."""
    n = len(rects)
    data = (wintypes.LONG * (8 + 4 * n))()  # RGNDATAHEADER: its size, RDH_RECTANGLES, how many, their size, the bounds
    data[0], data[1], data[2], data[3] = 32, 1, n, 16 * n
    data[4:8] = [min(r[0] for r in rects), min(r[1] for r in rects), max(r[0] + r[2] for r in rects),
                 max(r[1] + r[3] for r in rects)]
    data[8:] = [v for x, y, w, h in rects for v in (x, y, x + w, y + h)]
    _gdi32.ExtCreateRegion.restype = wintypes.HRGN
    _gdi32.ExtCreateRegion.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
    return _gdi32.ExtCreateRegion(None, ctypes.sizeof(data), data)


def set_shape(hwnd: Optional[int], rects: list[tuple[int, int, int, int, int]],
              pixels: Sequence[tuple[int, int, int, int]] = ()) -> None:
    """Window shape = the union of rounded rectangles (x, y, w, h, corner diameter) and of ``pixels``, plain rectangles
    (x, y, w, h): the phone, whose corners aren't quarter circles (phoneshape.spans)."""
    if _user32 is None or _gdi32 is None or not hwnd or not (rects or pixels):
        return
    with contextlib.suppress(Exception):
        region = _region_of(pixels) if pixels else None
        for x, y, w, h, d in rects:
            r = _gdi32.CreateRoundRectRgn(x, y, x + w + 1, y + h + 1, d, d)
            if region is None:
                region = r
            else:
                _gdi32.CombineRgn(region, region, r, 2)  # RGN_OR
                _gdi32.DeleteObject(r)
        _user32.SetWindowRgn(hwnd, region, True)  # Windows now owns the region


class EventWaiter:
    """``wait(ms)``: the window loop's wait for events, without pygame's polling (optimizations, 2026-12-11).

    pygame 2.6's ``event.wait(timeout)`` checks for events and sleeps 1 ms in a loop: an empty window
    took ~1.8 % of a core and woke the CPU ~1000 times a second (measured on the owner's PC), which keeps
    it out of its deeper idle states. Here the thread blocks in ``MsgWaitForMultipleObjectsEx`` until a
    window message arrives (input, painting, a drop) or another thread posts a pygame event: every
    ``pygame.event.post`` also sets our wake-up event (wrapped once per process). A posted event wakes
    the loop within ~0.5 ms. Elsewhere, or if Windows refuses: pygame's own wait."""

    _wake = None  # the process's wake-up event (one: pygame.event.post is wrapped once)

    def __init__(self) -> None:
        self.ok = False
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes

            import pygame

            k = ctypes.WinDLL("kernel32", use_last_error=True)
            u = ctypes.WinDLL("user32", use_last_error=True)
            u.MsgWaitForMultipleObjectsEx.argtypes = [wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE),
                                                      wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
            u.MsgWaitForMultipleObjectsEx.restype = wintypes.DWORD
            k.SetEvent.argtypes = [wintypes.HANDLE]
            k.SetEvent.restype = wintypes.BOOL
            if EventWaiter._wake is None:
                k.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
                k.CreateEventW.restype = wintypes.HANDLE
                wake = k.CreateEventW(None, False, False, None)  # auto-reset
                if not wake:
                    return
                EventWaiter._wake = wake
                post = pygame.event.post

                def post_and_wake(event: "pygame.event.Event") -> bool:
                    try:
                        return post(event)
                    finally:
                        k.SetEvent(wake)

                post_and_wake.__wrapped__ = post  # type: ignore[attr-defined]
                pygame.event.post = post_and_wake
            self._msgwait = u.MsgWaitForMultipleObjectsEx
            self._handles = (wintypes.HANDLE * 1)(EventWaiter._wake)
            self.ok = True
        except Exception:  # noqa: BLE001 - pygame's own wait then
            self.ok = False

    def wait(self, ms: int) -> list:
        """The events there are, waiting up to ``ms`` for one (an empty list after a timeout)."""
        import pygame

        events = pygame.event.get()
        if events or not self.ok:
            if not events:
                ev = pygame.event.wait(ms)
                return [ev] + pygame.event.get() if ev.type != pygame.NOEVENT else pygame.event.get()
            return events
        import time

        deadline = time.perf_counter() + max(0, int(ms)) / 1000
        stuck = 0
        while True:
            left = max(0, int((deadline - time.perf_counter()) * 1000))
            # QS_ALLINPUT; MWMO_INPUTAVAILABLE: also input that is queued but was already seen
            r = self._msgwait(1, self._handles, left, 0x04FF, 0x0004)
            events = pygame.event.get()
            if events or r not in (0, 1) or left == 0:  # an event, the timeout (0x102) or an error
                return events
            if r == 0:  # our wake-up, set by a post whose event was already taken: wait on
                continue
            # A window message that gave SDL no event. SDL takes every message of the thread when it pumps,
            # so normally there is none left; but with no SDL window (the tests' dummy driver) nobody takes
            # them, and the wait would return at once, again and again (2026-12-11, GitHub's x64 runner).
            # Dispatch them here and wait for the rest of the time; never spin.
            if self._drain() == 0:
                stuck += 1
                if stuck >= 3:
                    ev = pygame.event.wait(max(1, left))
                    return [ev] + pygame.event.get() if ev.type != pygame.NOEVENT else pygame.event.get()

    def _drain(self) -> int:
        """Dispatch the thread's waiting window messages (at most 200); how many there were."""
        import ctypes
        from ctypes import wintypes

        if not hasattr(self, "_peek"):
            u = ctypes.WinDLL("user32", use_last_error=True)
            u.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
                                       wintypes.UINT]
            u.PeekMessageW.restype = wintypes.BOOL
            u.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
            u.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
            u.DispatchMessageW.restype = ctypes.c_ssize_t
            self._peek, self._translate, self._dispatch = u.PeekMessageW, u.TranslateMessage, u.DispatchMessageW
        msg = wintypes.MSG()
        n = 0
        while n < 200 and self._peek(ctypes.byref(msg), None, 0, 0, 0x0001):  # PM_REMOVE
            self._translate(ctypes.byref(msg))
            self._dispatch(ctypes.byref(msg))
            n += 1
        return n
