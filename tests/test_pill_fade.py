"""The pill bar fades away and comes back (v0.7 R7, pillfade.py)."""

import os
import sys
import time

import numpy as np
import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import chrome, gpuanim, morphplan, panel, pillfade, viewer, winwindow  # noqa: E402
from tests.test_lab_smoke import H, W  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402


class Calls:
    def __init__(self, can_play=True):
        self.log = []
        self.can_play = can_play
        self.curves = []

    def shape(self, with_bar):
        self.log.append(("shape", with_bar))

    def play(self, fn, duration):
        self.curves.append((fn, duration))
        self.log.append(("play", round(float(fn(0.0)), 3), round(float(fn(duration)), 3)))
        return self.can_play

    def stop(self):
        self.log.append(("stop",))


def fader(can_play=True):
    c = Calls(can_play)
    return pillfade.Fader(c.shape, c.play, c.stop), c


def test_it_goes_two_seconds_after_the_pointer_left_and_comes_back_near_the_top():
    f, c = fader()
    f.tick(0.0, True, False, True)  # pointer near: stays
    f.tick(5.0, True, False, True)
    assert f.state == "shown" and c.log == []
    f.tick(6.0, True, False, False)  # left
    f.tick(6.0 + pillfade.HIDE_AFTER - 0.1, True, False, False)
    assert f.state == "shown"
    f.tick(6.0 + pillfade.HIDE_AFTER, True, False, False)
    # the overlay takes the pill first; a loop turn later (it is on screen by then: nothing waits for it) the window
    # lets go of it (clicks there go to what is behind)
    assert c.log == [("play", 1.0, 0.0)] and f.in_shape
    f.tick(6.0 + pillfade.HIDE_AFTER + pillfade.LET_GO + 0.001, True, False, False)
    assert c.log == [("play", 1.0, 0.0), ("shape", False)]
    assert f.state == "hiding" and not f.in_shape
    f.tick(9.0, True, False, False)
    assert f.state == "hidden" and c.log[-1] == ("stop",)
    c.log.clear()
    f.tick(20.0, True, False, True)  # the pointer comes near
    assert f.state == "showing" and c.log == [("play", 0.0, 1.0)]
    assert not f.in_shape  # not yet: it rejoins the shape almost there, under the overlay
    fn, duration = c.curves[-1]
    f.tick(20.0 + duration * 0.3, True, False, True)
    assert not f.in_shape or fn(duration * 0.3) >= pillfade.SHAPE_AT
    f.tick(20.0 + duration, True, False, True)
    assert f.in_shape and ("shape", True) in c.log and f.state == "showing"
    f.tick(20.0 + duration + 0.05, True, False, True)
    assert f.state == "shown" and c.log[-1] == ("stop",)


def test_held_or_off_it_never_goes():
    for enabled, hold in ((False, False), (True, True)):
        f, c = fader()
        for t in range(0, 30):
            f.tick(float(t), enabled, hold, False)
        assert f.state == "shown" and c.log == []


def test_a_press_keeps_it_but_never_brings_it_back():
    """Owner 2026-12-14: a click or a swipe at the bottom of the phone brought the faded pill back."""
    f, c = fader()
    for t in range(0, 10):
        f.tick(float(t), True, False, False, pressed=True)  # a long drag on the phone: it stays meanwhile
    assert f.state == "shown" and c.log == []
    f.tick(10.0, True, False, False)  # let go
    f.tick(10.0 + pillfade.HIDE_AFTER, True, False, False)
    f.tick(13.0, True, False, False)
    f.tick(14.0, True, False, False)
    assert f.state == "hidden"
    c.log.clear()
    for t in (15.0, 15.2, 15.4):
        f.tick(t, True, False, False, pressed=True)  # a click or a swipe at the bottom
    assert f.state == "hidden" and c.log == []
    f.tick(16.0, True, False, True, pressed=True)  # pressed near the top: back
    assert f.state == "showing"


def test_a_hold_during_the_fade_brings_it_back_from_where_it_was():
    f, c = fader()
    f.tick(0.0, True, False, False)
    f.tick(pillfade.HIDE_AFTER, True, False, False)
    _fn, duration = c.curves[-1]
    t = pillfade.HIDE_AFTER + duration / 2
    v = f.visibility(t)
    assert 0.0 < v < 1.0
    f.tick(t, True, True, False)  # "⋯" opened by its key, the phone locked...
    assert f.state == "showing"
    fn, back = c.curves[-1]
    assert abs(float(fn(0.0)) - v) < 1e-9 and abs(float(fn(back)) - 1.0) < 1e-9  # no jump
    assert back < pillfade.SHOW_SECONDS  # a shorter way back


