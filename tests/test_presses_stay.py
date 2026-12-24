"""What's under the pointer or finger when it's pressed decides where the input goes (owner 2026-12-21): a press on
PhonyScreen's own UI over the phone (the cards, the passcode card, the number pad, the "⋯" menu, the app search) stays
with PhonyScreen and never reaches the iPhone. Not a right or middle click, not a finger, not a second quick click
after the first closed the card, not while the window was held up, not a press aimed at a layout that has gone.
Until then: a finger tap on the tips card or the search box tapped the iPhone under it, a right-click on a card was
a touch and hold there, and a second click on a card the first had closed (two clicks in one turn of a busy window)
was a tap on the iPhone (docs/ROADMAP.md 10f)."""

import contextlib
import gc
import sys
import threading
import time

import pygame
import pytest

from phonyscreen import chrome, qrscan, viewer
from tests.test_lab_smoke import H, W
from tests.test_overlays import run_window
from tests.windowloop import wait_until

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")

CFG = {"tips_shown": True, "keys_note_shown": True, "bar_note_shown": True}
PHONE = ("touch", "button", "swipe_up", "swipe_down", "key", "app_switcher")


def shown_ui() -> dict:
    """What the window drew over the phone at its last drawing (viewer's ``shown``): name -> window rect."""
    return next(o for o in gc.get_objects() if isinstance(o, dict) and set(o) == {"ui", "gen", "drawn_gen"})["ui"]


def wait_shown(name: str) -> pygame.Rect:
    return wait_until(lambda: shown_ui().get(name), what=f"the {name} drawn")


def to_phone(mirror) -> list:
    return [e for _t, e in mirror.posted if e[0] in PHONE]


def mouse(pos, button=1):
    return [pygame.event.Event(t, pos=pos, button=button, touch=False)
            for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP)]


def finger(pos, fid=3):
    w, h = pygame.display.get_surface().get_size()
    return [pygame.event.Event(t, touch_id=1, finger_id=fid, x=pos[0] / w, y=pos[1] / h, dx=0, dy=0, pressure=1.0)
            for t in (pygame.FINGERDOWN, pygame.FINGERUP)]


@contextlib.contextmanager
def held_up(monkeypatch):
    """The window busy: it stops in its next drawing until the block ends, so everything posted meanwhile arrives
    in one turn of the loop (as after a hold-up on a real PC)."""
    gate = {"hold": True, "inside": threading.Event(), "go": threading.Event()}
    real = pygame.display.flip

    def flip(*a):
        if gate["hold"]:
            gate["inside"].set()
            gate["go"].wait(10)
        return real(*a)

    monkeypatch.setattr(pygame.display, "flip", flip)
    pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
    assert gate["inside"].wait(10), "the window never drew"
    try:
        yield
    finally:
        gate["hold"] = False
        gate["go"].set()


def post(events):
    for e in events:
        pygame.event.post(e)


def settle(mirror, extra=0.0):
    time.sleep(0.5 + extra)  # (a right-click's touch would last LONG_PRESS 0.6 s)
    return to_phone(mirror)


def tips_hits(monkeypatch) -> dict:
    seen: dict = {}
    real = viewer.tips_card

    def card(width, ui, *a):
        surf, hits = real(width, ui, *a)
        seen["hits"] = hits
        return surf, hits

    monkeypatch.setattr(viewer, "tips_card", card)
    return seen


# --- the tips card (found: a finger, a right-click and a second quick click all reached the iPhone) -----------------

