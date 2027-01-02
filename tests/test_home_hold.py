"""Swipe up from the bottom edge: lifted while moving = Home, held first = App Switcher.

A real hand never holds perfectly still: the pointer drifts a few pixels while the hold lasts,
the touchscreen jitters, and events arrive bunched (one window-loop pass per frame). Until
2026-12-01 any 2 px move restarted the 0.3 s hold, so the owner's holds went Home. The hold is
now a slow stretch (below HOME_HOLD_SPEED), as iOS judges it."""

import math
import random

import pytest

from phonyscreen import touch as tc
from phonyscreen import viewer

H = 1104.0  # picture height (px), iPhone 17 at the owner's window size
HZ = 125.0


def gesture(rise=0.30, hold=0.0, drift_px=0.0, jitter_px=0.0, rate=HZ, bunch=1, release_jerk=0.0,
            still_gap=False, seed=1, dist=0.30):
    """Samples (t, y) of a swipe up from the bottom edge: rise over ``rise`` s by ``dist`` of the
    screen, then hold ``hold`` s, drifting ``drift_px`` in total and jittering by ``jitter_px``.
    ``bunch``: events delivered in groups with one timestamp (the window loop). ``still_gap``: a
    pointer held perfectly still sends no events at all during the hold."""
    rnd = random.Random(seed)
    y0 = H - 2
    out = []
    n = max(2, int(rise * rate))
    for i in range(n + 1):
        f = i / n
        ease = 0.5 - 0.5 * math.cos(math.pi * f)  # speeds up, then slows into the hold
        out.append((i / rate, y0 - dist * H * ease))
    t_top, y_top = out[-1]
    if hold:
        m = int(hold * rate)
        for i in range(1, m + 1):
            if still_gap and i < m:
                continue
            f = i / m
            y = y_top - drift_px * f + rnd.uniform(-jitter_px, jitter_px)
            out.append((t_top + i / rate, y))
    t_end, y_end = out[-1]
    if release_jerk:
        out.append((t_end + 0.016, y_end - release_jerk))
    if bunch > 1:  # each group gets the time of its last event
        grouped = []
        for k in range(0, len(out), bunch):
            grp = out[k:k + bunch]
            grouped += [(grp[-1][0], y) for _, y in grp]
        out = grouped
    return out


def play(samples):
    s = tc.HomeSwipe()
    t0, y0 = samples[0]
    s.down(y0, H, t0)
    for t, y in samples[1:-1]:
        s.move(y, t)
    t, y = samples[-1]
    return s.up(y, t)


@pytest.mark.parametrize("drift", [0.0, 3.0, 6.0, 12.0])
@pytest.mark.parametrize("jitter", [0.0, 1.0, 2.5])
def test_hold_with_drift_and_jitter_opens_the_app_switcher(drift, jitter):
    assert play(gesture(hold=0.5, drift_px=drift, jitter_px=jitter)) == "switcher"


def test_hold_with_bunched_events():
    assert play(gesture(hold=0.5, drift_px=5, jitter_px=1.5, rate=240, bunch=4)) == "switcher"


def test_still_pointer_sends_nothing_during_the_hold():
    assert play(gesture(hold=0.5, still_gap=True)) == "switcher"


def test_letting_go_can_jerk():
    assert play(gesture(hold=0.5, drift_px=4, jitter_px=1, release_jerk=6)) == "switcher"


def test_short_hold_is_not_enough():
    assert play(gesture(hold=0.15, drift_px=2, jitter_px=1)) == "home"


@pytest.mark.parametrize("rise", [0.12, 0.2, 0.35])
def test_quick_swipe_goes_home(rise):
    assert play(gesture(rise=rise)) == "home"


def test_slowing_drag_without_a_hold_goes_home():
    """A swipe that eases out at the top (the ease-in-out rise) but lifts without pausing."""
    assert play(gesture(rise=0.4, hold=0.05, drift_px=2)) == "home"


def test_hold_at_the_start_then_a_flick_goes_home():
    samples = [(0.0, H - 2), (0.2, H - 3), (0.4, H - 2), (0.5, H - 3)]  # pressed and waiting
    samples += [(0.5 + i / HZ, H - 3 - 40 * i) for i in range(1, 10)]  # then a quick flick up, lifted moving
    assert play(samples) == "home"


def test_drag_that_keeps_moving_slowly_is_a_hold():
    """Like iOS: moving up very slowly (here ~0.08 screen heights/s) for long enough counts as a hold."""
    samples = gesture(rise=0.3)
    t, y = samples[-1]
    samples += [(t + i / HZ, y - 0.08 * H * i / HZ) for i in range(1, 60)]
    assert play(samples) == "switcher"


def test_not_from_the_bottom_or_too_short():
    s = tc.HomeSwipe()
    s.down(H * 0.5, H, 0.0)  # starts mid-screen
    assert s.up(H * 0.1, 0.5) is None
    assert play(gesture(dist=0.05, hold=0.5)) is None  # not far enough up


def test_held_before_lift_values():
    assert tc.held_before_lift([(0.0, 1000.0)], H) == 0.0
    still = [(0.0, 1000.0), (0.5, 1000.0)]  # no events in between: still for 0.5 s
    assert tc.held_before_lift(still, H) == pytest.approx(0.5)


# -- a press that rests first (0.9.2) ---------------------------------------------------------------------------------------
def rested(rest, *, after_rest=False, hold=0.0, jitter=0.0, snapped=0.0):
    """A press in the dock that rests, goes up a third of the screen in 0.25 s, maybe slows down, and lets go."""
    h, t = 1000.0, 5.0
    s = tc.HomeSwipe(after_rest)
    y = 970.0
    s.down(y + snapped, h, t)
    for k in range(int(rest * 60) if jitter or snapped else 0):  # a finger trembles; a still pointer says nothing
        s.move(y + jitter * (-1) ** k, t + k / 60)
    t += rest
    for k in range(1, 16):
        s.move(y - 330 * k / 15, t + 0.25 * k / 15)
    t += 0.25 + hold
    return s.up(y - 330, t)


@pytest.mark.parametrize("how", [{}, {"jitter": 3.0}, {"jitter": 3.0, "snapped": 29.0}])
def test_a_press_that_rests_first_is_no_home_swipe(how):
    """An icon in the dock, held and then dragged up: until 0.9.2 it also went Home or opened the App Switcher."""
    for rest in (0.55, 0.8, 1.2, 3.0):
        assert rested(rest, **how) is None and rested(rest, hold=0.6, **how) is None, rest
    for rest in (0.0, 0.1, 0.3):  # a real swipe may hesitate
        assert rested(rest, **how) == "home" and rested(rest, hold=0.6, **how) == "switcher", rest


def test_on_the_frame_below_the_screen_a_rest_changes_nothing():
    assert rested(0.8, after_rest=True) == "home" and rested(0.8, after_rest=True, hold=0.6) == "switcher"
    s = viewer.SystemSwipe()
    s.start("mouse", 999, 1000, 0.0)
    assert s.active["mouse"].after_rest
