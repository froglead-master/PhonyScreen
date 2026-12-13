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
import math
import time
from typing import Any, Optional

import pygame

from phonyscreen import style

logger = logging.getLogger(__name__)

BLUR = 18  # px at 100 %: how far the shadow spreads
OFFSET_Y = 7  # px at 100 %: how far below the phone it falls (light from above)
STRENGTH = 0.34  # its darkest, next to the phone's lower edge
SMALL = 4  # drawn and blurred at 1/SMALL of the size, then scaled up (soft anyway)
EDGE_PHONE = (255, 255, 255, 46)  # the hairline around the phone (always dark, in both themes)
EDGE_PANEL = {"dark": (255, 255, 255, 30), "light": (0, 0, 0, 34)}  # around the settings / photos panel
EDGE_W = 1.0  # px at 100 %


def parts(lay: Any, screen_radius: float) -> list[tuple[str, tuple[int, int, int, int], float]]:
    """What casts a shadow and gets a hairline: the phone (frame) and the open panel, as (kind, (x, y, w, h),
    corner radius) in window pixels; and the pill's place ("pill"), which casts none and is kept clear of the
    phone's shadow, whether it shows or has faded away (pillfade.py): the shadow never changes with it."""
    from phonyscreen import chrome

    f, b = lay.frame, lay.bar
    out = [("phone", (f.x, f.y, f.w, f.h), max(4.0, screen_radius + lay.bz)),
           ("pill", (b.x, b.y, b.w, b.h), b.h / 2)]  # no shadow there (a soft hole), shown or faded away
    if lay.panel is not None:
        p = lay.panel
        out.append(("panel", (p.x, p.y, p.w, p.h), chrome.px(44, lay.ui) / 2))
    return out


def rounded(w: int, h: int, r: float, color: tuple, width: float = 0.0) -> pygame.Surface:
    """``style.round_rect``'s picture, made from its corners: it draws at 4x and shrinks, which for a window-sized
    shape is millions of pixels (seconds on CI's runners). Only the corners need that: a small rounded square's
    corners go to the four corners, its middle row and column are stretched along the straight sides."""
    r = max(0.0, min(r, w / 2, h / 2))
    c = int(math.ceil(r + width)) + 1
    n = 2 * c + 2
    if w <= n or h <= n:
        return style.round_rect(w, h, r, color, width)
    sq = style.round_rect(n, n, r, color, width)
    out = pygame.Surface((w, h), pygame.SRCALPHA)
    copy = pygame.BLEND_RGBA_MAX  # (onto nothing: an exact copy, not blended with black)
    for (dx, dy), (sx, sy) in (((0, 0), (0, 0)), ((w - c, 0), (n - c, 0)), ((0, h - c), (0, n - c)),
                               ((w - c, h - c), (n - c, n - c))):
        out.blit(sq, (dx, dy), (sx, sy, c, c), special_flags=copy)
    top, bottom = sq.subsurface((c, 0, 1, c)), sq.subsurface((c, n - c, 1, c))
    left, right = sq.subsurface((0, c, c, 1)), sq.subsurface((n - c, c, c, 1))
    out.blit(pygame.transform.scale(top, (w - 2 * c, c)), (c, 0), special_flags=copy)
    out.blit(pygame.transform.scale(bottom, (w - 2 * c, c)), (c, h - c), special_flags=copy)
    out.blit(pygame.transform.scale(left, (c, h - 2 * c)), (0, c), special_flags=copy)
    out.blit(pygame.transform.scale(right, (c, h - 2 * c)), (w - c, c), special_flags=copy)
    out.fill(sq.get_at((c, c)), (c, c, w - 2 * c, h - 2 * c))
    return out


def margin(ui: float) -> int:
    """How far the shadow's picture reaches past the window on every side."""
    return round((BLUR + OFFSET_Y) * ui) + 2


