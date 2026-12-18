"""Voluntary support (support.py): the Settings › About button, the one-time card and the repo's Sponsor button.
Never a paywall: nothing here changes what the app does."""
import sys
import time
from pathlib import Path

import pygame
import pytest

from phonyscreen import chrome, overlays, panel, style, support, viewer
from tests.test_lab_smoke import H, W
from tests.test_overlays import run_window

DAY = 86400.0
DUE = {"support_since": 1.0, "support_runs": support.WAIT_RUNS, "tips_shown": True, "keys_note_shown": True}


def test_the_address_is_the_owners_sponsors_page_and_the_repo_names_it_too():
    assert support.SUPPORT_URL == "https://github.com/sponsors/froglead-master"
    funding = (Path(__file__).parent.parent / ".github" / "FUNDING.yml").read_text(encoding="utf-8")
    assert "github: [froglead-master]" in funding


def test_a_start_that_reached_the_picture_is_counted_and_the_first_time_kept():
    assert support.count_run({}, 100.0) == {"support_since": 100.0, "support_runs": 1}
    assert support.count_run({"support_since": 50.0, "support_runs": 4}, 100.0) == {"support_since": 50.0,
                                                                                    "support_runs": 5}


def test_the_card_waits_for_two_weeks_and_ten_starts_then_never_again():
    now = 1_000_000_000.0
    weeks = now - support.WAIT_DAYS * DAY
    assert not support.due({}, now)  # a new user
    assert not support.due({"support_since": weeks + 60, "support_runs": 50}, now)  # not two weeks yet
    assert not support.due({"support_since": weeks, "support_runs": support.WAIT_RUNS - 1}, now)  # too few starts
    assert support.due({"support_since": weeks, "support_runs": support.WAIT_RUNS}, now)
    assert not support.due({"support_since": weeks, "support_runs": 99, "support_shown": True}, now)


def test_about_has_the_support_button_with_a_coffee_cup():
    rows = panel.page_rows("About", {"version": "1.0"})
    row = next(r for r in rows if r.kind == "button" and r.key == "support")
    assert row.label == "Support PhonyScreen"
    assert panel.BUTTON_ICONS["support"] == "coffee" and "coffee" in style._ICONS


def test_the_card_has_support_not_now_and_close_inside_it():
    pygame.init()
    style.reset()
    try:
        card, hits = overlays.support_card(300, 1.0)
        big, big_hits = overlays.support_card(450, 1.5, hover="support")
    finally:  # fonts die with pygame.quit(): leave none behind for the next test
        pygame.quit()
        style.reset()
    for s, h in ((card, hits), (big, big_hits)):
        assert set(h) == {"support", "later", "close"}
        assert all(s.get_rect().contains(r) for r in h.values())
        assert not h["support"].colliderect(h["later"])


def _card_rects(monkeypatch):
    seen = {}
    real = viewer.support_card

    def card(width, ui, hover=None, icon=None):
        s, hits = real(width, ui, hover, icon)
        seen["hits"] = hits
        return s, hits

    monkeypatch.setattr(viewer, "support_card", card)
    return seen


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_support_on_the_card_opens_the_page_once_and_puts_it_away(monkeypatch, tmp_path):
    seen = _card_rects(monkeypatch)
    opened = []
    monkeypatch.setattr(support, "open_page", lambda: opened.append(1))
    saved = []

    def script(mirror):
        deadline = time.time() + 5
        while time.time() < deadline and "hits" not in seen:
            time.sleep(0.05)
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        x, y = lay.screen.x + 12, lay.screen.y + max(52, int(lay.screen.h * 0.07))
        pos = seen["hits"]["support"].move(x, y).center
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
        time.sleep(0.4)
        seen["after"] = [e for _t, e in mirror.posted]

    run_window(monkeypatch, tmp_path, script, saved=saved, cfg=DUE)
    assert opened == [1]
    assert {"support_shown": True} in saved  # shown = this session was its only one
    assert not any(e[0] == "touch" for e in seen["after"])  # the click was the card's, not a tap on the phone


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("failure", [{"reconnecting": "the phone stopped answering"},
                                     {"error": RuntimeError("No iPhone found")}])
def test_no_card_in_a_session_with_a_connection_failure(monkeypatch, tmp_path, failure):
    """Review 2, N10: a session that had a connection failure doesn't ask; the card stays due for the next one."""
    seen = _card_rects(monkeypatch)
    saved = []

    def script(mirror):
        time.sleep(0.4)
        for key in failure:  # the connection is back: still not in this session
            mirror.box.pop(key, None)
        time.sleep(0.8)

    run_window(monkeypatch, tmp_path, script, saved=saved, cfg=DUE, box_extra=failure)
    assert "hits" not in seen
    assert {"support_shown": True} not in saved  # still due next time


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_no_card_before_its_time_and_the_start_is_counted(monkeypatch, tmp_path):
    seen = _card_rects(monkeypatch)
    saved = []

    def script(mirror):
        time.sleep(0.6)

    run_window(monkeypatch, tmp_path, script, saved=saved, cfg={"tips_shown": True})
    assert "hits" not in seen
    counted = [kw for kw in saved if "support_runs" in kw]
    assert len(counted) == 1 and counted[0]["support_runs"] == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_not_with_the_first_tips(monkeypatch, tmp_path):
    seen = _card_rects(monkeypatch)

    def script(mirror):
        time.sleep(0.6)

    run_window(monkeypatch, tmp_path, script, cfg={**DUE, "tips_shown": False})
    assert "hits" not in seen
