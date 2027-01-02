"""The app search box: matching (case, accents, Turkish i), order, recent apps, and its keys."""

from __future__ import annotations

import types

import pygame
import pytest

from phonyscreen import appsearch
from phonyscreen.appsearch import App

APPS = [App("com.apple.Preferences", "Settings"), App("com.apple.mobilesafari", "Safari"),
        App("com.example.sesli", "Sesli Kitap"), App("com.apple.DocumentsApp", "Files"),
        App("com.example.islem", "İşlem Merkezi"), App("net.whatsapp.WhatsApp", "WhatsApp"),
        App("com.apple.shortcuts", "Shortcuts"), App("com.example.mail", "Fast Mail")]


def names(apps):
    return [a.name for a in apps]


def test_prefix_then_word_then_anywhere() -> None:
    got = names(appsearch.matches(APPS, "ma"))
    assert got[0] == "Fast Mail"  # a word starts with it
    got = names(appsearch.matches(APPS, "s"))
    assert got[:4] == ["Safari", "Sesli Kitap", "Settings", "Shortcuts"]  # names starting with s, A to Z
    assert "WhatsApp" in got and got.index("WhatsApp") > 3


def test_case_accents_and_turkish_i_are_ignored() -> None:
    assert names(appsearch.matches(APPS, "islem")) == ["İşlem Merkezi"]
    assert names(appsearch.matches(APPS, "İŞLEM")) == ["İşlem Merkezi"]
    assert names(appsearch.matches(APPS, "SAF")) == ["Safari"]
    assert names(appsearch.matches(APPS, "documents")) == ["Files"]  # the bundle id's last part


def test_recent_first() -> None:
    assert names(appsearch.matches(APPS, "s", ["com.apple.Preferences"]))[0] == "Settings"
    empty = names(appsearch.matches(APPS, "", ["com.apple.DocumentsApp", "net.whatsapp.WhatsApp"]))
    assert empty[:2] == ["Files", "WhatsApp"] and len(empty) == len(APPS)


def test_keys() -> None:
    box = appsearch.AppSearch()
    box.type("s")
    box.results(APPS, [])
    assert box.key(pygame.K_DOWN) is None and box.selected == 1
    act = box.key(pygame.K_RETURN)
    assert act == ("launch", App("com.example.sesli", "Sesli Kitap"))
    box.key(pygame.K_BACKSPACE)
    assert box.query == "" and box.selected == 0
    box.type("fast ma")
    box.key(pygame.K_BACKSPACE, ctrl=True)
    assert box.query == "fast"
    assert box.key(pygame.K_ESCAPE) is None and box.query == ""  # Esc clears first
    assert box.key(pygame.K_ESCAPE) == ("close",)  # then closes
    box.type("zzz")
    box.results(APPS, [])
    assert box.key(pygame.K_RETURN) is None  # nothing to open


@pytest.mark.parametrize("ui", [1.0, 1.25, 1.5, 2.25])
@pytest.mark.parametrize("width", [138, 180, 240, 403])
@pytest.mark.parametrize("state, status", [("idle", ""), ("failed", ""), ("ready", ""), ("ready", "Connect your iPhone to see its apps")])
def test_the_words_stay_in_the_box(ui, width, state, status):
    """Known issue #380: in mini mode the grey words ran past the box's right edge."""
    pygame.display.init()
    pygame.font.init()
    w = round(width * ui)
    surf = pygame.Surface((w + 400, round(700 * ui)))
    surf.fill((200, 40, 40))
    screen = pygame.Rect(0, 0, w, surf.get_height())
    s = appsearch.AppSearch()
    s.draw(surf, screen, ui, types.SimpleNamespace(apps=[], icons={}, state=state), [], status)
    edge = w - round(12 * ui)  # the box's right edge
    beside = pygame.surfarray.array3d(surf)[edge + 1:w]
    assert (beside == beside[0, 0]).all()  # only the dimmed picture there
    assert (pygame.surfarray.array3d(surf)[w:] == (200, 40, 40)).all()
