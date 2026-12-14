"""Pause when idle (v0.7 R14, idlepause.py)."""

import os
import sys
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import chrome, idlepause, panel, viewer  # noqa: E402
from tests.test_lab_smoke import H, W  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402
from tests.windowloop import wait_until  # noqa: E402


def test_the_setting():
    assert viewer.DEFAULT_SETTINGS["idle_pause"] == idlepause.DEFAULT == "15"  # a long default: on
    assert viewer.DEFAULT_SETTINGS["lock_on_idle"] is False
    assert idlepause.seconds("15") == 900 and idlepause.seconds("off") == 0 and idlepause.seconds(None) == 0
    rows = {r.key: r for r in panel.page_rows("Privacy", {})}
    assert [k for k, _l, _e in rows["idle_pause"].options] == [k for k, _l in idlepause.CHOICES]
    assert "lock_on_idle" in rows
    # the lock goes with the pause: gone while it's off
    assert "lock_on_idle" not in {r.key for r in panel.page_rows("Privacy", {"idle_pause": "off"})}


def test_pauses_after_the_time_without_input():
    t = idlepause.IdleTimer(0.0)
    assert not t.tick(899.0, 900.0, keep=False)
    t.used(899.0)  # input: the time starts over
    assert not t.tick(1798.0, 900.0, keep=False)
    assert t.tick(1799.5, 900.0, keep=False) and t.paused
    assert not t.tick(5000.0, 900.0, keep=False)  # (once)
    assert t.resume(5001.0) and not t.paused and not t.resume(5002.0)
    assert not t.tick(5900.0, 900.0, keep=False)


def test_never_while_something_plays_or_when_off():
    t = idlepause.IdleTimer(0.0)
    assert not t.tick(1000.0, 900.0, keep=True)  # the phone's sound, a recording: the time starts over
    assert not t.tick(1899.0, 900.0, keep=False)
    assert not t.tick(10_000.0, 0.0, keep=False)  # off
    assert not t.tick(10_899.0, 900.0, keep=False)  # turned on again: counted from then


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_never_in_mini_mode(monkeypatch, tmp_path):
    """Mini mode is for glancing (review 2, N4): no input for longer than the time, no pause."""
    got = {"calls": []}

    def script(mirror):
        mirror.idle_paused = False
        mirror.set_idle_paused = lambda on: got["calls"].append(on)
        mirror.audible_t = -1e9
        time.sleep(4.5)  # longer than the pause time

    run_window(monkeypatch, tmp_path, script, cfg={"mini": True, "settings": {"idle_pause": "0.05"}})  # 3 s
    assert got["calls"] == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_window_pauses_and_the_first_click_only_resumes(monkeypatch, tmp_path):
    """The real window loop: no input for the time -> the mirror is paused; a click on the phone resumes it
    and reaches nothing; the next click is a touch again. The phone's sound keeps it from pausing."""
    got = {"calls": []}

    def script(mirror):
        def set_idle_paused(on):
            got["calls"].append(on)
            mirror.idle_paused = on

        mirror.idle_paused = False
        mirror.set_idle_paused = set_idle_paused
        mirror.audible_t = -1e9
        wait_until(lambda: True in got["calls"], what="the mirror paused")
        lay = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0)
        c = lay.screen.center
        n = len(mirror.posted)
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=c, button=1))
        wait_until(lambda: got["calls"][-1] is False, what="a click resumes it")
        time.sleep(0.2)
        got["first"] = [e for _t, e in mirror.posted[n:] if e[0] == "touch"]
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=c, button=1))
        time.sleep(0.3)
        got["second"] = [e[2] for _t, e in mirror.posted[n:] if e[0] == "touch"]
        k = len(got["calls"])
        deadline = time.perf_counter() + 4.5  # longer than the pause time, sound playing all along
        while time.perf_counter() < deadline:
            mirror.audible_t = time.perf_counter()
            time.sleep(0.1)
        got["with_sound"] = got["calls"][k:]

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"idle_pause": "0.05"}})  # 3 s
    assert got["first"] == []  # the click that resumed it never reached the phone
    assert got["second"] == ["down", "up"]
    assert got["with_sound"] == []
