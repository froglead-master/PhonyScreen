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
THUMB_FADE = 0.2  # s: a Photos thumbnail fades in over its grey tile as it arrives (it popped in before)
GRID_FADE = 0.2  # s: switching the Photos tab cross-fades the grid (the tabs' thumb glides on its own)


def ease_in_level(f: float) -> float:
    """0 .. 1 over a fade's time ``f`` (0 .. 1), eased out: the new picture comes in quickly, then settles (the
    weight ``CacheFade`` gives the new picture, so a tile fading in and a panel cross-fading move alike)."""
    f = min(1.0, max(0.0, f))
    return 1 - (1 - f) * (1 - f)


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
        self._under: Optional[tuple] = None
        self._parts: list = []  # (rect, the old picture's part there): cut once, not at every frame
        self._t0, self._dur = 0.0, 0.0
        self._waits = False  # the time counts from the first frame after the one that shows the start

    def active(self, now: float) -> bool:
        # (waiting: not for ever, a window that isn't drawn has no next frame)
        return self.old is not None and now - self._t0 < (1.0 if self._waits else self._dur)

    @property
    def whole(self) -> bool:
        """The whole picture fades, opaque (a theme change): controls in motion fade with it."""
        return self.opaque and len(self.rects) == 1 and self.old is not None and self.rects[0] == self.old.get_rect()

    def carry_on(self, old, new, now: float) -> None:
        """Something else changed under a fade that's playing (the panel redrawn for another reason): it goes on
        over the same rects for the time it had left, from what's shown, never cut short (a theme fade used to
        end at once on the next redraw: the panel jumped to the new theme); the rest shows the change at once
        (a thumbnail arriving under a hover's fade doesn't fade the whole panel). Nothing playing: nothing."""
        if not self.active(now) or old.get_size() != new.get_size():
            self.old = None
            return
        self.start(old, new, [], now, 0.0)

    def start(self, old, new, rects: list, now: float, duration: float, under: Optional[tuple] = None,
              wait: bool = False) -> None:
        """``old`` was shown, ``new`` replaces it; fade over ``rects`` (others: at once). ``under``: a colour to lay
        the old picture on, opaque (a whole panel fading, the theme's: an opaque picture blends ~3 times faster,
        0.8 ms against 2.4 ms a frame at 150 %; its see-through corners are outside the window's shape anyway).
        No rects while one plays (``carry_on``, or only a Photos tile's hover changed, which doesn't fade): that one
        goes on over its own rects for the time it had left (``duration`` and ``under`` aren't used then).
        ``wait``: drawing ``new`` took long after ``now`` (all of Settings in another theme: 80-160 ms), so the time counts
        from the next frame; else mostly the fade's end would show (until 0.9.2)."""
        import pygame

        playing = self.active(now)
        if not rects and playing:
            duration, under, wait = self._dur if self._waits else self._dur - (now - self._t0), self._under, self._waits
        if not self.enabled() or duration <= 0 or not (rects or playing):
            self.old = None
            return
        shown = old.copy()
        if playing:  # (one is playing: what's on screen now is its old picture part-way over ``old``)
            self.compose(shown, now)
            rects = rects + self.rects
        if under is not None:
            flat = pygame.Surface(shown.get_size())
            flat.fill(under)
            flat.blit(shown, (0, 0))
            shown = flat.convert() if pygame.display.get_surface() is not None else flat
        self.opaque, self._under = under is not None, under
        self.old, self._t0, self._dur, self._waits = shown, now, duration, wait
        self.rects = [pygame.Rect(r).clip(new.get_rect()) for r in rects if r]
        self.rects = [r for r in self.rects if r.w > 0 and r.h > 0]
        if self.whole:
            self._parts = [(self.rects[0], shown)]  # (the whole picture, opaque: no copy)
        else:
            self._parts = [(r, shown.subsurface(r).copy()) for r in self.rects]

    def compose(self, dst, now: float, at: tuple[int, int] = (0, 0)) -> list:
        """Draw the old picture's fading part over ``dst`` (which holds the new picture at ``at``); the rects drawn
        (in ``dst``'s px)."""
        import pygame

        if not self.active(now):
            self.old = None
            return []
        if self._waits and now > self._t0:
            self._t0, self._waits = now, False
        alpha = round(255 * (1 - ease_in_level((now - self._t0) / self._dur)))  # (the new picture eased in)
        out = []
        for r, part in self._parts:
            part.set_alpha(alpha)
            dst.blit(part, (r.x + at[0], r.y + at[1]))
            out.append(pygame.Rect(r.x + at[0], r.y + at[1], r.w, r.h))
        return out


# -- a folded section opening and closing ---------------------------------------------------------------------
class Disclosure:
    """A folded section opening or closing (About › Developer, roadmap 10b; it snapped open before): its height on
    the spring, the rows below sliding with it, its own rows uncovered from the top and fading in as they show, the
    arrow turning from > to v. Drawn from the panel's picture with the section open, cut once: each frame redraws
    only the section-and-below area and the arrow's box (``frame``). Window px throughout."""

    def __init__(self, open_pic, at: tuple[int, int], top: int, height: int, end: int, left: int, width: int,
                 arrow_box, draw_arrow: Callable, opening: bool, now: float, bg: tuple,
                 enabled: Callable[[], bool] = lambda: True) -> None:
        """``open_pic``: the panel's picture, open, drawn at ``at``; ``top`` / ``height``: the section's; ``end``:
        where the page's content ends, open; ``left`` / ``width``: the content's column; ``arrow_box``: the arrow's
        rect, filled with ``bg`` before ``draw_arrow(dst, turn)`` draws it turned 0 .. 1."""
        import pygame

        self.spring = Spring(0.0 if opening else 1.0, enabled)
        self.spring.to(1.0 if opening else 0.0, now)
        self.opening, self.h, self.bg = opening, height, bg
        self.area = pygame.Rect(left, top, width, end - top)
        local = self.area.move(-at[0], -at[1])
        self.section = open_pic.subsurface(pygame.Rect(local.x, local.y, width, height)).copy()
        self.below = open_pic.subsurface(pygame.Rect(local.x, local.y + height, width, local.h - height)).copy()
        self.arrow_box, self.draw_arrow = pygame.Rect(arrow_box), draw_arrow

    def moving(self, now: float) -> bool:
        return not self.spring.settled(now)

    def openness(self, now: float) -> float:
        return min(1.0, max(0.0, self.spring.value(now)))

    def frame(self, dst, now: float) -> list:
        """Draw the section at ``now`` over ``dst`` (the window, holding the panel's final picture); the rects drawn."""
        k = self.openness(now)
        shown = round(self.h * k)
        dst.fill(self.bg, self.area)
        if shown > 0:
            part = self.section.subsurface((0, 0, self.area.w, shown)).copy()
            part.set_alpha(round(255 * k))
            dst.blit(part, self.area.topleft)
        dst.blit(self.below, (self.area.x, self.area.y + shown))
        dst.fill(self.bg, self.arrow_box)
        self.draw_arrow(dst, k)
        return [self.area.copy(), self.arrow_box.copy()]