def test_without_animations_it_simply_goes_and_comes():
    f, c = fader(can_play=False)
    f.tick(0.0, True, False, False)
    f.tick(pillfade.HIDE_AFTER, True, False, False)
    assert f.state == "hidden" and not f.in_shape and ("shape", False) in c.log
    f.tick(10.0, True, False, True)
    assert f.state == "shown" and f.in_shape


def test_finish_ends_a_motion_where_it_was_going():
    f, c = fader()
    f.tick(0.0, True, False, False)
    f.tick(pillfade.HIDE_AFTER, True, False, False)
    f.finish()  # to the tray mid-fade: no overlay left on screen
    assert f.state == "hidden" and c.log[-1] == ("stop",)
    f.tick(10.0, True, False, True)
    f.finish()
    assert f.state == "shown" and f.in_shape and c.log[-1] == ("stop",)


def test_curves_land_and_hide_never_overshoots():
    for v0, v1, d in ((1.0, 0.0, pillfade.HIDE_SECONDS), (0.0, 1.0, pillfade.SHOW_SECONDS), (0.4, 1.0, 0.2)):
        fn = pillfade.curve(v0, v1, d)
        t = np.linspace(0.0, d, 200)
        v = fn(t)
        assert abs(v[0] - v0) < 1e-9 and abs(v[-1] - v1) < 1e-9
        if v1 < v0:
            assert np.all(np.diff(v) <= 1e-12) and v.min() >= -1e-9  # settles, never back
    s, dy, a = pillfade.pose(np.array([0.0, 1.0, 1.01]), 1.5)
    assert s[0] == pytest.approx(pillfade.SHRINK) and s[1] == pytest.approx(1.0)
    assert dy[0] == pytest.approx(-pillfade.DRIFT * 1.5) and dy[1] == 0 and dy[2] == 0  # up as it goes
    assert a[0] == 0 and a[1] == 1 and a[2] == 1  # (the spring's overshoot is in its size only)


def test_pill_scene_motion_fits_the_curve():
    """What the compositor plays (cubic segments) is the curve: the scale and the opacity at a few times."""
    fn = pillfade.curve(0.0, 1.0, pillfade.SHOW_SECONDS)
    d = pillfade.SHOW_SECONDS
    alpha = lambda t: pillfade.pose(fn(t), 1.0)[2]  # noqa: E731
    coeffs, end = gpuanim.fit(alpha, d, gpuanim._segments(d))
    for t in (0.0, 0.05, 0.1, 0.2, 0.3):
        assert abs(float(gpuanim.evaluate(coeffs, end, d, t)) - float(alpha(t))) < 0.01
    w, h = 300, 32
    m = morphplan.affine(w, h, 500.0, 40.0, np.array([0.92, 1.0]), np.array([0.92, 1.0]), 0.0)
    x, y = morphplan.apply(m, w / 2, h / 2)
    assert np.allclose(x, 500.0) and np.allclose(y, 40.0)  # scaled about its middle


