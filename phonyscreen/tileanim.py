"""Settings › Input: the gesture tiles play their gesture while the pointer is over them (v0.7.3, owner 2026-12-14).

Each tile (``panel.ACTIONS``: an action, an input, a way of doing it) gets a ``Scene``: the input's motion (a fingertip
or the pointer on the phone, the mouse's buttons and wheel, fingers on the touchpad) and, a beat later, its effect
on the phone (the page scrolling, the app shrinking Home, the cards of the App Switcher, ...). Samples approved by
the owner's review in two rounds (2026-12-14): the rest frame is the still picture itself, so a hover only adds the
phone's content; the still's motion stays as a faint path while the gesture plays and goes once it has passed; the
loop ends in a plain cross-fade back to the rest frame (an animated return reads as a second gesture); a clear rest
between loops. Mouse and touchpad tiles show the phone beside the device (their effect needs a screen to happen on),
also in their still pictures; its content stays simple: a few lines and one landmark.

Cost (frame rate first): frames are drawn once per tile, size and theme on a worker thread (``Player``; 0.5-2 ms a
frame at 100 % on the owner's PC, 1.5-5 ms at 150 %, faster than they play), kept in memory, and the window only
copies the hovered tile's frame over the cached panel. Windows' Animation effects off: no animation.
"""
from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable, Optional

import pygame

from phonyscreen import style
from phonyscreen.style import _arc_pts, _dot, _pointer, _rrect_pts, _stroke

FPS = 30
HOVER_IN = 0.2  # s: the still cross-fades into the clip's first frame
_W = (255, 255, 255, 255)


def clamp(v: float, a: float = 0.0, b: float = 1.0) -> float:
    return max(a, min(b, v))


def seg(t: float, t0: float, t1: float) -> float:
    """0..1 over [t0, t1]."""
    return clamp((t - t0) / (t1 - t0)) if t1 > t0 else float(t >= t1)


def ease(x: float) -> float:
    return x * x * (3 - 2 * x)


def ease_out(x: float) -> float:
    return 1 - (1 - x) ** 3


def guide_alpha(t: float, start: float, end: float) -> float:
    """The still's motion: full at rest, faint while the gesture plays (its path), gone once it has passed."""
    return (1 - 0.72 * seg(t, start - 0.15, start)) * (1 - seg(t, end - 0.05, end + 0.15))


# -- drawing ----------------------------------------------------------------------------------------------
Draw = Callable[[pygame.Surface, float], None]


class Canvas:
    """Layers of a frame: each ``draw(s, u)`` in grid units (``gw`` x 24), tinted, with an alpha."""

    def __init__(self, gs: int, gw: float = 24.0) -> None:
        self.gs, self.gw = gs, gw
        self.layers: list[tuple[Draw, tuple, float]] = []

    def add(self, draw: Draw, color: tuple, alpha: float = 1.0) -> None:
        if alpha > 0.01:
            self.layers.append((draw, tuple(color[:3]), min(1.0, alpha)))

    def render(self) -> pygame.Surface:
        w, h = round(self.gs * self.gw / 24), self.gs
        out = pygame.Surface((w, h), pygame.SRCALPHA)
        for draw, color, alpha in self.layers:
            m = style._tint(style._mask(w, h, lambda s, k: draw(s, h * k / 24)), color)
            if alpha < 1:
                m.fill((255, 255, 255, round(255 * alpha)), special_flags=pygame.BLEND_RGBA_MULT)
            out.blit(m, (0, 0))
        return out


def rect(x: float, y: float, w: float, h: float, r: float) -> Draw:
    def d(s: pygame.Surface, u: float) -> None:
        pygame.draw.rect(s, _W, pygame.Rect(round(x * u), round(y * u), max(1, round(w * u)), max(1, round(h * u))),
                         border_radius=max(0, round(r * u)))
    return d


def outline(x: float, y: float, w: float, h: float, r: float, width: float = 0.9) -> Draw:
    return lambda s, u: _stroke(s, _rrect_pts(x, y, w, h, max(0.3, r)), width, u, closed=True)


def clipped(draw: Draw, box: tuple) -> Draw:
    """``draw`` kept inside ``box`` (x, y, w, h in units): the phone's screen."""
    def d(s: pygame.Surface, u: float) -> None:
        old = s.get_clip()
        s.set_clip(pygame.Rect(round(box[0] * u), round(box[1] * u), round(box[2] * u), round(box[3] * u)))
        draw(s, u)
        s.set_clip(old)
    return d


def at(draw: Draw, ox: float, oy: float, k: float) -> Draw:
    """A 24-unit drawing (an icon) scaled by ``k`` and moved to (ox, oy)."""
    def d(s: pygame.Surface, u: float) -> None:
        tmp = pygame.Surface((max(1, round(24 * k * u)), max(1, round(24 * k * u))), pygame.SRCALPHA)
        draw(tmp, u * k)
        s.blit(tmp, (round(ox * u), round(oy * u)))
    return d


