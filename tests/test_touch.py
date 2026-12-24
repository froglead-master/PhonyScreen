"""The input model (phonyscreen/touch.py): input traces in, touches out. No phone, no pictures.

Behaviour these tests pin down was measured on an iPhone 17 (iOS 27.2) with the closed-loop driver
(docs/GESTURES.md): iOS times touches by their arrival, ignores repeated identical positions, and
scrolls only after it has recognised a pan, a little after its ~10 pt slop.
"""

import math

import pytest

from phonyscreen import touch as tc

SCR = tc.Screen(254, 552, 1.583)  # the test driver's picture: 402 x 874 pt shown at 254 x 552 px


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


def make_pump(clock):
    return tc.TouchPump(None, lambda x, y: (x / (SCR.w - 1), y / (SCR.h - 1)), clock=clock)


def run_pump(pump, clock, until, events=(), dt=0.001):
    """Advance the clock in 1 ms steps, feeding (t, feed args) events on time and stepping the
    pump every PUMP_DT. Returns [(clock ms, report)]."""
    events = sorted(events, key=lambda e: e[0])
    out, i, nxt = [], 0, clock.t
    while clock.t < until:
        while i < len(events) and events[i][0] <= clock.t:
            pump.feed(*events[i][1])
            i += 1
        if clock.t >= nxt - 1e-9:
            rep = pump.step()
            if rep:
                out.append((round(clock.t * 1000), rep))
            nxt += tc.PUMP_DT
        clock.t += dt
    return out


def ys(reports, ident=2):
    return [(ms, c[2] / 65535 * (SCR.h - 1), c[3]) for ms, rep in reports for c in rep if c[0] == ident]


# -- the pump ---------------------------------------------------------------------------------------
def test_pump_plays_samples_late_and_in_time():
    clock = Clock()
    pump = make_pump(clock)
    ev = [(100.0, ("k", "down", 100, 400, 100.0))]
    ev += [(100.0 + i * 0.01, ("k", "move", 100, 400 - 5 * i, 100.0 + i * 0.01)) for i in range(1, 11)]
    ev += [(100.1, ("k", "up", 100, 350, 100.1))]
    rep = ys(run_pump(pump, clock, 100.3, ev))
    first = rep[0]
    assert first[2] and abs(first[1] - 400) < 0.5
    assert 100_000 + tc.PLAY_DELAY * 1000 - 1 <= first[0] <= 100_000 + tc.PLAY_DELAY * 1000 + 9
    lift = rep[-1]
    assert not lift[2] and abs(lift[1] - 350) < 0.5
    assert abs((lift[0] - first[0]) - 100) <= 9  # the drag lasts as long as it did
    assert not pump.fingers


def test_pump_spreads_out_a_bunch_after_a_stall():
    """Samples that arrive all at once (a stall) are played with their own spacing, so iOS sees
    the real speed, not a jump."""
    clock = Clock()
    pump = make_pump(clock)
    samples = [("k", "down", 100, 400, 100.0)] + [("k", "move", 100, 400 - 4 * i, 100.0 + 0.008 * i) for i in range(1, 13)]
    samples.append(("k", "up", 100, 352, 100.0 + 0.008 * 12))
    ev = [(100.1, s) for s in samples]  # everything arrives 100 ms late, in one go
    rep = ys(run_pump(pump, clock, 100.5, ev))
    steps = [b[1] - a[1] for a, b in zip(rep, rep[1:]) if a[2] and b[2]]
    assert max(abs(s) for s in steps) < 6  # ~4 px per 8 ms report, no jump
    assert len(rep) >= 10


def test_pump_tremor_only_while_resting():
    clock = Clock()
    pump = make_pump(clock)
    ev = [(100.0, ("k", "down", 100, 400, 100.0))]
    ev += [(100.0 + i * 0.008, ("k", "move", 100, 400 - 3 * i, 100.0 + i * 0.008)) for i in range(1, 11)]
    rep = ys(run_pump(pump, clock, 100.4, ev))
    moving = [r for r in rep if r[0] < 100_000 + 80 + tc.PLAY_DELAY * 1000]
    resting = [r for r in rep if r[0] > 100_000 + 80 + tc.PLAY_DELAY * 1000 + tc.STILL_AFTER * 1000 + 10]
    assert all(b[1] < a[1] for a, b in zip(moving[1:], moving[2:]))  # moving: plain positions
    jitter = {round(r[1], 2) for r in resting}
    assert len(jitter) == 2 and max(jitter) - min(jitter) < 0.5  # resting: a sub-pixel back and forth
    assert all(r[2] for r in rep)  # still touching


