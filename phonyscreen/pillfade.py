"""The pill bar fades away and comes back (v0.7 R7, owner 2026-12-12: "let's do this", above all for mini mode).

Setting ``hide_bar`` (Settings › General: Off / In mini mode (default) / Always; v0.7.3). About ``HIDE_AFTER`` seconds after the pointer
leaves the top of the phone the pill fades out, shrinking to a dot in its middle (bardot.py); it fades back in on a spring
as the pointer comes near the top of the phone again (``near_zone``), or on a tap on the frame above the screen
or on the dot (a touchscreen has no pointer to hover; the screen's own top strip stays the phone's: scroll to top, Notification
and Control Center start there). It never hides while the viewer holds it (``hold``: "⋯", Settings, Photos, the
keypad, a locked phone, a button held down, ...).

The window is a shaped window (SetWindowRgn), which can't be partly transparent: the pill leaves the window's
shape and its motion plays in a GPU overlay (gpuanim.PillScene) that the window loop never waits for, so the
phone's picture keeps its frame rate. On the way back the pill rejoins the shape once it is almost there
(``SHAPE_AT``), under the overlay's last frames, so the hand-over doesn't show. Without the GPU path or with
Windows' Animation effects off it simply appears and disappears.

``Fader`` is the timing only; the viewer gives it three functions: ``shape(with_bar)``, ``play(curve,
duration)`` (an overlay motion of the pill's visibility, 1 = there, 0 = gone; False = can't) and ``stop()``.
"""

from __future__ import annotations

from typing import Any, Callable, Optional

import numpy as np
import pygame

from phonyscreen import morphplan

HIDE_AFTER = 2.0  # seconds after the pointer left the top of the phone
HIDE_SECONDS = 0.30  # fading out: settles without overshoot
SHOW_SECONDS = 0.36  # coming back: on the spring (morphplan's: about 1.5 % overshoot, in its size only)
SHRINK = (0.30, 0.45)  # its width and height when gone: toward the dot in its middle (bardot.py; roadmap 10g)
NEAR_MARGIN = 16  # px at 100 %: around the phone and above the pill, where the pointer counts as near
TOP_SHARE = 0.10  # the top of the phone's screen that brings it back (share of the screen's height) ...
TOP_MIN = 40  # ... at least this many px at 100 %
SHAPE_AT = 0.97  # coming back: the window takes the pill back into its shape this far in
LET_GO = 0.03  # going: the window lets go of the pill this long after the overlay took it (nothing waits for the
# overlay to be on screen: the window loop goes on)


def near_zone(lay: Any) -> pygame.Rect:
    """Where the pointer brings the pill back and keeps it (window coordinates): the pill's place and the top
    of the phone, a little wider and higher than both (the pointer coming from above or the side)."""
    ui = lay.ui
    m = max(1, round(NEAR_MARGIN * ui))
    scr = lay.screen
    bottom = scr.top + max(round(TOP_MIN * ui), round(scr.h * TOP_SHARE))
    left, right = min(lay.frame.left, lay.bar.left) - m, max(lay.frame.right, lay.bar.right) + m
    return pygame.Rect(left, lay.bar.top - m, right - left, bottom - (lay.bar.top - m))


def top_frame(lay: Any, pos: tuple[int, int]) -> bool:
    """On the frame above the phone's screen (a touchscreen's tap there brings the pill back)."""
    f, scr = lay.frame, lay.screen
    return f.left <= pos[0] < f.right and f.top <= pos[1] < scr.top


def hide_curve(t: Any, duration: float) -> Any:
    """0 -> 1 without overshoot, landing exactly at ``duration``."""
    t = np.clip(np.asarray(t, np.float64), 0.0, duration)
    return morphplan.settle(t) + (1 - float(morphplan.settle(duration))) * (t / duration) ** 3


def curve(v0: float, v1: float, duration: float) -> Callable[[Any], Any]:
    """The pill's visibility from ``v0`` to ``v1`` over ``duration`` seconds: on the spring when it comes back,
    settling when it goes."""
    ease = (lambda t: morphplan.spring(t, duration)) if v1 > v0 else (lambda t: hide_curve(t, duration))
    return lambda t: v0 + (v1 - v0) * ease(t)