def ring(x: float, y: float, r: float, frac: float = 1.0, w: float = 1.0) -> Draw:
    """A circle round (x, y); ``frac`` < 1 = a ring filling clockwise from the top."""
    return lambda s, u: _stroke(s, _arc_pts(x, y, r, math.pi / 2, math.pi / 2 - 2 * math.pi * frac, 40), w, u)


def pill_filling(points: list, pad: float, frac: float) -> Draw:
    """A pill outline round ``points`` (side by side or one above the other), drawn ``frac`` of the way round from
    its top middle, clockwise: a hold on two fingers."""
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
    r = min(x1 - x0, y1 - y0) / 2
    pts = _rrect_pts(x0, y0, x1 - x0, y1 - y0, r)  # from the top right, anticlockwise
    pts = pts[::-1]  # clockwise
    top = min(range(len(pts)), key=lambda i: (abs(pts[i][1] - y0), abs(pts[i][0] - (x0 + x1) / 2)))
    pts = pts[top:] + pts[:top] + [pts[top]]
    n = max(2, round(len(pts) * frac))
    return lambda s, u: _stroke(s, pts[:n], 0.9, u)


def dot(x: float, y: float, r: float = 1.6) -> Draw:
    return lambda s, u: _dot(s, u, x, y, r)


# -- where things are: the phone alone, or the phone beside the device ----------------------------------------
@dataclass(frozen=True)
class Stage:
    gw: float  # canvas width in units (height 24)
    phone: tuple  # x, y, w, h, corner
    screen: tuple  # x, y, w, h
    dev: Optional[tuple] = None  # (ox, oy, k): the device's 24-unit drawing moved and scaled

    def pt(self, fx: float, fy: float) -> tuple[float, float]:
        """A point of the screen, as fractions of it."""
        x, y, w, h = self.screen
        return x + fx * w, y + fy * h

    def d(self, x: float, y: float) -> tuple[float, float]:
        """A point of the device's 24-unit drawing on the canvas."""
        ox, oy, k = self.dev or (0.0, 0.0, 1.0)
        return ox + x * k, oy + y * k

    @property
    def k(self) -> float:
        return (self.dev or (0, 0, 1.0))[2]


PHONE = Stage(24.0, (6.5, 1.5, 11.0, 18.0, 2.8), (7.6, 2.6, 8.8, 15.8))
# beside a device the phone is on the left (the input's badge sits bottom right): clear of it
PAD = Stage(32.0, (0.6, 1.4, 9.4, 19.8, 2.4), (1.7, 2.6, 7.2, 17.4), (10.26, -1.3, 0.9))
MOUSE = Stage(24.0, (0.6, 1.4, 9.4, 19.8, 2.4), (1.7, 2.6, 7.2, 17.4), (6.73, -1.2, 0.78))


def stage_for(frame: str) -> Stage:
    return {"g_pad": PAD, "g_mouse": MOUSE}.get(frame, PHONE)


# -- the effects on the phone ---------------------------------------------------------------------------------
def page_lines(st: Stage, off: float = 0.0, skip: tuple = ()) -> Draw:
    """A page of lines in the screen, moved up by ``off`` (fraction of its height); none where ``skip`` (y0, y1)."""
    x, y, w, h = st.screen
    step = h * 0.13

    def d(s: pygame.Surface, u: float) -> None:
        for i in range(14):
            yy = y + h * 0.08 + i * step - off * h
            if y + 0.4 <= yy <= y + h - 0.4 and not (skip and skip[0] <= yy <= skip[1]):
                ww = w * (0.75 if i % 3 else 0.48)
                _stroke(s, [(x + w * 0.12, yy), (x + w * 0.12 + ww, yy)], 1.0, u)
    return clipped(d, st.screen)


def app_box(st: Stage, k: float = 1.0, fx: float = 0.5, fy: float = 0.5) -> tuple:
    x, y, w, h = st.screen
    cx, cy = st.pt(fx, fy)
    return cx - w * k / 2, cy - h * k / 2, w * k, h * k


def grid(st: Stage) -> Draw:
    x, y, w, h = st.screen
    sq = w * 0.2

    def d(s: pygame.Surface, u: float) -> None:
        for row in range(3):
            for col in range(3):
                gx, gy = x + w * (0.14 + col * 0.29), y + h * (0.1 + row * 0.17)
                pygame.draw.rect(s, _W, pygame.Rect(round(gx * u), round(gy * u), round(sq * u), round(sq * u)),
                                 border_radius=round(sq * 0.28 * u))
    return d


class Effect:
    """What the phone shows: ``draw(c, t)``, its progress over time."""

    def __init__(self, st: Stage, start: float, end: float) -> None:
        self.st, self.start, self.end = st, start, end

    def landmark(self) -> tuple[tuple, float]:
        """The page's one picture: blue beside a device; light grey where the finger is on the phone itself, so it
        never merges with the blue finger and its path (review of #206: Scroll and Pinch on the touchscreen)."""
        return (style.ACCENT, 0.85) if self.st.dev is not None else (style.TEXT_SOFT, 0.7)

    def draw(self, c: Canvas, t: float) -> None:
        raise NotImplementedError