def test_pump_repeated_position_counts_as_resting():
    """Input that keeps repeating the same point (a touchpad held still) is a resting finger."""
    clock = Clock()
    pump = make_pump(clock)
    ev = [(100.0, ("k", "down", 100, 400, 100.0))] + [(100.0 + i * 0.008, ("k", "move", 100, 400, 100.0 + i * 0.008))
                                                    for i in range(1, 30)]
    rep = ys(run_pump(pump, clock, 100.3, ev))
    assert len({round(r[1], 2) for r in rep[6:]}) == 2


def test_pump_tap_keeps_its_length_and_fingers_get_identities():
    clock = Clock()
    pump = make_pump(clock)
    ev = [(100.0, ("a", "down", 50, 50, 100.0)), (100.0, ("b", "down", 150, 150, 100.0)),
          (100.12, ("a", "up", 50, 50, 100.12)), (100.2, ("b", "up", 150, 150, 100.2))]
    out = run_pump(pump, clock, 100.4, ev)
    a = ys(out, 2)
    b = ys(out, 3)
    assert a[0][2] and not a[-1][2] and b[0][2] and not b[-1][2]
    assert abs((a[-1][0] - a[0][0]) - 120) <= 9
    assert abs((b[-1][0] - b[0][0]) - 200) <= 9
    assert all(len(rep) <= 2 for _, rep in out)  # both fingers in the same reports


def test_number_0_is_the_last_one_a_finger_gets():
    """iOS dropped a Home Screen icon dragged by finger 0 half way to the top left corner (2026-12-24, on the iPhone)."""
    clock = Clock()
    pump = make_pump(clock)
    for i in range(6):  # (a sixth finger isn't sent: a report has five places)
        pump.feed(i, "down", 10 * i, 50, 100.0)
    clock.t += 0.05
    assert [c[0] for c in pump.step()] == [2, 3, 4, 1, 0]
    pump.feed(0, "up", 0, 50, clock.t)
    clock.t += 0.05
    assert (2, False) in [(c[0], c[3]) for c in pump.step()]  # lifted with the number it went down with
    pump.feed("next", "down", 90, 50, clock.t)
    clock.t += 0.05
    assert sorted(c[0] for c in pump.step()) == [0, 1, 2, 3, 4]  # ... which is free again


def test_only_the_fingers_number_changed_in_what_the_iphone_gets():
    """Taps, scrolls, pinches and long presses are the same reports as before, but for the numbers."""
    from pymobiledevice3.remote.core_device.hid_service import TouchscreenContact, build_multitouch_report

    def play(numbers, monkey):
        monkey.setattr(tc, "NUMBERS", numbers)
        clock = Clock()
        pump = make_pump(clock)
        ev = [(100.0, ("a", "down", 50, 50, 100.0)), (100.03, ("b", "down", 150, 150, 100.03)),
              *[(100.05 + i * 0.008, ("a", "move", 50 + i, 50 + 3 * i, 100.05 + i * 0.008)) for i in range(20)],
              (100.3, ("b", "up", 150, 150, 100.3)), (100.9, ("a", "up", 70, 110, 100.9))]
        return [(ms, build_multitouch_report([TouchscreenContact(*c) for c in rep], 1)) for ms, rep in run_pump(pump, clock, 101.0, ev)]

    with pytest.MonkeyPatch.context() as m:
        before = play((0, 1, 2, 3, 4), m)
    with pytest.MonkeyPatch.context() as m:
        now = play(tc.NUMBERS, m)
    assert len(before) == len(now) > 100
    for (ms0, old), (ms1, new) in zip(before, now):
        assert ms0 == ms1 and [i for i in range(58) if old[i] != new[i]] == [3 + 5 * k for k in range(old[1])]
        assert all(new[3 + 5 * k] - old[3 + 5 * k] == 2 for k in range(old[1]))  # 0 -> 2, 1 -> 3, touching bits as they were


