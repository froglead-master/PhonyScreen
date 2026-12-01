"""Minimize and restore animations for the frameless, phone-shaped window.

Windows only animates minimizing for windows with a caption; ours has none (it's a shaped popup),
so it used to vanish at once. Effects (setting "minimize_effect"):
- "scale" (default, macOS "Scale"): the window shrinks smoothly into PhonyScreen's taskbar icon
  with a slight fade, ~250 ms; restoring plays it backwards.
- "genie" (macOS "Genie"): the window narrows towards the icon and pours into it.
- "windows": Windows' own animation, switched on by giving the window caption styles while
  WM_NCCALCSIZE keeps the frame invisible.
- "off": no animation.

The custom effects play in a click-through layered window that can be anywhere on screen (across
monitors, towards a taskbar on any side); the real window hides instantly underneath (alpha 0, then
minimized), so the video stream is never touched. Frames are paced by DwmFlush (the compositor's
refresh). Windows' "Animation effects" setting off -> no animation, as for other apps.
"""

from __future__ import annotations

import contextlib
import logging
import math
import sys
import time
from typing import Any, Callable, Optional

import pygame

from phonyscreen import taskbar

logger = logging.getLogger(__name__)

EFFECTS = ("scale", "genie", "windows", "off")
DURATION = 0.25  # seconds (scale)
GENIE_DURATION = 0.42  # the genie needs a little longer to read
Rect = tuple[int, int, int, int]


def ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def smoothstep(a: float, b: float, t: float) -> float:
    x = max(0.0, min(1.0, (t - a) / (b - a))) if b > a else float(t >= b)
    return x * x * (3 - 2 * x)


def fade_at(p: float) -> float:
    """Opacity at progress p (0 = window, 1 = in the icon): a slight fade near the end."""
    return 1.0 - 0.8 * smoothstep(0.55, 1.0, p)


def scale_rect(win: Rect, icon: Rect, p: float) -> Rect:
    """The window's rect at progress p of the scale effect: shrinks (keeping its shape) into the icon."""
    ww, wh = win[2] - win[0], win[3] - win[1]
    icx, icy = (icon[0] + icon[2]) / 2, (icon[1] + icon[3]) / 2
    isz = max(8, icon[2] - icon[0])
    k_end = min(1.0, isz * 1.4 / max(1, max(ww, wh)))
    e = ease_in_out(p)
    k = 1 + (k_end - 1) * e
    cx = (win[0] + win[2]) / 2 + (icx - (win[0] + win[2]) / 2) * e
    cy = (win[1] + win[3]) / 2 + (icy - (win[1] + win[3]) / 2) * e
    w, h = max(1, round(ww * k)), max(1, round(wh * k))
    return (round(cx - w / 2), round(cy - h / 2), round(cx - w / 2) + w, round(cy - h / 2) + h)


# -- genie -----------------------------------------------------------------------------------------
def _rect_to_canonical(r: Rect, side: str) -> Rect:
    """Coordinates turned so the taskbar is BELOW (rows run towards it)."""
    if side == "bottom":
        return r
    if side == "top":
        return (r[0], -r[3], r[2], -r[1])
    if side == "right":
        return (r[1], r[0], r[3], r[2])
    return (r[1], -r[2], r[3], -r[0])  # left


def _rect_from_canonical(r: Rect, side: str) -> Rect:
    x0, y0, x1, y1 = r
    if side == "bottom":
        return r
    if side == "top":
        return (x0, -y1, x1, -y0)
    if side == "right":
        return (y0, x0, y1, x1)
    return (-y1, x0, -y0, x1)  # left


def _transpose(s: pygame.Surface) -> pygame.Surface:
    return pygame.transform.flip(pygame.transform.rotate(s, 90), False, True)


def surface_to_canonical(s: pygame.Surface, side: str) -> pygame.Surface:
    if side == "top":
        return pygame.transform.flip(s, False, True)
    if side == "right":
        return _transpose(s)
    if side == "left":
        return pygame.transform.rotate(s, 90)
    return s


def surface_from_canonical(s: pygame.Surface, side: str) -> pygame.Surface:
    if side == "top":
        return pygame.transform.flip(s, False, True)
    if side == "right":
        return _transpose(s)
    if side == "left":
        return pygame.transform.rotate(s, -90)
    return s


GENIE_BAND = 6  # output rows drawn per horizontal scale


