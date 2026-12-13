"""Window animations: Windows' own on minimize, and macOS-like Scale / Genie into the tray icon.

Owner 2026-12-10: the minimize button uses Windows' own animation (no setting): Windows knows where
its taskbar button is. Our shaped popup has no caption, so Windows wouldn't animate it; giving it the
caption styles while a WM_NCCALCSIZE subclass keeps the frame invisible turns the animation on (it
doesn't show a LAYERED window, so the window isn't layered).

Hiding in the tray (close button, Win + Shift + I) can animate into PhonyScreen's tray icon, whose
rect Windows gives (Shell_NotifyIconGetRect, tray.py), setting "tray_effect":
- "off" (default): hidden at once.
- "scale" (macOS "Scale"): the window shrinks smoothly into the icon with a slight fade, ~250 ms.
- "genie" (macOS "Genie"): the window narrows towards the icon and pours into it, ~420 ms.
Showing it again plays the same backwards, out of the icon. The animation plays in a click-through
layered window that can be anywhere on screen; the real window is hidden (SW_HIDE) under it, so the
video stream is never touched. Frames are paced by DwmFlush. Windows' "Animation effects" setting
off -> no animation.

Size presets, mini mode and Rotate morph instead of jumping (owner 2026-12-10): the window's picture
goes into the overlay, the real window turns invisible (layered, alpha 0) and takes its new size at
once, and after it has been drawn there the overlay grows / shrinks into the new picture (ease-out,
260 ms, the old picture fading into the new one through the middle), then the window shows again
(``begin_morph`` / ``finish_morph``). Measured on the owner's PC: 45 fps with the settings panel open
(1650 x 1450 px), 58 fps without.

Until v0.2.2 the minimize button played Scale / Genie into the taskbar button, found in a screen
capture of the taskbar; that guessing is gone.

Since the polish pass (2026-12-11) the morph and the tray effects play on the GPU (gpuanim.py:
DirectComposition, at the screen's own refresh rate, no work per frame in Python). The software
drawing here stays as the fallback: no Direct3D device, an error while building the scene, or
PHONYSCREEN_NO_GPU_ANIM=1.
"""

from __future__ import annotations

import contextlib
import logging
import math
import os
import sys
import time
from typing import Any, Callable, Optional

import pygame

from phonyscreen import gpuanim, taskbar

logger = logging.getLogger(__name__)

EFFECTS = ("off", "scale", "genie")  # into the tray icon
DURATION = 0.25  # seconds (scale)
MORPH_DURATION = 0.26  # the resize morph (size presets, mini mode, Rotate)
GENIE_DURATION = 0.42  # the genie needs a little longer to read
Rect = tuple[int, int, int, int]


