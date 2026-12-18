"""Steam on hover (roadmap 10b, owner 2026-12-18, version A of two "rising wisps"): the coffee icon of "Support
PhonyScreen" (Settings › About) and of the support card's Support button. While the pointer is over the button, two
wisps rise off the cup, wavering gently, fading in near the rim and out at the top, staggered so one is always on its
way (a loop of ``LOOP``). It eases in from the still icon and, when the pointer leaves (or a touch tap's single loop
ends), eases back into it over ``SETTLE``: the wisps keep rising while they fade, no snap or freeze mid-rise.
Windows' Animation effects off: the still icon, nothing plays.

The wisps' shapes are pure functions of time (``wisps``); the pictures are drawn once per size and colour, ``FPS``
a second over the loop, and kept (``frames``). ``Steam`` is one button's motion; the window draws only the icon's
box, filled with the button's colour as it is on screen right then (beside the box, so a hover or press fade under it
stays in step), and restores the box from its cached picture once it has settled.
"""

from __future__ import annotations

import math
import threading
from typing import Callable, Optional

from phonyscreen import uianim

# Tuned against shimmer (a ~1 px line moving by fractions of a pixel pulses): the first draft's 1.5 s loop, 7-unit
# rise and 0.5-unit waver changed a wisp's per-row strength by 7.8 % a frame at 16 px (p90 26 %); slower, shorter
# and calmer: 2.7 % (p90 10 %), 24 px 7.3 -> 4.2 % (owner: slower or shorter rather than busier)
LOOP = 2.2  # s: one wisp's rise (two, half a loop apart)
RISE = 5.5  # grid units a wisp's middle rises, from the rim (y 8)
WAVER = 0.3  # grid units it wavers sideways
FPS = 30  # pictures a second of the loop (drawn ahead, kept)
SETTLE = 0.3  # s: easing in from the still icon, and back into it
XS = (8.5, 12.5)  # the two lines' x on the icon's 24-unit grid (style._icon_coffee)
REST_LIFE = 3 / RISE  # where in a wisp's life it is at the still icon's place (its middle at y = 5)
WISP_W = 1.4  # line width, grid units (the still lines')


def wisp(x: float, life: float) -> tuple[list[tuple[float, float]], float]:
    """One wisp at ``life`` 0..1: its middle rises ``RISE`` from y 8 (the rim), wavering sideways (the S travels
    with it), faded in over its first fifth and out over its last 45 %. Points in grid units, and its opacity."""
    cy = 8 - RISE * life
    pts = []
    for i in range(7):
        y = cy - 1.5 + 3 * i / 6
        pts.append((x - 0.25 + WAVER * math.sin(2 * math.pi * (y / 4.5) + 2 * math.pi * life), y))
    return pts, max(0.0, min(1.0, life / 0.2) * min(1.0, (1 - life) / 0.45))


def wisps(t: float) -> list[tuple[list[tuple[float, float]], float]]:
    """Both wisps ``t`` seconds into the motion (0 = where the still lines are)."""
    return [wisp(x, (REST_LIFE + t / LOOP + 0.5 * k) % 1.0) for k, x in enumerate(XS)]


def frame_count() -> int:
    return round(LOOP * FPS)


class Frames:
    """One size and colour's pictures: the cup, the still lines, and the wisps over one loop, each drawn the first
    time it's needed (``warm`` draws them all ahead on a worker: ~1 ms each would be a hitch on the window thread)."""

    def __init__(self, size: int, color: tuple) -> None:
        self.size, self.color = size, tuple(color[:3])
        self.cup = self._draw(_cup)
        self.still = self._draw(_still)
        self.pics: list = [None] * frame_count()
        self._done = [False] * frame_count()

    def _draw(self, fn: Callable):
        from phonyscreen import style

        size = self.size
        return style._tint(style._mask(size, size, lambda s, k: fn(s, size * k / 24)), self.color)

    def wisps_at(self, i: int):
        """The wisps' picture for frame ``i`` (None: both faded out there)."""
        if not self._done[i]:
            from phonyscreen import style

            pic = None
            for pts, a in wisps(i / FPS):
                if a <= 0.01:
                    continue
                w = style._tint(style._mask(self.size, self.size,
                                            lambda s, k, pts=pts: style._stroke(s, pts, WISP_W, self.size * k / 24)),
                                self.color + (round(255 * a),))
                if pic is None:
                    pic = w
                else:
                    pic.blit(w, (0, 0))
            self.pics[i], self._done[i] = pic, True
        return self.pics[i]


def _cup(s, u: float) -> None:
    from phonyscreen import style

    style._stroke(s, [(4.5, 9), (16.5, 9), (16.5, 15), (14, 19), (7, 19), (4.5, 15)], 1.7, u, closed=True)
    style._stroke(s, style._arc_pts(17, 12.5, 2.6, -math.pi / 2, math.pi / 2, 16), 1.6, u)


