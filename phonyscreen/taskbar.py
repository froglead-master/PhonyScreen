"""Where PhonyScreen's taskbar button is, for the minimize animation to fly into.

Windows doesn't tell other programs where a window's taskbar button is, so:
1. Find the taskbar that shows our button: the one on the window's monitor (Windows 11 / 10 put
   one on every monitor when "Show my taskbar on all displays" is on), else the main one.
2. Find our icon on it: a screen capture of the taskbar, matched against the app icon at the sizes
   a taskbar uses (masked sum of squared differences via FFT, a few ms per size). Runs on a
   thread and is cached; the animation never waits for it. The notification area is left out:
   PhonyScreen's own tray icon is the same picture, and until 2026-12-10 the minimize animation
   flew into it next to the clock (owner). Larger sizes are tried first (a taskbar button is
   bigger than a tray icon), the first good match wins.
3. If the icon isn't found (hidden, grouped, unusual theme): the point of the taskbar nearest the
   window, or its middle for a centered Windows 11 taskbar.
The taskbar can be on any side; ``side`` says which ("bottom", "top", "left", "right").
"""

from __future__ import annotations

import contextlib
import logging
import sys
import threading
from dataclasses import dataclass
from typing import Optional

logger = logging.getLogger(__name__)

Rect = tuple[int, int, int, int]  # left, top, right, bottom


@dataclass(frozen=True)
class Target:
    rect: Rect  # where the icon is (screen pixels)
    side: str  # which edge of its monitor the taskbar is on
    found: bool  # True: our icon was seen there; False: a best guess


def side_of(bar: Rect, monitor: Rect) -> str:
    bw, bh = bar[2] - bar[0], bar[3] - bar[1]
    if bw >= bh:  # horizontal
        return "top" if abs(bar[1] - monitor[1]) < abs(monitor[3] - bar[3]) else "bottom"
    return "left" if abs(bar[0] - monitor[0]) < abs(monitor[2] - bar[2]) else "right"


def guess(bar: Rect, side: str, window: Rect, centered: bool, icon: int) -> Rect:
    """Where our button probably is when the icon can't be seen."""
    wx, wy = (window[0] + window[2]) // 2, (window[1] + window[3]) // 2
    if side in ("bottom", "top"):
        x = (bar[0] + bar[2]) // 2 if centered else min(max(wx, bar[0] + icon), bar[2] - icon)
        y = (bar[1] + bar[3]) // 2
    else:
        y = min(max(wy, bar[1] + icon), bar[3] - icon)
        x = (bar[0] + bar[2]) // 2
    return (x - icon // 2, y - icon // 2, x + icon // 2, y + icon // 2)


def match(strip, templates: list) -> Optional[tuple[int, int, int, float]]:
    """Best (x, y, size, rms) of any RGBA template in an RGB strip (numpy arrays), on brightness,
    masked to the template's opaque pixels (the taskbar shows through the rest)."""
    import numpy as np

    img = strip[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    H, W = img.shape
    best = None
    ffts: dict = {}
    for tpl in templates:
        th, tw = tpl.shape[:2]
        if th > H or tw > W:
            continue
        m = (tpl[..., 3] > 160).astype(np.float32)
        n = float(m.sum())
        if n < 20:
            continue
        shape = (H + th, W + tw)
        if shape not in ffts:
            ffts[shape] = (np.fft.rfft2(img, shape), np.fft.rfft2(img ** 2, shape))
        fi, fi2 = ffts[shape]
        t = (tpl[..., :3].astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)) * m
        sum_i2 = np.fft.irfft2(fi2 * np.fft.rfft2(m[::-1, ::-1], shape), shape)[th - 1:H, tw - 1:W]
        cross = np.fft.irfft2(fi * np.fft.rfft2(t[::-1, ::-1], shape), shape)[th - 1:H, tw - 1:W]
        ssd = sum_i2 - 2 * cross + float((t ** 2).sum())
        y, x = np.unravel_index(np.argmin(ssd), ssd.shape)
        rms = float(np.sqrt(max(0.0, float(ssd[y, x])) / n))
        if best is None or rms < best[3]:
            best = (int(x), int(y), tw, rms)
    return best


MATCH_RMS = 30.0  # accept the icon if its brightness differs by at most this much on average


def find_icon(strip, sizes: list[int], hide: list[Rect] = ()) -> Optional[tuple[int, int, int, float]]:
    """Our icon in a taskbar capture: ``hide`` (rects in the strip, the notification area) is blanked
    first; sizes are tried largest first and the first match within MATCH_RMS wins."""
    import numpy as np

    strip = np.array(strip[..., :3], copy=True)
    if hide:
        bg = np.median(strip.reshape(-1, 3), axis=0).astype(strip.dtype)
        for x0, y0, x1, y1 in hide:
            strip[max(0, y0):max(0, y1), max(0, x0):max(0, x1)] = bg
    best = None
    for s in sorted(set(sizes), reverse=True):
        m = match(strip, icon_templates([s]))
        if m is not None and m[3] <= MATCH_RMS:
            return m
        if m is not None and (best is None or m[3] < best[3]):
            best = m
    return best


def icon_templates(sizes: list[int]) -> list:
    import numpy as np

    from phonyscreen import appicon

    out = []
    for s in sizes:
        out.append(np.asarray(appicon.render(s).convert("RGBA")))
        out.append(np.asarray(appicon.render(64).convert("RGBA").resize((s, s), 1)))  # a downscaled big icon
    return out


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


def _taskbars() -> list[Rect]:
    return _windows(None, "Shell_TrayWnd") + _windows(None, "Shell_SecondaryTrayWnd")


def _notify_areas() -> list[Rect]:
    """The notification areas (tray icons and clock) of every taskbar."""
    return [r for parent in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd") for r in _windows(parent, "TrayNotifyWnd")]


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


def _centered() -> bool:
    """Windows 11 centers taskbar icons unless "Taskbar alignment" is Left."""
    if sys.platform != "win32" or sys.getwindowsversion().build < 22000:
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced") as k:
            return int(winreg.QueryValueEx(k, "TaskbarAl")[0]) != 0
    except OSError:
        return True


def _overlap(a: Rect, b: Rect) -> int:
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))


