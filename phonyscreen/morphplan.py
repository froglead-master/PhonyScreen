"""The resize morph by parts, on a spring (polish pass, 2026-12-11; owner: "Start spring morph").

Until now the morph scaled the whole window's old picture into the new one with an ease-out and
cross-faded the two through the middle: the phone showed two pictures at once, and the pill bar and
the panel stretched with it. Here the window is three parts that move on their own, as one piece each:

- the phone (frame + picture): its old picture moves and scales into the new place, the new picture
  following the same path and taking over (same content, so the hand-over doesn't show). Rotate turns
  it for real: the old picture turns 90 degrees into the new one's place.
- the pill bar: a capsule that stretches from its old size to its new one, its icons fading across.
- the settings panel: moves with the window and its bottom edge slides to the new height; a panel
  that only one side has fades out / in with the phone.

The motion is a damped spring (``SPRING_RESPONSE``, ``SPRING_DAMPING``: about 1.5 % overshoot) that
ends when what is left of it is under ``SETTLE_PX``: a bigger change takes a little longer, as in a
real spring. Fades follow a critically damped curve with the same speed (``settle``), which never
goes back.

Pure numpy: functions of time (seconds, arrays) that gpuanim fits into curves for the compositor.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Optional

import numpy as np

SPRING_RESPONSE = 0.32  # seconds: the period of the undamped spring (lower = snappier)
SPRING_DAMPING = 0.8  # 1 = no overshoot; 0.8 overshoots by about 1.5 %
SETTLE_PX = 2.0  # the motion ends once the spring is this close to the end everywhere (the nudge lands it)
MIN_DURATION, MAX_DURATION = 0.22, 0.42

Box = tuple[float, float, float, float]  # x, y, w, h


def _omega() -> float:
    return 2 * math.pi / SPRING_RESPONSE


def spring_raw(t: Any) -> Any:
    """Under-damped spring from 0 to 1 (overshoots a little, then settles)."""
    t = np.maximum(np.asarray(t, np.float64), 0.0)
    w, z = _omega(), SPRING_DAMPING
    wd = w * math.sqrt(1 - z * z)
    return 1 - np.exp(-z * w * t) * (np.cos(wd * t) + z * w / wd * np.sin(wd * t))


def spring(t: Any, duration: float) -> Any:
    """The spring, nudged so it lands exactly on 1 at ``duration`` (the nudge is under SETTLE_PX)."""
    t = np.clip(np.asarray(t, np.float64), 0.0, duration)
    return spring_raw(t) + (1 - float(spring_raw(duration))) * (t / duration) ** 3


def settle(t: Any) -> Any:
    """0 -> 1 without overshoot at the spring's speed (critically damped): drives the fades."""
    t = np.maximum(np.asarray(t, np.float64), 0.0)
    w = _omega()
    return 1 - np.exp(-w * t) * (1 + w * t)


def duration_for(distance: float) -> float:
    """How long until a spring moving ``distance`` pixels stays within SETTLE_PX of its end."""
    z, w = SPRING_DAMPING, _omega()
    amp = max(distance, SETTLE_PX) / math.sqrt(1 - z * z)
    t = math.log(max(1.0, amp / SETTLE_PX)) / (z * w)
    return min(MAX_DURATION, max(MIN_DURATION, t))


def smooth(a: float, b: float, x: Any) -> Any:
    x = np.clip((np.asarray(x, np.float64) - a) / (b - a), 0.0, 1.0)
    return x * x * (3 - 2 * x)


@dataclass
class Part:
    """One piece of the window in the morph. ``src`` = its rect in the old or new window picture
    (window coordinates). The functions take times (seconds) and give, per time:
    ``matrix`` [6]: the part's own pixels (0..w, 0..h) -> screen (m11, m12, m21, m22, m31, m32);
    ``alpha`` [1] or None; ``clip`` [6] or None: left, top, right, bottom, top corners' radius,
    bottom corners' radius, in the part's own pixels."""
    name: str
    which: str  # "old" / "new"
    src: tuple[int, int, int, int]
    matrix: Callable[[Any], Any]
    alpha: Optional[Callable[[Any], Any]] = None
    clip: Optional[Callable[[Any], Any]] = None