def _still(s, u: float) -> None:
    from phonyscreen import style

    for x in XS:
        style._stroke(s, [(x, 3.5), (x - 0.5, 5), (x, 6.5)], WISP_W, u)


_FRAMES: dict = {}  # (size, colour) -> Frames (a few: two buttons, a theme or two)
_LOCK = threading.Lock()


def frames(size: int, color: tuple) -> Frames:
    key = (size, tuple(color[:3]))
    with _LOCK:
        f = _FRAMES.get(key)
        if f is None:
            if len(_FRAMES) >= 8:
                _FRAMES.clear()
            f = _FRAMES[key] = Frames(size, color)
    return f


def warm(size: int, color: tuple) -> None:
    """Draw a button's pictures ahead on a worker (when the page or card it's on shows)."""
    f = frames(size, color)
    if all(f._done):
        return

    def work() -> None:
        for i in range(frame_count()):
            f.wisps_at(i)

    threading.Thread(target=work, name="steam-warm", daemon=True).start()


class Steam:
    """One button's steam: ``hover`` while the pointer is over it, ``tap`` for a touch (one loop), ``draw`` the
    icon at ``now``. ``level`` 0 (the still icon) .. 1 (the wisps) eases between the two."""

    def __init__(self, enabled: Callable[[], bool] = lambda: True) -> None:
        self.enabled = enabled
        self.level = uianim.Fade(0.0, enabled)
        self.t0 = 0.0  # when the wisps started (they start at the still lines' place)
        self.until: Optional[float] = None  # a tap's loop ends here
        self.hovered = False
        self.box = None  # where it was last drawn (window px), to restore once it settles
        self._shown = None  # (frame, level step) last drawn: the same again draws nothing

    def _start(self, now: float) -> None:
        if self.level.value(now) <= 0.0 and not self.level.moving(now):
            self.t0 = now
        self.level.to(1.0, now, SETTLE)

    def hover(self, on: bool, now: float) -> None:
        if on == self.hovered:
            return
        self.hovered = on
        if on and self.enabled():
            self.until = None
            self._start(now)
        elif not on and self.until is None:
            self.level.to(0.0, now, SETTLE)

    def tap(self, now: float) -> None:
        """A touch has no hover: one loop, then back to the still icon."""
        if self.enabled():
            self._start(now)
            self.until = now + LOOP

    def tick(self, now: float) -> None:
        if self.until is not None and now >= self.until:
            end, self.until = self.until, None
            if not self.hovered:
                self.level.to(0.0, end, SETTLE)  # (from the loop's end, however late this is asked)

    def active(self, now: float) -> bool:
        """Something to draw: the wisps showing or easing (a settled still icon draws nothing)."""
        self.tick(now)
        return self.level.value(now) > 0.0 or self.level.moving(now)

    def picture(self, size: int, color: tuple, now: float):
        """The icon at ``now`` (cup, still lines and wisps weighed by the level), or None once settled."""
        import pygame

        if not self.active(now):
            return None
        lv = min(1.0, max(0.0, self.level.value(now)))
        f = frames(size, color)
        out = pygame.Surface((size, size), pygame.SRCALPHA)
        out.blit(f.cup, (0, 0))
        if lv < 1.0:
            s = f.still.copy()
            s.set_alpha(round(255 * (1 - lv)))
            out.blit(s, (0, 0))
        pic = f.wisps_at(int((now - self.t0) * FPS) % frame_count())
        if pic is not None and lv > 0.0:
            w = pic.copy()
            w.set_alpha(round(255 * lv))
            out.blit(w, (0, 0))
        return out

    def reset(self) -> None:
        """Its button isn't shown any more: the still icon, nothing to restore."""
        self.level = uianim.Fade(0.0, self.enabled)
        self.hovered, self.until, self.box, self._shown = False, None, None, None

    def draw(self, dst, centre: tuple[int, int], size: int, color: tuple, now: float, restore=None,
             force: bool = False) -> list:
        """The icon at ``now`` over ``dst``, its box filled with the button's colour beside it first; once settled,
        ``restore(box)`` puts the cached still icon back, once. The rects drawn: nothing while still, nor when the
        picture is the one already there (``force``: the window was just redrawn under it)."""
        import pygame

        box = pygame.Rect(0, 0, size, size)
        box.center = centre
        if not self.active(now):
            if self.box is None:
                return []
            was, self.box, self._shown = self.box, None, None
            if restore is not None:
                restore(was)
            return [was]
        lv = min(1.0, max(0.0, self.level.value(now)))
        shown = (int((now - self.t0) * FPS) % frame_count(), round(lv * 48), box.topleft, size, tuple(color))
        if shown == self._shown and not force:
            return []
        self._shown = shown
        pic = self.picture(size, color, now)
        bx, by = box.left - 1, box.centery
        if dst.get_rect().collidepoint(bx, by):
            dst.fill(dst.get_at((bx, by)), box)  # (the button as it is now: hover or press fades included)
        dst.blit(pic, box.topleft)
        self.box = box.copy()
        return [box]
