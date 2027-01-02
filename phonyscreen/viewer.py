"""PhonyScreen viewer: shows and controls an iPhone (iOS 27+) in a Windows window.

Reuses pymobiledevice3's own iOS 27 screen stream (keyframe recovery,
touch / keyboard / button HID) and replaces only the display side:

  * HEVC decoded in software with libavcodec (PyAV), slice-threaded
  * frames scaled to window size INSIDE the decoder (cheap), and only the
    newest frame is converted -- stale frames are skipped, so lag can't pile up
  * drawn straight into a window (no browser, no VNC hop)
  * watchdog restarts the video stream when it stops (e.g. phone locked)

Usually started by the PhonyScreen launcher, which sets up the tunnel first.
Standalone: needs `pymobiledevice3 remote tunneld` running, or --rsd HOST PORT.

Controls (window focused):
  click / drag ........ tap / swipe (up from the bottom edge: Home; up and hold: App Switcher)
  type ................ keyboard input (ç ş ğ, @ # { } ...: pasted through the phone's clipboard)
  right-click ......... touch and hold (Settings > Input: or Home)
  Ctrl + 1 .. 0, F1 .. F10: shortcuts.py (Home, App Switcher, Spotlight, ...)
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import pygame

from pymobiledevice3.remote.core_device import vnc_server as vs

from phonyscreen import capture, chrome, clipnote, dropfile, logsetup, logwords, minimize, models, sizing, style, winwindow
from phonyscreen import taskbar, updatecard, updater
from phonyscreen import __version__
from phonyscreen import connectproblem, idlepause, inputdevices, pillfade, shortcuts, starttime, support, tileanim
from phonyscreen import damaged, failcard, instances, introcards, phoneshape, pillcatch, secondstart, shortmsg, steam, uianim, windowcard
from phonyscreen.introcards import passcode_card, tips_card
from phonyscreen import report as problem_report
from phonyscreen import volume as volumemod
from phonyscreen import shadow as shadowmod
from phonyscreen.inputs import (  # moved out of this file; still importable from here
    HOME_BUTTON, SCROLL_MAX, SCROLL_MIN, BezelDrag, FingerTracker, PadBridge, PinchGesture, ScrollGesture, SystemSwipe,
    TypedText, bezel_width, in_pad_home_zone, in_pad_top_zone, on_bezel, on_bottom_frame, phone_pt_per_px, scroll_factor,
    scroll_gain, set_phone_origin_y, shown_rotation, snap_to_edges, next_turn, text_input_events, touchpad_up_sign,
    window_to_picture)
from phonyscreen.mirror import (  # moved out of this file; still importable from here
    DEV, KEY_FOR_CHAR, NEWFRAME, LeanMirror, Stats, describe, reconnect_stuck, run_backend, stuck_problem)
from phonyscreen.overlays import (  # moved out of this file; still importable from here
    SOUND_RECENT, _OVERLAYS, BlackWithSound, app_icon, cached_overlay, draw_camera_on,
    connecting_background, draw_connecting, draw_plug_in, draw_drag_hint, draw_hello, draw_keypad, draw_paused, drop_card, report_card, draw_locked, draw_protected, draw_reconnect_failed,
    draw_reconnecting, keypad_layout, privacy_blur,
    support_card)
from phonyscreen.placement import (  # moved out of this file; still importable from here
    CORNERS, apply_window_shape, corner_position, nearest_corner, pointer_in_window,
    saved_position, screen_radius, set_always_on_top, start_window_drag, whole_pixels,
    window_position)
from phonyscreen import panel as setpanel
from phonyscreen import appsearch, dragout, photopanel, photos, qrcard, qrscan
from phonyscreen import gesturelab as lab
from phonyscreen import touch as tc

logger = logging.getLogger("phonyscreen.viewer")

HOME_SWIPE_EDGE = tc.HOME_SWIPE_EDGE
HOME_SWIPE_DISTANCE = tc.HOME_SWIPE_DISTANCE
HOME_SWIPE_PAUSE = tc.HOME_SWIPE_PAUSE
OPEN_WAIT = 120.0  # a clicked notification waits this long for the iPhone to be unlocked, then its app opens
TRAY_EVENT = pygame.USEREVENT + 2  # the tray icon or the hotkey: event.action = click / toggle / show / hide / mini / quit / cards
SESSION_EVENT = pygame.USEREVENT + 3  # Windows locked / unlocked (session.py): event.change = "lock" / "unlock"
HELLO_EVENT = pygame.USEREVENT + 4  # Windows Hello answered (hello.py): event.kind = "verify" / "available", event.result
DROP_EVENT = pygame.USEREVENT + 5  # files dragged over the window (dropin.py): event.kind = enter / leave / drop
DROP_CARD_SECONDS = 90.0  # the card after a drop goes away by itself after this long
REPORT_CARD_SECONDS = 600.0  # the card after Report an issue: time to fill in the form and come back to it
QR_COPIED = 2.0  # s: the QR card's Copy reads "Copied"
RETRY_FEEDBACK = 2.0  # s: "Couldn't reconnect"'s Try again reads "Searching…" this long after a click (#240)


def report_card_width(w: int, ui: float) -> int:
    """The report card's width on a phone picture ``w`` px wide."""
    return w - 2 * max(1, round((6 if w < failcard.NARROW * ui else 12) * ui))


def report_card_place(screen_rect: pygame.Rect, size: tuple[int, int], avoid: Any, ui: float,
                      keep: Any = ()) -> tuple[int, int]:
    """Where the report card goes: near the bottom of the phone (the drop card's place), or near the top when there
    it would cover one of ``avoid`` or ``keep`` (the "Couldn't connect" screen's buttons, and its warning mark and
    explanation; UX review of #228, the screen where people most need to report). At the top it keeps a gap above
    ``keep``, moving up as far as the phone's rounded corners allow."""
    def px(v: float) -> int:
        return max(1, round(v * ui))

    x = screen_rect.centerx - size[0] // 2
    y = screen_rect.bottom - size[1] - max(px(40), int(screen_rect.h * 0.06))  # above the home bar
    y = max(y, screen_rect.y + (screen_rect.h - size[1]) // 2)  # (no room for that on the smallest phone: the middle)
    blocked = list(avoid) + list(keep)
    if any(pygame.Rect(x, y, *size).colliderect(r) for r in blocked):
        y = screen_rect.y + max(px(52), int(screen_rect.h * 0.07))
        tops = [r.top for r in keep]
        if tops:  # a clear gap above the warning mark (UX review: a few px read as one object)
            y = max(screen_rect.y + px(24), min(y, min(tops) - px(20) - size[1]))
    return x, y
FILES_APP = "com.apple.DocumentsApp"  # the iPhone's Files app (CoreDevice opens system apps too: appsearch.py)
TRAY_RESUME_AFTER = 0.5  # s: back from the tray (Pause while hidden on), the window lands and settles before the
# phone's picture and sound start again, which also lights the iPhone's screen (owner 2026-12-14: it felt off at once)
SHADOW_FADE_OUT = 0.08  # s: the window's shadow fades as a resize morph starts (it popped off and on: owner 2026-12-14)
SHADOW_FADE_IN = 0.12  # s: and back as the window lands, or comes back from the taskbar
# Phone size clicked: the resize waits until the choice's thumb has glided there (it's within 1 % at 0.2 s), or
# the resize morph's picture shows the thumb on the old size and the glide never shows (owner 2026-12-18)
SIZE_AFTER_GLIDE = 0.2
PILL_POLL = 25  # ms: the pointer's place while the pill has faded (it isn't our window there: no events). Was 60;
# a click 0.05 s after the pointer arrived missed it (owner 2026-12-18: such a click must reach PhonyScreen)
FADE_PACE = 1 / 30  # s: a whole panel cross-fading (a theme change) draws at most this often (phone check 2026-12-18)


def hover_rects(keys: Sequence[Optional[str]], hits_before: dict, hits_now: dict, tips: Sequence[Any],
                panel: pygame.Rect) -> list[pygame.Rect]:
    """Where a panel's picture changes when only its hover or a press moves (roadmap 10b): the items those keys
    name, before and now, and a picture's words (``tips``), in the panel's own px. Gesture tiles are left out: their
    frames fade in by themselves (tileanim.HOVER_IN)."""
    out = []
    for key in keys:
        if not key or key.startswith("tile:"):
            continue
        for hits in (hits_before, hits_now):
            r = hits.get(key)
            if r is not None:
                out.append(pygame.Rect(r).move(-panel.x, -panel.y))
    out += [pygame.Rect(t).move(-panel.x, -panel.y) for t in tips if t is not None]
    return out
# pill and "⋯" menu items that act on the phone: while Windows Hello covers it (v0.7 R13) they ask first
HELLO_PHONE_HITS = ("home", "switcher", "keypad", "photos", "screenshot", "record", "apps", "control_center",
                    "notification_center")
# what counts as using PhonyScreen (Pause when idle, v0.7 R14)
HELD_INPUT = (pygame.KEYDOWN, pygame.KEYUP, pygame.TEXTINPUT, pygame.MOUSEBUTTONDOWN, pygame.MOUSEWHEEL, pygame.FINGERDOWN,
              pygame.DROPBEGIN, pygame.DROPFILE, pygame.DROPCOMPLETE)  # (not the releases: nothing may stay held)
IDLE_INPUT = (pygame.KEYDOWN, pygame.KEYUP, pygame.TEXTINPUT, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP,
              pygame.MOUSEMOTION, pygame.MOUSEWHEEL, pygame.FINGERDOWN, pygame.FINGERMOTION, pygame.FINGERUP,
              pygame.DROPFILE)
# A click on the tray icon gives the taskbar the foreground before we hear of it: the window counts as in front if
# it had the focus this long before the click
TRAY_CLICK_FOCUS = 1.5

# pygame key -> X11 keysym for keys without a printable character.
SPECIAL_KEYSYMS = {
    pygame.K_BACKSPACE: 0xFF08, pygame.K_TAB: 0xFF09, pygame.K_RETURN: 0xFF0D,
    pygame.K_KP_ENTER: 0xFF8D, pygame.K_LEFT: 0xFF51, pygame.K_UP: 0xFF52,
    pygame.K_RIGHT: 0xFF53, pygame.K_DOWN: 0xFF54, pygame.K_DELETE: 0xFFFF,
    pygame.K_HOME: 0xFF50, pygame.K_END: 0xFF57, pygame.K_PAGEUP: 0xFF55,
    pygame.K_PAGEDOWN: 0xFF56, pygame.K_ESCAPE: 0xFF1B,  # Esc goes to the phone (it never quits PhonyScreen)
}
MODIFIER_KEYSYMS = {
    pygame.K_LSHIFT: 0xFFE1, pygame.K_RSHIFT: 0xFFE2,
}
CMD_KEYSYM = 0xFFEB  # Super_L -> the iPhone's Command key
PRIVATE_TYPE_MAX = 1000  # characters: a private copy longer than this isn't typed


def keyable_text(text: str) -> Optional[str]:
    """A private Windows copy as the virtual keyboard can type it (printable ASCII, Tab, Return; Windows'
    line ends folded), or None when it holds anything else (ç, emoji: those only paste)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > PRIVATE_TYPE_MAX or any(not (0x20 <= ord(c) <= 0x7E or c in KEY_FOR_CHAR) for c in text):
        return None
    return text
SHIFT_KEYSYM = 0xFFE1
# Keys for the phone itself (v0.2). Buttons are Consumer-page usages through the same path as Home.
BTN_PLAY_PAUSE, BTN_NEXT_TRACK, BTN_PREV_TRACK = (0x0C, 0xCD), (0x0C, 0xB5), (0x0C, 0xB6)
SIRI_HOLD = 1.0  # Siri's button starts listening only when held about this long
# right-click = touch and hold (R10): the finger stays down at least this long, so a quick click opens the menu;
# iOS opens context menus and Home Screen quick actions after ~0.5 s and starts editing the Home Screen ~1 s later
LONG_PRESS = 0.6
_SDLK = 1 << 30  # SDL keycodes of keys without a character: scancode | this (pygame names none of the media keys)
K_MEDIA_NEXT, K_MEDIA_PREV, K_MEDIA_PLAY = _SDLK | 258, _SDLK | 259, _SDLK | 261


def _chord(*keysyms: int) -> list[tuple[Any, ...]]:
    """Keys pressed in order and let go in reverse, as input events."""
    return [("key", True, k) for k in keysyms] + [("key", False, k) for k in reversed(keysyms)]


# What the phone gets for PhonyScreen's shortcut keys (shortcuts.py: Ctrl + 1 .. 0 = F1 .. F10)
SHORTCUT_EVENTS: dict[str, list[tuple[Any, ...]]] = {
    "home": [("button", vs._BTN_HOME)],
    "switcher": [("app_switcher",)],
    "spotlight": _chord(CMD_KEYSYM, 0x20),  # Cmd+Space, as on a hardware keyboard
    "control_center": [("swipe_down", 0.9)],  # down from the top right
    "notification_center": [("swipe_down", 0.2)],  # down from the top left
    "siri": [("button", vs._BTN_SIRI, 0, SIRI_HOLD)],
    "lock": [("button", vs._BTN_LOCK)],
}
# Keys outside that map (F11 / F12 and the media keys)
PHONE_SHORTCUTS: dict[int, tuple[str, list[tuple[Any, ...]]]] = {
    pygame.K_F11: ("volume down", [("button", vs._BTN_VOL_DOWN)]),
    pygame.K_F12: ("volume up", [("button", vs._BTN_VOL_UP)]),
    K_MEDIA_PLAY: ("play / pause", [("button", BTN_PLAY_PAUSE)]),
    K_MEDIA_NEXT: ("next track", [("button", BTN_NEXT_TRACK)]),
    K_MEDIA_PREV: ("previous track", [("button", BTN_PREV_TRACK)]),
}
MODIFIER_KEYS = {pygame.K_LCTRL, pygame.K_RCTRL, pygame.K_LALT, pygame.K_RALT, pygame.K_LSHIFT, pygame.K_RSHIFT, pygame.K_MODE}


def setup_command() -> list[str]:
    """This PhonyScreen with ``setup``: its setup window, then the connection, also when it's closed with its x (``--back``:
    launcher.cmd_setup)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "setup", "--back"]
    return [sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "phonyscreen.py"),
            "setup", "--back"]


# Mute is a toggle, and the phone can't be asked whether it is muted, so PhonyScreen must always
# know what it did. 2026-12-01: a window closed without its unmute press reaching the phone; the next
# launch assumed an unmuted phone, so its "mute" press unmuted it (sound from both, louder on the
# phone) and its "unmute" press muted it. Now: a press counts only once it was sent, and whether we
# left the phone muted is saved in config.json ("phone_muted": the phone's UDID) for the next launch.


# -- window chrome -----------------------------------------------------------------
BEZEL_COLOR = (12, 12, 14)
BEZEL_BAND = (64, 64, 70)  # thin outer edge, like a phone's metal band
# The locked-phone view follows the phone's own backlight state when it reports one (LeanMirror.backlight).
# The stream pauses for a few seconds now and then while the phone is in use, so missing video alone
# isn't "locked":
WAIT_SECONDS = 10.0  # screen on but no video this long -> "Waiting for your iPhone"
IDLE_SECONDS = 5.0  # backlight unknown: no video this long -> locked-phone view
BLACK_SECONDS = 2.0  # backlight unknown: only pure-black frames this long -> screen off -> locked-phone view
DARK_LEVEL = 14  # average byte value below which a frame counts as "screen off"
DEFAULT_SETTINGS = {
    # size: share of the monitor's height for a free size; size_mode: small / medium / large / actual /
    # fit, or "" for the free size (sizing.py; a saved sharp<k> of v0.2.1 and older is mapped on load)
    "size": 0.70, "size_mode": "medium", "scroll": 0.45, "pinch_speed": 0.5, "sound": True, "mute_phone": True,
    "pc_volume": 1.0,  # PhonyScreen's own volume, 0..1 in 16 steps (v0.6 R18)
    "clipboard": True, "on_top": False, "stats": False,
    "smooth_picture": True,  # the picture buffer (pacing.py); "picture_buffer" in its first test build, off then
    # Settings > Input shows these inputs: None = the ones this PC has (owner 2026-12-10), else the ones picked
    "shortcut_inputs": None,
    # Ctrl + 1 .. 0 and F1 .. F10 ("both"), or F keys only ("fkeys": Ctrl + numbers go to the iPhone); shortcuts.py
    "shortcut_keys": shortcuts.DEFAULT_MODE,
    # Lock the iPhone when... (v0.6 R12; the video stream keeps it awake, so a session left it unlocked)
    "lock_on_windows_lock": True, "lock_on_quit": True,
    "right_click": "hold",  # touch and hold at the pointer (like Apple's Control-click), or "home" (before v0.6)
    "middle_click_lock": False,  # middle-click locks / wakes the iPhone (before v0.6 always on)
    "tray_effect": "off",  # hiding in the tray: off / scale / genie into the tray icon (minimize is Windows' own)
    "mini_size": sizing.MINI_SHARE,  # mini mode's phone: share of the monitor's height (Settings > Tray and mini mode)
    "mini_snap": True,  # mini mode sits in a corner of the screen (dropped elsewhere: moves to the nearest one)
    # the pill fades away when the pointer leaves the top of the phone (v0.7 R7; pillfade.py): "off", "mini" (in mini
    # mode only, the default since v0.7.3: the case it was built for; review 2, N5) or "always". Until v0.7.3 the
    # switch "pill_autohide" (off by default), mapped in load_settings: on = "always", off = "mini"
    "hide_bar": "mini",
    "hello": False,  # Windows Hello before the iPhone's screen shows: at start and back from the tray (v0.7 R13)
    # no input this many minutes ("off" = never): picture and sound stop, a click resumes (v0.7 R14; idlepause.py)
    "idle_pause": idlepause.DEFAULT, "lock_on_idle": False,
    # hidden in the tray: keep mirroring ("mirror"), "pause" (no picture or sound from the phone, the connection stays;
    # owner 2026-12-09: optional), or "lock" (pause and lock the iPhone). One row since v0.7.3 (review 2, N3): until
    # then two switches, "tray_pause" and "lock_on_hide" (mapped in load_settings)
    "when_hidden": "mirror",
    "close_to_tray": True,  # the window's close button hides PhonyScreen in the tray (Alt+F4 and the tray's Quit quit)
    "usb_only": False,  # only the USB cable, nothing over Wi-Fi (0.9.0, #282; launcher.Tunnels.set_cable_only)
    "autostart": False,  # start with Windows (a scheduled task; autostart.py); mirrors the task, checked at start
    "theme": "system",  # "system" = like Windows' light / dark app mode, or "dark" / "light" (Settings > General)
    "auto_update": True,  # check GitHub for a new version about once a day (installing always needs a click)
    "photos_format": "jpg",  # Photos panel: HEIC photos copied out as JPG (owner 2026-12-10), or "original"
    "qr_codes": True,  # a chip over a QR code in the picture: Open link / Copy (owner 2026-12-10)
    # iPhone notifications and calls over Bluetooth (v0.4; notify.py, Settings > Notifications)
    "notify": True, "notify_calls": True, "notify_text": True, "notify_sound": False,
    "notify_front": "show",  # while the window is in front: "show" / "hide" (the mirror shows them too)
    "notify_as": "cards",  # messages: PhonyScreen's cards, or "windows" = Windows' own notifications (0.9.0; calls too since 0.9.2)
    "notify_corner": "top",  # the cards: top right (owner 2026-12-10) or bottom right (v0.6 R16)
    "notify_clear_phone": False,  # dismissing one here clears it on the phone
    "notify_list": True,  # a silent copy of each in Windows' notification list (owner 2026-12-10)
}


def draw_bezel(screen: pygame.Surface, y0: int, w: int, h: int, b: int, ui: float = 1.0) -> None:
    """The phone frame, drawn over the picture's square corners; the window shape is its outline.
    No home bar of our own on it: iOS shows its own at the bottom of the screen."""

    def build(s: pygame.Surface) -> None:
        r, k = screen_radius(w, h), shadowmod.band(ui)
        s.fill(BEZEL_BAND)  # also outside the curve: the window's shape cuts that away, and the shadow window draws the
        # pixels the curve cuts through in the same colour (shadow.py), as does the window's picture in an animation
        frame = phoneshape.mask(w, h, r, b - k).copy()  # the frame inside its metal band, a whole number of pixels wide
        frame.fill(BEZEL_COLOR, special_flags=pygame.BLEND_RGB_MIN)
        s.blit(frame, (k, k))
        opening = phoneshape.mask(w, h, r).copy()
        opening.fill((0, 0, 0), special_flags=pygame.BLEND_RGB_MIN)
        s.blit(opening, (b, b), special_flags=pygame.BLEND_RGBA_SUB)  # the screen cut out (soft at the curve)

    screen.blit(cached_overlay(("bezel", w, h, b, round(screen_radius(w, h), 1), ui), w + 2 * b, h + 2 * b, build), (0, y0))


def running_as_admin() -> bool:
    """This process has administrator rights (a zip copy; the installed copy runs without them)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        shell32 = ctypes.WinDLL("shell32")
        shell32.IsUserAnAdmin.restype = ctypes.c_int
        shell32.IsUserAnAdmin.argtypes = []
        return bool(shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 - as admin: keep the drop that works there
        return True


def frame_is_dark(data: bytes) -> bool:
    sample = data[:: max(1, len(data) // 600)]
    return (sum(sample) / max(1, len(sample))) < DARK_LEVEL


def frame_is_black(data: bytes) -> bool:
    """Screen off: a locked iPhone keeps streaming, but every pixel is (almost) pure black.
    Strict on purpose: dark mode, dark wallpapers and the lock screen are never this black."""
    sample = data[:: max(1, len(data) // 4000)]
    return max(sample, default=0) <= 24 and (sum(sample) / max(1, len(sample))) < 3


PASSCODE_IDLE = 8.0  # seconds after which iOS has probably left the passcode screen
QR_GUARD = 0.5  # seconds a QR card takes no press after it changed to another code under the pointer
QR_HELD_MOST = 10.0  # seconds at most a held button keeps the QR card as it was
PASS_CARD_SECONDS = 60.0  # the passcode card goes away by itself after this long without a digit


WHEN_HIDDEN = ("mirror", "pause", "lock")  # setting "when_hidden" (Settings › Privacy)
HIDE_BAR = ("off", "mini", "always")  # setting "hide_bar" (Settings › General)
BAR_NOTE = "The bar hides in mini mode. Point at the top of the phone to bring it back."  # once (config bar_note_shown)


def bar_hides(settings: dict, mini: bool) -> bool:
    """The pill fades away (pillfade.py): "Always", or "In mini mode" while in mini mode."""
    return settings.get("hide_bar") == "always" or (settings.get("hide_bar") == "mini" and mini)


def pauses_when_hidden(settings: dict) -> bool:
    """Hidden in the tray, the phone's picture and sound stop ("Pause" or "Lock" in Settings › Privacy)."""
    return settings.get("when_hidden") in ("pause", "lock")


def load_settings(saved: Optional[dict]) -> dict:
    saved = dict(saved or {})
    if "scroll" not in saved and "scroll_speed" in saved:  # older builds stored the raw factor
        old = float(saved.pop("scroll_speed"))
        saved["scroll"] = round(min(1.0, max(0.0, (old - SCROLL_MIN) / (SCROLL_MAX - SCROLL_MIN))) / 0.05) * 0.05
    saved.pop("scroll_speed", None)
    if "pinch_speed" in saved:  # the slider spans 0.1-0.9 since 2026-12-10 (normal 0.5 in its middle); it was 0.1-2.0
        saved["pinch_speed"] = min(0.9, max(0.1, float(saved["pinch_speed"])))
    if saved.get("tray_effect") not in (None, *minimize.EFFECTS):
        saved["tray_effect"] = "off"
    if saved.get("shortcut_inputs") is not None:
        saved["shortcut_inputs"] = list(setpanel.shortcut_inputs(saved["shortcut_inputs"]))
    if saved.get("size_mode") in sizing.OLD_SHARP:  # the Sharp row is gone (2026-12-10)
        saved["size_mode"] = sizing.OLD_SHARP[saved["size_mode"]]
    if "hide_bar" not in saved and "pill_autohide" in saved:  # a switch until v0.7.3: off becomes the new default
        saved["hide_bar"] = "always" if saved.get("pill_autohide") else "mini"
    if saved.get("hide_bar") not in (None, *HIDE_BAR):
        saved["hide_bar"] = DEFAULT_SETTINGS["hide_bar"]
    if "when_hidden" not in saved and ("tray_pause" in saved or "lock_on_hide" in saved):  # two switches until v0.7.3
        saved["when_hidden"] = ("lock" if saved.get("lock_on_hide") else "pause" if saved.get("tray_pause") else "mirror")
    if saved.get("when_hidden") not in (None, *WHEN_HIDDEN):
        saved["when_hidden"] = DEFAULT_SETTINGS["when_hidden"]
    return {**DEFAULT_SETTINGS, **{k: v for k, v in saved.items() if k in DEFAULT_SETTINGS}}


PAD_SCREENS = 1.0  # a two-finger stroke across the whole touchpad height moves the content one phone screen (at 1x)