def affine(w: float, h: float, cx: Any, cy: Any, sx: Any, sy: Any, angle: Any) -> Any:
    """A part (w x h) scaled by (sx, sy), turned by ``angle`` (radians, clockwise on screen) and
    centred on (cx, cy): as a 3 x 2 matrix, rows of arrays."""
    c, s = np.cos(angle), np.sin(angle)
    m11, m12, m21, m22 = c * sx, s * sx, -s * sy, c * sy
    m31 = cx - (m11 * w / 2 + m21 * h / 2)
    m32 = cy - (m12 * w / 2 + m22 * h / 2)
    return np.stack(np.broadcast_arrays(m11, m12, m21, m22, m31, m32))


def apply(matrix: Any, x: float, y: float) -> tuple[Any, Any]:
    """Where the matrix puts the point (x, y) of the part (tests)."""
    m11, m12, m21, m22, m31, m32 = matrix
    return x * m11 + y * m21 + m31, x * m12 + y * m22 + m32


def _screen(box: Optional[tuple], origin: tuple[int, int]) -> Optional[Box]:
    if box is None:
        return None
    return (float(box[0] + origin[0]), float(box[1] + origin[1]), float(box[2]), float(box[3]))


def _center(b: Box) -> tuple[float, float]:
    return b[0] + b[2] / 2, b[1] + b[3] / 2


def turn(old_rot: int, new_rot: int) -> int:
    """The picture's turn in degrees, clockwise (-90, 0 or 90)."""
    d = (int(new_rot) - int(old_rot) + 180) % 360 - 180
    return d if d in (-90, 90) else 0


