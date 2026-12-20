"""The two-finger touchpad Home zone, checked with the owner's real touchpad recordings
(tests/data/touchpad_owner_20261124.json, from their gesture lab session on 2026-11-24).

The zone is the frame below the screen plus the bottom 8 % of the screen (the frame alone, 12-20 px,
was too thin to hit with a touchpad pointer). In it a two-finger swipe up is a system gesture: no
touches, Home at the lift, or App Switcher after a rest. Elsewhere, and downward in the screen part
of the zone, two fingers scroll."""

import json
import pathlib

import pytest

from phonyscreen import touch as tc
from phonyscreen import inputs
from phonyscreen import viewer as v

DATA = json.loads((pathlib.Path(__file__).parent / "data" / "touchpad_owner_20261124.json").read_text())
TOUCHES = DATA["touches"]
DISP, BZ = (508, 1104), 18  # the owner's picture size and frame at the time
Y0 = inputs.phone_origin_y()


def window_pos(frac):
    return (int(BZ + frac[0] * DISP[0]), int(Y0 + BZ + frac[1] * DISP[1]))


def context_at(frac):
    """What the viewer's pad_context() builds with the pointer at this picture fraction."""
    pos = window_pos(frac)
    inside = BZ <= pos[0] < BZ + DISP[0] and Y0 + BZ <= pos[1] < Y0 + BZ + DISP[1]
    pointer = v.window_to_picture(pos, DISP, BZ) if inside else None
    return tc.PadContext(tc.Screen(DISP[0], DISP[1], 0.79), pointer, v.in_pad_home_zone(pos, DISP, BZ), 9.0)


def replay(reports, frac):
    """Feed recorded reports through the same path as PadBridge (PadFrames -> PadGesture, with ticks)."""
    g, pf, out = tc.PadGesture(), tc.PadFrames(), []
    ctx = context_at(frac)
    for t_ms, n, contacts in reports:
        t = t_ms / 1000
        out += g.tick(t)
        frame = pf.report(contacts, n)
        if frame is not None:
            out += g.frame(t, frame, lambda: ctx)
    out += g.tick(reports[-1][0] / 1000 + 1.0)
    return out


def summary(out):
    kinds = [e[0] for e in out]
    return {"touches": sum(1 for k in kinds if k == "touch"), "home": kinds.count("home"),
            "app_switcher": kinds.count("app_switcher")}


