"""The passcode card and the tips (roadmap 10c, item 6b): the words are never cut and never leave the card, the passcode card
keeps its height however many digits are typed, and the buttons act when let go, also for a finger."""

import os
import sys
import time

import pygame
import pytest

from phonyscreen import chrome, introcards, style, viewer
from tests.test_failcard import SCALES, screens
from tests.test_lab_smoke import H, W
from tests.test_overlays import run_window
from tests.test_passcode_card import click, locked_window, phone_center
from tests.windowloop import wait_until

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture
def pg():
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    pygame.display.set_mode((100, 100))
    style.reset()
    yield
    pygame.quit()
    style.reset()


@pytest.fixture
def drawn(monkeypatch):
    """What's drawn, and where: (words, its rect on the card)."""
    out, real, made = [], style.text, {}

    def text(words, *a, **k):
        img = real(words, *a, **k)
        made[id(img)] = words
        out.append((words, img))
        return img

    monkeypatch.setattr(style, "text", text)
    return out


def widths(ui):
    for w, h in screens(ui):
        yield introcards.width_of(w, ui), w, h


@pytest.mark.parametrize("ui", SCALES)
def test_the_passcode_cards_words_are_whole_and_inside(pg, drawn, ui):
    for width, w, h in widths(ui):
        drawn.clear()
        card, hits = introcards.passcode_card(width, ui)
        assert card.get_width() == width <= w
        words = " ".join(t for t, _i in drawn)
        assert words == f"{introcards.PASSCODE_TITLE} {introcards.PASSCODE_LINE} Number pad", (w, h, ui)
        assert all(card.get_rect().contains(r) for r in hits.values()) and set(hits) == {"pad", "close"}
        assert hits["pad"].h >= round(36 * ui) - 1 and all(i.get_width() <= width - 2 * round(8 * ui) for _t, i in drawn)
        if h > w:
            assert card.get_height() <= h * 0.6, (w, h, ui)


@pytest.mark.parametrize("ui", SCALES)
def test_it_keeps_its_height_and_every_digit_has_a_dot(pg, monkeypatch, ui):
    dots = []
    real = style.circle
    monkeypatch.setattr(style, "circle", lambda d, c: dots.append((d, c)) or real(d, c))
    for width, w, h in widths(ui):
        empty, hits = introcards.passcode_card(width, ui)
        for typed in range(1, 15):
            dots.clear()
            card, now = introcards.passcode_card(width, ui, typed)
            assert card.get_size() == empty.get_size() and now == hits
            n = sum(1 for d, c in dots if c == introcards.WORDS)
            assert n == typed, (w, h, ui, typed)


@pytest.mark.parametrize("ui", SCALES)
def test_all_three_tips_are_whole(pg, drawn, ui):
    for width, w, h in widths(ui):
        drawn.clear()
        card, hits = introcards.tips_card(width, ui)
        words = " ".join(t for t, _i in drawn)
        for _picture, title, line in introcards.TIPS:
            assert title in words and line in words, (w, h, ui, words)
        assert "…" not in words
        assert set(hits) == {"all", "ok", "close"} and all(card.get_rect().contains(r) for r in hits.values())
        rects = list(hits.values())
        assert not any(a.colliderect(b) for i, a in enumerate(rects) for b in rects[i + 1:])
        for key, label in (("ok", "Got it"), ("all", "All")):
            assert hits[key].w >= style.measure(label, round(13 * ui), "semibold") + 2 * round(10 * ui) - 2, (w, h, ui, key)
        if h > w and w >= introcards.NARROW * ui:
            assert card.get_height() <= h - round(44 * ui)


def test_the_tips_pictures_exist():
    for (frame, motion), _t, _l in introcards.TIPS:
        assert frame in style._ICONS and (not motion or motion in style._ICONS)


