"""Small animations of the window's own controls (roadmap 10b, 2026-12-18): a switch's knob, later the
segmented choices, hover and press.

``Spring`` is morphplan's spring (same response and damping: ~1.5 % overshoot, which on a 20 px knob is
0.3 px) in a form that keeps its position and speed: a new target starts from where the motion is, at the
speed it has, so a click in the middle of a glide never makes it jump. morphplan's ``spring`` always starts at
rest from 0, which fits a whole-window morph but not a control clicked twice.

Pure functions of time (``now`` passed in, seconds), no pygame, so the timing is tested without a window.
With Windows' Animation effects off (``enabled`` False) every change lands at once, like the rest of the app.
"""

from __future__ import annotations

import math
from typing import Callable, Optional

from phonyscreen.morphplan import SPRING_DAMPING, SPRING_RESPONSE

SETTLE = 0.004  # within this of the target (the units are the caller's: 0..1 here) and ...
SETTLE_SPEED = 0.05  # ... slower than this per second: at rest


class Spring:
    """A value moving to its target on an under-damped spring; ``to`` retargets keeping position and speed."""

    def __init__(self, value: float, enabled: Callable[[], bool] = lambda: True,
                 response: float = SPRING_RESPONSE, damping: float = SPRING_DAMPING) -> None:
        self.enabled = enabled
        self.w = 2 * math.pi / response
        self.z = min(damping, 0.999)  # (the closed form below is the under-damped one)
        self.wd = self.w * math.sqrt(1 - self.z * self.z)
        self.target = float(value)
        self._x0, self._v0, self._t0 = float(value), 0.0, 0.0  # position and speed at the last retarget

    def _state(self, now: float) -> tuple[float, float]:
        t = max(0.0, now - self._t0)
        d0, v0, a = self._x0 - self.target, self._v0, self.z * self.w
        if d0 == 0.0 and v0 == 0.0:
            return self.target, 0.0
        e, c, s = math.exp(-a * t), math.cos(self.wd * t), math.sin(self.wd * t)
        x = self.target + e * (d0 * c + (v0 + a * d0) / self.wd * s)
        v = e * (v0 * c - (a * v0 + self.w * self.w * d0) / self.wd * s)
        return x, v

    def value(self, now: float) -> float:
        return self._state(now)[0] if not self.settled(now) else self.target

    def velocity(self, now: float) -> float:
        return self._state(now)[1] if not self.settled(now) else 0.0

    def settled(self, now: float) -> bool:
        x, v = self._state(now)
        return abs(x - self.target) < SETTLE and abs(v) < SETTLE_SPEED

    def to(self, target: float, now: float) -> None:
        """Move to ``target`` from where the motion is now, at its speed (at once with animations off)."""
        if not self.enabled():
            self.snap(target)
            return
        if target == self.target:
            return
        x, v = self._state(now)
        self._x0, self._v0, self._t0, self.target = x, v, now, float(target)

    def snap(self, value: float) -> None:
        self.target = self._x0 = float(value)
        self._v0 = 0.0


def mix(a: tuple, b: tuple, k: float) -> tuple:
    """Colour ``a`` at k = 0 to ``b`` at k = 1 (clamped)."""
    k = min(1.0, max(0.0, k))
    return tuple(round(x + (y - x) * k) for x, y in zip(a, b))


# -- a switch ----------------------------------------------------------------------------------------------
STRETCH = 0.25  # a pressed knob is this much of its height wider, toward the way it will move (subtle)
PRESS_RESPONSE = 0.2  # the press answers the finger: quicker than the glide (~0.15 s to most of it)


class Toggle:
    """One switch's motion: ``pos`` 0 (off) .. 1 (on) for the knob and the track's colour, ``stretch`` 0 .. 1
    for the press. Pressing stretches the knob; the setting changes on release (the caller), and ``follow``
    sends the knob to the state actually drawn, so a switch whose change waits (Windows Hello asks first)
    glides only once it has changed. As on the iPhone (iOS 27, 2026-12-18): letting go anywhere flips it, even
    with the finger dragged far off; a knob dragged sideways goes to the side it's dragged to, and letting go
    keeps that side."""

    def __init__(self, on: bool, enabled: Callable[[], bool] = lambda: True) -> None:
        self.pos = Spring(1.0 if on else 0.0, enabled)
        self.stretch = Spring(0.0, enabled, response=PRESS_RESPONSE)
        self.on_knob = False
        self.side: Optional[bool] = None  # where a sideways drag has put the knob (None: not dragged)

    def press(self, now: float, on_knob: bool = True) -> None:
        self.on_knob, self.side = on_knob, None  # (a press on the row's words doesn't stretch it: it only glides)
        if on_knob:
            self.stretch.to(1.0, now)

    def drag(self, frac: float, moved: bool, now: float) -> None:
        """While pressed on the knob: the pointer at ``frac`` of the track's width (0 left .. 1 right), ``moved``
        once it went sideways past a small slop. The knob goes to that side."""
        if self.on_knob and moved:
            self.side = frac >= 0.5
            self.pos.to(1.0 if self.side else 0.0, now)

    def release(self, now: float) -> Optional[bool]:
        """Let go: the side a drag picked (None: no drag, the caller flips it)."""
        side, self.on_knob, self.side = self.side, False, None
        self.stretch.to(0.0, now)
        return side

    def follow(self, on: bool, now: float) -> None:
        if self.side is None:  # (a drag in progress keeps the knob where the finger has it)
            self.pos.to(1.0 if on else 0.0, now)

    def moving(self, now: float) -> bool:
        return not (self.pos.settled(now) and self.stretch.settled(now))

    def shape(self, now: float, track_w: float, knob_w: float, knob_h: float,
              inset: float) -> tuple[float, float, float, float]:
        """(knob's left edge from the track's left, its width, on-colour weight 0..1, press 0..1) at ``now``.
        The press widens the knob toward the way it will go (its far edge stays); its height never changes."""
        p = self.pos.value(now)
        press = min(1.0, max(0.0, self.stretch.value(now)))
        kw = knob_w + STRETCH * knob_h * press
        room = track_w - 2 * inset - kw
        return inset + p * room, kw, min(1.0, max(0.0, p)), press


