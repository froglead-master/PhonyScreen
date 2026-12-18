"""Segmented choices (roadmap 10b, 2026-12-18): one drawing for Settings' choices and the Photos tabs.

The look is the iPhone's (iOS 27, measured from the mirrored iPhone: the App Store's Top Charts "Free Apps /
Paid Apps"): a capsule track with a light rim, the selected segment a capsule thumb set in by a twelfth of the
track's height (4 pt of 48), darker than the track in the dark theme (10 against 32 on the iPhone); the words the
same colour and weight selected or not; a pressed segment's words dim to ~72 %. Its size is ours, for a pointer
(the whole segment is the target), and comes from the words' own px size, like the switch (panel.switch_rect), so
the two stay in proportion at every Windows scale. The iPhone's light colours weren't captured: the light theme
follows its standard light look (a light grey track, a white thumb with a soft shadow).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Callable, Optional, Sequence

import pygame

from phonyscreen import style
from phonyscreen.uianim import Spring, mix

LABEL_PX = 12.5  # the words, at 100 % (12 px)
BAR_H = 26  # the track's height at 100 %, next to 12 px words (pointer-first; the iPhone's is 2.8 times its words)
PAD = 16  # room beside a segment's words, at 100 %
UNSELECTED_SOFT = True  # the words not selected in TEXT_SOFT (the selection read faintly at 150 %, owner 2026-12-18)
LIGHT_SHADOW = ((0, 0, 0, 18), (0, 0, 0, 34))  # the light thumb's shadow: wide and faint, then close and darker
LIGHT_RIM = (0, 0, 0, 30)
WORD_STEPS = 6  # the words' cross-fade, in steps
PRESSED_WORDS = 0.72  # a pressed segment's words: this much of their colour, the rest the track's


def label_px(ui: float) -> int:
    return max(11, round(LABEL_PX * ui))


def bar_height(ui: float) -> int:
    """The track's height from the words' px size (not from ``ui`` apart: the two would round apart). The thumb's
    inset is a whole px, the same above and below, so its middle is the track's."""
    return max(1, round(label_px(ui) * BAR_H / round(LABEL_PX)))


def inset(h: int) -> int:
    """The thumb's inset: a twelfth of the track's height, at least 2 px."""
    return max(2, round(h / 12))


