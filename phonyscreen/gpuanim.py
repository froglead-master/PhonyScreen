"""Window animations on the GPU: DirectComposition plays them, not Python (polish pass, 2026-12-11).

The software path (minimize.py) drew every frame itself: a full-size smoothscale and a 10 MB copy
into a layered window per frame, 45-58 fps on the owner's PC (x64 Python emulated on Arm). Here the
pictures go to the GPU once, the motion is handed to the compositor as curves (cubic segments,
``fit``), and Windows plays them at the screen's own refresh rate; Python only waits for the end. A
slow frame on our side can't make a stutter.

- ``Compositor``: one Direct3D 11 device (hardware, else WARP) and one DirectComposition device per
  process, made on first use (~50-90 ms; ``warm`` does it early).
- ``Scene``: a click-through, topmost overlay over the whole virtual screen (it has no bitmap of its
  own: WS_EX_NOREDIRECTIONBITMAP, so its size costs nothing) and the visuals in it.
- ``morph_scene`` / ``tray_scene``: the resize morph and Scale / Genie into the tray icon, the same
  motion as the software path (same curves from minimize.py). Genie is cut into strips of
  ``GENIE_BAND`` rows; each strip gets its own horizontal curve and all of them slide together.

COM through plain ctypes (vtable slots from dcomp.h; for overloaded methods MSVC puts the
IDCompositionAnimation* overload before the float one). Every failure raises ``GpuError``; the
caller then falls back to the software path.
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import math
import sys
import threading
import time
import uuid
from ctypes import wintypes
from typing import Any, Callable, Optional, Sequence

import numpy as np

logger = logging.getLogger(__name__)

Rect = tuple[int, int, int, int]
GENIE_BAND = 4  # source rows per strip (the software genie's bands are 6: smoother edges here)
SEGMENTS_PER_SECOND = 60  # cubic segments per second of motion (a 260 ms morph: 16)


class GpuError(OSError):
    pass


# -- curves: any motion as cubic segments the compositor plays --------------------------------------
def fit(fn: Callable[[Any], Any], duration: float, segments: int) -> tuple[Any, Any]:
    """Cubic Hermite segments through ``fn`` (numpy: times -> values, any leading shape, time last).
    Returns (coeffs [..., segments, 4] as constant, linear, quadratic, cubic in seconds from each
    segment's start; end value [...]). Slopes are one-sided at both ends of a segment, so a kink
    between segments (a curve that starts later, a clamp) stays sharp."""
    n = max(1, int(segments))
    t = np.linspace(0.0, duration, n + 1)
    dt = duration / n
    h = dt * 1e-3
    v = np.asarray(fn(t), dtype=np.float64)
    a = v[..., :-1]
    b = v[..., 1:]
    d0 = (np.asarray(fn(t[:-1] + h), dtype=np.float64) - a) / h
    d1 = (b - np.asarray(fn(t[1:] - h), dtype=np.float64)) / h
    c2 = (3 * (b - a) / dt - 2 * d0 - d1) / dt
    c3 = (d0 + d1 - 2 * (b - a) / dt) / (dt * dt)
    return np.stack([a, d0, c2, c3], axis=-1), v[..., -1]


def evaluate(coeffs: Any, end: Any, duration: float, t: float) -> Any:
    """What the compositor shows at time ``t`` (tests)."""
    n = coeffs.shape[-2]
    if t >= duration:
        return end
    i = min(n - 1, max(0, int(t / duration * n)))
    s = t - i * duration / n
    c = coeffs[..., i, :]
    return c[..., 0] + c[..., 1] * s + c[..., 2] * s * s + c[..., 3] * s * s * s


def _np_clip01(x: Any) -> Any:
    return np.clip(x, 0.0, 1.0)


def np_ease_out(t: Any) -> Any:
    t = _np_clip01(t)
    return 1 - (1 - t) ** 3


def np_ease_in_out(t: Any) -> Any:
    t = _np_clip01(t)
    return np.where(t < 0.5, 4 * t * t * t, 1 - (-2 * t + 2) ** 3 / 2)


def np_smoothstep(a: float, b: float, t: Any) -> Any:
    x = _np_clip01((np.asarray(t, dtype=np.float64) - a) / (b - a))
    return x * x * (3 - 2 * x)


# The morph and the tray effects as functions of time (seconds), float rects (x0, y0, x1, y1).
MORPH_OLD_FADE = (0.72, 0.9)  # the old picture leaves once the new one is fully there


def morph_motion(start: Rect, end: Rect, duration: float) -> dict[str, Callable[[Any], Any]]:
    """Rect (x0, y0, w, h) and the two pictures' opacity over time (as minimize.finish_morph)."""
    s, e = np.asarray(start, np.float64), np.asarray(end, np.float64)

    def rect(t: Any) -> Any:
        k = np_ease_out(np.asarray(t, np.float64) / duration)
        r = s[:, None] + (e - s)[:, None] * k[None, :]
        return np.stack([r[0], r[1], r[2] - r[0], r[3] - r[1]])

    def new_alpha(t: Any) -> Any:
        return np_smoothstep(0.12, 0.72, np_ease_out(np.asarray(t, np.float64) / duration))

    def old_alpha(t: Any) -> Any:
        return 1 - np_smoothstep(*MORPH_OLD_FADE, np_ease_out(np.asarray(t, np.float64) / duration))

    return {"rect": rect, "new_alpha": new_alpha, "old_alpha": old_alpha}


def fade_np(p: Any) -> Any:
    return 1.0 - 0.8 * np_smoothstep(0.55, 1.0, p)


def scale_motion(win: Rect, icon: Rect, p: Any) -> Any:
    """minimize.scale_rect without rounding: (x0, y0, w, h) at progress p (array)."""
    return scale_at(win, icon, np_ease_in_out(np.asarray(p, np.float64)))


def scale_at(win: Rect, icon: Rect, e: Any) -> Any:
    """(x0, y0, w, h) of the window shrunk ``e`` of the way into the icon (below 0: a little past the
    window, the spring's overshoot)."""
    e = np.asarray(e, np.float64)
    ww, wh = win[2] - win[0], win[3] - win[1]
    icx, icy = (icon[0] + icon[2]) / 2, (icon[1] + icon[3]) / 2
    isz = max(8, icon[2] - icon[0])
    k_end = min(1.0, isz * 1.4 / max(1, max(ww, wh)))
    k = 1 + (k_end - 1) * e
    cx = (win[0] + win[2]) / 2 + (icx - (win[0] + win[2]) / 2) * e
    cy = (win[1] + win[3]) / 2 + (icy - (win[1] + win[3]) / 2) * e
    w, h = ww * k, wh * k
    return np.stack([cx - w / 2, cy - h / 2, w, h])


# -- the tray effects' timing on the GPU (polish pass, 2026-12-11) ------------------------------------
# Into the tray the window starts gently and arrives at speed (poured / swallowed); out of the tray
# Genie plays the same motion backwards (out fast, settling) and Scale springs out of the icon with
# the resize morph's spring. The software path keeps its ease-in-out.
def np_ease_in(x: Any) -> Any:
    """Gentle start, arriving at speed (2.5 x the average)."""
    x = _np_clip01(x)
    return (x * x + x * x * x) / 2


def genie_bend(p: Any) -> Any:
    """How far the sides have curved in: at once, settling (ease-out over the first half)."""
    return 1 - (1 - _np_clip01(np.asarray(p, np.float64) / 0.5)) ** 2


def genie_slide(p: Any) -> Any:
    """How far the picture has slid into the icon: from 15 %, speeding up into it."""
    return np_ease_in((np.asarray(p, np.float64) - 0.15) / 0.85)


def genie_alpha(p: Any) -> Any:
    return 1 - 0.75 * np_smoothstep(0.55, 1.0, genie_slide(p))


def scale_alpha(e: Any) -> Any:
    """Scale fades as it shrinks: from half its way down to 15 % in the icon."""
    return 0.15 + 0.85 * np_smoothstep(0.0, 0.55, 1 - np.asarray(e, np.float64))


def genie_motion(win_c: Rect, icon_c: Rect, rows: Any, timing: str = "classic"
                 ) -> tuple[Callable[[Any], Any], Callable[[Any], Any], float]:
    """minimize.genie_frame in canonical coordinates (the taskbar below), per strip.
    ``rows`` = each strip's middle source row. Returns (shift(p): how far the picture has slid,
    strips(p) -> [2, strips, len(p)]: left edge and width of each strip, ty: where the icon is).
    ``timing``: "classic" = the software genie's, "pour" = the GPU's (``genie_bend`` / ``genie_slide``)."""
    L, T0, R, B0 = win_c
    tx = (icon_c[0] + icon_c[2]) / 2
    ty = max(B0 + 1.0, (icon_c[1] + icon_c[3]) / 2)
    wi = max(4.0, (icon_c[2] - icon_c[0]) * 0.9)
    span = max(1.0, ty - T0)
    rows = np.asarray(rows, np.float64)

    def shift(p: Any) -> Any:
        p = np.asarray(p, np.float64)
        if timing == "pour":
            return genie_slide(p) * (ty - T0)
        return np_ease_in_out(np.maximum(0.0, (p - 0.2) / 0.8)) * (ty - T0)

    def strips(p: Any) -> Any:
        p = np.asarray(p, np.float64)
        c = genie_bend(p) if timing == "pour" else np_ease_in_out(np.minimum(1.0, p / 0.55))
        y = T0 + shift(p)[None, :] + rows[:, None]
        f = _np_clip01((y - T0) / span)
        k = (1 - np.cos(np.pi * f)) / 2 * c[None, :]
        left = L + (tx - wi / 2 - L) * k
        right = R + (tx + wi / 2 - R) * k
        return np.stack([left, right - left])

    return shift, strips, ty


# canonical (taskbar below) -> screen, as D2D_MATRIX_3X2_F (_11, _12, _21, _22): x' = x*_11 + y*_21,
# y' = x*_12 + y*_22; the inverse of minimize._rect_to_canonical.
SIDE_MATRIX = {"bottom": (1, 0, 0, 1), "top": (1, 0, 0, -1), "right": (0, 1, 1, 0), "left": (0, 1, -1, 0)}


# -- Windows: the devices, the overlay, COM through ctypes -------------------------------------------
_HR = ctypes.c_long
P, F, D = ctypes.c_void_p, ctypes.c_float, ctypes.c_double
if sys.platform == "win32":

    class _GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    def _guid(s: str) -> Any:
        u = uuid.UUID(s)
        return _GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))

    class _BOX(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint) for n in ("left", "top", "front", "right", "bottom", "back")]

    class _RECTF(ctypes.Structure):
        _fields_ = [(n, ctypes.c_float) for n in ("left", "top", "right", "bottom")]

    class _MATRIX(ctypes.Structure):
        _fields_ = [(n, ctypes.c_float) for n in ("m11", "m12", "m21", "m22", "m31", "m32")]

    IID_IDXGIDevice = _guid("54ec77fa-1377-44e6-8c32-88fd5f44c84c")
    IID_IDCompositionDevice = _guid("c37ea93a-e7aa-450d-b16f-9746cb0407f3")
    IID_ID3D11Texture2D = _guid("6f15aaf2-d208-4e89-9ab4-489535d34f9c")