# -- strokes (touchpad / wheel fingers) -------------------------------------------------------------------
def test_stroke_engages_before_the_real_motion():
    out = []
    s = tc.Stroke("k", SCR, (127, 400), (0.0, 1.0), (0.0, -1.0), 10.0, out)
    assert out[0][2:5] == ("down", 127, 400)
    engage = [e for e in out[1:] if e[5] <= 10.0 + s.ENGAGE_T + 1e-9]
    assert len(engage) == 3
    slop_px = tc.SLOP_PT / SCR.pt
    assert math.isclose(400 - engage[-1][4], slop_px * s.ENGAGE, rel_tol=0.01)  # up by 1.5 slops
    assert s.ready_t == pytest.approx(10.0 + s.ENGAGE_T + s.SETTLE_T)
    n = len(out)
    s.move(0, -20, 10.01, out)  # during the engage: held back
    assert len(out) == n
    s.move(0, -5, s.ready_t + 0.001, out)
    assert out[-1][4] == pytest.approx(400 - slop_px * s.ENGAGE - 25)  # then applied in full


def test_stroke_timeshift_keeps_a_short_flick_fast():
    """A touchpad flick shorter than the engage: its motion is played after the engage with its
    own spacing, and the lift follows it, so iOS still sees the speed."""
    out = []
    t = 10.0
    s = tc.Stroke("k", SCR, (127, 300), (0.0, 1.0), (0.0, -1.0), t, out, timeshift=True)
    n = len(out)
    for i in range(1, 4):
        s.move(0, -16, t + 0.008 * i, out)
    s.lift(t + 0.032, out)
    moves = out[n:]
    times = [e[5] for e in moves]
    assert times[0] >= s.ready_t - 1e-9
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert all(0.0065 <= g <= 0.0085 for g in gaps)  # ~8 ms apart (catching up at most 15 %)
    assert moves[-1][2] == "up" and moves[-2][4] - moves[-1][4] == 0  # lifts where the last move was


def test_stroke_starts_where_the_pointer_is():
    """2026-12-02: Control Center opened from the top right, then a two-finger swipe up with the
    pointer still there. The stroke used to start 60 % down the screen (room for a long scroll):
    on the volume slider, which the swipe then raised."""
    m = SCR.margin()
    for at in ((127, 400), (230, 60), (230, 30), (20, 520)):
        for first in ((0.0, -1.0), (0.0, 1.0)):
            out = []
            tc.Stroke("k", SCR, at, (0.0, 1.0), first, 0.0, out)
            x, y = out[0][3], out[0][4]
            assert abs(x - min(max(at[0], m), SCR.w - 1 - m)) < 1e-6
            assert abs(y - min(max(at[1], m), SCR.h - 1 - m)) <= SCR.margin() * 0.5 + 1  # under the pointer
    out = []
    tc.Stroke("k", SCR, (230, 40), (0.0, 1.0), (0.0, -1.0), 0.0, out)  # top right, swiping up
    assert out[0][4] < SCR.h * 0.1  # not down on the volume slider


def test_stroke_regrips_at_the_edge_without_a_fling():
    out = []
    s = tc.Stroke("k", SCR, (127, 500), (0.0, 1.0), (0.0, -1.0), 0.0, out)
    t = s.ready_t
    while s.grips == 1 and t < 3:
        t += 0.008
        s.move(0, -8, t, out)
    ups = [i for i, e in enumerate(out) if e[2] == "up"]
    assert ups, "never re-gripped"
    up = out[ups[0]]
    last_move = [e for e in out[:ups[0]] if e[2] == "move"][-1]
    assert up[5] - last_move[5] >= s.REGRIP_REST - 0.009  # rested before lifting: no momentum
    assert out[ups[0] + 1][2] == "down" and out[ups[0] + 1][4] > SCR.h * 0.5  # gripped again down low