class Tap(Effect):  # a button lights up under the tap, with a ripple
    def draw(self, c: Canvas, t: float) -> None:
        st = self.st
        bx, by = st.pt(0.5, 0.5)
        x, y, w, h = st.screen
        c.add(page_lines(st, skip=(by - h * 0.1, by + h * 0.1)), style.MUTED, 0.9)
        p = seg(t, self.start, self.start + 0.35)
        flash = math.sin(math.pi * p) if 0 < p < 1 else 0.0
        bw, bh = w * 0.72, h * 0.13
        c.add(rect(bx - bw / 2, by - bh / 2, bw, bh, bh * 0.4), style.MUTED, 0.55 + 0.45 * flash)
        if 0 < p < 1:
            c.add(clipped(ring(bx, by, 1.2 + 3.2 * ease_out(p), w=0.8), st.screen), style.ACCENT, 1 - p)


class Hold(Effect):  # the item under the finger lifts, then a menu pops out of it
    def draw(self, c: Canvas, t: float) -> None:
        st = self.st
        x, y, w, h = st.screen
        ix, iy = st.pt(0.5, 0.5)
        c.add(page_lines(st, skip=(iy - h * 0.09, iy + h * 0.09)), style.MUTED, 0.9)
        lift = seg(t, self.start, self.end)
        iw, ih = w * 0.72, h * 0.12
        c.add(rect(ix - iw / 2, iy - ih / 2, iw, ih, ih * 0.4), style.MUTED, 0.55 + 0.3 * lift)
        pop = ease_out(seg(t, self.end, self.end + 0.2))
        if pop > 0:
            k = 0.7 + 0.3 * pop
            mw, mh = w * 0.8 * k, h * 0.3 * k
            mx, my = ix - mw / 2, iy + ih / 2 + h * 0.03
            c.add(rect(mx, my, mw, mh, 1.0), style.PILL_HOVER, pop)  # covers the lines under it
            c.add(rect(mx, my, mw, mh, 1.0), style.TEXT_SOFT, 0.75 * pop)
            for i in range(3):
                ly = my + mh * (0.25 + i * 0.25)
                c.add(lambda s, u, ly=ly: _stroke(s, [(mx + mw * 0.15, ly), (mx + mw * 0.7, ly)], 0.9, u),
                      style.PILL_HOVER, pop)


class Scroll(Effect):  # the page moves up, its one picture (the landmark) from low on the screen to near its top
    def draw(self, c: Canvas, t: float) -> None:
        st = self.st
        x, y, w, h = st.screen
        drag = ease(seg(t, self.start, self.end))
        coast = ease_out(seg(t, self.end, self.end + 0.55))
        off = 0.42 * drag + 0.2 * coast
        py = y + h * 0.6 - off * h  # the picture's top: fully visible in the lower third at rest
        ph = h * 0.2
        c.add(page_lines(st, off, skip=(py - h * 0.05, py + ph + h * 0.04)), style.MUTED, 0.9)
        c.add(clipped(rect(x + w * 0.12, py, w * 0.76, ph, 0.6), st.screen), *self.landmark())


class Home(Effect):  # the app shrinks away, the Home Screen comes
    def draw(self, c: Canvas, t: float) -> None:
        st = self.st
        shrink = ease(seg(t, self.start, self.end))
        fade = seg(t, self.end - 0.1, self.end + 0.15)
        c.add(grid(self.st), style.MUTED, 0.9 * seg(t, self.end - 0.15, self.end + 0.15))
        k = 1 - 0.72 * shrink
        bx = app_box(st, k, 0.5, 0.5 - 0.16 * shrink)
        c.add(rect(*bx, 1.4 * k), style.MUTED, 0.52 * (1 - fade))


class Switcher(Effect):  # the app shrinks into a card, held; let go, the other apps fan out from under it
    def __init__(self, st: Stage, start: float, end: float, fan_at: float) -> None:
        super().__init__(st, start, end)
        self.fan_at = fan_at

    def draw(self, c: Canvas, t: float) -> None:
        st = self.st
        x, y, w, h = st.screen
        card = ease(seg(t, self.start, self.end))
        fan = ease_out(seg(t, self.fan_at, self.fan_at + 0.35))
        k = 1 - 0.5 * card
        fx = 0.5 + 0.2 * fan
        for dx, a in ((-0.5, 0.6), (-0.25, 0.8)) if fan > 0.01 else ():
            b = app_box(st, k, fx + dx * fan, 0.5 - 0.03 * card)
            c.add(rect(*b, 1.2 * k), style.PILL_HOVER, 1.0)
            c.add(rect(*b, 1.2 * k), style.MUTED, 0.3 * fan)
            c.add(outline(*b, 1.2 * k), style.MUTED, a * fan)
        b = app_box(st, k, fx, 0.5 - 0.03 * card)
        if fan > 0.01:
            c.add(rect(*b, 1.2 * k), style.PILL_HOVER, 1.0)
        c.add(rect(*b, 1.4 * k), style.MUTED, 0.52 + 0.3 * fan)
        if fan > 0.01:
            c.add(outline(*b, 1.2 * k), style.TEXT_SOFT, 0.9 * fan)