@pytest.mark.parametrize("how", ["finger", "right", "middle", "two_clicks_held_up", "finger_on_the_words"])
def test_tips_card_keeps_every_press(monkeypatch, tmp_path, how):
    seen = tips_hits(monkeypatch)
    saved, got = [], {}

    def script(mirror):
        card = wait_shown("tips")
        ok = seen["hits"]["ok"].move(card.topleft).center
        mirror.posted.clear()
        if how == "finger":
            post(finger(ok))
        elif how == "right":
            post(mouse(ok, 3))
        elif how == "middle":
            post(mouse(ok, 2))
        elif how == "finger_on_the_words":
            post(finger((card.centerx, card.top + card.h // 3)))
        else:
            with held_up(monkeypatch):
                post(mouse(ok) + mouse(ok))
        got["phone"] = settle(mirror, 0.4)
        got["still"] = "tips" in shown_ui()

    run_window(monkeypatch, tmp_path, script, saved=saved, cfg={**CFG, "tips_shown": False})
    assert got["phone"] == []
    put_away = any(s.get("tips_shown") for s in saved)
    if how in ("finger", "two_clicks_held_up"):
        assert put_away and not got["still"]  # Got it: acted on
    else:
        assert not put_away and got["still"]  # a right / middle click or the card's words: nothing happens


# --- the report card: Open the form, Show the file, the e-mail in one turn of a held-up window ----------------------

def test_report_card_buttons_in_one_turn_all_act(monkeypatch, tmp_path):
    shown_files, opened = [], []
    monkeypatch.setattr(viewer.problem_report, "save_report", lambda rows, settings: tmp_path / "r.zip")
    monkeypatch.setattr(viewer.problem_report, "open_page", opened.append)
    monkeypatch.setattr(viewer.problem_report, "show_file", shown_files.append)
    seen: dict = {}
    real = viewer.report_card

    def card(width, ui, *a):
        surf, hits = real(width, ui, *a)
        seen["hits"] = hits
        return surf, hits

    monkeypatch.setattr(viewer, "report_card", card)
    got = {}

    def script(mirror):
        box = mirror.box
        box["report_saved"] = (tmp_path / "r.zip", [], {})  # (what the "report" thread leaves for the window)
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        rect = wait_shown("report")
        at = {k: seen["hits"][k].move(rect.topleft).center for k in ("form", "file", "email", "close")}
        mirror.posted.clear()
        with held_up(monkeypatch):
            post(mouse(at["form"]) + mouse(at["file"]) + mouse(at["email"]) + mouse(at["close"]) + mouse(at["form"]))
        got["phone"] = settle(mirror)
        got["still"] = "report" in shown_ui()

    run_window(monkeypatch, tmp_path, script, cfg=dict(CFG))
    assert got["phone"] == []
    assert len(opened) == 2 and shown_files == [tmp_path / "r.zip"]  # form, e-mail; the file; then × closed it
    assert not got["still"]  # (the last click, on the closed card's form button, did nothing)


# --- the drop card: × twice in one turn, a right-click ---------------------------------------------------------------

@pytest.mark.parametrize("how", ["close_twice_held_up", "right"])
def test_drop_card_keeps_every_press(monkeypatch, tmp_path, how):
    from phonyscreen import dropfile

    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF")
    seen: dict = {}
    real = viewer.drop_card

    def card(*a, **k):
        surf, hits = real(*a, **k)
        seen["hits"] = hits
        return surf, hits

    monkeypatch.setattr(viewer, "drop_card", card)
    got = {}

    def script(mirror):
        mirror.drop_result = None

        def send_drop(drops):
            mirror.drop_result = (1, dropfile.done_message(drops), dropfile.card(drops))

        mirror.send_drop = send_drop
        pygame.event.post(pygame.event.Event(viewer.DROP_EVENT, kind="drop", value=[str(pdf)]))
        rect = wait_shown("drop")
        x = seen["hits"]["close"].move(rect.topleft).center
        mirror.posted.clear()
        if how == "right":
            post(mouse(x, 3))
        else:
            with held_up(monkeypatch):
                post(mouse(x) + mouse(x))
        got["phone"] = settle(mirror, 0.4)
        got["still"] = "drop" in shown_ui()

    run_window(monkeypatch, tmp_path, script, cfg=dict(CFG))
    assert got["phone"] == []
    assert got["still"] == (how == "right")


# --- the support card and the older-copy card by finger, and right-clicked ------------------------------------------

@pytest.mark.parametrize("how", ["finger", "right"])
def test_support_card_keeps_every_press(monkeypatch, tmp_path, how):
    seen: dict = {}
    real = viewer.support_card

    def card(width, ui, hover=None, icon=None):
        surf, hits = real(width, ui, hover, icon)
        seen["hits"] = hits
        return surf, hits

    monkeypatch.setattr(viewer, "support_card", card)
    saved, got = [], {}

    def script(mirror):
        rect = wait_shown("support")
        key = next(k for k in seen["hits"] if k != "support")  # Not now / × (Support would open a page)
        pos = seen["hits"][key].move(rect.topleft).center
        mirror.posted.clear()
        post(finger(pos) if how == "finger" else mouse(pos, 3))
        got["phone"] = settle(mirror, 0.4)
        got["still"] = "support" in shown_ui()

    from tests.test_support import DUE

    run_window(monkeypatch, tmp_path, script, saved=saved, cfg={**DUE, "bar_note_shown": True})
    assert got["phone"] == []
    assert got["still"] == (how == "right")


@pytest.mark.parametrize("how", ["finger", "right"])
def test_older_copy_card_keeps_every_press(monkeypatch, tmp_path, how):
    monkeypatch.setattr(viewer, "update_config", lambda **kw: None, raising=False)
    got = {}

    def script(mirror):
        rect = wait_shown("old_copy")
        pos = (rect.centerx, rect.top + rect.h // 4)  # its words: nothing to press there
        mirror.posted.clear()
        post(finger(pos) if how == "finger" else mouse(pos, 3))
        got["phone"] = settle(mirror, 0.4)
        got["still"] = "old_copy" in shown_ui()

    run_window(monkeypatch, tmp_path, script, cfg=dict(CFG), box_extra={"old_copy": tmp_path / "Old PhonyScreen"})
    assert got["phone"] == [] and got["still"]


# --- the QR card ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("how", ["finger_close", "right", "close_twice_held_up"])
def test_qr_chip_keeps_every_press(monkeypatch, tmp_path, how):
    got = {}

    def script(mirror):
        scanner = next(o for o in gc.get_objects() if isinstance(o, qrscan.QrScanner))
        scanner.found = qrscan.Found("just some text", ((100, 900), (300, 900), (300, 1100), (100, 1100)), (W, H))
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        chip = wait_shown("qr")
        close = (chip.right - 22, chip.top + 22)  # × in the card's top corner
        mirror.posted.clear()
        if how == "finger_close":
            post(finger(close))
        elif how == "right":
            post(mouse(chip.center, 3))
        else:
            with held_up(monkeypatch):
                post(mouse(close) + mouse(close))
        got["phone"] = settle(mirror, 0.4)
        got["still"] = "qr" in shown_ui()

    run_window(monkeypatch, tmp_path, script, cfg=dict(CFG))
    assert got["phone"] == []
    assert got["still"] == (how == "right")


# --- the app search and the "⋯" menu by finger ------------------------------------------------------------------------

def test_app_search_box_keeps_a_finger(monkeypatch, tmp_path):
    got = {}

    def script(mirror):
        for t in (pygame.KEYDOWN, pygame.KEYUP):
            pygame.event.post(pygame.event.Event(t, key=pygame.K_SPACE, mod=pygame.KMOD_LCTRL, scancode=44, unicode=" "))
        screen = wait_shown("apps")
        mirror.posted.clear()
        post(finger((screen.centerx, screen.top + 120)))
        got["phone"] = settle(mirror)
        got["open"] = "apps" in shown_ui()

    run_window(monkeypatch, tmp_path, script, cfg=dict(CFG))
    assert got["phone"] == [] and not got["open"]  # (a tap that isn't on a match closes it, as a click does)


def test_menu_rows_work_by_finger(monkeypatch, tmp_path):
    got = {}

    def script(mirror):
        lay = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0)
        post(mouse(chrome.bar_rects(lay, chrome.BarState())["more"].center))
        wait_shown("menu")
        _box, rows = chrome.menu_rects(lay, chrome.BarState(menu_on=True))
        mirror.posted.clear()
        post(finger(rows["control_center"].center))
        got["phone"] = settle(mirror)
        got["open"] = "menu" in shown_ui()

    run_window(monkeypatch, tmp_path, script, cfg=dict(CFG))
    assert [e[0] for e in got["phone"]] == ["swipe_down"] and not got["open"]  # the row's own action, once


def test_menu_closed_by_a_click_keeps_the_second(monkeypatch, tmp_path):
    """Two clicks in one turn of a busy window: the first, on the phone, closes the menu; the second lands on a row
    where the menu was drawn. It reaches nothing (until now: a tap on the iPhone under the menu)."""
    got = {}

    def script(mirror):
        lay = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0)
        post(mouse(chrome.bar_rects(lay, chrome.BarState())["more"].center))
        box = wait_shown("menu")
        _b, rows = chrome.menu_rects(lay, chrome.BarState(menu_on=True))
        away = (lay.screen.centerx, lay.screen.bottom - 120)
        assert not box.collidepoint(away)
        mirror.posted.clear()
        with held_up(monkeypatch):
            post(mouse(away) + mouse(rows["control_center"].center))
        got["phone"] = settle(mirror)
        got["open"] = "menu" in shown_ui()

    run_window(monkeypatch, tmp_path, script, cfg=dict(CFG))
    assert got["phone"] == [] and not got["open"]


# --- the passcode card and the number pad: right-clicked -------------------------------------------------------------

def test_passcode_card_and_pad_keep_a_right_click(monkeypatch, tmp_path):
    from tests.test_passcode_card import locked_window, phone_center

    got = {}

    def script(mirror, seen):
        post(mouse(phone_center()))  # wakes it: the passcode card
        card = wait_shown("passcode")
        mirror.posted.clear()
        post(mouse(card.center, 3))
        got["card"] = settle(mirror, 0.4)
        post(mouse(card.center))  # (on the card's words: nothing; Number pad opens the pad)
        lay = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0)
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        bs = chrome.BarState(locked=True)
        with contextlib.suppress(KeyError):
            post(mouse(chrome.bar_rects(lay, bs)["keypad"].center))
        pad = wait_shown("keypad")
        mirror.posted.clear()
        post(mouse(pad.center, 3))
        got["pad"] = settle(mirror, 0.4)

    locked_window(monkeypatch, tmp_path, script, has_passcode=True)
    assert got["card"] == [] and got["pad"] == []


# --- a press aimed at a layout that has gone --------------------------------------------------------------------------

def test_a_press_queued_before_mini_mode_reaches_nothing(monkeypatch, tmp_path):
    """"⋯" > Mini mode, and a click queued behind it (the window busy): it was aimed at the full-size window."""
    got = {}

    def script(mirror):
        lay = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0)
        post(mouse(chrome.bar_rects(lay, chrome.BarState())["more"].center))
        wait_shown("menu")
        _b, rows = chrome.menu_rects(lay, chrome.BarState(menu_on=True))
        mirror.posted.clear()
        with held_up(monkeypatch):
            post(mouse(rows["mini"].center) + mouse((lay.screen.centerx, lay.screen.top + 60)))
        got["phone"] = settle(mirror)
        got["mini"] = any(o.mini for o in gc.get_objects() if isinstance(o, chrome.BarState))

    run_window(monkeypatch, tmp_path, script, cfg=dict(CFG))
    assert got["mini"] and got["phone"] == []


def test_the_phone_still_gets_its_taps(monkeypatch, tmp_path):
    """The rule's other half: where nothing of PhonyScreen's was drawn, a click, a right-click and a finger reach the
    iPhone as before (with a card up elsewhere on the screen)."""
    tips_hits(monkeypatch)
    got = {}

    def script(mirror):
        card = wait_shown("tips")
        lay = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0)
        spot = (lay.screen.centerx, lay.screen.bottom - 200)
        assert not card.collidepoint(spot)
        mirror.posted.clear()
        post(mouse(spot))
        time.sleep(0.3)
        post(mouse(spot, 3))
        time.sleep(0.9)
        post(finger(spot))
        got["phone"] = settle(mirror)

    run_window(monkeypatch, tmp_path, script, cfg={**CFG, "tips_shown": False})
    downs = [e for e in got["phone"] if e[0] == "touch" and e[2] == "down"]
    assert [e[1] for e in downs] == ["mouse", "mouse", ("f", 3)]  # click, right-click (touch and hold), finger
