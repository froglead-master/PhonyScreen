"""A soft shadow and a hairline edge around the window (v0.7 R9, owner: do it), so the dark phone keeps its outline
on a dark wallpaper and stands off a light one.

The window is shaped (SetWindowRgn), which gives it no shadow of its own and a jagged outline. Here a click-through
layered window (per-pixel alpha) is **owned** by it: Windows keeps an owned window right above its owner in the
z-order (topmost with it, hidden with it when minimized), so it never has to be re-stacked. Being above, its
picture has the window's shape cut out (it never dims the phone's picture), and it draws the hairline right over
the window's jagged edge, smoothing it.

- The shadow is mostly below the phone (light from above) and keeps a soft hole where the pill is: the pill fades
  away and back (pillfade.py) without the shadow changing. The pill keeps its own edge line.
- ``render`` is pure pygame (tests compose it over dark and light backgrounds): the shapes drawn small, blurred
  and scaled up (a few ms), the shapes cut out at full size, the hairlines on top. Done only when the window's
  layout or the theme changes, never per frame.
- ``ShadowWindow`` follows the window's moves from inside its own window procedure (minimize.py's subclass,
  ``POS_HOOKS``): a drag runs in Windows' move loop, where the window loop doesn't, and the move is seen before
  it happens (WM_WINDOWPOSCHANGING), so both land in the same screen refresh.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from typing import Any, Callable, Optional

import numpy as np
import pygame

from phonyscreen import phoneshape, style

logger = logging.getLogger(__name__)

BLUR = 18  # px at 100 %: how far the shadow spreads
OFFSET_Y = 7  # px at 100 %: how far below the phone it falls (light from above)
STRENGTH = 0.34  # its darkest, next to the phone's lower edge
SMALL = 4  # drawn and blurred at 1/SMALL of the size, then scaled up (soft anyway)
EDGE_PHONE = (255, 255, 255, 46)  # the hairline around the phone (always dark, in both themes)
EDGE_PANEL = {"dark": (255, 255, 255, 30), "light": (0, 0, 0, 34)}  # around the settings / photos panel
BAND = (64, 64, 70)  # the phone's metal band (viewer.BEZEL_BAND): the pixels its outer curve cuts through are drawn here


def line(ui: float) -> int:
    """The hairline's width: whole pixels at every Windows scale (100-175 %: 1, 200 %: 2). 1.25 or 1.5 px were blurred, and
    sat half a pixel off, differently on each side."""
    return max(1, round(0.75 * ui))


def band(ui: float) -> int:
    """The metal band's width, whole pixels too (100 %: 1, from 125 %: 2)."""
    return max(1, round(1.25 * ui))


def parts(lay: Any, screen_radius: float, nav: bool = True) -> list[tuple[str, tuple[int, int, int, int], Any]]:
    """What casts a shadow and gets a hairline: the phone (frame) and the open panel, as (kind, (x, y, w, h),
    the screen's corner radius and the frame's width; the panel: its corner's radius, and whether its left side is
    Settings' list of pages (``nav``: another colour)) in window pixels; and the pill's place ("pill"), which casts none and is kept clear of the
    phone's shadow, whether it shows or has faded away (pillfade.py): the shadow never changes with it."""
    from phonyscreen import chrome

    f, b = lay.frame, lay.bar
    out = [("phone", (f.x, f.y, f.w, f.h), (screen_radius, lay.bz)),
           ("pill", (b.x, b.y, b.w, b.h), b.h / 2)]  # no shadow there (a soft hole), shown or faded away
    if lay.panel is not None:
        p = lay.panel
        out.append(("panel", (p.x, p.y, p.w, p.h), (chrome.px(44, lay.ui) / 2, nav)))
    return out


def margin(ui: float) -> int:
    """How far the shadow's picture reaches past the window on every side."""
    return round((BLUR + OFFSET_Y) * ui) + 2


