"""The window takes a new size at once, also with no picture: disconnected, connecting, or paused after a reconnect (owner
2026-12-23: a click on Small did nothing, and the window jumped as the picture came back)."""

import sys
import time

import pygame
import pytest

from phonyscreen import chrome, failcard, minimize, sizing, style, viewer, winwindow
from tests.test_lab_smoke import PAD_W, FakeMirror, H, W
from tests.test_overlays import run_window
from tests.windowloop import wait_until

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
GEOMETRY = (1216, 2624, 1206, 2622)  # the stream's frame, and what of it is the iPhone's picture
SCREEN = (0, 0, 2304, 1440)  # the monitor's work area


def expected(target_h, side=False):
    _w, _h, vw, vh, _s = sizing.plan(*GEOMETRY, target_h)
    return (vh, vw) if side else (vw, vh)


class Watch:
    """Every size the window's phone picture had, and the card drawn last."""

    def __init__(self, monkeypatch, ui=1.0):
        self.sizes, self.card = [], {}
        monkeypatch.setattr(minimize.Minimizer, "begin_morph", lambda self, *a, **k: False)
        monkeypatch.setattr(winwindow, "work_area", lambda *a: SCREEN)
        monkeypatch.setattr(winwindow, "ui_scale", lambda *a: ui)
        flip = pygame.display.flip

        def shown():
            self.window = pygame.display.get_surface().get_size()
            flip()

        monkeypatch.setattr(pygame.display, "flip", shown)
        real = chrome.compute

        def compute(picture, *a, **k):
            if not self.sizes or self.sizes[-1] != tuple(picture):
                self.sizes.append(tuple(picture))
            return real(picture, *a, **k)

        monkeypatch.setattr(chrome, "compute", compute)
        real_card = failcard.card

        def card(w, h, *a, **k):
            out = real_card(w, h, *a, **k)
            self.card = {"picture": (w, h), "size": out[0].get_size(), "buttons": list(out[1])}
            return out

        monkeypatch.setattr(failcard, "card", card)

    @property
    def now(self):
        return self.sizes[-1]


def picture(m, target=None):
    """A picture as the decoder makes it for the height the window asked for."""
    target = target or m.box.get("target_h")
    vw, vh = expected(target)
    m.frame_geometry, m.target_height = GEOMETRY, target
    with m.slot_lock:
        m.slot = (bytes(vw * vh * 3), vw, vh, vw, vh, time.perf_counter(), getattr(m, "seq", 1) + 1)
    m.seq = m.slot[6]
    pygame.event.post(pygame.event.Event(viewer.NEWFRAME))


def drop(m):
    m.box["mirror"], m.box["reconnecting"], m.box["status"] = None, "x", "Reconnecting..."
    m.box["reconnect_since"] = time.perf_counter() - 100  # "Couldn't reconnect" shows
    m.box["error"] = RuntimeError("Couldn't reach your iPhone over Wi-Fi")
    time.sleep(0.3)


def back(m, rot=0, **state):
    new = FakeMirror()
    new.slot, new.status, new.idle_paused, new.audible_t, new.box = None, "Starting video...", False, -1e9, m.box
    new._display_size, new.target_height = None, m.box["target_h"]  # (as LeanMirror starts: nothing known yet)
    new._rotation = 0
    new.set_idle_paused = lambda on: setattr(new, "idle_paused", on)
    for k, v in state.items():
        setattr(new, k, v)
    m.box.pop("error", None)
    m.box.pop("reconnecting", None)
    m.box["mirror"] = new
    pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
    time.sleep(0.3)
    new._display_size, new._rotation = (1206, 2622), rot
    return new


def mini_key():
    for t in (pygame.KEYDOWN, pygame.KEYUP):
        pygame.event.post(pygame.event.Event(t, key=pygame.K_F10, mod=0, unicode="", scancode=67))


def size_key(monkeypatch):
    """Settings › General › Phone size, from the test's thread: the panel's own action, posted as the loop takes it."""
    asked = []
    real = viewer.setpanel.SettingsPanel.release_button

    def release(self, pos):
        if asked:
            return [("set", "size_mode", asked.pop())]
        return real(self, pos)

    monkeypatch.setattr(viewer.setpanel.SettingsPanel, "release_button", release)

    def choose(mode):
        asked.append(mode)
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=(1, 1), button=1, touch=False))
        wait_until(lambda: not asked, what=f"{mode} taken")
        time.sleep(0.5)

    return choose