class Back(Effect):  # the page slides off to the right, the one before it is under it
    def draw(self, c: Canvas, t: float) -> None:
        st = self.st
        x, y, w, h = st.screen
        p = ease(seg(t, self.start, self.end))
        c.add(page_lines(st), style.MUTED, 0.9)  # the page before
        c.add(clipped(rect(x + w * 0.12, y + h * 0.1, w * 0.76, h * 0.14, 0.6), st.screen), style.ACCENT, 0.85)
        dx = p * w
        c.add(clipped(rect(x + dx, y, w, h, 0.0), st.screen), style.PILL_HOVER, 1.0)  # this page, on top
        c.add(clipped(rect(x + dx, y, w, h, 1.2), st.screen), style.MUTED, 0.52)
        c.add(clipped(lambda s, u: _stroke(s, [(x + dx, y), (x + dx, y + h)], 0.8, u), st.screen), style.MUTED, p)


class Zoom(Effect):  # the picture grows
    def draw(self, c: Canvas, t: float) -> None:
        st = self.st
        x, y, w, h = st.screen
        p = ease(seg(t, self.start, self.end))
        k = 1 + 0.9 * p
        cx, cy = st.pt(0.5, 0.46)
        pw, ph = w * 0.56 * k, h * 0.26 * k
        c.add(page_lines(st, skip=(cy - ph / 2 - h * 0.05, cy + ph / 2 + h * 0.05)), style.MUTED, 0.9 * (1 - 0.6 * p))
        c.add(clipped(rect(cx - pw / 2, cy - ph / 2, pw, ph, 0.6 * k), st.screen), *self.landmark())


class Lock(Effect):  # the screen goes dark
    def draw(self, c: Canvas, t: float) -> None:
        st = self.st
        x, y, w, h = st.screen
        p = ease(seg(t, self.start, self.end))
        c.add(page_lines(st), style.MUTED, 0.9)
        c.add(clipped(rect(x - 0.5, y - 0.5, w + 1, h + 1, 1.4), st.screen), (0, 0, 0), 0.9 * p)
        lx, ly = st.pt(0.5, 0.32)
        k = w / 11
        c.add(at(style._ICONS["m_lock"], lx - 12 * k, ly - 12 * k, k), style.MUTED, p)


# -- scenes: the input's motion, the effect, the times -------------------------------------------------------
@dataclass
class Scene:
    gw: float
    length: float
    back0: float
    back1: float
    draw: Callable[[float, int], Canvas]


def _times(effect_end: float) -> tuple[float, float, float]:
    back0 = effect_end + 0.9
    return back0 + 0.3 + 0.4, back0, back0 + 0.3  # length, back0, back1