def _covers(kind: str, w: int, h: int, r: Any, wide: int) -> tuple[Any, Any]:
    """The top left corner of a part and of the same moved outwards by ``wide``: how much of each pixel lies inside, as big as
    the corner reaches, both with the outer one's corner at (0, 0)."""
    if kind == "phone":
        radius, out = round(phoneshape.fits(w - 2 * r[1], h - 2 * r[1], r[0]), 3), r[1]
        outer, inner = phoneshape.corner_cover(radius, out + wide), phoneshape.corner_cover(radius, out)
    else:
        outer, inner = phoneshape.round_cover(r[0] + wide), phoneshape.round_cover(r[0])
    a, b = np.ones((outer.shape[0],) * 2, np.float32), np.ones((outer.shape[0],) * 2, np.float32)
    a[...] = outer
    b[:wide], b[:, :wide] = 0, 0
    q = min(inner.shape[0], b.shape[0] - wide)
    b[wide:wide + q, wide:wide + q] = inner[:q, :q]
    return a, b


def _put(alpha: Any, rgb: Any, o: Any, i: Any, line_color: tuple, own: tuple) -> None:
    """One stretch of an edge, in place: ``o`` / ``i`` = how much of each pixel lies inside the line's outer edge / the part."""
    a = alpha.astype(np.float32) / 255
    c = rgb.astype(np.float32) * a[..., None]  # (premultiplied)
    a, c = a * (1 - i), c * (1 - i)[..., None]  # nothing of the shadow inside the part
    t = np.clip(o - i, 0, 1) * (line_color[3] / 255)
    a, c = a * (1 - t) + t, c * (1 - t)[..., None] + t[..., None] * np.array(line_color[:3], np.float32)
    t = np.where(i < phoneshape.WHOLE, i, 0)  # the pixels the curve cuts through, in the part's own colour
    a, c = a + t, c + t[..., None] * np.array(own[:3], np.float32)
    alpha[...] = np.clip(a * 255 + 0.5, 0, 255).astype(np.uint8)
    rgb[...] = np.clip(c / np.maximum(a, 1e-4)[..., None] + 0.5, 0, 255).astype(np.uint8)