CFG = {"tips_shown": True, "keys_note_shown": True, "bar_note_shown": True, "settings": {"size_mode": "medium", "mini_snap": False}}


@pytest.mark.parametrize("ui", [1.0, 1.5])
def test_every_size_at_once_while_disconnected_and_no_jump_as_the_picture_returns(monkeypatch, tmp_path, ui):
    w = Watch(monkeypatch, ui)
    choose = size_key(monkeypatch)

    def script(m):
        picture(m)
        time.sleep(0.4)
        medium = w.now
        assert medium == expected(m.box["target_h"])
        drop(m)
        assert w.now == medium
        seen = {}
        for mode in ("small", "large", "medium", "small"):
            choose(mode)
            seen[mode] = w.now
            assert w.now == expected(m.box["target_h"]), mode
            assert w.card["picture"] == w.now and w.card["buttons"][0] == "retry"  # the card fits the new size at once
            assert w.card["size"][0] <= w.now[0] and w.card["size"][1] <= w.now[1]
        assert seen["small"][1] < seen["medium"][1] < seen["large"][1] and seen["medium"] == medium
        mini_key()
        time.sleep(0.5)
        mini = w.now
        assert mini[1] < seen["small"][1] and mini == expected(m.box["target_h"]) and w.card["picture"] == mini
        mini_key()
        time.sleep(0.5)
        assert w.now == seen["small"]
        n = len(w.sizes)
        new = back(m)
        picture(new)
        time.sleep(0.4)
        assert w.sizes[n:] == [] and w.now == seen["small"]  # nothing moved

    run_window(monkeypatch, tmp_path, script, cfg=CFG)


def test_while_connecting_before_the_first_picture(monkeypatch, tmp_path):
    """No picture ever: the placeholder's shape."""
    w = Watch(monkeypatch)
    choose = size_key(monkeypatch)

    def script(m):
        m.box["mirror"] = None
        m.box["status"] = "Finding your iPhone on Wi-Fi..."
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        time.sleep(0.3)
        for mode in ("small", "large"):
            choose(mode)
            assert w.now[1] == m.box["target_h"] and abs(w.now[0] / w.now[1] - 0.46) < 0.003, mode

    run_window(monkeypatch, tmp_path, script, cfg=CFG)


def test_paused_after_a_reconnect(monkeypatch, tmp_path):
    w = Watch(monkeypatch)
    choose = size_key(monkeypatch)

    def script(m):
        m.idle_paused, m.audible_t = False, -1e9
        m.set_idle_paused = lambda on: setattr(m, "idle_paused", on)
        picture(m)
        time.sleep(0.4)
        drop(m)
        new = back(m, camera_paused=True)  # connected, no picture: its camera is on
        choose("small")
        small = w.now
        assert small == expected(m.box["target_h"])
        n = len(w.sizes)
        new.camera_paused = False
        picture(new)
        time.sleep(0.4)
        assert w.sizes[n:] == [] and w.now == small
        assert new.display_map[:2] == small  # touches are mapped for it

    run_window(monkeypatch, tmp_path, script, cfg=CFG)


def test_on_its_side_it_stays_on_its_side(monkeypatch, tmp_path):
    """The connection dropped with the iPhone on its side: the window kept turning upright and back."""
    w = Watch(monkeypatch)
    choose = size_key(monkeypatch)

    def script(m):
        m._rotation = 90
        picture(m)
        wait_until(lambda: w.sizes and w.now[0] > w.now[1], what="the window on its side")
        time.sleep(0.3)
        side, n = w.now, len(w.sizes)
        drop(m)
        assert w.sizes[n:] == [] and w.now == side
        choose("small")
        small, n = w.now, len(w.sizes)
        assert small == expected(m.box["target_h"], side=True)
        new = back(m, rot=90)
        picture(new)
        time.sleep(0.4)
        assert w.sizes[n:] == [] and w.now == small

    run_window(monkeypatch, tmp_path, script, cfg=CFG)


def test_turned_meanwhile_the_window_turns_once(monkeypatch, tmp_path):
    w = Watch(monkeypatch)

    def script(m):
        picture(m)
        time.sleep(0.4)
        drop(m)
        new = back(m, rot=90, camera_paused=True)
        wait_until(lambda: w.now[0] > w.now[1], what="the window on its side, before a picture")
        n = len(w.sizes)
        new.camera_paused = False
        picture(new)
        time.sleep(0.4)
        assert w.sizes[n:] == []

    run_window(monkeypatch, tmp_path, script, cfg=CFG)
    assert (PAD_W, W, H) and style