def _scene(frame: str, motion: str, action: str) -> Scene:
    st = stage_for(frame)
    gw = st.gw
    phone_frame = (lambda s, u: _stroke(s, _rrect_pts(*st.phone), 1.4, u, closed=True))
    device_frame: Optional[Draw] = None
    if st.dev is not None:
        ox, oy, k = st.dev
        device_frame = at(style._ICONS[frame], ox, oy, k)
    still_motion = at(style._ICONS[motion], *(st.dev or (0.0, 0.0, 1.0)))
    D = st.d
    kk = st.k

    # timings by kind of gesture
    drag0, drag1 = 0.45, 0.95
    click = 0.6
    hold0, hold1 = 0.45, 1.05  # touch and hold: the long press (LONG_PRESS 0.6 s)
    effect: Effect
    inputs: list[Callable[[Canvas, float], None]] = []
    guide_window = (drag0, drag1)

    # ---- the effect for the action
    if action == "Tap, drag":
        effect = Tap(st, click + 0.05, click + 0.4)
        guide_window = (click - 0.1, click + 0.1)
    elif action == "Touch and hold":
        effect = Hold(st, hold0, hold1)
        guide_window = (hold0, hold0 + 0.1)
    elif action == "Scroll":
        effect = Scroll(st, drag0 + 0.15, drag1 + 0.1)
    elif action == "Home":
        effect = Home(st, drag0 + 0.15, drag1 + 0.1)
    elif action == "App Switcher":
        effect = Switcher(st, drag0 + 0.15, drag1 + 0.05, fan_at=1.45)
        drag1 = 0.85
        guide_window = (drag0, drag1)
    elif action == "Back":
        effect = Back(st, drag0 + 0.15, drag1 + 0.1)
    elif action == "Zoom":
        effect = Zoom(st, drag0 + 0.15, drag1 + 0.1)
    else:  # Lock / wake
        effect = Lock(st, click + 0.05, click + 0.35)
        guide_window = (click - 0.1, click + 0.1)

    clicky = isinstance(effect, (Tap, Lock)) or motion in ("m_rbutton", "p_click2") and isinstance(effect, Home)
    if clicky and isinstance(effect, Home):  # right-click / two-finger click = Home: the app goes on the click
        effect = Home(st, click + 0.05, click + 0.5)
        guide_window = (click - 0.1, click + 0.1)
    effect_end = effect.end + (0.35 if isinstance(effect, Switcher) else 0.2)
    if isinstance(effect, Switcher):
        effect_end = 1.45 + 0.35
    length, back0, back1 = _times(effect_end)

    # ---- the input's motion
    def pointer_on_phone(fx: float, fy: float, until: float) -> None:
        """A mouse or touchpad: where the pointer is on the phone (its tip), there while it acts."""
        px, py = st.pt(fx, fy)
        inputs.append(lambda c, t: c.add(lambda s, u: _pointer(s, u, px, py, 0.62), style.ACCENT,
                                         seg(t, 0.25, 0.4) * (1 - seg(t, until, until + 0.2))))

    def press_ring(x: float, y: float, r: float, t0: float, t1: float) -> None:
        """Held down: a ring filling round (x, y) from t0 to t1 (the long press), gone when let go."""
        def f(c: Canvas, t: float) -> None:
            h = seg(t, t0, t1)
            if t0 <= t < t1 + 0.12 and h > 0:
                c.add(ring(x, y, r, h), style.ACCENT, 1 - seg(t, t1, t1 + 0.12))
        inputs.append(f)

    def ripple(x: float, y: float, r: float, t0: float) -> None:
        def f(c: Canvas, t: float) -> None:
            p = seg(t, t0, t0 + 0.3)
            if 0 < p < 1:
                c.add(ring(x, y, r * (0.6 + 0.8 * ease_out(p)), w=0.9), style.ACCENT, 1 - p)
        inputs.append(f)

    def moving(points: list[tuple[float, float]], r: float, t0: float, t1: float, lift_at: float,
               ring_on: Optional[tuple[float, float]] = None, show_from: float = 0.0) -> None:
        """Fingertips (or the pointer, ``r`` None) from their start to their end, then lifted."""
        def f(c: Canvas, t: float) -> None:
            p = ease(seg(t, t0, t1))
            a = (1 - seg(t, lift_at, lift_at + 0.12)) * (1 if t >= show_from else 0)
            for (x0, y0), (x1, y1) in points:
                x, y = x0 + (x1 - x0) * p, y0 + (y1 - y0) * p
                c.add(dot(x, y, r), style.ACCENT, a)
            if ring_on is not None:  # the hold: a ring filling round one finger, a pill round two (one ring round
                h = seg(t, *ring_on)  # two dots read as a face: review of #206)
                if h > 0:
                    sc = kk if st.dev else 1
                    if len(points) == 1:
                        (_x0, _y0), (x1, y1) = points[0]
                        c.add(ring(x1, y1, 2.8 * sc, h), style.ACCENT, a)
                    else:
                        c.add(pill_filling([q[1] for q in points], 2.3 * sc, h), style.ACCENT, a)
        inputs.append(f)

    def pointer_drag(x0: float, y0: float, x1: float, y1: float, t0: float, t1: float, down: tuple,
                     hold: Optional[tuple] = None, leave: float = 1.6) -> None:
        def f(c: Canvas, t: float) -> None:
            p = ease(seg(t, t0, t1))
            x, y = x0 + (x1 - x0) * p, y0 + (y1 - y0) * p
            if down[0] <= t < down[1]:
                c.add(ring(x + 0.4, y, 1.9), style.ACCENT, 0.9)
            if hold is not None and hold[0] <= t < hold[1] + 0.12:
                c.add(ring(x + 0.4, y, 3.0, seg(t, *hold)), style.ACCENT, 1 - seg(t, hold[1], hold[1] + 0.12))
            c.add(lambda s, u: _pointer(s, u, x, y, 0.78), style.ACCENT, 1 - seg(t, leave, leave + 0.3))
        inputs.append(f)

    def mouse_button(which: str, t0: float, t1: float) -> None:
        """A mouse button lit while pressed."""
        icon = {"left": "m_lbutton", "right": "m_rbutton", "middle": "m_mbutton"}[which]
        inputs.append(lambda c, t: c.add(at(style._ICONS[icon], *st.dev), style.ACCENT,
                                         1.0 if t0 <= t < t1 else 0.0))

    def wheel_roll(t0: float, t1: float) -> None:
        """The wheel rolling: ticks over it moving up."""
        def f(c: Canvas, t: float) -> None:
            if not t0 <= t < t1 + 0.1:
                return
            p = seg(t, t0, t1)
            c.add(at(style._ICONS["m_mbutton"], *st.dev), style.ACCENT, 1.0)
            for i in range(3):
                yy = 9.0 - ((p * 3 + i) % 3) * 1.7
                x0, y0 = D(10.9, yy)
                x1, _ = D(13.1, yy)
                c.add(lambda s, u, x0=x0, x1=x1, y0=y0: _stroke(s, [(x0, y0), (x1, y0)], 0.7, u), style.PILL_HOVER,
                      1.0 if 4.2 <= yy <= 8.8 else 0.0)
        inputs.append(f)

    m = motion
    if m == "m_tap":  # touchscreen tap
        tx, ty = st.pt(0.5, 0.5)
        ripple(tx, ty, 3.0, click)
        inputs.append(lambda c, t: c.add(dot(tx, ty, 2.2 * (1.0 - 0.25 * math.sin(math.pi * seg(t, click - 0.08, click + 0.12)))),
                                         style.ACCENT, 1.0 if t >= 0.4 else 0.0))
    elif m == "m_lbutton":  # mouse click
        mouse_button("left", click, click + 0.15)
        pointer_on_phone(0.5, 0.5, 1.4)
    elif m == "m_rbutton":  # right-click: touch and hold, or Home (a setting)
        if isinstance(effect, Hold):
            mouse_button("right", hold0, hold0 + 0.15)
            hx, hy = st.pt(0.5, 0.5)
            pointer_on_phone(0.5, 0.5, 1.6)
            press_ring(hx + 0.3, hy, 2.4, hold0, hold1)
        else:
            mouse_button("right", click, click + 0.15)
    elif m == "m_mbutton":  # middle-click: Lock
        mouse_button("middle", click, click + 0.15)
    elif m == "m_wheel":  # the wheel: scroll, or Ctrl + wheel: zoom
        wheel_roll(drag0, drag1)
    elif m == "c_press":  # mouse button held on the phone
        px, py = 10.5, 9.0
        pointer_drag(px, py, px, py, 0, 1, down=(hold0, hold1), hold=(hold0, hold1), leave=1.6)
    elif m in ("c_home", "c_hold"):
        if m == "c_home":
            pointer_drag(10.4, 17.4, 10.4, 7.0, drag0, drag1, down=(0.4, drag1 + 0.05))
        else:
            pointer_drag(10.4, 17.4, 10.4, 11.0, drag0, drag1, down=(0.4, 1.45), hold=(drag1 + 0.05, 1.4))
    elif m == "c_back":
        pointer_drag(8.8, 10.0, 15.6, 10.0, drag0, drag1, down=(0.4, drag1 + 0.05))
    elif m == "t_press":
        tx, ty = 11.0, 10.5  # the still's dot
        inputs.append(lambda c, t: c.add(dot(tx, ty), style.ACCENT, 1.0 - seg(t, hold1, hold1 + 0.12)))
        press_ring(tx, ty, 2.8, hold0, hold1)
    elif m == "t_scroll":
        moving([((12, 10.5), (12, 4.5))], 1.6, drag0, drag1, drag1)
    elif m == "t_home":
        moving([((12, 18.0), (12, 6.5))], 1.6, drag0, drag1, drag1)
    elif m == "t_hold":
        moving([((11, 18.0), (11, 11.0))], 1.6, drag0, drag1, 1.45, ring_on=(drag1 + 0.05, 1.4))
    elif m == "t_back":
        moving([((8.6, 10.5), (15.6, 10.5))], 1.6, drag0, drag1, drag1)
    elif m == "t_pinch":
        moving([((10.6, 12.0), (8.2, 14.6)), ((13.4, 9.0), (15.8, 6.4))], 1.4, drag0, drag1, drag1)
    # the touchpad (its 24-unit drawing, moved beside the phone)
    elif m == "p_click":
        x, y = D(12, 12)
        inputs.append(lambda c, t: c.add(dot(x, y, 1.6 * kk), style.ACCENT, 1.0))
        ripple(x, y, 3.4 * kk, click)
        pointer_on_phone(0.5, 0.5, 1.4)
    elif m == "p_press":
        x, y = D(11, 12)
        inputs.append(lambda c, t: c.add(dot(x, y, 1.6 * kk), style.ACCENT, 1.0 - seg(t, hold1, hold1 + 0.12)))
        press_ring(x, y, 3.0 * kk, hold0, hold1)
        hx, hy = st.pt(0.5, 0.5)
        pointer_on_phone(0.5, 0.5, 1.6)
        press_ring(hx + 0.3, hy, 2.4, hold0, hold1)
    elif m == "p_click2":  # two-finger click: touch and hold, or Home (a setting)
        pts = [D(10.2, 12), D(13.8, 12)]
        t_click = hold0 if isinstance(effect, Hold) else click
        def fingers(c: Canvas, t: float) -> None:
            for x, y in pts:
                c.add(dot(x, y, 1.4 * kk), style.ACCENT, 1.0)
        inputs.append(fingers)
        cx, cy = D(12, 12)
        ripple(cx, cy, 4.0 * kk, t_click)
        if isinstance(effect, Hold):
            hx, hy = st.pt(0.5, 0.5)
            pointer_on_phone(0.5, 0.5, 1.6)
            press_ring(hx + 0.3, hy, 2.4, hold0, hold1)
    elif m == "p_scroll":
        moving([(D(8.6, 12.0), D(8.6, 7.6)), (D(11.8, 12.0), D(11.8, 7.6))], 1.4 * kk, drag0, drag1, drag1)
    elif m == "p_up":
        moving([(D(10.3, 15.6), D(10.3, 8.5)), (D(13.7, 15.6), D(13.7, 8.5))], 1.4 * kk, drag0, drag1, drag1)
    elif m == "p_rest":
        moving([(D(10.3, 15.6), D(10.3, 9.5)), (D(13.7, 15.6), D(13.7, 9.5))], 1.4 * kk, drag0, drag1, 1.45,
               ring_on=(drag1 + 0.05, 1.4))
    elif m == "p_right":
        moving([(D(7.8, 10.3), D(15.8, 10.3)), (D(7.8, 13.7), D(15.8, 13.7))], 1.4 * kk, drag0, drag1, drag1)
    elif m == "p_pinch":
        moving([(D(10.6, 13.2), D(8.0, 15.8)), (D(13.4, 10.8), D(16.0, 8.2))], 1.3 * kk, drag0, drag1, drag1)

    g0, g1 = guide_window

    def draw(t: float, gs: int) -> Canvas:
        c = Canvas(gs, gw)
        c.add(phone_frame, style.MUTED)
        if device_frame is not None:
            c.add(device_frame, style.MUTED)
        effect.draw(c, t)
        c.add(still_motion, style.ACCENT, guide_alpha(t, g0, g1))
        for f in inputs:
            f(c, t)
        return c

    return Scene(gw, length, back0, back1, draw)


