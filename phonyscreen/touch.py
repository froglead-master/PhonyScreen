"""How PhonyScreen's mouse, wheel, touchpad and touchscreen input becomes finger touches on the
iPhone. Background and measurements: docs/GESTURES.md.

Two halves:

* :class:`TouchPump` (the phone connection's asyncio loop) plays every virtual finger to the phone
  like a real digitizer: one report every PUMP_DT with all fingers in it, each finger's samples
  played with their real timing (PLAY_DELAY after they happened, so bunched input is spread out
  again), and a tiny tremor while a finger rests. iOS times touches by their arrival and ignores
  repeated identical positions, so without that a finger that stopped before lifting still
  flicked the content, and bunched samples lost a flick's speed.
* gesture classes (window thread, or the touchpad reader's thread; plain logic, unit tested) turn
  input into ``("touch", key, phase, x, y, t)`` events in phone-picture pixels: ``phase`` is
  "down" / "move" / "up", or "path" with ``x`` = a list of future ``(t, x, y)`` samples.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

PUMP_DT = 0.008  # one report per 8 ms while a finger is down (iPhone digitizers sample at 120-240 Hz)
PLAY_DELAY = 0.012  # samples are played this long after they happened (room to interpolate)
STILL_AFTER = 0.03  # no new position for this long: the finger rests -> tremor
TREMOR = 40  # rest jitter in 1/65535 of the screen (~0.5 pt): measured to stop a flick like a resting finger
MAX_CATCH_UP = 0.25  # after a stall, play a finger at most this much faster until it's back on time
MAX_LAG = 0.15  # ... and never let it fall further behind than this (older samples are skipped)
SLOP_PT = 10.0  # iOS starts scrolling only after a finger moved ~10 pt (measured: content = finger - 10 pt)
# A finger's number in the report: the first free one of these. 0 last: iOS dropped a Home Screen icon dragged by finger 0
# half way between it and the report's empty places at (0, 0) (docs/GESTURES.md §1). Xcode's single finger is 2 too.
NUMBERS = (2, 3, 4, 1, 0)
EDGE_MARGIN_PT = 28.0  # scroll / wheel fingers stay this far from the screen edges (Home, Back, Control Center)

Event = tuple


# -- the pump (asyncio side) --------------------------------------------------------------------------
class _Finger:
    __slots__ = ("ident", "samples", "up_t", "offset", "sent", "flip", "last_xy", "moved_tp")

    def __init__(self, ident: int, t: float, x: float, y: float) -> None:
        self.ident = ident
        self.samples: deque[tuple[float, float, float]] = deque([(t, x, y)])
        self.up_t: Optional[float] = None
        self.offset: Optional[float] = None  # play time = clock - offset (set when first sent)
        self.sent = False
        self.flip = False
        self.last_xy = (x, y)
        self.moved_tp = t  # play time when the position last changed


class TouchPump:
    """``send(contacts)``: one report, contacts = [(identity 0..4, u, v, touching)] with u, v in
    0..65535. ``to_unit(x, y)``: picture pixels -> 0..1 screen coordinates."""

    def __init__(self, send: Callable[[list], Awaitable[None]], to_unit: Callable[[float, float], tuple[float, float]],
                 clock: Callable[[], float] = time.perf_counter, on_sent: Optional[Callable[[list], None]] = None) -> None:
        self.send = send
        self.to_unit = to_unit
        self.clock = clock
        self.on_sent = on_sent
        self.fingers: dict[Any, _Finger] = {}
        self.wake: Optional[asyncio.Event] = None

    # called on the loop thread
    def feed(self, key: Any, phase: str, x: Any, y: float, t: float) -> None:
        f = self.fingers.get(key)
        if phase == "down":
            if f is not None and f.up_t is None:
                phase = "move"  # already down
            else:
                if f is not None:  # lifted but not played out yet: let it finish under another key
                    self.fingers[(key, "old", id(f))] = self.fingers.pop(key)
                used = {g.ident for g in self.fingers.values()}
                free = [i for i in NUMBERS if i not in used]
                if free:
                    self.fingers[key] = _Finger(free[0], t, x, y)
                    self._wake()
                return
        if f is None or f.up_t is not None:
            return
        if phase == "move":
            while f.samples and f.samples[-1][0] > t:
                f.samples.pop()
            f.samples.append((t, x, y))
        elif phase == "path":
            pts = list(x)
            if pts:
                while len(f.samples) > 1 and f.samples[-1][0] >= pts[0][0]:
                    f.samples.pop()
                f.samples.extend(pts)
        elif phase == "up":
            if x is not None:
                while len(f.samples) > 1 and f.samples[-1][0] > t:
                    f.samples.pop()
                if (x, y) != f.samples[-1][1:]:
                    f.samples.append((t, x, y))
            f.up_t = max(t, f.samples[-1][0])
        self._wake()

    def _wake(self) -> None:
        if self.wake is not None:
            self.wake.set()

    @staticmethod
    def _at(samples: deque, tp: float) -> tuple[float, float, bool]:
        """Position at play time tp (linear between samples), and whether the finger is moving."""
        while len(samples) > 1 and samples[1][0] <= tp:
            samples.popleft()
        t0, x0, y0 = samples[0]
        if len(samples) == 1 or tp <= t0:
            return x0, y0, tp - t0 < STILL_AFTER
        t1, x1, y1 = samples[1]
        a = (tp - t0) / (t1 - t0) if t1 > t0 else 1.0
        return x0 + (x1 - x0) * a, y0 + (y1 - y0) * a, True

    def step(self) -> list[tuple[int, int, int, bool]]:
        """The report for now (empty: nothing to send)."""
        now = self.clock()
        out: list[tuple[int, int, int, bool]] = []
        for key, f in list(self.fingers.items()):
            if f.offset is None:
                if f.samples[0][0] > now - PLAY_DELAY:
                    continue  # not due yet
                f.offset = now - f.samples[0][0]  # PLAY_DELAY, or more after a stall
            else:
                lag = f.offset - PLAY_DELAY
                if lag > 0:  # catch up gently after a stall
                    f.offset -= min(lag, PUMP_DT * MAX_CATCH_UP)
                if f.offset > PLAY_DELAY + MAX_LAG:
                    f.offset = PLAY_DELAY + MAX_LAG
            tp = now - f.offset
            if f.up_t is not None and tp >= f.up_t and f.sent:
                x, y, _ = self._at(f.samples, f.up_t)
                u, v = self._unit(x, y)
                out.append((f.ident, u, v, False))
                del self.fingers[key]
                continue
            x, y, _ = self._at(f.samples, tp)
            if abs(x - f.last_xy[0]) > 0.01 or abs(y - f.last_xy[1]) > 0.01:
                f.last_xy, f.moved_tp = (x, y), tp
            moving = tp - f.moved_tp < STILL_AFTER  # by position: input may repeat the same point
            u, v = self._unit(x, y)
            if not moving and f.sent:  # resting: a real finger is never perfectly still
                f.flip = not f.flip
                v = min(65535, max(0, v + (TREMOR if f.flip else 0)))
            out.append((f.ident, u, v, True))
            f.sent = True
        return out

    def _unit(self, x: float, y: float) -> tuple[int, int]:
        u, v = self.to_unit(x, y)
        return max(0, min(65535, int(u * 65535))), max(0, min(65535, int(v * 65535)))

    async def run(self) -> None:
        self.wake = asyncio.Event()
        nxt = self.clock()
        while True:
            if not self.fingers:
                self.wake.clear()
                await self.wake.wait()
                nxt = self.clock()
            report = self.step()
            if report:
                await self.send(report)
                if self.on_sent is not None:
                    self.on_sent(report)
            nxt += PUMP_DT
            delay = nxt - self.clock()
            if delay < -PUMP_DT:
                nxt = self.clock()  # fell behind: don't burst to catch up
                delay = 0
            await asyncio.sleep(max(0.0, delay))


# -- geometry helpers -------------------------------------------------------------------------------
@dataclass
class Screen:
    """The phone picture as shown: w x h pixels, ``pt`` phone points per picture pixel."""

    w: int
    h: int
    pt: float = 1.0

    def margin(self) -> float:
        return min(EDGE_MARGIN_PT / self.pt, min(self.w, self.h) * 0.12)

    def clamp(self, x: float, y: float, m: Optional[float] = None) -> tuple[float, float]:
        m = self.margin() if m is None else m
        return min(max(x, m), self.w - 1 - m), min(max(y, m), self.h - 1 - m)


def axis_lock(dx: float, dy: float, deg: float = 25.0) -> tuple[float, float]:
    """(1, 0), (0, 1) or (1, 1): which axes a scroll that started with (dx, dy) may move along."""
    ang = math.degrees(math.atan2(abs(dy), abs(dx)))
    if ang <= deg:
        return 1.0, 0.0
    if ang >= 90 - deg:
        return 0.0, 1.0
    return 1.0, 1.0


class Stroke:
    """One virtual finger dragged by relative motion (touchpad scroll, mouse wheel).

    It engages first: down, an easy move of ENGAGE x iOS's slop over ENGAGE_T, a short rest, and
    only then the real motion. iOS scrolls only once it has recognised the pan, a little after the
    slop; motion before that is lost, and the faster a drag starts the more (measured: a 52 px glide
    moved the content 15-31 px; engaged, exactly 52). So the content moves exactly as far as the
    fingers / notches say. With ``timeshift`` (touchpad), the real motion is played that much later
    with its own timing, so even a flick shorter than the engage keeps its speed at the lift; the
    delay then shrinks while the fingers move (played at most CATCH_UP faster).

    It starts where the pointer is, like a finger put down there (only nudged so the engage move
    stays on the screen). Beyond the screen margin it rests briefly, lifts and grips again at the
    far side, with RUNWAY of the screen ahead (a lift while moving would fling). The first grip used
    to get that runway too, so a swipe up with the pointer near the top started 60 % down the
    screen: in Control Center, on the volume slider (2026-12-02, the owner's volume went up)."""

    REGRIP_REST = 0.1  # rest this long before lifting to grip again (no momentum)
    RUNWAY = 0.6  # a re-grip wants this much of the screen ahead of the finger along the scroll axis
    ENGAGE = 1.5  # engage move, in iOS slops (SLOP_PT)
    ENGAGE_T = 0.024  # s for the engage move
    SETTLE_T = 0.016  # s of rest (with tremor) after it, before the real motion
    CATCH_UP = 0.15  # with timeshift: play up to 15 % faster until the engage delay is gone

    def __init__(self, key: str, scr: Screen, at: tuple[float, float], lock: tuple[float, float],
                 first: tuple[float, float], t: float, out: list, timeshift: bool = False,
                 regrip_pt: float = 0.0) -> None:
        self.key, self.scr, self.lock = key, scr, lock
        self.regrip_pt = regrip_pt  # a re-grip up or down lands at least this far from the top and bottom edge
        self.timeshift = timeshift
        self.offset = 0.0  # with timeshift: real motion at t is played at t + offset
        self.last_real = t
        self.dir = (math.copysign(1.0, first[0]) if lock[0] else 0.0, math.copysign(1.0, first[1]) if lock[1] else 0.0)
        self.rest_until = 0.0
        self.ready_t = t  # real motion is applied from this time on (after the engage)
        self.pending = (0.0, 0.0)  # motion that arrived during the engage
        self.grips = 0
        self._grip(at, t, out)

    def _start_point(self, at: tuple[float, float]) -> tuple[float, float]:
        scr = self.scr
        m = scr.margin()
        x, y = scr.clamp(*at)
        if self.grips == 0:  # the first grip: under the pointer, with room for the engage move only
            e = SLOP_PT / scr.pt * self.ENGAGE + 1.0
            if self.dir[1] < 0:
                y = max(y, min(scr.h - 1, m * 0.5 + e))
            elif self.dir[1] > 0:
                y = min(y, max(0.0, scr.h - 1 - m * 0.5 - e))
            if self.dir[0] < 0:
                x = max(x, min(scr.w - 1, m * 0.5 + e))
            elif self.dir[0] > 0:
                x = min(x, max(0.0, scr.w - 1 - m * 0.5 - e))
            return x, y
        if self.lock == (0.0, 1.0) or self.lock == (1.0, 1.0):
            span = scr.h - 1 - 2 * m
            need = span * self.RUNWAY
            if self.dir[1] < 0 and y - m < need:  # moving up: room above
                y = min(scr.h - 1 - m, m + need)
            elif self.dir[1] > 0 and scr.h - 1 - m - y < need:
                y = max(m, scr.h - 1 - m - need)
            inside = min(self.regrip_pt / scr.pt, scr.h * 0.25)
            y = min(max(y, inside), scr.h - 1 - inside)
        if self.lock == (1.0, 0.0) or self.lock == (1.0, 1.0):
            span = scr.w - 1 - 2 * m
            need = span * self.RUNWAY
            if self.dir[0] < 0 and x - m < need:
                x = min(scr.w - 1 - m, m + need)
            elif self.dir[0] > 0 and scr.w - 1 - m - x < need:
                x = max(m, scr.w - 1 - m - need)
        return x, y

    def _grip(self, at: tuple[float, float], t: float, out: list) -> None:
        x, y = self._start_point(at)
        out.append(("touch", self.key, "down", x, y, t))
        e = SLOP_PT / self.scr.pt * self.ENGAGE
        n = 3
        for i in range(1, n + 1):
            out.append(("touch", self.key, "move", x + self.dir[0] * e * i / n, y + self.dir[1] * e * i / n,
                        t + self.ENGAGE_T * i / n))
        self.pos = (x + self.dir[0] * e, y + self.dir[1] * e)
        jit = 0.3 / max(self.scr.pt, 1e-3)  # ~0.3 pt across the scroll axis: "still there", not "moved"
        ts = t + self.ENGAGE_T
        for j, off in enumerate((jit, 0.0)):
            ox, oy = (off * abs(self.dir[1]), off * abs(self.dir[0])) if any(self.dir) else (0.0, off)
            out.append(("touch", self.key, "move", self.pos[0] + ox, self.pos[1] + oy, ts + self.SETTLE_T * (j + 1) / 2))
        self.ready_t = ts + self.SETTLE_T
        self.pending = (0.0, 0.0)
        if self.timeshift:
            self.offset, self.last_real = self.ready_t - t, t
        self.grips += 1

    def _shift(self, t: float) -> float:
        """Real time -> play time (timeshift: later by the engage, shrinking as the fingers move)."""
        if not self.timeshift:
            return t
        if t > self.last_real:
            self.offset = max(0.0, self.offset - (t - self.last_real) * self.CATCH_UP)
            self.last_real = t
        return t + self.offset

    def move(self, dx: float, dy: float, t: float, out: list) -> None:
        t = self._shift(t)
        if t < self.rest_until:
            return  # resting before a re-grip: this motion is lost
        if self.rest_until:
            self.rest_until = 0.0
            out.append(("touch", self.key, "up", self.pos[0], self.pos[1], t))
            back = (-self.dir[0] * self.scr.w, -self.dir[1] * self.scr.h)  # the far side: _start_point pulls it in
            self._grip((self.pos[0] + back[0], self.pos[1] + back[1]), t + 0.03, out)
            return
        dx, dy = dx * self.lock[0], dy * self.lock[1]
        if t < self.ready_t:  # still engaging: keep it for later
            self.pending = (self.pending[0] + dx, self.pending[1] + dy)
            return
        if self.pending != (0.0, 0.0):
            dx, dy = dx + self.pending[0], dy + self.pending[1]
            self.pending = (0.0, 0.0)
        if dx * self.dir[0] < 0 or dy * self.dir[1] < 0:  # reversing: the far side is now behind
            self.dir = (math.copysign(1.0, dx) if dx and self.lock[0] else self.dir[0],
                        math.copysign(1.0, dy) if dy and self.lock[1] else self.dir[1])
        nx, ny = self.pos[0] + dx, self.pos[1] + dy
        m = self.scr.margin() * 0.5
        if not (m <= nx <= self.scr.w - 1 - m and m <= ny <= self.scr.h - 1 - m):
            self.rest_until = t + self.REGRIP_REST  # out of room: rest (the pump adds tremor), then re-grip
            return
        self.pos = (nx, ny)
        out.append(("touch", self.key, "move", nx, ny, t))

    def lift(self, t: float, out: list) -> None:
        if self.timeshift:
            t = self._shift(t)
        elif self.pending != (0.0, 0.0) and t >= self.ready_t:
            self.move(0.0, 0.0, t, out)
        out.append(("touch", self.key, "up", self.pos[0], self.pos[1], max(t, self.ready_t + PUMP_DT)))


class EdgeSwipe(Stroke):
    """A two-finger touchpad swipe down from the top zone: one finger from the top edge itself (where iOS starts
    Notification Center, top left, and Control Center, top right; a scroll's finger stays EDGE_MARGIN_PT inside,
    so they opened only now and then: owner 2026-12-14), following the fingers down, never gripping again (the
    pulled-down page would go back up). Real timing as a scroll's (timeshift): it lifts at the fingers' speed."""

    def __init__(self, key: str, scr: Screen, x: float, t: float, out: list) -> None:
        super().__init__(key, scr, (x, 0.0), (0.0, 1.0), (0.0, 1.0), t, out, timeshift=True)

    def _start_point(self, at: tuple[float, float]) -> tuple[float, float]:
        return min(max(at[0], 1.0), self.scr.w - 2.0), 0.0

    def move(self, dx: float, dy: float, t: float, out: list) -> None:
        t = self._shift(t)
        dy = dy * self.lock[1]
        if t < self.ready_t:  # still engaging: keep it for later
            self.pending = (0.0, self.pending[1] + dy)
            return
        dy, self.pending = dy + self.pending[1], (0.0, 0.0)
        ny = min(max(self.pos[1] + dy, 0.0), self.scr.h - 1.0)
        if ny != self.pos[1]:
            self.pos = (self.pos[0], ny)
            out.append(("touch", self.key, "move", self.pos[0], ny, t))


# -- touchpad: raw contacts --------------------------------------------------------------------------
class PadFrames:
    """Assembles Windows Precision Touchpad reports into frames of touching contacts. A report lists
    every finger slot, but only the first ``count`` are this frame's; hybrid touchpads spread a frame
    over several reports (``count`` 0 on the later ones)."""

    def __init__(self) -> None:
        self.want = 0
        self.seen = 0
        self.got: list[tuple[int, float, float]] = []

    def report(self, contacts: list, count: int) -> Optional[list[tuple[int, float, float]]]:
        if count > 0:
            self.want, self.seen, self.got = count, 0, []
        elif not self.want:
            return None
        take = contacts[: self.want - self.seen]
        self.seen += len(take)
        self.got += [(int(c[0]), float(c[2]), float(c[3])) for c in take if c[1]]
        if self.seen >= self.want:
            self.want = 0
            return self.got
        return None


@dataclass
class PadContext:
    """What the touchpad gesture needs to know about the window when a gesture starts."""

    scr: Screen
    pointer: Optional[tuple[float, float]]  # picture pixels, None if the pointer isn't over the phone screen
    home_bar: bool = False  # the pointer is in the two-finger Home zone (frame below the screen + the screen's bottom strip)
    gain: float = 7.0  # picture pixels per mm of finger travel
    top_x: Optional[float] = None  # in the top-edge zone (frame above + the screen's top strip): the pointer's x in picture px


class PadGesture:
    """Two fingers on the touchpad drive the phone like one finger on its screen: a two-finger move
    is a one-finger drag at the pointer, at a fixed gain (a full stroke across the touchpad ~ one
    phone screen), and it lifts when the fingers lift, at their real speed, so iOS's own momentum
    and page flips happen as with a finger. Fingers spreading or pinching = a two-finger pinch on
    the phone. A swipe up with the pointer on the frame below the screen is a system gesture (no
    touches reach the phone): decided when the fingers lift, Home, or App Switcher if they rested
    (slowed right down, see held_before_lift) for HOME_SWIPE_PAUSE first. The touchpad keeps
    reporting resting fingers (every 8 ms on the owner's), so a hold isn't mistaken for a lift."""

    START_MM = 1.2  # centroid travel before anything is sent (resting fingers send nothing)
    PINCH_MM = 2.0  # spread change before the centroid moved START_MM -> it's a pinch
    HOME_DISTANCE = 0.08  # fraction of the screen height (as content travel) for Home on the bottom frame
    HOLD_REF_MM = 80.0  # scale for the release-jerk allowance (HOME_LIFT_JERK of it: 1.6 mm)
    # Resting fingers on a touchpad wobble more than a resting pointer: the owner's slowest recorded
    # half second (2 mm drift) peaked at 13 mm/s over 80 ms windows. Their quick swipes: 150-300 mm/s.
    HOLD_SPEED_MM = 20.0  # fingers slower than this (mm/s) are resting
    HOLD_WINDOW = 0.15  # s of smoothing for that speed

    def __init__(self, natural: bool = True) -> None:
        self.natural = natural  # Windows' "Down motion scrolls up" (the default): content follows the fingers
        self.state = "idle"  # idle | armed | scroll | pinch | home | swallow
        self.ctx: Optional[PadContext] = None
        self.start: Optional[dict] = None
        self.stroke: Optional[Stroke] = None
        self.last_t = -1e9  # last frame with fingers down
        self.pinch: Optional[dict] = None
        self.home_travel = 0.0
        self.home_samples: list[tuple[float, float]] = []  # (t, fingers' y in mm) during a Home swipe

    @property
    def active(self) -> bool:
        return self.state != "idle"

    LOST_AFTER = 0.08  # no report for this long while fingers were down: they lifted

    def tick(self, t: float) -> list[Event]:
        """Some touchpads stop reporting without a lift report: treat silence as a lift."""
        if self.state != "idle" and t - self.last_t > self.LOST_AFTER:
            out: list[Event] = []
            self._end(self.last_t + PUMP_DT, out, lifted=True)
            self.state = "idle"
            return out
        return []

    @staticmethod
    def _two(frame: list) -> tuple[tuple[float, float], float, float]:
        (_, ax, ay), (_, bx, by) = frame[0], frame[1]
        return ((ax + bx) / 2, (ay + by) / 2), math.hypot(bx - ax, by - ay), math.atan2(by - ay, bx - ax)

    def frame(self, t: float, frame: list, ctx_fn: Callable[[], Optional[PadContext]]) -> list[Event]:
        out: list[Event] = []
        n = len(frame)
        if n:
            self.last_t = t
        if n != 2:
            self._end(t, out, lifted=n < 2)
            if n > 2:
                self.state = "swallow"  # three or more fingers: Windows' gestures, not ours
            elif n == 0:
                self.state = "idle"
            elif self.state != "idle":
                self.state = "swallow"  # one finger left: wait for it to lift
            return out
        if self.state == "swallow":
            return out
        c, spread, ang = self._two(frame)
        if self.state == "idle":
            ctx = ctx_fn()
            if ctx is None or (ctx.pointer is None and not ctx.home_bar and ctx.top_x is None):
                self.state = "swallow"  # not over the phone: Windows scrolls whatever is there
                return out
            self.ctx, self.state = ctx, "armed"
            self.start = {"c": c, "spread": spread, "t": t}
            return out
        assert self.ctx is not None and self.start is not None
        ctx, s = self.ctx, self.start
        k = ctx.gain * (1.0 if self.natural else -1.0)
        if self.state == "armed":
            moved = (c[0] - s["c"][0], c[1] - s["c"][1])
            dist = math.hypot(*moved)
            if ctx.pointer is not None and abs(spread - s["spread"]) >= self.PINCH_MM and dist < self.START_MM:
                self._start_pinch(c, spread, ang, t, out)
                return out
            if dist < self.START_MM:
                return out
            dx, dy = moved[0] * k, moved[1] * k
            if ctx.home_bar and abs(moved[1]) >= abs(moved[0]) and moved[1] < 0:  # fingers up in the Home zone
                self.state, self.home_travel = "home", -moved[1] * ctx.gain
                self.home_samples = [(s["t"], s["c"][1]), (t, c[1])]
                s["c"] = c
                return out
            if ctx.top_x is not None and abs(moved[1]) >= abs(moved[0]) and dy > 0:  # down from the top zone
                self.stroke = EdgeSwipe("pad", ctx.scr, ctx.top_x, t, out)  # from the top edge itself
                self.stroke.move(dx, dy, t, out)
                s["c"] = c
                self.state = "scroll"
                return out
            if ctx.pointer is None:  # on the frame, not upward: nothing to scroll
                self.state = "swallow"
                s["c"] = c
                return out
            assert ctx.pointer is not None
            self.stroke = Stroke("pad", ctx.scr, ctx.pointer, axis_lock(dx, dy), (dx, dy), t, out, timeshift=True)
            self.stroke.move(dx, dy, t, out)
            s["c"] = c
            self.state = "scroll"
            return out
        if self.state == "home":
            self.home_travel += -(c[1] - s["c"][1]) * ctx.gain
            s["c"] = c
            if len(self.home_samples) < 4000:
                self.home_samples.append((t, c[1]))
            return out
        if self.state == "scroll":
            assert self.stroke is not None
            self.stroke.move((c[0] - s["c"][0]) * k, (c[1] - s["c"][1]) * k, t, out)
            s["c"] = c
            return out
        if self.state == "pinch":
            self._pinch_move(c, spread, ang, t, out)
        return out

    def _home_end(self, t: float, out: list) -> None:
        """The fingers lifted after a swipe up on the bottom frame: Home, or the App Switcher if they
        rested first (still touching, slowed right down for HOME_SWIPE_PAUSE)."""
        assert self.ctx is not None
        samples, self.home_samples = self.home_samples, []
        if self.home_travel < self.ctx.scr.h * self.HOME_DISTANCE or not samples:
            return
        samples.append((t, samples[-1][1]))
        self.held = held_before_lift(samples, self.HOLD_REF_MM, speed=self.HOLD_SPEED_MM, window=self.HOLD_WINDOW)
        out.append(("app_switcher",) if self.held >= HOME_SWIPE_PAUSE else ("home",))

    def _start_pinch(self, c: tuple[float, float], spread: float, ang: float, t: float, out: list) -> None:
        ctx = self.ctx
        assert ctx is not None and ctx.pointer is not None and self.start is not None
        short = min(ctx.scr.w, ctx.scr.h)
        d0 = min(max(self.start["spread"] * ctx.gain, short * 0.18), short * 0.5)
        half = d0 / 2 + 2
        cx = min(max(ctx.pointer[0], half), ctx.scr.w - 1 - half)
        cy = min(max(ctx.pointer[1], half), ctx.scr.h - 1 - half)
        self.pinch = {"c0": self.start["c"], "s0": self.start["spread"], "d0": d0, "center": (cx, cy)}
        self.state = "pinch"
        for i, (x, y) in enumerate(self._pinch_points(c, spread, ang)):
            out.append(("touch", f"pinch{i}", "down", x, y, t))

    def _pinch_points(self, c: tuple[float, float], spread: float, ang: float) -> list[tuple[float, float]]:
        p, ctx = self.pinch, self.ctx
        assert p is not None and ctx is not None
        short = min(ctx.scr.w, ctx.scr.h)
        d = min(max(p["d0"] * spread / max(p["s0"], 1.0), 12.0), short * 0.95)
        cx = p["center"][0] + (c[0] - p["c0"][0]) * ctx.gain
        cy = p["center"][1] + (c[1] - p["c0"][1]) * ctx.gain
        hx, hy = math.cos(ang) * d / 2, math.sin(ang) * d / 2
        pts = [(cx - hx, cy - hy), (cx + hx, cy + hy)]
        return [(min(max(x, 0.0), ctx.scr.w - 1), min(max(y, 0.0), ctx.scr.h - 1)) for x, y in pts]

    def _pinch_move(self, c: tuple[float, float], spread: float, ang: float, t: float, out: list) -> None:
        for i, (x, y) in enumerate(self._pinch_points(c, spread, ang)):
            out.append(("touch", f"pinch{i}", "move", x, y, t))

    def _end(self, t: float, out: list, lifted: bool = True) -> None:
        if self.state == "home":
            if lifted:  # not when a third finger lands (Windows' own gestures)
                self._home_end(t, out)
            self.home_samples = []
        elif self.state == "scroll" and self.stroke is not None:
            self.stroke.lift(t, out)
        elif self.state == "pinch":
            out.append(("touch", "pinch0", "up", None, 0.0, t))
            out.append(("touch", "pinch1", "up", None, 0.0, t))
        self.stroke, self.pinch = None, None


# -- mouse wheel ---------------------------------------------------------------------------------------
class WheelScroll:
    """Mouse-wheel notches -> smooth scrolling: each notch glides the content a fixed distance
    (ease-out over ANIM), notches in a row keep one finger down, and the finger rests before it
    lifts, so nothing flings. Shift + wheel scrolls sideways.

    Out of room, the finger grips again at the far side and goes on with the rest of the way, measured
    from where it is now. Until 2026-12-20 the target stayed where the old grip had put it, off the
    screen: every further notch then gripped again (~0.13 s each), and each lift first dragged the
    finger to that point. 20 notches in a second ran on for over 2 s and scrolled 5 screens, not 2."""

    NOTCH = 0.10  # of the screen height per notch at "Scroll speed" 1.0x
    ANIM = 0.15  # s per notch glide
    LIFT_AFTER = 0.2  # rest this long after the glide ends, then lift
    REGRIP_PT = 150.0  # grip again this far in: an app's bars at the top and bottom don't scroll the list behind them
    # (iPhone's Settings, 2026-12-20: grips 28-90 pt from the edge were ignored, 130 pt worked)
    MAX_GRIPS = 12  # at most this many grips planned ahead at once
    MAX_BEHIND = 0.7  # this far behind (a free-spinning wheel, 100 notches a second), more notches add nothing

    def __init__(self) -> None:
        self.stroke: Optional[Stroke] = None
        self.target = (0.0, 0.0)  # where the finger is headed (picture px)
        self.glide: Optional[tuple[float, tuple[float, float], tuple[float, float]]] = None
        self.end_t = 0.0

    @property
    def active(self) -> bool:
        return self.stroke is not None

    def feed(self, t: float, pointer: tuple[float, float], nx: float, ny: float, scr: Screen, speed: float = 1.0) -> list[Event]:
        """nx, ny: notches (SDL's sign: y > 0 = wheel away from you = page up; x > 0 = right)."""
        out: list[Event] = []
        step = scr.h * self.NOTCH * speed
        dx, dy = -nx * step, ny * step  # page up -> content moves down -> finger moves down
        if not dx and not dy:
            return out
        if self.stroke is None:
            lock = (1.0, 0.0) if dx and not dy else (0.0, 1.0) if dy and not dx else (1.0, 1.0)
            self.stroke = Stroke("wheel", scr, pointer, lock, (dx or 1.0, dy or 1.0), t, out,
                                 regrip_pt=self.REGRIP_PT)
            self.target = self.stroke.pos
            self.glide = None
        elif self.end_t - t > self.MAX_BEHIND:
            return out
        t0 = max(t, self.stroke.ready_t)  # glide once engaged
        cur = self._pos_at(t0)
        if self.stroke.rest_until <= t0:
            self.stroke.pos = cur  # the rest of the old glide is replaced (the pump drops later samples)
            self.target = cur if self.glide is None else self.target
        self.target = (self.target[0] + dx * self.stroke.lock[0], self.target[1] + dy * self.stroke.lock[1])
        self.glide = (t0, cur, self.target)
        self._emit(t0, out)
        return out

    def _pos_at(self, t: float) -> tuple[float, float]:
        if self.glide is None:
            return self.stroke.pos if self.stroke else (0.0, 0.0)
        t0, a, b = self.glide
        p = min(1.0, max(0.0, (t - t0) / self.ANIM))
        e = 1 - (1 - p) ** 3
        return a[0] + (b[0] - a[0]) * e, a[1] + (b[1] - a[1]) * e

    def _emit(self, t: float, out: list) -> None:
        """The glide as future samples, fed through the stroke (room checks, re-grips)."""
        assert self.stroke is not None and self.glide is not None
        s = self.stroke
        steps = max(1, int(self.ANIM / PUMP_DT))
        for _ in range(self.MAX_GRIPS):
            t0 = self.glide[0]
            prev = self._pos_at(t)
            for i in range(1, steps + 1):
                ti = t0 + self.ANIM * i / steps
                if ti <= t:
                    continue
                p = self._pos_at(ti)
                s.move(p[0] - prev[0], p[1] - prev[1], ti, out)
                if s.rest_until:
                    break  # out of room: that move wasn't made
                prev = p
            self.end_t = t0 + self.ANIM
            if not s.rest_until:
                return
            left = (self.target[0] - prev[0], self.target[1] - prev[1])
            s.move(0.0, 0.0, s.rest_until, out)  # rested: lift, and grip at the far side
            self.target = (s.pos[0] + left[0], s.pos[1] + left[1])
            self.glide = (s.ready_t, s.pos, self.target)
            self.end_t = t = s.ready_t
        self.target = s.pos  # further than anyone scrolls in one go: the rest is dropped
        self.glide = None

    def tick(self, t: float) -> list[Event]:
        out: list[Event] = []
        if self.stroke is not None and t >= self.end_t + self.LIFT_AFTER and t >= self.stroke.rest_until:
            self.stroke.lift(t, out)
            self.stroke, self.glide = None, None
        return out


# -- the bottom-edge Home swipe ------------------------------------------------------------------------------
HOME_SWIPE_EDGE = 0.05  # a lone finger starting in the bottom 5% of the screen ...
HOME_SWIPE_DISTANCE = 0.10  # ... and going up at least 10% of it is a Home swipe
HOME_REST, HOME_REST_MOVE = 0.5, 0.012  # s: a press that stayed within this share of the screen's height (~10 pt) for so
# long was a long press (an icon in the dock, say): what it drags afterwards is no Home swipe (0.9.2)
HOME_SWIPE_PAUSE = 0.3  # ... slowed down (a hold) this long before lifting: App Switcher; else Home
HOME_HOLD_SPEED = 0.12  # slower than this (screen heights per second, ~105 pt/s on an iPhone 17) is a hold
HOME_HOLD_WINDOW = 0.08  # speed measured over this much time (events come bunched, one per frame)
HOME_LIFT_GRACE = 0.10  # the hold may end this long before the lift (letting go can jerk a little) ...
HOME_LIFT_JERK = 0.02  # ... by this much of the screen at most (more is a flick, not a jerk)


def held_before_lift(samples: list[tuple[float, float]], h: float, speed: Optional[float] = None,
                     window: float = HOME_HOLD_WINDOW) -> float:
    """How long the finger was slow (a hold, like iOS's: below HOME_HOLD_SPEED, not "exactly still")
    in a stretch ending at the lift or at most HOME_LIFT_GRACE before it. ``samples``: (t, y), the
    last one the lift. A real hand drifts a few pixels while it holds, and a still pointer sends no
    events at all: both are slow here (until 2026-12-01 any 2 px move restarted the hold).
    ``speed`` / ``window``: another limit (units of ``samples`` per second) and smoothing time."""
    if len(samples) < 2:
        return 0.0
    thr = speed if speed is not None else HOME_HOLD_SPEED * max(1.0, h)
    ts = [s[0] for s in samples]
    ys = [s[1] for s in samples]
    speeds = [0.0] * len(samples)  # speeds[i]: over the segment ending at sample i, smoothed
    j = 0
    for i in range(1, len(samples)):
        while j < i - 1 and ts[j + 1] <= ts[i] - window:
            j += 1
        speeds[i] = abs(ys[i] - ys[j]) / max(ts[i] - ts[j], window)
    lift = ts[-1]
    i = len(samples) - 1
    while (i > 0 and speeds[i] >= thr and ts[i] > lift - HOME_LIFT_GRACE  # the release's own jerk
           and abs(ys[-1] - ys[i - 1]) <= HOME_LIFT_JERK * max(1.0, h)):
        i -= 1
    end = ts[i]
    while i > 0 and speeds[i] < thr:
        i -= 1
    return end - ts[i]


class HomeSwipe:
    """iOS doesn't act on injected swipes up from the bottom edge, so recognise them here: up at
    least HOME_SWIPE_DISTANCE from the bottom HOME_SWIPE_EDGE, lifted while moving = Home, held
    (slowed right down, see held_before_lift) for HOME_SWIPE_PAUSE before lifting = App Switcher. A press that
    rested first isn't one, unless ``after_rest`` (on the frame below the screen nothing else can be meant)."""

    MAX_SAMPLES = 4000

    def __init__(self, after_rest: bool = False) -> None:
        self.after_rest = after_rest
        self.s: Optional[list] = None  # [start y, h, start t]
        self.samples: list[tuple[float, float]] = []

    def down(self, y: float, h: float, t: float) -> None:
        self.s = [y, max(1.0, h), t] if y >= h * (1 - HOME_SWIPE_EDGE) else None
        self.samples = [(t, y)] if self.s is not None else []

    def cancel(self) -> None:
        self.s = None
        self.samples = []

    def move(self, y: float, t: float) -> None:
        if self.s is not None and len(self.samples) < self.MAX_SAMPLES:
            self.samples.append((t, y))

    def up(self, y: float, t: float) -> Optional[str]:
        s, self.s = self.s, None
        samples, self.samples = self.samples + [(t, y)], []
        if s is None or (s[0] - y) / s[1] < HOME_SWIPE_DISTANCE:
            return None
        # from the first move on, not from the press: a finger's is snapped to the screen's edge. A still pointer sends
        # no moves at all, so the first one may come late and far away already
        began = next((at for at, where in samples[2:] if abs(where - samples[1][1]) > HOME_REST_MOVE * s[1]), samples[1][0])
        if began - s[2] >= HOME_REST and not self.after_rest:
            return None
        self.held = held_before_lift(samples, s[1])
        if self.held >= HOME_SWIPE_PAUSE:
            return "switcher"
        return "home" if t - s[2] <= 1.5 else None
