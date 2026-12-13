"""Drags from the frame below the screen are system gestures: no touches reach the phone (iOS took
the injected drag as one inside the app and scrolled a scrollable page a little), just Home or,
after a hold, the App Switcher. Same for the two-finger touchpad swipe on the bottom frame, decided
when the fingers lift from the raw contacts. Inputs here drift and jitter like a real hand."""

import math
import os
import random
import threading
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import inputs
from phonyscreen import config, touch as tc, viewer  # noqa: E402
from tests.test_lab_smoke import FakeMirror, H, W  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402


# -- two fingers on the touchpad, raw contacts ------------------------------------------------------
def pad_ctx():
    return tc.PadContext(tc.Screen(W, H, 0.96), None, home_bar=True, gain=9.0)


def pad_swipe(hold=0.0, rise=0.25, up_mm=14.0, drift_mm=0.6, jitter_mm=0.15, seed=3, rate=125.0):
    """Frames (t, [(id, x, y), (id, x, y)]) of two fingers swiping up from the bottom of the touchpad,
    then resting ``hold`` s (drifting and jittering), then lifting."""
    rnd = random.Random(seed)
    frames = []
    n = int(rise * rate)
    for i in range(n + 1):
        f = 0.5 - 0.5 * math.cos(math.pi * i / n)
        y = 70.0 - up_mm * f
        frames.append((i / rate, [(0, 50.0 + rnd.uniform(-.1, .1), y), (1, 70.0, y + rnd.uniform(-.1, .1))]))
    t0, y0 = frames[-1][0], 70.0 - up_mm
    m = int(hold * rate)
    for i in range(1, m + 1):
        y = y0 - drift_mm * i / m
        frames.append((t0 + i / rate, [(0, 50.0 + rnd.uniform(-jitter_mm, jitter_mm), y + rnd.uniform(-jitter_mm, jitter_mm)),
                                       (1, 70.0 + rnd.uniform(-jitter_mm, jitter_mm), y + rnd.uniform(-jitter_mm, jitter_mm))]))
    return frames


def play_pad(frames, lift="report"):
    g = tc.PadGesture()
    out = []
    for t, fr in frames:
        out += g.frame(t, fr, pad_ctx)
    t_end = frames[-1][0]
    if lift == "report":
        out += g.frame(t_end + 0.008, [], pad_ctx)  # the touchpad reports the lift
    elif lift == "one_first":
        out += g.frame(t_end + 0.008, [frames[-1][1][0]], pad_ctx)  # one finger lifts first
        out += g.frame(t_end + 0.016, [], pad_ctx)
    else:
        out += g.tick(t_end + 0.2)  # it just stops reporting
    return out


@pytest.mark.parametrize("lift", ["report", "one_first", "silence"])
def test_two_finger_quick_swipe_goes_home_at_lift_without_touches(lift):
    out = play_pad(pad_swipe(), lift)
    assert out == [("home",)]


@pytest.mark.parametrize("drift,jitter", [(0.0, 0.0), (0.6, 0.15), (1.5, 0.3)])
def test_two_finger_rest_opens_the_app_switcher(drift, jitter):
    out = play_pad(pad_swipe(hold=0.5, drift_mm=drift, jitter_mm=jitter))
    assert out == [("app_switcher",)]


def test_two_finger_short_rest_is_still_home():
    assert play_pad(pad_swipe(hold=0.12)) == [("home",)]


def test_two_finger_swipe_too_short_does_nothing():
    assert play_pad(pad_swipe(up_mm=1.6, hold=0.5)) == []


def test_two_finger_home_waits_for_the_lift():
    """Nothing is pressed while the fingers are still down (they may be about to rest)."""
    g = tc.PadGesture()
    out = []
    for t, fr in pad_swipe(hold=0.2):
        out += g.frame(t, fr, pad_ctx)
    assert out == []


def test_third_finger_is_windows_gesture_not_home():
    frames = pad_swipe()
    g = tc.PadGesture()
    out = []
    for t, fr in frames:
        out += g.frame(t, fr, pad_ctx)
    out += g.frame(frames[-1][0] + 0.008, frames[-1][1] + [(2, 30.0, 60.0)], pad_ctx)
    out += g.frame(frames[-1][0] + 0.1, [], pad_ctx)
    assert out == []