_protos: dict[tuple, Any] = {}
_methods: dict[tuple, Any] = {}  # (vtable, slot, prototype) -> callable


def _fn(obj: int, index: int, restype: Any, argtypes: tuple) -> Any:
    """The COM method at vtable slot ``index`` of ``obj`` (prototypes cached: genie makes thousands of calls)."""
    vtbl = ctypes.c_void_p.from_address(obj).value  # objects of one class share their vtable
    key = (vtbl, index, restype, argtypes)
    f = _methods.get(key)
    if f is None:
        proto = _protos.get((restype, argtypes))
        if proto is None:
            proto = _protos[(restype, argtypes)] = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        f = _methods[key] = proto(ctypes.c_void_p.from_address(vtbl + index * ctypes.sizeof(ctypes.c_void_p)).value)
    return f


def _call(obj: int, index: int, what: str, argtypes: tuple, *args: Any) -> None:
    hr = _fn(obj, index, _HR, argtypes)(obj, *args)
    if hr < 0:
        raise GpuError(f"{what} failed: 0x{hr & 0xFFFFFFFF:08X}")


def _new(obj: int, index: int, what: str, *args_types: tuple[Any, Any]) -> int:
    """A method that hands back a new object (last argument)."""
    out = ctypes.c_void_p()
    types = tuple(t for t, _ in args_types) + (ctypes.POINTER(ctypes.c_void_p),)
    _call(obj, index, what, types, *(v for _, v in args_types), ctypes.byref(out))
    if not out.value:
        raise GpuError(f"{what} gave nothing")
    return out.value


