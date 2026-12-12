"""PhonyScreen's shortcut keys (v0.6, owner 2026-12-12): Ctrl + 1 .. 0 and F1 .. F10 do the same, in one order.

1-5 go to a place on the phone (1-4 as in Apple's iPhone Mirroring: Command-1 .. 4), 6-7 are the phone's own
buttons, 8-0 are PhonyScreen's tools. Setting ``shortcut_keys``: "both" (default: Ctrl + numbers and F keys) or
"fkeys" (F keys only: Ctrl + numbers then reach the iPhone as Command + numbers).

The numbers go by the key's position (SDL scancode), not its character: on AZERTY the digits need Shift, and
AltGr + digits on Turkish Q (# $ { [ ] }) are characters, never shortcuts (the window's AltGr check).
Kept outside: F11 / F12 (volume) and the media keys (viewer.PHONE_SHORTCUTS), Ctrl + Space (app search),
Win + Shift + I (tray.py). Dropped (2026-12-12): F3 stats (About > Developer) and F10 = the iPhone's own
screenshot (Ctrl + Shift + 3 reaches the phone as Command + Shift + 3 like any Ctrl combination).
"""

from __future__ import annotations

from typing import Optional

import pygame

# (action, words) for Ctrl + 1 .. 9, 0 and F1 .. F10, in that order
ACTIONS: tuple[tuple[str, str], ...] = (
    ("home", "Home"),
    ("switcher", "App Switcher"),
    ("spotlight", "Spotlight"),
    ("control_center", "Control Center"),
    ("notification_center", "Notification Center"),
    ("siri", "Siri"),
    ("lock", "Lock / wake"),
    ("screenshot", "Screenshot"),
    ("record", "Record"),
    ("mini", "Mini mode"),
)
NAMES = dict(ACTIONS)
NUMBERS = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "0")
# SDL scancodes of the number row, 1 .. 9 then 0 (USB HID order)
DIGIT_SCANCODES = tuple(range(30, 40))
F_KEYS = tuple(getattr(pygame, f"K_F{i}") for i in range(1, 11))
MODES = ("both", "fkeys")
DEFAULT_MODE = "both"


def action_for(key: int, scancode: int, mod: int, mode: str, altgr: bool = False) -> Optional[str]:
    """The action a key press asks for, or None (the key goes on as before)."""
    if key in F_KEYS:
        if mod & pygame.KMOD_ALT:
            return None  # Alt + F4 closes the window
        return ACTIONS[F_KEYS.index(key)][0]
    if mode == "fkeys" or altgr or not mod & pygame.KMOD_CTRL:
        return None
    if mod & (pygame.KMOD_SHIFT | pygame.KMOD_ALT | pygame.KMOD_GUI):
        return None  # Ctrl + Shift + 3: the iPhone's own screenshot, sent on as Command + Shift + 3
    if scancode in DIGIT_SCANCODES:
        return ACTIONS[DIGIT_SCANCODES.index(scancode)][0]
    return None


def index_of(action: str) -> int:
    return [a for a, _ in ACTIONS].index(action)


def key_text(action: str, mode: str, sep: str = " + ") -> str:
    """The keys for ``action`` as shown: "Ctrl + 1, F1" (both) or "F1" (F keys only); "" if it has none."""
    if action not in NAMES:
        return ""
    i = index_of(action)
    f = f"F{i + 1}"
    return f if mode == "fkeys" else f"Ctrl{sep}{NUMBERS[i]}, {f}"


def short_key(action: str, mode: str) -> str:
    """One key, for a tooltip or menu line: "Ctrl+1", or "F1" with F keys only."""
    if action not in NAMES:
        return ""
    i = index_of(action)
    return f"F{i + 1}" if mode == "fkeys" else f"Ctrl+{NUMBERS[i]}"