# -- the window: pointer and touchscreen drags ------------------------------------------------------
def hand_path(x0, y0, rise_px, hold, rate=60, seed=5):
    """Window points of a real-feeling drag up: ease in/out over 0.3 s, then a hold drifting ~5 px."""
    rnd = random.Random(seed)
    pts = []
    n = int(0.3 * rate)
    for i in range(n + 1):
        f = 0.5 - 0.5 * math.cos(math.pi * i / n)
        pts.append((i / rate, x0 + rnd.uniform(-1, 1), y0 - rise_px * f))
    t, x, y = pts[-1]
    m = int(hold * rate)
    for i in range(1, m + 1):
        pts.append((t + i / rate, x + rnd.uniform(-1.5, 1.5), y - 5 * i / m + rnd.uniform(-1.5, 1.5)))
    return pts


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")
    mirror = FakeMirror()

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        box["mirror"] = mirror
        ready.set()
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    mouse = {"pos": (0, 0)}
    monkeypatch.setattr(pygame.mouse, "get_pos", lambda: mouse["pos"])
    y0 = inputs.phone_origin_y()
    bz = viewer.bezel_width(W, H)
    marks: dict = {}

    def post(type_, **kw):
        pygame.event.post(pygame.event.Event(type_, **kw))

    def pointer(pts):
        t0 = time.perf_counter()
        post(pygame.MOUSEBUTTONDOWN, pos=(int(pts[0][1]), int(pts[0][2])), button=1, touch=False)
        last = pts[0]
        for t, x, y in pts[1:]:
            time.sleep(max(0.0, t0 + t - time.perf_counter()))
            post(pygame.MOUSEMOTION, pos=(int(x), int(y)), rel=(int(x - last[1]), int(y - last[2])), buttons=(1, 0, 0),
                 touch=False)
            last = (t, x, y)
        post(pygame.MOUSEBUTTONUP, pos=(int(last[1]), int(last[2])), button=1, touch=False)

    def finger(pts, fid=4):
        t0 = time.perf_counter()
        size = pygame.display.get_surface().get_size()  # the whole window: phone and rail
        nx = lambda x: x / size[0]  # noqa: E731
        ny = lambda y: y / size[1]  # noqa: E731
        post(pygame.FINGERDOWN, touch_id=1, finger_id=fid, x=nx(pts[0][1]), y=ny(pts[0][2]), dx=0, dy=0, pressure=1.0)
        for t, x, y in pts[1:]:
            time.sleep(max(0.0, t0 + t - time.perf_counter()))
            post(pygame.FINGERMOTION, touch_id=1, finger_id=fid, x=nx(x), y=ny(y), dx=0, dy=0, pressure=1.0)
        post(pygame.FINGERUP, touch_id=1, finger_id=fid, x=nx(pts[-1][1]), y=ny(pts[-1][2]), dx=0, dy=0, pressure=0.0)

    def run(script):
        errors = []

        def body():
            try:
                for _ in range(500):
                    if mirror.display_map is not None:
                        break
                    time.sleep(0.02)
                time.sleep(0.2)
                script()
                time.sleep(0.4)
            except Exception as e:  # pragma: no cover
                errors.append(e)
            finally:
                wait_until(post_quit, what="pygame to take the QUIT")

        threading.Thread(target=body, daemon=True).start()
        with deadline():
            assert viewer.main([]) == 0
        assert not errors

    def mark(name):
        marks[name] = time.perf_counter()

    def between(a, b):
        return [e for t, e in mirror.posted if marks[a] <= t <= marks[b]]

    yield {"run": run, "pointer": pointer, "finger": finger, "mark": mark, "between": between,
           "bottom": (bz + W // 2, y0 + bz + H + bz // 2), "inside": (bz + W // 2, y0 + bz + H - 8),
           "left": (bz // 2, y0 + bz + H // 2), "bz": bz}
    pygame.quit()


def kinds(events):
    return [e[0] if e[0] != "button" else ("home" if e[1] == viewer.HOME_BUTTON else "button") for e in events]


def test_window_bottom_frame_drags_are_system_gestures(window):
    w = window
    bx, by = w["bottom"]

    def script():
        for name, fn, hold in (("p_hold", w["pointer"], 0.6), ("p_quick", w["pointer"], 0.0),
                               ("f_hold", w["finger"], 0.6), ("f_quick", w["finger"], 0.0)):
            w["mark"](name + "0")
            fn(hand_path(bx, by, H * 0.35, hold))
            time.sleep(0.25)
            w["mark"](name + "1")

    w["run"](script)
    assert kinds(w["between"]("p_hold0", "p_hold1")) == ["app_switcher"]
    assert kinds(w["between"]("p_quick0", "p_quick1")) == ["home"]
    assert kinds(w["between"]("f_hold0", "f_hold1")) == ["app_switcher"]
    assert kinds(w["between"]("f_quick0", "f_quick1")) == ["home"]


def test_window_drags_on_the_screen_and_side_frame_stay_touches(window):
    w = window
    ix, iy = w["inside"]
    lx, ly = w["left"]

    def script():
        w["mark"]("in0")
        w["pointer"](hand_path(ix, iy, H * 0.35, 0.6))  # starts on the screen, near its bottom
        time.sleep(0.25)
        w["mark"]("in1")
        w["mark"]("side0")
        w["pointer"]([(i / 60, lx + 12 * i, ly) for i in range(15)])  # from the left frame: Back swipe
        time.sleep(0.25)
        w["mark"]("side1")

    w["run"](script)
    inside = w["between"]("in0", "in1")
    assert [e for e in inside if e[0] == "touch"][0][2] == "down"  # an ordinary finger on the phone
    side = [e for e in w["between"]("side0", "side1") if e[0] == "touch"]
    assert side and side[0][2] == "down" and side[0][3] == 0  # starts at the left edge
