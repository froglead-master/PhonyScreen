"""The phone's outline (roadmap 10h, the sharp frame; owner 2026-12-23): Apple's continuous corners, from one place for
everything that needs it: the window's shape, the frame, the screen's opening, the hairline, the shadow and the window's
picture in the resize and tray animations. So no two edges ever disagree.

**The curve:** Apple doesn't publish it. PaintCode read the corner of ``UIBezierPath(roundedRect:cornerRadius:)`` out of iOS 7 and
published its points in 2013: an arc of the nominal radius in the middle and an easing curve on each side, starting ~1.53 radii
from the corner instead of 1. Those points have a small kink where the pieces meet, so this is our own construction of the
same thing: the arc (62 pt on an iPhone 17, docs/FINDINGS.md #12), and on each side one cubic curve that meets the side with
no curvature and the arc with exactly the arc's (``EASE``), so the curvature never jumps. ``REACH`` and ``ARC_FROM`` are chosen
to lie closest to the published points: at most 0.4 % of the radius away, 0.4 px at Large and 150 %.

**The frame is equally wide all the way round:** the outer edge is the screen's edge moved outwards by the frame's width, along
the curve's own normals, not the same curve with a bigger radius (that would be up to ~10 % wider in the corners).

**Smooth on Windows' hard steps:** a window's shape is whole pixels, in or out. The window gets only the pixels that lie wholly
inside (``spans``); those the curve cuts through belong to the shadow window (shadow.py), which can be partly see-through."""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

import numpy as np
import pygame

REACH = 1.6  # radii from the corner to where the side is straight again
ARC_FROM = 34.0  # degrees of turn where the easing curve hands over to the arc (and back, as many before the other side)
WHOLE = 0.998  # a pixel this much inside counts as wholly inside
SMOOTH = 8  # into how many thin rows each pixel is cut to see how much of it lies inside


