"""The first session's tips (v0.6 R22): Home from below the screen, right-click, Ctrl + Space; put away with
Got it or ×, then never again. "Gestures and keys" in the ··· menu opens Settings › Shortcuts."""
import sys
import time

import pygame
import pytest

from phonyscreen import chrome, panel, viewer
from tests.test_lab_smoke import H, W
from tests.test_overlays import run_window


def test_gestures_and_keys_are_in_help_not_in_the_menu():
    assert "gestures" not in {k for k, _l, _i in chrome.menu_items(chrome.BarState(), chrome.ALL)}  # (10g)
    assert any(r.key == "gestures" for r in panel.page_rows("Help", {}))


def _card_rects(monkeypatch):
    """Where the window draws the card: its hits, as the window will place them."""
    seen = {}
    real = viewer.tips_card

    def card(width, ui, *a):
        s, hits = real(width, ui, *a)
        seen["hits"] = hits
        return s, hits

    monkeypatch.setattr(viewer, "tips_card", card)
    return seen


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_got_it_puts_the_tips_away_for_good(monkeypatch, tmp_path):
    seen = _card_rects(monkeypatch)
    saved = []

    def script(mirror):
        deadline = time.time() + 5
        while time.time() < deadline and "hits" not in seen:
            time.sleep(0.05)
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        x, y = lay.screen.x + 10, lay.screen.y + max(44, int(lay.screen.h * 0.065))
        pos = seen["hits"]["ok"].move(x, y).center
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
        time.sleep(0.4)
        seen["after"] = [e for _t, e in mirror.posted]

    run_window(monkeypatch, tmp_path, script, saved=saved)
    assert {"tips_shown": True} in saved
    assert not any(e[0] == "touch" for e in seen["after"])  # the click was the card's, not a tap on the phone


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_no_tips_once_put_away(monkeypatch, tmp_path):
    seen = _card_rects(monkeypatch)

    def script(mirror):
        time.sleep(0.6)

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True})
    assert "hits" not in seen