def plan(old_origin: tuple[int, int], old: dict, new_origin: tuple[int, int], new: dict) -> tuple[list[Part], float]:
    """The parts and the duration. ``old`` / ``new``: the window's layout as the viewer gives it
    (``frame``, ``bar``, ``panel`` as (x, y, w, h) in the window or None, ``rot`` in degrees,
    ``panel_radius``), ``*_origin`` = the window's top-left on screen."""
    fo, fn = _screen(old["frame"], old_origin), _screen(new["frame"], new_origin)
    bo, bn = _screen(old["bar"], old_origin), _screen(new["bar"], new_origin)
    po, pn = _screen(old.get("panel"), old_origin), _screen(new.get("panel"), new_origin)
    d = turn(old.get("rot", 0), new.get("rot", 0))
    rad = math.radians(d)
    (cox, coy), (cnx, cny) = _center(fo), _center(fn)

    # how far anything moves: the spring's length
    dist = math.hypot(cnx - cox, cny - coy) + max(abs(fn[2] - (fo[3] if d else fo[2])),
                                                  abs(fn[3] - (fo[2] if d else fo[3]))) / 2
    dist += abs(rad) * math.hypot(fo[2], fo[3]) / 2
    (bcx, bcy), (bnx, bny) = _center(bo), _center(bn)
    dist = max(dist, math.hypot(bnx - bcx, bny - bcy) + abs(bn[2] - bo[2]) / 2)
    if po is not None and pn is not None:
        dist = max(dist, math.hypot(pn[0] - po[0], pn[1] - po[1]) + abs(pn[3] - po[3]))
    T = duration_for(dist)

    def e(t: Any) -> Any:
        return spring(t, T)

    def lerp(a: float, b: float, t: Any) -> Any:
        return a + (b - a) * e(t)

    parts: list[Part] = []

    # the phone: both pictures on one path; the old one's own axes end on the new one's turned axes
    wo, ho, wn, hn = fo[2], fo[3], fn[2], fn[3]
    to_w, to_h = (hn, wn) if d else (wn, hn)  # the old picture's size at the end, in its own axes
    from_w, from_h = (ho, wo) if d else (wo, ho)  # the new picture's size at the start, in its own axes

    def phone_old(t: Any) -> Any:
        return affine(wo, ho, lerp(cox, cnx, t), lerp(coy, cny, t), lerp(wo, to_w, t) / wo,
                      lerp(ho, to_h, t) / ho, rad * e(t))

    def phone_new(t: Any) -> Any:
        return affine(wn, hn, lerp(cox, cnx, t), lerp(coy, cny, t), lerp(from_w, wn, t) / wn,
                      lerp(from_h, hn, t) / hn, rad * (e(t) - 1))

    parts.append(Part("phone", "old", _int(old["frame"]), phone_old,
                      alpha=lambda t: 1 - smooth(0.85, 0.9, settle(t))))  # (until the new one is opaque)
    parts.append(Part("phone", "new", _int(new["frame"]), phone_new, alpha=lambda t: smooth(0.45, 0.85, settle(t))))

    # the settings panel
    def follow(p: Box, anchor: tuple[float, float]) -> Callable[[Any], Any]:
        """The panel moving with the phone's centre."""
        def m(t: Any) -> Any:
            return affine(p[2], p[3], lerp(cox, cnx, t) - anchor[0] + p[0] + p[2] / 2,
                          lerp(coy, cny, t) - anchor[1] + p[1] + p[3] / 2, 1.0, 1.0, 0.0)
        return m

    r = float(new.get("panel_radius") or old.get("panel_radius") or 0)
    if po is not None and pn is not None:  # the new panel: moves, its bottom edge slides
        def panel_m(t: Any) -> Any:
            return affine(pn[2], pn[3], lerp(po[0], pn[0], t) + pn[2] / 2, lerp(po[1], pn[1], t) + pn[3] / 2,
                          1.0, 1.0, 0.0)

        def panel_clip(t: Any) -> Any:
            h = lerp(po[3], pn[3], t)
            z = np.zeros_like(h)
            return np.stack([z, z, z + pn[2], h, z + r, z + r])

        parts.append(Part("panel", "new", _int(new["panel"]), panel_m, clip=panel_clip))
    elif po is not None:
        parts.append(Part("panel", "old", _int(old["panel"]), follow(po, (cox, coy)),
                          alpha=lambda t: 1 - smooth(0.0, 0.45, settle(t))))  # half gone at 0.05 s, gone at 0.08 s
    elif pn is not None:
        parts.append(Part("panel", "new", _int(new["panel"]), follow(pn, (cnx, cny)),  # fades in from the start
                          alpha=lambda t: smooth(0.0, 0.45, settle(t))))  # half there at 0.05 s, all at 0.08 s (owner 2026-12-14)

    # the pill bar: a capsule stretching from the old size to the new, the icons fading across
    def bar_m(b: Box) -> Callable[[Any], Any]:
        def m(t: Any) -> Any:
            return affine(b[2], b[3], lerp(bcx, bnx, t), lerp(bcy, bny, t), 1.0, 1.0, 0.0)
        return m

    def bar_clip(b: Box) -> Callable[[Any], Any]:
        def c(t: Any) -> Any:
            w, h = lerp(bo[2], bn[2], t), lerp(bo[3], bn[3], t)
            return np.stack([b[2] / 2 - w / 2, b[3] / 2 - h / 2, b[2] / 2 + w / 2, b[3] / 2 + h / 2, h / 2, h / 2])
        return c

    parts.append(Part("bar", "old", _int(old["bar"]), bar_m(bo), clip=bar_clip(bo),
                      alpha=lambda t: 1 - smooth(0.6, 0.65, settle(t))))
    parts.append(Part("bar", "new", _int(new["bar"]), bar_m(bn), clip=bar_clip(bn),
                      alpha=lambda t: smooth(0.1, 0.6, settle(t))))
    return parts, T


def _int(box: Any) -> tuple[int, int, int, int]:
    return (int(box[0]), int(box[1]), int(box[2]), int(box[3]))