def test_zone_geometry():
    h = DISP[1]
    assert v.in_pad_home_zone(window_pos((0.5, 1.004)), DISP, BZ)  # the frame below the screen
    assert v.in_pad_home_zone(window_pos((0.5, 0.93)), DISP, BZ)  # bottom 8 % of the screen
    assert v.in_pad_home_zone(window_pos((0.02, 0.99)), DISP, BZ)
    assert not v.in_pad_home_zone(window_pos((0.5, 0.90)), DISP, BZ)  # above it: scrolls
    assert not v.in_pad_home_zone(window_pos((0.5, 0.5)), DISP, BZ)
    assert not v.in_pad_home_zone((BZ // 2, Y0 + BZ + h // 2), DISP, BZ)  # side frame
    assert inputs.PAD_HOME_ZONE == pytest.approx(0.08)


def test_real_swipe_from_the_frame_goes_home_without_touches():
    t = TOUCHES["up_from_frame"]
    assert summary(replay(t["reports"], t["pointer"])) == {"touches": 0, "home": 1, "app_switcher": 0}


def test_real_swipe_from_the_screens_bottom_now_counts():
    """The pointer was on the screen, 5 % above its bottom edge: the frame-only zone missed it."""
    t = TOUCHES["up_from_screen_bottom"]
    assert t["pointer"][1] < 1.0
    assert summary(replay(t["reports"], t["pointer"])) == {"touches": 0, "home": 1, "app_switcher": 0}


@pytest.mark.parametrize("name", ["up_mid_screen", "up_upper_screen"])
def test_real_swipes_higher_up_still_scroll(name):
    t = TOUCHES[name]
    s = summary(replay(t["reports"], t["pointer"]))
    assert s["home"] == 0 and s["app_switcher"] == 0 and s["touches"] > 5


def test_same_swipe_mid_screen_scrolls():
    t = TOUCHES["up_from_screen_bottom"]
    s = summary(replay(t["reports"], (0.5, 0.5)))
    assert s["home"] == 0 and s["touches"] > 5


def test_downward_swipe_in_the_zone_still_scrolls():
    t = TOUCHES["down_lower_screen"]
    for frac in (t["pointer"], (0.5, 0.95)):  # where it was, and in the screen part of the Home zone
        s = summary(replay(t["reports"], frac))
        assert s["home"] == 0 and s["app_switcher"] == 0 and s["touches"] > 5, frac


def resting_jitter(seconds=0.5):
    """Per-frame finger movements from the slowest half second in the owner's recordings (part of a
    slow scroll, ~2 mm of drift: more than a resting hand, so a strict stand-in for a rest)."""
    pf, frames = tc.PadFrames(), []
    for t_ms, n, contacts in TOUCHES["long_touch_with_slow_part"]["reports"]:
        fr = pf.report(contacts, n)
        if fr and len(fr) == 2:
            frames.append((t_ms, fr))
    span = int(seconds / 0.008)
    best, best_travel = 0, float("inf")
    for i in range(0, len(frames) - span):
        ys = [(f[1][0][2] + f[1][1][2]) / 2 for f in frames[i:i + span]]
        travel = max(ys) - min(ys)
        if travel < best_travel:
            best, best_travel = i, travel
    seg = frames[best:best + span]
    deltas = []
    for (t0, a), (t1, b) in zip(seg, seg[1:]):
        deltas.append((t1 - t0, [(b[k][1] - a[k][1], b[k][2] - a[k][2]) for k in range(2)]))
    return deltas, best_travel


def test_real_swipe_then_real_rest_opens_the_app_switcher():
    """The owner's swipe from the frame, then 0.5 s of their slowest real finger motion (fingers down)."""
    t = TOUCHES["up_from_frame"]
    reports = [r for r in t["reports"]]
    lift_at = next(i for i, r in enumerate(reports) if sum(1 for c in r[2][: max(r[1], 1)] if c[1]) < 2 and i > 2)
    head, tail = reports[:lift_at], reports[lift_at:]
    last_t, _, last_c = head[-1]
    pos = [[c[0], c[1], c[2], c[3]] for c in last_c]
    deltas, travel = resting_jitter(0.5)
    assert travel < 2.0  # mm: slow, but far from still
    rest = []
    tm = last_t
    for dt, d in deltas:
        tm += dt
        for k in range(2):
            pos[k][2] += d[k][0]
            pos[k][3] += d[k][1]
        rest.append([round(tm, 1), 2, [list(p) for p in pos]])
    shift = rest[-1][0] - last_t
    tail = [[r[0] + shift, r[1], r[2]] for r in tail]
    assert summary(replay(head + rest + tail, t["pointer"])) == {"touches": 0, "home": 0, "app_switcher": 1}


SCROLLS = {  # touches, grips, where the finger lands and lifts, how far it goes (px), for how long (s): 2026-12-20
    "up_from_screen_bottom": (26, 1, 552, 195.6, 356, 0.168),
    "up_from_frame": (21, 1, 552, 249.7, 302, 0.134),
    "up_mid_screen": (19, 1, 552, 245.9, 306, 0.121),
    "up_upper_screen": (24, 1, 552, 267.7, 284, 0.156),
    "down_lower_screen": (26, 1, 552, 792.1, 240, 0.170),
    "long_touch_with_slow_part": (297, 1, 552, 637.3, 631, 2.320),
}


@pytest.mark.parametrize("name", sorted(SCROLLS))
def test_two_finger_scrolling_stays_as_it_was(name):
    """The owner's own swipes with the pointer in the middle of the screen, recorded before the mouse wheel's fix
    (it shares the finger's grips with the touchpad): the same touches as then."""
    out = [e for e in replay(TOUCHES[name]["reports"], (0.5, 0.5)) if e[0] == "touch"]
    count, grips, lands, lifts, far, long = SCROLLS[name]
    assert len(out) == count and sum(e[2] == "down" for e in out) == grips
    assert out[0][4] == pytest.approx(lands, abs=0.2) and out[-1][4] == pytest.approx(lifts, abs=0.2)
    assert sum(abs(b[4] - a[4]) for a, b in zip(out, out[1:]) if b[2] == "move") == pytest.approx(far, abs=1)
    assert out[-1][5] - out[0][5] == pytest.approx(long, abs=0.002)