def pose(v: Any) -> tuple[Any, Any, Any]:
    """(width, height, opacity) at visibility ``v``: 1 = as it is."""
    v = np.asarray(v, np.float64)
    return SHRINK[0] + (1 - SHRINK[0]) * v, SHRINK[1] + (1 - SHRINK[1]) * v, np.clip(v, 0.0, 1.0)


class Fader:
    """shown -> hiding -> hidden -> showing -> shown. ``tick`` from the window loop; the motion itself plays in
    the compositor."""

    def __init__(self, shape: Callable[[bool], None], play: Callable[[Callable[[Any], Any], float], bool],
                 stop: Callable[[], None]) -> None:
        self._shape, self._play, self._stop = shape, play, stop
        self.state = "shown"
        self.in_shape = True  # the pill is part of the window's shape (clicks reach it)
        self.away_since: Optional[float] = None
        self._t0 = 0.0
        self._duration = 0.0
        self._curve: Callable[[Any], Any] = lambda t: 1.0
        self._overlay = False

    @property
    def moving(self) -> bool:
        return self.state in ("hiding", "showing")

    def visibility(self, now: float) -> float:
        if self.state == "shown":
            return 1.0
        if self.state == "hidden":
            return 0.0
        return float(self._curve(min(max(now - self._t0, 0.0), self._duration)))

    def tick(self, now: float, enabled: bool, hold: bool, near: bool, pressed: bool = False) -> None:
        """``pressed``: a button or finger is down on the phone. It keeps the pill from going, but never brings a
        faded one back (owner 2026-12-14: a click or a swipe at the bottom of the phone made it come back and fade
        again)."""
        stay = not enabled or hold or near
        if self.state == "shown":
            if stay or pressed:
                self.away_since = None
            elif self.away_since is None:
                self.away_since = now
            elif now - self.away_since >= HIDE_AFTER:
                self._begin(now, 0.0)
        elif self.state == "hiding":
            if stay:
                self._begin(now, 1.0)
                return
            if self.in_shape and now - self._t0 >= LET_GO:
                self._set_shape(False)
            if now - self._t0 >= self._duration:
                self._end_overlay()
                self.state = "hidden"
        elif self.state == "hidden":
            if stay:
                self._begin(now, 1.0)
        elif self.state == "showing":
            if not enabled:
                self.show_now()
                return
            t = now - self._t0
            if not self.in_shape and (t >= self._duration or self.visibility(now) >= SHAPE_AT):
                self._set_shape(True)
            if t >= self._duration + 0.03:  # (a frame or two later: the window has the pill on screen)
                self._end_overlay()
                self.state, self.away_since = "shown", None

    def _begin(self, now: float, target: float) -> None:
        v0 = self.visibility(now)
        duration = (HIDE_SECONDS if target < v0 else SHOW_SECONDS) * max(0.4, abs(target - v0))
        fn = curve(v0, target, duration)
        if self._play(fn, duration):  # (the new motion replaces any running one)
            self._overlay = True
            self._t0, self._duration, self._curve = now, duration, fn
            self.state = "hiding" if target < v0 else "showing"
        else:  # no animation: at once (the window takes the pill before any overlay goes)
            self._set_shape(target >= v0)
            self._end_overlay()
            self.state = "shown" if target >= v0 else "hidden"
        self.away_since = None

    def show_now(self) -> None:
        """Back at once, no motion (a resize, the tray, the setting turned off). The window takes the pill first,
        then the overlay goes (no frame without it)."""
        self._set_shape(True)
        self._end_overlay()
        self.state, self.away_since = "shown", None

    def finish(self) -> None:
        """A running motion ends where it was going, at once (the window goes to the tray or is minimized: the
        overlay mustn't stay on screen without it)."""
        if self.state == "hiding":
            self._set_shape(False)
            self._end_overlay()
            self.state = "hidden"
        elif self.state == "showing":
            self.show_now()

    def _set_shape(self, with_bar: bool) -> None:
        if with_bar != self.in_shape:
            self.in_shape = with_bar
            self._shape(with_bar)

    def _end_overlay(self) -> None:
        if self._overlay:
            self._overlay = False
            self._stop()