def _release(obj: Optional[int]) -> None:
    if obj:
        with contextlib.suppress(Exception):
            _fn(obj, 2, ctypes.c_ulong, ())(obj)


# vtable slots (dcomp.h; IUnknown is 0-2)
class _Dev:  # IDCompositionDevice
    Commit, WaitForCommitCompletion, CreateTargetForHwnd, CreateVisual, CreateSurface = 3, 4, 6, 7, 8
    CreateScaleTransform, CreateMatrixTransform, CreateEffectGroup, CreateRectangleClip = 13, 16, 23, 24
    CreateAnimation, CheckDeviceState = 25, 26


class _Vis:  # IDCompositionVisual
    OffsetXAnim, OffsetX, OffsetYAnim, OffsetY, TransformObj, TransformMatrix = 3, 4, 5, 6, 7, 8
    Effect, Interpolation, Border, ClipObj, ClipRect, Content, AddVisual, RemoveVisual = 10, 11, 12, 13, 14, 15, 16, 17


class _Anim:  # IDCompositionAnimation
    AddCubic, End = 5, 8


class _Scale:  # IDCompositionScaleTransform
    ScaleXAnim, ScaleX, ScaleYAnim, ScaleY = 3, 4, 5, 6


class _Effect:  # IDCompositionEffectGroup
    OpacityAnim, Opacity = 3, 4


class _Matrix:  # IDCompositionMatrixTransform
    SetMatrix, ElementAnim, Element = 3, 4, 5


class _Clip:  # IDCompositionRectangleClip: (animation, float) slots
    Left, Top, Right, Bottom = (3, 4), (5, 6), (7, 8), (9, 10)
    TopRadii = ((11, 12), (13, 14), (15, 16), (17, 18))  # top-left X, Y, top-right X, Y
    BottomRadii = ((19, 20), (21, 22), (23, 24), (25, 26))  # bottom-left X, Y, bottom-right X, Y