def test_zones():
    bz = viewer.bezel_width(W, H)
    lay = chrome.compute((W, H), bz, 1.0)
    zone = pillfade.near_zone(lay)
    assert zone.contains(lay.bar) and zone.top < 0  # from above the window too
    assert zone.collidepoint(lay.screen.centerx, lay.screen.top + 20)  # the top of the phone
    assert not zone.collidepoint(lay.screen.center)
    assert pillfade.top_frame(lay, (lay.screen.centerx, lay.frame.top + 1))
    assert not pillfade.top_frame(lay, (lay.screen.centerx, lay.screen.top + 1))  # the screen's own top: the phone's
    assert not pillfade.top_frame(lay, lay.bar.center)
    mini = chrome.compute((W // 2, H // 2), bz, 1.0, mini=True)
    assert pillfade.near_zone(mini).contains(mini.bar)
    # the window's shape without the pill: just the phone
    assert len(chrome.shape_rects(lay)) == 1 and chrome.shape_rects(lay, bar=False) == []  # (the phone: phoneshape.py)


def test_setting_on_the_general_page():
    rows = {r.key: r for r in panel.page_rows("General", {})}
    keys = list(rows)
    assert keys.index("hide_bar") == keys.index("on_top") + 1
    assert [k for k, _l, _e in rows["hide_bar"].options] == list(viewer.HIDE_BAR) == ["off", "mini", "always"]
    assert viewer.DEFAULT_SETTINGS["hide_bar"] == "mini"  # in mini mode by default (v0.7.3, review 2 N5)


def test_where_the_bar_hides():
    for setting, full, mini in (("off", False, False), ("mini", False, True), ("always", True, True)):
        assert viewer.bar_hides({"hide_bar": setting}, False) is full
        assert viewer.bar_hides({"hide_bar": setting}, True) is mini


@pytest.mark.parametrize("old, new", [
    ({}, "mini"),
    ({"pill_autohide": True}, "always"),
    ({"pill_autohide": False}, "mini"),  # off (the old default) becomes the new default
    ({"hide_bar": "off", "pill_autohide": True}, "off"),  # the new setting wins
    ({"hide_bar": "nonsense"}, "mini"),
])
def test_old_switch_carried_over(old, new):
    s = viewer.load_settings(old)
    assert s["hide_bar"] == new and "pill_autohide" not in s


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("mini, fades", [(True, True), (False, False)])
def test_by_default_it_fades_only_in_mini_mode(monkeypatch, tmp_path, mini, fades):
    monkeypatch.setattr(pillfade, "HIDE_AFTER", 0.3)
    shapes = []
    monkeypatch.setattr(viewer, "apply_window_shape", lambda lay, bar=True: shapes.append(bar))
    monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: True)
    monkeypatch.setattr(winwindow, "pointer_client", lambda hwnd, also=(): None)  # the pointer is elsewhere

    saved: list = []
    run_window(monkeypatch, tmp_path, lambda mirror: time.sleep(1.2), saved, cfg={"mini": mini})
    assert (False in shapes) is fades
    # the first fade in mini mode says how to get the bar back, once (v0.7.3)
    assert ({"bar_note_shown": True} in saved) is fades


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_bar_note_shows_once(monkeypatch, tmp_path):
    monkeypatch.setattr(pillfade, "HIDE_AFTER", 0.3)
    monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: True)
    monkeypatch.setattr(winwindow, "pointer_client", lambda hwnd, also=(): None)
    saved: list = []
    run_window(monkeypatch, tmp_path, lambda mirror: time.sleep(1.2), saved, cfg={"mini": True, "bar_note_shown": True})
    assert not any("bar_note_shown" in kw for kw in saved)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_window_loop_hides_it_and_brings_it_back(monkeypatch, tmp_path):
    """The real window loop: pointer away -> the pill leaves the window's shape; near the top -> back; a
    touchscreen tap on the frame above the screen brings it back too. (Tests have no GPU path: at once.)"""
    monkeypatch.setattr(pillfade, "HIDE_AFTER", 0.3)
    shapes = []
    monkeypatch.setattr(viewer, "apply_window_shape", lambda lay, bar=True: shapes.append(bar))
    monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: True)
    pointer = {"at": None}
    monkeypatch.setattr(winwindow, "pointer_client", lambda hwnd, also=(): pointer["at"])
    got = {}

    def script(mirror):
        size = pygame.display.get_surface().get_size()
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        pointer["at"] = (lay.screen.centerx, lay.screen.centery, True)  # over the middle of the phone
        time.sleep(1.0)
        got["away"] = list(shapes)
        pointer["at"] = (lay.bar.centerx, lay.bar.centery, True)  # where the pill was
        time.sleep(0.4)
        got["near"] = list(shapes)
        pointer["at"] = (lay.bar.centerx, lay.bar.centery, False)  # another window covers ours there
        time.sleep(1.0)
        got["covered"] = list(shapes)
        pointer["at"] = None
        x, y = lay.screen.centerx / size[0], (lay.frame.top + bz // 2) / size[1]  # the frame above the screen
        for t in (pygame.FINGERDOWN, pygame.FINGERUP):
            pygame.event.post(pygame.event.Event(t, touch_id=1, finger_id=7, x=x, y=y, dx=0, dy=0, pressure=1.0))
            time.sleep(0.05)
        for _ in range(40):  # (on a busy PC a fixed 0.1 s was too short once; it goes again HIDE_AFTER later)
            if shapes[-1] is True:
                break
            time.sleep(0.05)
        got["tap"] = list(shapes)

        pointer["at"] = (lay.screen.centerx, lay.screen.bottom - 30, True)  # the bottom of the phone
        for _ in range(60):  # until it has faded again (the loop looks every 250 ms while it shows)
            if shapes and shapes[-1] is False:
                break
            time.sleep(0.05)
        before = len(shapes)
        got["faded"] = shapes[-1]
        x, y = lay.screen.centerx, lay.screen.bottom - 30
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(x, y), button=1, touch=False))
        time.sleep(0.15)
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=(x, y), button=1, touch=False))
        time.sleep(0.2)
        got["click"] = shapes[before:]

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"hide_bar": "always"}})
    assert got["away"][-1] is False and True not in got["away"][got["away"].index(False):]
    assert got["faded"] is False and got["click"] == []  # a click at the bottom of the phone doesn't bring it back (owner 2026-12-14)
    assert got["near"][-1] is True
    assert got["covered"][-1] is False  # a pointer over another window doesn't count
    assert got["tap"][-1] is True