@lru_cache(maxsize=64)
def scene(action: str, frame: str, motion: str) -> Scene:
    return _scene(frame, motion, action)


# -- stills and frames ----------------------------------------------------------------------------------------
def glyph_size(th: int) -> int:
    return round(th * 0.86)


@lru_cache(maxsize=256)
def _still(action: str, frame: str, motion: str, gs: int, theme: str) -> pygame.Surface:
    if stage_for(frame).dev is None:  # the phone alone: its picture as before
        g = pygame.Surface((gs, gs), pygame.SRCALPHA)
        g.blit(style.icon(frame, gs, style.MUTED), (0, 0))
        g.blit(style.icon(motion, gs, style.ACCENT), (0, 0))
        return g
    return scene(action, frame, motion).draw(0.0, gs).render()  # the device and the phone beside it


def still(action: str, frame: str, motion: str, gs: int) -> pygame.Surface:
    """The tile's picture when it isn't playing (and with Windows' Animation effects off)."""
    return _still(action, frame, motion, gs, style.theme)


_warmed: set = set()


def warm(gs: int) -> None:
    """Draw every tile's still on a worker thread (once per size and theme), so the Input page's first drawing
    finds them ready: drawn there, the mouse and touchpad ones (the phone beside the device) took ~0.1 s on the
    window thread (94 ms at 100 %, 158 ms at 150 % on the owner's PC)."""
    key = (gs, style.theme)
    if key in _warmed:
        return
    _warmed.add(key)

    def run() -> None:
        try:
            for action, _badge, frame, motion in all_tiles():
                _still(action, frame, motion, gs, key[1])
                time.sleep(0)
        except pygame.error:  # pygame quit under it
            _warmed.discard(key)

    threading.Thread(target=run, daemon=True, name="tile-stills").start()