# -- hover and press: short fades -------------------------------------------------------------------------------
HOVER_FADE = 0.12  # s: a hover fill fades in and out (it snapped before; owner 2026-12-18)
PRESS_IN, PRESS_OUT = 0.08, 0.15  # s: a press dims at once, lets go a little slower
THEME_FADE = 0.22  # s: a theme change cross-fades the settings panel and the setup window (no wipe: Apple has none)


class Fade:
    """A level 0 .. 1 going to its target in a straight line over ``duration`` for a full change (a part of it
    takes that part of the time), eased out; ``to`` retargets from where it is, so a quick in-out never jumps."""

    def __init__(self, value: float = 0.0, enabled: Callable[[], bool] = lambda: True) -> None:
        self.enabled = enabled
        self.target, self._from, self._t0, self._dur = float(value), float(value), 0.0, 0.0

    def _raw(self, now: float) -> float:
        if self._dur <= 0:
            return self.target
        k = min(1.0, max(0.0, (now - self._t0) / self._dur))
        k = 1 - (1 - k) * (1 - k)  # (ease out)
        return self._from + (self.target - self._from) * k

    def value(self, now: float) -> float:
        return self._raw(now)

    def moving(self, now: float) -> bool:
        return self._dur > 0 and now - self._t0 < self._dur

    def to(self, target: float, now: float, duration: float) -> None:
        if target == self.target:
            return
        here = self._raw(now)
        if not self.enabled() or duration <= 0:
            self.target, self._from, self._dur = float(target), float(target), 0.0
            return
        self._from, self.target, self._t0 = here, float(target), now
        self._dur = duration * abs(target - here)


class CacheFade:
    """A cached panel's picture changed only where hover or press moved: the old picture fades out over the new one
    in just those rects (the rest is the new picture already). A change while one plays starts from what's shown
    (``shown``), never jumping. Pictures and rects are in the panel's own px."""

    def __init__(self, enabled: Callable[[], bool] = lambda: True) -> None:
        self.enabled = enabled
        self.old = None  # the picture fading out (pygame.Surface)
        self.rects: list = []
        self.opaque = False
        self._t0, self._dur = 0.0, 0.0

    def active(self, now: float) -> bool:
        return self.old is not None and now - self._t0 < self._dur

    def carry_on(self, old, new, now: float) -> None:
        """Something else changed under a fade that's playing (the panel redrawn for another reason): it goes on
        over the whole picture for the time it had left, from what's shown, never cut short (a theme fade used to
        end at once on the next redraw: the panel jumped to the new theme). Nothing playing: nothing."""
        if not self.active(now) or old.get_size() != new.get_size():
            self.old = None
            return
        under = tuple(old.get_at((old.get_width() // 2, old.get_height() // 2)))[:3] if self.opaque else None
        self.start(old, new, [new.get_rect()], now, self._dur - (now - self._t0), under)

    def start(self, old, new, rects: list, now: float, duration: float, under: Optional[tuple] = None) -> None:
        """``old`` was shown, ``new`` replaces it; fade over ``rects`` (others: at once). ``under``: a colour to lay
        the old picture on, opaque (a whole panel fading, the theme's: an opaque picture blends ~3 times faster,
        0.8 ms against 2.4 ms a frame at 150 %; its see-through corners are outside the window's shape anyway)."""
        import pygame

        if not self.enabled() or duration <= 0 or not rects:
            self.old = None
            return
        shown = old.copy()
        if self.active(now):  # (one is playing: what's on screen now is its old picture part-way over ``old``)
            self.compose(shown, now)
            rects = rects + self.rects
        if under is not None:
            flat = pygame.Surface(shown.get_size())
            flat.fill(under)
            flat.blit(shown, (0, 0))
            shown = flat.convert() if pygame.display.get_surface() is not None else flat
        self.opaque = under is not None
        self.old, self._t0, self._dur = shown, now, duration
        self.rects = [pygame.Rect(r).clip(new.get_rect()) for r in rects if r]

    def compose(self, dst, now: float, at: tuple[int, int] = (0, 0)) -> list:
        """Draw the old picture's fading part over ``dst`` (which holds the new picture at ``at``); the rects drawn
        (in ``dst``'s px)."""
        import pygame

        if not self.active(now):
            self.old = None
            return []
        k = 1 - min(1.0, (now - self._t0) / self._dur)
        k = k * k  # (eased: the new picture comes in quickly, then settles)
        if self.opaque and len(self.rects) == 1 and self.rects[0] == self.old.get_rect():
            self.old.set_alpha(round(255 * k))  # (the whole picture, opaque: no copy)
            dst.blit(self.old, at)
            return [pygame.Rect(at, self.old.get_size())]
        out = []
        for r in self.rects:
            if r.w <= 0 or r.h <= 0:
                continue
            part = self.old.subsurface(r).copy()
            part.set_alpha(round(255 * k))
            dst.blit(part, (r.x + at[0], r.y + at[1]))
            out.append(pygame.Rect(r.x + at[0], r.y + at[1], r.w, r.h))
        return out