def genie_frame(src: pygame.Surface, win: Rect, icon: Rect, side: str, p: float) -> tuple[pygame.Surface, Rect]:
    """The genie at progress p: (picture, its screen rect). ``src`` is the window's picture already
    turned with surface_to_canonical. The side edges curve in towards the icon first, then the
    picture slides down the curve into it."""
    L, T0, R, B0 = _rect_to_canonical(win, side)
    ic = _rect_to_canonical(icon, side)
    ws, hs = src.get_size()
    tx = (ic[0] + ic[2]) / 2
    ty = max(B0 + 1.0, (ic[1] + ic[3]) / 2)
    wi = max(4.0, (ic[2] - ic[0]) * 0.9)
    c = ease_in_out(min(1.0, p / 0.55))  # how far the sides have curved in
    sl = ease_in_out(max(0.0, (p - 0.2) / 0.8))  # how far the picture has slid
    shift = sl * (ty - T0)
    y_top = int(math.floor(T0 + shift))
    y_bot = int(math.ceil(min(ty, B0 + shift)))
    if y_bot - y_top < 1:
        out = pygame.Surface((1, 1), pygame.SRCALPHA)
        return out, _rect_from_canonical((int(tx), int(ty), int(tx) + 1, int(ty) + 1), side)
    span = max(1.0, ty - T0)
    H = max(1.0, B0 - T0)
    bands = []  # (y, sy0, sy1, left, width)
    for y in range(y_top, y_bot, GENIE_BAND):
        bh = min(GENIE_BAND, y_bot - y)
        sy = int(round((y - T0 - shift) / H * hs))
        if sy >= hs or sy + bh <= 0:
            continue
        sy0, sy1 = max(0, sy), min(hs, sy + bh)
        f = min(1.0, max(0.0, (y + bh / 2 - T0) / span))
        k = (1 - math.cos(math.pi * f)) / 2 * c
        left = L + (tx - wi / 2 - L) * k
        right = R + (tx + wi / 2 - R) * k
        bands.append((y + (sy0 - sy), sy0, sy1, int(round(left)), max(1, int(round(right - left)))))
    if not bands:
        out = pygame.Surface((1, 1), pygame.SRCALPHA)
        return out, _rect_from_canonical((int(tx), int(ty), int(tx) + 1, int(ty) + 1), side)
    x0 = min(b[3] for b in bands)
    x1 = max(b[3] + b[4] for b in bands)
    out = pygame.Surface((x1 - x0, y_bot - y_top), pygame.SRCALPHA)
    for y, sy0, sy1, left, w in bands:
        part = src.subsurface((0, sy0, ws, sy1 - sy0))
        band = part if abs(w - ws) <= 1 else pygame.transform.scale(part, (w, sy1 - sy0))
        out.blit(band, (left - x0, y - y_top), special_flags=pygame.BLEND_RGBA_ADD)
    return surface_from_canonical(out, side), _rect_from_canonical((x0, y_top, x1, y_bot), side)


# -- Windows: the overlay and the window's visibility ---------------------------------------------
_W = None
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _BLEND(ctypes.Structure):
        _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                    ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

    class _BMI(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD), ("bmiColors", wintypes.DWORD * 3)]

    class _Win:
        def __init__(self) -> None:
            u, g = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32")
            k, d = ctypes.WinDLL("kernel32"), ctypes.WinDLL("dwmapi")
            self.u, self.g, self.d = u, g, d
            u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                          ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                          wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
            u.CreateWindowExW.restype = wintypes.HWND
            u.DestroyWindow.argtypes = [wintypes.HWND]
            u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            u.GetDC.argtypes = [wintypes.HWND]
            u.GetDC.restype = wintypes.HDC
            u.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
            u.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                              ctypes.POINTER(wintypes.SIZE), wintypes.HDC,
                                              ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
                                              ctypes.POINTER(_BLEND), wintypes.DWORD]
            u.UpdateLayeredWindow.restype = wintypes.BOOL
            u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
            u.GetWindowLongPtrW.restype = ctypes.c_ssize_t
            u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
            u.SetWindowLongPtrW.restype = ctypes.c_ssize_t
            u.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
            u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]
            u.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT]
            g.CreateCompatibleDC.argtypes = [wintypes.HDC]
            g.CreateCompatibleDC.restype = wintypes.HDC
            g.DeleteDC.argtypes = [wintypes.HDC]
            g.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(_BMI), wintypes.UINT,
                                           ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
            g.CreateDIBSection.restype = wintypes.HBITMAP
            g.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
            g.SelectObject.restype = wintypes.HGDIOBJ
            g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
            k.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            k.GetModuleHandleW.restype = wintypes.HMODULE
            self.hinst = k.GetModuleHandleW(None)

    with contextlib.suppress(OSError, AttributeError):
        _W = _Win()

GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_NOACTIVATE = (
    0x80000, 0x20, 0x80, 0x8, 0x08000000)
WS_POPUP = 0x80000000
SW_MINIMIZE, SW_SHOWNOACTIVATE = 6, 4


def animations_enabled() -> bool:
    """Windows' "Animation effects" (Settings > Accessibility > Visual effects)."""
    if _W is None:
        return False
    with contextlib.suppress(Exception):
        b = wintypes.BOOL()
        if _W.u.SystemParametersInfoW(0x1042, 0, ctypes.byref(b), 0):  # SPI_GETCLIENTAREAANIMATION
            return bool(b.value)
    return True


def set_layered(hwnd: int, on: bool) -> None:
    if _W is None or not hwnd:
        return
    ex = _W.u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    if bool(ex & WS_EX_LAYERED) != on:
        _W.u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, (ex | WS_EX_LAYERED) if on else (ex & ~WS_EX_LAYERED))


def set_window_alpha(hwnd: int, alpha: int) -> None:
    """Show (255) or hide (0) the real window without moving it (it stays layered)."""
    if _W is None or not hwnd:
        return
    ex = _W.u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    if not ex & WS_EX_LAYERED:
        _W.u.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED)
    _W.u.SetLayeredWindowAttributes(hwnd, 0, max(0, min(255, alpha)), 2)  # LWA_ALPHA


class Overlay:
    """A click-through, always-on-top layered window that shows one picture anywhere on screen."""

    def __init__(self) -> None:
        assert _W is not None
        ex = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE
        self.hwnd = _W.u.CreateWindowExW(ex, "STATIC", None, WS_POPUP, 0, 0, 1, 1, None, None, _W.hinst, None)
        if not self.hwnd:
            raise OSError("couldn't create the animation window")
        self.screen_dc = _W.u.GetDC(None)
        self.mem_dc = _W.g.CreateCompatibleDC(self.screen_dc)
        self.shown = False

    def show(self, premul_bgra: Any, w: int, h: int, x: int, y: int, alpha: float = 1.0) -> None:
        bmi = _BMI()
        bmi.biSize = ctypes.sizeof(_BMI) - ctypes.sizeof(wintypes.DWORD * 3)
        bmi.biWidth, bmi.biHeight, bmi.biPlanes, bmi.biBitCount = w, -h, 1, 32
        bits = ctypes.c_void_p()
        bmp = _W.g.CreateDIBSection(self.mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not bmp:
            return
        ctypes.memmove(bits, premul_bgra, w * h * 4)
        old = _W.g.SelectObject(self.mem_dc, bmp)
        blend = _BLEND(0, 0, max(0, min(255, round(255 * alpha))), 1)  # AC_SRC_OVER, per-pixel alpha x the fade
        _W.u.UpdateLayeredWindow(self.hwnd, self.screen_dc, ctypes.byref(wintypes.POINT(x, y)),
                                 ctypes.byref(wintypes.SIZE(w, h)), self.mem_dc, ctypes.byref(wintypes.POINT(0, 0)),
                                 0, ctypes.byref(blend), 2)  # ULW_ALPHA
        _W.g.SelectObject(self.mem_dc, old)
        _W.g.DeleteObject(bmp)
        if not self.shown:
            _W.u.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self.shown = True

    def show_surface(self, surf: pygame.Surface, x: int, y: int, alpha: float = 1.0) -> None:
        """A premultiplied RGBA surface: copied straight from its memory when pygame already keeps
        it as BGRA (the usual 32-bit layout on Windows), else converted."""
        w, h = surf.get_size()
        if surf.get_bitsize() == 32 and surf.get_masks()[:3] == (0xFF0000, 0xFF00, 0xFF) and surf.get_pitch() == w * 4:
            self.show(surf._pixels_address, w, h, x, y, alpha)  # memmove takes the address
        else:
            self.show(pygame.image.tobytes(surf, "BGRA"), w, h, x, y, alpha)

    def close(self) -> None:
        with contextlib.suppress(Exception):
            _W.u.DestroyWindow(self.hwnd)
            _W.g.DeleteDC(self.mem_dc)
            _W.u.ReleaseDC(None, self.screen_dc)


def vsync() -> None:
    """Wait for the compositor's next frame (60 fps on a 60 Hz screen)."""
    if _W is not None:
        with contextlib.suppress(Exception):
            if _W.d.DwmFlush() == 0:
                return
    time.sleep(1 / 60)


def premultiply(rgba: Any, bgra: bool = False) -> Any:
    """Premultiplied alpha (what layered windows take) from a straight-alpha RGBA uint8 array;
    channels swapped to BGRA if asked."""
    import numpy as np

    a = rgba.astype(np.uint16)
    alpha = a[..., 3:4]
    out = (a * alpha // 255).astype(np.uint8)
    out[..., 3] = rgba[..., 3]
    return np.ascontiguousarray(out[..., [2, 1, 0, 3]]) if bgra else out


def surface_rgba(surf: pygame.Surface) -> Any:
    import numpy as np

    w, h = surf.get_size()
    return np.frombuffer(pygame.image.tobytes(surf, "RGBA"), np.uint8).reshape(h, w, 4)


# -- the native animation ------------------------------------------------------------------------
_subclass_proc = None


def enable_windows_animation(hwnd: int) -> bool:
    """Let Windows animate minimize / restore: caption styles on, frame kept invisible."""
    global _subclass_proc
    if _W is None or not hwnd:
        return False
    try:
        c32 = ctypes.WinDLL("comctl32")
        proto = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                   ctypes.c_size_t, ctypes.c_size_t)
        c32.SetWindowSubclass.argtypes = [wintypes.HWND, proto, ctypes.c_size_t, ctypes.c_size_t]
        c32.DefSubclassProc.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        c32.DefSubclassProc.restype = ctypes.c_ssize_t
        if _subclass_proc is None:
            @proto
            def proc(h, msg, wp, lp, uid, ref):  # noqa: ANN001
                if msg == 0x0083 and wp:  # WM_NCCALCSIZE: all client area, no frame
                    return 0
                return c32.DefSubclassProc(h, msg, wp, lp)

            _subclass_proc = proc
        c32.SetWindowSubclass(hwnd, _subclass_proc, 0x5053, 0)
        st = _W.u.GetWindowLongPtrW(hwnd, GWL_STYLE)
        _W.u.SetWindowLongPtrW(hwnd, GWL_STYLE, st | 0x00C00000 | 0x00080000 | 0x00020000)  # CAPTION SYSMENU MINIMIZEBOX
        _W.u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0004 | 0x0010 | 0x0020)  # FRAMECHANGED
        return True
    except Exception as e:
        logger.info("Windows' minimize animation unavailable: %s", e)
        return False


