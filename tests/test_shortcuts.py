"""The shortcut key table (shortcuts.py, v0.6): Ctrl + 1 .. 0 and F1 .. F10 in one order."""

import pygame

from phonyscreen import chrome, shortcuts

CTRL, SHIFT, ALT = pygame.KMOD_LCTRL, pygame.KMOD_LSHIFT, pygame.KMOD_LALT


def test_numbers_and_f_keys_match():
    for i, (action, _) in enumerate(shortcuts.ACTIONS):
        assert shortcuts.action_for(shortcuts.F_KEYS[i], 0, 0, "both") == action
        assert shortcuts.action_for(0, shortcuts.DIGIT_SCANCODES[i], CTRL, "both") == action
    assert [a for a, _ in shortcuts.ACTIONS][:4] == ["home", "switcher", "spotlight", "control_center"]  # Apple's 1-4


def test_what_is_not_a_shortcut():
    act = shortcuts.action_for
    assert act(pygame.K_F4, 0, ALT, "both") is None  # Alt + F4 closes the window
    assert act(pygame.K_1, 30, 0, "both") is None  # a plain 1 is typed
    assert act(pygame.K_3, 32, CTRL | SHIFT, "both") is None  # Ctrl + Shift + 3: the iPhone's own screenshot
    assert act(pygame.K_3, 32, CTRL | ALT, "both", altgr=True) is None  # AltGr + 3 on Turkish Q: #
    assert act(pygame.K_c, 6, CTRL, "both") is None  # Ctrl + C copies
    assert act(pygame.K_F11, 0, 0, "both") is None  # volume: not in the table
    assert act(pygame.K_1, 30, CTRL, "fkeys") is None  # F keys only: Ctrl + 1 goes to the iPhone
    assert act(pygame.K_F1, 0, 0, "fkeys") == "home"


def test_by_position_not_character():
    assert shortcuts.action_for(pygame.K_AMPERSAND, 30, CTRL, "both") == "home"  # AZERTY's 1 key


def test_labels():
    assert shortcuts.key_text("home", "both") == "Ctrl + 1, F1"
    assert shortcuts.key_text("mini", "both") == "Ctrl + 0, F10"
    assert shortcuts.key_text("mini", "fkeys") == "F10"
    assert shortcuts.short_key("record", "both") == "Ctrl+9"
    assert shortcuts.key_text("nothing", "both") == "" and shortcuts.short_key("nothing", "both") == ""


def test_tooltips_follow_the_setting():
    assert chrome.with_key("Home", "home", "both") == "Home  ·  Ctrl+1"
    assert chrome.with_key("Home", "home", "fkeys") == "Home  ·  F1"
    labels = dict((k, label) for k, label, _ in chrome.menu_items(chrome.BarState()))
    assert labels["control_center"] == "Control Center  ·  Ctrl+4"
    assert labels["notification_center"] == "Notification Center  ·  Ctrl+5"
    assert labels["screenshot"] == "Screenshot  ·  Ctrl+8"
