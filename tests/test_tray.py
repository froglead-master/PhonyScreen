"""The tray icon, the close button's setting and the show / hide hotkey (v0.2, owner's choices 2026-12-09)."""

import os
import sys
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import panel, tray, viewer, winwindow  # noqa: E402
from tests.test_lab_smoke import H, W  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402


class FakeTray:
    instances: list = []

    def __init__(self, on_event, state):
        self.on_event, self.state = on_event, state
        self.ok, self.hotkey_ok, self.notes, self.stopped = True, True, [], False
        FakeTray.instances.append(self)

    def start(self):
        return True

    def stop(self):
        self.stopped = True

    def notify(self, title, text):
        self.notes.append(title)


@pytest.fixture
def fake_tray(monkeypatch):
    FakeTray.instances = []
    monkeypatch.delenv("PHONYSCREEN_NO_TRAY", raising=False)
    monkeypatch.setattr(tray, "Tray", FakeTray)
    calls = []
    monkeypatch.setattr(winwindow, "hide_window", lambda hwnd: calls.append("hide"))
    monkeypatch.setattr(winwindow, "show_window", lambda hwnd: calls.append("show"))
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: not calls or calls[-1] == "show")
    return calls


def close_button(mirror):
    from phonyscreen import chrome

    bz = viewer.bezel_width(W, H)
    lay = chrome.compute((W, H), bz, 1.0)
    pos = chrome.bar_rects(lay, chrome.BarState())["close"].center
    for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
        time.sleep(0.05)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_close_button_hides_and_the_tray_brings_it_back(monkeypatch, tmp_path, fake_tray):
    got = {}

    def script(mirror):
        close_button(mirror)
        time.sleep(0.4)
        got["after_close"] = list(fake_tray)
        t = FakeTray.instances[0]
        got["state_hidden"] = t.state()
        t.on_event("toggle")  # tray click / Win + Shift + I
        time.sleep(0.4)
        got["after_toggle"] = list(fake_tray)
        got["notes"] = list(t.notes)
        t.on_event("quit")
        time.sleep(0.4)

    saved = []
    run_window(monkeypatch, tmp_path, script, saved=saved)
    assert got["after_close"] == ["hide"]  # still running: the close button hid it
    assert got["state_hidden"][0] is False
    assert got["after_toggle"] == ["hide", "show"]
    assert got["notes"] == ["PhonyScreen is still running"]  # told once where it went
    assert {"tray_hint_shown": True} in saved
    assert FakeTray.instances[0].stopped  # the tray's Quit ended it and the icon went away


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_close_button_quits_with_the_setting_off(monkeypatch, tmp_path, fake_tray):
    from phonyscreen import config

    monkeypatch.setattr(config, "load_config", lambda: {"settings": {"close_to_tray": False}})
    def script(mirror):
        close_button(mirror)
        time.sleep(0.4)  # the window loop ends on the click; run_window waits for it

    run_window(monkeypatch, tmp_path, script)
    assert fake_tray == []  # nothing hidden: the close button quit
    assert FakeTray.instances[0].stopped


def test_settings_row_and_default():
    row = next(r for r in panel.page_rows("Window", {}) if r.key == "close_to_tray")
    assert row.kind == "toggle"
    assert viewer.load_settings({})["close_to_tray"] is True
    assert tray.HOTKEY_TEXT == "Win + Shift + I"


def test_tray_icon_png():
    png = tray.icon_png(32)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 200


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()