class Compositor:
    """The process's Direct3D + DirectComposition devices."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise GpuError("not Windows")
        try:
            d3d11, dcomp = ctypes.WinDLL("d3d11"), ctypes.WinDLL("dcomp")
        except OSError as e:
            raise GpuError(str(e)) from e
        d3d11.D3D11CreateDevice.argtypes = [P, ctypes.c_int, P, ctypes.c_uint, P, ctypes.c_uint, ctypes.c_uint,
                                            ctypes.POINTER(P), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(P)]
        d3d11.D3D11CreateDevice.restype = _HR
        dcomp.DCompositionCreateDevice.argtypes = [P, ctypes.POINTER(_GUID), ctypes.POINTER(P)]
        dcomp.DCompositionCreateDevice.restype = _HR
        self.dev = self.ctx = self.dxgi = self.dc = None
        self.driver = ""
        for driver, name in ((1, "hardware"), (5, "WARP")):  # D3D_DRIVER_TYPE_HARDWARE, _WARP
            dev, ctx, fl = P(), P(), ctypes.c_int()
            hr = d3d11.D3D11CreateDevice(None, driver, None, 0x20, None, 0, 7,  # BGRA_SUPPORT, SDK_VERSION
                                         ctypes.byref(dev), ctypes.byref(fl), ctypes.byref(ctx))
            if hr >= 0 and dev.value:
                self.dev, self.ctx, self.driver = dev.value, ctx.value, name
                break
        if not self.dev:
            raise GpuError("no Direct3D 11 device")
        try:
            dxgi = P()
            _call(self.dev, 0, "QueryInterface(IDXGIDevice)", (ctypes.POINTER(_GUID), ctypes.POINTER(P)),
                  ctypes.byref(IID_IDXGIDevice), ctypes.byref(dxgi))
            self.dxgi = dxgi.value
            dc = P()
            hr = dcomp.DCompositionCreateDevice(self.dxgi, ctypes.byref(IID_IDCompositionDevice), ctypes.byref(dc))
            if hr < 0 or not dc.value:
                raise GpuError(f"DCompositionCreateDevice failed: 0x{hr & 0xFFFFFFFF:08X}")
            self.dc = dc.value
        except Exception:
            self.close()
            raise

    def ok(self) -> bool:
        """False once the GPU was reset or removed (then a new Compositor is made)."""
        valid = wintypes.BOOL()
        with contextlib.suppress(Exception):
            _call(self.dc, _Dev.CheckDeviceState, "CheckDeviceState", (ctypes.POINTER(wintypes.BOOL),),
                  ctypes.byref(valid))
            return bool(valid.value)
        return False

    def close(self) -> None:
        for obj in (self.dc, self.dxgi, self.ctx, self.dev):
            _release(obj)
        self.dc = self.dxgi = self.ctx = self.dev = None


_comp: Optional[Compositor] = None
_failed = False
_lock = threading.Lock()  # (``warm`` runs on its own thread)


def compositor() -> Compositor:
    """The devices, made once (raises GpuError; after a failure every later call fails fast)."""
    with _lock:
        return _compositor()


def _compositor() -> Compositor:
    global _comp, _failed
    if _comp is not None and not _comp.ok():
        logger.info("GPU animations: the device was lost; making a new one")
        _comp.close()
        _comp = None
    if _comp is None:
        if _failed:
            raise GpuError("unavailable")
        t0 = time.perf_counter()
        try:
            _comp = Compositor()
        except GpuError as e:
            _failed = True
            logger.info("GPU animations unavailable (%s): software animations", e)
            raise
        logger.info("GPU animations: %s device in %.0f ms", _comp.driver, (time.perf_counter() - t0) * 1000)
    return _comp


def warm() -> bool:
    """Make the devices now (the first animation would otherwise wait for them)."""
    with contextlib.suppress(GpuError):
        compositor()
        return True
    return False


_U = None
if sys.platform == "win32":
    _U = ctypes.WinDLL("user32", use_last_error=True)
    _U.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                   wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    _U.CreateWindowExW.restype = wintypes.HWND
    _U.DestroyWindow.argtypes = [wintypes.HWND]
    _U.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _U.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
    _U.GetSystemMetrics.argtypes = [ctypes.c_int]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    _MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                          wintypes.LPARAM)
    _U.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), _MONITORENUMPROC, wintypes.LPARAM]
    _U.EnumDisplayMonitors.restype = wintypes.BOOL
    _U.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    _U.GetMonitorInfoW.restype = wintypes.BOOL
    _K = ctypes.WinDLL("kernel32")
    _K.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    _K.GetModuleHandleW.restype = wintypes.HMODULE
    _DWM = ctypes.WinDLL("dwmapi")

# LAYERED TRANSPARENT (click-through) TOOLWINDOW TOPMOST NOACTIVATE NOREDIRECTIONBITMAP
OVERLAY_EX = 0x80000 | 0x20 | 0x80 | 0x8 | 0x08000000 | 0x00200000


def monitors() -> list[tuple[Rect, Rect]]:
    """(the monitor, its work area) for every monitor, in screen pixels."""
    out: list[tuple[Rect, Rect]] = []

    def each(mon: Any, _dc: Any, _rect: Any, _data: Any) -> bool:
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if _U.GetMonitorInfoW(mon, ctypes.byref(mi)):
            m, w = mi.rcMonitor, mi.rcWork
            out.append(((m.left, m.top, m.right, m.bottom), (w.left, w.top, w.right, w.bottom)))
        return True

    with contextlib.suppress(Exception):
        _U.EnumDisplayMonitors(None, None, _MONITORENUMPROC(each), 0)
    return out


def around(rects: list[Rect], pad: float) -> Rect:
    """The smallest rectangle holding ``rects``, ``pad`` pixels bigger on every side."""
    p = int(math.ceil(pad))
    return (min(r[0] for r in rects) - p, min(r[1] for r in rects) - p,
            max(r[2] for r in rects) + p, max(r[3] for r in rects) + p)


def not_full_monitor(b: Rect, mons: list[Rect]) -> Rect:
    """``b`` a pixel smaller where it would cover a whole monitor. Windows takes a topmost window over a whole
    monitor for a full-screen app and turns on Do Not Disturb while it is there (owner 2026-12-12: the bell turned
    to its muted look during the tray animation, whose window covered the whole screen)."""
    x0, y0, x1, y1 = b
    for m in mons:
        if x0 <= m[0] and y0 <= m[1] and x1 >= m[2] and y1 >= m[3]:
            if y0 >= m[1]:
                y0 = m[1] + 1
            elif y1 <= m[3]:
                y1 = m[3] - 1
            elif x0 >= m[0]:
                x0 = m[0] + 1
            else:
                x1 = m[2] - 1
    return x0, y0, x1, y1


def overlay_rect(rects: list[Rect], pad: float, mons: Optional[list[Rect]] = None) -> Rect:
    """Where an animation's window goes: around ``rects`` (what it shows at any moment), inside the virtual screen,
    never over a whole monitor."""
    vx0, vy0, vx1, vy1 = virtual_screen()
    x0, y0, x1, y1 = around(rects, pad)
    b = (max(x0, vx0), max(y0, vy0), min(x1, vx1), min(y1, vy1))
    if b[2] <= b[0] or b[3] <= b[1]:
        b = (vx0, vy0, vx1, vy1)
    return not_full_monitor(b, [m for m, _ in monitors()] if mons is None else mons)


def virtual_screen() -> Rect:
    x, y = _U.GetSystemMetrics(76), _U.GetSystemMetrics(77)  # SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN
    return (x, y, x + _U.GetSystemMetrics(78), y + _U.GetSystemMetrics(79))


def vsync() -> bool:
    with contextlib.suppress(Exception):
        return _DWM.DwmFlush() == 0
    return False


class Scene:
    """An overlay window over ``bounds`` (screen pixels: where the motion happens; overlay_rect) and what
    DirectComposition shows in it. Coordinates given to the scene are screen pixels; ``origin`` is subtracted here.
    Until 2026-12-12 it covered the whole virtual screen, which Windows took for a full-screen app."""

    def __init__(self, comp: Compositor, bounds: Optional[Rect] = None) -> None:
        self.comp, self.dc = comp, comp.dc
        self._objs: list[int] = []
        self.hwnd = None
        x0, y0, x1, y1 = bounds if bounds is not None else overlay_rect([virtual_screen()], 0)
        self.origin = (x0, y0)
        self.hwnd = _U.CreateWindowExW(OVERLAY_EX, "STATIC", None, 0x80000000, x0, y0, x1 - x0, y1 - y0,
                                       None, None, _K.GetModuleHandleW(None), None)
        if not self.hwnd:
            raise GpuError("couldn't create the animation window")
        try:
            _U.SetLayeredWindowAttributes(self.hwnd, 0, 255, 2)  # LWA_ALPHA (layered: click-through)
            self.target = self._keep(_new(self.dc, _Dev.CreateTargetForHwnd, "CreateTargetForHwnd",
                                          (wintypes.HWND, self.hwnd), (wintypes.BOOL, True)))
            self.root = self.visual()
            _call(self.root, _Vis.Interpolation, "SetBitmapInterpolationMode", (ctypes.c_int,), 1)  # LINEAR
            _call(self.root, _Vis.Border, "SetBorderMode", (ctypes.c_int,), 0)  # SOFT: smooth edges
            _call(self.target, 3, "SetRoot", (P,), self.root)
        except Exception:
            self.close()
            raise
        self.shown = False

    def _keep(self, obj: int) -> int:
        self._objs.append(obj)
        return obj

    # building blocks
    def visual(self, parent: Optional[int] = None, content: Optional[int] = None, above: Optional[int] = None) -> int:
        v = self._keep(_new(self.dc, _Dev.CreateVisual, "CreateVisual"))
        if content:
            _call(v, _Vis.Content, "SetContent", (P,), content)
        if parent:
            _call(parent, _Vis.AddVisual, "AddVisual", (P, wintypes.BOOL, P), v, bool(above), above)
        return v

    def surface(self, pixels: Any, w: int, h: int, pitch: int) -> int:
        """A GPU picture from premultiplied BGRA pixels (an address or bytes)."""
        surf = self._keep(_new(self.dc, _Dev.CreateSurface, "CreateSurface", (ctypes.c_uint, w), (ctypes.c_uint, h),
                               (ctypes.c_int, 87), (ctypes.c_int, 1)))  # B8G8R8A8_UNORM, premultiplied
        tex, off = ctypes.c_void_p(), wintypes.POINT()
        _call(surf, 3, "BeginDraw", (P, ctypes.POINTER(_GUID), ctypes.POINTER(P), ctypes.POINTER(wintypes.POINT)),
              None, ctypes.byref(IID_ID3D11Texture2D), ctypes.byref(tex), ctypes.byref(off))
        try:
            box = _BOX(off.x, off.y, 0, off.x + w, off.y + h, 1)
            _fn(self.comp.ctx, 48, None, (P, ctypes.c_uint, ctypes.POINTER(_BOX), P, ctypes.c_uint, ctypes.c_uint))(
                self.comp.ctx, tex.value, 0, ctypes.byref(box), pixels, pitch, 0)  # UpdateSubresource
        finally:
            _release(tex.value)
            _call(surf, 4, "EndDraw", ())
        return surf

    def animation(self, coeffs: Any, end: float, duration: float) -> int:
        a = self._keep(_new(self.dc, _Dev.CreateAnimation, "CreateAnimation"))
        add = _fn(a, _Anim.AddCubic, _HR, (D, F, F, F, F))
        n = len(coeffs)
        for i, (c0, c1, c2, c3) in enumerate(coeffs.tolist()):
            if add(a, duration * i / n, c0, c1, c2, c3) < 0:
                raise GpuError("AddCubic failed")
        _call(a, _Anim.End, "End", (D, F), duration, float(end))
        return a

    def set(self, obj: int, slots: tuple[int, int], what: str, value: Any, duration: float = 0.0) -> None:
        """A property: a number, or a fitted curve (coeffs, end) played over ``duration``."""
        if isinstance(value, tuple):
            coeffs, end = value
            if float(np.ptp(coeffs[..., 0])) == 0.0 and not np.any(coeffs[..., 1:]) and float(coeffs[0, 0]) == float(end):
                value = float(end)  # it doesn't move
            else:
                _call(obj, slots[0], what, (P,), self.animation(coeffs, end, duration))
                return
        _call(obj, slots[1], what, (F,), float(value))

    def scale(self, visual: int) -> int:
        s = self._keep(_new(self.dc, _Dev.CreateScaleTransform, "CreateScaleTransform"))
        _call(visual, _Vis.TransformObj, "SetTransform", (P,), s)
        return s

    def effect(self, visual: int) -> int:
        e = self._keep(_new(self.dc, _Dev.CreateEffectGroup, "CreateEffectGroup"))
        _call(visual, _Vis.Effect, "SetEffect", (P,), e)
        return e

    def matrix_anim(self, visual: int, fitted: tuple[Any, Any], duration: float) -> None:
        """An animated 3 x 2 matrix (``fit`` of a function giving m11, m12, m21, m22, m31, m32)."""
        mt = self._keep(_new(self.dc, _Dev.CreateMatrixTransform, "CreateMatrixTransform"))
        coeffs, end = fitted
        for i, (row, col) in enumerate(((0, 0), (0, 1), (1, 0), (1, 1), (2, 0), (2, 1))):
            c, v = coeffs[i], float(end[i])
            if float(np.ptp(c[..., 0])) == 0.0 and not np.any(c[..., 1:]) and float(c[0, 0]) == v:
                _call(mt, _Matrix.Element, "SetMatrixElement", (ctypes.c_int, ctypes.c_int, F), row, col, v)
            else:
                _call(mt, _Matrix.ElementAnim, "SetMatrixElement", (ctypes.c_int, ctypes.c_int, P), row, col,
                      self.animation(c, v, duration))
        _call(visual, _Vis.TransformObj, "SetTransform", (P,), mt)

    def clip_anim(self, visual: int, fitted: tuple[Any, Any], duration: float) -> None:
        """An animated rounded clip (``fit`` of left, top, right, bottom, top radius, bottom radius)."""
        rc = self._keep(_new(self.dc, _Dev.CreateRectangleClip, "CreateRectangleClip"))
        coeffs, end = fitted
        rows = [(_Clip.Left, 0), (_Clip.Top, 1), (_Clip.Right, 2), (_Clip.Bottom, 3)]
        rows += [(slots, 4) for slots in _Clip.TopRadii] + [(slots, 5) for slots in _Clip.BottomRadii]
        for slots, i in rows:
            self.set(rc, slots, "RectangleClip", (coeffs[i], end[i]), duration)
        _call(visual, _Vis.ClipObj, "SetClip", (P,), rc)

    def clip(self, visual: int, rect: tuple[float, float, float, float]) -> None:
        r = _RECTF(*rect)
        _call(visual, _Vis.ClipRect, "SetClip", (ctypes.POINTER(_RECTF),), ctypes.byref(r))

    def matrix(self, visual: int, m: Sequence[float]) -> None:
        mm = _MATRIX(*m)
        _call(visual, _Vis.TransformMatrix, "SetTransform", (ctypes.POINTER(_MATRIX),), ctypes.byref(mm))

    def commit(self, wait: bool = True) -> None:
        """``wait`` False: don't wait for the compositor to take it (the pill's fade: the window loop goes on)."""
        _call(self.dc, _Dev.Commit, "Commit", ())
        if wait:
            _call(self.dc, _Dev.WaitForCommitCompletion, "WaitForCommitCompletion", ())
        if not self.shown:
            _U.ShowWindow(self.hwnd, 4)  # SW_SHOWNOACTIVATE
            self.shown = True

    def play(self, duration: float, at: Optional[tuple[float, Callable[[], None]]] = None) -> int:
        """Commit and wait until the compositor has played ``duration`` seconds; returns the screen
        refreshes seen meanwhile (the frame rate the motion ran at). ``at`` = (seconds, function):
        called once that far into the motion (the tray icon reacting)."""
        self.commit()
        t0 = time.perf_counter()
        frames = 0
        while time.perf_counter() - t0 < duration:
            if not vsync():
                time.sleep(1 / 120)
            frames += 1
            if at is not None and time.perf_counter() - t0 >= at[0]:
                with contextlib.suppress(Exception):
                    at[1]()
                at = None
        vsync()  # the last value is on screen
        return frames

    def close(self) -> None:
        if self.hwnd:
            with contextlib.suppress(Exception):
                _U.DestroyWindow(self.hwnd)
            self.hwnd = None
        for obj in reversed(self._objs):
            _release(obj)
        self._objs.clear()
        with contextlib.suppress(Exception):  # nothing left on screen from this scene
            _call(self.dc, _Dev.Commit, "Commit", ())


def surface_pixels(surf: Any) -> tuple[Any, int, int, int]:
    """(pixels, w, h, pitch) of a premultiplied BGRA pygame surface without a copy where possible."""
    import pygame

    w, h = surf.get_size()
    if surf.get_bitsize() == 32 and surf.get_masks()[:3] == (0xFF0000, 0xFF00, 0xFF):
        return surf._pixels_address, w, h, surf.get_pitch()
    data = pygame.image.tobytes(surf, "BGRA")
    return data, w, h, w * 4


def _segments(duration: float) -> int:
    return max(6, round(duration * SEGMENTS_PER_SECOND))


# -- the scenes -------------------------------------------------------------------------------------
class MorphScene:
    """The resize morph: the old picture shows at once where the window is (``__init__``); ``play``
    moves it into the new one. With the window's parts (``morphplan``: phone, pill bar, panel) each
    part moves on its own on a spring; without them the whole picture scales and cross-fades."""

    def __init__(self, old: Any, window: Rect, parts: Optional[dict] = None) -> None:
        # the new size isn't known yet: the window and the work area of its monitor (the new one stays inside it,
        # viewer.fit_on_monitor), with room for the spring's overshoot
        work = [w for m, w in monitors() if m[0] <= (window[0] + window[2]) // 2 < m[2]
                and m[1] <= (window[1] + window[3]) // 2 < m[3]]
        pad = 0.04 * max(window[2] - window[0], window[3] - window[1])
        self.scene = Scene(compositor(), overlay_rect([window] + work[:1], pad))
        try:
            self.start, self.old_pic, self.old_parts = window, old, parts
            self.old_size = old.get_size()
            ox, oy = self.scene.origin
            self.old = self.scene.visual(self.scene.root, self.scene.surface(*surface_pixels(old)))
            self.scene.set(self.old, (_Vis.OffsetXAnim, _Vis.OffsetX), "SetOffsetX", window[0] - ox)
            self.scene.set(self.old, (_Vis.OffsetYAnim, _Vis.OffsetY), "SetOffsetY", window[1] - oy)
            self.scene.commit()
        except Exception:
            self.scene.close()
            raise

    def play(self, new: Any, window: Rect, duration: float, parts: Optional[dict] = None) -> tuple[int, float]:
        """Returns (screen refreshes seen, seconds played)."""
        if self.old_parts is not None and parts is not None:
            return self._play_parts(new, window, parts)
        sc = self.scene
        ox, oy = sc.origin
        m = morph_motion(self.start, window, duration)
        n = _segments(duration)
        rect, rect_end = fit(m["rect"], duration, n)
        nw, nh = new.get_size()
        newv = sc.visual(sc.root, sc.surface(*surface_pixels(new)), above=self.old)
        for v, (w, h), alpha in ((self.old, self.old_size, "old_alpha"), (newv, (nw, nh), "new_alpha")):
            sc.set(v, (_Vis.OffsetXAnim, _Vis.OffsetX), "SetOffsetX", (rect[0] - [ox, 0, 0, 0], rect_end[0] - ox), duration)
            sc.set(v, (_Vis.OffsetYAnim, _Vis.OffsetY), "SetOffsetY", (rect[1] - [oy, 0, 0, 0], rect_end[1] - oy), duration)
            s = sc.scale(v)
            sc.set(s, (_Scale.ScaleXAnim, _Scale.ScaleX), "SetScaleX", (rect[2] / w, rect_end[2] / w), duration)
            sc.set(s, (_Scale.ScaleYAnim, _Scale.ScaleY), "SetScaleY", (rect[3] / h, rect_end[3] / h), duration)
            sc.set(sc.effect(v), (_Effect.OpacityAnim, _Effect.Opacity), "SetOpacity", fit(m[alpha], duration, n), duration)
        return sc.play(duration), duration

    def _play_parts(self, new: Any, window: Rect, parts: dict) -> tuple[int, float]:
        from phonyscreen import morphplan

        sc = self.scene
        ox, oy = sc.origin
        plan, T = morphplan.plan(self.start[:2], self.old_parts, window[:2], parts)
        n = _segments(T)
        pics = {"old": self.old_pic, "new": new}
        above = None
        for part in plan:
            pic = pics[part.which]
            pw, ph = pic.get_size()
            x, y, w, h = part.src
            x0, y0 = max(0, x), max(0, y)
            x1, y1 = min(pw, x + w), min(ph, y + h)
            if x1 <= x0 or y1 <= y0:
                continue
            crop = pic.subsurface((x0, y0, x1 - x0, y1 - y0)).copy()
            outer = sc.visual(sc.root, above=above)
            above = outer
            inner = sc.visual(outer, sc.surface(*surface_pixels(crop)))
            if (x0, y0) != (x, y):  # (cut at the picture's edge: the part's own pixels start further in)
                sc.set(inner, (_Vis.OffsetXAnim, _Vis.OffsetX), "SetOffsetX", x0 - x)
                sc.set(inner, (_Vis.OffsetYAnim, _Vis.OffsetY), "SetOffsetY", y0 - y)
            coeffs, end = fit(part.matrix, T, n)
            coeffs[4, :, 0] -= ox  # screen -> the overlay's pixels
            coeffs[5, :, 0] -= oy
            end = end - np.array([0, 0, 0, 0, ox, oy], np.float64)
            sc.matrix_anim(outer, (coeffs, end), T)
            if part.clip is not None:
                sc.clip_anim(inner, fit(part.clip, T, n), T)
            if part.alpha is not None:
                sc.set(sc.effect(outer), (_Effect.OpacityAnim, _Effect.Opacity), "SetOpacity", fit(part.alpha, T, n), T)
        _call(sc.root, _Vis.RemoveVisual, "RemoveVisual", (P,), self.old)  # the parts take over in one frame
        return sc.play(T), T

    def close(self) -> None:
        self.scene.close()


class PillScene:
    """The pill bar fading away or coming back (v0.7 R7, pillfade.py): its picture (premultiplied BGRA) at
    ``rect`` (screen pixels: x, y, w, h), scaled about its middle, drifting and fading as its visibility ``vis``
    (seconds -> 1 there .. 0 gone) goes for ``duration`` seconds. Never waits: the compositor plays it while the
    window loop goes on (the phone's picture keeps its frame rate); ``close`` once it is over or replaced."""

    def __init__(self, pic: Any, rect: tuple[int, int, int, int], vis: Callable[[Any], Any], duration: float,
                 ui: float) -> None:
        from phonyscreen import morphplan, pillfade

        t0 = time.perf_counter()
        x, y, w, h = rect
        pad = pillfade.DRIFT * ui + 0.05 * w + 4  # room for the drift and the spring's overshoot
        self.scene = Scene(compositor(), overlay_rect([(x, y, x + w, y + h)], pad))
        try:
            sc = self.scene
            t1 = time.perf_counter()
            ox, oy = sc.origin
            outer = sc.visual(sc.root)
            sc.visual(outer, sc.surface(*surface_pixels(pic)))
            t2 = time.perf_counter()

            def matrix(t: Any) -> Any:
                s, dy, _a = pillfade.pose(vis(t), ui)
                return morphplan.affine(w, h, x + w / 2 - ox, y + h / 2 + dy - oy, s, s, 0.0)

            def alpha(t: Any) -> Any:
                return pillfade.pose(vis(t), ui)[2]

            n = _segments(duration)
            sc.matrix_anim(outer, fit(matrix, duration, n), duration)
            sc.set(sc.effect(outer), (_Effect.OpacityAnim, _Effect.Opacity), "SetOpacity", fit(alpha, duration, n),
                   duration)
            t3 = time.perf_counter()
            sc.commit(wait=False)  # (never waits: the phone's picture goes on; the window lets go of the pill a
            # loop turn later, when this is on screen)
            t4 = time.perf_counter()
            self.timing = tuple(round((b - a) * 1000, 1) for a, b in ((t0, t1), (t1, t2), (t2, t3), (t3, t4)))
        except Exception:
            self.scene.close()
            raise

    def close(self) -> None:
        self.scene.close()


MAX_SKIP = 0.08  # at most this much of a motion's time may go to building it (it then plays faster)
_build_est: dict[str, float] = {"genie": 0.05}  # the last build times (seconds), to plan for the next


def first_time(fn: Callable[[Any], Any], duration: float, level: float) -> float:
    """The first time (seconds) a rising curve reaches ``level`` (``duration`` if never)."""
    t = np.linspace(0.0, duration, 241)
    hit = np.nonzero(np.asarray(fn(t)) >= level)[0]
    return float(t[hit[0]]) if len(hit) else duration


ARRIVE = 0.85  # how far into the icon the window is when the icon reacts


def tray_scene(effect: str, src: Any, window: Rect, icon: Rect, side: str, forward: bool, duration: float,
               at_start: Callable[[], None], turned: Optional[Any] = None,
               arrived: Optional[Callable[[], None]] = None) -> tuple[int, float]:
    """Scale or Genie into the tray icon (``forward``) or out of it. The overlay shows the first frame,
    then ``at_start`` runs (hide the window / nothing), then the motion plays; ``arrived`` runs as the
    window reaches the icon (into the tray only). For the genie, ``turned`` is the picture turned
    towards the icon (minimize.surface_to_canonical). Returns (screen refreshes seen, seconds played).

    The time spent building (the genie's strips: ~50 ms on the owner's PC) is taken from the motion,
    which plays that much faster and so ends when it would have (cutting its start instead made the
    bend jump); into the tray the window's picture shows at once while the strips are built, and the
    window hides under it. Scale out of the tray is a spring (morphplan's), its length from the
    distance."""
    from phonyscreen import morphplan

    t_call = time.perf_counter()
    if effect != "genie" and not forward:
        x0, y0, w, h = scale_at(window, icon, np.array([1.0]))[:, 0]  # (in the icon)
        duration = morphplan.duration_for(math.hypot(window[0] - x0, window[1] - y0)
                                          + max(window[2] - window[0] - w, window[3] - window[1] - h) / 2)
    pad = 0.04 * max(window[2] - window[0], window[3] - window[1]) + 8  # Scale's spring overshoots a little
    sc = Scene(compositor(), overlay_rect([window, icon], pad))
    try:
        ox, oy = sc.origin
        still = None
        if forward and effect == "genie":
            still = sc.visual(sc.root, sc.surface(*surface_pixels(src)))
            sc.set(still, (_Vis.OffsetXAnim, _Vis.OffsetX), "SetOffsetX", window[0] - ox)
            sc.set(still, (_Vis.OffsetYAnim, _Vis.OffsetY), "SetOffsetY", window[1] - oy)
            sc.commit()
            vsync()
            at_start()
        t_build = time.perf_counter()
        lost = min(MAX_SKIP, duration / 4, t_build - t_call + _build_est.get(effect, 0.0))
        dur = duration - lost
        n = _segments(dur)

        def prog(t: Any) -> Any:
            p = np.asarray(t, np.float64) / dur
            return p if forward else 1 - p

        if effect == "genie":
            sc.set(sc.effect(sc.root), (_Effect.OpacityAnim, _Effect.Opacity), "SetOpacity",
                   fit(lambda t: genie_alpha(prog(t)), dur, n), dur)
            _genie(sc, turned if turned is not None else src, window, icon, side, prog, dur)
            arrive_t = first_time(lambda t: genie_slide(prog(t)), dur, ARRIVE)
        else:
            if forward:
                def ease(t: Any) -> Any:
                    return np_ease_in(prog(t))
            else:
                def ease(t: Any) -> Any:
                    return 1 - morphplan.spring(t, dur)
            sc.set(sc.effect(sc.root), (_Effect.OpacityAnim, _Effect.Opacity), "SetOpacity",
                   fit(lambda t: scale_alpha(ease(t)), dur, n), dur)
            w, h = src.get_size()
            v = sc.visual(sc.root, sc.surface(*surface_pixels(src)))
            r, r_end = fit(lambda t: scale_at(window, icon, ease(t)), dur, n)
            sc.set(v, (_Vis.OffsetXAnim, _Vis.OffsetX), "SetOffsetX", (r[0] - [ox, 0, 0, 0], r_end[0] - ox), dur)
            sc.set(v, (_Vis.OffsetYAnim, _Vis.OffsetY), "SetOffsetY", (r[1] - [oy, 0, 0, 0], r_end[1] - oy), dur)
            s = sc.scale(v)
            sc.set(s, (_Scale.ScaleXAnim, _Scale.ScaleX), "SetScaleX", (r[2] / w, r_end[2] / w), dur)
            sc.set(s, (_Scale.ScaleYAnim, _Scale.ScaleY), "SetScaleY", (r[3] / h, r_end[3] / h), dur)
            arrive_t = first_time(ease, dur, ARRIVE)
        if effect == "genie":
            _build_est["genie"] = time.perf_counter() - t_build
        at = (arrive_t, arrived) if forward and arrived is not None else None
        if still is not None:  # the strips take its place in the same frame
            _call(sc.root, _Vis.RemoveVisual, "RemoveVisual", (P,), still)
            frames = sc.play(dur, at)
        elif forward:  # the first frame covers the window before it goes
            sc.commit()
            vsync()
            at_start()
            frames = sc.play(dur, at)
        else:
            frames = sc.play(dur)
            at_start()
            vsync()
        return frames, dur
    finally:
        sc.close()


def _genie(sc: Scene, turned: Any, window: Rect, icon: Rect, side: str, prog: Callable[[Any], Any],
           duration: float) -> None:
    from phonyscreen import minimize  # (minimize imports this module lazily: no cycle at import)

    win_c = minimize._rect_to_canonical(window, side)
    icon_c = minimize._rect_to_canonical(icon, side)
    ws, hs = turned.get_size()
    starts = np.arange(0, hs, GENIE_BAND)
    ends = np.minimum(starts + GENIE_BAND, hs)
    shift, strips, ty = genie_motion(win_c, icon_c, (starts + ends) / 2, "pour")
    ox, oy = sc.origin
    m11, m12, m21, m22 = SIDE_MATRIX[side]
    layer = sc.visual(sc.root)
    sc.matrix(layer, (m11, m12, m21, m22, -ox, -oy))  # canonical -> the overlay's pixels
    canvas = sc.visual(layer)
    sc.clip(canvas, (-1e6, -1e6, 1e6, ty))  # what has poured into the icon is gone
    slider = sc.visual(canvas)
    n = 8  # strips: few segments (hundreds of gentle curves; the build is the latency)
    sh, sh_end = fit(lambda t: shift(prog(t)), duration, n)
    sc.set(slider, (_Vis.OffsetYAnim, _Vis.OffsetY), "SetOffsetY", (sh, sh_end), duration)
    surf = sc.surface(*surface_pixels(turned))
    xs, xs_end = fit(lambda t: strips(prog(t)), duration, n)  # [2, strips, n, 4]
    above = None
    T0 = win_c[1]
    for i, (s0, s1) in enumerate(zip(starts.tolist(), ends.tolist())):
        v = sc.visual(slider, surf, above=above)
        above = v
        sc.clip(v, (0, s0, ws, s1))
        sc.set(v, (_Vis.OffsetYAnim, _Vis.OffsetY), "SetOffsetY", T0)
        sc.set(v, (_Vis.OffsetXAnim, _Vis.OffsetX), "SetOffsetX", (xs[0, i], xs_end[0, i]), duration)
        s = sc.scale(v)
        sc.set(s, (_Scale.ScaleXAnim, _Scale.ScaleX), "SetScaleX", (xs[1, i] / ws, xs_end[1, i] / ws), duration)


def available() -> bool:
    return sys.platform == "win32" and not _failed


def describe() -> str:
    return _comp.driver if _comp is not None else ("unavailable" if _failed else "not started")