def _edge(out: pygame.Surface, box: tuple[int, int, int, int], kind: str, r: Any, wide: int, color: tuple,
          own: tuple[tuple, tuple]) -> None:
    """Cuts a part out of the shadow and draws the line around it, exactly: per pixel, how much belongs to the shadow, the
    line and the part. (Blending smooth pictures onto each other left gaps and beads where two smooth edges met.) The pixels
    a curve only cuts through are drawn here, in the part's ``own`` colour (left, right); the window has only whole ones."""
    x, y, w, h = box
    outer, inner = _covers(kind, w, h, r, wide)
    n = min(outer.shape[0], (w + 2 * wide) // 2, (h + 2 * wide) // 2)
    outer, inner = outer[:n, :n], inner[:n, :n]
    alpha, rgb = pygame.surfarray.pixels_alpha(out), pygame.surfarray.pixels3d(out)
    left, top, right, bottom = x - wide, y - wide, x + w + wide, y + h + wide

    for flip_x, px, mine in ((1, slice(left, left + n), own[0]), (-1, slice(right - n, right), own[1])):
        for flip_y, py in ((1, slice(top, top + n)), (-1, slice(bottom - n, bottom))):
            _put(alpha[px, py], rgb[px, py], outer[::flip_x, ::flip_y], inner[::flip_x, ::flip_y], color, mine)
    # between the corners: the line along each side, then everything inside
    for px, py in ((slice(left + n, right - n), slice(top, y)), (slice(left + n, right - n), slice(y + h, bottom)),
                   (slice(left, x), slice(top + n, bottom - n)), (slice(x + w, right), slice(top + n, bottom - n))):
        shape = alpha[px, py].shape
        _put(alpha[px, py], rgb[px, py], np.ones(shape, np.float32), np.zeros(shape, np.float32), color, own[0])
    del alpha, rgb
    out.fill((0, 0, 0, 0), (left + n, y, w + 2 * wide - 2 * n, h))
    out.fill((0, 0, 0, 0), (x, top + n, w, h + 2 * wide - 2 * n))


def render(shapes: list[tuple[str, tuple[int, int, int, int], Any]], size: tuple[int, int], ui: float,
           theme: str = "dark", premultiplied: bool = True) -> pygame.Surface:
    """The shadow window's picture for a window of ``size``: ``margin(ui)`` larger on every side, premultiplied
    alpha (else straight). Black shadow, the shapes cut out, hairlines over their edges."""
    m = margin(ui)
    w, h = size[0] + 2 * m, size[1] + 2 * m
    # 1. the shapes, small, moved down, blurred, scaled up: the soft shadow
    k = SMALL
    sw, sh = max(1, -(-w // k)), max(1, -(-h // k))
    small = pygame.Surface((sw, sh), pygame.SRCALPHA)
    dy = OFFSET_Y * ui
    casting = [sh for sh in shapes if sh[0] != "pill"]
    for kind, (x, y, pw, ph), r in casting:
        sx, sy = (x + m) / k, (y + m + dy) / k
        r = r[0] + r[1] if kind == "phone" else r[0]  # (blurred: a quarter circle is as good)
        small.blit(style.round_rect(max(1, round(pw / k)), max(1, round(ph / k)), r / k, (0, 0, 0)),
                   (round(sx), round(sy)))
    radius = max(1, round(BLUR * ui / k / 2))
    small = pygame.transform.gaussian_blur(small, radius)
    small.fill((255, 255, 255, round(255 * STRENGTH)), special_flags=pygame.BLEND_RGBA_MULT)
    # 2. the pill's place: a soft hole, as blurred as the shadow (no edge where it ends)
    for _kind, (x, y, pw, ph), r in (sh for sh in shapes if sh[0] == "pill"):
        grow = BLUR * ui / 2
        hole = pygame.Surface(small.get_size(), pygame.SRCALPHA)
        hole.blit(style.round_rect(max(1, round((pw + 2 * grow) / k)), max(1, round((ph + 2 * grow) / k)),
                                   (r + grow) / k, (0, 0, 0)), (round((x + m - grow) / k), round((y + m - grow) / k)))
        hole = pygame.transform.gaussian_blur(hole, radius)
        small.blit(hole, (0, 0), special_flags=pygame.BLEND_RGBA_SUB)
    out = pygame.transform.smoothscale(small, (sw * k, sh * k)).subsurface((0, 0, w, h)).copy()
    # 3. the shapes cut out (never over the phone's picture or the panel), and around them the hairline
    for kind, (x, y, pw, ph), r in casting:
        line_color = EDGE_PHONE if kind == "phone" else EDGE_PANEL.get(theme, EDGE_PANEL["dark"])
        t = style.THEMES[theme if theme in style.THEMES else "dark"]
        own = (BAND, BAND) if kind == "phone" else (t["NAV_BG"] if r[1] else t["PANEL"], t["PANEL"])
        _edge(out, (x + m, y + m, pw, ph), kind, r, line(ui), line_color, own)
    return out.premul_alpha() if premultiplied else out


class _ThreadCalls:
    """Win32 calls with full prototypes on a private WinDLL, for the fade's thread."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
        u.ShowWindowAsync.argtypes, u.ShowWindowAsync.restype = [wintypes.HWND, ctypes.c_int], wintypes.BOOL
        u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        u.GetWindowThreadProcessId.restype = wintypes.DWORD
        k.GetCurrentThreadId.argtypes, k.GetCurrentThreadId.restype = [], wintypes.DWORD
        self.ShowWindowAsync, self._u, self._k = u.ShowWindowAsync, u, k

    def on_window_thread(self, hwnd: int) -> bool:
        return self._u.GetWindowThreadProcessId(hwnd, None) == self._k.GetCurrentThreadId()


_CALLS: Optional[_ThreadCalls] = None


def _thread_calls() -> _ThreadCalls:
    global _CALLS
    if _CALLS is None:
        _CALLS = _ThreadCalls()
    return _CALLS


class ShadowWindow:
    """The layered window owned by ``owner`` that shows ``render``'s picture around it."""

    def __init__(self, owner: int) -> None:
        from phonyscreen import minimize

        W = minimize._W
        if W is None or not owner:
            raise OSError("no Windows")
        self._W = W
        ex = minimize.WS_EX_LAYERED | minimize.WS_EX_TRANSPARENT | minimize.WS_EX_TOOLWINDOW | minimize.WS_EX_NOACTIVATE
        # (owned: hWndParent of a WS_POPUP is its owner)
        self.hwnd = W.u.CreateWindowExW(ex, "STATIC", None, minimize.WS_POPUP, 0, 0, 1, 1, owner, None, W.hinst, None)
        if not self.hwnd:
            raise OSError("couldn't create the shadow window")
        self.owner = owner
        self.screen_dc = W.u.GetDC(None)
        self.mem_dc = W.g.CreateCompatibleDC(self.screen_dc)
        self.margin = 0
        self.has_picture = False
        self.wanted = True  # shown whenever it has a picture (hide() / show() for the morph and the tray)
        self.shown = False
        self.alpha = 255  # the whole picture's opacity (fades: the resize morph, minimize / restore)
        self._fade_id = 0  # a newer fade (or hide / show) ends an older one
        self._fade_lock = threading.Lock()
        self._pending: Optional[tuple[pygame.Surface, int]] = None  # a picture that waits for a fade-out to end
        self._draw_lock = threading.Lock()  # set_picture from the window's thread or a fade's end
        self._hook = self._follow
        minimize.POS_HOOKS.append(self._hook)

    def set_picture(self, pic: pygame.Surface, margin_px: int) -> None:
        """A new picture (premultiplied, BGRA in memory), placed ``margin_px`` up and left of the window. While the
        old one fades out (the resize morph's start) it waits: the new layout's shadow never shows early."""
        with self._fade_lock:
            if self._fading_out:
                self._pending = (pic, margin_px)
                return
        with self._draw_lock:
            self._draw(pic, margin_px)
        self._apply()

    def _draw(self, pic: pygame.Surface, margin_px: int) -> None:
        from phonyscreen import minimize, winwindow

        wr = winwindow.window_rect(self.owner)
        if wr is None:
            return
        w, h = pic.get_size()
        W = self._W
        bmi = minimize._BMI()
        bmi.biSize = minimize.ctypes.sizeof(minimize._BMI) - minimize.ctypes.sizeof(minimize.wintypes.DWORD * 3)
        bmi.biWidth, bmi.biHeight, bmi.biPlanes, bmi.biBitCount = w, -h, 1, 32
        bits = minimize.ctypes.c_void_p()
        bmp = W.g.CreateDIBSection(self.mem_dc, minimize.ctypes.byref(bmi), 0, minimize.ctypes.byref(bits), None, 0)
        if not bmp:
            return
        try:
            if pic.get_bitsize() == 32 and pic.get_masks()[:3] == (0xFF0000, 0xFF00, 0xFF) and pic.get_pitch() == w * 4:
                minimize.ctypes.memmove(bits, pic._pixels_address, w * h * 4)
            else:
                minimize.ctypes.memmove(bits, pygame.image.tobytes(pic, "BGRA"), w * h * 4)
            old = W.g.SelectObject(self.mem_dc, bmp)
            pt = minimize.wintypes.POINT(wr[0] - margin_px, wr[1] - margin_px)
            blend = minimize._BLEND(0, 0, self.alpha, 1)
            W.u.UpdateLayeredWindow(self.hwnd, self.screen_dc, minimize.ctypes.byref(pt),
                                    minimize.ctypes.byref(minimize.wintypes.SIZE(w, h)), self.mem_dc,
                                    minimize.ctypes.byref(minimize.wintypes.POINT(0, 0)), 0,
                                    minimize.ctypes.byref(blend), 2)  # ULW_ALPHA
            W.g.SelectObject(self.mem_dc, old)
        finally:
            W.g.DeleteObject(bmp)
        self.margin, self.has_picture = margin_px, True

    _fading_out = False

    def _set_alpha(self, a: int) -> None:
        """The opacity only (the picture stays: no source DC)."""
        from phonyscreen import minimize

        self.alpha = max(0, min(255, int(a)))
        blend = minimize._BLEND(0, 0, self.alpha, 1)
        self._W.u.UpdateLayeredWindow(self.hwnd, None, None, None, None, None, 0, minimize.ctypes.byref(blend), 2)

    def fade(self, to: int, seconds: float, then: Optional[Callable[[], None]] = None) -> None:
        """From the opacity it has to ``to`` over ``seconds`` (ease-out), on a thread of its own: nothing waits for
        it. ``then`` runs at the end unless a newer fade, hide or show came first."""
        with self._fade_lock:
            self._fade_id += 1
            fid, start = self._fade_id, self.alpha
            self._fading_out = to < start

        def run() -> None:
            t0 = time.perf_counter()
            while True:
                k = min(1.0, (time.perf_counter() - t0) / max(seconds, 1e-3))
                with self._fade_lock:
                    if fid != self._fade_id:
                        return
                    self._set_alpha(round(start + (to - start) * (1 - (1 - k) ** 2)))
                if k >= 1.0:
                    break
                time.sleep(0.008)
            with self._fade_lock:
                if fid != self._fade_id:
                    return
                self._fading_out = False
            if then is not None:
                then()

        threading.Thread(target=run, daemon=True, name="shadow-fade").start()

    def _cancel_fade(self) -> None:
        with self._fade_lock:
            self._fade_id += 1
            self._fading_out = False
            pending, self._pending = self._pending, None
        if pending is not None:
            self.set_picture(*pending)

    def _follow(self, hwnd: int, changed: bool, x: Optional[int], y: Optional[int], flags: int) -> None:
        """From the owner's window procedure: it is about to move to (x, y) (``changed`` False:
        WM_WINDOWPOSCHANGING, so both move in the same screen refresh), or it was shown / hidden (True)."""
        if hwnd != self.owner:
            return
        if not changed and x is not None and y is not None and self.has_picture:
            # SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOREDRAW: just the position, at once
            self._W.u.SetWindowPos(self.hwnd, None, x - self.margin, y - self.margin, 0, 0, 0x1 | 0x4 | 0x10 | 0x8)
        elif changed and flags & 0x80:  # SWP_HIDEWINDOW (the tray)
            self._set_shown(False)
        elif changed and flags & 0x40:  # SWP_SHOWWINDOW
            self._apply()

    def hide(self, fade: float = 0.0) -> None:
        """Out of sight for now (the resize morph, the tray animation); with ``fade``, fading out first (a new
        picture meanwhile waits for it)."""
        self.wanted = False
        if fade > 0 and self.shown:
            self.fade(0, fade, then=self._faded_out)
            return
        self._cancel_fade()
        self._apply()

    def _faded_out(self) -> None:
        self._apply()
        self._set_alpha(255)  # (hidden: ready to show at once)
        with self._fade_lock:
            pending, self._pending = self._pending, None
        if pending is not None:
            self.set_picture(*pending)

    def show(self, fade: float = 0.0) -> None:
        """Shown again; with ``fade``, fading in from nothing (the morph's end, a restore)."""
        self._cancel_fade()
        self.wanted = True
        if fade > 0:
            self._set_alpha(0)
            self._apply()
            self.fade(255, fade)
            return
        if self.alpha != 255:
            self._set_alpha(255)
        self._apply()

    def clear(self) -> None:
        """See-through at once, still shown (minimized: Windows shows it again on its own when it's restored;
        ``show(fade=...)`` then brings it in)."""
        self._cancel_fade()
        self._set_alpha(0)

    def _apply(self) -> None:
        from phonyscreen import winwindow

        self._set_shown(self.wanted and self.has_picture and winwindow.is_on_screen(self.owner))

    def _set_shown(self, on: bool) -> None:
        if on != self.shown:
            self.shown = on
            cmd = 4 if on else 0  # SW_SHOWNOACTIVATE / SW_HIDE
            if _thread_calls().on_window_thread(self.hwnd):
                self._W.u.ShowWindow(self.hwnd, cmd)
            else:  # a fade's thread: ShowWindow would wait for the window's thread (busy in an animation)
                _thread_calls().ShowWindowAsync(self.hwnd, cmd)

    def close(self) -> None:
        from phonyscreen import minimize

        with contextlib.suppress(ValueError):
            minimize.POS_HOOKS.remove(self._hook)
        with contextlib.suppress(Exception):
            self._W.u.DestroyWindow(self.hwnd)
            self._W.g.DeleteDC(self.mem_dc)
            self._W.u.ReleaseDC(None, self.screen_dc)


class Shadow:
    """The viewer's handle: ``update`` after the layout or the theme changes, ``hide`` / ``show`` around the
    morph and the tray. Does nothing where there is no window (tests, other systems)."""

    def __init__(self, owner: Optional[int]) -> None:
        self.win: Optional[ShadowWindow] = None
        self._key: Any = None
        self._straight: Optional[pygame.Surface] = None  # the picture in straight alpha (``framed``)
        self._margin = 0
        if owner:
            try:
                self.win = ShadowWindow(owner)
            except Exception as e:
                logger.info("no window shadow: %s", e)

    def update(self, lay: Any, screen_radius: float, theme: str, force: bool = False, nav: bool = True) -> None:
        if self.win is None:
            return
        shapes = parts(lay, screen_radius, nav)
        key = (tuple(shapes), lay.size, round(lay.ui, 3), theme)
        if key == self._key and not force:
            return
        self._key = key
        t0 = time.perf_counter()
        try:
            straight = render(shapes, lay.size, lay.ui, theme, premultiplied=False)
            pic = straight.premul_alpha()
            self.win.set_picture(pic, margin(lay.ui))
        except Exception:
            logger.exception("window shadow")
            self._straight = None
            return
        self._straight, self._margin = straight, margin(lay.ui)
        logger.debug("window shadow: %dx%d in %.1f ms", *pic.get_size(), (time.perf_counter() - t0) * 1000)

    def framed(self, pic: pygame.Surface) -> Optional[tuple[pygame.Surface, int]]:
        """The window's picture (straight alpha, cut to its shape) with the shadow and the hairlines around it, as
        they are on screen (the shadow window lies over the window: its shapes are cut out, the hairlines cover
        the window's jagged edge); and how far it reaches past the window. For the tray animation, so nothing
        changes as it leaves or lands (owner 2026-12-14: coming out of the tray, the shadow came a moment after
        the window). None: no shadow, or not for this size."""
        sh = self._straight
        if self.win is None or sh is None:
            return None
        m = self._margin
        if (pic.get_width() + 2 * m, pic.get_height() + 2 * m) != sh.get_size():
            return None
        out = pygame.Surface(sh.get_size(), pygame.SRCALPHA)
        out.blit(pic, (m, m))
        out.blit(sh, (0, 0))
        return out, m

    def hide(self, fade: float = 0.0) -> None:
        if self.win is not None:
            self.win.hide(fade)

    def show(self, fade: float = 0.0) -> None:
        if self.win is not None:
            self.win.show(fade)

    def clear(self) -> None:
        if self.win is not None:
            self.win.clear()

    def restored(self, fade: float) -> None:
        """The window came back from being minimized: Windows showed the shadow again, see-through since
        ``clear``; it fades in (not otherwise: a window restored on its way out of the tray has it already)."""
        if self.win is not None and self.win.alpha == 0:
            self.win.show(fade)

    def close(self) -> None:
        if self.win is not None:
            self.win.close()
            self.win = None