def blend(a: pygame.Surface, b: pygame.Surface, k: float) -> pygame.Surface:
    """``a`` cross-faded into ``b`` (same size): weights adding up to one at every step, so what both share stays
    as it is (review of #206: fading one out and the other in over it dimmed the unchanged parts by a quarter at
    the midpoint, a pulse at every loop's reset)."""
    import numpy as np

    if k <= 0.0 or k >= 1.0:
        return (a if k <= 0.0 else b).copy()
    ca, cb = pygame.surfarray.array3d(a).astype(np.float32), pygame.surfarray.array3d(b).astype(np.float32)
    aa = pygame.surfarray.array_alpha(a).astype(np.float32) / 255.0
    ab = pygame.surfarray.array_alpha(b).astype(np.float32) / 255.0
    alpha = aa * (1 - k) + ab * k
    rgb = (ca * (aa * (1 - k))[..., None] + cb * (ab * k)[..., None]) / np.maximum(alpha, 1e-6)[..., None]
    out = pygame.Surface(a.get_size(), pygame.SRCALPHA)
    px = pygame.surfarray.pixels3d(out)
    px[...] = np.clip(np.rint(rgb), 0, 255).astype(np.uint8)
    del px
    pa = pygame.surfarray.pixels_alpha(out)
    pa[...] = np.clip(np.rint(alpha * 255), 0, 255).astype(np.uint8)
    del pa
    return out


def frames(sc: Scene, gs: int, stop: Callable[[], bool] = lambda: False):
    """The loop's glyphs, one by one: the gesture, then a plain cross-fade back to the rest frame."""
    rest = sc.draw(0.0, gs).render()
    end = sc.draw(sc.back0 - 1e-3, gs).render()
    for i in range(round(sc.length * FPS)):
        if stop():
            return
        t = i / FPS
        if t < sc.back0:
            yield rest if i == 0 else sc.draw(t, gs).render()
        else:
            yield blend(end, rest, ease(seg(t, sc.back0, sc.back1)))


