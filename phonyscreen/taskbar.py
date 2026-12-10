"""Where PhonyScreen's tray icon is, for the tray animation (minimize.py) to fly into.

Windows gives the rect of our own tray icon (``Shell_NotifyIconGetRect``, asked by tray.py). Here:
which taskbar it is on and on which side of its monitor (the Genie pours towards that edge), and a
stand-in when the icon has no rect (it sits in the hidden icons, behind the ^ arrow): the start of
the notification area, where the arrow is.

Until v0.2.2 this module found the taskbar BUTTON in a screen capture of the taskbar, for a Scale /
Genie minimize; it once matched our own tray icon instead (same picture). Minimizing uses Windows'
own animation now (owner, 2026-12-10).
"""

from __future__ import annotations

import contextlib
import sys
from dataclasses import dataclass
from typing import Optional

Rect = tuple[int, int, int, int]  # left, top, right, bottom


@dataclass(frozen=True)
class Target:
    rect: Rect  # where the icon is (screen pixels)
    side: str  # which edge of its monitor the taskbar is on
    found: bool  # True: Windows said where the icon is; False: a stand-in


def side_of(bar: Rect, monitor: Rect) -> str:
    bw, bh = bar[2] - bar[0], bar[3] - bar[1]
    if bw >= bh:  # horizontal
        return "top" if abs(bar[1] - monitor[1]) < abs(monitor[3] - bar[3]) else "bottom"
    return "left" if abs(bar[0] - monitor[0]) < abs(monitor[2] - bar[2]) else "right"


def _overlap(a: Rect, b: Rect) -> int:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def icon_square(button: Rect) -> Rect:
    """The icon in its tray button: Windows gives the whole button (48 x 72 px at 150 % on Windows 11,
    measured 2026-12-10), the picture is half its short side, in the middle."""
    w, h = button[2] - button[0], button[3] - button[1]
    s = max(16, min(w, h) // 2) if min(w, h) >= 32 else min(w, h)
    cx, cy = (button[0] + button[2]) // 2, (button[1] + button[3]) // 2
    return (cx - s // 2, cy - s // 2, cx - s // 2 + s, cy - s // 2 + s)


def arrow_rect(notify: Rect, side: str, icon: int) -> Rect:
    """Where the ^ arrow of the hidden icons is: the start of the notification area."""
    if side in ("bottom", "top"):
        cy = (notify[1] + notify[3]) // 2
        return (notify[0], cy - icon // 2, notify[0] + icon, cy + icon // 2)
    cx = (notify[0] + notify[2]) // 2
    return (cx - icon // 2, notify[1], cx + icon // 2, notify[1] + icon)


def tray_target(icon: Optional[Rect], bars: list[Rect], notify_areas: list[Rect],
                monitor_of, scale_of=lambda r: 1.0) -> Optional[Target]:
    """The animation's target: our tray icon (``icon``, from Windows) on its taskbar, else the ^ arrow
    of the main taskbar's notification area. ``monitor_of(rect)`` gives the monitor showing a rect."""
    if icon is not None and icon[2] > icon[0] and icon[3] > icon[1]:
        bar = next((b for b in bars if _overlap(b, icon) > 0), None)
        side = side_of(bar, monitor_of(bar)) if bar else "bottom"
        return Target(icon_square(icon), side, True)
    if not bars or not notify_areas:
        return None
    bar = bars[0]  # the main taskbar holds the notification area
    notify = next((n for n in notify_areas if _overlap(n, bar) > 0), None)
    if notify is None:
        return None
    side = side_of(bar, monitor_of(bar))
    return Target(arrow_rect(notify, side, round(24 * scale_of(bar))), side, False)


# -- Windows ---------------------------------------------------------------------------------------
def _windows(parent_class: Optional[str], cls: str) -> list[Rect]:
    """Rects of the top-level windows of class ``cls`` (``parent_class`` None), or of such children
    of every top-level ``parent_class`` window."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.WinDLL("user32")
    u32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
    u32.FindWindowExW.restype = wintypes.HWND
    u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    parents = [None]
    if parent_class:
        parents, h = [], None
        while True:
            h = u32.FindWindowExW(None, h, parent_class, None)
            if not h:
                break
            parents.append(h)
    out: list[Rect] = []
    for parent in parents:
        h = None
        while True:
            h = u32.FindWindowExW(parent, h, cls, None)
            if not h:
                break
            r = wintypes.RECT()
            if u32.GetWindowRect(h, ctypes.byref(r)) and r.right > r.left and r.bottom > r.top:
                out.append((r.left, r.top, r.right, r.bottom))
    return out


def _monitor_of(rect: Rect) -> tuple[Rect, float]:
    """The monitor showing most of ``rect`` and its scaling."""
    if sys.platform != "win32":
        return (0, 0, 1920, 1080), 1.0
    import ctypes
    from ctypes import wintypes

    from phonyscreen.winwindow import MONITORINFO

    u32 = ctypes.WinDLL("user32")
    u32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
    u32.MonitorFromRect.restype = wintypes.HMONITOR
    u32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    r = wintypes.RECT(*rect)
    mon = u32.MonitorFromRect(ctypes.byref(r), 2)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    u32.GetMonitorInfoW(mon, ctypes.byref(mi))
    scale = 1.0
    with contextlib.suppress(Exception):
        x, y = wintypes.UINT(), wintypes.UINT()
        if ctypes.WinDLL("shcore").GetDpiForMonitor(mon, 0, ctypes.byref(x), ctypes.byref(y)) == 0:
            scale = x.value / 96
    m = mi.rcMonitor
    return (m.left, m.top, m.right, m.bottom), scale


def locate_tray(icon: Optional[Rect]) -> Optional[Target]:
    """``tray_target`` with this PC's taskbars."""
    bars = _windows(None, "Shell_TrayWnd") + _windows(None, "Shell_SecondaryTrayWnd")
    notify = [r for parent in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd") for r in _windows(parent, "TrayNotifyWnd")]
    return tray_target(icon, bars, notify, lambda r: _monitor_of(r)[0], lambda r: _monitor_of(r)[1])
