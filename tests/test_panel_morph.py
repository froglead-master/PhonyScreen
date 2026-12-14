"""Settings and Photos open and close through the resize morph (owner 2026-12-14: the phone's picture went black for
a frame each time the window changed size for them; the morph hides the window while it does, and fades the panel
in or out)."""

import time

import pygame

from phonyscreen import chrome, minimize, viewer, winwindow
from tests.test_lab_smoke import H, W
from tests.test_overlays import run_window


def test_settings_open_and_close_with_the_morph(monkeypatch, tmp_path):
    begun = []

    def begin_morph(self, hwnd, window, snapshot, parts=None):
        begun.append(None if parts is None else parts.get("panel"))
        return False  # (tests: no overlay; the window just changes size)

    monkeypatch.setattr(minimize.Minimizer, "begin_morph", begin_morph)
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    got = {}

    def click(pos):
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=1, touch=False))
        time.sleep(0.05)
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=pos, button=1, touch=False))
        time.sleep(0.4)

    def script(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        rects = chrome.bar_rects(lay, chrome.BarState())
        start = pygame.display.get_surface().get_size()
        click(rects["settings"].center)  # open
        got["open"] = (list(begun), pygame.display.get_surface().get_size())
        click(rects["settings"].center)  # close
        got["closed"] = (list(begun), pygame.display.get_surface().get_size())
        click(rects["photos"].center)  # Photos: the same
        got["photos"] = list(begun)
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode="\x1b", scancode=41))
        time.sleep(0.4)
        got["esc"] = list(begun)
        got["start"] = start

    run_window(monkeypatch, tmp_path, script)
    (opened, size_open), (closed, size_closed) = got["open"], got["closed"]
    assert opened == [None] and size_open[0] > got["start"][0]  # from the window without a panel, which grew
    assert closed == [None, (closed and closed[-1])] and closed[-1] is not None and size_closed == got["start"]
    assert len(got["photos"]) == 3 and got["photos"][-1] is None
    assert len(got["esc"]) == 4 and got["esc"][-1] is not None  # Esc closed Photos: from the layout with its panel