def tile_surface(glyph: pygame.Surface, size: tuple[int, int], ui: float, badge: str) -> pygame.Surface:
    """A hovered tile as the panel draws it (panel.SettingsPanel._draw_row, "tiles"), with this glyph."""
    p = lambda v: max(1, round(v * ui))  # noqa: E731
    tw, th = size
    s = pygame.Surface((tw, th), pygame.SRCALPHA)
    s.blit(style.round_rect(tw, th, p(12), style.PILL_HOVER), (0, 0))
    style.blit_center(s, glyph, (tw // 2, th // 2))
    b = style.icon(badge, p(16), style.MUTED)
    s.blit(b, (tw - b.get_width() - p(6), th - b.get_height() - p(6)))
    return s


# -- the player: the hovered tile's frames, drawn on a worker, shown by the window ----------------------------
@dataclass(frozen=True)
class TileKey:
    action: str
    frame: str
    motion: str
    badge: str
    size: tuple  # the tile's (w, h)
    ui: float
    theme: str


class Player:
    """The hovered tile: ``hover(key, rect, clip, now)`` (None = no tile), ``frame(now)`` = what to show there.
    Frames are drawn once per key on a worker thread (``CACHE`` keys kept), the window only copies them."""

    CACHE = 8

    def __init__(self, enabled: Callable[[], bool] = lambda: True) -> None:
        self.enabled = enabled
        self.key: Optional[TileKey] = None
        self.rect: Optional[pygame.Rect] = None
        self.clip: Optional[pygame.Rect] = None
        self.t0 = 0.0
        self.shown = -1  # the last frame index shown
        self._done: "OrderedDict[TileKey, list]" = OrderedDict()
        self._building: Optional[tuple[TileKey, list]] = None
        self._lock = threading.Lock()
        self._gen = 0

    @property
    def active(self) -> bool:
        return self.key is not None

    def release(self) -> None:
        """Settings closed or left Input: no tile plays and the frames kept go (review of #206: up to 8 tiles'
        frames, ~20-35 MB, stayed for the whole session in an app that sits in the tray all day)."""
        if self.key is None and not self._done and self._building is None:
            return
        with self._lock:
            self._gen += 1  # a worker still drawing stops
            self._done.clear()
            self._building = None
        self.key = self.rect = self.clip = None
        self.shown = -1

    def hover(self, key: Optional[TileKey], rect: Optional[pygame.Rect], clip: Optional[pygame.Rect],
              now: float) -> None:
        if key is not None and not self.enabled():
            key = None
        if key == self.key:
            self.rect, self.clip = rect, clip  # (the page scrolled under the pointer)
            return
        self.key, self.rect, self.clip, self.t0, self.shown = key, rect, clip, now, -1
        if key is None:
            return
        with self._lock:
            if key in self._done:
                self._done.move_to_end(key)
                return
            self._gen += 1
            gen, out = self._gen, []
            self._building = (key, out)
        threading.Thread(target=self._build, args=(key, out, gen), daemon=True, name="tile-frames").start()

    def _build(self, key: TileKey, out: list, gen: int) -> None:
        sc = scene(key.action, key.frame, key.motion)
        gs = glyph_size(key.size[1])
        try:
            for g in frames(sc, gs, stop=lambda: self._gen != gen):
                out.append(tile_surface(g, key.size, key.ui, key.badge))
                time.sleep(0)  # (lets the window thread in between frames)
        except pygame.error:  # pygame quit under it (the window closed)
            return
        with self._lock:
            if self._gen == gen:
                self._done[key] = out
                self._building = None
                while len(self._done) > self.CACHE:
                    self._done.popitem(last=False)

    def _frames(self) -> list:
        with self._lock:
            if self.key in self._done:
                return self._done[self.key]
            if self._building is not None and self._building[0] == self.key:
                return self._building[1]
        return []

    def due(self, now: float) -> bool:
        """A new frame to show (the window copies it then)."""
        return self.active and self._index(now) != self.shown

    def _index(self, now: float) -> int:
        fr = self._frames()
        if not fr:
            return -1
        e = now - self.t0
        if e < HOVER_IN:
            return -2 - int(e * FPS)  # the hover-in cross-fade: a frame of its own each tick
        built = self.key in self._done
        n = len(fr) if built else None
        i = int((e - HOVER_IN) * FPS)
        if n:
            return i % n
        return min(i, len(fr) - 1)  # still being drawn: never ahead of the worker

    def frame(self, now: float) -> Optional[pygame.Surface]:
        """The tile's picture now (None: nothing yet, keep what the panel drew)."""
        i = self._index(now)
        self.shown = i
        fr = self._frames()
        if not fr or self.key is None:
            return None
        if i <= -2:  # hovering in: the still (as the panel drew it) cross-fades into the first frame
            k = ease(clamp((now - self.t0) / HOVER_IN))
            return blend(still_tile(self.key), fr[0], k)
        return fr[i]


def tile_key(action: str, frame: str, motion: str, badge: str, size: tuple, ui: float) -> TileKey:
    return TileKey(action, frame, motion, badge, tuple(size), float(ui), style.theme)


def still_tile(key: TileKey) -> pygame.Surface:
    """The hovered tile as the panel drew it (for the hover-in cross-fade)."""
    return tile_surface(still(key.action, key.frame, key.motion, glyph_size(key.size[1])), key.size, key.ui, key.badge)


def all_tiles() -> list[tuple[str, str, str, str]]:
    """(action, input badge, frame, motion) of every tile in Settings › Input."""
    from phonyscreen import panel

    return [(title, icon, pic[0], pic[1]) for title, _p, _k, hows in panel.ACTIONS for icon, _how, pic, *_w in hows]