def _cubic(p: tuple, n: int = 48) -> Any:
    t = np.linspace(0.0, 1.0, n)[:, None]
    a, b, c, d = (np.array(q, np.float64) for q in p)
    return (1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t ** 2 * c + t ** 3 * d


def _ease() -> tuple:
    """The cubic curve from the straight side to the arc, in radii, the screen's corner at (0, 0). Its first three points lie
    on the side (no curvature there); its last leg has the arc's direction, and the second point is where it takes for the
    curve to end with the arc's curvature: 2/3 x (its distance from the last leg's line) / (the last leg)^2 = 1."""
    sin, cos = math.sin(math.radians(ARC_FROM)), math.cos(math.radians(ARC_FROM))
    x, y = 1 - sin, 1 - cos  # where the arc begins
    leg = y / sin
    foot = x + leg * cos  # where the last leg leaves the side
    return (REACH, 0.0), (foot + 1.5 * leg * leg / sin, 0.0), (foot, 0.0), (x, y)


EASE = _ease()


@lru_cache(maxsize=32)
def corner(radius: float, out: float = 0.0) -> Any:
    """The top left corner's curve as points in px, from the top side to the left one, the screen's own corner at (0, 0);
    ``out``: moved outwards by that much."""
    ease = _cubic(EASE)
    turn = np.radians(np.linspace(ARC_FROM, 90 - ARC_FROM, 41))
    arc = np.stack([1 - np.sin(turn), 1 - np.cos(turn)], axis=1)
    pts = np.vstack([ease, arc[1:], ease[::-1][1:, ::-1]]) * radius
    if out:
        d = np.gradient(pts, axis=0)
        d /= np.linalg.norm(d, axis=1)[:, None]
        pts = pts + np.stack([-d[:, 1], d[:, 0]], axis=1) * out
    return pts


@lru_cache(maxsize=32)
def corner_cover(radius: float, out: int = 0) -> Any:
    """How much of each pixel of the top left corner lies inside, 0..1 (``[x, y]``), the outline's own box at (0, 0); as big
    as the corner reaches."""
    n = int(math.ceil(radius * REACH)) + out + 2
    k = SMOOTH
    pts = corner(radius, float(out)) + out
    rows = (np.arange(n * k) + 0.5) / k  # each pixel's row cut into thin ones: where the curve crosses each
    x = np.interp(rows, pts[:, 1], pts[:, 0]).astype(np.float32)
    inside = np.clip(np.arange(1, n + 1, dtype=np.float32)[:, None] - x[None], 0, 1)  # how much of each pixel is right of it
    c = inside.reshape(n, n, k).mean(axis=2)
    return (c + c.T) / 2  # (the same seen from both sides)


@lru_cache(maxsize=32)
def round_cover(radius: float) -> Any:
    """``corner_cover`` for a plain quarter circle (Settings' panel)."""
    n, k = int(math.ceil(radius)) + 2, SMOOTH
    x = (np.arange(n * k, dtype=np.float32) + 0.5) / k
    dx, dy = np.meshgrid(np.maximum(radius - x, 0), np.maximum(radius - x, 0), indexing="ij")
    return (dx * dx + dy * dy <= radius * radius).astype(np.float32).reshape(n, k, n, k).mean(axis=(1, 3))


def fits(w: int, h: int, radius: float) -> float:
    """The radius a phone picture of ``w`` x ``h`` can have (both of a side's corners need their reach)."""
    return min(radius, min(w, h) / 2 / REACH)


def cover(w: int, h: int, radius: float, out: int = 0) -> Any:
    """How much of each pixel lies inside the outline of a ``w`` x ``h`` screen moved outwards by ``out``: ``[x, y]``, 0..1,
    (w + 2 out) x (h + 2 out)."""
    c = corner_cover(round(fits(w, h, radius), 3), out)
    n = min(c.shape[0], (w + 2 * out) // 2, (h + 2 * out) // 2)
    c = c[:n, :n]
    a = np.ones((w + 2 * out, h + 2 * out), np.float32)
    a[:n, :n], a[-n:, :n], a[:n, -n:], a[-n:, -n:] = c, c[::-1], c[:, ::-1], c[::-1, ::-1]
    return a


@lru_cache(maxsize=16)
def mask(w: int, h: int, radius: float, out: int = 0) -> pygame.Surface:
    """``cover`` as a white picture with that alpha (never draw on it: it's kept)."""
    s = pygame.Surface((w + 2 * out, h + 2 * out), pygame.SRCALPHA)
    s.fill((255, 255, 255, 255))
    alpha = pygame.surfarray.pixels_alpha(s)
    alpha[...] = (cover(w, h, radius, out) * 255 + 0.5).astype(np.uint8)
    del alpha
    return s


@lru_cache(maxsize=16)
def spans(w: int, h: int, radius: float, out: int = 0) -> tuple[tuple[int, int, int, int], ...]:
    """The pixels wholly inside, as rectangles (x, y, w, h): one per row through the corners, one for the rest."""
    return _spans(corner_cover(round(fits(w, h, radius), 3), out), w + 2 * out, h + 2 * out)


@lru_cache(maxsize=16)
def round_spans(w: int, h: int, radius: float) -> tuple[tuple[int, int, int, int], ...]:
    """``spans`` of a plain rounded rectangle."""
    return _spans(round_cover(radius), w, h)


def _spans(c: Any, full_w: int, full_h: int) -> tuple[tuple[int, int, int, int], ...]:
    n = min(c.shape[0], full_w // 2, full_h // 2)
    whole = c[:n, :n] >= WHOLE
    first = [int(np.argmax(whole[:, y])) if whole[:, y].any() else n for y in range(n)]
    rows = [(x, y, full_w - 2 * x, 1) for y, x in enumerate(first) if full_w > 2 * x]
    return tuple(rows + [(0, n, full_w, full_h - 2 * n)] + [(x, full_h - 1 - y, rw, 1) for x, y, rw, _ in rows if y < n])