def main(
    argv: Optional[list[str]] = None,
    prepare: Optional[Callable[[Callable[[str], None]], Optional[tuple[str, int]]]] = None,
) -> int:
    """Open the viewer. ``prepare(set_status)`` (from the launcher) runs first in the background and
    may return an ``(host, port)`` tunnel address; its progress and errors show in the window."""
    from phonyscreen import lockdowntls
    from phonyscreen.config import load_config, update_config

    lockdowntls.install()  # standalone runs too (--userspace-wifi): over the network, only the paired iPhone
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--height", type=int, default=0, help="phone height in pixels (default: remembered, or ~85%% of screen)")
    parser.add_argument(
        "--rsd", nargs=2, metavar=("HOST", "PORT"),
        help="use this tunnel instead of tunneld (the --rsd HOST PORT printed by `lockdown start-tunnel`)",
    )
    parser.add_argument("--stats", action="store_true", help="show the stats overlay at start (Settings > About > Show stats)")
    parser.add_argument("--userspace", action="store_true",
                        help="connect over pymobiledevice3's in-process tunnel (no admin rights; for development)")
    parser.add_argument("--userspace-wifi", metavar="IP", help=argparse.SUPPRESS)  # dev: in-process tunnel over Wi-Fi
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--lab", action="store_true", help=argparse.SUPPRESS)  # gesture lab (launcher: gesturelab)
    args = parser.parse_args(argv)
    logsetup.setup(args.verbose, role="viewer")  # usually done by the launcher already; then this only adds -v

    winwindow.make_dpi_aware()  # real pixels, not Windows-scaled blur (usually done by the launcher already)

    cfg = load_config()
    # the shortcut keys changed in v0.6 (shortcuts.py): say so once to someone who used the old ones
    keys_note = not cfg.get("keys_note_shown")
    # the first time the bar fades in mini mode, a note says how to get it back (v0.7.3: fading there is the new
    # default, and in mini mode the bar is the visible way back to the full window); new users too
    bar_note = not cfg.get("bar_note_shown")
    if keys_note and not cfg.get("udid"):  # a first run: nothing to unlearn
        update_config(keys_note_shown=True)
        keys_note = False
    tips_on = not cfg.get("tips_shown")  # the first session's tips (v0.6 R22), until "Got it" or ×
    tips_hits: dict[str, pygame.Rect] = {}
    # the one-time support card (support.py): due now, shown in this session only; counted once a picture came
    support_on = support.due(cfg, time.time())
    support_hits: dict[str, pygame.Rect] = {}
    # the coffee icons' steam on hover (roadmap 10b, steam.py): Settings › About's button and the card's
    steam_about, steam_card = steam.Steam(minimize.animations_enabled), steam.Steam(minimize.animations_enabled)
    card_icon: dict = {}  # the card's icon as last drawn: centre, size, colour (window px), the card and where
    support_counted = False
    # files dragged over the window and the card after a drop (v0.7 R17): "hint" = dropin.Hint while over it,
    # "card" = {"kind", "lines", "opened", "until"} after a drop reached the phone
    drop_state: dict[str, Any] = {"hint": None, "card": None}
    report_state: dict[str, Any] = {"card": None}  # after Report an issue: {"path", "rows", "facts", "until"}
    report_hits: dict[str, pygame.Rect] = {}
    drop_card_hits: dict[str, pygame.Rect] = {}
    mini = bool(cfg.get("mini")) and not args.height  # closed in mini mode: open in it again
    normal_pos = saved_position(cfg.get("window_pos"))  # where the full-size window goes
    mini_pos = saved_position(cfg.get("mini_pos"))  # where mini mode goes (None: bottom-right corner)
    pos = mini_pos if mini else normal_pos
    if pos is not None:
        os.environ["SDL_VIDEO_WINDOW_POS"] = f"{pos[0]},{pos[1]}"
    os.environ.setdefault("SDL_TOUCH_MOUSE_EVENTS", "0")  # touchscreen handled as real fingers
    winwindow.sdl_click_through()  # the first click on the inactive window counts (a button, a tap)

    style.init_pygame()  # (not pygame.init: no sound device for pygame's mixer)
    info = pygame.display.Info()
    screen_wh = (info.current_w if info.current_w > 0 else 1920, info.current_h if info.current_h > 0 else 1080)
    settings = load_settings(cfg.get("settings"))
    style.set_theme(style.resolve(settings.get("theme")))
    _OVERLAYS.clear()
    if args.lab:
        lab.start(settings)
    if sys.platform == "win32" and not getattr(sys, "frozen", False):
        # A taskbar button of our own with our icon (else it joins Python's): the minimize animation
        # finds it. Not for the .exe: it already has our icon, and its pinned shortcut must match it.
        with contextlib.suppress(Exception):
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Froglead.PhonyScreen")
    # A first window to learn the monitor (DPI, work area), then the real size
    screen = pygame.display.set_mode((400, 800), pygame.NOFRAME)
    pygame.display.set_caption("PhonyScreen")
    with contextlib.suppress(Exception):
        pygame.display.set_icon(app_icon(64))
    hwnd: Optional[int] = None
    with contextlib.suppress(Exception):
        hwnd = pygame.display.get_wm_info()["window"]
    ui = winwindow.ui_scale(hwnd)

    # the iPhone's picture as the last connection had it: the window's shape while there is none (disconnected,
    # connecting, connected again but paused; owner 2026-12-23)
    last_shape: dict[str, Any] = {"geometry": None, "rot": 0}

    def room() -> tuple[int, int, Optional[int]]:
        """(phone heights that fit, the phone's full height in px, Actual size) on the window's monitor."""
        wa = winwindow.work_area(hwnd, screen_wh)
        work_h = wa[3] - wa[1]
        bz_guess = bezel_width(int(work_h * 0.33), work_h)
        avail = sizing.available(work_h, chrome.sizing_room(ui), bz_guess)  # (the window fits it: ``layout_of``)
        g = box.get("mirror").frame_geometry if box.get("mirror") is not None else last_shape["geometry"]
        content_h = int(g[3]) if g else models.display()[1]
        return avail, content_h, sizing.actual_height(winwindow.raw_dpi(hwnd), models.display())

    def size_from_settings() -> int:
        avail, content_h, actual = room()
        return sizing.target_height(str(settings.get("size_mode", "")), float(settings["size"]), content_h, avail, actual)

    def mini_size() -> int:
        wa = winwindow.work_area(hwnd, screen_wh)
        return sizing.mini_height(wa[3] - wa[1], room()[0], ui, float(settings.get("mini_size", sizing.MINI_SHARE)))

    def wanted_height() -> int:
        """The phone height for the current mode: mini mode's, or the size setting's."""
        return mini_size() if mini else size_from_settings()

    def layout_of(picture: tuple[int, int], frame: int, panel_open: bool = False) -> chrome.Layout:
        """The window's layout; where the bar is a few px too tall for this monitor, the gap above the phone and then
        the bar give them (owner 2026-12-22: no screen loses a sharp size to the taller bar)."""
        wa = winwindow.work_area(hwnd, screen_wh)
        return chrome.compute(picture, frame, ui, panel_open, mini=mini,
                              squeezed=0 if mini else chrome.squeeze(picture, frame, ui, wa[3] - wa[1]))

    hello_up = {"on": False}  # Windows Hello's dialog is up: our window stays behind it

    def on_top_now() -> bool:
        return (mini or bool(settings["on_top"])) and not hello_up["on"]

    box: dict[str, Any] = {}
    target_h = args.height or (mini_size() if mini else max(sizing.min_height(ui), size_from_settings()))
    placeholder = (int(target_h * 0.46), target_h)
    bz = bezel_width(*placeholder)  # the frame around the screen; the picture sits at (bz, y0 + bz)
    lay = layout_of(placeholder, bz)
    set_phone_origin_y(lay.y0)
    y0 = lay.y0
    win_size = lay.size
    screen = pygame.display.set_mode(win_size, pygame.NOFRAME)
    apply_window_shape(lay)
    set_always_on_top(on_top_now())
    with contextlib.suppress(Exception):  # drops from Explorer, although we run as admin
        winwindow.allow_drops(pygame.display.get_wm_info()["window"])
        winwindow.hold_ready(pygame.display.get_wm_info()["window"])
    # files dragged over the window: "Drop to send to iPhone" (v0.7 R17; dropin.py). Not as admin: Explorer can't
    # reach an elevated window's OLE drop target, and registering one would take away the WM_DROPFILES drop
    drop_target = None
    if hwnd and sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_DROP_TARGET") and not running_as_admin():
        from phonyscreen import dropin

        def drop_event(kind: str, value: Any) -> None:
            with contextlib.suppress(Exception):
                pygame.event.post(pygame.event.Event(DROP_EVENT, kind=kind, value=value))

        drop_target = dropin.DropTargetThread(hwnd, drop_event)
        if not drop_target.start():
            drop_target = None
    minimizer = minimize.Minimizer(str(settings.get("tray_effect", "off")))
    waiter = winwindow.EventWaiter()  # the loop's wait for events (optimizations, 2026-12-11)
    minimizer.attach(hwnd)  # Windows' own minimize animation
    pill_scene: dict[str, Any] = {}  # the pill's running fade (gpuanim.PillScene)

    def pill_shape(with_bar: bool) -> None:
        apply_window_shape(lay, bar=with_bar)
        box["pill_redraw"] = True

    def pill_play(vis: Any, duration: float) -> bool:
        """The pill's fade in an overlay (GPU); False = none (it appears / goes at once)."""
        wr = winwindow.window_rect(hwnd)
        if wr is None or wr[0] < -30000 or not minimize.animations_enabled() or not minimize.use_gpu():
            return False
        try:
            surf = pygame.Surface(lay.bar.bottomright)  # the pill as the window draws it, over black, cut to its shape
            hover, bar.hover = bar.hover, None
            chrome.draw_bar(surf, lay, bar)
            bar.hover = hover
            pic = surf.subsurface(lay.bar).convert_alpha()
            pic.blit(style.round_rect(lay.bar.w, lay.bar.h, lay.bar.h / 2, (255, 255, 255)), (0, 0),
                     special_flags=pygame.BLEND_RGBA_MIN)
            sc = minimize.gpuanim.PillScene(pic.premul_alpha(), (wr[0] + lay.bar.x, wr[1] + lay.bar.y, lay.bar.w,
                                                                 lay.bar.h), vis, duration, ui)
        except Exception as e:
            logger.info("pill fade unavailable (%s): at once", e)
            return False
        logger.debug("pill fade: built in %s ms (window, picture, motion, commit)", getattr(sc, "timing", None))
        old, pill_scene["scene"] = pill_scene.get("scene"), sc
        if old is not None:  # replaced mid-way: it goes once the new one is surely on screen (nothing waits here)
            pill_scene.setdefault("retired", []).append((old, time.perf_counter() + 0.1))
        return True

    def pill_stop() -> None:
        sc = pill_scene.pop("scene", None)
        if sc is not None:
            sc.close()

    def pill_retire(now: float) -> None:
        keep = []
        for sc, at in pill_scene.get("retired", []):
            if now >= at:
                sc.close()
            else:
                keep.append((sc, at))
        pill_scene["retired"] = keep

    pill_fader = pillfade.Fader(pill_shape, pill_play, pill_stop)

    def pill_mouse(kind: str, sx: int, sy: int) -> None:
        """A press on the pill while it fades (pillcatch.py): PhonyScreen in front, the pill back at once, and the
        press, moves and release handed on as the window's own (the button acts on release, as always)."""
        pos = winwindow.screen_to_client(hwnd, sx, sy)
        if pos is None:
            return
        if kind == "down":
            logger.info("pill: a click while it faded, caught (state %s)", pill_fader.state)
            pill_fader.show_now()
            box["pill_redraw"] = True
            if not hello_up["on"]:
                winwindow.bring_forward(hwnd)
            pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(0, 0, 0),
                                                 touch=False))
            pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=1, touch=False))
        elif kind == "move":
            pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(1, 0, 0),
                                                 touch=False))
        else:
            pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=pos, button=1, touch=False))

    # a click on the pill's place while it fades reaches us, not the window behind (owner 2026-12-18)
    pill_catch = pillcatch.Catcher(hwnd if sys.platform == "win32" else None, pill_mouse)

    def place_pill_catch(want: bool) -> None:
        rect = None
        if want and not window_hidden and lay.bar.w > 0:
            at = winwindow.client_to_screen(hwnd, lay.bar.x, lay.bar.y)
            rect = (at[0], at[1], lay.bar.w, lay.bar.h) if at is not None else None
        pill_catch.place(rect)
    # a soft shadow and a hairline edge (v0.7 R9): an owned layered window over ours, following its moves
    win_shadow = shadowmod.Shadow(hwnd if sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_SHADOW")
                                  else None)
    win_shadow.update(lay, screen_radius(*lay.disp), style.theme)
    if minimize.use_gpu():  # the animations' GPU devices (~0.1 s), before the first one needs them
        threading.Thread(target=minimize.gpuanim.warm, name="gpu-warm", daemon=True).start()

    box.update({"status": "Connecting...", "userspace": args.userspace, "target_h": target_h,
                "userspace_wifi": args.userspace_wifi, "cable_only": bool(settings["usb_only"])})
    ready = threading.Event()
    rsd_addr = (args.rsd[0], int(args.rsd[1])) if args.rsd else None
    backend = threading.Thread(
        target=run_backend, args=(box, target_h, ready, rsd_addr, prepare), daemon=True, name="backend"
    )
    backend.start()

    show_stats = args.stats or bool(settings["stats"])
    settings_on = False
    photos_on = False  # the Photos panel (v0.3) sits where Settings does; one of the two at a time
    last_phone_clip: Any = None  # the copies made on the iPhone we last took (``LeanMirror.phone_clip`` / ``phone_image``
    last_phone_image: Any = None  # themselves: each connection counts them from 1)
    drop_paths: list[str] = []
    copies = clipnote.WindowsCopies()  # which of Windows' copies go to the iPhone
    last_seq = -1
    got_picture = False  # until the first frame, the connecting screen shows (with a spinner)
    bright: Optional[tuple] = None  # last frame with the screen on, shown while locked
    disp = placeholder  # size of the phone picture as shown
    rot_turn = 0  # the user's turn (#224; inputs.TURNS): the mini bar's button, the "⋯" menu's Rotate left / right
    # what it was set against: cleared when the iPhone turns by itself, locks, or a new connection comes (never kept
    # across starts); (mirror, the iPhone's own rotation) when the turn was last looked at
    turn_seen: dict[str, Any] = {"mirror": None, "phone_rot": None}
    rot_shown = 0
    # The window was minimized when its size had to change (2026-12-15, the owner's crash: the iPhone locked and
    # turned to portrait while the window sat in the taskbar): the new size waits for it to come back
    layout_waits = False
    layout_retry_t = 0.0
    pressed_keysyms: dict[int, int] = {}
    typed = TypedText()  # KEYDOWN and TEXTINPUT both carry a typed character: send it once
    touch_down = False  # a mouse button holds a finger on the phone
    vol = volumemod.Volume(settings["pc_volume"], minimize.animations_enabled)  # the bar's Volume button (roadmap 10e)
    vol_seen: dict[str, Any] = {"layout": None, "speaker": False}  # the layout its slider opened in; the pointer on its speaker
    touch_button = 1  # which one: 1, or 3 for right-click's touch and hold
    hold_t0 = 0.0  # when right-click's finger went down (it stays at least LONG_PRESS)
    fail_hits: dict[str, pygame.Rect] = {}  # the "Couldn't connect" screen's buttons (window coordinates)
    fail_keep: list[pygame.Rect] = []  # and the part of it the report card keeps clear of
    fail_over_picture = {"on": False}  # they're "Couldn't reconnect" over the blurred picture (#240)
    # its button held down (by which finger, where that is now): it acts when let go on it
    fail_press: dict[str, Any] = {"key": None, "finger": None, "at": (-1, -1)}
    fail_fade = uianim.Fade(enabled=minimize.animations_enabled)  # the card coming in and going
    retry_clicked = {"t": -1e9}  # when Try again was last clicked (its "Searching…")
    mouse_home = tc.HomeSwipe()
    keypad_on = False
    keypad_last = 0.0
    keypad_digits = 0
    pass_card = {"on": False, "t": 0.0}  # after a click woke the phone: type the passcode, or open the number pad
    pass_hits: dict[str, pygame.Rect] = {}  # the card's buttons and its rect ("card"), as last drawn
    pass_held, pass_motion = windowcard.Held(), windowcard.Motion(enabled=minimize.animations_enabled)
    tips_held, tips_motion = windowcard.Held(), windowcard.Motion(enabled=minimize.animations_enabled)
    bar = chrome.BarState()
    bar_hold: dict[str, Any] = {"rect": pygame.Rect(0, 0, 0, 0), "at": (0, 0), "gen": 0, "locked": None}  # the pressed button
    finger_drag: dict[str, Any] = {"id": None, "grab": (0, 0), "base": None}  # a finger moving the window by the bar
    spanel = setpanel.SettingsPanel(anim_enabled=minimize.animations_enabled)
    panel_finger: Optional[int] = None  # a touchscreen finger holding a switch down (it changes on the lift)
    size_pending: Optional[tuple[str, float]] = None  # Phone size picked: applied once its thumb has glided there
    panel_fade = uianim.CacheFade(minimize.animations_enabled)  # Settings: a hover or a press fading (roadmap 10b)
    fold_motion: dict = {"m": None, "panel": None, "theme": None}  # About › Developer opening / closing (uianim)

    def start_fold_motion(key: str, opening: bool, open_pic: Any, geom: list, end: int, t: float) -> None:
        """A fold opened or closed: its height on the spring from the open picture (roadmap 10b), in the rows'
        column (it never reaches the panel's rounded corners). Not when the page scrolls, open or folded (the
        caller): there it changes at once."""
        top, height, centre, a, width = geom
        left, col_w = spanel.column
        corner = round(22 * ui)  # (the panel's rounded corner: the area stays out of its square)
        if (height <= 0 or not minimize.animations_enabled() or end > spanel._content.bottom or col_w <= 0
                or (left + col_w > lay.panel.right - corner and end > lay.panel.bottom - corner)):
            logger.debug("fold %s: at once (height %d, animations %s, end %d / %d, column %s / %d)", key, height,
                         minimize.animations_enabled(), end, spanel._content.bottom, spanel.column,
                         lay.panel.right - round(22 * ui))
            fold_motion["m"] = None
            return

        def draw_arrow(dst: Any, turn: float) -> None:
            setpanel.draw_fold_arrow(dst, centre, a, width, turn,
                                     style.TEXT_SOFT if spanel.hover == "fold:" + key else style.MUTED)

        box = pygame.Rect(0, 0, round(4 * a) + 2 * width, round(4 * a) + 2 * width)
        box.center = (round(centre[0]), round(centre[1]))
        fold_motion.update(m=uianim.Disclosure(open_pic, lay.panel.topleft, top, height, end, left, col_w,
                                               box, draw_arrow, opening, t, style.PANEL, minimize.animations_enabled),
                           panel=lay.panel.copy(), theme=style.theme)
        logger.debug("fold %s: %s, %d px", key, "opening" if opening else "closing", height)

    def fold_frame(t: float) -> list:
        """The fold in motion over the panel's picture (only its rects); dropped once it has settled, or when the
        panel it was cut from isn't the one shown any more."""
        m = fold_motion["m"]
        if m is None:
            return []
        if (lay.panel != fold_motion["panel"] or style.theme != fold_motion["theme"] or spanel.page != "About"
                or (panel_fade.whole and panel_fade.active(t))):
            fold_motion["m"] = None
            return []
        out = m.frame(screen, t)
        if not m.moving(t):
            fold_motion["m"] = None  # (that frame was the last: the picture as the cache has it)
        return out
    bar_fades: dict[str, uianim.Fade] = {}  # the pill's buttons: each one's hover fill, fading (roadmap 10b)
    # a theme change (Settings or Windows with Auto): the panel cross-fades from its old picture; the shadow's
    # panel hairline (shadow.EDGE_PANEL) changes half-way through, so it's in step with the panel's own edge
    theme_change = {"panel": False, "photos": False, "shadow_at": None}
    fade_paced: dict = {}  # a whole-panel fade's last frame drawn (FADE_PACE)

    def fade_with_live(fade: uianim.CacheFade, draw_live: Callable[[], list], t: float,
                       new_part: Optional[Callable[[], list]] = None) -> list:
        """A panel's fade and its controls in motion (switches, a choice's thumb), in the order that keeps them at
        the same point: in a whole-panel (theme) fade the controls are drawn in the new theme first and the old
        picture fades over them with the rest (owner 2026-12-18: the Theme bar jumped to the new theme while the
        panel faded); a hover's fade (a few rects) or a Photos tab's grid fade goes under them, so a moving thumb
        never shows a ghost. ``new_part``: what belongs to the new picture (Photos' thumbnails fading in), always
        under the fade."""
        out = new_part() if new_part is not None else []
        if fade.whole and fade.active(t):
            out += draw_live()
            return out + fade.compose(screen, t, lay.panel.topleft)
        out += fade.compose(screen, t, lay.panel.topleft)
        return out + draw_live()

    def about_steam(t: float, force: bool = False) -> list:
        """About's "Support PhonyScreen": its coffee's steam while hovered (only the icon's box; nothing still)."""
        at = (spanel.icon_at.get("support") if settings_on and not photos_on and lay.panel is not None
              and spanel.page == "About" and panel_cache.get("surf") is not None else None)
        if at is None:
            steam_about.reset()
            return []
        if panel_fade.whole and panel_fade.active(t):
            return []  # (a theme fade: the icon fades with the panel)
        steam_about.hover(spanel.hover == "button:support", t)
        centre, size, color = at
        return steam_about.draw(
            screen, centre, size, color, t, force=force,
            restore=lambda b: screen.blit(panel_cache["surf"], b.topleft, b.move(-lay.panel.x, -lay.panel.y)))

    def card_steam(t: float, force: bool = False) -> list:
        """The support card's Support button: the same steam."""
        if "at" not in card_icon:
            steam_card.reset()
            return []
        r = support_hits.get("support")
        steam_card.hover(r is not None and r.collidepoint(pygame.mouse.get_pos()), t)
        ax, ay = card_icon["at"]
        return steam_card.draw(screen, card_icon["centre"], card_icon["size"], card_icon["color"], t, force=force,
                               restore=lambda b: screen.blit(card_icon["surf"], b.topleft, b.move(-ax, -ay)))

    def steam_busy(t: float) -> bool:
        return any(st.active(t) or st.box is not None for st in (steam_about, steam_card))

    def theme_changed(t: float) -> None:
        _OVERLAYS.clear()
        theme_change["panel"] = theme_change["photos"] = True
        if minimize.animations_enabled():
            theme_change["shadow_at"] = t + uianim.THEME_FADE / 2
        else:
            theme_change["shadow_at"] = None
            win_shadow.update(lay, screen_radius(*disp), style.theme)

    def theme_drawn() -> None:
        """The panel is drawn in the new theme and its fade begins now: the shadow's hairline changes half-way through it."""
        if theme_change["shadow_at"] is not None:
            theme_change["shadow_at"] = time.perf_counter() + uianim.THEME_FADE / 2
    bar_press = {"name": None, "fade": uianim.Fade(enabled=minimize.animations_enabled)}  # the button held down

    def bar_levels(t: float) -> tuple[dict, tuple]:
        """The pill's hover fills and its press dim at ``t``, retargeted to what's hovered and held now."""
        for name in set(bar_fades) | ({bar.hover} if bar.hover else set()):
            f = bar_fades.setdefault(name, uianim.Fade(enabled=minimize.animations_enabled))
            f.to(1.0 if bar.hover == name else 0.0, t, uianim.HOVER_FADE)
        pf = bar_press["fade"]
        shown = bar.pressed if bar.pressed and not bar.press_off else None
        if shown:
            bar_press["name"] = shown
        pf.to(1.0 if shown else 0.0, t, uianim.PRESS_IN if shown else uianim.PRESS_OUT)
        return {n: f.value(t) for n, f in bar_fades.items()}, (bar_press["name"], pf.value(t))

    def bar_fades_moving(t: float) -> bool:
        if any(f.moving(t) or f.target != (1.0 if bar.hover == n else 0.0) for n, f in bar_fades.items()):
            return True
        if bar.hover and bar.hover not in bar_fades:
            return True
        pf = bar_press["fade"]
        return pf.moving(t) or pf.target != (1.0 if bar.pressed and not bar.press_off else 0.0)
    photo_fade = uianim.CacheFade(minimize.animations_enabled)  # Photos: the same, and a tab's grid cross-fading
    ppanel = photopanel.PhotoPanel(anim_enabled=minimize.animations_enabled)

    def draw_thumb_fades(t: float) -> list:
        """Photos' thumbnails fading in as they arrive (roadmap 10b): each tile as it looked grey, its picture from
        the cached panel over it at the fade's weight; only those tiles' rects (window px)."""
        cached = photo_cache.get("surf")
        if cached is None or lay.panel is None:
            return []
        out = []
        for r, grey, k in ppanel.thumb_fades(t):
            if grey is not None:
                screen.blit(grey, r.topleft)
            else:
                screen.fill(style.CONTROL, r)
            part = cached.subsurface(r.move(-lay.panel.x, -lay.panel.y)).copy()
            part.set_alpha(round(255 * k))
            screen.blit(part, r.topleft)
            out.append(r)
        return out

    def photo_provider() -> Optional[tuple[asyncio.AbstractEventLoop, Any]]:
        m = box.get("mirror")
        loop, rsd = getattr(m, "_loop", None), getattr(m, "_rsd", None)
        if m is None or loop is None or rsd is None or loop.is_closed():
            return None
        return loop, rsd

    photo_lib: Optional[photos.Library] = None  # made the first time the Photos panel opens
    photo_thumbs: Optional[photos.Thumbs] = None
    photo_saver: Optional[photos.Saver] = None
    photo_drags: list[dragout.Drag] = []
    photo_cache: dict[str, Any] = {}
    qr = qrscan.QrScanner()
    qr_hits: dict[str, pygame.Rect] = {}  # the chip's parts in window pixels, as last drawn
    # the code on the card as last drawn; no press counts before "guard" (another code's card was there); when it was pressed
    qr_drawn: dict[str, Any] = {"found": None, "guard": 0.0, "held_t": 0.0}
    qr_dismissed: Optional[str] = None  # the code whose card was closed: not shown again until it goes away
    qr_held, qr_motion = windowcard.Held(), windowcard.Motion(enabled=minimize.animations_enabled)
    qr_copied: dict[str, Any] = {"text": None, "until": 0.0}  # "Copied" on its button
    qr_seen_version = -1
    apps_on = False  # the app search box over the phone (v0.3)
    app_list: Optional[appsearch.AppList] = None
    asearch = appsearch.AppSearch()
    recent_apps: list[str] = [str(b) for b in (cfg.get("recent_apps") or [])][:appsearch.RECENT]
    apps_swallow_space = 0.0  # Ctrl+Space can also type a space: not into the box

    def photo_versions() -> tuple:
        return (photo_lib.version if photo_lib else 0, photo_thumbs.version if photo_thumbs else 0,
                photo_saver.done if photo_saver else 0)
    menu_on = False
    menu_hover: Optional[str] = None
    panel_cache: dict[str, Any] = {}
    # Settings › Input: the gesture tile under the pointer plays its gesture (v0.7.3; tileanim.py). Its frames are
    # drawn on a worker; the window copies them over the cached panel, alone to the screen when nothing else changes
    tile_player = tileanim.Player(enabled=minimize.animations_enabled)

    def show_tile_frame(t_now: float, update: bool = False) -> None:
        if not tile_player.active or tile_player.rect is None or tile_player.clip is None:
            return
        f = tile_player.frame(t_now)
        if f is None:
            return
        screen.set_clip(tile_player.clip)  # (a tile half scrolled out of the page: only its shown part)
        if panel_cache.get("surf") is not None and lay.panel is not None:
            # the panel's own pixels first: a frame over the last one would harden the tile's soft rounded edge
            # within a few frames (review of #206)
            screen.blit(panel_cache["surf"], lay.panel.topleft)
        screen.blit(f, tile_player.rect.topleft)
        screen.set_clip(None)
        if update:
            pygame.display.update(tile_player.clip)
    toast: Optional[tuple[shortmsg.Message, float]] = None  # the short message now up (shortmsg.py), until when
    rec_held, rec_motion = windowcard.Held(), windowcard.Motion(enabled=minimize.animations_enabled)  # the recording sign
    msg_motion = windowcard.Motion(enabled=minimize.animations_enabled)
    rec_hits: dict[str, pygame.Rect] = {}  # its Stop button, as last drawn
    upd = updater.Updater(on_quit=lambda: pygame.event.post(pygame.event.Event(pygame.QUIT)))
    upd_auto_at = time.perf_counter() + 20.0  # first automatic check: a little after the start
    upd_marked = False
    upd_seen: tuple = ()
    upd_result_at = 0.0  # look again for an update's result once the helper heard from us

    def update_result_toast() -> Optional[tuple[shortmsg.Message, float]]:
        """What the last update did (once): after it, or after a rollback."""
        with contextlib.suppress(Exception):
            res = updater.take_result()
            if res:
                logger.info("update result: %s", res)
                ver, prev = res.get("version", ""), res.get("previous", "")
                if res["phase"] == "done":
                    return shortmsg.up(shortmsg.Message(f"Updated to PhonyScreen {ver}", "ok", 6.0))
                return shortmsg.up(shortmsg.Message(f"PhonyScreen {ver} didn't start, so {prev} is back. Details in the log.",
                                                    "problem", 10.0))
        return None

    toast = update_result_toast() or toast
    flash_until = 0.0  # screenshot flash
    panel_shift = 0  # how far the window moved left so the open panel fits the monitor
    place_mini = mini and mini_pos is None  # put the mini window in the corner once it has its size
    mini_corner = cfg.get("mini_corner") if cfg.get("mini_corner") in CORNERS else "br"  # where mini mode snaps to
    scroll, pinch, fingers = ScrollGesture(touchpad_up_sign()), PinchGesture(), FingerTracker()
    wheel = tc.WheelScroll()
    geom: dict[str, Any] = {"disp": disp, "bz": bz, "hwnd": None, "blocked": True}  # read by the touchpad thread

    def pad_context() -> Optional[tc.PadContext]:
        m, g = box.get("mirror"), geom
        if m is None or g["blocked"]:
            return None
        pos = DEV.get("pad_pointer") or pointer_in_window(g["hwnd"])
        if pos is None:
            return None
        d, b = g["disp"], g["bz"]
        inside = b <= pos[0] < b + d[0] and y0 + b <= pos[1] < y0 + b + d[1]
        pointer = window_to_picture(pos, d, b) if inside else None
        gain = d[1] * PAD_SCREENS * scroll_gain(settings) / pad.size_mm[1]
        top_x = float(window_to_picture(pos, d, b)[0]) if in_pad_top_zone(pos, d, b) else None
        return tc.PadContext(tc.Screen(d[0], d[1], phone_pt_per_px(m, d)), pointer, in_pad_home_zone(pos, d, b), gain,
                             top_x)

    def pad_post(e: tuple) -> None:
        m = box.get("mirror")
        if m is None:
            return
        if e[0] == "home":
            logger.info("touchpad swipe up on the bottom frame -> Home")
            lab.rec("decide", what="home", src="pad")
            m.post_input("button", HOME_BUTTON)
        elif e[0] == "app_switcher":
            logger.info("touchpad swipe up on the bottom frame and hold -> App Switcher")
            lab.rec("decide", what="app_switcher", src="pad")
            m.post_input("app_switcher")
        else:
            m.post_input(*e)

    pad = PadBridge(pad_context, pad_post, natural=touchpad_up_sign() < 0)
    DEV["pad"] = pad.on_report
    pad_reader = None
    if sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_RAW_TOUCHPAD"):
        with contextlib.suppress(Exception):
            from phonyscreen.padraw import TouchpadReader

            pad_reader = TouchpadReader(pad.on_report)
            if not pad_reader.start():
                pad_reader = None
    autostart_state = {"busy": False, "error": ""}  # Settings > General > Start when you log in
    old_hits: dict[str, pygame.Rect] = {}  # the older-copy card's buttons, as last drawn

    def autostart_check() -> None:
        from phonyscreen import autostart

        settings["autostart"] = autostart.sync(previous=bool(settings.get("autostart")))
        with contextlib.suppress(Exception):
            pygame.event.post(pygame.event.Event(NEWFRAME))

    def old_copies_check() -> None:
        """The packaged app: shortcuts to this copy, and an earlier copy on disk offered for removal (v0.3)."""
        from phonyscreen import oldcopies

        here = oldcopies.current_dir()
        if here is None:
            return
        try:
            cfg_ = load_config()
            dirs = oldcopies.remember(cfg_, here)
            versions = oldcopies.record_version(cfg_, here, __version__)
            update_config(install_dirs=dirs, install_versions=versions)
            targets = oldcopies.shortcut_targets()
            exe = os.path.normcase(str(here / oldcopies.EXE))
            if any(os.path.normcase(t) != exe for t in targets):
                from phonyscreen import launcher

                logger.info("old copies: the shortcuts started another copy (%s); pointing them here", ", ".join(sorted({logwords.folder(t) for t in targets})))
                launcher.create_shortcuts()
            from phonyscreen import install

            if install.is_installed(here):
                install.remove_setup_dir()
                moved = cfg_.get("remove_after_install")
                if moved:
                    remove_moved_copy(Path(moved), here)
            elif upd.can_move and cfg_.get("udid") and not cfg_.get("install_offered"):
                box["offer_install"] = True
                pygame.event.post(pygame.event.Event(NEWFRAME))
            from phonyscreen import launcher as _launcher

            found = oldcopies.candidates(here, dirs[1:], targets, cfg_.get("kept_copies") or [], __version__, versions,
                                         admin=_launcher.is_admin())
            if found:
                logger.info("old copies: there's an earlier copy (%s)", logwords.folder(found[0]))
                box["old_copy"] = found[0]
                pygame.event.post(pygame.event.Event(NEWFRAME))
        except Exception as e:  # noqa: BLE001 - only a convenience
            logger.warning("old copies: check failed: %s", describe(e) or type(e).__name__)

    def remove_moved_copy(folder: Path, here: Path) -> None:
        """The zip copy this installed copy replaced (it asked for that): remove its folder. It may still be
        closing (the takeover waits for it), so a few tries."""
        from phonyscreen import oldcopies

        why: Optional[str] = None
        if os.path.normcase(str(folder)) != os.path.normcase(str(here)) and oldcopies.looks_like_app(folder):
            for _ in range(6):
                why = oldcopies.remove(folder, here)
                if why is None:
                    box["toast"] = shortmsg.ok("PhonyScreen is installed. The zip copy is removed.")
                    break
                time.sleep(5.0)
            if why is not None:
                logger.warning("install: couldn't remove the zip copy (%s): %s", logwords.folder(folder), why)
        update_config(remove_after_install=None)
        with contextlib.suppress(Exception):
            pygame.event.post(pygame.event.Event(NEWFRAME))

    def install_app() -> None:
        """A zip copy: install PhonyScreen with the latest signed setup (Settings > About, or the offer card)."""
        here = Path(sys.executable).resolve().parent
        from phonyscreen import install

        def before_start() -> None:
            target = install.program_files()
            if target is None or os.path.normcase(str(target / "PhonyScreen")) != os.path.normcase(str(here)):
                update_config(remove_after_install=str(here))  # the installed copy removes this folder

        update_config(install_offered=True)
        upd.move_to_install(before_start)

    def autostart_toggle() -> None:
        from phonyscreen import autostart

        want = not settings["autostart"]
        autostart_state.update(busy=True, error="")

        def work() -> None:
            try:
                err = autostart.enable() if want else autostart.disable()
            except Exception as e:  # never let the window loop see it
                err = f"Something went wrong: {e}"
            if not err:
                settings["autostart"] = want
                with contextlib.suppress(Exception):
                    update_config(settings=settings)
            autostart_state.update(busy=False, error=err or "")
            with contextlib.suppress(Exception):
                pygame.event.post(pygame.event.Event(NEWFRAME))

        threading.Thread(target=work, daemon=True, name="autostart").start()

    def autostart_hint() -> str:
        from phonyscreen import autostart

        if autostart_state["busy"]:
            return "Setting it up…"
        if autostart_state["error"]:
            return autostart_state["error"]
        why = None if settings["autostart"] else autostart.unavailable_reason()
        return why or "No admin prompt."

    if sys.platform == "win32":
        threading.Thread(target=autostart_check, daemon=True, name="autostart-check").start()
    if getattr(sys, "frozen", False):
        threading.Thread(target=old_copies_check, daemon=True, name="old-copies").start()
    opened_t = time.perf_counter()
    tray = None  # the tray icon and the Win + Shift + I hotkey (tray.py)
    quit_for = ""  # why the window closes, when it isn't the user quitting ("setup"): no Lock then
    session_watch = None  # Windows locking (session.py): "Lock the iPhone when Windows locks"
    if sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_SESSION"):
        with contextlib.suppress(Exception):
            from phonyscreen import session as sessionmod

            def session_change(change: str) -> None:
                with contextlib.suppress(Exception):
                    pygame.event.post(pygame.event.Event(SESSION_EVENT, change=change))

            session_watch = sessionmod.SessionWatcher(session_change)
            if not session_watch.start():
                session_watch = None
    window_hidden = False  # hidden in the tray
    tray_back = {"until": 0.0}  # back from the tray: the streams wait until then (TRAY_RESUME_AFTER)
    tray_stale = {"seq": None}  # the frame shown as it went to the tray (Pause while hidden): blurred until a new one
    focus = {"on": False, "lost_t": -1e9}  # whether the window had the focus just before a tray click
    # Windows Hello before the phone's picture shows (v0.7 R13): the gate's timing, Windows asked on a thread
    from phonyscreen import hello as hellomod

    hello_gate = hellomod.Gate(bool(settings["hello"]), time.monotonic())
    idle_timer = idlepause.IdleTimer(time.perf_counter())  # Pause when idle (v0.7 R14)
    start_line = starttime.Timeline(starttime.process_start())  # time to picture (v0.7 R6)
    idle_swallow = {"until": 0.0}  # the text of the key that resumed it isn't typed on the phone
    hello_state: dict[str, Any] = {"availability": "", "auto": "start", "front_t": None, "retry_until": None}  # Windows' answer, looked up once (Settings › Privacy says so);
    # "auto": why it asks by itself, for the log; "front_t": in front since; "retry_until": the automatic retry waits for that

    def hello_post(kind: str, result: str) -> None:
        with contextlib.suppress(Exception):
            pygame.event.post(pygame.event.Event(HELLO_EVENT, kind=kind, result=result))

    hello_asker = hellomod.Asker(lambda res: hello_post("verify", res), back=lambda: hello_post("back", ""))

    def hello_availability(kind: str = "available") -> None:
        """Windows' availability on a thread -> HELLO_EVENT ``kind``: "available" (Settings' hint), "enable" (the
        switch), "confirm" (a request said Hello can't ask here: shown only if this agrees, #239)."""
        def work() -> None:
            try:
                res = hellomod.availability()
            except Exception as e:  # noqa: BLE001 - as unavailable, said in the log
                logger.info("Windows Hello availability: %s", e)
                res = "error"
            hello_post(kind, res)

        threading.Thread(target=work, daemon=True, name="hello-check").start()

    if sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_HELLO_CHECK"):
        hello_availability()
    if sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_TRAY"):
        with contextlib.suppress(Exception):
            from phonyscreen import tray as traymod

            def tray_event(action: str) -> None:
                with contextlib.suppress(Exception):
                    pygame.event.post(pygame.event.Event(TRAY_EVENT, action=action))

            tray = traymod.Tray(tray_event, lambda: (not window_hidden and winwindow.is_on_screen(hwnd), mini))
            tray.door = secondstart.Door(tray_event)  # a second start asks here, and shows this window
            if not tray.start():
                logger.info("no tray icon: the close button quits")

    # iPhone notifications and calls over Bluetooth (v0.4): from start to quit, also while hidden in the tray
    # and with "Pause while hidden" on (the link is separate from the tunnel and the streams)
    from phonyscreen import ancs as ancsmod
    from phonyscreen import cardlook
    from phonyscreen import notify as notifymod

    notify_q: queue.Queue = queue.Queue()

    def notify_post(kind: str, value: Any) -> None:  # any thread
        notify_q.put((kind, value))
        with contextlib.suppress(Exception):
            pygame.event.post(pygame.event.Event(NEWFRAME))

    def make_toaster() -> Any:  # the silent copies in Windows' list, or Windows' notifications (toasts.py)
        from phonyscreen import toasts

        return toasts.Toaster(lambda key, action: notify_post("toast", (key, action)))

    def make_call_toaster() -> Any:  # calls as Windows' notifications (calltoasts.py)
        from phonyscreen import calltoasts

        return calltoasts.CallToaster(lambda tag, what, at: notify_post("call", (tag, what, at)))

    from phonyscreen import appicons

    # the apps' icons on disk (polish pass, 2026-12-11), fetched over the mirror's connection
    app_icons = appicons.IconCache(photo_provider, on_new=lambda app_id: notify_post("icon", app_id))
    pending_open: dict[str, Any] = {}  # a clicked notification's app, waiting for the phone to be unlocked

    def open_from_notification(app_id: str) -> None:
        """A click on a notification: its app opens on the phone, as a tap on the notification there
        would (ANCS can't open the notification itself: the app opens where it was). A sleeping or locked
        phone opens it once unlocked (within ``OPEN_WAIT``)."""
        if photo_provider() is None:
            box["toast"] = shortmsg.problem("Not connected to the iPhone")
            return
        if is_idle(box.get("mirror")):
            pending_open.update(app=app_id, until=time.monotonic() + OPEN_WAIT)
            logger.info("notifications: the app opens once the iPhone is unlocked")
            return
        pending_open.clear()
        logger.info("notifications: opening the app on the phone")  # (no app names in the log)
        fut = appsearch.open_on_phone(photo_provider, app_id)

        def done(f: Any) -> None:
            e = f.exception()
            if e is not None:
                box["toast"] = shortmsg.problem("Couldn't open it on the iPhone")
                with contextlib.suppress(Exception):
                    pygame.event.post(pygame.event.Event(NEWFRAME))

        fut.add_done_callback(done)

    link: Optional[ancsmod.AncsLink] = None
    center = notifymod.NotificationCenter(
        settings, dict(load_config().get("notify_apps") or {}),
        perform=lambda uid, positive: link.perform(uid, positive) if link is not None else None,
        open_window=lambda: pygame.event.post(pygame.event.Event(TRAY_EVENT, action="show")),
        save_apps=lambda apps: update_config(notify_apps=apps),
        ask_app_name=lambda app_id: link.ask_app_name(app_id) if link is not None else None,
        toaster_factory=make_toaster, calls_factory=make_call_toaster, icons=app_icons, open_app=open_from_notification)
    if sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_ANCS"):
        try:
            link = ancsmod.AncsLink(lambda kind, value: notify_post("link", (kind, value)))
            link.start()
            center.start_calls()  # (on its own thread; clears calls a crash left in Windows' list)
        except Exception:  # noqa: BLE001 - the mirror works without it
            logger.exception("notifications over Bluetooth didn't start")
            link = None
            center.status = "unavailable"
    else:
        center.status = "unavailable"

    phone_link_seen = {"t": -1e9, "on": False}

    def phone_link_running() -> bool:
        """Phone Link shows the same notifications (Settings > Notifications says so); looked up every 10 s."""
        now = time.monotonic()
        if now - phone_link_seen["t"] > 10.0:
            phone_link_seen.update(t=now, on=ancsmod.phone_link_running())
        return bool(phone_link_seen["on"])

    def window_front() -> bool:
        return bool(not window_hidden and focus["on"] and winwindow.is_on_screen(hwnd))

    def update_cards() -> None:
        """PhonyScreen's own cards in the screen's corner."""
        items = center.cards()
        win = box.get("cards_win")
        if not items:
            if win is not None:  # the last ones slide out
                win.show_cards([], 0, 0, 0, 0, animate=minimize.animations_enabled())
            return
        if win is None:
            from phonyscreen import cardwin

            win = cardwin.CardWindow(lambda kind, target: notify_post("cards", (kind, target)))
            if not win.start():
                logger.warning("notifications: no card window")
                return
            box["cards_win"] = win
        ui_c, cut = winwindow.ui_scale(hwnd) if hwnd else 1.0, set()
        cards = notifymod.render_card_list(items, ui_c, center.hover, icon=app_icons.surface, unfolded=center.unfolded,
                                           pressed=center.pressed, expanded=center.expanded, icon_version=app_icons.version,
                                           cut=cut, focus=center.focus)
        if not cards:
            win.hide()
            return
        gap, work = max(1, round(notifymod.CARD_GAP * ui_c)), winwindow.work_area(hwnd)
        x, y, area_h, room = notifymod.card_area(cards, work, ui_c, settings["notify_corner"])
        cards, waiting = cardlook.fit(cards, gap, room)  # (calls always, the messages that have room)
        center.shown(cut, {c[3] for c in waiting})
        # slide room: to the work area's right edge, so a card never slides onto the next monitor
        win.show_cards(cards, x, y, round(notifymod.CARD_MARGIN * ui_c), gap, animate=minimize.animations_enabled(),
                       area_h=area_h, ui=ui_c, room=room)

    def notify_pump() -> None:
        while True:
            try:
                kind, value = notify_q.get_nowait()
            except queue.Empty:
                break
            try:
                if kind == "link":
                    k, v = value
                    center.on_link(k, v, front=window_front(),
                                   quiet=notifymod.windows_busy() if k == "note" else "")
                elif kind == "toast":  # a click on a copy in Windows' list
                    center.press(*value)
                elif kind == "call":  # Windows about a call's notification
                    center.call_event(*value)
                elif kind == "icon":  # an app's icon has arrived (appicons.py)
                    center.icon_ready(value)
                elif kind == "cards":
                    ev_kind, target = value
                    if ev_kind == "click" and target:
                        action, _, key = target.partition(":")
                        center.press(key, action)
                    elif ev_kind == "press":
                        center.set_pressed(target)
                    elif ev_kind == "focus":
                        center.set_focus(target)
                    elif ev_kind in ("hover", "over", "leave"):
                        center.set_over(ev_kind != "leave")
                        if ev_kind != "over":
                            center.set_hover(target)
            except Exception:  # noqa: BLE001 - never stop the window over a notification
                logger.exception("notifications: handling an event failed")
        app_icons.retry()  # icons wanted while the phone wasn't connected
        if pending_open and (time.monotonic() > pending_open["until"] or not is_idle(box.get("mirror"))):
            app_id = pending_open.pop("app")
            if time.monotonic() <= pending_open.pop("until"):
                open_from_notification(app_id)
        if center.tick():
            try:
                update_cards()
            except Exception:  # noqa: BLE001 - never stop the window over a card
                logger.exception("notifications: couldn't draw the cards")
    bezel = BezelDrag()  # presses on the frame around the screen
    system = SystemSwipe()  # drags from the frame below the screen: Home / App Switcher, no touches

    def to_fb(pos: tuple[int, int], snap: bool = False) -> tuple[int, int]:
        x, y = window_to_picture(pos, disp, bz)
        if snap:
            x, y = snap_to_edges(x, y, disp[0], disp[1])
        return x, y

    # What PhonyScreen drew over the phone at its last drawing: the cards, the passcode card, the number pad, the "⋯"
    # menu, the app search (owner 2026-12-21: what's under the pointer or finger when it's pressed decides where the
    # input goes). A press there stays with PhonyScreen and never reaches the iPhone: not a right or middle click, not
    # a finger, not a second quick click after the first closed it, not while the window was busy. ``card_at`` =
    # each card as its drawing placed it; ``gen`` counts layout changes: a press aimed at a layout that has gone
    # since the last drawing reaches nothing.
    shown: dict = {"ui": {}, "gen": 0, "drawn_gen": 0}
    card_at: dict[str, pygame.Rect] = {}

    def relayout(force: bool = False) -> None:
        """Window size and shape for the current picture size, orientation and panel."""
        nonlocal lay, y0, win_size, screen, panel_shift, place_mini, layout_waits
        if winwindow.is_minimized(hwnd):
            # pygame's set_mode on a minimized window gives a surface the size of the minimized window (237 x 39)
            # and Windows restores the old size, so the next frame drew past the surface's edge and the window
            # ended ("subsurface rectangle outside surface area"). pygame's surface waits: the loop lays the window
            # out again once it's back, and draws nothing until then. But Windows is told the size and shape it
            # comes back with now, so it opens to them (UX review: it came back at the old size, then jumped).
            layout_waits = True
            ahead = layout_of(disp, bz, settings_on or photos_on)
            back = winwindow.restored_rect(hwnd)
            if back is not None and (back[2] - back[0], back[3] - back[1]) != ahead.size:
                x, y = back[0], back[1]
                if mini and settings["mini_snap"]:  # in its corner, as relayout puts it
                    x, y = corner_position(mini_corner, ahead.size, winwindow.work_area(hwnd, screen_wh), px_ui(16))
                if winwindow.set_restored_rect(hwnd, x, y, *ahead.size):
                    apply_window_shape(ahead, bar=pill_fader.in_shape)
                    logger.info("window: back from the taskbar at %d x %d", *ahead.size)
            return
        new = layout_of(disp, bz, settings_on or photos_on)
        opening, closing = new.panel is not None and lay.panel is None, new.panel is None and lay.panel is not None
        if not force and new.size == win_size and new.y0 == lay.y0 and new.disp == lay.disp and not (opening or closing):
            lay = new
            return
        if opening or closing:
            # Settings / Photos open or close through the resize morph (owner 2026-12-14: the phone's picture went
            # black for a frame each time the window changed size; the morph hides the window while it does, and
            # fades the panel in or out, morphplan.py). Before ``lay`` changes: the morph starts from the old one.
            begin_resize_morph()
        if (new.frame, new.bar, new.panel, new.size) != (lay.frame, lay.bar, lay.panel, lay.size):
            shown["gen"] += 1  # moved: presses still queued were aimed at the old layout
        lay = new
        set_phone_origin_y(lay.y0)
        y0 = lay.y0
        if lay.size != win_size:
            win_size = lay.size
            # (pygame's set_mode shows a hidden window: in the tray it stays hidden, and is still drawn)
            screen = pygame.display.set_mode(win_size, pygame.NOFRAME | (pygame.HIDDEN if window_hidden else 0))
        apply_window_shape(lay, bar=pill_fader.in_shape)
        set_always_on_top(on_top_now())
        minimizer.attach(hwnd)
        wr, wa = winwindow.window_rect(hwnd), winwindow.work_area(hwnd, screen_wh)
        if mini and wr is not None and settings["mini_snap"]:  # in its corner at any size (the window grows from its top-left)
            winwindow.move_window(hwnd, *corner_position(mini_corner, lay.size, wa, px_ui(16)))
        elif place_mini and mini and wr is not None and (box.get("mirror") is None or max(disp) <= target_h + 2):
            place_mini = False  # at its mini size now: the bottom-right corner of the monitor
            winwindow.move_window(hwnd, *corner_position("br", lay.size, wa, px_ui(16)))
        win_shadow.update(lay, screen_radius(*disp), style.theme)
        if opening and wr is not None:  # keep the panel on the monitor
            over = min(wr[2] - wa[2], wr[0] - wa[0])
            if over > 0:
                panel_shift = over
                winwindow.move_window(hwnd, wr[0] - over, wr[1])
        elif closing and panel_shift and wr is not None:
            winwindow.move_window(hwnd, wr[0] + panel_shift, wr[1])
            panel_shift = 0

    def note_shape(m: Any) -> None:
        if m is not None and getattr(m, "frame_geometry", None):
            last_shape["geometry"] = m.frame_geometry
        if m is not None and getattr(m, "_display_size", None):  # (a new connection says 0 until it has asked the iPhone)
            last_shape["rot"] = getattr(m, "_rotation", 0)

    def predicted_disp(m: Any, rot: int) -> tuple[int, int]:
        """The picture size the decoder makes for the current target height (rotated as shown); without a picture, the one
        the last connection's shape gives (the window's own if there was none yet: the placeholder's)."""
        g = getattr(m, "frame_geometry", None) or last_shape["geometry"]
        if g:
            _ow, _oh, vw, vh, _sharp = sizing.plan(*g, int(target_h))
        else:
            w, h = disp[::-1] if rot_shown in (90, 270) else disp
            vw, vh = (w, h) if h == target_h else (round(target_h * w / h), target_h)
        return (vh, vw) if rot in (90, 270) else (vw, vh)

    def set_target(h: int) -> None:
        """New phone height: the decoder rescales (no stream restart); the window follows."""
        nonlocal target_h
        avail, _content_h, _actual = room()
        floor = min(avail, round(sizing.MINI_MIN * max(1.0, ui))) if mini else sizing.min_height(ui)
        target_h = max(floor, min(avail, int(h)))
        box["target_h"] = target_h
        m = box.get("mirror")
        if m is not None:
            m.target_height = target_h

    def fit_on_monitor() -> None:
        """Move the window back inside its monitor's work area if it sticks out (its top-left first)."""
        wr = winwindow.window_rect(hwnd)
        if wr is None or wr[0] < -30000 or (mini and settings["mini_snap"]):  # (mini mode keeps its corner itself)
            return
        wa = winwindow.work_area(hwnd, screen_wh)
        w, h = wr[2] - wr[0], wr[3] - wr[1]
        x = max(wa[0], min(wr[0], wa[2] - w))
        y = max(wa[1], min(wr[1], wa[3] - h))
        if (x, y) != (wr[0], wr[1]):
            winwindow.move_window(hwnd, x, y)

    def refit_to_monitor(work: tuple[int, int, int, int]) -> None:
        """The window is on another monitor (same scaling) or its work area changed: the size preset (or
        mini mode's share) is taken again for this monitor, with the resize morph, and the window kept on it."""
        want = wanted_height()
        if want != target_h:
            logger.info("another monitor's area (%dx%d): phone %d px -> %d px", work[2] - work[0], work[3] - work[1],
                        target_h, want)
            begin_resize_morph()
            set_target(want)
            end_resize()
        relayout()  # (the same phone, but the bar may need to give a few px here, or not any more)
        fit_on_monitor()

    def shaped_snapshot(whole: bool = False) -> pygame.Surface:
        """The window as it looks now, cut to its shape (for the animations). ``whole``: only the pixels the window
        itself has, for a picture that gets the shadow window's over it: that one draws the smooth edge."""
        surf = pygame.Surface(screen.get_size(), pygame.SRCALPHA)
        surf.blit(screen, (0, 0))
        mask = pygame.Surface(screen.get_size(), pygame.SRCALPHA)
        if whole:
            for x, y, w, h in whole_pixels(lay):
                mask.fill((255, 255, 255, 255), (x, y, w, h))
        else:
            mask.blit(phoneshape.mask(*disp, screen_radius(*disp), bz), lay.frame.topleft)
        if lay.panel is not None and not whole:
            mask.blit(style.round_rect(lay.panel.w, lay.panel.h, chrome.px(44, lay.ui) / 2, (255, 255, 255)), lay.panel.topleft)
        for x, y, w, h, d in chrome.shape_rects(lay, pill_fader.in_shape):
            mask.blit(style.round_rect(w, h, d / 2, (255, 255, 255)), (x, y))
        surf.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
        return surf

    DEV["snapshot"] = shaped_snapshot  # the test driver's window pictures (README screenshots)

    def morph_parts() -> dict:
        """The window's parts for the resize morph (morphplan: each moves on its own)."""
        return {"frame": tuple(lay.frame), "bar": tuple(lay.bar), "rot": rot_shown,
                "panel": tuple(lay.panel) if lay.panel is not None else None, "panel_radius": chrome.px(44, lay.ui) / 2}

    def adopt_disp(new_disp: tuple[int, int], rot: int) -> None:
        """The window takes a new picture size / orientation (touch mapping, frame, layout)."""
        nonlocal disp, rot_shown, remap, bz
        m = box.get("mirror")
        picture_there = getattr(m, "slot", None) is not None or getattr(m, "frame_geometry", None) is not None
        disp, rot_shown, remap = new_disp, rot, m is not None and not picture_there  # (mapped with its first picture)
        signed = -90 if rot == 270 else rot
        if m is not None and picture_there:
            m.display_map = (disp[0], disp[1], signed)
            m._fb_width, m._fb_height, m._fb_rotation = disp[0], disp[1], signed
        bz = bezel_width(*disp)
        relayout(force=True)
        if lab.REC is not None:
            lab.rec("display", disp=disp, rot=rot, win=win_size, bezel=bz, dpi=lab.window_dpi(),
                    phone=getattr(m, "_display_size", None))

    def begin_resize_morph() -> None:
        """Before a size preset, mini mode or Rotate changes the window (owner 2026-12-10: smooth, not
        instant): its picture goes into an overlay; ``end_resize`` takes the new size at once, and the
        morph plays after the next drawn frame (minimize.Minimizer.finish_morph)."""
        pill_fader.show_now()  # (the morph moves the pill with the window; it fades again later)
        if not window_hidden and not minimizer.morphing and winwindow.is_shown(hwnd):
            if minimizer.begin_morph(hwnd, winwindow.window_rect(hwnd), shaped_snapshot, morph_parts()):
                box["morph_t"] = time.perf_counter()
                win_shadow.hide(fade=SHADOW_FADE_OUT)  # (back with the new shape once the morph is over)

    def end_resize() -> None:
        """The window takes the size it is going to have now: not when the decoder's next frame comes, and also without a
        connection or a picture (owner 2026-12-23: it changed only once the picture was back, in one jump)."""
        m = box.get("mirror")
        note_shape(m)
        rot = shown_rotation(last_shape["rot"], rot_turn)
        new = predicted_disp(m, rot)
        if new != disp or rot != rot_shown:
            adopt_disp(new, rot)
            box["idle_redraw"] = True  # (paused: no frame comes that would draw it)

    def fits_screen() -> bool:
        """The window's surface holds its layout and the phone's picture (it didn't when pygame's set_mode ran while
        the window was minimized)."""
        area = screen.get_rect()
        return (area.contains(pygame.Rect((0, 0), lay.size))
                and area.contains(pygame.Rect(bz, bz, disp[0], y0 + disp[1])))

    def px_ui(v: float) -> int:
        return max(1, round(v * ui))

    def in_phone(pos: tuple[int, int]) -> bool:
        """Over the phone (screen or frame)?"""
        return lay.frame.collidepoint(pos)

    def keypad_hit(pos: tuple[int, int]) -> Optional[str]:
        if not keypad_on:
            return None
        panel, keys = keypad_layout(*disp)
        p = (pos[0] - bz, pos[1] - y0 - bz)
        for label, r in keys.items():
            if r.collidepoint(p):
                return label
        return "panel" if panel.collidepoint(p) else None

    shown_mirror: Optional[LeanMirror] = None  # the connection whose frames are on screen
    last_slot: Optional[tuple] = None  # the last frame, shown blurred while reconnecting
    remap = False  # a new connection: give it the picture size for touch mapping
    passcode_swipe_t = 0.0  # when we last swiped up to the passcode screen
    black_since: Optional[float] = None  # when the stream started sending only black frames
    black_sound = BlackWithSound()  # a protected video: black picture, sound playing
    protected = False  # its note shows
    on_screen: dict[str, Any] = {"mirror": None, "old_t": -1e9}  # whose picture the window shows, as last drawn
    blur_cache: dict[str, Any] = {}
    stream_stopped = False  # no video for a while (wake() restarts it)
    screen_off = False  # the phone says its screen is off (or only the always-on lock screen shows)

    def is_idle(m: Optional[LeanMirror]) -> bool:
        """Show the locked-phone view? Screen off per the phone, or (if it doesn't say) the video
        stopped or only sends black frames."""
        nonlocal stream_stopped, screen_off
        if m is None or "error" in box:
            return False
        if m.camera_paused or getattr(m, "tray_paused", False) or getattr(m, "idle_paused", False):  # on purpose
            stream_stopped = screen_off = False
            return False
        now = time.perf_counter()
        quiet = now - m.last_feed_t
        if m.backlight is not None:
            # "activeOn" / "activeDimmed" (idle dimming before auto-lock): in use. "inactiveOn" (always-on
            # lock screen) / "off": asleep.
            screen_off = not m.backlight.startswith("active")
            still = getattr(m, "still_screen", None)  # a still screen keeps its last picture, not "Waiting"
            stream_stopped = quiet > (IDLE_SECONDS if screen_off else WAIT_SECONDS) and not (still and still(now))
            return screen_off or stream_stopped
        screen_off = False
        stream_stopped = quiet > IDLE_SECONDS
        return stream_stopped or (black_since is not None and time.perf_counter() - black_since > BLACK_SECONDS)

    inputs_cache: list = []  # inputs_found's answer: kept here, outside the loop (it was made anew on every turn)
    running = True
    pill_tap = False  # a touchscreen tap on the frame above the screen: the faded pill comes back
    dpi_checked = 0.0
    seen_work = winwindow.work_area(hwnd, screen_wh)  # the monitor's area the size was fitted to
    size_fix = False
    while running:
        busy = scroll.active or pinch.active or wheel.active or pad.gesture.active or (
            box.get("mirror") and box["mirror"].phone_clip and box["mirror"].phone_clip is not last_phone_clip)
        busy = busy or (((not got_picture and "error" not in box) or "reconnecting" in box)  # keep the spinner turning
                        and not getattr(prepare, "waiting_cable", False))  # (none on that card: it may wait for hours)
        recording = box.get("mirror") is not None and box["mirror"].recorder is not None
        busy = busy or recording or toast is not None or time.perf_counter() < flash_until
        busy = busy or any(f.moving(time.perf_counter()) for f in (fail_fade, rec_motion, msg_motion, tips_motion, pass_motion, qr_motion))
        busy = busy or hello_state["retry_until"] is not None or (  # (it asks once the window has been in front a moment)
            hello_gate.should_auto() and not window_hidden and focus["on"])
        busy = busy or time.perf_counter() < qr_copied["until"]
        busy = busy or vol.held or vol.until is not None  # (the hold's 0.35 s, and the pill that goes by itself)
        busy = busy or upd.phase in ("checking", "downloading", "installing")
        busy = busy or apps_on  # the caret blinks
        busy = busy or tile_player.active  # a gesture tile plays (~30 fps)
        busy = busy or size_pending is not None  # (Phone size waits for its thumb: never longer than that)
        busy = busy or theme_change["shadow_at"] is not None  # (the shadow's hairline half-way through a theme fade)
        controls_moving = settings_on and not photos_on and spanel.animating(time.perf_counter())
        controls_moving = controls_moving or (photos_on and ppanel.animating(time.perf_counter()))
        t_now = time.perf_counter()
        controls_moving = (controls_moving or panel_fade.active(t_now) or photo_fade.active(t_now)
                           or (fold_motion["m"] is not None and settings_on and not photos_on) or steam_busy(t_now)
                           or vol.fade.moving(t_now)
                           or (not window_hidden and pill_fader.state == "shown" and bar_fades_moving(t_now)))
        if photos_on:  # thumbnails arriving, a scan or a save under way: keep the panel moving
            busy = busy or photo_cache.get("seen") != photo_versions() or (photo_lib is not None and photo_lib.state == "scanning")                 or (photo_saver is not None and not photo_saver.finished)
        busy = busy or pill_fader.moving
        # the faded pill: where the pointer is, a few times a second (its place isn't our window then: no events)
        events = waiter.wait(16 if controls_moving else 30 if busy
                             else PILL_POLL if bar_hides(settings, mini) and pill_fader.state == "hidden" else 250)
        # (winwindow.EventWaiter: no 1 ms polling)
        notify_pump()
        now = time.perf_counter()
        redraw = False
        mirror: Optional[LeanMirror] = box.get("mirror")
        DEV["mirror"] = mirror
        if minimizer.morphing and now - box.get("morph_t", now) > 1.0:  # never left invisible
            minimizer.finish_morph(hwnd, None, shaped_snapshot)
            win_shadow.show(fade=SHADOW_FADE_IN)
        if minimizer.morphing:
            redraw = True
        idle = is_idle(mirror)
        if upd_result_at and now >= upd_result_at:
            upd_result_at = 0.0
            toast = update_result_toast() or toast
            redraw = True
        if (upd.phase, int(upd.progress * 100), upd.message, upd.dismissed) != upd_seen:  # the notice changed
            upd_seen = (upd.phase, int(upd.progress * 100), upd.message, upd.dismissed)
            redraw = True
        if settings["auto_update"] and now >= upd_auto_at:  # about once a day (also across restarts)
            upd_auto_at = now + 3600.0
            last = float(load_config().get("update_checked") or 0)
            if time.time() - last >= updater.CHECK_EVERY:
                upd.check()
                update_config(update_checked=time.time())
        def tray_state() -> tuple[str, str]:
            """The tray icon's look and tooltip (v0.6 R5): connected / asleep or paused / not connected."""
            m = mirror
            mode = getattr(prepare, "mode", None) or ("wifi" if args.userspace_wifi else "usb" if args.userspace else None)
            paused = ("camera in use" if getattr(m, "camera_paused", False) else
                      "paused" if getattr(m, "tray_paused", False) or getattr(m, "idle_paused", False) else ""
                      ) if m is not None else ""
            backlight = getattr(m, "backlight", None) or ""
            return traymod.state_and_tip(
                connected=m is not None and not m.status, asleep=bool(backlight) and not backlight.startswith("active"),
                paused=paused, failed="error" in box, reconnecting="reconnecting" in box,
                cable=bool(getattr(prepare, "waiting_cable", False)),
                model=models.model_name(getattr(getattr(m, "_rsd", None), "product_type", None)) if m is not None else "",
                mode={"usb": "USB", "wifi": "Wi-Fi"}.get(str(mode), "") if mode else "",
                battery=getattr(m, "battery", None) if m is not None else None)

        def second_start_state() -> int:
            """For a second start: is this window worth showing, or does whoever started PhonyScreen again need a new one?"""
            if getattr(prepare, "waiting_cable", False):  # "Plug in your iPhone": nothing is wrong
                return secondstart.FINE
            if "error" in box and "reconnecting" not in box:
                return secondstart.STUCK
            if mirror is not None and not mirror.status and "reconnecting" not in box:
                return secondstart.FINE
            if "reconnecting" in box:
                since = box.get("reconnect_since", opened_t)
            elif mirror is not None:  # connected, no picture yet: "Starting video..." begins after a pause too, hours after the start
                since = getattr(mirror, "status_since", opened_t)
            else:
                since = max(opened_t, getattr(prepare, "waited_until", 0.0))
            return secondstart.STUCK if time.perf_counter() - since > secondstart.STUCK_AFTER else secondstart.FINE

        def link_state() -> None:
            """The bar's title: the model (never the iPhone's own name: it shows in screen shares) and the connection."""
            nonlocal redraw
            m = mirror
            kind = getattr(getattr(m, "_rsd", None), "product_type", None)
            mode = getattr(prepare, "mode", None) or ("wifi" if args.userspace_wifi else "usb" if args.userspace else None)
            was = (bar.model, bar.link, bar.lost, bar.inactive)
            if kind and kind != bar_hold.get("kind"):  # (looked up once per iPhone: this runs on every turn)
                bar_hold["kind"], bar.model = kind, models.model_name(kind)
            bar.link = (str(mode) if mode in ("wifi", "usb") else "on") if m is not None and not m.status and "error" not in box else ""
            bar.lost = "error" in box or "reconnecting" in box
            bar.inactive = not focus["on"]
            redraw = redraw or was != (bar.model, bar.link, bar.lost, bar.inactive)

        if now - dpi_checked >= 0.5:  # moved to a monitor with other scaling, or the setting changed
            dpi_checked = now
            if tray is not None and tray.ok and hasattr(tray, "set_state"):
                tray.set_state(*tray_state(), update=upd.notice is not None)  # the dot also on the tray (v0.7.3)
            if style.set_theme(style.resolve(settings.get("theme"))):  # Windows switched between light and dark
                logger.info("theme: %s", style.theme)
                theme_changed(now)
                redraw = True
            if on_top_now() and winwindow.is_topmost(hwnd) is False:  # something took it away (a resize)
                set_always_on_top(True)
            new_ui = winwindow.ui_scale(hwnd)
            work_now = winwindow.work_area(hwnd, screen_wh)
            if abs(new_ui - ui) > 0.01:
                logger.info("Windows scaling here: %d %% (was %d %%): redrawing at the new size", round(new_ui * 100),
                            round(ui * 100))
                ui = new_ui
                seen_work = work_now
                set_target(wanted_height())  # the size presets (and mini mode) are shares of this monitor
                relayout(force=True)
                fit_on_monitor()
                redraw = True
            else:  # SDL resizes the window to Windows' suggestion on a DPI change, without telling us
                size_fix = True
                if work_now != seen_work and not window_hidden and winwindow.is_shown(hwnd):
                    # another monitor with the same scaling (owner 2026-12-11: moved to a smaller screen, the
                    # phone kept its size and ran under the taskbar), or this one's resolution / taskbar changed
                    seen_work = work_now
                    refit_to_monitor(work_now)
        if layout_waits and now >= layout_retry_t and not winwindow.is_minimized(hwnd):
            layout_waits, layout_retry_t = False, now + 0.5  # (back from the taskbar: the size it should have now)
            win_size = (0, 0)  # (set_mode again, whatever the surface's size)
            relayout(force=True)
            redraw = True
        if size_fix:  # resized from outside (Windows' suggested size on a DPI change): back to ours
            size_fix = False
            wr = winwindow.window_rect(hwnd)
            if wr is not None and wr[0] > -30000 and (wr[2] - wr[0], wr[3] - wr[1]) != win_size:
                win_size = (0, 0)
                relayout(force=True)
                redraw = True

        def press_key(keysym: int) -> None:
            mirror.post_input("key", True, keysym)  # type: ignore[union-attr]
            mirror.post_input("key", False, keysym)  # type: ignore[union-attr]

        def wake(touch: bool = False) -> None:
            """A click or a tap on the locked phone. Owner 2026-12-14: the number pad only on request: a click shows
            a card (type the passcode on the keyboard, or open the pad); a touchscreen tap opens the pad (no
            keyboard in reach)."""
            nonlocal keypad_on, keypad_last, keypad_digits
            nonlocal passcode_swipe_t
            mirror.post_input("button", vs._BTN_HOME)  # type: ignore[union-attr]
            if stream_stopped:  # video ended while asleep: start it again once the screen is on
                mirror.request_restart("wake", delay=1.0)  # type: ignore[union-attr]
            # Face ID waits on the lock screen; swipe up so the passcode screen is ready for the keypad
            # (if Face ID unlocks first, the same swipe just opens the Home Screen)
            mirror.post_input("swipe_up", 0.9)  # type: ignore[union-attr]
            passcode_swipe_t = now
            keypad_last, keypad_digits = now, 0
            if getattr(mirror, "has_passcode", None) is False:
                return  # no passcode: the swipe up unlocks it, nothing to type
            if touch:
                keypad_on = True
            else:
                pass_card.update(on=True, t=now)

        def system_decide(what: Optional[str], src: str) -> None:
            """A drag from the bottom frame ended (no touches were sent): press what it asked for."""
            if mirror is None:
                return
            if what == "home":
                logger.info("bottom-frame swipe up -> Home (%s)", src)
                lab.rec("decide", what="home", src=src, system=True)
                mirror.post_input("button", HOME_BUTTON)  # type: ignore[union-attr]
            elif what == "switcher":
                logger.info("bottom-frame swipe up and hold -> App Switcher (%s)", src)
                lab.rec("decide", what="app_switcher", src=src, system=True)
                mirror.post_input("app_switcher")  # type: ignore[union-attr]

        def keypad_press(label: str) -> None:
            nonlocal keypad_last, keypad_digits, passcode_swipe_t
            if label == "show" or (
                label.isdigit() and keypad_digits == 0 and now - max(passcode_swipe_t, keypad_last) > PASSCODE_IDLE
            ):
                # iOS drops back to the Face ID lock screen after a few idle seconds
                mirror.post_input("swipe_up", 0.0)  # type: ignore[union-attr]
                passcode_swipe_t = now
            keypad_last = now
            if label == "del":
                press_key(0xFF08)
                keypad_digits = max(0, keypad_digits - 1)
            elif label.isdigit():
                press_key(ord(label))
                keypad_digits += 1

        def push_windows_clipboard(then_paste: bool = False) -> bool:
            """Windows -> phone, so a paste on the phone gets what was copied on the PC. A picture is
            converted on another thread (big ones take a second); with ``then_paste`` that thread
            presses Cmd+V once the picture is on the phone, and this returns True."""
            if not settings["clipboard"] or mirror is None:
                return False
            from phonyscreen import winclip

            seqno = winclip.sequence_number()
            again = then_paste and box.get("private_seqno") == seqno  # a private copy is typed at each Ctrl+V
            why = copies.look(seqno, mirror, typed=then_paste and getattr(mirror, "clip_typed_since", False))
            if not why and not again:
                return False  # unchanged since we last looked, or what we put there from the phone
            old = (why,) if why in ("again", "typed") else ()  # (not over something newer on the iPhone)
            text, private = winclip.read_text()
            if private or (not text and winclip.is_private()):
                # a password manager's copy: never on the phone's clipboard (apps read it, Universal
                # Clipboard shares it). An explicit paste types it instead, key by key.
                if not again:
                    logger.info("Windows copy marked private: not sent to the phone's clipboard")
                box["private_seqno"] = seqno
                if not then_paste:
                    return False
                keys = keyable_text(text or "")
                if keys:
                    mirror.post_input("type_keys", keys)
                else:
                    box["toast"] = shortmsg.problem("Private copy: only plain letters can be typed in")
                return True
            if text:
                mirror.post_input("clip_to_phone", text, *old)  # (it's left out there if the iPhone holds it)
                return False
            if not winclip.has_image():
                logger.info("Windows copy not sent: neither text nor a picture")
                return False
            target = mirror

            def send_picture() -> None:
                png = winclip.get_image_png()
                if png:  # (the Snipping Tool updates the clipboard twice: the second one is left out there)
                    target.post_input("clip_image_to_phone", png, *old)
                else:
                    logger.info("Windows picture not sent: it couldn't be read")
                if then_paste:
                    for e in (("key", True, CMD_KEYSYM), ("key", True, pygame.K_v), ("key", False, pygame.K_v),
                              ("key", False, CMD_KEYSYM)):
                        target.post_input(*e)

            threading.Thread(target=send_picture, daemon=True, name="clipboard-picture").start()
            return then_paste

        def make_report() -> None:
            """Settings › Help › Report an issue (report.py): the cleaned log zip in Downloads, then the report card
            (Open the form, Show the file, e-mail). On a thread: it reads a few MB of log."""
            rows, snapshot = list(panel_info()["connection"]), dict(settings)
            box["toast"] = shortmsg.info("Saving a report…", stay=30.0)

            def work() -> None:
                try:
                    path = problem_report.save_report(rows, snapshot)
                    facts = problem_report.system_facts()
                except Exception:  # noqa: BLE001
                    logger.exception("report: not saved")
                    box["toast"] = shortmsg.problem("Couldn't save the report")
                    return
                box["report_saved"] = (path, rows, facts)
                with contextlib.suppress(Exception):
                    pygame.event.post(pygame.event.Event(NEWFRAME))

            threading.Thread(target=work, daemon=True, name="report").start()

        def report_card_press(pos: tuple[int, int]) -> bool:
            """The report card: Open the form, Show the file, the e-mail line, ×; the rest of it is used up."""
            card = report_state["card"]
            if card is None or "card" not in report_hits or not report_hits["card"].collidepoint(pos):
                return False
            hit = next((k for k, r in report_hits.items() if k != "card" and r.collidepoint(pos)), None)
            if hit == "form":
                problem_report.open_page(problem_report.issue_url(card["facts"], card["rows"]))
                logger.info("report: form opened")
            elif hit == "file":
                problem_report.show_file(card["path"])
            elif hit == "email":
                problem_report.open_page(problem_report.email_url(card["facts"], card["rows"], card["path"]))
                logger.info("report: e-mail opened")
            elif hit == "close":
                report_state["card"] = None
            return True  # (its buttons stay where they were drawn until the next drawing: a quick next click counts)

        def report_room() -> int:
            """The height the report card takes at the bottom of the phone (0: it doesn't show)."""
            if report_state["card"] is None or mini or hello_gate.covered or apps_on or menu_on or keypad_on:
                return 0
            size = report_card(report_card_width(lay.screen.w, ui), ui, None)[0].get_size()
            return size[1] + max(px_ui(40), int(lay.screen.h * 0.06)) + px_ui(10)

        def draw_report_card() -> None:
            """Near the bottom of the phone (the drop card's place: one of the two at a time), until × or
            REPORT_CARD_SECONDS."""
            mouse = pygame.mouse.get_pos()
            hover = next((k for k, r in report_hits.items() if k != "card" and r.collidepoint(mouse)), None)
            report_hits.clear()
            card = report_state["card"]
            if card is not None and time.perf_counter() > card["until"]:
                report_state["card"] = card = None
            if card is None or mini or hello_gate.covered or apps_on or menu_on or keypad_on:
                return  # (mini mode: too small for it; it's back when the window is full size again)
            surf, hits = report_card(report_card_width(lay.screen.w, ui), ui, hover)
            x, y = report_card_place(lay.screen, surf.get_size(), fail_hits.values(), ui, fail_keep)
            if fail_keep and y < fail_keep[0].top and not fail_over_picture["on"]:
                # at the top of "Couldn't connect": the app's icon and name would peek out under it (UX review of
                # #228); the card stands in for them
                strip = pygame.Rect(lay.screen.x, lay.screen.y, lay.screen.w, fail_keep[0].top - px_ui(4) - lay.screen.y)
                if strip.h > 0:
                    screen.blit(connecting_background(lay.screen.w, lay.screen.h), strip.topleft,
                                strip.move(-lay.screen.x, -lay.screen.y))
            screen.blit(surf, (x, y))
            report_hits.update({k: r.move(x, y) for k, r in hits.items()})
            report_hits["card"] = surf.get_rect(topleft=(x, y))

        def send_dropped(paths: list[str]) -> None:
            """Files dropped on the window: read on another thread (big ones take a moment), then onto
            the phone's clipboard as what they are (dropfile.py)."""
            nonlocal toast
            target = mirror
            if target is None:
                toast = shortmsg.up(shortmsg.problem("Not connected to the iPhone yet"))
                return
            with contextlib.suppress(Exception):
                from phonyscreen import winclip

                # what Windows' clipboard holds now counts as seen: the click into the window after the
                # drop (focus gained) or the Ctrl+V must not send it to the phone over the dropped file
                copies.skip(winclip.sequence_number(), target)
            if box.get("dropping") is not None:
                toast = shortmsg.up(shortmsg.info("Still sending the last one"))
                return
            box["dropping"], box["drop_seq"] = target, (getattr(target, "drop_result", None) or (0,))[0]

            def work() -> None:
                try:
                    drops = [dropfile.read(p) for p in paths]
                    total = sum(d.size for d in drops)
                    if total > dropfile.MAX_BYTES:
                        raise dropfile.DropRefused(f"Too big together ({dropfile.size_text(total)}; up to "
                                                   f"{dropfile.size_text(dropfile.MAX_BYTES)})")
                except dropfile.DropRefused as e:
                    box["toast"], box["dropping"] = shortmsg.problem(str(e)), None
                    return
                except Exception:  # noqa: BLE001
                    logger.exception("dropped file not read")
                    box["toast"], box["dropping"] = shortmsg.problem("Couldn't read the dropped file"), None
                    return
                box["toast"] = shortmsg.info(f"Sending {dropfile.what(drops)} ({dropfile.size_text(total)}) to the iPhone…",
                                              stay=600.0)
                target.send_drop(drops)

            threading.Thread(target=work, daemon=True, name="file-drop").start()

        def panel_info() -> dict[str, Any]:
            m = mirror
            st = (m.status if m is not None else box.get("status", "")) or ("Connected" if m is not None else "")
            rows: list[tuple[str, str]] = [("Status", st or "Connecting")]
            mode = getattr(prepare, "mode", None) or ("wifi" if args.userspace_wifi else "usb" if args.userspace else None)
            mode_name = {"usb": "USB", "wifi": "Wi-Fi"}.get(str(mode), str(mode)) if mode else ""
            if mode_name:
                rows.append(("Connection", mode_name))
            if m is not None:
                rows.append(("iPhone", models.model_name(getattr(getattr(m, "_rsd", None), "product_type", None))))
                ver = getattr(getattr(m, "_rsd", None), "product_version", None)
                if ver:
                    rows.append(("iOS", str(ver)))
                if m.battery:
                    rows.append(("Battery", f"{m.battery[0]}%" + (", charging" if m.battery[1] else "")))
                with m.stats.lock:
                    fps = sum(1 for t in m.stats.shown if now - t <= 2.0) / 2.0
                n = m.stats.restarts
                rows.append(("Video", f"{fps:.0f} fps · {n} restart{'' if n == 1 else 's'}"))
                if m.frame_geometry:
                    rows.append(("Picture", f"{disp[0]} × {disp[1]} px"))
            connected = m is not None and not m.status
            short = ("Connected" if connected else (st or "Connecting")) + (f" · {mode_name}" if connected and mode_name else "")
            avail, content_h, actual = room()
            ustatus = {"checking": "Checking…", "uptodate": "PhonyScreen is up to date.",
                       "available": f"PhonyScreen {upd.release.version} is available." if upd.release else "",
                       "downloading": f"Downloading… {int(upd.progress * 100)} %", "installing": "Installing…",
                       "refused": upd.message, "error": upd.message}.get(upd.phase, "")
            if upd.phase not in ("downloading", "installing") and upd.message and upd.phase not in ("refused", "error"):
                ustatus = upd.message
            if upd.checked_at and upd.phase in ("uptodate", "available"):
                ustatus += time.strftime(" Checked at %H:%M.", time.localtime(upd.checked_at))
            return {"connection": rows, "status_short": short, "connected": connected, "actual_ok": actual is not None,
                    "captures": str(capture.pictures_dir()), "version": __version__,
                    "update_status": ustatus,
                    "update_available": upd.release.version if upd.phase == "available" and upd.release else "",
                    "update_notes": tuple(updatecard.notes_preview(upd.release.notes))
                    if upd.phase == "available" and upd.release else (),
                    "notify_status": notifymod.STATUS_TEXT.get(center.status, center.status),
                    "notify_state": center.status,
                    "notify_phone_link": phone_link_running(),
                    "notify_as": settings["notify_as"], "notify_windows_off": center.windows_off(),
                    "cards_key": "" if getattr(tray, "cards_key_ok", None) is None else "ok" if tray.cards_key_ok else "taken",
                    "notify_apps": tuple(sorted(((aid, notifymod.app_label(aid, center.apps), bool(e.get("muted")))
                                                 for aid, e in center.apps.items()), key=lambda a: a[1].casefold())),
                    "can_install_app": upd.can_move,
                    "install_app_status": {"downloading": f"Downloading… {int(upd.move_progress * 100)} %",
                                           "starting": "Starting the setup…", "error": upd.move_message,
                                           }.get(upd.move_phase, "Into Program Files and the Start menu."),
                    "autostart_hint": autostart_hint(), "close_to_tray": bool(settings["close_to_tray"]),
                    "idle_pause": settings["idle_pause"],
                    "hello_hint": setpanel.hello_hint(hello_state["availability"], bool(settings["hello"])),
                    "inputs_found": inputs_found(), "shortcut_keys": settings["shortcut_keys"],
                    "right_click": settings["right_click"], "middle_click_lock": bool(settings["middle_click_lock"])}

        def inputs_found() -> tuple[str, ...]:
            """The kinds of input this PC has: looked at once, the first time Settings needs it (owner 2026-12-10:
            no rechecking; the filters change what's shown)."""
            if not inputs_cache:
                inputs_cache.append(inputdevices.detect())
            return inputs_cache[0]

        def open_apps() -> None:
            nonlocal apps_on, app_list
            apps_on = True
            asearch.query, asearch.selected, asearch.top = "", 0, 0
            if app_list is None:
                app_list = appsearch.AppList(photo_provider)
            if app_list.state != "ready" or time.monotonic() - app_list.loaded_at > 60:
                app_list.refresh()

        def close_apps() -> None:
            nonlocal apps_on
            apps_on = False

        def launch_app(app: appsearch.App) -> None:
            nonlocal toast, recent_apps
            close_apps()
            if app_list is None:
                return
            if idle:
                toast = shortmsg.up(shortmsg.info("Unlock the iPhone first"))
                return
            recent_apps = [app.bundle] + [b for b in recent_apps if b != app.bundle][:appsearch.RECENT - 1]
            with contextlib.suppress(Exception):
                update_config(recent_apps=recent_apps)
            fut = app_list.launch(app)

            def done(f: Any) -> None:
                e = f.exception()
                if e is not None:
                    box["toast"] = shortmsg.problem(f"Couldn't open {app.name}")
                    with contextlib.suppress(Exception):
                        pygame.event.post(pygame.event.Event(NEWFRAME))

            fut.add_done_callback(done)

        def app_press(pos: tuple[int, int]) -> bool:
            """A click while the search box is open: a match opens, elsewhere on the phone closes the box.
            True if the click was the box's (a click on the pill closes it and still counts as a pill click)."""
            hit = asearch.click(pos)
            if hit is not None:
                launch_app(hit[1])
                return True
            close_apps()
            return lay.screen.collidepoint(pos)

        def qr_press(pos: tuple[int, int], finger: Any = None) -> bool:
            """A press on the QR code's card: held until it's let go (``qr_release``). True if it was the card's: its free
            part does nothing, and nothing of it reaches the iPhone."""
            found = qr_drawn["found"]
            if found is None or not qr_hits:
                return False
            key = windowcard.hit(qr_hits, pos, round(windowcard.TOUCH * ui) if finger is not None else 0)
            if key is not None and now < qr_drawn["guard"]:  # this code has only just taken another one's place: the
                logger.info("QR code: a click just as the code changed, not used")  # click was meant for that one
            elif key is not None:
                qr_held.press(key, pos, finger, about=found)
                qr_drawn["held_t"] = now
            return key is not None or card_at.get("qr", pygame.Rect(0, 0, 0, 0)).collidepoint(pos)

        def qr_release(pos: tuple[int, int]) -> None:
            """Let go on the same button: the link of the code it was pressed on opens, its text is copied, its card goes,
            whatever has been read since (``qr_shown``)."""
            nonlocal qr_dismissed
            found = qr_held.about
            hit = qr_held.release(qr_hits, pos, ui, about=found)
            if hit is None or found is None:
                return
            if hit == "open" and found.link:
                import webbrowser

                logger.info("QR code: opening its link in the browser")
                webbrowser.open(found.link)
            elif hit == "copy":
                from phonyscreen import winclip

                if winclip.set_text(found.text, hwnd):
                    copies.came_from_us(winclip.sequence_number())  # from the phone: don't send it back
                    qr_copied.update(text=found.text, until=now + QR_COPIED)
            elif hit == "close":
                qr_dismissed = found.text

        def qr_shown() -> Optional[qrscan.Found]:
            """The code the card is about: while one of its buttons is held, the one it was pressed on, where it was then.
            The code is read again all the time; a card that moved or went meanwhile lost the click (owner 2026-12-23)."""
            if qr_held.key is not None:
                if now - qr_drawn["held_t"] < QR_HELD_MOST:
                    return qr_held.about
                qr_held.press(None, (-1, -1))  # its release never came
            return qr.found

        def draw_qr_card() -> None:
            """Under the code, or over it where there's no room: where it goes or what it says, Open link, Copy, ×."""
            before = dict(qr_hits)  # (as last drawn: what a held button is under)
            qr_hits.clear()
            found = qr_shown()
            if found is None or found.text == qr_dismissed or not got_picture or keypad_on or idle:
                qr_drawn["found"] = None
                qr_motion.leave(screen, now, ui)
                return
            was = qr_drawn["found"]
            if was is not None and was.text != found.text:
                qr_drawn["guard"] = now + QR_GUARD
            qr_drawn["found"] = found
            mouse, look = pygame.mouse.get_pos(), qrcard.look_of(found)
            copied = qr_copied["text"] == found.text and now < qr_copied["until"]
            pressed = qr_held.shown(before, mouse, ui)
            args = (look, lay.screen.w, lay.screen.h, ui)
            surf, places = qrcard.card(*args, None, pressed, copied)
            at = qrcard.place(qrscan.to_window(found.corners, found.size, rot_shown, lay.screen), lay.screen, surf.get_size(), ui)
            qr_hits.update({k: r.move(at) for k, r in places.items()})
            hover = windowcard.hit(qr_hits, mouse)
            if hover is not None and pressed is None:
                surf = qrcard.card(*args, hover, None, copied)[0]
            card_at["qr"] = surf.get_rect(topleft=at)
            qr_motion.draw(screen, surf, at, now, ui)

        def open_photos() -> None:
            """The Photos panel opened: list the camera roll (again after a while: new photos)."""
            nonlocal photo_lib, photo_thumbs
            if photo_lib is None:
                photo_lib = photos.Library(photo_provider)
                photo_thumbs = photos.Thumbs(photo_lib)
            if photo_lib.state != "ready" or time.monotonic() - photo_lib.scanned_at > 20:
                photo_lib.refresh()
                if photo_thumbs is not None:
                    photo_thumbs.forget_failures()

        def photo_actions(actions: list[tuple]) -> None:
            nonlocal photo_saver, toast
            for act in actions:
                if act[0] == "retry":
                    open_photos()
                elif act[0] == "drag" and photo_lib is not None:
                    items = act[1]
                    convert = settings["photos_format"] != "original"
                    drag_items = [dragout.DragItem(photos.out_name(it, convert), photos.opener(photo_lib, it, convert),
                                                   None if convert and it.ext in ("heic", "heif") else it.size, it.taken)
                                  for it in items]
                    image = ppanel.drag_image(items, photo_thumbs, ui)
                    off = (image[0] // 3, image[1] * 2 // 3) if image else (0, 0)
                    d = dragout.start_drag(drag_items, image, off, hwnd, on_finish=lambda d: box.__setitem__("drag_done", d))
                    if d is not None:
                        photo_drags.append(d)
                        logger.info("photos: dragging %d item(s) out", len(items))
                elif act[0] == "save" and photo_lib is not None:
                    if photo_saver is not None and not photo_saver.finished:
                        toast = shortmsg.up(shortmsg.info("Still saving the last ones"))
                        continue
                    folder = str(capture.pictures_dir().parent / "iPhone")
                    photo_saver = photos.Saver(photo_lib, act[1], folder, settings["photos_format"] != "original")
                    photo_cache["save_told"] = False

        def draw_photos() -> None:
            info = {"connected": photo_provider() is not None, "tick": int(now * 10)}
            sv = photo_saver
            if sv is not None and not sv.finished:
                info["saving"] = (f"Saving {sv.done + 1} of {len(sv.items)}…", sv.current)
            hp = (ppanel.hover, ppanel.pressed_shown)
            key = ((lay.panel.size, ui, ppanel.tab, int(ppanel.scroll), tuple(ppanel.selected),
                    photo_versions(), info.get("saving"), info["connected"], style.theme,
                    info["tick"] if photo_lib is None or photo_lib.state == "scanning" else 0), hp)
            if photo_cache.get("key") != key:
                old_key, old_surf, old_hits = photo_cache.get("key"), photo_cache.get("surf"), dict(ppanel._hits)
                surf = pygame.Surface(win_size, pygame.SRCALPHA)
                ppanel.draw(surf, lay.panel, ui, photo_lib, photo_thumbs, info)
                new = surf.subsurface(lay.panel).copy()
                if theme_change["photos"] and old_surf is not None and old_surf.get_size() == new.get_size():
                    photo_fade.start(old_surf, new, [new.get_rect()], now, uianim.THEME_FADE,
                                     under=style.THEMES["dark" if style.theme == "light" else "light"]["PANEL"], wait=True)
                    theme_drawn()
                elif (old_key is not None and old_surf is not None and old_surf.get_size() == new.get_size()
                      and old_key[0][2] != key[0][2] and old_key[0][8] == key[0][8]):
                    # another tab: its grid cross-fades (only below the tabs: their thumb glides by itself), laid on
                    # the panel's colour (opaque: blends ~3 times faster), paced like a theme fade (FADE_PACE)
                    photo_fade.start(old_surf, new, [ppanel.grid_area(lay.panel)], now, uianim.GRID_FADE,
                                     under=style.PANEL)
                elif old_key is not None and old_surf is not None and old_key[0] == key[0]:
                    was_pressed = old_key[1][1]
                    dur = (uianim.PRESS_IN if ppanel.pressed_shown and ppanel.pressed_shown != was_pressed
                           else uianim.PRESS_OUT if was_pressed and was_pressed != ppanel.pressed_shown
                           else uianim.HOVER_FADE)
                    photo_fade.start(old_surf, new, hover_rects([*old_key[1], *hp], old_hits, ppanel._hits, (), lay.panel),
                                     now, dur)
                elif old_surf is not None:
                    photo_fade.carry_on(old_surf, new, now)
                photo_cache.update(key=key, surf=new, seen=photo_versions())
                if old_surf is not None and ppanel.arrived:
                    ppanel.keep_grey(old_surf, lay.panel.topleft)  # (thumbnails that just came fade from grey)
                if photo_thumbs is not None:
                    photo_thumbs.want(ppanel.visible())
            theme_change["photos"] = False
            screen.blit(photo_cache["surf"], lay.panel.topleft)
            # the tabs' thumb in motion, thumbnails fading in
            fade_with_live(photo_fade, lambda: ppanel.draw_live(screen, now), now, lambda: draw_thumb_fades(now))

        def apply_size_mode(mode: str) -> None:
            avail, content_h, actual = room()
            settings["size_mode"] = mode
            spanel.pending.pop("size_mode", None)
            begin_resize_morph()
            set_target(sizing.target_height(mode, float(settings["size"]), content_h, avail, actual))
            end_resize()
            update_config(settings=settings)

        def panel_actions(actions: list[tuple]) -> None:
            nonlocal show_stats, size_pending
            for act in actions:
                if act[0] == "set" and act[1] == "size_mode":
                    _avail, _content_h, actual = room()
                    mode = act[2]
                    if mode == "actual" and actual is None:
                        continue
                    if "size_mode" in spanel.glides and minimize.animations_enabled():
                        # the thumb glides to the new size first, then the window resizes: the resize morph takes
                        # the window's picture, which would show the thumb on the old size (owner 2026-12-18)
                        spanel.show_choice("size_mode", mode)
                        size_pending = (mode, time.perf_counter() + SIZE_AFTER_GLIDE)
                    else:
                        apply_size_mode(mode)
                elif act[0] == "set" and act[1] == "theme":
                    settings["theme"] = act[2]
                    update_config(settings=settings)
                    if style.set_theme(style.resolve(act[2])):
                        theme_changed(now)
                elif act[0] == "set" and act[1] == "tray_effect":
                    settings["tray_effect"] = act[2]
                    minimizer.set_effect(act[2])
                    update_config(settings=settings)
                elif act[0] == "set":
                    settings[act[1]] = act[2]
                    if act[1] == "pc_volume":  # the slider: heard as it moves (and it un-mutes)
                        vol.from_settings(float(act[2]), now)
                        volume_changed()
                    if act[1] in ("shortcut_inputs", "shortcut_keys", "right_click", "photos_format", "notify_front",
                                  "notify_as", "notify_corner", "idle_pause", "when_hidden", "hide_bar"):  # a click: saved now
                        update_config(settings=settings)
                    if act[1] == "notify_corner":
                        update_cards()  # the cards on screen move there
                elif act[0] == "toggle" and act[1].startswith("notify_app:"):
                    entry = center.apps.setdefault(act[1].partition(":")[2], {})
                    entry["muted"] = not entry.get("muted")
                    update_config(notify_apps=center.apps)
                elif act[0] == "toggle" and act[1] == "autostart":
                    if not autostart_state["busy"]:
                        autostart_toggle()
                elif act[0] == "toggle" and act[1] == "hello":  # v0.7 R13
                    if not settings["hello"]:
                        hello_availability("enable")  # on once Windows says it can ask (HELLO_EVENT)
                    elif hello_gate.covered:
                        hello_ask("click on the switch")  # never off from behind the cover: show the phone first
                    else:
                        settings["hello"] = False
                        hello_gate.set_enabled(False, time.monotonic())
                        update_config(settings=settings)
                elif act[0] == "toggle":
                    key = act[1]
                    settings[key] = not settings[key]
                    if key == "usb_only":
                        cable_only_changed()
                    show_stats = bool(settings["stats"])
                    if key == "sound" and mirror is not None:
                        mirror.set_sound(bool(settings["sound"]))
                    if key == "mute_phone" and mirror is not None:
                        mirror.set_mute_phone(bool(settings["mute_phone"]))
                    if key == "smooth_picture" and mirror is not None:
                        mirror.picture_buffer = bool(settings["smooth_picture"])
                    if key == "on_top":
                        set_always_on_top(on_top_now())
                    update_config(settings=settings)
                elif act[0] == "button" and act[1] == "open_captures":
                    capture.open_folder(capture.pictures_dir())
                elif act[0] == "button" and act[1] == "check_updates":
                    upd.check(manual=True)
                    update_config(update_checked=time.time())
                elif act[0] == "button" and act[1] == "install_update":
                    upd.install(restart_args())
                elif act[0] == "button" and act[1] == "install_app":
                    install_app()
                elif act[0] == "button" and act[1] == "notify_bluetooth":
                    with contextlib.suppress(Exception):
                        os.startfile("ms-settings:bluetooth")  # type: ignore[attr-defined]
                elif act[0] == "button" and act[1] == "notify_windows":  # where PhonyScreen's are turned on again
                    with contextlib.suppress(Exception):
                        os.startfile("ms-settings:notifications")  # type: ignore[attr-defined]
                elif act[0] == "button" and act[1] == "notify_mobile_devices":  # where Phone Link's are turned off
                    with contextlib.suppress(Exception):
                        os.startfile("ms-settings:mobile-devices")  # type: ignore[attr-defined]
                elif act[0] == "button" and act[1] == "notify_test":
                    center.test_note()
                    update_cards()
                elif act[0] == "button" and act[1] == "notify_test_call":
                    center.test_call()
                    update_cards()
                elif act[0] == "button" and act[1] == "report":
                    make_report()
                elif act[0] == "button" and act[1] == "gestures":  # Settings › Help: the gestures' own page
                    spanel.page, spanel.scroll = "Input", 0.0
                elif act[0] == "button" and act[1] == "known_issues":
                    problem_report.open_page(problem_report.KNOWN_ISSUES_URL)
                elif act[0] == "button" and act[1] == "setup_guide":
                    problem_report.open_page(problem_report.SETUP_GUIDE_URL)
                elif act[0] == "button" and act[1] == "support":
                    support.open_page()
                    logger.info("support: page opened from Settings")
                elif act[0] == "button" and act[1] == "release_notes" and upd.release is not None:
                    import webbrowser

                    webbrowser.open(upd.release.page)

        def layout_moved() -> bool:
            """The layout changed since the last picture: a press now was aimed at a picture that's gone."""
            return shown["gen"] != shown["drawn_gen"]

        def ui_under(pos: tuple[int, int]) -> Optional[str]:
            """PhonyScreen's own UI under ``pos`` in the last picture (``shown``): its name, "layout" when the layout
            changed since that picture, None when it was the phone's."""
            if layout_moved():
                return "layout"
            return next((k for k, r in shown["ui"].items() if r.collidepoint(pos)), None)

        def card_press(pos: tuple[int, int], finger: Any = None) -> bool:
            """A left click or a finger on one of the cards over the phone (the order the window checks them in)."""
            return (recording_press(pos, finger) or tips_press(pos, finger) or support_press(pos) or drop_card_press(pos) or report_card_press(pos)
                    or old_copy_press(pos) or qr_press(pos, finger))

        def tips_press(pos: tuple[int, int], finger: Any = None) -> bool:
            """The tips card: a button is held until it's let go (``tips_release``)."""
            key = windowcard.hit(tips_hits, pos, round(windowcard.TOUCH * ui) if finger is not None else 0) if tips_on else None
            if key is not None:
                tips_held.press(key, pos, finger)
            return key is not None

        def tips_release(pos: tuple[int, int]) -> None:
            """Got it / × put it away for good; All gestures too, and opens them (Settings › Input)."""
            nonlocal tips_on, photos_on
            key = tips_held.release(tips_hits, pos, ui)
            if key is None:
                return
            tips_on = False
            with contextlib.suppress(Exception):
                update_config(tips_shown=True)
            logger.info("tips: put away")
            if key == "all":
                photos_on = False
                if not settings_on:
                    bar_action("settings")
                spanel.page, spanel.scroll = "Input", 0.0

        def draw_tips() -> None:
            """Near the top of the phone, after the first picture; not over the keypad, mini mode or another card, nor
            where it doesn't fit (a small phone on its side: it waits)."""
            before, mouse = dict(tips_hits), pygame.mouse.get_pos()  # as last drawn
            tips_hits.clear()
            if (not tips_on or not got_picture or mini or keypad_on or idle or apps_on or menu_on
                    or hello_gate.covered or box.get("old_copy") is not None or box.get("offer_install")):
                tips_motion.leave(screen, now, ui)
                return
            pressed = tips_held.shown(before, mouse, ui)
            card, hits = tips_card(introcards.width_of(lay.screen.w, ui), ui,
                                   windowcard.hit(before, mouse) if tips_held.key is None else None, pressed)
            top = max(px_ui(44), int(lay.screen.h * 0.065))
            if card.get_height() > lay.screen.h - px_ui(12):
                tips_motion.leave(screen, now, ui)
                return
            at = (lay.screen.centerx - card.get_width() // 2, lay.screen.y + min(top, (lay.screen.h - card.get_height()) // 2))
            tips_motion.draw(screen, card, at, now, ui)
            card_at["tips"] = card.get_rect(topleft=at)
            tips_hits.update({k: r.move(at) for k, r in hits.items()})

        def support_press(pos: tuple[int, int]) -> bool:
            """The support card: Support opens the page; Support, Not now and × all put it away."""
            nonlocal support_on
            hit = next((k for k, r in support_hits.items() if r.collidepoint(pos)), None)
            if hit is None or not support_on:
                return False
            support_on = False
            if hit == "support":
                support.open_page()
            logger.info("support card: %s", "page opened" if hit == "support" else "put away")
            return True

        def draw_support() -> None:
            """Where the tips card goes, never with it: after the first picture, with nothing else open."""
            mouse = pygame.mouse.get_pos()
            hover = next((k for k, r in support_hits.items() if r.collidepoint(mouse)), None)
            support_hits.clear()
            if (not support_on or tips_on or not got_picture or mini or keypad_on or idle or apps_on or menu_on
                    or settings_on or photos_on or hello_gate.covered or box.get("old_copy") is not None
                    or box.get("offer_install") or drop_state.get("card") is not None):
                card_icon.clear()
                return
            if not cfg.get("support_shown"):  # once: whatever happens to it, this session is its only one
                cfg["support_shown"] = True
                with contextlib.suppress(Exception):
                    update_config(support_shown=True)
                logger.info("support card: shown")
            w = lay.screen.w - px_ui(24)
            icon: dict = {}
            card, hits = support_card(w, ui, hover, icon)
            x, y = lay.screen.x + px_ui(12), lay.screen.y + max(px_ui(52), int(lay.screen.h * 0.07))
            screen.blit(card, (x, y))
            card_at["support"] = card.get_rect(topleft=(x, y))
            support_hits.update({k: r.move(x, y) for k, r in hits.items()})
            if icon:
                steam.warm(icon["size"], icon["color"])
                card_icon.update(centre=(icon["centre"][0] + x, icon["centre"][1] + y), size=icon["size"],
                                 color=icon["color"], surf=card, at=(x, y))
                card_steam(now, force=True)

        def drop_card_press(pos: tuple[int, int]) -> bool:
            """The card after a drop (v0.7 R17): Open Files, Paste (Cmd+V on the phone: text and pictures), ×."""
            hit = next((k for k, r in drop_card_hits.items() if k != "card" and r.collidepoint(pos)), None)
            card = drop_state.get("card")
            if card is None:
                return False
            if hit is None:  # on the card but no button: used up, not a tap on the phone under it
                return "card" in drop_card_hits and drop_card_hits["card"].collidepoint(pos)
            if hit == "files":
                logger.info("file drop: opening Files")
                card["opened"], card["until"] = True, time.perf_counter() + DROP_CARD_SECONDS
                fut = appsearch.open_on_phone(photo_provider, FILES_APP)

                def done(f: Any) -> None:
                    if f.exception() is not None:
                        box["toast"] = shortmsg.problem("Couldn't open Files on the iPhone")
                        with contextlib.suppress(Exception):
                            pygame.event.post(pygame.event.Event(NEWFRAME))

                fut.add_done_callback(done)
            elif hit == "paste" and mirror is not None:
                logger.info("file drop: pasting on the phone")
                for e in (("key", True, CMD_KEYSYM), ("key", True, pygame.K_v), ("key", False, pygame.K_v),
                          ("key", False, CMD_KEYSYM)):  # (not Ctrl+V's path: that sends Windows' clipboard first)
                    mirror.post_input(*e)
                drop_state["card"] = None
            elif hit == "close":
                drop_state["card"] = None
            return True

        def pass_card_press(pos: tuple[int, int], finger: Any = None) -> bool:
            """The passcode card: Number pad and × are held until they're let go; anywhere else on it does nothing."""
            if not pass_card["on"] or "card" not in pass_hits or not pass_hits["card"].collidepoint(pos):
                return False
            buttons = {k: r for k, r in pass_hits.items() if k != "card"}
            key = windowcard.hit(buttons, pos, round(windowcard.TOUCH * ui) if finger is not None else 0)
            if key is not None:
                pass_held.press(key, pos, finger)
            return True

        def pass_card_release(pos: tuple[int, int]) -> None:
            nonlocal keypad_on, keypad_last
            key = pass_held.release({k: r for k, r in pass_hits.items() if k != "card"}, pos, ui)
            if key is not None:
                pass_card["on"] = False
            if key == "pad":
                keypad_on, keypad_last = True, now

        def draw_pass_card() -> None:
            """Near the bottom of the phone, after a click woke it."""
            before, mouse = {k: r for k, r in pass_hits.items() if k != "card"}, pygame.mouse.get_pos()
            pass_hits.clear()
            if not pass_card["on"] or keypad_on or hello_gate.covered or apps_on or menu_on:
                pass_motion.leave(screen, now, ui)
                return
            pressed = pass_held.shown(before, mouse, ui)
            surf, hits = passcode_card(introcards.width_of(lay.screen.w, ui), ui, keypad_digits,
                                       windowcard.hit(before, mouse) if pass_held.key is None else None, pressed)
            narrow = lay.screen.w < introcards.NARROW * ui
            y = lay.screen.bottom - surf.get_height() - max(px_ui(22 if narrow else 32), int(lay.screen.h * 0.045))
            at = (lay.screen.centerx - surf.get_width() // 2, max(lay.screen.y + px_ui(6), y))
            pass_motion.draw(screen, surf, at, now, ui)
            pass_hits.update({k: r.move(at) for k, r in hits.items()})
            pass_hits["card"] = surf.get_rect(topleft=at)

        def draw_drop_card() -> None:
            """After a drop, near the bottom of the phone, until used, closed or DROP_CARD_SECONDS."""
            mouse = pygame.mouse.get_pos()
            hover = next((k for k, r in drop_card_hits.items() if k != "card" and r.collidepoint(mouse)), None)
            drop_card_hits.clear()
            card = drop_state.get("card")
            if card is not None and time.perf_counter() > card["until"]:
                drop_state["card"] = card = None
            if card is None or hello_gate.covered or apps_on or menu_on or keypad_on:
                return
            w = lay.screen.w - px_ui(24)
            surf, hits = drop_card(w, ui, card["kind"], card["lines"], card["opened"], hover)
            x = lay.screen.x + px_ui(12)
            y = lay.screen.bottom - surf.get_height() - max(px_ui(40), int(lay.screen.h * 0.06))  # above the home bar
            screen.blit(surf, (x, y))
            drop_card_hits.update({k: r.move(x, y) for k, r in hits.items()})
            drop_card_hits["card"] = surf.get_rect(topleft=(x, y))  # the rest of the card: no tap on the phone

        def old_copy_press(pos: tuple[int, int]) -> bool:
            hit = next((k for k, r in old_hits.items() if r.collidepoint(pos)), None)
            folder = box.get("old_copy")
            if hit in ("install", "notnow") and box.get("offer_install"):
                box["offer_install"] = False
                if hit == "install":
                    install_app()
                else:
                    update_config(install_offered=True)
                    logger.info("install: offer declined (Settings > About still has it)")
                return True
            if hit is None or folder is None:
                return False
            box["old_copy"] = None
            if hit == "keep":
                with contextlib.suppress(Exception):
                    kept = list(load_config().get("kept_copies") or [])
                    update_config(kept_copies=(kept + [str(folder)])[-20:])
                logger.info("old copies: kept (%s)", logwords.folder(folder))
            elif hit == "remove":
                def work() -> None:
                    from phonyscreen import oldcopies

                    size = oldcopies.folder_size(folder)
                    why = oldcopies.remove(folder, oldcopies.current_dir())
                    box["toast"] = (shortmsg.ok(f"Removed the older copy ({size // (1 << 20)} MB)") if why is None
                                    else shortmsg.problem(f"Couldn't remove it: {why}"))
                    with contextlib.suppress(Exception):
                        pygame.event.post(pygame.event.Event(NEWFRAME))

                threading.Thread(target=work, daemon=True, name="old-copy-remove").start()
            return True

        def wrap_path(text: str, size: int, max_w: int) -> list[str]:
            """A folder path in lines that break after a backslash (it has no spaces to break at)."""
            f = style.font(size)
            parts = [p_ + "\\" for p_ in text.split("\\")]
            parts[-1] = parts[-1][:-1]
            out, line = [], ""
            for part in parts:
                if line and f.size(line + part)[0] > max_w:
                    out.append(line)
                    line = part
                else:
                    line += part
            return out + ([line] if line else [])

        def draw_old_copy_card() -> None:
            """Near the top of the phone: where the older copy is, Remove / Keep."""
            old_hits.clear()
            folder = box.get("old_copy")
            offer = folder is None and box.get("offer_install")
            if (folder is None and not offer) or keypad_on:
                return
            fs, small = max(12, round(13 * ui)), max(11, round(12 * ui))
            pad = px_ui(14)
            w = lay.screen.w - px_ui(24)
            if offer:  # a zip copy, once (owner 2026-12-10: try it from the zip, then install)
                lines = [("Install PhonyScreen?", style.ON_DARK, "semibold"),
                         ("Into Program Files and the Start menu;", style.ON_DARK_SOFT, "regular"),
                         ("this zip folder is removed.", style.ON_DARK_SOFT, "regular"),
                         ("Your settings stay.", style.ON_DARK, "regular")]
                buttons = (("install", "Install", True), ("notnow", "Not now", False))
            else:
                lines = [("An older PhonyScreen is in", style.ON_DARK, "semibold")]
                path_lines = wrap_path(str(folder), small, w - 2 * pad)
                lines += [(ln, style.ON_DARK_SOFT, "regular") for ln in path_lines[:3]]
                lines.append(("Remove it? Your settings stay.", style.ON_DARK, "regular"))
                buttons = (("remove", "Remove", True), ("keep", "Keep", False))
            imgs = [style.text(t, fs if k == 0 or k == len(lines) - 1 else small, c, wt) for k, (t, c, wt) in enumerate(lines)]
            bh = px_ui(32)
            h = pad + sum(i.get_height() + px_ui(3) for i in imgs) + px_ui(8) + bh + pad
            x, y = lay.screen.x + px_ui(12), lay.screen.y + max(px_ui(52), int(lay.screen.h * 0.07))
            card_at["old_copy"] = pygame.Rect(x, y, w, h)
            screen.blit(style.round_rect(w, h, px_ui(16), (28, 28, 31, 245)), (x, y))
            screen.blit(style.round_rect(w, h, px_ui(16), (70, 70, 76), 1), (x, y))
            ty = y + pad
            for img in imgs:
                screen.blit(img, (x + pad, ty))
                ty += img.get_height() + px_ui(3)
            ty += px_ui(8)
            mouse = pygame.mouse.get_pos()
            bx = x + w - pad
            for key, label, filled in buttons:
                img = style.text(label, small, style.ON_ACCENT if filled else style.ON_DARK, "semibold")
                r = pygame.Rect(0, ty, img.get_width() + px_ui(28), bh)
                r.right = bx
                hover = r.collidepoint(mouse)
                if filled:
                    screen.blit(style.round_rect(r.w, r.h, r.h / 2, style.BLUE_HOVER if hover else style.BLUE), r.topleft)
                else:
                    screen.blit(style.round_rect(r.w, r.h, r.h / 2, (255, 255, 255, 50 if hover else 28)), r.topleft)
                style.blit_center(screen, img, r.center)
                old_hits[key] = r
                bx = r.x - px_ui(8)

        def draw_messages() -> int:
            """The recording sign and the short message, over the cards' free side (shortmsg.places). How far down the
            picture they reach near its top (in ``view``), for the lines under them."""
            before = dict(rec_hits)
            rec_hits.clear()
            m, mouse = mirror, pygame.mouse.get_pos()
            recorder = m.recorder if m is not None else None
            parts: list[tuple[str, pygame.Surface]] = []
            stop = None
            if recorder is not None:
                held = rec_held.shown(before, mouse, ui) is not None
                surf, stop = shortmsg.sign(recorder.seconds, lay.screen.w, ui, mini,
                                           rec_held.key is None and windowcard.hit(before, mouse) is not None, held)
                parts.append(("sign", surf))
            if toast is not None:
                parts.append(("message", shortmsg.bubble(toast[0], lay.screen.w, ui)))
            cards = [*card_at.values(), *fail_hits.values(), *fail_keep]
            cards += [hits["card"] for hits in (drop_card_hits, report_hits, pass_hits) if "card" in hits]
            at = shortmsg.places([s.get_size() for _k, s in parts], lay.screen, cards, ui)
            bottom, up = 0, set()
            for (kind, surf), pos in zip(parts, at):
                up.add(kind)
                (rec_motion if kind == "sign" else msg_motion).draw(screen, surf, pos, now, ui)
                if pos[1] < lay.screen.centery:
                    bottom = pos[1] + surf.get_height() + px_ui(6) - view.get_abs_offset()[1]
                if kind == "sign":
                    card_at["recording"] = surf.get_rect(topleft=pos)  # (a press on it never reaches the iPhone)
                    if stop is not None:
                        rec_hits["stop"] = stop.move(pos)
            for kind, motion in (("sign", rec_motion), ("message", msg_motion)):
                if kind not in up:
                    motion.leave(screen, now, ui)
            return bottom

        def recording_press(pos: tuple[int, int], finger: Any = None) -> bool:
            """A press on the recording sign: its Stop button is held until it's let go. True: it was the sign's."""
            key = windowcard.hit(rec_hits, pos, round(windowcard.TOUCH * ui) if finger is not None else 0)
            if key is not None:
                rec_held.press(key, pos, finger)
            return key is not None or (bool(rec_hits) and card_at.get("recording", pygame.Rect(0, 0, 0, 0)).collidepoint(pos))

        def recording_release(pos: tuple[int, int]) -> None:
            if rec_held.release(rec_hits, pos, ui) == "stop" and mirror is not None and mirror.recorder is not None:
                logger.info("recording: stopped with the sign's button")
                toggle_recording()

        def take_screenshot() -> None:
            nonlocal toast, flash_until
            m = mirror
            frame = getattr(m, "last_av_frame", None) if m is not None else None
            g = getattr(m, "frame_geometry", None)
            if frame is None or not g:
                toast = shortmsg.up(shortmsg.info("No picture to save yet"))
                return
            flash_until = now + 0.25
            hwnd_now, rot_now, share = hwnd, rot_shown, bool(settings["clipboard"]) or True

            def clip(png: bytes) -> bool:
                from phonyscreen import winclip

                formats = winclip.image_formats(png)
                ok = bool(formats) and winclip.set_formats(formats, hwnd_now)
                box["clip_seqno"] = winclip.sequence_number()  # ours: don't send it to the phone
                return ok

            def work() -> None:
                try:
                    _path, copied = capture.save_screenshot(frame, (g[2], g[3]), rot_now, clip if share else None)
                    box["toast"] = shortmsg.ok("Screenshot saved" + (" and copied" if copied else ""))
                except Exception as e:
                    logger.warning("screenshot failed: %s", describe(e))
                    box["toast"] = shortmsg.problem("Couldn't save the screenshot")
                with contextlib.suppress(Exception):
                    pygame.event.post(pygame.event.Event(NEWFRAME))

            threading.Thread(target=work, daemon=True, name="screenshot").start()

        def toggle_recording() -> None:
            nonlocal toast
            m = mirror
            if m is None:
                return
            if m.recorder is None:
                g = m.frame_geometry
                rec = capture.Recorder(visible=(g[2], g[3]) if g else None)
                try:
                    rec.start(getattr(m, "last_av_frame", None) if on_screen["mirror"] is m and not idle else None)
                except Exception as e:
                    toast = shortmsg.up(shortmsg.problem(f"Couldn't record: {describe(e)}"))
                    return
                m.recorder = rec
                if not settings["sound"]:
                    toast = shortmsg.up(shortmsg.info("Recording without sound: Sound on this PC is off"))
            else:
                rec, m.recorder = m.recorder, None
                toast = shortmsg.up(shortmsg.info("Saving the recording…", stay=60.0))

                def finish() -> None:
                    path = rec.stop()
                    box["toast"] = (shortmsg.ok("Recording saved in Videos › PhonyScreen") if path
                                    else shortmsg.problem("Recording failed"))
                    with contextlib.suppress(Exception):
                        pygame.event.post(pygame.event.Event(NEWFRAME))

                threading.Thread(target=finish, daemon=True, name="recorder-stop").start()

        def apply_tray_pause() -> None:
            """Hidden in the tray with the setting on: the phone sends no picture or sound (its camera and
            speaker are its own again), the connection stays. Not while recording. Also called every
            turn of the loop: a connection made while hidden pauses too."""
            m = mirror
            if m is None or not hasattr(m, "set_tray_paused"):
                return
            back = time.perf_counter() < tray_back["until"]  # just back from the tray: the window settles first
            want = bool((window_hidden or (back and m.tray_paused)) and pauses_when_hidden(settings)
                        and m.recorder is None)
            if want != m.tray_paused:
                # "Lock" = pause and lock together (v0.7.3): pressed as the pause starts, so never over a recording
                # that runs on (it pauses, and locks, once the recording ends), and before the streams stop (it
                # needs the screen state)
                if want and window_hidden and settings["when_hidden"] == "lock":
                    m.request_lock("hidden in the tray")
                m.set_tray_paused(want)

        apply_tray_pause()

        def tray_target() -> Optional[taskbar.Target]:
            """Where the tray animation flies: our tray icon (Windows says where), else the ^ arrow."""
            if tray is None or not tray.ok or not settings["close_to_tray"]:
                return None  # (the animation belongs to the close button's setting: greyed out without it)
            with contextlib.suppress(Exception):
                rect = tray.icon_rect() if hasattr(tray, "icon_rect") else None
                return taskbar.locate_tray(rect)
            return None

        def tray_picture() -> tuple[Optional[tuple[int, int, int, int]], Callable[[], pygame.Surface]]:
            """Where the tray animation starts or lands and its picture: the window with its shadow and hairlines
            (owner 2026-12-14: out of the tray, the shadow came a moment after the window: a hitch at the end).
            Without a shadow, the window alone."""
            wr = winwindow.window_rect(hwnd)
            framed = win_shadow.framed(shaped_snapshot(whole=True)) if wr is not None else None
            if framed is None:
                return wr, shaped_snapshot
            pic, m = framed
            return (wr[0] - m, wr[1] - m, wr[2] + m, wr[3] + m), lambda: pic

        def hide_to_tray() -> None:
            """The close button (setting on) and the hotkey: hidden, still connected; the tray brings it back."""
            nonlocal window_hidden, menu_on, settings_on, photos_on, toast
            if hello_gate.blocks_hide():  # Windows Hello's dialog is up: hidden now, it'd be left on screen and the
                toast = shortmsg.up(shortmsg.info(hellomod.HIDE_WAIT))  # next request fail (#239). (A toast too:
                logger.info("not hidden: Windows Hello is asking")  # the dialog covers the cover's note)
                return
            if hello_gate.hidden():  # (safety net) a request still open: dropped, asked again on the return
                hello_asker.cancel_ask()
                hello_up["on"] = False
            menu_on = False
            bar.hover = None
            pill_fader.finish()
            rect, picture = tray_picture()  # (with the shadow: it goes with the window, under the animation)
            minimizer.hide(rect, tray_target(), picture,
                           lambda: (winwindow.hide_window(hwnd), win_shadow.hide()),  # Settings > Tray and mini mode >
                           arrived=tray.pulse if tray is not None and hasattr(tray, "pulse") else None)  # Animation
            window_hidden = True
            logger.info("hidden in the tray")
            if pauses_when_hidden(settings) and mirror is not None and mirror.recorder is None:
                # its streams stop: back from the tray, that picture would be an old one (owner 2026-12-14). Blurred
                # from now on (drawn so while hidden, so the animation out of the tray shows it so too), until the
                # phone sends a new one
                tray_stale["seq"] = last_seq
                pygame.event.post(pygame.event.Event(NEWFRAME))
            if settings_on or photos_on:  # it comes back without them (owner 2026-12-14). The window is hidden now
                settings_on = photos_on = False  # (the animation took its picture first): it changes size unseen,
                relayout()  # and is drawn again at that size before it comes back
                pygame.event.post(pygame.event.Event(NEWFRAME))
            apply_tray_pause()  # (with "Lock": the lock too)
            if tray is not None and not load_config().get("tray_hint_shown"):
                tray.notify("PhonyScreen is still running",
                            f"It's in the tray, next to the clock. {traymod.HOTKEY_TEXT} shows it again. "
                            "To quit, right-click the icon.")
                with contextlib.suppress(Exception):
                    update_config(tray_hint_shown=True)

        def paint_hello_cover() -> None:
            """The cover over the phone's screen now, in the window's picture (drawn and shown)."""
            if "error" in box and not got_picture:
                return  # "Couldn't connect" stays, with its buttons
            if layout_waits or not fits_screen():
                return  # (minimized: nothing to cover on screen)
            view_ = screen.subsurface(pygame.Rect(bz, bz, disp[0], y0 + disp[1]))
            view_.fill((0, 0, 0), pygame.Rect(0, y0, disp[0], disp[1]))
            draw_hello(view_, y0, disp[0], disp[1], hello_gate.asking, hello_gate.note, ui)
            draw_bezel(screen, y0, disp[0], disp[1], bz, ui)
            pygame.display.flip()

        def hello_ask(why: str, retry: bool = False) -> None:
            """Windows' Hello dialog for our window, or with no owner window after interrupted answers in a row
            (``Gate.windowless``; the answer comes as HELLO_EVENT) and for the one ``retry`` we make by ourselves.
            ``why`` is only for the log."""
            if hello_gate.can_ask() and not hello_asker.busy():  # (busy: a cancelled request still ending)
                hello_gate.begin(retry)
                hello_state["retry_until"] = None
                hello_up["on"] = True
                set_always_on_top(False)  # (Windows' dialog would open behind a window kept on top)
                hello_asker.ask(hwnd, windowless=retry or hello_gate.windowless(),
                                about=hellomod.about_request(why, hwnd))

        def hello_front(t: float) -> bool:
            """Our window is shown and has been the one in front for ``STEADY`` s: only then does PhonyScreen ask by itself.
            Windows' dialog opens on top of the window in front, and a face's answer only counts with it there."""
            ok = (focus["on"] and not window_hidden and not minimizer.morphing and winwindow.is_on_screen(hwnd)
                  and winwindow.is_foreground(hwnd) is not False)
            since = hello_state["front_t"] = (hello_state["front_t"] or t) if ok else None
            return since is not None and t - since >= hellomod.STEADY

        def show_from_tray() -> None:
            nonlocal window_hidden, photos_on, keypad_on
            if hello_up["on"] and not window_hidden:  # Windows Hello is asking: its dialog comes to the front, not us
                hello_asker.bring()
                return
            if not window_hidden:  # on screen already (behind other windows) or minimized: to the front, and the tray
                winwindow.show_window(hwnd)  # animation only from the tray (owner 2026-12-10: it played on every
                return  # tray click while the window was on screen)
            idle_resume("shown again")
            hello_gate.returning(time.monotonic())
            hello_state["auto"] = "back from the tray"
            if hello_gate.covered:  # covered before the tray animation takes the window's picture
                keypad_on = False
                if apps_on:
                    close_apps()
                if photos_on:  # (the phone's photos are the phone's too)
                    photos_on = False
                    relayout()
                paint_hello_cover()
            rect, picture = tray_picture()
            minimizer.show(rect, tray_target(), picture,  # the window and its shadow land together
                           lambda: (winwindow.show_window(hwnd), win_shadow.show()))
            win_shadow.show()  # (no animation: shown with the window already)
            window_hidden = False
            tray_back["until"] = time.perf_counter() + TRAY_RESUME_AFTER  # then the phone's picture and sound
            apply_tray_pause()

        def set_mini(on: bool, by: str) -> None:
            """Mini mode on / off: a small phone, always on top, slim pill; each mode keeps its own position. ``by``: what
            the user pressed, for the log."""
            nonlocal mini, settings_on, menu_on, normal_pos, mini_pos, place_mini
            if on == mini:
                return
            begin_resize_morph()
            wp = window_position()
            if on:
                normal_pos = wp or normal_pos
                settings_on = menu_on = False
                mini = True
                place_mini = mini_pos is None
                set_target(mini_size())
                relayout(force=True)  # snapping: into its corner of this monitor
                if mini_pos is not None and not settings["mini_snap"]:
                    winwindow.move_window(hwnd, *mini_pos)
            else:
                mini_pos = wp or mini_pos
                mini = False
                place_mini = False
                set_target(size_from_settings())
                relayout(force=True)
                if normal_pos is not None:
                    winwindow.move_window(hwnd, *normal_pos)
            bar.mini = mini
            end_resize()  # (its relayout keeps mini mode in its corner; the full size grows from its top-left)
            logger.info("mini mode %s (%s)", "on" if mini else "off", by)
            with contextlib.suppress(Exception):
                update_config(mini=mini, **({"mini_pos": list(mini_pos)} if mini_pos else {}),
                              **({"window_pos": list(normal_pos)} if normal_pos else {}))

        def snap_after_drag() -> None:
            """Mini mode, dropped after a drag: slide into the nearest corner of the monitor it's on now."""
            nonlocal mini_corner, mini_pos
            wr = winwindow.window_rect(hwnd)
            if not (mini and settings["mini_snap"]) or wr is None:
                return
            wa = winwindow.work_area(hwnd, screen_wh)
            mini_corner = nearest_corner(wr, wa)
            x1, y1 = corner_position(mini_corner, (wr[2] - wr[0], wr[3] - wr[1]), wa, px_ui(16))
            x0, y0_ = wr[0], wr[1]
            steps = 8
            for i in range(1, steps + 1):  # ~0.1 s, easing out
                f = 1 - (1 - i / steps) ** 3
                winwindow.move_window(hwnd, round(x0 + (x1 - x0) * f), round(y0_ + (y1 - y0_) * f))
                time.sleep(0.012)
            mini_pos = (x1, y1)
            with contextlib.suppress(Exception):
                update_config(mini_corner=mini_corner, mini_pos=list(mini_pos))

        def volume_changed() -> None:
            """The volume button, its slider, the wheel, F11 / F12 or Settings › Sound changed it: heard at once,
            saved a moment later (``volume_tick``)."""
            nonlocal redraw
            redraw = True
            settings["pc_volume"] = vol.level
            if vol.sound and not settings["sound"]:  # turned up, or un-muted by a click: "Sound on this PC" is on again
                settings["sound"], vol.dirty = True, now
                logger.info("volume: sound on this PC turned on")
                if mirror is not None:
                    mirror.set_sound(True)
            if mirror is not None:
                mirror.set_pc_level(vol.level if not vol.muted else 0.0)

        def volume_click(why: str) -> None:
            vol.click(now)
            logger.info("volume: %s (%s)", "muted" if vol.heard <= 0 else "back", why)
            volume_changed()

        def volume_place() -> volumemod.Place:
            return volumemod.place(lay, bar_shown())

        def volume_row(pos: tuple[int, int]) -> Optional[chrome.MenuPlan]:
            """The menu's plan while ``pos`` is on its Volume row."""
            plan = chrome.menu_plan(lay, bar) if menu_on else None
            return plan if plan is not None and "volume" in plan.rows and plan.rows["volume"].collidepoint(pos) else None

        def volume_press(pos: tuple[int, int], finger: Any) -> bool:
            """A press on the open slider, or outside it. True: used up."""
            nonlocal redraw
            p = volume_place()
            if p.box.collidepoint(pos):
                redraw = True
                if pos[0] < p.track.x - px_ui(6):
                    vol.speaker = (finger, p.speaker.union(pygame.Rect(p.box.x, p.box.y, 1, p.box.h)))  # acts on release
                else:
                    vol.track = (finger, p.track)
                    vol.to_track(pos[0], now)
                    volume_changed()
                return True
            if vol.until is not None or chrome.bar_hit(lay, bar_shown(), pos) == "volume":
                return False  # (F11 / F12's pill is in no one's way; the button itself: ``release_buttons``)
            vol.close(now)
            redraw = True
            return in_phone(pos)  # on the phone the click only closes it; on the bar or a panel it goes on

        def vol_event(ev: Any) -> bool:
            """The Volume button's moves, its slider, the wheel and Esc, before anything of it can reach the iPhone or
            move the window. True: used up."""
            nonlocal redraw
            t = ev.type
            if t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION) and getattr(ev, "touch", False):
                return False  # (a finger's: handled as FINGER events)
            if t == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE and vol.open and not (menu_on or apps_on):
                vol.close(now)
                redraw = True
                return True
            if t == pygame.MOUSEWHEEL:
                pos = pygame.mouse.get_pos()
                row = volume_row(pos) is not None
                if not (row or (not menu_on and chrome.bar_hit(lay, bar_shown(), pos) == "volume")
                        or (vol.open and volume_place().box.collidepoint(pos))):
                    return False
                notches = float(getattr(ev, "precise_y", ev.y)) * (-1 if getattr(ev, "flipped", False) else 1)
                if notches:
                    vol.step(notches, now)
                    if not row:
                        vol.show(now, volumemod.SHOWN)
                    volume_changed()
                return True
            finger = t in (pygame.FINGERDOWN, pygame.FINGERMOTION, pygame.FINGERUP)
            if not finger and t not in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION):
                return False
            pos = (int(ev.x * win_size[0]), int(ev.y * win_size[1])) if finger else ev.pos
            who = ev.finger_id if finger else None
            if t in (pygame.FINGERDOWN, pygame.MOUSEBUTTONDOWN):
                if not vol.open or layout_moved() or menu_on:
                    return False
                if not finger and ev.button != 1:
                    return volume_place().box.collidepoint(pos)
                return volume_press(pos, who)
            if t in (pygame.FINGERMOTION, pygame.MOUSEMOTION):
                if not finger and not ev.buttons[0]:  # let go outside the window
                    if vol.track is not None and vol.track[0] is None:
                        vol.track = None
                    if vol.press is not None and vol.press.finger is None:
                        vol.press = bar.pressed = None
                if vol.track is not None and vol.track[0] == who:
                    vol.to_track(pos[0], now)
                    volume_changed()
                    return True
                if vol.press is not None and vol.press.finger == who:
                    if vol.press_move(pos, now, ui, volume_place().track.w):
                        bar.press_off = True  # (letting go isn't a click any more)
                        volume_changed()
                    return True  # (never the window's: Volume is the one button that doesn't move it)
                over = not finger and vol.open and not menu_on and volume_place().speaker.collidepoint(pos)
                if over != vol_seen["speaker"]:
                    vol_seen["speaker"], redraw = over, True
                return False
            if not finger and ev.button != 1:
                return False
            if vol.track is not None and vol.track[0] == who:
                vol.track = None
                if vol.until is not None:
                    vol.show(now, volumemod.SHOWN)
                return True
            if vol.speaker is not None and vol.speaker[0] == who:
                if vol.speaker[1].collidepoint(pos):
                    volume_click("the slider's speaker")
                vol.speaker = None
                return True
            return False

        def volume_tick() -> None:
            """Every turn: the hold and the pill's clock, what closes the slider, a new connection's level, saving."""
            nonlocal redraw
            vol.sound = bool(settings["sound"])
            if vol.press is not None and bar.pressed != "volume":
                vol.press = None
            if vol.open and vol_seen["layout"] is None:
                vol_seen["layout"] = shown["gen"]
            if (vol.open and (menu_on or apps_on or keypad_on or window_hidden or minimizer.morphing
                              or vol_seen["layout"] != shown["gen"])):  # something else took its place
                vol.close(now, at_once=True)
                redraw = True
            if vol.until is not None and not window_hidden and volume_place().box.collidepoint(pygame.mouse.get_pos()):
                vol.until = max(vol.until, now + 0.5)  # (not from under the pointer)
            if vol.tick(now):
                redraw = True
            if not vol.open:
                vol_seen.update(layout=None, speaker=False)
            level = 0.0 if vol.muted else vol.level
            if mirror is not None and abs(getattr(mirror, "pc_level", level) - level) > 1e-6:
                mirror.set_pc_level(level)  # (a new connection starts at the saved level: muted stays muted)
            if vol.dirty is not None and not vol.held and now - vol.dirty > 0.4:
                vol.dirty = None
                update_config(settings=settings)
            shows = (vol.heard, vol.muted or not vol.sound, vol.sound, vol.open)
            if shows != (bar.volume, bar.muted, bar.sound, bar.volume_open):
                bar.volume, bar.muted, bar.sound, bar.volume_open = shows
                redraw = True

        def bar_action(hit: str) -> None:
            nonlocal running, keypad_on, keypad_last, keypad_digits, settings_on, menu_on, photos_on
            if hello_gate.covered and hit in HELLO_PHONE_HITS:  # the phone is hidden: Windows Hello first
                hello_ask("click on the bar")
                return
            if hit == "close":
                if settings["close_to_tray"] and tray is not None and tray.ok:
                    hide_to_tray()
                else:
                    running = False
            elif hit == "minimize":
                bar.hover = None
                pill_fader.finish()
                minimizer.minimize(hwnd)
            elif hit == "keypad":
                keypad_on, keypad_last, keypad_digits = not keypad_on, now, 0
                pass_card["on"] = False
            elif hit == "photos":
                photos_on = not photos_on
                settings_on = False
                if photos_on:
                    open_photos()
                relayout()
            elif hit == "settings":
                settings_on = not settings_on
                photos_on = False
                if settings_on and bar.update:  # the dot brought them here: show the update
                    spanel.page, spanel.scroll = "About", 0.0
                relayout()
            elif hit == "more":
                menu_on = not menu_on
            elif hit == "home" and mirror is not None:
                mirror.post_input("button", vs._BTN_HOME)
            elif hit == "switcher" and mirror is not None:
                mirror.post_input("app_switcher")
            elif hit == "screenshot":
                take_screenshot()
            elif hit == "record":
                toggle_recording()
            elif hit == "drag":
                start_window_drag()  # returns when the mouse button is let go (Windows' move loop)
                snap_after_drag()
            elif hit == "expand":
                set_mini(False, "the bar")
            elif hit == "rotate":  # upright -> right -> left -> upright
                set_turn(next_turn(rot_turn), "bar")
            elif hit == "volume":
                volume_click("the bar")

        def set_turn(turn: int, why: str) -> None:
            """The picture turned by the user (or put back upright): the window changes shape like Rotate always
            did (the resize morph)."""
            nonlocal rot_turn
            if turn == rot_turn:
                return
            begin_resize_morph()
            rot_turn = turn
            end_resize()
            logger.info("rotate: %s by the %s", {0: "upright", 90: "turned right", 270: "turned left"}[turn], why)

        def menu_action(hit: Optional[str]) -> None:
            nonlocal menu_on
            menu_on = False
            if hello_gate.covered and hit in HELLO_PHONE_HITS:
                hello_ask("click in the menu")
                return
            if hit in ("photos", "settings"):  # (no room for them on the bar)
                bar_action(hit)
            elif hit == "rotate":
                set_turn(next_turn(rot_turn), "menu")
            elif hit == "mini":
                set_mini(True, "the menu")
            elif hit == "screenshot":
                take_screenshot()
            elif hit == "record":
                toggle_recording()
            elif hit == "apps":
                open_apps()
            elif hit in ("control_center", "notification_center"):
                run_shortcut(hit)

        def run_shortcut(act: str) -> None:
            """Ctrl + 1 .. 0 / F1 .. F10 (shortcuts.py), and the "⋯" menu's Control Center / Notification Center."""
            if hello_gate.covered and act != "mini":
                hello_ask("shortcut")
                return
            if act == "screenshot":
                take_screenshot()
            elif act == "record":
                toggle_recording()
            elif act == "mini":
                set_mini(not mini, "the keyboard")
            elif mirror is not None and act in SHORTCUT_EVENTS:
                logger.info("shortcut -> %s", act)
                for e in SHORTCUT_EVENTS[act]:
                    mirror.post_input(*e)

        def fail_under(pos: tuple[int, int]) -> Optional[str]:
            """The card's button there: a finger needs more room (44 px) than the mouse."""
            return failcard.hit(fail_hits, pos, round(failcard.TOUCH * ui) if fail_press["finger"] is not None else 0)

        def fail_shown() -> Optional[str]:
            """The button to draw as held down: not once the pointer or the finger has left it."""
            key = fail_press["key"]
            at = fail_press["at"] if fail_press["finger"] is not None else pygame.mouse.get_pos()
            return key if key is not None and fail_under(at) == key else None

        def fail_release(pos: tuple[int, int]) -> None:
            """Let go: on the same button it acts, elsewhere nothing."""
            fail, same = fail_press["key"], fail_under(pos) == fail_press["key"]
            fail_press.update(key=None, finger=None)
            if same:
                connect_failure_action(fail)

        def fail_level(on: bool) -> float:
            """How far the card has come in (0..1)."""
            if on:
                fail_fade.to(1.0, now, failcard.FADE)
            return fail_fade.value(now) if on else 1.0

        def cable_only_changed() -> None:
            """Settings › General › Use only the USB cable: the search changes at once, and a connection over Wi-Fi ends
            (closed properly: the iPhone's sound is its own again) and comes back over the cable."""
            nonlocal redraw
            on = box["cable_only"] = bool(settings["usb_only"])
            logger.info("only the USB cable: %s", "on" if on else "off")
            if hasattr(prepare, "set_cable_only"):
                prepare.set_cable_only(on)
            over_wifi = (getattr(prepare, "mode", None) == "wifi") or bool(args.userspace_wifi)
            if on and over_wifi and mirror is not None and hasattr(mirror, "request_stop"):
                box["relink"] = True
                mirror.request_stop()
            redraw = True

        def connect_failure_action(what: str) -> None:
            """The "Couldn't connect" screen's buttons (R4), and "Couldn't reconnect"'s (#240)."""
            nonlocal quit_for
            logger.info("couldn't connect: %s", what)
            if what == "retry":
                box["retry_now"] = True  # the next try now, or during a Wi-Fi search its next scan (#240)
                retry_clicked["t"] = time.perf_counter()
            elif what == "help":
                import webbrowser

                with contextlib.suppress(Exception):
                    webbrowser.open(connectproblem.guide_url(
                        connectproblem.CABLE if getattr(prepare, "waiting_cable", False) else stuck_problem(box) if fail_over_picture["on"] else connectproblem.explain(box.get("error"))))
            elif what == "wifi":  # "Use Wi-Fi too": the switch in Settings goes off
                settings["usb_only"] = False
                update_config(settings=settings)
                cable_only_changed()
            elif what == "report":
                make_report()
            elif what == "download":  # PhonyScreen's own files are damaged (v0.8.1): the setup again
                import webbrowser

                with contextlib.suppress(Exception):
                    webbrowser.open(damaged.DOWNLOAD_URL)
            elif what == "setup":  # the setup window, then PhonyScreen connects: a new start in its place
                quit_for = "setup"
                try:
                    subprocess.Popen(setup_command(), close_fds=True)
                except OSError:
                    logger.exception("couldn't start setup")
                    return
                pygame.event.post(pygame.event.Event(pygame.QUIT))

        def restart_args() -> list[str]:
            return [a for a in sys.argv[1:] if a not in ("setup", "--back")]

        def bar_shown() -> chrome.BarState:
            """The bar as last drawn: the keypad may have taken App Switcher's place since (a press counts for the
            button that was in sight)."""
            return dataclasses.replace(bar, locked=bar.locked if bar_hold["locked"] is None else bar_hold["locked"])

        def begin_bar_drag(finger: Optional[tuple[int, tuple[int, int]]] = None) -> None:
            """The window follows the pointer (Windows' own move loop: it returns when the button is let go) or a
            finger (``finger``: its id and where it holds the window; ``finger_drag_to``)."""
            bar.pressed, bar.hover = None, None
            if finger is None:
                bar_action("drag")
            else:
                finger_drag.update(id=finger[0], grab=finger[1], base=None)

        def finger_drag_to(pos: tuple[int, int]) -> None:
            """A finger's place is measured from the window, which moves with it: from where the window was when this
            turn's events were read."""
            if finger_drag["base"] is None:
                wr = winwindow.window_rect(hwnd)
                if wr is None:
                    return
                finger_drag["base"] = (wr[0], wr[1])
            (bx, by), (gx, gy) = finger_drag["base"], finger_drag["grab"]
            winwindow.move_window(hwnd, bx + pos[0] - gx, by + pos[1] - gy)

        def press_chrome(pos: tuple[int, int], finger: Optional[int] = None) -> bool:
            """A press on the bar, the "⋯" menu or the panel; True if it was theirs. ``finger``: a touch's id."""
            if menu_on:
                h = chrome.menu_hit(lay, bar, pos)
                plan = volume_row(pos)
                if plan is not None and plan.track is not None:  # its row stays open: the speaker mutes, the slider slides
                    if pos[0] < plan.rows["volume"].x + plan.text_x:
                        volume_click("menu")
                    elif pos[0] >= plan.track.x - px_ui(8):
                        vol.track = (finger, plan.track)
                        vol.to_track(pos[0], now)
                        volume_changed()
                    return True
                if h != "box":
                    menu_action(h)
                if h is None and chrome.bar_hit(lay, bar, pos) == "more":
                    return True  # the "⋯" again: closed (until 2026-12-15 the same click went on and opened it again)
                if h is not None or not lay.bar.collidepoint(pos):
                    return True
            h = chrome.bar_hit(lay, bar_shown(), pos)
            if h == "drag":  # the title or an empty part: moving the window starts at once
                begin_bar_drag(None if finger is None else (finger, pos))
                return True
            if h:  # a button: dimmed while held, it acts on release over it (owner 2026-12-18: like macOS and iOS);
                # moved more than a few px, it moves the window instead and doesn't act (owner 2026-12-22)
                bar.pressed, bar.press_off = h, False
                bar_hold.update(rect=chrome.bar_rects(lay, bar_shown())[h], at=pos, gen=shown["gen"])
                if h == "volume":  # (held or moved, its slider opens instead: ``vol_event``)
                    vol.press_down(pos, now, finger)
                return True
            if lay.panel is not None and lay.panel.collidepoint(pos):
                if photos_on:
                    mods = pygame.key.get_mods()
                    photo_actions(ppanel.press(pos, bool(mods & pygame.KMOD_CTRL), bool(mods & pygame.KMOD_SHIFT)))
                else:
                    panel_actions(spanel.press(pos))
                return True
            return False

        def release_buttons(pos: tuple[int, int]) -> bool:
            """The button or finger came up: a held page, button, chip or fold (Settings), Save / Try again (Photos)
            or a pill button acts if it's let go over itself; dragged off it, nothing. True if one was held."""
            held = False
            acts = spanel.release_button(pos)
            if acts is not None:
                panel_actions(acts)
                held = True
            acts = ppanel.release_button(pos)
            if acts is not None:
                photo_actions(acts)
                held = True
            if bar.pressed is not None:
                name, bar.pressed = bar.pressed, None
                held_volume, vol.press = vol.press, None
                if name == "volume" and held_volume is not None and held_volume.slid:
                    pass  # it slid: the slider stays open
                elif bar_hold["rect"].collidepoint(pos) and bar_hold["gen"] == shown["gen"]:
                    if name == "volume" and held_volume is not None and held_volume.finger is not None:
                        vol.close(now) if vol.open else vol.show(now)  # a finger's tap: the slider (its speaker mutes)
                    else:
                        bar_action(name)
                held = True
            return held

        def hello_blocks(ev: Any) -> bool:
            """While Windows Hello covers the phone (v0.7 R13) nothing reaches it: keys, the wheel over it, a
            press or a touch on it, a dropped file. A click or a tap on it asks. True = the event is used up."""
            t = ev.type
            if t in (pygame.FINGERMOTION, pygame.FINGERUP) and ev.finger_id in (panel_finger, finger_drag["id"]):
                return False  # a finger that went down on the bar or a panel (a tap there never acted while covered)
            if t in (pygame.KEYDOWN, pygame.KEYUP, pygame.TEXTINPUT, getattr(pygame, "TEXTEDITING", -1),
                     pygame.DROPBEGIN, pygame.DROPFILE, pygame.FINGERMOTION, pygame.FINGERUP):
                return True  # (covering starts with no key or finger down: at start and back from the tray)
            if t == pygame.DROPCOMPLETE:
                box["toast"] = shortmsg.info("Show the iPhone first")
                return True
            if t == pygame.MOUSEWHEEL:
                mpos = pygame.mouse.get_pos()
                return in_phone(mpos) and not (lay.panel is not None and lay.panel.collidepoint(mpos))
            if t in (pygame.MOUSEBUTTONDOWN, pygame.FINGERDOWN) and not getattr(ev, "touch", False):
                pos = ev.pos if t == pygame.MOUSEBUTTONDOWN else (int(ev.x * win_size[0]), int(ev.y * win_size[1]))
                if not in_phone(pos) or menu_on or any(r.collidepoint(pos) for r in (*fail_hits.values(), *rec_hits.values())):
                    return False  # the pill, the panel, the "⋯" menu, the "Couldn't connect" screen's buttons, a recording's Stop
                if t == pygame.FINGERDOWN or ev.button == 1:
                    hello_ask("tap on the iPhone" if t == pygame.FINGERDOWN else "click on the iPhone")
                return True
            return False

        def idle_resume(why: str) -> None:
            if idle_timer.resume(time.perf_counter()):
                logger.info("mirror resumes: %s", why)
                box["idle_redraw"] = True

        def idle_blocks(ev: Any) -> bool:
            """Input marks PhonyScreen as used (Pause when idle, v0.7 R14). While paused, a click, a key, the
            wheel or a touch resumes, and on the phone (or a key) it is used up, not sent: the first click only
            brings the picture back. True = used up."""
            t, now_ = ev.type, time.perf_counter()
            if t == pygame.TEXTINPUT and now_ < idle_swallow["until"]:
                return True  # the character of the key that resumed it
            if t in (pygame.FINGERMOTION, pygame.FINGERUP) and ev.finger_id in idle_swallow.setdefault("fingers", set()):
                if t == pygame.FINGERUP:
                    idle_swallow["fingers"].discard(ev.finger_id)
                return True  # the rest of the touch that resumed it
            if not idle_timer.paused:
                idle_timer.used(now_)
                return False
            if t in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONUP, pygame.KEYUP, pygame.FINGERMOTION, pygame.FINGERUP):
                return False  # (moving the pointer doesn't resume it: a click does)
            idle_resume("used again")
            if t in (pygame.KEYDOWN, pygame.TEXTINPUT):
                idle_swallow["until"] = now_ + 0.3
                return True
            if t == pygame.MOUSEWHEEL:
                return in_phone(pygame.mouse.get_pos())
            if t == pygame.MOUSEBUTTONDOWN and not getattr(ev, "touch", False):
                return in_phone(ev.pos)
            if t == pygame.FINGERDOWN and in_phone((int(ev.x * win_size[0]), int(ev.y * win_size[1]))):
                idle_swallow["fingers"].add(ev.finger_id)
                return True
            return False

        if lab.REC is not None:
            lab.REC.paused = keypad_on or pass_card["on"]  # never record passcode taps (or typed digits)
        finger_drag["base"] = None  # (these events' places are from where the window is now)
        for ev in events:
            if lab.REC is not None:
                lab.record_event(ev, to_fb, win_size)
            if ev.type in HELD_INPUT and winwindow.HELD.is_set():  # Windows Hello's dialog is in front: nothing here
                continue  # reacts until its answer (our window is on only so that the front comes straight back to it)
            if vol_event(ev):
                if not idle_timer.paused:
                    idle_timer.used(time.perf_counter())
                continue
            if ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and (held_card := next(
                    (let_go for h, let_go in ((tips_held, tips_release), (pass_held, pass_card_release), (qr_held, qr_release))
                     if h.key is not None and h.finger is None), None)) is not None:
                held_card(ev.pos)
                redraw = True
                continue
            if ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and rec_held.key is not None and rec_held.finger is None:
                recording_release(ev.pos)
                redraw = True
                continue
            if ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and fail_press["key"] is not None:
                fail_release(ev.pos)  # "Couldn't reconnect"
                redraw = True
                continue
            if ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and not getattr(ev, "touch", False):
                if release_buttons(ev.pos):  # a held button acts now (if let go over it); its dim fades out
                    redraw = True
            if (ev.type == pygame.MOUSEMOTION and bar.pressed is not None and ev.buttons[0] and panel_finger is None
                    and not getattr(ev, "touch", False) and chrome.dragged(bar_hold["at"], ev.pos, ui)):
                logger.debug("bar: %s pressed and moved: the window moves", bar.pressed)
                begin_bar_drag()
                redraw = True
                continue
            if hello_gate.covered and hello_blocks(ev):
                redraw = True
                continue
            if ev.type in IDLE_INPUT and idle_blocks(ev):
                redraw = True
                continue
            if ev.type == pygame.QUIT:  # Alt+F4, a new launch taking over (WM_CLOSE), an update: always quits
                running = False
            elif ev.type == SESSION_EVENT:
                change = getattr(ev, "change", "")
                if change == "lock":
                    logger.info("Windows locked")
                    if settings["lock_on_windows_lock"] and mirror is not None:
                        mirror.request_lock("Windows locked")
                if change in ("lock", "disconnect", "suspend"):  # Windows Hello asks at the next return, whenever
                    if change != "lock":
                        logger.info("Windows %s", "switched user" if change == "disconnect" else "going to sleep")
                    hello_gate.away()
            elif ev.type == DROP_EVENT:  # files dragged over the window (dropin.py, v0.7 R17)
                kind = getattr(ev, "kind", "")
                drop_state["hint"] = getattr(ev, "value", None) if kind == "enter" else None
                if kind == "drop" and getattr(ev, "value", None):
                    idle_resume("a file dropped")
                    if hello_gate.covered:
                        toast = shortmsg.up(shortmsg.info("Show the iPhone first"))
                    else:
                        drop_state["card"] = None
                        send_dropped(list(ev.value))
                redraw = True
            elif ev.type == HELLO_EVENT:
                kind, res = getattr(ev, "kind", ""), getattr(ev, "result", "")
                if kind == "verify":
                    if res == "verified":
                        idle_resume("Windows Hello")  # (the click that asked was the user's)
                    said = hello_gate.result(res, time.monotonic())
                    if said:
                        toast = shortmsg.up(shortmsg.problem(said))
                    if hello_gate.take_retry(not window_hidden and winwindow.is_on_screen(hwnd)):
                        logger.info("Windows Hello: its answer failed, asking once more")
                        hello_state["retry_until"] = time.perf_counter() + hellomod.RETRY_WAIT  # (once we're in front again)
                    if hello_gate.confirming:  # "can't ask here": shown only if Windows' availability agrees
                        hello_availability("confirm")
                elif kind == "back" and not hello_gate.asking:  # Windows' dialog is gone: "on top" holds again
                    hello_up["on"] = False
                    if on_top_now():
                        set_always_on_top(True)
                elif kind == "confirm":
                    hello_state["availability"] = res
                    logger.info("Windows Hello availability after a request: %s", res)
                    said = hello_gate.confirmed(res, time.monotonic())
                    if said:
                        toast = shortmsg.up(shortmsg.problem(said))
                elif kind == "available":
                    hello_state["availability"] = res
                    logger.info("Windows Hello: %s", res)
                elif kind == "enable":  # the Privacy switch turned on: only where Windows can ask
                    hello_state["availability"] = res
                    if res == "available":
                        settings["hello"] = True
                        hello_gate.set_enabled(True, time.monotonic())
                        update_config(settings=settings)
                    else:
                        toast = shortmsg.up(shortmsg.info("Set up Windows Hello in Windows' sign-in options first"))
                redraw = True
            elif ev.type == TRAY_EVENT:
                action = getattr(ev, "action", "")
                if action == "asked":  # PhonyScreen was started again: how are we? (secondstart.py)
                    tray.door.tell(second_start_state(), not window_hidden and winwindow.is_on_screen(hwnd))
                    continue
                if action in ("quit", "close"):
                    running = False
                elif action == "mini":
                    set_mini(not mini, "the tray menu")
                    show_from_tray()
                elif action in ("settings", "update"):  # (the pill may have faded away: v0.7 R7, v0.7.3)
                    show_from_tray()
                    if mini:
                        set_mini(False, "Settings from the tray menu")
                    if not settings_on:
                        bar_action("settings")
                    if action == "update":  # where it installs
                        spanel.page, spanel.scroll = "About", 0.0
                elif action == "click":  # the tray icon: hides it if it was in front, else brings it there
                    was_front = focus["on"] or time.perf_counter() - focus["lost_t"] < TRAY_CLICK_FOCUS
                    if not window_hidden and winwindow.is_on_screen(hwnd) and was_front:
                        hide_to_tray()
                    else:
                        show_from_tray()
                elif action == "cards":  # Win + Shift + K: the keyboard goes to the cards
                    if box.get("cards_win") is not None:
                        box["cards_win"].focus()  # (it logs what came of it)
                    else:
                        logger.info("shortcut Win + Shift + K: no card is there")
                elif action == "hide":
                    if not window_hidden:
                        hide_to_tray()
                elif action == "show":
                    show_from_tray()
                elif action == "toggle":  # Win + Shift + I (its press is logged as it arrives: tray.py)
                    if window_hidden or not winwindow.is_shown(hwnd):
                        did = ("Windows Hello's question brought forward" if hello_up["on"] and not window_hidden
                               else "shown" if window_hidden else "brought to the front")
                        show_from_tray()
                    else:
                        hide_to_tray()
                        did = "hidden" if window_hidden else "not hidden"  # (the line before says why)
                    logger.info("shortcut Win + Shift + I: %s", did)
                redraw = True
            elif ev.type == NEWFRAME:
                redraw = True
            elif ev.type in (getattr(pygame, "WINDOWDISPLAYCHANGED", -1), getattr(pygame, "WINDOWSIZECHANGED", -1)):
                # On another monitor Windows reports a new DPI and SDL takes Windows' suggested size
                # (2/3 of it going from 150 % to 100 %): look at the scaling now, and give the window
                # its own size back if nothing else changed
                dpi_checked = 0.0
                size_fix = True  # checked against the window's real size below
            elif ev.type == getattr(pygame, "WINDOWMINIMIZED", -1):
                win_shadow.clear()  # (Windows hid it with the window; it shows it again on a restore: see-through)
            elif ev.type == getattr(pygame, "WINDOWRESTORED", -1):
                win_shadow.restored(SHADOW_FADE_IN)  # back from the taskbar: the shadow fades in, no pop
            elif ev.type == getattr(pygame, "WINDOWFOCUSLOST", -1):
                focus.update(on=False, lost_t=time.perf_counter())
                redraw = True  # (the bar goes quieter)
                if mirror is not None:
                    mirror.post_input("focus_lost")  # the user may type on the phone itself now
                if mirror is not None and settings["clipboard"]:
                    mirror.pull_phone_clipboard()
            elif ev.type == getattr(pygame, "WINDOWFOCUSGAINED", -1):
                focus["on"] = redraw = True
                if winwindow.HELD.is_set():  # Alt + Tab or the taskbar, to us: Windows Hello's dialog is in front of us
                    hello_asker.bring()
                push_windows_clipboard()
            elif ev.type == pygame.DROPBEGIN:
                drop_paths = []
            elif ev.type == pygame.DROPFILE:
                drop_paths.append(ev.file)
            elif ev.type == pygame.DROPCOMPLETE:
                if drop_paths:
                    send_dropped(drop_paths)
                    drop_paths, redraw = [], True
            elif ev.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION) and getattr(
                ev, "touch", False
            ):
                continue  # synthesized from the touchscreen; handled as FINGER events
            elif ev.type in (pygame.MOUSEBUTTONDOWN, pygame.FINGERDOWN) and layout_moved():
                logger.debug("a press aimed at the layout before this one: used up")  # (it hasn't been drawn yet)
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and apps_on and (ev.button != 1 or app_press(ev.pos)):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and not menu_on and recording_press(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and tips_press(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and support_press(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and drop_card_press(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and report_card_press(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and old_copy_press(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and qr_press(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and press_chrome(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and not menu_on and (
                    fail := failcard.hit(fail_hits, ev.pos)):
                fail_press.update(key=fail, finger=None)
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button in (1, 2, 3) and in_phone(ev.pos):
                if menu_on:
                    menu_on, redraw = False, True
                    continue
                ui_here = ui_under(ev.pos)
                if ui_here is not None and not (ev.button == 1 and ui_here in ("passcode", "keypad")):
                    logger.debug("press on PhonyScreen's %s: not sent to the iPhone", ui_here)
                    redraw = True
                    continue
                if mirror is None:
                    continue
                if on_bezel(ev.pos, disp, bz):
                    if ev.button == 1 and not idle and not touch_down:
                        bezel.press("mouse", ev.pos, to_fb(ev.pos), system=on_bottom_frame(ev.pos, disp, bz))
                    continue
                if ev.button == 1 and pass_card_press(ev.pos):
                    redraw = True
                    continue
                k = keypad_hit(ev.pos) if ev.button == 1 else None
                if k:
                    if k != "panel":
                        keypad_press(k)
                    redraw = True
                    continue
                if ui_here is not None:  # the passcode card or the pad, closed by an earlier press this turn
                    redraw = True
                    continue
                right_hold = ev.button == 3 and settings["right_click"] == "hold"
                if idle and (ev.button == 1 or right_hold):
                    wake()
                    redraw = True
                    continue
                if keypad_on and ev.button == 1:
                    keypad_on = False  # tapping elsewhere dismisses the pad
                if pass_card["on"] and ev.button == 1:
                    pass_card["on"] = False  # (and the card)
                if ev.button == 3 and not right_hold:
                    mirror.post_input("button", vs._BTN_HOME)  # right-click: Home (the setting)
                elif ev.button == 2:
                    if settings["middle_click_lock"]:
                        mirror.post_input("button", vs._BTN_LOCK)  # middle click: lock / wake
                elif not touch_down:
                    touch_down, touch_button = True, ev.button
                    fx, fy = to_fb(ev.pos, snap=True)
                    mirror.post_input("touch", "mouse", "down", fx, fy, now)
                    if ev.button == 1:
                        mouse_home.down(fy, disp[1], now)
                    else:  # right-click: touch and hold here (moving it drags, e.g. a Home Screen icon)
                        hold_t0 = now
                        lab.rec("decide", what="touch_and_hold", src="pointer")
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and photos_on and ppanel.tab_pressing is not None:
                ppanel.release_tab(ev.pos)  # a tab: changes on release over the tabs
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and photos_on and ppanel._press is not None:
                ppanel.release()
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and spanel.pressing:
                panel_actions(spanel.release_press(ev.pos))  # a switch: changes on release over it
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and spanel.dragging:
                if spanel.release():
                    update_config(settings=settings)
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and bezel.release("mouse"):
                pass  # a tap on the frame: nothing
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and system.owns("mouse"):
                system_decide(system.end("mouse", to_fb(ev.pos)[1], now), "pointer")
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 3 and touch_down and touch_button == 3:
                touch_down = False
                if mirror is not None:  # a quick click still holds the finger LONG_PRESS
                    fx, fy = to_fb(ev.pos)
                    mirror.post_input("touch", "mouse", "up", fx, fy, max(now, hold_t0 + LONG_PRESS))
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
                if mirror is None or not touch_down or touch_button != 1:
                    continue
                touch_down = False
                fx, fy = to_fb(ev.pos)
                mirror.post_input("touch", "mouse", "up", fx, fy, now)
                what = mouse_home.up(fy, now)
                if what == "home":  # iOS ignores the injected Home swipe: press Home once the finger is up
                    logger.info("bottom-edge swipe up -> Home")
                    lab.rec("decide", what="home", src="pointer")
                    mirror.post_input("button", HOME_BUTTON, 0.12)
                elif what == "switcher":
                    logger.info("bottom-edge swipe up and hold -> App Switcher")
                    lab.rec("decide", what="app_switcher", src="pointer")
                    mirror.post_input("app_switcher", 0.12)
            elif ev.type == pygame.MOUSEMOTION and apps_on:
                redraw = asearch.motion(ev.pos) or redraw
                if lay.bar.collidepoint(ev.pos) or menu_on:  # the pill still lights up
                    new_hover = chrome.bar_hit(lay, bar, ev.pos)
                    bar.hover = None if new_hover == "drag" else new_hover
            elif ev.type == pygame.MOUSEMOTION:
                if support_hits:  # the support card's buttons light up (and its coffee steams) under the pointer
                    over = next((k for k, r in support_hits.items() if r.collidepoint(ev.pos)), None)
                    if over != card_icon.get("hover"):
                        card_icon["hover"], redraw = over, True
                if qr_hits:  # the chip's buttons light up under the pointer
                    near = pygame.Rect(qr_hits[next(iter(qr_hits))]).unionall(list(qr_hits.values())).inflate(40, 40)
                    redraw = redraw or near.collidepoint(ev.pos)
                if photos_on and lay.panel is not None and (lay.panel.collidepoint(ev.pos) or ppanel._press is not None
                                                           or ppanel.tab_pressing is not None
                                                           or ppanel.pressed_key is not None):
                    before = ppanel.hover
                    photo_actions(ppanel.motion(ev.pos, bool(ev.buttons[0]), ui))
                    redraw = redraw or ppanel.hover != before
                elif photos_on and ppanel.hover is not None:
                    ppanel.hover, redraw = None, True
                elif lay.panel is not None and (lay.panel.collidepoint(ev.pos) or spanel.dragging or spanel.pressing
                                                or spanel.pressed_key):
                    before = spanel.hover
                    panel_actions(spanel.motion(ev.pos, bool(ev.buttons[0])))
                    redraw = redraw or spanel.dragging is not None or spanel.hover != before
                elif spanel.hover is not None:
                    spanel.hover, redraw = None, True
                if bezel.waiting("mouse") and mirror is not None:
                    from_bottom = bezel.system("mouse")
                    edge = bezel.move("mouse", ev.pos) if ev.buttons[0] else None
                    if not ev.buttons[0]:
                        bezel.release("mouse")  # let go outside the window
                    elif edge is not None and from_bottom:
                        system.start("mouse", to_fb(ev.pos)[1], disp[1], now)
                    elif edge is not None:
                        touch_down, touch_button = True, 1
                        mirror.post_input("touch", "mouse", "down", edge[0], edge[1], now)
                        mouse_home.down(edge[1], disp[1], now)
                        fx, fy = to_fb(ev.pos)
                        mirror.post_input("touch", "mouse", "move", fx, fy, now + 0.001)
                        mouse_home.move(fy, now)
                elif system.owns("mouse"):
                    system.move("mouse", to_fb(ev.pos)[1], now)
                elif touch_down and mirror is not None:
                    fx, fy = to_fb(ev.pos)
                    mirror.post_input("touch", "mouse", "move", fx, fy, now)
                    if touch_button == 1:
                        mouse_home.move(fy, now)
                new_hover = chrome.bar_hit(lay, bar, ev.pos)
                new_hover = None if new_hover == "drag" else new_hover
                if new_hover != bar.hover:
                    bar.hover, redraw = new_hover, True
                if bar.pressed is not None:
                    bar.press_off = not bar_hold["rect"].collidepoint(ev.pos)
                if menu_on:
                    mh = chrome.menu_hit(lay, bar, ev.pos)
                    if mh != menu_hover:
                        menu_hover, redraw = mh, True
            elif ev.type == pygame.MOUSEWHEEL and apps_on:
                asearch.wheel(float(getattr(ev, "precise_y", ev.y)))
                redraw = True
            elif ev.type == pygame.MOUSEWHEEL:
                mpos = pygame.mouse.get_pos()
                if lay.panel is not None and lay.panel.collidepoint(mpos):
                    (ppanel if photos_on else spanel).wheel(float(getattr(ev, "precise_y", ev.y)), ui)
                    redraw = True
                    continue
                if mirror is None or touch_down or not in_phone(mpos) or idle:
                    continue
                if pad.owns_wheel(now):
                    continue  # the raw touchpad contacts drive the phone (and this may be Windows' coasting)
                sign = -1 if getattr(ev, "flipped", False) else 1
                py = float(getattr(ev, "precise_y", ev.y)) * sign
                px = float(getattr(ev, "precise_x", ev.x)) * sign
                mods = pygame.key.get_mods()
                notched = (px or py) and all(abs(v - round(v)) < 1e-3 for v in (px, py))
                if lab.REC is not None:
                    lab.rec("wheel_used", px=px, py=py, notched=bool(notched),
                            step=round(disp[1] * 0.06 * scroll_factor(settings), 3))
                if mods & pygame.KMOD_CTRL:  # touchpad pinch arrives as Ctrl+wheel
                    for e in pinch.feed(to_fb(mpos), py, disp[0], disp[1], now, speed=settings["pinch_speed"]):
                        mirror.post_input(*e)
                elif notched and not scroll.active:  # a mouse wheel: glide a fixed distance per notch
                    if mods & pygame.KMOD_SHIFT and py and not px:
                        px, py = -py, 0.0  # Shift + wheel scrolls sideways
                    scr = tc.Screen(disp[0], disp[1], phone_pt_per_px(mirror, disp))
                    for e in wheel.feed(now, to_fb(mpos), px, py, scr, scroll_gain(settings)):
                        mirror.post_input(*e)
                elif not wheel.active:  # touchpad without raw contacts, or a free-spinning wheel
                    step = disp[1] * 0.06 * scroll_factor(settings)
                    for e in scroll.feed(to_fb(mpos), -px * step, py * step, disp[0], disp[1], now,
                                         home_bar=in_pad_home_zone(mpos, disp, bz), pt=phone_pt_per_px(mirror, disp)):
                        mirror.post_input(*e)
            elif ev.type in (pygame.FINGERDOWN, pygame.FINGERMOTION, pygame.FINGERUP):
                wx, wy = int(ev.x * win_size[0]), int(ev.y * win_size[1])
                if ev.type == pygame.FINGERDOWN and ev.finger_id == finger_drag["id"]:
                    finger_drag["id"] = None  # (its lift never came: Windows gives the number to a new touch)
                if ev.finger_id == finger_drag["id"]:  # it moves the window
                    if ev.type == pygame.FINGERMOTION:
                        finger_drag_to((wx, wy))
                    else:
                        finger_drag["id"] = None
                        snap_after_drag()
                    continue
                if (ev.type == pygame.FINGERDOWN and settings_on and not photos_on and lay.panel is not None
                        and lay.panel.collidepoint((wx, wy))):
                    # no hover on a touchscreen: a tap on a gesture tile picks it (it plays and says its words
                    # until a tap elsewhere); any other tap there drops it (v0.7.3, review of #206)
                    hk = spanel.hit((wx, wy)) or ""
                    picked = hk if hk.startswith("tile:") else None
                    if picked != spanel.hover:
                        spanel.hover, redraw = picked, True
                    if picked:
                        continue
                if panel_finger is not None and ev.finger_id == panel_finger and ev.type != pygame.FINGERDOWN:
                    tab_held = photos_on and ppanel.tab_pressing is not None
                    if ev.type == pygame.FINGERMOTION:  # (no hover on a touchscreen: only the press follows)
                        if tab_held:
                            ppanel.drag_tab((wx, wy))
                        else:
                            spanel.track_press((wx, wy))
                        if ppanel.pressed_key is not None:
                            ppanel.pressed_off = ppanel.hit((wx, wy)) != ppanel.pressed_key
                        if bar.pressed is not None:
                            bar.press_off = not bar_hold["rect"].collidepoint((wx, wy))
                            if chrome.dragged(bar_hold["at"], (wx, wy), ui, touch=True):
                                panel_finger = None
                                begin_bar_drag((ev.finger_id, (wx, wy)))
                        redraw = True
                    else:
                        panel_finger = None
                        if tab_held:
                            ppanel.release_tab((wx, wy))
                        else:
                            panel_actions(spanel.release_press((wx, wy)))
                        release_buttons((wx, wy))
                        redraw = True
                    continue
                if (ev.type == pygame.FINGERDOWN and not in_phone((wx, wy))
                        and press_chrome((wx, wy), ev.finger_id)):
                    held = (spanel.pressing is not None or (photos_on and ppanel.tab_pressing is not None)
                            or spanel.pressed_key is not None or ppanel.pressed_key is not None or bar.pressed is not None)
                    if held and panel_finger is None:
                        panel_finger = ev.finger_id
                    if spanel.pressed_key == "button:support":
                        steam_about.tap(now)  # (a touchscreen has no hover: one loop of steam)
                    redraw = True
                    continue
                held_card = next(((h, let_go) for h, let_go in ((tips_held, tips_release), (pass_held, pass_card_release), (qr_held, qr_release))
                                  if h.finger is not None and h.finger == ev.finger_id), None)
                if held_card is not None:
                    if ev.type == pygame.FINGERUP:
                        held_card[1]((wx, wy))
                    else:
                        held_card[0].at = (wx, wy)
                    redraw = True
                    continue
                if rec_held.finger is not None and ev.finger_id == rec_held.finger:
                    if ev.type == pygame.FINGERUP:
                        recording_release((wx, wy))
                    else:
                        rec_held.at = (wx, wy)
                    redraw = True
                    continue
                if fail_press["finger"] is not None and ev.finger_id == fail_press["finger"]:
                    if ev.type == pygame.FINGERUP:
                        fail_release((wx, wy))
                    else:
                        fail_press["at"] = (wx, wy)
                    redraw = True
                    continue
                if (ev.type == pygame.FINGERDOWN and not menu_on and ui_under((wx, wy)) is None and (
                        fail := failcard.hit(fail_hits, (wx, wy), round(failcard.TOUCH * ui)))):
                    fail_press.update(key=fail, finger=ev.finger_id, at=(wx, wy))  # (a tap there did nothing until 0.9.0)
                    redraw = True
                    continue
                if ev.type == pygame.FINGERDOWN and in_phone((wx, wy)):
                    # as a left click: the app search, the "⋯" menu's rows, the cards; anything else PhonyScreen drew
                    # there is used up (owner 2026-12-21: a tap on the tips card or the search box reached the iPhone)
                    if (apps_on and app_press((wx, wy))) or (menu_on and press_chrome((wx, wy), ev.finger_id)) or card_press((wx, wy), ev.finger_id):
                        redraw = True
                        continue
                    ui_here = ui_under((wx, wy))
                    if ui_here is not None and ui_here not in ("passcode", "keypad"):
                        logger.debug("touch on PhonyScreen's %s: not sent to the iPhone", ui_here)
                        redraw = True
                        continue
                if mirror is None:
                    continue
                if ev.type == pygame.FINGERDOWN:
                    if menu_on:
                        menu_on, redraw = False, True
                        continue
                    if pass_card_press((wx, wy), ev.finger_id):
                        redraw = True
                        continue
                    k = keypad_hit((wx, wy))
                    if k:
                        if k != "panel":
                            keypad_press(k)
                        redraw = True
                        continue
                    if ui_under((wx, wy)) is not None:  # the passcode card or the pad, closed by an earlier touch
                        redraw = True
                        continue
                    if idle:
                        wake(touch=True)
                        redraw = True
                        continue
                    if wy < y0 or not in_phone((wx, wy)):
                        continue
                    if on_bezel((wx, wy), disp, bz):
                        lone = not fingers.down_ids and not system.active
                        bezel.press(ev.finger_id, (wx, wy), to_fb((wx, wy)),
                                    system=lone and on_bottom_frame((wx, wy), disp, bz))
                        continue
                    system.cancel()  # a finger on the screen: no system gesture
                    report = fingers.down(ev.finger_id, *to_fb((wx, wy)), disp[0], disp[1], now)
                elif ev.type == pygame.FINGERMOTION:
                    if system.owns(ev.finger_id):
                        system.move(ev.finger_id, to_fb((wx, wy))[1], now)
                        continue
                    if bezel.waiting(ev.finger_id):
                        from_bottom = bezel.system(ev.finger_id)
                        edge = bezel.move(ev.finger_id, (wx, wy))
                        if edge is None:
                            continue
                        if from_bottom:
                            system.start(ev.finger_id, to_fb((wx, wy))[1], disp[1], now)
                            continue
                        for e in fingers.down(ev.finger_id, *edge, disp[0], disp[1], now):
                            mirror.post_input(*e)
                        now += 0.001
                    report = fingers.move(ev.finger_id, *to_fb((wx, wy)), now)
                else:
                    tapped = bezel.pending.get(ev.finger_id)
                    if bezel.release(ev.finger_id):  # a tap on the frame: nothing, but above the screen it
                        pill_tap = pill_tap or (tapped is not None and pillfade.top_frame(lay, tapped[0]))  # brings
                        continue  # the faded pill back (the screen's own top strip stays the phone's)
                    if system.owns(ev.finger_id):
                        system_decide(system.end(ev.finger_id, to_fb((wx, wy))[1], now), "touch")
                        continue
                    report = fingers.up(ev.finger_id, *to_fb((wx, wy)), now)
                for e in report:
                    mirror.post_input(*e)
                if fingers.home_swipe:  # iOS ignores the injected edge swipe, so press Home for it
                    fingers.home_swipe = False
                    logger.info("touchscreen swipe from the bottom edge -> Home")
                    lab.rec("decide", what="home", src="touch")
                    mirror.post_input("button", HOME_BUTTON, 0.12)
                if fingers.app_switcher:
                    fingers.app_switcher = False
                    logger.info("touchscreen swipe from the bottom edge and hold -> App Switcher")
                    lab.rec("decide", what="app_switcher", src="touch")
                    mirror.post_input("app_switcher", 0.12)
            elif ev.type == pygame.KEYDOWN:
                typed.key_down(ev.unicode, now)
                if (pass_card["on"] and not keypad_on and mirror is not None
                        and not ev.mod & (pygame.KMOD_CTRL | pygame.KMOD_ALT | pygame.KMOD_META)
                        and (ev.unicode.isdigit() or ev.key == pygame.K_BACKSPACE)):
                    # the passcode, typed: as the number pad's keys (they bring the passcode screen back if iOS went
                    # back to the lock screen, and count the digits); its TEXTINPUT repeats this KEYDOWN: not sent
                    keypad_press("del" if ev.key == pygame.K_BACKSPACE else ev.unicode)
                    redraw = True
                    continue
                # Windows reports AltGr as Ctrl+Alt: AltGr+Q (@ on Turkish Q) is a character, not Ctrl+Q
                altgr = bool(ev.unicode) and ev.unicode.isprintable() and bool(
                    ev.mod & (pygame.KMOD_RALT | pygame.KMOD_MODE)
                    or (ev.mod & pygame.KMOD_CTRL and ev.mod & pygame.KMOD_ALT)
                )
                ctrl = bool(ev.mod & pygame.KMOD_CTRL) and not altgr
                if ev.key == pygame.K_SPACE and ctrl and not ev.mod & (pygame.KMOD_ALT | pygame.KMOD_SHIFT):
                    if apps_on:  # Ctrl+Space: the app search box (was Cmd+Space, iPhone search: Ctrl+3 / F3 does that)
                        close_apps()
                    else:
                        open_apps()
                    apps_swallow_space, redraw = now + 0.3, True
                    continue
                if apps_on:
                    act = asearch.key(ev.key, ctrl)
                    if act is not None and act[0] == "close":
                        close_apps()
                    elif act is not None and act[0] == "launch":
                        launch_app(act[1])
                    redraw = True
                    continue
                if ev.mod & (pygame.KMOD_CTRL | pygame.KMOD_ALT | pygame.KMOD_MODE) and ev.key not in MODIFIER_KEYS:
                    logger.debug("key %s mod 0x%04X altgr=%s", pygame.key.name(ev.key), ev.mod, altgr)  # not plain typing
                if photos_on and lay.panel is not None and ev.key == pygame.K_a and ev.mod & pygame.KMOD_CTRL \
                        and lay.panel.collidepoint(pygame.mouse.get_pos()):
                    ppanel.select_all()  # Ctrl+A over the Photos panel picks every photo of the tab
                    redraw = True
                    continue
                if ev.key == pygame.K_ESCAPE and pass_card["on"] and not (menu_on or settings_on or keypad_on or photos_on):
                    pass_card["on"], redraw = False, True
                    continue
                if ev.key == pygame.K_ESCAPE and (menu_on or settings_on or keypad_on or photos_on):
                    # Esc closes what PhonyScreen has open; otherwise it goes to the phone (dismisses
                    # things there). It never quits: only the close button (and Alt+F4) does.
                    if menu_on:
                        menu_on, redraw = False, True
                    elif settings_on:
                        settings_on, redraw = False, True
                        relayout()
                    elif photos_on and ppanel.selected:
                        ppanel.clear()
                        redraw = True
                    elif photos_on:
                        photos_on, redraw = False, True
                        relayout()
                    else:
                        keypad_on, redraw = False, True
                elif ((act := shortcuts.action_for(ev.key, getattr(ev, "scancode", 0), ev.mod, settings["shortcut_keys"],
                                                   altgr)) is not None and (mirror is not None or act == "mini")):
                    run_shortcut(act)  # (without a connection only mini mode: the window's own)
                    redraw = True
                elif mirror is None:
                    continue
                elif (ev.key in (pygame.K_F11, pygame.K_F12) and not ev.mod & (pygame.KMOD_CTRL | pygame.KMOD_ALT)
                      and (getattr(mirror, "sound_here", False) or (vol.open and vol.until is None))):
                    # the sound plays here, the iPhone's speaker is muted: its own volume key would unmute it
                    # (_press_volume refuses it then), so F11 / F12 are PhonyScreen's volume (v0.6 R18)
                    vol.step(1 if ev.key == pygame.K_F12 else -1, now)
                    if not menu_on:
                        vol.show(now, volumemod.SHOWN)  # (an open slider just moves)
                    volume_changed()
                elif ev.key in PHONE_SHORTCUTS and not ev.mod & (pygame.KMOD_CTRL | pygame.KMOD_ALT):
                    what, events = PHONE_SHORTCUTS[ev.key]
                    logger.info("key %s -> %s", pygame.key.name(ev.key) or hex(ev.key), what)
                    for e in events:
                        mirror.post_input(*e)
                else:
                    if ev.key in MODIFIER_KEYSYMS:
                        keysym = MODIFIER_KEYSYMS[ev.key]
                    elif ev.key in SPECIAL_KEYSYMS:
                        keysym = SPECIAL_KEYSYMS[ev.key]
                    elif altgr:  # @ # $ { } [ ] \ | ~ €: where they sit depends on the phone's layout
                        mirror.post_input("type_text", ev.unicode)
                        keysym = 0
                    elif not ctrl and ev.unicode and 0x20 <= ord(ev.unicode) <= 0x7E:
                        keysym = ord(ev.unicode)
                    elif not ctrl and ev.unicode and ev.unicode.isprintable():
                        mirror.post_input("type_text", ev.unicode)  # ç ş ğ ı İ ü ö ...: pasted on the phone
                        keysym = 0
                    elif ctrl and 0x20 <= ev.key <= 0x7E:
                        # Ctrl+C / V / X / A / Z ... -> Command+key, the iPhone's shortcuts
                        deferred = ev.key == pygame.K_v and push_windows_clipboard(then_paste=True)
                        if not deferred:  # (a picture pastes once it's on the phone)
                            for e in (("key", True, CMD_KEYSYM), ("key", True, ev.key), ("key", False, ev.key),
                                      ("key", False, CMD_KEYSYM)):
                                mirror.post_input(*e)
                        if ev.key in (pygame.K_c, pygame.K_x) and settings["clipboard"]:
                            mirror.pull_phone_clipboard(0.5)  # the copy lands on the phone, then comes here
                        keysym = 0
                    else:
                        keysym = 0
                    if keysym:
                        pressed_keysyms[ev.key] = keysym
                        mirror.post_input("key", True, keysym)
            elif ev.type == pygame.TEXTINPUT and apps_on:
                text_ = ev.text
                if text_ == " " and now < apps_swallow_space:
                    continue
                if text_.isprintable():
                    asearch.type(text_)
                    redraw = True
            elif ev.type == pygame.TEXTINPUT:
                # Unicode input (automation tools, likely the emoji panel, touch keyboard, IMEs and
                # voice typing) comes only as TEXTINPUT; normal typing also as KEYDOWN, sent above
                text = typed.to_send(ev.text, now)
                if text and mirror is not None:
                    for e in text_input_events(text):
                        mirror.post_input(*e)
            elif ev.type == pygame.KEYUP:
                keysym = pressed_keysyms.pop(ev.key, 0)
                if keysym and mirror is not None:
                    mirror.post_input("key", False, keysym)

        hello_t = time.perf_counter()
        if hello_gate.covered and hello_front(hello_t):
            if hello_state["retry_until"] is not None and hello_gate.can_ask() and not hello_gate.left:
                hello_ask("automatic retry", retry=True)
                redraw = True
            elif hello_gate.should_auto():
                hello_ask(hello_state["auto"])  # Windows asks by itself (once; after a No, a click asks)
                redraw = True
        if hello_state["retry_until"] is not None and (hello_t > hello_state["retry_until"] or hello_gate.left
                                                       or not hello_gate.can_ask()):
            hello_state["retry_until"] = None  # not in front in time, or Windows locked: a click asks
        # Pause when idle (v0.7 R14): not while the phone's sound plays, a recording runs or another pause holds
        idle_after = idlepause.seconds(settings["idle_pause"])
        if idle_timer.paused and idle_after <= 0:
            idle_resume("Pause when idle turned off")
        # Not in mini mode (v0.7.3, review 2 N4): it's for glancing while working elsewhere, so no click comes, and
        # a map or a timer went blank. Stepping away is Windows locking's case. Into mini mode while paused (the
        # tray menu): it's to be watched, so the picture comes back. Only while it shows: mini mode hidden in the
        # tray is watched by no one, and with "Keep on" the idle pause is what lets the iPhone lock (review of #198)
        glancing = mini and not window_hidden
        if glancing and idle_timer.paused:
            idle_resume("mini mode")
        idle_keep = (glancing or mirror is None or mirror.recorder is not None or "error" in box
                     or now - getattr(mirror, "audible_t", -1e9) < SOUND_RECENT
                     or getattr(mirror, "camera_paused", False) or bool(window_hidden and pauses_when_hidden(settings)))
        if idle_timer.tick(now, idle_after, idle_keep):
            logger.info("not used for %.4g min: mirror paused (a click resumes it)", idle_after / 60)
            if settings["lock_on_idle"] and mirror is not None:  # before the streams stop (it needs the screen state)
                mirror.request_lock("not used for a while")
            redraw = True
        if box.pop("idle_redraw", False):
            redraw = True
        if (mirror is not None and hasattr(mirror, "set_idle_paused")
                and getattr(mirror, "idle_paused", False) != idle_timer.paused):
            mirror.set_idle_paused(idle_timer.paused)
        if mirror is not None:
            for e in scroll.tick(now) + pinch.tick(now) + wheel.tick(now):
                mirror.post_input(*e)
            pad.tick(now)
            clip = mirror.phone_clip
            if clip is not None and clip is not last_phone_clip:
                last_phone_clip = clip
                if settings["clipboard"]:
                    from phonyscreen import winclip

                    private = len(clip) > 2 and bool(clip[2])  # marked private on the phone: the same here
                    ok = winclip.set_text(clip[1], pygame.display.get_wm_info().get("window"), private=private)
                    if ok:
                        copies.came_from_us(winclip.sequence_number())  # ours: don't send it back
                    logger.info("phone copy -> Windows clipboard (%d chars)%s%s", len(clip[1]),
                                " marked private" if private else "", "" if ok else " FAILED")
            phone_pic = mirror.phone_image
            if phone_pic is not None and phone_pic is not last_phone_image:
                last_phone_image = phone_pic
                if settings["clipboard"]:
                    from phonyscreen import winclip

                    def convert(data: bytes = phone_pic[1], private: bool = len(phone_pic) > 2 and bool(phone_pic[2])) -> None:
                        formats = winclip.image_formats(data)  # big photos take a second: not here
                        box["clip_formats"] = (formats and formats + (winclip.private_formats() if private else []), len(data))
                        with contextlib.suppress(Exception):
                            pygame.event.post(pygame.event.Event(NEWFRAME))

                    threading.Thread(target=convert, daemon=True, name="clipboard-picture").start()
            converted = box.pop("clip_formats", None)
            if converted is not None:
                from phonyscreen import winclip

                formats, size = converted
                ok = bool(formats) and winclip.set_formats(formats, pygame.display.get_wm_info().get("window"))
                if ok:
                    copies.came_from_us(winclip.sequence_number())
                logger.info("phone picture -> Windows clipboard (%d KB)%s", size // 1024, "" if ok else " FAILED")
        geom.update(disp=disp, bz=bz, blocked=bool(idle or keypad_on or mirror is None or touch_down
                                                   or hello_gate.covered  # (the touchpad's own fingers too)
                                                   or (vol.open and volume_place().box.collidepoint(pygame.mouse.get_pos()))
                                                   or volume_row(pygame.mouse.get_pos()) is not None))
        if geom["hwnd"] is None:
            with contextlib.suppress(Exception):
                geom["hwnd"] = pygame.display.get_wm_info()["window"]
        if mirror is not None:
            models.set_display(getattr(mirror, "_display_size", None))
            if mirror.target_height != target_h:  # a new connection starts with the size it was given
                mirror.target_height = target_h
        msg = box.pop("toast", None)
        if msg:
            toast, redraw = shortmsg.up(msg), True
        saved = box.pop("report_saved", None)
        if saved is not None:  # Report an issue: its card takes the drop card's place
            report_state["card"] = {"path": saved[0], "rows": saved[1], "facts": saved[2],
                                    "until": time.perf_counter() + REPORT_CARD_SECONDS}
            drop_state["card"], toast, redraw = None, None, True
        if box.get("dropping") is not None:  # a file drop on its way to the phone
            res = getattr(box["dropping"], "drop_result", None)
            if box["dropping"] is not mirror:  # the connection went away under it
                box["dropping"], toast, redraw = None, shortmsg.up(shortmsg.problem("Couldn't send it: the connection dropped")), True
            elif res is not None and res[0] != box.get("drop_seq"):
                box["dropping"], redraw = None, True
                card = res[2] if len(res) > 2 else None
                if card is not None:  # on the phone: the card says what to do and does it (v0.7 R17)
                    toast = None
                    holds = settings["right_click"] == "hold"  # (else right-click is Home: "click and hold")
                    lines = [dropfile.paste_where(holds) if ln == dropfile.PASTE_WHERE else ln for ln in card[1]]
                    drop_state["card"] = {"kind": card[0], "lines": lines, "opened": False,
                                          "until": now + DROP_CARD_SECONDS}
                    report_state["card"] = None  # (one card at that place)
                else:
                    toast = shortmsg.up(shortmsg.problem(res[1]))
        if "clip_seqno" in box:
            copies.came_from_us(box.pop("clip_seqno"))
        done_drag = box.pop("drag_done", None)
        if done_drag is not None:
            if done_drag in photo_drags:
                photo_drags.remove(done_drag)
            if done_drag.result == "failed":
                toast, redraw = shortmsg.up(shortmsg.problem("Couldn't copy from the iPhone")), True
        if photo_saver is not None and photo_saver.finished and not photo_cache.get("save_told"):
            photo_cache["save_told"] = True
            n, bad = len(photo_saver.saved), len(photo_saver.failed)
            msg = f"Saved {n} to Pictures › iPhone" if not bad else f"Saved {n}, {bad} couldn't be copied"
            if not photo_saver.saved and not bad:
                msg = "Already in Pictures › iPhone"
            toast, redraw = shortmsg.up(shortmsg.Message(msg, "problem" if bad else "ok")), True
            if photo_saver.saved:
                with contextlib.suppress(Exception):
                    os.startfile(photo_saver.folder)  # noqa: S606 - our own folder
        if toast is not None and now > toast[1]:
            toast, redraw = None, True
        if qr_copied["until"] and now >= qr_copied["until"]:
            qr_copied["until"], redraw = 0.0, True
        if drop_state["card"] is not None and now > drop_state["card"]["until"]:
            redraw = True  # (draw_drop_card puts it away)
        if report_state["card"] is not None and time.perf_counter() > report_state["card"]["until"]:
            redraw = True
        volume_tick()
        if now < flash_until + 0.05 or (mirror is not None and mirror.recorder is not None):
            redraw = True
        bar.locked = bool(idle or keypad_on)
        bar.keypad_on, bar.settings_on, bar.menu_on = keypad_on, settings_on, menu_on
        bar.photos_on = photos_on
        qr.tick(time.monotonic())
        if idle or keypad_on or not settings["qr_codes"] or mirror is None or hello_gate.covered or idle_timer.paused:
            qr.clear()
        if qr.found is None or qr.found.text != qr_dismissed:
            qr_dismissed = None if qr.found is None else qr_dismissed
        if qr.version != qr_seen_version:
            qr_seen_version, redraw = qr.version, True
        if apps_on:
            redraw = True  # the caret, icons arriving
        if photos_on and photo_cache.get("surf") is not None and photo_cache.get("seen") != photo_versions():
            redraw = True  # thumbnails arrived: they fade in now (a still iPhone sends no pictures to redraw with)

        bar.recording = mirror is not None and mirror.recorder is not None
        bar.mini = mini
        bar.keys = settings["shortcut_keys"]
        bar.update = upd.notice is not None  # a dot on the settings button; the update itself is in Settings › About
        bar.landscape = rot_shown in (90, 270)
        link_state()
        bar.turn = rot_turn
        if keypad_on and keypad_digits >= 4 and now - keypad_last > 2.0:
            keypad_on, redraw = False, True  # passcode entered; get out of the way
        if pass_card["on"] and ((keypad_digits >= 4 and now - keypad_last > 2.0)
                                or now - max(pass_card["t"], keypad_last) > PASS_CARD_SECONDS):
            pass_card["on"], redraw = False, True

        if rot_turn:  # the turn ends when the iPhone turns by itself, locks, or a new connection comes (#224)
            phone_rot = getattr(mirror, "_rotation", 0) if mirror is not None else None
            why = ("a new connection" if mirror is not turn_seen["mirror"] else
                   "the iPhone's own rotation" if phone_rot != turn_seen["phone_rot"] else
                   "the iPhone locking" if mirror is not None and getattr(mirror, "backlight", None) is not None
                   and not str(mirror.backlight).startswith("active") else None)
            if why is not None:
                rot_turn, redraw = 0, True
                logger.info("rotate: upright again (%s)", why)
        turn_seen["mirror"] = mirror
        turn_seen["phone_rot"] = getattr(mirror, "_rotation", 0) if mirror is not None else None
        note_shape(mirror)
        rot = shown_rotation(last_shape["rot"], rot_turn)
        if rot != rot_shown:
            redraw = True
        status = mirror.status if mirror is not None and "error" not in box else box.get("status", "")
        reconnecting = mirror is None and "reconnecting" in box
        cable = mirror is None and bool(getattr(prepare, "waiting_cable", False))  # only the cable, and it isn't plugged in
        if cable != box.get("_cable_logged", False):
            box["_cable_logged"] = cable
            logger.info("only the USB cable: %s", "waiting for the iPhone on it" if cable else "no longer waiting")
        stuck = reconnecting and not cable and reconnect_stuck(box, now)  # tries failing for a while: why, and buttons (#240)
        if stuck != box.get("_stuck_logged", False):
            box["_stuck_logged"] = stuck
            logger.info("reconnecting: %s", f"still no connection ({stuck_problem(box).guide}"
                        f"{'' if 'error' in box else ', no try failed yet'}), \"Couldn't reconnect\" shown"
                        if stuck else "\"Couldn't reconnect\" gone")
        if idle:
            status = ""  # the locked view explains it
        camera_on = mirror is not None and mirror.camera_paused
        if camera_on:
            status = ""
        sounding = mirror is not None and now - getattr(mirror, "audible_t", -1e9) < SOUND_RECENT
        was_protected, protected = protected, (
            mirror is not None and not idle and not camera_on and not reconnecting
            and black_sound.showing(sounding, str(getattr(mirror, "backlight", None) or "").startswith("active"), now))
        if protected != was_protected:
            logger.info("picture black while the sound plays: %s", "maybe a protected video, note shown"
                        if protected else "note gone")
        autohide = bar_hides(settings, mini)
        if autohide or pill_fader.state != "shown":  # the pill fades away and comes back (v0.7 R7)
            if window_hidden or minimizer.morphing or not winwindow.is_on_screen(hwnd):
                pill_fader.finish()
            else:
                pc = winwindow.pointer_client(hwnd, (pill_catch.hwnd,) if pill_catch.hwnd else ())
                near = pill_tap or (pc is not None and pc[2] and pillfade.near_zone(lay).collidepoint(pc[0], pc[1]))
                hold = (menu_on or settings_on or photos_on or keypad_on or apps_on or idle or reconnecting
                        or hello_gate.covered or not got_picture or "error" in box or spanel.dragging is not None)
                pressed = (touch_down or bool(fingers.down_ids) or bool(system.active)
                           or any(pygame.mouse.get_pressed()) or vol.open or vol.held)  # (keeps it, never brings it back)
                if pill_fader.state in ("hidden", "hiding") and autohide and (near or hold):
                    place_pill_catch(True)  # (coming back: catching before the overlay is built, ~5-30 ms)
                pill_fader.tick(now, autohide, hold, near, pressed)
            place_pill_catch(pillcatch.wanted(pill_fader.state, pill_fader.in_shape))
            pill_tap = False
            pill_retire(now)
            if box.pop("pill_redraw", False):
                redraw = True
        if not redraw and settings_on and not window_hidden and tile_player.due(now):
            show_tile_frame(now, update=True)  # only the tile changes: only the tile goes to the screen
        for fade_, cache_, shown_ in ((panel_fade, panel_cache, settings_on and not photos_on),
                                      (photo_fade, photo_cache, photos_on)):
            if (not redraw and shown_ and not window_hidden and lay.panel is not None and fade_.old is not None
                    and cache_.get("surf") is not None
                    and not (fade_.opaque and fade_.active(now) and now - fade_paced.get(id(fade_), 0.0) < FADE_PACE)):
                # a hover or press fading: only its rects to the screen (a whole panel's theme fade at 30 fps: each
                # of its frames blends the whole panel, the phone's frames come first)
                fade_paced[id(fade_)] = now
                done_rects = [r.move(lay.panel.topleft) for r in fade_.rects]
                for r in fade_.rects:
                    screen.blit(cache_["surf"], (r.x + lay.panel.x, r.y + lay.panel.y), r)
                done_rects += fade_with_live(fade_, (lambda: spanel.draw_live(screen, now)) if fade_ is panel_fade
                                             else (lambda: ppanel.draw_live(screen, now)), now,
                                             None if fade_ is panel_fade else (lambda: draw_thumb_fades(now)))
                if fade_ is panel_fade and steam_busy(now):
                    done_rects += about_steam(now, force=True)  # (in the same frame: never the still icon between)
                if done_rects:
                    pygame.display.update(done_rects)
        if not redraw and bar_fades_moving(now) and not window_hidden and pill_fader.state == "shown":
            bar.levels, bar.press_level = bar_levels(now)  # the pill's hover or press fading: the pill alone
            chrome.draw_bar(screen, lay, bar)
            pygame.display.update(lay.bar)
        if theme_change["shadow_at"] is not None and now >= theme_change["shadow_at"]:
            theme_change["shadow_at"] = None  # half-way through the panel's cross-fade: the shadow's hairline too
            win_shadow.update(lay, screen_radius(*disp), style.theme)
        if size_pending is not None and (now >= size_pending[1] or not spanel.choice_moving("size_mode", now)):
            pending_mode, size_pending = size_pending[0], None  # the thumb is there: now the window resizes
            apply_size_mode(pending_mode)
            redraw = True
        if not redraw and not window_hidden and steam_busy(now):
            # the coffee's steam: only its box (forced when a hover or press fade just drew over the button)
            moved = about_steam(now, force=panel_fade.active(now)) + card_steam(now)
            if moved:
                pygame.display.update(moved)
        if (not redraw and settings_on and not photos_on and not window_hidden and lay.panel is not None
                and fold_motion["m"] is not None and panel_cache.get("surf") is not None):
            moved = fold_frame(now)  # a fold opening or closing: only its area and its arrow
            if moved:
                pygame.display.update(moved)
        if (not redraw and settings_on and not photos_on and not window_hidden and lay.panel is not None
                and (spanel.anims or spanel.glides) and panel_cache.get("surf") is not None
                and not (panel_fade.opaque and panel_fade.active(now))):  # (in a theme fade, with the panel)
            moved = spanel.draw_live(screen, now, force=False)  # a switch or a choice in motion (roadmap 10b): only its rect
            if moved:
                pygame.display.update(moved)
        if (not redraw and photos_on and not window_hidden and lay.panel is not None and ppanel.tab_glide is not None
                and photo_cache.get("surf") is not None and not (photo_fade.whole and photo_fade.active(now))):
            moved = ppanel.draw_live(screen, now, force=False)  # the Photos tabs' thumb in motion: only its rect
            if moved:  # (also during a tab's grid fade, which never covers the tabs)
                pygame.display.update(moved)
        if (not redraw and photos_on and not window_hidden and lay.panel is not None and ppanel.arrived
                and photo_cache.get("surf") is not None and not photo_fade.active(now)):
            moved = draw_thumb_fades(now)  # thumbnails fading in: only their tiles (a fade playing draws them itself)
            if moved:
                pygame.display.update(moved)
        if not (redraw or status or reconnecting or any(f.moving(now) for f in (fail_fade, rec_motion, msg_motion, tips_motion, pass_motion, qr_motion)) or (idle, camera_on, protected) != box.get("_idle_drawn")):
            continue
        box["_idle_drawn"] = (idle, camera_on, protected)
        if mirror is not None:
            mirror.newframe_pending.clear()
        slot = None
        if mirror is not shown_mirror:  # connected again: a new LeanMirror, frames counted from 0
            shown_mirror, last_seq, remap = mirror, -1, mirror is not None
            black_sound.reset()
        if mirror is not None:
            with mirror.slot_lock:
                slot = mirror.slot
        if slot is not None:
            last_slot = slot
        if slot is not None and slot[6] != last_seq:
            last_seq = slot[6]
            if settings["qr_codes"] and not idle and not keypad_on and mirror is not None:
                g = getattr(mirror, "frame_geometry", None)
                if g:
                    qr.offer(getattr(mirror, "last_av_frame", None), (g[2], g[3]), last_seq, now)
            if not frame_is_dark(slot[0]):
                bright = slot
            black = frame_is_black(slot[0])
            black_sound.frame(black, sounding, now)
            if protected and not black:  # the picture is back: no note on it
                protected = False
                logger.info("picture black while the sound plays: note gone")
            if black:
                black_since = black_since or now
            else:
                black_since = None
            with mirror.stats.lock:  # type: ignore[union-attr]
                mirror.stats.shown.append(now)  # type: ignore[union-attr]
                mirror.stats.pipeline_ms.append((now - slot[5]) * 1000)  # type: ignore[union-attr]
        show = bright if (idle and bright is not None) else (last_slot if reconnecting else slot)
        picture = None
        if show is not None:
            data, w, h, vw, vh = show[:5]
            picture = pygame.image.frombuffer(data, (w, h), "RGB").subsurface(pygame.Rect(0, 0, vw, vh))
            if rot:
                picture = pygame.transform.rotate(picture, -rot)  # clockwise
            new_disp = (predicted_disp(mirror, rot) if last_shape["geometry"] else
                        picture.get_size() if mirror is not None else disp)
            if picture.get_size() != new_disp:  # a frame from before a resize: scaled until new ones come
                picture = pygame.transform.smoothscale(picture, new_disp)
            if new_disp != disp or rot != rot_shown or (remap and mirror is not None):
                adopt_disp(new_disp, rot)
        elif rot != rot_shown:  # no picture yet, but the iPhone was turned meanwhile
            adopt_disp(predicted_disp(mirror, rot), rot)
        if layout_waits or not fits_screen():  # minimized while the size changed: drawn once it's back
            if not layout_waits:  # (not expected any more; one bad frame must not end the window)
                logger.warning("window %dx%d smaller than its layout %dx%d: laid out again", *screen.get_size(),
                               *lay.size)
                layout_waits = True
            box["_idle_drawn"] = None  # (drawn again then)
            continue
        screen.fill((0, 0, 0))
        view = screen.subsurface(pygame.Rect(bz, bz, disp[0], y0 + disp[1]))
        fail_pressed = fail_shown()  # (before its places are forgotten)
        fail_hits.clear()
        fail_keep.clear()
        fail_over_picture["on"] = False
        # over the connecting screen too, at the start and after a reconnect (#350); "Couldn't connect" shows, with
        # its buttons: nothing on it comes from the iPhone
        hello_cover = hello_gate.covered and (picture is not None or not ("error" in box or cable))
        # Pause when idle (v0.7 R14), also with no picture under it: connected again while paused, none comes (#350)
        resting = idle_timer.paused and not reconnecting and (picture is not None or (mirror is not None
                                                                                      and "error" not in box))
        if tray_stale["seq"] is not None and show is not None:
            if window_hidden or getattr(mirror, "tray_paused", False):
                tray_stale["seq"] = show[6]  # the last frames arrive as the streams stop: old too by the time it's back
            elif show[6] != tray_stale["seq"]:
                tray_stale["seq"] = None  # the phone's first picture since it came back
        stale = tray_stale["seq"] is not None and picture is not None
        if idle or camera_on or resting or stale:
            on_screen["old_t"] = now  # (locked, or no stream: what came before this is an old picture afterwards)
        # the iPhone's picture itself is in the window now, not blurred, covered or an old one: a recording may start
        # with it (roadmap 10i)
        clear = (picture is not None and not (hello_cover or idle or reconnecting or camera_on or resting or stale or protected
                                              or keypad_on or pass_card["on"] or "error" in box)
                 and getattr(mirror, "last_frame_t", now) > on_screen["old_t"])
        on_screen["mirror"] = mirror if clear else None
        if hello_cover:  # Windows Hello first (v0.7 R13): no picture at all, not even blurred
            draw_hello(view, y0, disp[0], disp[1], hello_gate.asking, hello_gate.note, ui)
        elif picture is not None and (idle or reconnecting or camera_on or resting or stale):
            key = (show[6], disp, rot_shown)  # type: ignore[index]
            if blur_cache.get("key") != key:
                blur_cache.update(key=key, surf=privacy_blur(picture))
            view.blit(blur_cache["surf"], (0, y0))
        elif picture is not None:
            view.blit(picture, (0, y0))
        elif cable:  # nothing went wrong: it waits for the cable
            ox, oy = view.get_abs_offset()
            mx, my = pygame.mouse.get_pos()
            hits = draw_plug_in(view, y0, disp[0], disp[1], ui, (mx - ox, my - oy), fail_pressed, fail_level(True),
                                report_room(), keep=(kept := []))
            fail_hits.update({k: r.move(ox, oy) for k, r in hits.items()})
            fail_keep.extend(r.move(ox, oy) for r in kept)
        else:  # no video yet: app name and progress, or why it couldn't connect (paused: only the background)
            ox, oy = view.get_abs_offset()
            mx, my = pygame.mouse.get_pos()
            retry_at = box.get("retry_at")
            hits = draw_connecting(view, y0, disp[0], disp[1], status, "error" in box, now,
                                   body=not (idle or resting or camera_on),
                                   problem=connectproblem.explain(box.get("error")) if "error" in box else None,
                                   retry_in=retry_at - now if retry_at else None, ui=ui, mouse=(mx - ox, my - oy),
                                   step=start_line.see(status, time.time()), keep=(kept := []), pressed=fail_pressed,
                                   searching=now - retry_clicked["t"] < RETRY_FEEDBACK, level=fail_level(bool("error" in box)),
                                   below=report_room())
            fail_hits.update({k: r.move(ox, oy) for k, r in hits.items()})
            fail_keep.extend(r.move(ox, oy) for r in kept)
        if picture is not None and not got_picture:  # time to picture (v0.7 R6): one log line per start
            start_line.picture(time.time(), str(getattr(prepare, "mode", None)
                                                or ("wifi" if args.userspace_wifi else "usb" if args.userspace else "")))
        got_picture = got_picture or picture is not None
        if support_on and ("error" in box or "reconnecting" in box) and not cfg.get("support_shown"):
            support_on = False  # not in a session that had a connection failure (v0.7.3, review 2 N10): still due
            logger.info("support card: not in this session (a connection failure)")  # for the next one
        if got_picture and not support_counted:  # a start that reached the picture counts toward the card
            support_counted = True
            with contextlib.suppress(Exception):
                update_config(**support.count_run(load_config(), time.time()))
        if keys_note and got_picture and toast is None and not tips_hits:  # after the tips are put away
            toast, keys_note = shortmsg.up(shortmsg.info("Shortcut keys changed: see Settings › Input")), False
            update_config(keys_note_shown=True)
        if bar_note and mini and pill_fader.state in ("hiding", "hidden") and toast is None:
            toast, bar_note = shortmsg.up(shortmsg.info(BAR_NOTE)), False
            update_config(bar_note_shown=True)
        if hello_cover:
            pass
        elif cable and picture is not None:
            ox, oy = view.get_abs_offset()
            mx, my = pygame.mouse.get_pos()
            hits = draw_plug_in(view, y0, disp[0], disp[1], ui, (mx - ox, my - oy), fail_pressed, fail_level(True),
                                report_room(), over_picture=True, keep=(kept := []))
            fail_hits.update({k: r.move(ox, oy) for k, r in hits.items()})
            fail_keep.extend(r.move(ox, oy) for r in kept)
        elif reconnecting and picture is not None and stuck:  # over the blurred picture: why, and buttons (#240)
            ox, oy = view.get_abs_offset()
            mx, my = pygame.mouse.get_pos()
            retry_at = box.get("retry_at")
            hits = draw_reconnect_failed(view, y0, disp[0], disp[1], status, stuck_problem(box),
                                         retry_in=retry_at - now if retry_at else None, ui=ui,
                                         mouse=(mx - ox, my - oy), keep=(kept := []),
                                         searching=now - retry_clicked["t"] < RETRY_FEEDBACK, pressed=fail_pressed,
                                         level=fail_level(True), below=report_room())
            fail_hits.update({k: r.move(ox, oy) for k, r in hits.items()})
            fail_keep.extend(r.move(ox, oy) for r in kept)
            fail_over_picture["on"] = True
        elif reconnecting and picture is not None:
            draw_reconnecting(view, y0, disp[0], disp[1], status, now, ui)
        elif resting:
            draw_paused(view, y0, disp[0], disp[1], ui)
        elif camera_on:
            draw_camera_on(view, y0, disp[0], disp[1], ui)
        elif idle and not keypad_on:
            title = "Waiting for your iPhone" if stream_stopped and not screen_off else "iPhone is locked"
            draw_locked(view, y0, disp[0], disp[1], title, ui)
        elif protected and picture is not None and not keypad_on:
            draw_protected(view, y0, disp[0], disp[1], ui)
        if not fail_hits and not hello_cover:  # the card goes, over what has come in its place
            fail_fade.to(0.0, now, failcard.FADE)
            failcard.draw_leaving(view, fail_fade.value(now), ui)
        if keypad_on and picture is not None and not hello_cover:
            draw_keypad(view, y0, disp[0], disp[1])
        draw_bezel(screen, y0, disp[0], disp[1], bz, ui)  # also rounds off the corners of what's under it
        if lay.disp != disp or lay.bz != bz:
            relayout()
        bar.levels, bar.press_level = bar_levels(now)
        chrome.draw_bar(screen, lay, bar)
        if lay.panel is None or photos_on:  # no Settings on screen: no tile plays, its frames go
            tile_player.release()
        if lay.panel is None:  # (a theme change with no panel on screen: nothing to cross-fade when one opens)
            theme_change["panel"] = theme_change["photos"] = False
        elif photos_on:
            theme_change["panel"] = False
        else:
            theme_change["photos"] = False
        if lay.panel is not None and photos_on:
            draw_photos()
        elif lay.panel is not None:
            info = panel_info()
            hp = (spanel.hover, spanel.pressed_shown)  # (only these changed: the change fades, only where they are)
            pkey = ((lay.panel.size, ui, spanel.page, int(spanel.scroll), tuple(sorted(spanel.open_folds)),
                     tuple(sorted(spanel.pending.items())),
                     # (the volume only on its page: the bar's slider would redraw all of Settings at every move)
                     tuple(sorted((k, v) for k, v in settings.items() if k != "pc_volume" or spanel.page == "Sound")),
                     spanel.live_rows(info), info["status_short"], info["update_status"], info["update_available"],
                     info["update_notes"], info["autostart_hint"], info["hello_hint"], info["install_app_status"],
                     info["notify_status"],
                     info["notify_apps"], info["notify_phone_link"], style.theme), hp)
            if panel_cache.get("key") != pkey:
                old_key, old_surf = panel_cache.get("key"), panel_cache.get("surf")
                old_hits, old_tip = dict(spanel._hits), spanel.tip_rect
                old_folds, old_end, old_over = dict(spanel.folds), spanel.content_end, spanel.overflows
                surf = pygame.Surface(win_size, pygame.SRCALPHA)
                spanel.draw(surf, lay.panel, ui, settings, info)
                new = surf.subsurface(lay.panel).copy()
                if (old_key is not None and old_surf is not None and old_surf.get_size() == new.get_size()
                        and old_key[0][4] != pkey[0][4] and old_key[0][:4] == pkey[0][:4]
                        and old_key[0][-1] == pkey[0][-1]):  # a fold opened or closed: it moves (roadmap 10b)
                    # (a connection row may come or go at the same time: only the fold's place must stay)
                    fold_motion["m"] = None
                    for fk in set(old_key[0][4]) ^ set(pkey[0][4]):
                        opening = fk in spanel.open_folds
                        fgeom, fend = ((spanel.folds.get(fk), spanel.content_end) if opening
                                       else (old_folds.get(fk), old_end))
                        same_place = (fk in old_folds and fk in spanel.folds
                                      and old_folds[fk][0] == spanel.folds[fk][0])
                        if not (fgeom is not None and same_place and not (old_over or spanel.overflows)):
                            logger.debug("fold %s: at once (moved %s, scrolls %s)", fk, not same_place,
                                         old_over or spanel.overflows)
                        else:
                            start_fold_motion(fk, opening, new if opening else old_surf, fgeom, fend, now)
                if theme_change["panel"] and old_surf is not None and old_surf.get_size() == new.get_size():
                    panel_fade.start(old_surf, new, [new.get_rect()], now, uianim.THEME_FADE,  # the whole panel
                                     under=style.THEMES["dark" if style.theme == "light" else "light"]["PANEL"], wait=True)
                    theme_drawn()
                elif old_key is not None and old_surf is not None and old_key[0] == pkey[0]:
                    was_pressed = old_key[1][1]
                    dur = (uianim.PRESS_IN if spanel.pressed_shown and spanel.pressed_shown != was_pressed
                           else uianim.PRESS_OUT if was_pressed and was_pressed != spanel.pressed_shown
                           else uianim.HOVER_FADE)
                    panel_fade.start(old_surf, new, hover_rects([*old_key[1], *hp], old_hits, spanel._hits,
                                                                (old_tip, spanel.tip_rect), lay.panel), now, dur)
                elif old_surf is not None:
                    panel_fade.carry_on(old_surf, new, now)
                panel_cache.update(key=pkey, surf=new)
            spanel.draw_values(panel_cache["surf"], lay.panel, ui, info)  # the frame rate and the like: their rows only
            theme_change["panel"] = False
            screen.blit(panel_cache["surf"], lay.panel.topleft)
            fade_with_live(panel_fade, lambda: spanel.draw_live(screen, now), now)  # switches and choices in motion
            fold_frame(now)  # About › Developer opening or closing
            about_steam(now, force=True)  # the coffee's steam while "Support PhonyScreen" is hovered
            hov = spanel.hovered_tile() if not window_hidden else None
            if spanel.page != "Input":
                tile_player.release()  # (left the page: its frames go)
            elif hov is not None:
                t_rect, t_clip, (t_action, t_badge, t_frame, t_motion) = hov
                tile_player.hover(tileanim.tile_key(t_action, t_frame, t_motion, t_badge, t_rect.size, ui),
                                  t_rect, t_clip, now)
            else:
                tile_player.hover(None, None, None, now)
            show_tile_frame(now)
        card_at.clear()
        draw_old_copy_card()
        draw_tips()
        draw_support()
        draw_drop_card()
        draw_report_card()
        draw_pass_card()
        said_bottom = draw_messages()
        hint = drop_state.get("hint")
        if hint is not None:  # over everything on the phone while files are dragged over the window
            draw_drag_hint(view, y0, disp[0], disp[1], hint.title, hint.sub, hint.ok, ui)
        if apps_on:
            st_ = "Unlock the iPhone first" if idle else ("Not connected to the iPhone" if photo_provider() is None else "")
            want = asearch.draw(screen, lay.screen, ui, app_list, recent_apps, st_)
            if app_list is not None and want:
                app_list.want_icons(want)
        else:
            draw_qr_card()
        # the "⋯" menu and tooltips go over the notes: the Recording badge hid "Stop recording"
        if menu_on:
            chrome.draw_menu(screen, lay, bar, menu_hover)
        else:
            chrome.draw_tip(screen, lay, bar)
            if vol.open or vol.fade.value(now) > 0.01:  # the volume's pill (its point only under a bar that's there)
                volumemod.draw(screen, volume_place(), ui, vol.heard, vol.muted or not vol.sound, vol.fade.value(now),
                               pill_fader.state == "shown", vol_seen["speaker"])
        drawn = dict(card_at)  # what's PhonyScreen's over the phone in this picture (see ``shown``)
        for name, hits in (("drop", drop_card_hits), ("report", report_hits), ("passcode", pass_hits)):
            if "card" in hits:
                drawn[name] = pygame.Rect(hits["card"])
        if keypad_on and picture is not None and not hello_cover:
            drawn["keypad"] = keypad_layout(*disp)[0].move(bz, y0 + bz)
        if apps_on:
            drawn["apps"] = pygame.Rect(lay.screen)  # (a click anywhere on the screen is the box's: it closes it)
        if menu_on:
            drawn["menu"] = chrome.menu_rects(lay, bar)[0]
        elif vol.open:
            drawn["volume"] = volume_place().box
        shown.update(ui=drawn, drawn_gen=shown["gen"])
        bar_hold["locked"] = bar.locked  # (as it was drawn)
        if now < flash_until:  # screenshot taken
            a = int(200 * (flash_until - now) / 0.25)
            fl = pygame.Surface(disp, pygame.SRCALPHA)
            fl.fill((255, 255, 255, max(0, min(255, a))))
            screen.blit(fl, lay.screen.topleft)

        lines: list[str] = []
        if status and picture is not None and not reconnecting:  # without a picture, the connecting screen shows it
            lines.extend(style.wrap(status, max(13, disp[1] // 66), disp[0] - 64))
        if show_stats and mirror is not None:
            st = mirror.stats
            with st.lock:
                fps = sum(1 for t in st.shown if now - t <= 2.0) / 2.0  # frames shown in the last 2 s
                lines.append(f"{fps:4.1f} fps | in->screen {Stats.avg(st.pipeline_ms):4.0f} ms"
                             + (f" | buffer {Stats.avg(st.held_ms):2.0f} ms" if settings["smooth_picture"] else ""))
                lines.append(
                    f"decode {Stats.avg(st.decode_ms):4.1f} ms | convert {Stats.avg(st.convert_ms):4.1f} ms"
                    f" | restarts {st.restarts}"
                )
        y = max(y0 + max(44, int(disp[1] * 0.065)), said_bottom)  # below the corners, the camera and the messages
        for line in lines:
            img = style.toast(line, max(13, disp[1] // 66))
            view.blit(img, ((disp[0] - img.get_width()) // 2, y))
            y += img.get_height() + 6
        pygame.display.flip()
        if minimizer.morphing:  # drawn at the new size: morph into it, then show the window
            minimizer.finish_morph(hwnd, winwindow.window_rect(hwnd), shaped_snapshot, morph_parts())
            pygame.display.flip()  # (it isn't layered any more: Windows repaints it)
            win_shadow.show(fade=SHADOW_FADE_IN)
        if not upd_marked:  # the window is up: an update helper waiting for this version can stop waiting
            upd_marked = True
            start_line.mark("window", time.time())
            if os.environ.get(updater.MARKER_ENV):  # started by the update helper: it writes "done" in a moment
                upd_result_at = time.perf_counter() + 2.0
            updater.mark_started()

    if getattr(tray, "door", None) is not None:
        tray.door.leaving = True
    with contextlib.suppress(Exception):
        center.end_calls()  # out of Windows' list now: what follows can take seconds, and its buttons would do nothing
    m_last = box.get("mirror")
    if m_last is not None and m_last.recorder is not None:
        rec, m_last.recorder = m_last.recorder, None
        rec.stop()
    if vol.dirty is not None:  # changed just before closing
        with contextlib.suppress(Exception):
            update_config(settings=settings)
    box["quit"] = True  # the backend stops reconnecting
    if hasattr(prepare, "stop"):
        prepare.stop()  # and looking for the iPhone: a search under way ends with the window
    wp = window_position()
    if mini:  # the mini window's place; the full-size window keeps where it was
        mini_pos, wp = wp or mini_pos, normal_pos
    with contextlib.suppress(Exception):
        update_config(mini=mini, mini_corner=mini_corner, **({"window_pos": list(wp)} if wp else {}),
                      **({"mini_pos": list(mini_pos)} if mini_pos else {}))
    for d in photo_drags:  # an unfinished copy into Explorer still reads from the phone: give it a moment
        d.finished.wait(2.0)
    if photo_thumbs is not None:
        photo_thumbs.stop()
    if photo_lib is not None:
        photo_lib.close()
    mirror = box.get("mirror")
    if mirror is not None:
        # "Lock the iPhone when PhonyScreen quits", not when it closes to update itself or to open setup
        if not quit_for and instances.closed_by_setup():
            quit_for = "setup's update"  # (the setup closed it: an update, not the user quitting)
            logger.info("closed by the setup: an update, the iPhone isn't locked")
        mirror.lock_on_stop = bool(settings["lock_on_quit"]) and not quit_for and not updater.quitting_for_update
        mirror.request_stop()
    backend.join(timeout=8.0)  # let the backend release the device's media session
    if pad_reader is not None:
        pad_reader.stop()
    if tray is not None:
        tray.stop()
    if session_watch is not None:
        session_watch.stop()
    hello_asker.stop()  # a Windows Hello dialog still up goes with the window
    if drop_target is not None:
        drop_target.stop()
    with contextlib.suppress(Exception):
        center.clear()
        center.stop_calls()
    if box.get("cards_win") is not None:
        box["cards_win"].stop()
    if link is not None:
        link.stop()
    lab.stop()
    from phonyscreen import audio

    audio.close_all()  # a backend still running past its join: SDL_Quit would close the device holding the GIL
    win_shadow.close()
    pill_catch.close()
    pygame.quit()
    style.reset()  # its fonts died with pygame.quit(): nothing later in this process may draw with them
    return 0


if __name__ == "__main__":
    sys.exit(main())