def ease_in_out(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def ease_out(t: float) -> float:
    """Quick at the start, settling gently (the resize morph)."""
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def lerp_rect(a: Rect, b: Rect, t: float) -> Rect:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def morph_mix(e: float) -> float:
    """How far the old picture has faded into the new one at eased progress ``e``: only through the
    middle of the motion, so the first and last frames scale one picture (each frame costs less)."""
    return smoothstep(0.12, 0.72, e)


def _scaled(src: pygame.Surface, size: tuple[int, int]) -> pygame.Surface:
    return pygame.transform.smoothscale(src, size) if src.get_size() != size else src.copy()


def blend(a: pygame.Surface, b: pygame.Surface, mix: float) -> pygame.Surface:
    """``a`` fading into ``b`` (same size, premultiplied): a x (1 - mix) + b x mix, exact.
    Multiplying by blitting a solid surface: Surface.fill with BLEND_RGBA_MULT took 21 ms at the
    owner's window size, the blit 2 ms (2026-12-10)."""
    k = max(1, min(254, round(255 * (1 - mix))))
    out, other = a.copy(), b.copy()
    w = pygame.Surface(a.get_size(), pygame.SRCALPHA)
    w.fill((k, k, k, k))
    out.blit(w, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
    w.fill((255 - k,) * 4)
    other.blit(w, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
    out.blit(other, (0, 0), special_flags=pygame.BLEND_RGBA_ADD)
    return out


def morph_frame(old: pygame.Surface, new: pygame.Surface, rect: Rect, mix: float,
                old_at_new: Optional[pygame.Surface] = None) -> pygame.Surface:
    """One frame of the resize morph: the old picture fading into the new one (``mix`` 0..1), scaled
    to ``rect`` (pictures premultiplied, BGRA). ``old_at_new`` is the old picture already scaled to the
    new one's size: then a frame blends and scales one picture, not two (~8 ms instead of 10-18 at the
    owner's window size; frames over a screen refresh halved the frame rate)."""
    size = (max(1, rect[2] - rect[0]), max(1, rect[3] - rect[1]))
    if mix <= 0.0:
        return _scaled(old, size)
    if mix >= 1.0:
        return _scaled(new, size)
    if old_at_new is None:
        old_at_new = _scaled(old, new.get_size())
    return _scaled(blend(old_at_new, new, mix), size)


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

    class _WINDOWPOS(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("hwndInsertAfter", wintypes.HWND), ("x", ctypes.c_int),
                    ("y", ctypes.c_int), ("cx", ctypes.c_int), ("cy", ctypes.c_int), ("flags", wintypes.UINT)]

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


def use_gpu() -> bool:
    """The GPU path (gpuanim) unless turned off or found unavailable."""
    return os.environ.get("PHONYSCREEN_NO_GPU_ANIM") != "1" and gpuanim.available()


# -- the native animation ------------------------------------------------------------------------
_subclass_proc = None
# (hwnd, changed, x or None, y or None, SWP flags) for every WM_WINDOWPOSCHANGING (changed False) / CHANGED (True) of
# the subclassed window: the shadow window follows it (shadow.py, v0.7 R9), also inside Windows' move loop
POS_HOOKS: list = []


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
                if msg in (0x0046, 0x0047) and lp and POS_HOOKS:  # WM_WINDOWPOSCHANGING / CHANGED
                    with contextlib.suppress(Exception):
                        wp_ = _WINDOWPOS.from_address(lp)
                        moved = not wp_.flags & 0x2  # SWP_NOMOVE
                        for hook in list(POS_HOOKS):
                            hook(h, msg == 0x0047, wp_.x if moved else None, wp_.y if moved else None, wp_.flags)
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


# -- the effects -----------------------------------------------------------------------------------
class Minimizer:
    def __init__(self, effect: str = "off") -> None:
        self.effect = effect if effect in EFFECTS else "off"  # the tray animation
        self.native = False
        self.last_fps: Optional[float] = None
        self._morph: Optional[tuple[Any, Any, Rect]] = None  # (overlay, old picture, old rect) while resizing
        self._turned: tuple[Any, Any] = (None, None)  # the genie's source turned towards the icon

    def attach(self, hwnd: Optional[int]) -> None:
        """After the window exists (and after every set_mode): Windows' own minimize animation."""
        if not hwnd or _W is None or self._morph is not None:  # (resizing: the window stays hidden for now)
            return
        set_layered(hwnd, False)  # Windows' animation doesn't show a layered window
        if not self.native:
            self.native = enable_windows_animation(hwnd)

    def set_effect(self, effect: str) -> None:
        """Settings > Tray and mini mode > Animation into the tray."""
        self.effect = effect if effect in EFFECTS else "off"

    def minimize(self, hwnd: Optional[int]) -> None:
        """The minimize button: Windows animates it into the taskbar button."""
        if _W is None or not hwnd:
            pygame.display.iconify()
            return
        _W.u.ShowWindow(hwnd, SW_MINIMIZE)

    # -- the resize morph (size presets, mini mode, Rotate; owner 2026-12-10) ------------------------
    def begin_morph(self, hwnd: Optional[int], window: Optional[Rect], snapshot: Callable[[], pygame.Surface],
                    parts: Optional[dict] = None) -> bool:
        """Before a resize: the window's picture goes into an overlay at its place and the real window
        turns invisible (layered, alpha 0), so it can change size unseen. Call ``finish_morph`` once it
        has been drawn at its new size. False: no morph (animations off, minimized, no overlay)."""
        if (self._morph is not None or _W is None or not hwnd or window is None or window[0] < -30000
                or not animations_enabled()):
            return False
        src = self._source(snapshot())
        ov: Any = None
        if use_gpu():
            try:
                ov = gpuanim.MorphScene(src, window, parts)
            except gpuanim.GpuError as e:
                logger.info("GPU morph unavailable (%s): software", e)
        if ov is None:
            try:
                ov = Overlay()
            except OSError as e:
                logger.info("%s", e)
                return False
            ov.show_surface(src, window[0], window[1])
        vsync()
        set_window_alpha(hwnd, 0)
        self._morph = (ov, src, window)
        return True

    def finish_morph(self, hwnd: Optional[int], window: Optional[Rect], snapshot: Callable[[], pygame.Surface],
                     parts: Optional[dict] = None) -> None:
        """The window is drawn at its new size (still invisible): grow / shrink the old picture into the
        new one in the overlay (ease-out, a cross-fade through the middle), then show the window."""
        morph, self._morph = self._morph, None
        if morph is None:
            return
        ov, old, start = morph
        try:
            if window is not None and window[0] > -30000 and isinstance(ov, gpuanim.MorphScene):
                try:
                    frames, secs = ov.play(self._source(snapshot()), window, MORPH_DURATION, parts)
                    self.last_fps = frames / secs
                    logger.debug("resize morph (GPU): %d screen refreshes, %.0f fps", frames, self.last_fps)
                except gpuanim.GpuError as e:
                    logger.info("GPU morph failed: %s", e)
            elif window is not None and window[0] > -30000:
                new = self._source(snapshot())
                old_at_new = _scaled(old, new.get_size())
                t0 = time.perf_counter()
                frames = 0
                while True:
                    a = time.perf_counter()
                    t = (a - t0) / MORPH_DURATION
                    if t >= 1:
                        break
                    e = ease_out(t)
                    r = lerp_rect(start, window, e)
                    ov.show_surface(morph_frame(old, new, r, morph_mix(e), old_at_new), r[0], r[1])
                    if time.perf_counter() - a < 0.013:  # a late frame doesn't wait a whole refresh more
                        vsync()
                    frames += 1
                ov.show_surface(new, window[0], window[1])
                vsync()
                self.last_fps = frames / max(1e-3, time.perf_counter() - t0)
                logger.debug("resize morph: %d frames, %.0f fps", frames, self.last_fps)
            if hwnd:
                set_window_alpha(hwnd, 255)
                vsync()
        finally:
            ov.close()
        self.attach(hwnd)  # not layered again: Windows' own minimize animation needs that

    @property
    def morphing(self) -> bool:
        return self._morph is not None

    def _animate(self, window: Optional[Rect], target: Optional[taskbar.Target]) -> bool:
        return (self.effect != "off" and _W is not None and window is not None and target is not None
                and window[0] > -30000 and animations_enabled())  # (-32000: a minimized window)

    def hide(self, window: Optional[Rect], target: Optional[taskbar.Target], snapshot: Callable[[], pygame.Surface],
             hide_window: Callable[[], None], arrived: Optional[Callable[[], None]] = None) -> None:
        """Into the tray: the overlay takes the window's place, the window hides under it, the
        overlay flies into the icon. ``arrived``: as it reaches the icon (GPU path: the icon reacts)."""
        if not self._animate(window, target):
            hide_window()
            return
        src = self._source(snapshot())
        if self._play_gpu(src, window, target, True, hide_window, arrived):
            return
        try:
            ov = Overlay()
        except OSError as e:
            logger.info("%s", e)
            hide_window()
            return
        try:
            self._frame(ov, src, window, target, 0.0)
            vsync()
            hide_window()
            self._play(ov, src, window, target, forward=True)
        finally:
            ov.close()

    def show(self, window: Optional[Rect], target: Optional[taskbar.Target], snapshot: Callable[[], pygame.Surface],
             show_window: Callable[[], None]) -> None:
        """Out of the tray: the overlay flies out of the icon to where the window is, then the
        window shows under it."""
        if not self._animate(window, target):
            show_window()
            return
        src = self._source(snapshot())
        if self._play_gpu(src, window, target, False, show_window):
            return
        try:
            ov = Overlay()
        except OSError:
            show_window()
            return
        try:
            self._play(ov, src, window, target, forward=False)
            self._frame(ov, src, window, target, 0.0)
            vsync()
            show_window()
            vsync()
        finally:
            ov.close()

    def _play_gpu(self, src: Any, window: Rect, target: taskbar.Target, forward: bool,
                  window_step: Callable[[], None], arrived: Optional[Callable[[], None]] = None) -> bool:
        """Scale / Genie on the GPU; False: not done (the software path plays it). ``window_step``
        (hide / show the real window) runs exactly once when True is returned."""
        if not use_gpu():
            return False
        done = []

        def step() -> None:
            if not done:
                done.append(1)
                window_step()

        try:
            turned = surface_to_canonical(src, target.side) if self.effect == "genie" else None
            frames, secs = gpuanim.tray_scene(self.effect, src, window, target.rect, target.side, forward,
                                              self._duration(), step, turned, arrived)
        except gpuanim.GpuError as e:
            logger.info("GPU %s failed (%s): software", self.effect, e)
            if not done:
                return False
            step()
            return True
        step()
        self.last_fps = frames / max(1e-3, secs)
        logger.debug("%s %s (GPU): %d screen refreshes, %.0f fps", self.effect, "hide" if forward else "show",
                      frames, self.last_fps)
        return True

    def _duration(self) -> float:
        return GENIE_DURATION if self.effect == "genie" else DURATION

    def _source(self, snap: pygame.Surface) -> Any:
        """Prepared once per animation: premultiplied pixels (smoothscale shrinks them correctly).
        pygame's premul_alpha where the surface is BGRA already: 5 ms at the owner's window size, the
        numpy way 118 ms (x64 Python emulated on Arm; 2026-12-11), the same pixels."""
        if snap.get_bitsize() == 32 and snap.get_masks() == (0xFF0000, 0xFF00, 0xFF, 0xFF000000):
            with contextlib.suppress(AttributeError, ValueError, pygame.error):  # (pygame < 2.1.4)
                return snap.premul_alpha()
        prem = premultiply(surface_rgba(snap), bgra=True)  # BGRA: the overlay copies it straight from memory
        return pygame.image.frombuffer(prem.tobytes(), snap.get_size(), "BGRA").copy()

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