def test_axis_lock():
    assert tc.axis_lock(1, 10) == (0.0, 1.0)
    assert tc.axis_lock(10, -2) == (1.0, 0.0)
    assert tc.axis_lock(5, 5) == (1.0, 1.0)


# -- touchpad -----------------------------------------------------------------------------------------------
def test_pad_frames_parallel_and_hybrid():
    f = tc.PadFrames()
    # parallel: every slot in each report, only the first `count` are this frame's
    assert f.report([[0, True, 1, 2], [1, True, 3, 4], [2, True, 9, 9]], 2) == [(0, 1.0, 2.0), (1, 3.0, 4.0)]
    assert f.report([[0, False, 1, 2], [1, True, 3, 4]], 2) == [(1, 3.0, 4.0)]
    # hybrid: one contact per report, count only in the first
    assert f.report([[0, True, 1, 2]], 2) is None
    assert f.report([[1, True, 3, 4]], 0) == [(0, 1.0, 2.0), (1, 3.0, 4.0)]
    assert f.report([[5, True, 0, 0]], 0) is None  # a stray continuation


def ctx(pointer=(127, 276), home_bar=False, gain=6.5):
    return lambda: tc.PadContext(SCR, pointer, home_bar, gain)


def feed_pad(g, frames, c=None, t0=50.0):
    out = []
    c = c or ctx()
    for ms, fr in frames:
        out += g.frame(t0 + ms / 1000, fr, c)
    return out


def two(y, x=60.0, gap=20.0, ya=None):
    return [(0, x - gap / 2, y if ya is None else ya), (1, x + gap / 2, y)]


def test_pad_resting_fingers_send_nothing():
    g = tc.PadGesture()
    frames = [(i * 8, two(40 + (0.3 if i % 2 else 0))) for i in range(30)] + [(240, [])]
    assert feed_pad(g, frames) == []
    assert g.state == "idle"


def test_pad_scroll_is_one_axis_locked_finger_lifting_at_the_end():
    g = tc.PadGesture()
    frames = [(i * 8, two(40 - 0.5 * i, x=60 + 0.08 * i)) for i in range(25)] + [(200, [])]
    out = feed_pad(g, frames)
    touches = [e for e in out if e[0] == "touch"]
    assert {e[1] for e in touches} == {"pad"}
    assert touches[0][2] == "down" and touches[-1][2] == "up"
    xs = [e[3] for e in touches if e[3] is not None]
    assert max(xs) - min(xs) < 0.5  # mostly vertical: no sideways drift (no accidental Back)
    assert touches[-1][4] < touches[0][4]  # fingers up -> content up (Windows' default "natural" direction)


def test_pad_reversed_scroll_direction():
    g = tc.PadGesture(natural=False)
    out = feed_pad(g, [(i * 8, two(40 - 0.5 * i)) for i in range(20)] + [(160, [])])
    touches = [e for e in out if e[0] == "touch"]
    assert touches[-1][4] > touches[0][4]


def test_pad_real_flick_lifts_fast():
    """A recorded two-finger flick (owner's touchpad, 2026-11-24: 25 mm up, ~390 mm/s at lift):
    the virtual finger is still moving fast when it lifts."""
    trace = [(0.0, 67.72, 56.18, 48.09, 63.23), (0.4, 67.67, 55.19, 47.83, 62.71), (7.6, 67.62, 53.83, 47.52, 61.87),
             (19.8, 67.51, 52.16, 47.2, 60.72), (26.7, 67.51, 50.12, 46.94, 59.16), (32.0, 67.51, 47.88, 46.68, 57.12),
             (39.1, 67.51, 45.37, 46.47, 54.72), (47.9, 67.57, 42.66, 46.26, 52.06), (55.5, 67.62, 39.79, 46.05, 49.13),
             (63.2, 67.67, 36.6, 46.0, 45.95), (71.6, 67.78, 33.16, 45.95, 42.55), (79.3, 67.72, 29.34, 46.05, 39.0)]
    g = tc.PadGesture()
    frames = [(ms, [(0, ax, ay), (1, bx, by)]) for ms, ax, ay, bx, by in trace] + [(87.0, [])]
    touches = [e for e in feed_pad(g, frames) if e[0] == "touch"]
    moves = [e for e in touches if e[2] == "move"]
    up = touches[-1]
    assert up[2] == "up"
    a, b = moves[-3], moves[-1]
    speed_px = abs(b[4] - a[4]) / (b[5] - a[5])
    assert speed_px / 6.5 > 250  # mm/s at the lift, as fast as the fingers (~390 mm/s, 15 % catch-up)
    assert up[5] - b[5] < 0.02  # lifted right after the last move: iOS keeps the speed