# -- in the real window ------------------------------------------------------------------------------------------------
def spy_on(monkeypatch, name):
    """The card the window draws, and where (``Motion.draw``)."""
    from phonyscreen import windowcard

    seen = {}
    real, real_draw = getattr(viewer, name), windowcard.Motion.draw

    def card(*a, **k):
        out = real(*a, **k)
        seen["surf"], seen["new"] = out[0], out[1]
        return out

    def draw(self, screen, surf, at, *a):
        if surf is seen.get("surf"):
            seen["hits"], seen["at"] = seen["new"], at
        return real_draw(self, screen, surf, at, *a)

    monkeypatch.setattr(viewer, name, card)
    monkeypatch.setattr(windowcard.Motion, "draw", draw)
    return seen


def press(seen, down, up, touch):
    def place(key):
        return seen["hits"][key].move(seen["at"]).center

    size = pygame.display.get_surface().get_size()
    for kind, key in ((0, down), (1, up)):
        pos = place(key)
        if touch:
            pygame.event.post(pygame.event.Event((pygame.FINGERDOWN, pygame.FINGERUP)[kind], touch_id=1, finger_id=2,
                                                 x=pos[0] / size[0], y=pos[1] / size[1], dx=0.0, dy=0.0))
        else:
            pygame.event.post(pygame.event.Event((pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP)[kind], pos=pos, button=1, touch=False))
        time.sleep(0.15)


@windows_only
@pytest.mark.parametrize("touch", [False, True], ids=["mouse", "finger"])
@pytest.mark.parametrize("key", ["ok", "all", "close"])
def test_the_tips_buttons(monkeypatch, tmp_path, touch, key):
    seen, saved = spy_on(monkeypatch, "tips_card"), []
    pages = []
    real = viewer.setpanel.page_rows
    monkeypatch.setattr(viewer.setpanel, "page_rows", lambda page, info: pages.append(page) or real(page, info))

    def script(m):
        wait_until(lambda: "at" in seen, what="the tips")
        time.sleep(0.3)
        n = len(m.posted)
        press(seen, key, "ok" if key != "ok" else "all", touch)  # slid to another button: nothing
        assert not any(s.get("tips_shown") for s in saved)
        press(seen, key, key, touch)
        wait_until(lambda: any(s.get("tips_shown") for s in saved), what="the tips put away")
        time.sleep(0.4)
        assert ("Input" in pages) == (key == "all")  # All gestures opens them
        assert not [e for _t, e in m.posted[n:] if e[0] == "touch"]

    run_window(monkeypatch, tmp_path, script, saved=saved, cfg={"keys_note_shown": True, "bar_note_shown": True})


@windows_only
@pytest.mark.parametrize("touch", [False, True], ids=["mouse", "finger"])
def test_the_passcode_cards_buttons(monkeypatch, tmp_path, touch):
    card = spy_on(monkeypatch, "passcode_card")

    def script(m, seen):
        click(phone_center())  # wakes it: the card
        wait_until(lambda: "at" in card, what="the passcode card")
        time.sleep(0.3)
        press(card, "pad", "close", touch)  # slid off: nothing
        assert not seen["keypad"]
        press(card, "pad", "pad", touch)
        wait_until(lambda: seen["keypad"], what="the number pad")

    locked_window(monkeypatch, tmp_path, script)


@windows_only
def test_esc_closes_settings_first_then_the_passcode_card(monkeypatch, tmp_path):
    card = spy_on(monkeypatch, "passcode_card")
    real = viewer.setpanel.SettingsPanel.draw
    settings = []
    monkeypatch.setattr(viewer.setpanel.SettingsPanel, "draw", lambda self, *a: settings.append(1) or real(self, *a))

    def esc():
        for t in (pygame.KEYDOWN, pygame.KEYUP):
            pygame.event.post(pygame.event.Event(t, key=pygame.K_ESCAPE, mod=0, unicode="", scancode=41))
        time.sleep(0.4)

    def up():  # drawn again when the window draws its next frame?
        card.pop("at", None)
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        time.sleep(0.4)
        return "at" in card

    def script(m, seen):
        lay = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0)
        click(chrome.bar_rects(lay, chrome.BarState())["settings"].center)
        wait_until(lambda: settings, what="Settings")
        click(phone_center())  # wakes it: the card
        wait_until(lambda: "at" in card, what="the passcode card")
        esc()
        assert up()  # Settings went
        esc()
        assert not up()

    locked_window(monkeypatch, tmp_path, script)