def locate(window: Rect, look: bool = True) -> Optional[Target]:
    """Our taskbar button's rect for a window at ``window`` (screen pixels)."""
    bars = _taskbars()
    if not bars:
        return None
    wmon, _ = _monitor_of(window)
    on_ours = [b for b in bars if _overlap(b, wmon) > 0]
    bar = on_ours[0] if on_ours else bars[0]  # the first Shell_TrayWnd is the main taskbar
    bmon, scale = _monitor_of(bar)
    side = side_of(bar, bmon)
    bar = (max(bar[0], bmon[0]), max(bar[1], bmon[1]), min(bar[2], bmon[2]), min(bar[3], bmon[3]))  # auto-hide: the visible part
    icon = round(24 * scale)
    if look and (bar[2] - bar[0]) > 8 and (bar[3] - bar[1]) > 8:
        try:
            import numpy as np
            from PIL import ImageGrab

            strip = np.asarray(ImageGrab.grab(bbox=bar, all_screens=True).convert("RGB"))
            sizes = sorted({round(s * scale) for s in (16, 24, 32)})  # small / Windows 11 / Windows 10 large
            hide = [(n[0] - bar[0], n[1] - bar[1], n[2] - bar[0], n[3] - bar[1])
                    for n in _notify_areas() if _overlap(n, bar) > 0]
            best = find_icon(strip, sizes, hide)
            if best is not None and best[3] <= MATCH_RMS:
                x, y, s, rms = best
                logger.debug("taskbar icon found at %d,%d (%d px, rms %.1f)", bar[0] + x, bar[1] + y, s, rms)
                return Target((bar[0] + x, bar[1] + y, bar[0] + x + s, bar[1] + y + s), side, True)
            if best is not None:
                logger.debug("taskbar icon not found (best rms %.1f)", best[3])
        except Exception as e:  # a capture can fail (secure desktop, remote session): guess instead
            logger.debug("taskbar capture failed: %s", e)
    return Target(guess(bar, side, window, _centered(), icon), side, False)


class TargetCache:
    """Looks for the button on a thread; ``get`` returns the last answer at once (or a guess)."""

    def __init__(self) -> None:
        self._target: Optional[Target] = None
        self._busy = False
        self._lock = threading.Lock()

    def refresh(self, window: Rect) -> None:
        with self._lock:
            if self._busy:
                return
            self._busy = True

        def work() -> None:
            try:
                t = locate(window)
                if t is not None:
                    self._target = t
            finally:
                self._busy = False

        threading.Thread(target=work, daemon=True, name="taskbar-icon").start()

    def get(self, window: Rect) -> Optional[Target]:
        t = self._target
        if t is not None and t.found:
            return t
        return locate(window, look=False) or t