def render(shapes: list[tuple[str, tuple[int, int, int, int], float]], size: tuple[int, int], ui: float,
           theme: str = "dark") -> pygame.Surface:
    """The shadow window's picture for a window of ``size``: ``margin(ui)`` larger on every side, premultiplied
    alpha. Black shadow, the shapes cut out, hairlines over their edges."""
    m = margin(ui)
    w, h = size[0] + 2 * m, size[1] + 2 * m
    # 1. the shapes, small, moved down, blurred, scaled up: the soft shadow
    k = SMALL
    sw, sh = max(1, -(-w // k)), max(1, -(-h // k))
    small = pygame.Surface((sw, sh), pygame.SRCALPHA)
    dy = OFFSET_Y * ui
    casting = [sh for sh in shapes if sh[0] != "pill"]
    for _kind, (x, y, pw, ph), r in casting:
        sx, sy = (x + m) / k, (y + m + dy) / k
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
    # 3. the shapes cut out: never over the phone's picture or the panel (soft at the curves, like the hairline)
    for _kind, (x, y, pw, ph), r in casting:
        out.blit(rounded(pw, ph, r, (0, 0, 0)), (x + m, y + m), special_flags=pygame.BLEND_RGBA_SUB)
    # 4. the hairlines, centred on the window's (jagged) edge
    ew = max(1.0, EDGE_W * ui)
    for kind, (x, y, pw, ph), r in casting:
        color = EDGE_PHONE if kind == "phone" else EDGE_PANEL.get(theme, EDGE_PANEL["dark"])
        half = ew / 2
        ring = rounded(round(pw + ew), round(ph + ew), r + half, color, ew)
        out.blit(ring, (round(x + m - half), round(y + m - half)))
    return out.premul_alpha()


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
        self._hook = self._follow
        minimize.POS_HOOKS.append(self._hook)

    def set_picture(self, pic: pygame.Surface, margin_px: int) -> None:
        """A new picture (premultiplied, BGRA in memory), placed ``margin_px`` up and left of the window."""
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
            blend = minimize._BLEND(0, 0, 255, 1)
            W.u.UpdateLayeredWindow(self.hwnd, self.screen_dc, minimize.ctypes.byref(pt),
                                    minimize.ctypes.byref(minimize.wintypes.SIZE(w, h)), self.mem_dc,
                                    minimize.ctypes.byref(minimize.wintypes.POINT(0, 0)), 0,
                                    minimize.ctypes.byref(blend), 2)  # ULW_ALPHA
            W.g.SelectObject(self.mem_dc, old)
        finally:
            W.g.DeleteObject(bmp)
        self.margin, self.has_picture = margin_px, True
        self._apply()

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

    def hide(self) -> None:
        """Out of sight for now (the resize morph, the tray animation)."""
        self.wanted = False
        self._apply()

    def show(self) -> None:
        self.wanted = True
        self._apply()

    def _apply(self) -> None:
        from phonyscreen import winwindow

        self._set_shown(self.wanted and self.has_picture and winwindow.is_on_screen(self.owner))

    def _set_shown(self, on: bool) -> None:
        if on != self.shown:
            self.shown = on
            self._W.u.ShowWindow(self.hwnd, 4 if on else 0)  # SW_SHOWNOACTIVATE / SW_HIDE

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
        if owner:
            try:
                self.win = ShadowWindow(owner)
            except Exception as e:
                logger.info("no window shadow: %s", e)

    def update(self, lay: Any, screen_radius: float, theme: str, force: bool = False) -> None:
        if self.win is None:
            return
        shapes = parts(lay, screen_radius)
        key = (tuple(shapes), lay.size, round(lay.ui, 3), theme)
        if key == self._key and not force:
            return
        self._key = key
        t0 = time.perf_counter()
        try:
            pic = render(shapes, lay.size, lay.ui, theme)
            self.win.set_picture(pic, margin(lay.ui))
        except Exception:
            logger.exception("window shadow")
            return
        logger.debug("window shadow: %dx%d in %.1f ms", *pic.get_size(), (time.perf_counter() - t0) * 1000)

    def hide(self) -> None:
        if self.win is not None:
            self.win.hide()

    def show(self) -> None:
        if self.win is not None:
            self.win.show()

    def close(self) -> None:
        if self.win is not None:
            self.win.close()
            self.win = None