def spans(text_widths: Sequence[int], width: int, pad: int) -> list[tuple[int, int]]:
    """The segments' (x, width) across ``width``: each as wide as its words plus ``pad``, the room left over shared
    out equally (0.7.3); words too wide for that: equal parts."""
    n = max(1, len(text_widths))
    need = [t + pad for t in text_widths]
    extra = width - sum(need)
    if extra < 0:
        return [(i * width // n, (i + 1) * width // n - i * width // n) for i in range(n)]
    out, x = [], 0
    for i, nd in enumerate(need):
        w = nd + extra * (i + 1) // n - extra * i // n
        out.append((x, w))
        x += w
    return out


def natural_width(labels: Sequence[str], ui: float) -> int:
    """A bar as wide as its words need (the Photos tabs)."""
    f = style.font(label_px(ui))
    return sum(f.size(t)[0] for t in labels) + len(labels) * round(PAD * ui) + 2 * inset(bar_height(ui))


@lru_cache(maxsize=256)
def _capsule(w: int, h: int, color: tuple, width: float = 0) -> pygame.Surface:
    return style.round_rect(w, h, h / 2, color, width)


@lru_cache(maxsize=512)
def _word(text: str, size: int, color: tuple) -> pygame.Surface:
    """A segment's words drawn once per colour and kept: drawn every frame of a glide they cost ~0.3 ms a frame
    (the phone check, 2026-12-18)."""
    return style.text(text, size, color)


def capsule(surf: pygame.Surface, r: pygame.Rect, color: tuple, width: float = 0) -> None:
    """A capsule at any width from one cached circle: its two halves at the ends, its middle column stretched
    between them. The thumb changes width every frame while it glides: a shape per width cost up to 1-2 ms each on
    the window thread (made at 4x and scaled down), this ~0.02 ms."""
    d = r.h
    if r.w <= d:
        surf.blit(_capsule(r.w, d, color, width), r.topleft)
        return
    circ = _capsule(d, d, color, width)
    lw = d // 2
    surf.blit(circ, r.topleft, (0, 0, lw, d))
    mid = r.w - d
    surf.blit(pygame.transform.scale(circ.subsurface((lw, 0, 1, d)), (mid, d)), (r.x + lw, r.y))
    surf.blit(circ, (r.x + lw + mid, r.y), (lw, 0, d - lw, d))


def segment_rects(bar: pygame.Rect, labels: Sequence[str], ui: float) -> list[pygame.Rect]:
    """Each segment's rect inside the track (the thumb's place when it's selected): the whole track's height less
    the inset, so its top and height are the same for every segment."""
    i = inset(bar.h)
    f = style.font(label_px(ui))
    inner = bar.w - 2 * i
    return [pygame.Rect(bar.x + i + sx, bar.y + i, sw, bar.h - 2 * i)
            for sx, sw in spans([f.size(t)[0] for t in labels], inner, round(PAD * ui))]


def draw(surf: pygame.Surface, bar: pygame.Rect, labels: Sequence[str], ui: float, thumb: Optional[pygame.Rect],
         enabled: Optional[Sequence[bool]] = None, hover: Optional[int] = None,
         pressed: Optional[int] = None) -> list[pygame.Rect]:
    """The track, the thumb at ``thumb`` (a segment's rect, or one between two while it glides), the words; the
    segments' rects (their hit areas take the whole track's height)."""
    enabled = enabled or [True] * len(labels)
    rects = segment_rects(bar, labels, ui)
    surf.blit(_capsule(bar.w, bar.h, style.SEG_BG), bar.topleft)
    surf.blit(_capsule(bar.w, bar.h, style.SEG_RIM, 1), bar.topleft)
    if hover is not None and enabled[hover] and (thumb is None or not thumb.colliderect(rects[hover])):
        capsule(surf, rects[hover], style.SEG_HOVER)
    if thumb is not None:
        if style.theme == "light":  # (the iPhone's light thumb: white with a soft shadow and a hairline rim, so it
            # stands out from the light track: owner 2026-12-18, "All" in Photos was nearly invisible)
            capsule(surf, pygame.Rect(thumb.x - 2, thumb.y - 1, thumb.w + 4, thumb.h + 4), LIGHT_SHADOW[0])
            capsule(surf, pygame.Rect(thumb.x - 1, thumb.y, thumb.w + 2, thumb.h + 2), LIGHT_SHADOW[1])
        capsule(surf, thumb, style.SEG_THUMB)
        if style.theme == "light":
            capsule(surf, thumb, LIGHT_RIM, 1)
    fs = label_px(ui)
    for k, (text, r) in enumerate(zip(labels, rects)):
        # the words under the thumb in TEXT, the others softer; while it glides, each word changes as it passes
        under = thumb.clip(r).w / max(1, r.w) if thumb is not None else 0.0
        under = round(under * WORD_STEPS) / WORD_STEPS  # (a few colours, each word drawn once per colour and kept)
        color = (mix(style.TEXT_SOFT, style.TEXT, under) if UNSELECTED_SOFT else style.TEXT) if enabled[k] \
            else style.TEXT_OFF
        if k == pressed:
            color = tuple(round(c * PRESSED_WORDS + b * (1 - PRESSED_WORDS)) for c, b in zip(color, style.SEG_BG))
        style.blit_center(surf, _word(text, fs, tuple(color)), r.center)
    return [pygame.Rect(r.x, bar.y, r.w, bar.h) for r in rects]


class Glide:
    """The thumb's motion: its left and right edges as fractions of the track's width, each on the spring
    (uianim.Spring: a new choice retargets from where it is), so it slides and changes width between segments of
    different sizes. Its top and height never change: the motion is sideways only. ``pressed`` = the segment held
    down (its words dim)."""

    def __init__(self, left: float, right: float, enabled: Callable[[], bool] = lambda: True) -> None:
        self.left, self.right = Spring(left, enabled), Spring(right, enabled)
        self.pressed: Optional[int] = None
        self.dragging = False  # the pointer or finger moved while pressed: the thumb follows it
        self.target: Optional[int] = None  # the segment a drag has the thumb on (picked on release)

    def drag(self, bar: pygame.Rect, labels: Sequence[str], ui: float, pos: tuple[int, int], press_x: int,
             enabled: Sequence[bool], current: Optional[int], now: float) -> None:
        """Pressed and moved (owner 2026-12-18, "drag the pill"): the thumb glides to the segment under the
        pointer or finger, segment by segment; off the track it glides back to ``current``; over a segment that
        can't be picked it stays. Nothing is chosen until the release (``release``)."""
        on_track, k = under(bar, labels, ui, pos)
        self.pressed = k if on_track and k is not None and enabled[k] else None
        if not self.dragging:
            if on_track and abs(pos[0] - press_x) < max(3, bar.h // 6):
                return  # (a click's own small motion isn't a drag)
            self.dragging = True
        if not on_track:
            k = current
        elif k is None or not enabled[k]:
            return
        if k is None:
            return
        self.target = k
        self.to(*fractions(bar, segment_rects(bar, labels, ui)[k]), now)

    def release(self, clicked: Optional[int]) -> Optional[int]:
        """Let go: the segment to choose (None: nothing). After a drag, the one under the thumb (off the track it
        went back: the current one); a click, ``clicked`` (the segment under the pointer)."""
        picked = self.target if self.dragging else clicked
        self.pressed, self.dragging, self.target = None, False, None
        return picked

    def to(self, left: float, right: float, now: float) -> None:
        self.left.to(left, now)
        self.right.to(right, now)

    def moving(self, now: float) -> bool:
        return not (self.left.settled(now) and self.right.settled(now))

    def thumb(self, bar: pygame.Rect, now: float) -> pygame.Rect:
        """The thumb's rect at ``now``: x and width from the springs, top and height from the track alone."""
        i = inset(bar.h)
        lo, hi = bar.x + i, bar.right - i  # (the spring's small overshoot never takes it past the track's ends:
        x0 = min(max(lo, bar.x + round(self.left.value(now) * bar.w)), hi)  # it squeezes a px there instead)
        x1 = min(max(lo, bar.x + round(self.right.value(now) * bar.w)), hi)
        w = max(bar.h - 2 * i, x1 - x0)
        return pygame.Rect(min(x0, hi - w), bar.y + i, w, bar.h - 2 * i)


def under(bar: pygame.Rect, labels: Sequence[str], ui: float, pos: tuple[int, int]) -> tuple[bool, Optional[int]]:
    """(``pos`` is on the track, a little slop above and below; the segment under it, the end ones past the ends)."""
    if not bar.inflate(0, max(8, bar.h // 2)).collidepoint(pos):
        return False, None
    rects = segment_rects(bar, labels, ui)
    for k, r in enumerate(rects):
        if r.left <= pos[0] < r.right or (k == 0 and pos[0] < r.left) or (k == len(rects) - 1 and pos[0] >= r.right):
            return True, k
    return True, None


def fractions(bar: pygame.Rect, r: pygame.Rect) -> tuple[float, float]:
    """A segment's left and right edges as fractions of its track's width (a Glide's targets)."""
    return (r.x - bar.x) / max(1, bar.w), (r.right - bar.x) / max(1, bar.w)