def disable_windows_animation(hwnd: int) -> None:
    """Back to a plain frameless popup (the subclass stays: without a caption it changes nothing)."""
    if _W is None or not hwnd:
        return
    st = _W.u.GetWindowLongPtrW(hwnd, GWL_STYLE)
    _W.u.SetWindowLongPtrW(hwnd, GWL_STYLE, st & ~(0x00C00000 | 0x00080000 | 0x00020000))
    _W.u.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0002 | 0x0001 | 0x0004 | 0x0010 | 0x0020)


# -- the effects -----------------------------------------------------------------------------------
class Minimizer:
    def __init__(self, effect: str = "scale") -> None:
        self.effect = effect if effect in EFFECTS else "scale"
        self.icons = taskbar.TargetCache()
        self.pending: Optional[tuple[Rect, Optional[taskbar.Target]]] = None  # minimized by us: restore backwards
        self.native = False
        self.last_fps: Optional[float] = None
        self._turned: tuple[Any, Any] = (None, None)  # the genie's source turned towards the taskbar

    def attach(self, hwnd: Optional[int]) -> None:
        """After the window exists (and after every set_mode): styles for the chosen effect."""
        if not hwnd or _W is None:
            return
        if self.effect == "windows":
            set_layered(hwnd, False)  # Windows' animation doesn't show a layered window
            if not self.native:
                self.native = enable_windows_animation(hwnd)
            return
        set_window_alpha(hwnd, 0 if self.pending else 255)

    def set_effect(self, effect: str, hwnd: Optional[int]) -> None:
        """Switch effects while running (Settings > Window)."""
        effect = effect if effect in EFFECTS else "scale"
        if effect == self.effect:
            return
        if self.effect == "windows" and self.native and hwnd and _W is not None:
            disable_windows_animation(hwnd)
            self.native = False
        self.effect = effect
        self.attach(hwnd)
        if hwnd and _W is not None:
            from phonyscreen import winwindow

            r = winwindow.window_rect(hwnd)
            if r:
                self.prepare(r)

    def minimized(self, hwnd: Optional[int], window: Optional[Rect]) -> None:
        """The window was minimized some other way (Win+D, Win+M, the taskbar): hide it so its
        restore can still be animated."""
        if self.pending is not None or self.effect not in ("scale", "genie") or not hwnd or window is None:
            return
        if not animations_enabled():
            return
        set_window_alpha(hwnd, 0)
        self.pending = (window, self.icons.get(window))

    def prepare(self, window: Rect) -> None:
        """Look for the taskbar icon in the background (call when the window settles)."""
        if self.effect in ("scale", "genie"):
            self.icons.refresh(window)

    def minimize(self, hwnd: Optional[int], window: Optional[Rect], snapshot: Callable[[], pygame.Surface]) -> None:
        if _W is None or not hwnd:
            pygame.display.iconify()
            return
        if self.effect in ("off", "windows") or window is None or not animations_enabled():
            _W.u.ShowWindow(hwnd, SW_MINIMIZE)
            return
        target = self.icons.get(window)
        if target is None:
            _W.u.ShowWindow(hwnd, SW_MINIMIZE)
            return
        src = self._source(snapshot())
        try:
            ov = Overlay()
        except OSError as e:
            logger.info("%s", e)
            _W.u.ShowWindow(hwnd, SW_MINIMIZE)
            return
        try:
            self._frame(ov, src, window, target, 0.0)
            vsync()
            set_window_alpha(hwnd, 0)  # the overlay now stands where the window was
            _W.u.ShowWindow(hwnd, SW_MINIMIZE)
            self._play(ov, src, window, target, forward=True)
        finally:
            ov.close()
        self.pending = (window, target)

    def restored(self, hwnd: Optional[int], window: Optional[Rect], snapshot: Callable[[], pygame.Surface]) -> None:
        """The window came back (taskbar click, Alt+Tab ...): it is still invisible; fly it out of the icon."""
        if _W is None or not hwnd:
            return
        pending, self.pending = self.pending, None
        if pending is None or window is None or not animations_enabled():
            set_window_alpha(hwnd, 255)
            return
        target = self.icons.get(window) or pending[1]
        if target is None:
            set_window_alpha(hwnd, 255)
            return
        src = self._source(snapshot())
        try:
            ov = Overlay()
        except OSError:
            set_window_alpha(hwnd, 255)
            return
        try:
            self._play(ov, src, window, target, forward=False)
            self._frame(ov, src, window, target, 0.0)
            vsync()
            set_window_alpha(hwnd, 255)
            vsync()
        finally:
            ov.close()

    def _duration(self) -> float:
        return GENIE_DURATION if self.effect == "genie" else DURATION

    def _source(self, snap: pygame.Surface) -> Any:
        """Prepared once per animation: premultiplied pixels (smoothscale shrinks them correctly)."""
        prem = premultiply(surface_rgba(snap))
        return pygame.image.frombuffer(prem.tobytes(), snap.get_size(), "RGBA").copy()

    def _play(self, ov: Overlay, src: Any, window: Rect, target: taskbar.Target, forward: bool) -> None:
        dur = self._duration()
        t0 = time.perf_counter()
        frames = 0
        self.intervals: list[tuple[float, float]] = []  # (work ms, frame ms), for measuring
        last = t0
        while True:
            t = (time.perf_counter() - t0) / dur
            if t >= 1:
                break
            a = time.perf_counter()
            self._frame(ov, src, window, target, t if forward else 1 - t)
            b = time.perf_counter()
            vsync()
            now = time.perf_counter()
            self.intervals.append((round((b - a) * 1000, 1), round((now - last) * 1000, 1)))
            last = now
            frames += 1
        self.last_fps = frames / max(1e-3, time.perf_counter() - t0)
        logger.debug("%s %s: %d frames, %.0f fps", self.effect, "minimize" if forward else "restore", frames, self.last_fps)

    def _frame(self, ov: Overlay, src: Any, window: Rect, target: taskbar.Target, p: float) -> None:
        fade = fade_at(p)
        if self.effect == "genie":
            key = (id(src), target.side)
            if self._turned[0] != key:
                self._turned = (key, surface_to_canonical(src, target.side))
            img, r = genie_frame(self._turned[1], window, target.rect, target.side, p)
            ov.show_surface(img, r[0], r[1], fade)
            return
        r = scale_rect(window, target.rect, p)
        w, h = r[2] - r[0], r[3] - r[1]
        small = pygame.transform.smoothscale(src, (w, h)) if (w, h) != src.get_size() else src
        ov.show_surface(small, r[0], r[1], fade)