def test_pad_pinch_two_fingers():
    g = tc.PadGesture()
    frames = [(i * 8, two(40, gap=20 + 1.0 * i)) for i in range(15)] + [(120, [])]
    out = feed_pad(g, frames)
    keys = {e[1] for e in out if e[0] == "touch"}
    assert keys == {"pinch0", "pinch1"}
    first = {e[1]: e for e in out if e[2] == "down"}
    last = {e[1]: e for e in out if e[2] == "move"}
    d0 = abs(first["pinch1"][3] - first["pinch0"][3])
    d1 = abs(last["pinch1"][3] - last["pinch0"][3])
    assert d1 / d0 == pytest.approx(34 / 22, rel=0.1)  # spreads like the fingers did (from where the pinch began)
    assert [e[2] for e in out if e[0] == "touch"][-2:] == ["up", "up"]


def test_pad_home_on_bottom_frame_once():
    g = tc.PadGesture()
    frames = [(i * 8, two(60 - 1.0 * i)) for i in range(40)] + [(320, [])]
    out = feed_pad(g, frames, ctx(pointer=None, home_bar=True))
    assert out == [("home",)]


def test_pad_not_over_the_phone_or_three_fingers_does_nothing():
    g = tc.PadGesture()
    assert feed_pad(g, [(i * 8, two(40 - i)) for i in range(10)] + [(80, [])], ctx(pointer=None)) == []
    g = tc.PadGesture()
    three = [(i * 8, two(40 - i) + [(2, 80.0, 40.0 - i)]) for i in range(10)] + [(80, [])]
    assert feed_pad(g, three) == []


def test_pad_silence_counts_as_a_lift():
    g = tc.PadGesture()
    feed_pad(g, [(i * 8, two(40 - 0.6 * i)) for i in range(15)])
    assert g.active
    late = g.tick(50.0 + 0.12 + 0.2)
    assert late and late[-1][2] == "up" and not g.active


# -- mouse wheel -------------------------------------------------------------------------------------------
def test_wheel_notch_glides_its_distance_then_lifts():
    w = tc.WheelScroll()
    out = w.feed(10.0, (127, 400), 0, -1, SCR, 1.0)  # one notch down: content up, finger up
    moves = [e for e in out if e[2] == "move"]
    engage_end = 400 - tc.SLOP_PT / SCR.pt * tc.Stroke.ENGAGE
    assert moves[-1][4] == pytest.approx(engage_end - SCR.h * w.NOTCH, abs=0.01)
    glide = [e for e in moves if e[5] > w.stroke.ready_t]
    assert len(glide) >= 10 and glide[-1][5] - glide[0][5] <= w.ANIM + 0.01  # smooth, about ANIM long
    assert w.tick(10.1) == []
    up = w.tick(10.0 + 0.04 + w.ANIM + w.LIFT_AFTER + 0.01)
    assert up and up[0][2] == "up"  # after resting (the pump adds tremor): no fling
    assert not w.active


def test_wheel_notches_add_up():
    w = tc.WheelScroll()
    out = w.feed(10.0, (127, 400), 0, -1, SCR, 1.0)
    out += w.feed(10.1, (127, 400), 0, -1, SCR, 1.0)  # mid-glide
    out += w.feed(10.15, (127, 400), 0, -1, SCR, 1.0)
    moves = [e for e in out if e[2] == "move"]
    engage_end = 400 - tc.SLOP_PT / SCR.pt * tc.Stroke.ENGAGE
    # the last sample of each feed replaces later ones; the final target is three notches up
    assert moves[-1][4] == pytest.approx(engage_end - 3 * SCR.h * w.NOTCH, abs=0.5)


def spin(times, dy=-1, at=(127, 276), dx=0):
    """Notches at these seconds through WheelScroll and the pump, as the window does it. Returns (screens the content
    moves, seconds the finger still moves after the last notch, grips, most fingers waiting at once). What iOS
    swallows before it scrolls (the engage part of each grip) isn't counted."""
    w, clock = tc.WheelScroll(), Clock(0.0)
    pump = make_pump(clock)
    engage = tc.SLOP_PT / SCR.pt * tc.Stroke.ENGAGE
    axis, size = (1, SCR.w) if dx else (2, SCR.h)
    times, fingers, moved, last, grips, waiting = sorted(times), {}, 0.0, 0.0, 0, 0
    todo = list(times)
    while todo or w.active or pump.fingers:
        while todo and todo[0] <= clock.t:
            todo.pop(0)
            for e in w.feed(clock.t, at, dx, 0 if dx else dy, SCR):
                pump.feed(*e[1:])
        for e in w.tick(clock.t):
            pump.feed(*e[1:])
        waiting = max(waiting, len(pump.fingers))
        for c in pump.step():
            pos = c[axis] / 65535 * (size - 1)
            if c[0] not in fingers:
                fingers[c[0]] = [pos, pos]
                grips += 1
            if abs(pos - fingers[c[0]][1]) > 1.0:  # more than the resting tremor
                last = clock.t
            fingers[c[0]][1] = pos
            if not c[3]:
                a, b = fingers.pop(c[0])
                moved += math.copysign(max(0.0, abs(b - a) - engage), b - a)
        clock.t += tc.PUMP_DT
        assert clock.t < times[-1] + 30, "the wheel never came to rest"
    return moved / SCR.h, last - times[-1], grips, waiting


@pytest.mark.parametrize("notches, per_second, grips", [(1, 1, 1), (3, 3, 1), (8, 8, 2), (20, 20, 3), (40, 40, 6)])
@pytest.mark.parametrize("dy", [-1, 1])
def test_wheel_scrolls_its_distance_and_stops(notches, per_second, grips, dy):
    """2026-12-20, on the iPhone: 20 notches in a second ran on for over 2 s. Out of room, the wheel kept aiming from
    the old grip, off the screen: each further notch gripped again and dragged the finger across the screen."""
    moved, ran_on, gripped, waiting = spin([1 + k / per_second for k in range(notches)], dy)
    assert moved == pytest.approx(dy * notches * tc.WheelScroll.NOTCH, abs=0.02)
    assert ran_on < (0.5 if notches <= 20 else 0.8)
    assert gripped <= grips
    assert waiting < 5  # the pump has five fingers: a sixth grip would be lost


@pytest.mark.parametrize("dy", [-1, 1])
def test_wheel_grips_again_clear_of_the_apps_bars(dy):
    """On the iPhone, a finger put down 28-90 pt from the top or bottom edge didn't scroll Settings (its bars are
    there): after the first grip ran out, nothing moved. 130 pt did."""
    w, out = tc.WheelScroll(), []
    for k in range(20):
        out += w.feed(1 + k / 20, (127, 276), 0, dy, SCR)
    lands = [e[4] * SCR.pt for e in out if e[2] == "down"][1:]
    assert lands and all(130 <= y <= SCR.h * SCR.pt - 130 for y in lands)


def test_wheel_sideways_goes_its_distance_too():
    moved, ran_on, _, waiting = spin([1 + k / 10 for k in range(10)], dx=1)  # screens as high as the screen
    assert abs(moved) == pytest.approx(1.0, abs=0.02)
    assert ran_on < 0.7 and waiting < 5


def test_wheel_turned_back_at_once_comes_back():
    w, out = tc.WheelScroll(), []
    for k in range(30):
        out += w.feed(1 + k / 20, (127, 276), 0, -1 if k < 15 else 1, SCR)
    assert all(0 <= e[4] <= SCR.h for e in out)  # never off the screen
    assert w.end_t - (1 + 29 / 20) < 0.7


def test_free_spinning_wheel_never_falls_far_behind():
    moved, ran_on, _, waiting = spin([1 + k / 100 for k in range(300)])
    assert moved < -5  # it does scroll on
    assert ran_on < 1.5 and waiting <= 5
