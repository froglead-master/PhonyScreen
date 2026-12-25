"""The settings side panel (owner's pick "Settings B"): opens beside the phone so the phone stays
live while a setting changes. Categories at the left with the connection status under them; the
content scrolls when the window is short (small phone size on a laptop at 150 %).

``SettingsPanel.handle_*`` return actions for the viewer: ("set", key, value), ("button", name).
Coordinates are window pixels; ``ui`` is Windows' scaling.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Callable, Optional

import pygame

from phonyscreen import TEST_BUILD, idlepause, segmented, shortcuts, steam, style, tileanim, uianim

NAV_W = 152  # (132 until v0.7: "Tray and mini mode" needs the room)
# Regrouped in v0.7 (R19, R15): Touch and Shortcuts are Input (the two sliders on top: on Touch the gesture lists
# once buried them, owner 2026-12-10), Window's settings went to General and Tray and mini mode, a Privacy page,
# the connection's details into About
PAGES = ("General", "Input", "Sound", "Notifications", "Tray and mini mode", "Privacy", "Help", "About")
BUTTON_ICONS = {"open_captures": "folder", "support": "coffee"}  # a button's picture before its words
# buttons that open a page in the browser: a small arrow at their right end (UX review 2026-12-15)
OPENS_BROWSER = {"setup_guide", "known_issues", "support", "release_notes"}
OLD_PAGES = {"Touch": "Input", "Shortcuts": "Input", "Window": "General", "Connection": "About"}
NOTIFY_WINDOWS_OFF = "Windows has PhonyScreen's notifications turned off, so messages don't show."
# Settings > Notifications: what to do for each state of the Bluetooth link (ancs statuses)
NOTIFY_HINTS = {"not paired": "Pair the iPhone: Add device › Bluetooth.",
                "no notifications shared": "On the iPhone: Bluetooth on, and Settings › Bluetooth › (i) › "
                                           "Share System Notifications on.",
                "no bluetooth": "Turn Bluetooth on in Windows."}
CARDS_KEY_HINTS = {"ok": "Win + Shift + K goes to the cards.", "taken": "Another program uses Win + Shift + K."}
SIZE_OPTIONS = (("small", "Small"), ("medium", "Medium"), ("large", "Large"), ("actual", "Actual"))
# Privacy › When hidden in the tray (setting "when_hidden"; v0.7.3): "Lock" pauses too
# General › Hide the bar above the phone (setting "hide_bar"; v0.7.3)
HIDE_BAR = (("off", "Off", True), ("mini", "In mini mode", True), ("always", "Always", True))
WHEN_HIDDEN = (("mirror", "Keep on", True), ("pause", "Pause", True), ("lock", "Lock", True))
# Settings > Input by action (Shortcuts until v0.7; owner 2026-12-10: what it does first, then how on each kind of input, each
# with a picture; a list per input before that): (action, its picture, its key, ((input icon, how, picture), ...)).
# A picture is (frame, motion), two style icons: the frame muted, the motion over it in the accent colour.
# Lines go mouse, touchpad, touchscreen. A fourth item = shown only with that setting (`_shown_with`).
INPUTS = (("dev_mouse", "Mouse"), ("dev_touchpad", "Touchpad"), ("dev_touch", "Touchscreen"))
M, P, T = "dev_mouse", "dev_touchpad", "dev_touch"
ACTIONS = (
    ("Tap, drag", ("g_phone", "m_tap"), "", (
        (M, "Click, drag", ("g_mouse", "m_lbutton")),
        (P, "Click, drag", ("g_pad", "p_click")),
        (T, "Tap, swipe", ("g_phone", "m_tap")))),
    ("Touch and hold", ("g_phone", "m_press"), "", (
        (M, "Right-click", ("g_mouse", "m_rbutton"), "right_hold"),
        (M, "Hold the button down", ("g_phone", "c_press")),
        (P, "Click with two fingers", ("g_pad", "p_click2"), "right_hold"),  # Windows makes it a right-click
        (P, "Press and hold", ("g_pad", "p_press")),
        (T, "Touch and hold", ("g_phone", "t_press")))),
    ("Scroll", ("g_phone", "m_scroll"), "", (
        (M, "Wheel", ("g_mouse", "m_wheel")),
        (P, "Two fingers", ("g_pad", "p_scroll")),
        (T, "Swipe", ("g_phone", "t_scroll")))),
    ("Home", ("g_phone", "m_home"), "home", (
        (M, "Drag up from below the screen", ("g_phone", "c_home")),
        (M, "Right-click", ("g_mouse", "m_rbutton"), "right_home"),
        (P, "Two fingers up at the bottom", ("g_pad", "p_up")),
        (P, "Click with two fingers", ("g_pad", "p_click2"), "right_home"),
        (T, "Swipe up from the bottom edge", ("g_phone", "t_home")))),
    ("App Switcher", ("g_phone", "m_hold"), "switcher", (
        (M, "Drag up from below, hold, let go", ("g_phone", "c_hold")),
        (P, "Two fingers up at the bottom, rest, lift", ("g_pad", "p_rest")),
        (T, "Swipe up from the bottom, hold, let go", ("g_phone", "t_hold")))),
    ("Back", ("g_phone", "m_back"), "", (
        (M, "Drag right", ("g_phone", "c_back")),
        (P, "Two fingers right", ("g_pad", "p_right")),
        (T, "Swipe right", ("g_phone", "t_back")))),
    ("Zoom", ("g_phone", "m_pinch"), "", (
        (M, "Ctrl + wheel", ("g_mouse", "m_wheel")),
        (P, "Pinch", ("g_pad", "p_pinch")),
        (T, "Pinch", ("g_phone", "t_pinch")))),
    ("Lock / wake", ("g_phone", "m_lock"), "lock", (
        (M, "Middle-click", ("g_mouse", "m_mbutton"), "middle_lock"),)),
    ("Copy, paste", ("g_phone", "m_copy"), "Ctrl + C, Ctrl + V", ()),
)
# the rest of the keys (Home, App Switcher, Lock, copy and paste are with their action): a shortcuts.py action, or
# (keys, words) as they are
KEYS = (
    "spotlight", "control_center", "notification_center", "siri", "screenshot", "record", "mini",
    ("Ctrl + Space", "Open an iPhone app"),
    ("Ctrl + Shift + 3", "iPhone's screenshot"),
    ("F11, F12", "iPhone volume down, up"),
    ("Media keys", "Play / pause, next, previous"),
)
KEY_WORDS = {"spotlight": "Spotlight search", "screenshot": "Screenshot", "record": "Record the screen"}
# Settings › Input: the least room between key caps and the words beside them (owner 2026-12-15: in 0.7.3 at 150 %
# "Ctrl + Shift + 3" ran into its label and "Copy, paste" touched its first cap). The narrowest of the other rows
# showed 28 px at 100 %; this keeps under that, so none of them moves. Words that don't fit wrap, caps that don't
# fit go under the name: the text never shrinks.
CAPS_GAP = 24
# a labelled choice's label: the room above it, wherever it follows (after a note: 22 px at 100 %; under a key row
# it was 8, under a button's hint 13): extra room after those rows
SPACE_BEFORE_SEG = {"key": 14, "button": 9}


def space_before(prev: Optional["Row"], row: "Row", ui: float) -> int:
    """Extra room above a row: a labelled choice under a key row or a button's hint gets as much as it has under a
    note (SPACE_BEFORE_SEG; owner 2026-12-15)."""
    if prev is None or row.kind != "seg":
        return 0
    extra = SPACE_BEFORE_SEG.get(prev.kind, 0)
    if prev.kind == "button" and not prev.hint:
        extra = 0
    return max(0, round(extra * ui)) if extra else 0


def _shown_with(when: str, info: dict[str, Any]) -> bool:
    """A way of doing an action that depends on a setting: right-click (touch and hold or Home), middle-click."""
    if when == "right_hold":
        return (info.get("right_click") or "hold") == "hold"
    if when == "right_home":
        return info.get("right_click") == "home"
    if when == "middle_lock":
        return bool(info.get("middle_click_lock"))
    return True


def action_keys(key: str, mode: str) -> str:
    """An action's keys as shown: a shortcuts.py action ("home" -> "Ctrl + 1, F1"), or the text as it is."""
    return shortcuts.key_text(key, mode) if key in shortcuts.NAMES else key


def more_keys(mode: str) -> list[tuple[str, str]]:
    """(keys, words) for the "More keys" list."""
    return [(action_keys(k, mode), KEY_WORDS.get(k, shortcuts.NAMES[k])) if isinstance(k, str) else k for k in KEYS]


@dataclass
class Row:
    kind: str  # slider, toggle, seg, info, header, filters, action, tiles, key, button, note, fold
    key: str = ""
    label: str = ""
    hint: str = ""
    lo: float = 0.0
    hi: float = 1.0
    step: float = 0.05
    value: str = ""
    options: tuple = ()  # seg: ((key, label, enabled), ...)
    # a speed slider: the setting's normal value, and the offset that makes (value + offset) proportional to
    # the speed. Shown as "Slower" ... "Faster" with a tick at normal, and "Normal" / "1.5x" (not a %)
    normal: Optional[float] = None
    offset: float = 0.0
    icons: tuple = ()  # header: its icon; gesture: (frame, motion) of its picture
    inside: str = ""  # a row of a folded section (its fold's key): only there while the fold is open


def draw_fold_arrow(s: pygame.Surface, centre: tuple[float, float], a: float, width: int, turn: float,
                    color: tuple) -> None:
    """A fold's arrow: > folded (``turn`` 0), turned a quarter clockwise to v open (1), about its centre (the
    roadmap 10b motion turns it on the way)."""
    ang = math.pi / 2 * min(1.0, max(0.0, turn))
    c, sn = math.cos(ang), math.sin(ang)
    pts = [(centre[0] + dx * c - dy * sn, centre[1] + dx * sn + dy * c)
           for dx, dy in ((-a / 2, -a), (a / 2, 0), (-a / 2, a))]
    pygame.draw.lines(s, color, False, pts, width)


def key_caps(keys: str) -> list[tuple[str, str]]:
    """ "Ctrl + C, Ctrl + V" -> keycaps and what goes between them: [("cap", "Ctrl"), ("sep", "+"), ...]."""
    out: list[tuple[str, str]] = []
    for i, group in enumerate(keys.split(", ")):
        if i:
            out.append(("gap", ""))
        for j, key in enumerate(group.split(" + ")):
            if j:
                out.append(("sep", "+"))
            out.append(("cap", key))
    return out


def speed_text(row: Row, v: float) -> str:
    """A speed slider's value next to its label: "Normal", or how much faster / slower ("1.5×", "0.8×")."""
    assert row.normal is not None
    f = (v + row.offset) / max(1e-6, row.normal + row.offset)
    return "Normal" if abs(f - 1) < 0.05 else f"{f:.1f}×".replace(".0×", "×")


def slider_frac(row: Row, v: float) -> float:
    """Where value ``v`` sits on the track, 0..1. A speed slider has normal speed in the middle (slower to
    the left, faster to the right), so two speed sliders line up at "Normal" whatever their ranges
    (owner 2026-12-10: Scroll's normal sat at 45 %, Zoom's at 50 %)."""
    if row.hi <= row.lo:
        return 0.0
    v = max(row.lo, min(row.hi, v))
    n = row.normal
    if n is None or not row.lo < n < row.hi:
        return (v - row.lo) / (row.hi - row.lo)
    return 0.5 * (v - row.lo) / (n - row.lo) if v <= n else 0.5 + 0.5 * (v - n) / (row.hi - n)


def slider_value(row: Row, frac: float) -> float:
    """The value at ``frac`` of the track (the inverse of ``slider_frac``), on the row's steps."""
    frac = max(0.0, min(1.0, frac))
    n = row.normal
    if n is None or not row.lo < n < row.hi:
        v = row.lo + frac * (row.hi - row.lo)
    else:
        v = row.lo + 2 * frac * (n - row.lo) if frac <= 0.5 else n + (2 * frac - 1) * (row.hi - n)
    return round(max(row.lo, min(row.hi, round(v / row.step) * row.step)), 2)


def shortcut_inputs(saved: Any, found: Any = ()) -> tuple[str, ...]:
    """The inputs Settings > Input shows (owner 2026-12-10: leave out what this PC doesn't have). Setting
    ``shortcut_inputs``: the ones picked with the filters, or None = the ones found on this PC
    (``inputdevices.detect``); all of them if neither says."""
    known = tuple(i for i, _ in INPUTS)
    picked = tuple(i for i in known if isinstance(saved, (list, tuple)) and i in saved)
    return picked or tuple(i for i in known if i in (found or ())) or known


seg_spans = segmented.spans  # (a choice row's segments: moved to segmented.py, roadmap 10b)


# The switch in the iPhone's proportions (iOS 27, measured from the mirrored iPhone 2026-12-18, Settings ›
# Control Center: 188 x 84 px at 3x): track 63 x 28 pt, a 37 x 24 pt capsule knob 2 pt in. Ours is smaller (a
# pointer-first panel: the whole row is the target, owner 2026-12-18) at the same proportions. Pressed, the knob
# only widens toward the way it will go (no glass lens: with a pointer it read as a panel popping up; no change of
# height: the knob moved up and down, owner). The knob only ever moves sideways: its top and height never change.
SWITCH_H = 22  # (at 100 %; owner's pick of 20 / 22 / 24, 2026-12-18: 28 looked large next to the words)
TEXT_PX = 13.5  # a row's words (at 100 %: 14 px)
IOS_TRACK, IOS_KNOB = (63, 28), (37, 24)
PRESS_STEPS = 10  # the press drawn in tenths: its shapes are drawn ahead (``warm_switch``), never on a click


def text_px(ui: float) -> int:
    """A row's words in px at Windows' scale ``ui`` (the panel's one text size)."""
    return max(12, round(TEXT_PX * ui))


def switch_rect(x: int, y: int, w: int, ui: float) -> pygame.Rect:
    """A switch's track, at the right end of its row, its middle level with the row's first line. Its height
    comes from the words' own px size, not from ``ui`` apart: the two round on their own (13.5 x 1.0 = 14 px of
    words), so a switch made from ``ui`` drifted ~4 % against them from one scale to the next."""
    fs = text_px(ui)
    th = max(1, round(fs * SWITCH_H / round(TEXT_PX)))
    tw = round(th * IOS_TRACK[0] / IOS_TRACK[1])
    mid = y + max(1, round(6 * ui)) + fs * 0.65
    return pygame.Rect(x + w - tw, round(mid - th / 2), tw, th)


def switch_room(ui: float) -> int:
    """What a toggle row's words leave beside the switch (the switch and a gap)."""
    return switch_rect(0, 0, 0, ui).w + max(1, round(14 * ui))


def _knob(t: pygame.Rect) -> tuple[int, int, int]:
    """The knob's height, width at rest and inset: a whole number of px, the same above and below (so its middle is
    the track's middle exactly)."""
    kh = round(t.h * IOS_KNOB[1] / IOS_TRACK[1])
    if (t.h - kh) % 2:
        kh -= 1
    return kh, round(kh * IOS_KNOB[0] / IOS_KNOB[1]), (t.h - kh) // 2


@lru_cache(maxsize=512)
def _shape(w: int, h: int, color: tuple) -> pygame.Surface:
    """A capsule, kept here (style's cache is shared by the whole panel: a knob's shapes would be pushed out)."""
    return style.round_rect(w, h, h / 2, color)


def _knob_shapes(kw: int, kh: int, ui: float) -> tuple[pygame.Surface, pygame.Surface, int]:
    sh = 2 * max(1, round(ui / 2))  # (the iPhone's knob: a faint shadow, no dark ring; even: centred on the knob)
    return _shape(kw + sh, kh + sh, (0, 0, 0, 45)), _shape(kw, kh, style.ON_ACCENT), sh


def _pressed_width(kw0: int, kh: int, press: float) -> int:
    return max(kh, round(kw0 + uianim.STRETCH * kh * press))


def warm_switch(ui: float) -> None:
    """Draw a pressed knob's shapes ahead (once per size and theme), on a worker: made on the first press they
    took up to ~5 ms of the window thread (#254's phone check)."""
    t = switch_rect(0, 0, 0, ui)
    kh, kw0, _inset = _knob(t)
    key = (t.size, style.theme)
    if key in _switch_warmed:
        return
    _switch_warmed.add(key)

    def run() -> None:
        try:
            _shape(t.w, t.h, style.CONTROL_OFF)
            _shape(t.w, t.h, style.GREEN)
            for i in range(PRESS_STEPS + 1):
                _knob_shapes(_pressed_width(kw0, kh, i / PRESS_STEPS), kh, ui)
        except pygame.error:  # pygame quit under it
            _switch_warmed.discard(key)

    threading.Thread(target=run, daemon=True, name="switch-shapes").start()


_switch_warmed: set = set()


def draw_switch(s: pygame.Surface, t: pygame.Rect, ui: float, on: bool,
                anim: Optional[uianim.Toggle] = None, now: float = 0.0) -> None:
    """A switch at rest (``anim`` None) or as its motion has it at ``now``: pressed, the knob widens toward the way
    it will go; let go, it glides on the spring back to its width as the track cross-fades from CONTROL_OFF to
    GREEN (roadmap 10b). The knob's top and height are the same in every frame: it only moves sideways."""
    kh, kw0, inset = _knob(t)
    if anim is None:
        left, k, kw = float(t.w - inset - kw0 if on else inset), 1.0 if on else 0.0, kw0
    else:
        left, kwf, k, press = anim.shape(now, t.w, kw0, kh, inset)
        far = left + kwf if k < 0.5 else left  # (the edge that stays: the press widens it the other way)
        kw = _pressed_width(kw0, kh, round(press * PRESS_STEPS) / PRESS_STEPS)
        left = far - kw if k < 0.5 else far
    off_track, on_track = _shape(t.w, t.h, style.CONTROL_OFF), _shape(t.w, t.h, style.GREEN)
    if k <= 0.0:
        s.blit(off_track, t.topleft)
    elif k >= 1.0:
        s.blit(on_track, t.topleft)
    else:  # (a cross-fade of two cached tracks: a colour per frame would fill the shape cache)
        s.blit(off_track, t.topleft)
        top = on_track.copy()
        top.set_alpha(round(255 * k))
        s.blit(top, t.topleft)
    shadow, knob, sh = _knob_shapes(kw, kh, ui)
    kx, ky = t.x + round(left), t.y + inset  # (whole px, the top fixed: no blit_center, which rounds a middle)
    s.blit(shadow, (kx - sh // 2, ky - sh // 2 + 1))
    s.blit(knob, (kx, ky))


def tile_layout(ui: float, width: int) -> tuple[int, int, int, int]:
    """Tiles of the actions, side by side, as wide as the page allows (the same size for every action):
    (width, height, gap, tiles per line)."""
    gap = max(1, round(8 * ui))
    per = max(1, min(3, (width + gap) // (round(62 * ui) + gap)))
    tw = (width - (per - 1) * gap) // per
    return tw, round(tw * 0.78), gap, per


def key_caps_surface(keys: str, ui: float) -> pygame.Surface:
    """ "Ctrl + C, Ctrl + V" drawn as keycaps."""
    def p(v: float) -> int:
        return max(1, round(v * ui))

    cap_fs = max(10, round(11.5 * ui))
    parts: list[tuple[pygame.Surface, int]] = []  # (picture, room after it)
    for kind, t in key_caps(keys):
        if kind == "gap":
            parts.append((pygame.Surface((p(8), 1), pygame.SRCALPHA), 0))
        elif kind == "sep":
            parts.append((style.text(t, cap_fs, style.MUTED), p(3)))
        else:
            img = style.text(t, cap_fs, style.TEXT, "semibold")
            cw, ch = max(p(22), img.get_width() + p(12)), p(22)
            cap = style.round_rect(cw, ch, p(5), style.BUTTON).copy()
            cap.blit(style.round_rect(cw, ch, p(5), style.TRACK, p(1)), (0, 0))
            style.blit_center(cap, img, (cw // 2, ch // 2))
            parts.append((cap, 0))
    w = sum(img.get_width() + 2 * room for img, room in parts)
    out = pygame.Surface((max(1, w), p(22)), pygame.SRCALPHA)
    cx = 0
    for img, room in parts:
        out.blit(img, (cx + room, (p(22) - img.get_height()) // 2))
        cx += img.get_width() + 2 * room
    return out


HELLO_HINT = "When it opens or comes back from the tray."  # Privacy › Windows Hello (v0.7 R13)


def hello_hint(availability: str, on: bool) -> str:
    """The Windows Hello switch's hint: what it does, or why Windows can't ask on this PC."""
    if not on and availability in ("not_set_up", "no_device"):
        return "Set it up in Windows' sign-in options first."
    if not on and availability == "disabled_by_policy":
        return "Turned off on this PC by its administrator."
    return HELLO_HINT


def page_rows(page: str, info: dict[str, Any]) -> list[Row]:
    if page == "General":
        return [
            Row("seg", "size_mode", "Phone size",
                options=tuple((k, label, k != "actual" or bool(info.get("actual_ok"))) for k, label in SIZE_OPTIONS)),
            Row("note", hint=("Text stays crisp at every size." + ("" if info.get("actual_ok") else
                              " Actual size needs a monitor that reports its size."))),
            Row("seg", "theme", "Theme", options=(("system", "Auto", True), ("dark", "Dark", True),
                                                  ("light", "Light", True))),
            Row("note", hint="Auto follows Windows' light or dark mode."),
            Row("toggle", "on_top", "Keep PhonyScreen on top"),
            Row("seg", "hide_bar", "Hide the bar above the phone", options=HIDE_BAR),  # (v0.7.3: was a switch)
            Row("note", hint="It comes back near the top."),
            Row("toggle", "autostart", "Start when you log in", info.get("autostart_hint", "")),
            Row("toggle", "usb_only", "Use only the USB cable", "PhonyScreen doesn't connect over Wi-Fi."),  # (#282)
            Row("header", label="Screenshots and photos"),
            Row("button", "open_captures", "Open screenshots folder", info.get("captures", "")),
            Row("seg", "photos_format", "Copy photos as",
                options=(("jpg", "JPG", True), ("original", "Original (HEIC)", True))),
            Row("note", hint="JPG opens anywhere. Videos stay as they are."),
            Row("toggle", "qr_codes", "QR codes", "Open a link shown on the iPhone."),
        ]
    if page == "Input":  # touch speeds and the gestures and keys (Touch and Shortcuts until v0.7, R19)
        shown = shortcut_inputs(info.get("shortcut_inputs"), info.get("inputs_found"))
        mode = info.get("shortcut_keys") or shortcuts.DEFAULT_MODE
        rows = [
            Row("slider", "scroll", "Scroll speed", "Touchpad and mouse wheel.", 0.0, 1.0, 0.05, normal=0.45, offset=0.5),
            Row("slider", "pinch_speed", "Zoom speed", "Touchpad pinch and Ctrl + wheel.", 0.1, 0.9, 0.05, normal=0.5),
            Row("header", label="Gestures"),
            Row("filters", key="shortcut_inputs", options=tuple((i, n, i in shown) for i, n in INPUTS)),
        ]
        for title, picture, key, hows in ACTIONS:
            tiles = tuple((icon, how, *pic) for icon, how, pic, *when in hows
                          if icon in shown and _shown_with(when[0] if when else "", info))
            if not tiles and not key:
                continue  # nothing to show for the inputs picked
            rows.append(Row("action", label=title, value=action_keys(key, mode), icons=picture))
            if tiles:
                rows.append(Row("tiles", key=title, options=tiles))
        rows.append(Row("header", label="More keys", icons=("dev_keyboard",)))
        rows += [Row("key", label=a, value=b) for a, b in more_keys(mode)]
        rows.append(Row("seg", "shortcut_keys", "Shortcut keys",
                        options=(("both", "Ctrl + numbers", True), ("fkeys", "F keys only", True))))
        # Safari on the iPhone goes to tab 1 .. 8 with Cmd + 1 .. 8, the last with Cmd + 9 (phone test 2026-12-14):
        # only "F keys only" lets them through, so say so where people choose (second review)
        keys19 = "Ctrl\u00a0+\u00a01\u00a0to\u00a09"  # (kept on one line)
        rows.append(Row("note", hint=f"F keys always work. Choose F keys only to use {keys19} for Safari's tabs."
                        if mode != "fkeys" else f"Ctrl + numbers go to the iPhone: {keys19} switch Safari's tabs."))
        rows.append(Row("seg", "right_click", "Right-click",
                        options=(("hold", "Touch and hold", True), ("home", "Home", True))))
        rows.append(Row("toggle", "middle_click_lock", "Middle-click locks the iPhone"))
        return rows
    if page == "Sound":
        return [
            Row("toggle", "sound", "Sound on this PC", "The iPhone's sound plays here."),
            Row("toggle", "mute_phone", "Mute iPhone speaker", "While its sound plays on this PC."),
            Row("slider", "pc_volume", "Volume on this PC", "F11 / F12 while the iPhone is muted.", 0.0, 1.0, 1 / 16),
        ]
    if page == "Tray and mini mode":
        return [
            Row("header", label="Mini mode"),
            Row("slider", "mini_size", "Size",
                f"{shortcuts.short_key('mini', info.get('shortcut_keys') or shortcuts.DEFAULT_MODE)} or the ··· menu"
                " turns it on.", 0.25, 0.60, 0.05),
            Row("toggle", "mini_snap", "Snap to a corner"),
            Row("header", label="Tray"),
            Row("toggle", "close_to_tray", "Close button hides it in the tray", "Win + Shift + I shows it again."),
            # only while the close button hides it: the animation belongs to that (owner 2026-12-10: hidden, not
            # greyed out, while it's off)
            *([Row("seg", "tray_effect", "Animation into the tray",
                   options=tuple((k, label, True) for k, label in (("off", "Off"), ("scale", "Scale"), ("genie", "Genie"))))]
              if info.get("close_to_tray", True) else []),
        ]
    if page == "Privacy":  # what leaves the iPhone, then what happens when you step away (v0.7 R15, R19)
        # By moment since v0.7.3 (review 2, N3: a pause group and a lock group named "when hidden" and "when not
        # used" twice each). Mirroring keeps the iPhone awake (v0.6 R12), the reason for all of it: said first
        idle_on = str(info.get("idle_pause", idlepause.DEFAULT)) != "off"
        return [
            Row("toggle", "clipboard", "Share clipboard", "Copy on one, paste on the other: text and pictures."),
            Row("toggle", "notify_text", "Show message text", "In notifications. Off: the app, the sender, the kind."),
            Row("header", label="When you step away"),
            Row("note", hint="Mirroring keeps the iPhone awake. Paused, it can lock itself."),
            Row("toggle", "lock_on_windows_lock", "Lock when Windows locks"),
            Row("seg", "when_hidden", "When hidden in the tray", options=WHEN_HIDDEN),
            Row("note", hint="Lock also pauses."),
            Row("seg", "idle_pause", "When not used",  # v0.7 R14 (idlepause.py)
                options=tuple((k, label, True) for k, label in idlepause.CHOICES)),
            # the lock goes with the pause: hidden (not greyed out) while it's off, like the tray's animation
            *([Row("note", hint="Not in mini mode or while sound plays. A click resumes."),
               Row("toggle", "lock_on_idle", "Lock as it pauses")] if idle_on else []),
            Row("toggle", "lock_on_quit", "Lock when PhonyScreen quits"),
            Row("toggle", "hello", "Ask for Windows Hello", info.get("hello_hint", "") or HELLO_HINT),
        ]
    if page == "Notifications":  # v0.4: iPhone notifications and calls over Bluetooth (notify.py)
        state = info.get("notify_state", "")
        rows = [Row("info", label="iPhone", value=info.get("notify_status", ""))]
        if state in NOTIFY_HINTS:  # what to do, right under the status (2026-12-11 phone test)
            rows.append(Row("note", hint=NOTIFY_HINTS[state]))
            if state in ("not paired", "no bluetooth"):
                rows.append(Row("button", "notify_bluetooth", "Open Bluetooth settings"))
        if info.get("notify_phone_link"):
            rows.append(Row("note", hint="Phone Link runs too. If its notifications are on, each shows twice."))
            rows.append(Row("button", "notify_mobile_devices", "Open Mobile devices", "Turn off Phone Link's there."))
        as_windows = info.get("notify_as") == "windows"
        rows += [Row("toggle", "notify", "iPhone notifications"),
                 Row("toggle", "notify_calls", "Calls", "Answer and decline here."),
                 Row("toggle", "notify_sound", "Sound"),
                 *([] if as_windows else [Row("toggle", "notify_list", "Keep them in Windows' list", "Win+N, without a second pop-up.")]),
                 Row("seg", "notify_front", "While PhonyScreen is in front",
                     options=(("show", "Show", True), ("hide", "Hide", True))),
                 Row("seg", "notify_as", "Show messages as",  # 0.9.0 (owner 2026-12-24: two rows, cards stay the default)
                     options=(("cards", "Cards", True), ("windows", "Windows' notifications", True))),
                 *([] if not as_windows else [Row("note", hint=NOTIFY_WINDOWS_OFF),
                                              Row("button", "notify_windows", "Open Windows' settings")]
                   if info.get("notify_windows_off") else [Row("note", hint="As Windows shows any app's. Calls stay cards.")]),
                 Row("seg", "notify_corner", "Cards for calls" if as_windows else "Cards", options=(("top", "Top right", True), ("bottom", "Bottom right", True))),
                 *([Row("note", hint=CARDS_KEY_HINTS[info["cards_key"]])] if info.get("cards_key") else []),
                 Row("toggle", "notify_clear_phone", "Dismissing here clears it on the iPhone")]
        # (Show message text: on Privacy since v0.7)
        apps = info.get("notify_apps") or ()
        if apps:
            rows.append(Row("header", label="Apps"))
            rows += [Row("toggle", "notify_app:" + aid, name, value="off" if muted else "on") for aid, name, muted in apps]
        return rows
    if page == "Help":  # its own page, apart from Support (owner 2026-12-15); the pages it opens: report.py
        # UX review 2026-12-15 (owner: adopt all): the way someone in trouble goes, the fix first, then whether it's
        # known, then telling us; "issue" pairs with Known issues and says neither "bug" nor "problem"
        return [Row("button", "gestures", "Gestures and keys", "Every gesture and shortcut key."),
                Row("button", "setup_guide", "Setup guide", "Connecting, Wi-Fi and fixes."),
                Row("button", "known_issues", "Known issues", "What we already know about."),
                Row("button", "report", "Report an issue", "Saves a log for GitHub's form. Nothing is sent for you.")]
    if page == "About":  # also the connection's details (Connection until v0.7) and, folded, Developer
        rows = [Row("info", label="Version", value=f"PhonyScreen {info.get('version', '')}"),
                Row("note", hint=f"This is {TEST_BUILD}, not a release.")]
        if info.get("can_install_app"):  # a zip copy (v0.4)
            rows.append(Row("button", "install_app", "Install PhonyScreen", info.get("install_app_status", "")))
        rows.append(Row("button", "check_updates", "Check for updates", info.get("update_status", "")))
        if info.get("update_available"):
            notes = info.get("update_notes") or ()
            if notes:
                rows.append(Row("header", label=f"What's new in {info['update_available']}"))
                rows += [Row("note", hint="· " + n) for n in notes]
            rows.append(Row("button", "install_update", f"Install {info['update_available']}",
                            "Restarts as the new version; goes back if it doesn't start."))
            rows.append(Row("button", "release_notes", "Release notes on GitHub"))
        rows.append(Row("toggle", "auto_update", "Check for updates automatically",
                        "About once a day; never installs on its own."))
        # voluntary, unlocks nothing (support.py; owner 2026-12-14)
        rows.append(Row("button", "support", "Support PhonyScreen", "Optional, through GitHub Sponsors."))
        connection = info.get("connection") or []
        if connection:
            rows.append(Row("header", label="Connection"))
            rows += [Row("info", label=k, value=v) for k, v in connection]
        rows.append(Row("fold", "developer", "Developer"))
        if "developer" in (info.get("open_folds") or ()):
            rows += [Row("button", "notify_test", "Test notification", "A made-up message; nothing reaches the phone.",
                         inside="developer"),
                     Row("button", "notify_test_call", "Test call", "Answer, then Hang Up; nothing reaches the phone.",
                         inside="developer"),
                     Row("toggle", "stats", "Show stats", "Frame rate and delay.", inside="developer"),
                     # on (owner 2026-12-20, after comparing both; pacing.py)
                     Row("toggle", "smooth_picture", "Smooth out the picture", "Evens out motion; shows it slightly later.",
                         inside="developer")]
        rows.append(Row("note", hint="GPL-3.0 · github.com/froglead-master/PhonyScreen"))
        return rows
    return []


@dataclass
class SettingsPanel:
    page: str = "General"
    scroll: float = 0.0
    dragging: Optional[str] = None  # slider key being dragged
    hover: Optional[str] = None
    _hits: dict[str, pygame.Rect] = field(default_factory=dict)
    _sliders: dict[str, tuple[pygame.Rect, Row]] = field(default_factory=dict)
    _content: pygame.Rect = field(default_factory=lambda: pygame.Rect(0, 0, 0, 0))
    _content_h: int = 0
    _tips: dict[str, tuple[pygame.Rect, str]] = field(default_factory=dict)  # Shortcuts: a picture's words
    _settings: dict = field(default_factory=dict)
    placed: list = field(default_factory=list)  # (row, {part: rect}) as last drawn (tests check the layout)
    _shown: tuple = ()  # Shortcuts: the inputs shown now
    open_folds: set = field(default_factory=set)  # folded sections opened (About › Developer)
    # switches in motion (roadmap 10b): their springs, the one pressed now, where each was drawn (window px)
    clock: Callable[[], float] = time.perf_counter
    anim_enabled: Callable[[], bool] = lambda: True
    anims: dict = field(default_factory=dict)  # key: uianim.Toggle
    pressing: Optional[str] = None  # "toggle:KEY" held down (changes on release)
    _press_x: int = 0  # where it was pressed (a sideways drag moves the knob)
    _switches: dict = field(default_factory=dict)  # key: (track's window rect, on, visible part, ui)
    glides: dict = field(default_factory=dict)  # a choice row's key: segmented.Glide (its thumb in motion)
    _bars: dict = field(default_factory=dict)  # a choice row's key: (track's window rect, words, on, keys, ui, area)
    pending: dict = field(default_factory=dict)  # a choice row's key: the option shown, not applied yet (Phone size)
    pressed_key: Optional[str] = None  # a page, button, chip or fold held down: drawn dimmed, acts on release
    pressed_off: bool = False  # ... and the pointer or finger has moved off it (no dim; letting go there: nothing)
    tip_rect: Optional[pygame.Rect] = None  # where a picture's words were drawn (window px; a hover fade covers it)
    # folded sections as last drawn (window px), for their open / close motion (roadmap 10b): key: (the section's
    # top, its height (0 folded), the arrow's centre, its size and line width); the content's end and column
    folds: dict = field(default_factory=dict)
    content_end: int = 0  # the last row's bottom
    column: tuple = (0, 0)  # the rows' column: (left, width)
    overflows: bool = False  # the page is taller than the panel (it scrolls)
    icon_at: dict = field(default_factory=dict)  # a button's animated icon (steam.py): key: (centre, size, colour)
    _info: dict = field(default_factory=dict)  # a value row as last drawn: label: [its value, its rect in the page]

    # -- drawing -------------------------------------------------------------------------------
    def draw(self, surf: pygame.Surface, rect: pygame.Rect, ui: float, settings: dict, info: dict[str, Any]) -> None:
        def p(v: float) -> int:
            return max(1, round(v * ui))

        self._hits, self._sliders, self._tips, self._switches, self._bars = {}, {}, {}, {}, {}
        self._arrow_at: dict = {}
        self._info = {}
        self.icon_at = {}  # a button's animated icon: key: (centre (window px), size, colour)
        self._tiles: dict[str, tuple[pygame.Rect, tuple]] = {}  # tile: (its window rect, (action, input, frame, motion))
        self._settings = settings
        radius = p(22)
        surf.blit(style.round_rect(rect.w, rect.h, radius, style.PANEL), rect.topleft)
        nav = pygame.Rect(rect.x, rect.y, p(NAV_W), rect.h)
        nav_bg = pygame.Surface(nav.size, pygame.SRCALPHA)
        nav_bg.blit(style.round_rect(rect.w, rect.h, radius, style.NAV_BG), (0, 0))
        surf.blit(nav_bg, nav.topleft)
        pygame.draw.line(surf, style.NAV_LINE, (nav.right, rect.y + p(10)), (nav.right, rect.bottom - p(10)))
        surf.blit(style.round_rect(rect.w, rect.h, radius, style.PANEL_EDGE, 1), rect.topleft)
        fs, small = max(12, round(13 * ui)), max(11, round(11.5 * ui))
        title = style.text("Settings", max(14, round(16 * ui)), style.TEXT, "semibold")
        surf.blit(title, (nav.x + p(16), rect.y + p(18)))
        y = rect.y + p(18) + title.get_height() + p(12)
        for name in PAGES:
            r = pygame.Rect(nav.x + p(8), y, nav.w - p(16), p(32))
            sel = name == self.page
            if sel or self.hover == "page:" + name:
                surf.blit(style.round_rect(r.w, r.h, p(8), style.PILL_ACTIVE if sel else style.PILL_HOVER), r.topleft)
            # the selected page's name semibold (HIG check d: white on blue is 3.65:1 at 13 px; 3:1 is enough bold)
            img = style.text(name, fs, style.active_on() if sel else style.TEXT_SOFT, "semibold" if sel else "regular")
            surf.blit(img, (r.x + p(10), r.centery - img.get_height() // 2))
            self._dim(surf, r, p(8), "page:" + name)
            self._hits["page:" + name] = r
            y += p(34)
        # connection status under the categories
        status = info.get("status_short", "")
        if status:
            lines = style.wrap(status, small, nav.w - p(34))
            ly = rect.bottom - p(16) - len(lines) * (small + p(4))
            dot = style.GREEN if info.get("connected") else style.WARN
            style.blit_center(surf, style.circle(p(7), dot), (nav.x + p(19), ly + small // 2 + p(2)))
            for line in lines:
                surf.blit(style.text(line, small, style.MUTED), (nav.x + p(28), ly))
                ly += small + p(4)

        content = pygame.Rect(nav.right + p(1), rect.y + p(2), rect.right - nav.right - p(3), rect.h - p(4))
        self._content = content
        canvas = pygame.Surface(content.size, pygame.SRCALPHA)
        cx, cw = p(20), content.w - p(40)
        if self.page != "Input":  # the gesture tiles' pictures, drawn ahead on a worker (~0.1 s on this thread)
            tileanim.warm(tileanim.glyph_size(tile_layout(ui, cw)[1]))
        warm_switch(ui)  # a pressed knob's shapes (the first press drew them on this thread: ~5 ms)
        head = style.text(self.page, max(16, round(19 * ui)), style.TEXT, "semibold")
        self.page = OLD_PAGES.get(self.page, self.page)
        rows = page_rows(self.page, {**info, "shortcut_inputs": settings.get("shortcut_inputs"),
                                     "open_folds": self.open_folds})
        self._shown = shortcut_inputs(settings.get("shortcut_inputs"), info.get("inputs_found"))
        # lay out once to know the height, then clamp the scroll
        total = (p(20) + head.get_height() + p(14) + sum(self._row_h(r, ui, cw) for r in rows) + p(16)
                 + sum(space_before(a, b, ui) for a, b in zip([None, *rows], rows)))
        self._content_h = total
        self.scroll = max(0.0, min(self.scroll, max(0, total - content.h)))
        oy = -int(self.scroll)
        canvas.blit(head, (cx, oy + p(20)))
        y = oy + p(20) + head.get_height() + p(14)
        self.placed = []  # (row, {part: its rect in ``surf``}) as drawn: what tests check the layout with
        self.folds = {}
        for prev, row in zip([None, *rows], rows):
            y += space_before(prev, row, ui)
            h = self._row_h(row, ui, cw)
            self.placed.append((row, {}))
            self._draw_row(canvas, content, row, cx, y, cw, h, ui, settings, info)
            y += h
            if row.kind == "fold":
                self.folds[row.key] = [content.y + y, 0, *self._arrow_at.get(row.key, ((0, 0), 1, 1))]
            elif row.inside in self.folds:
                self.folds[row.inside][1] = content.y + y - self.folds[row.inside][0]
        self.content_end, self.overflows = content.y + y, total > content.h
        self.column = (content.x + cx, cw)
        surf.blit(canvas, content.topleft)
        tip = self._tips.get(self.hover or "")
        self.tip_rect = None
        if tip is not None:  # a picture's words, under it (over it near the bottom)
            r, text = tip
            img = style.toast(text, small, style.ON_DARK, (24, 24, 27, 245))
            tx = max(content.x + p(4), min(r.centerx - img.get_width() // 2, content.right - p(4) - img.get_width()))
            ty = r.bottom + p(6)
            if ty + img.get_height() > content.bottom - p(4):
                ty = r.y - img.get_height() - p(6)
            surf.blit(img, (tx, ty))
            self.tip_rect = img.get_rect(topleft=(tx, ty))
        if total > content.h:  # scroll indicator
            bar_h = max(p(24), content.h * content.h // total)
            by = content.y + int((content.h - bar_h) * self.scroll / max(1, total - content.h))
            surf.blit(style.round_rect(p(4), bar_h, p(2), style.SCROLLBAR), (content.right - p(7), by))

    @staticmethod
    def _draw_info(s: pygame.Surface, label: str, value: str, x: int, y: int, w: int, ui: float) -> None:
        """A value row: its label at the left, its value at the right, a line under them."""
        h, fs = max(1, round(28 * ui)), max(11, round(12.5 * ui))
        a = style.text(label, fs, style.MUTED)
        room = w - a.get_width() - max(1, round(16 * ui))  # a long value ends in "…", never over the label
        while value and style.font(fs).size(value)[0] > room:
            value = value[:-2].rstrip() + "…" if len(value) > 2 else ""
        b = style.text(value, fs, style.TEXT)
        s.blit(a, (x, y + (h - a.get_height()) // 2))
        s.blit(b, (x + w - b.get_width(), y + (h - b.get_height()) // 2))
        pygame.draw.line(s, style.ROW_LINE, (x, y + h - 1), (x + w, y + h - 1))

    def live_rows(self, info: dict[str, Any]) -> tuple[str, ...]:
        """The connection's rows this page shows (only About does): when these change the whole panel is drawn again,
        a new value alone is ``draw_values``'."""
        return tuple(label for label, _value in info.get("connection") or ()) if self.page == "About" else ()

    def draw_values(self, cache: pygame.Surface, rect: pygame.Rect, ui: float, info: dict[str, Any]) -> int:
        """The connection's values that changed since the panel was drawn, drawn into ``cache`` (the picture of the
        panel, ``rect`` in the window) over their old rows: exactly what drawing the whole panel would give (2026-12-19:
        the frame rate changes ~12 times a second, and each time the whole panel was drawn, ~25 ms in which the next
        frame from the phone was lost; a row takes ~0.5 ms). Returns how many rows."""
        shown, n = self.live_rows(info), 0
        for label, value in info.get("connection") or ():
            got = self._info.get(label) if label in shown else None
            if got is None or got[0] == value:
                continue
            got[0], r = value, got[1]
            row = pygame.Surface(r.size, pygame.SRCALPHA)
            row.fill(style.PANEL)
            self._draw_info(row, label, value, 0, 0, r.w, ui)
            page = self._content.move(-rect.x, -rect.y)  # (a row scrolled half out of it is cut there)
            cache.subsurface(page.clip(cache.get_rect())).blit(row, r.topleft)
            n += 1
        return n

    def _tiles_h(self, row: Row, ui: float, cw: int) -> int:
        tw, th, gap, per = tile_layout(ui, cw)
        lines = -(-len(row.options) // per)
        return lines * th + (lines - 1) * gap + max(1, round(10 * ui))

    @staticmethod
    def _key_lines(row: Row, ui: float, cw: int) -> list[str]:
        """A More keys row's words in the room its caps leave (CAPS_GAP between): one line, or wrapped."""
        room = cw - key_caps_surface(row.label, ui).get_width() - max(1, round(CAPS_GAP * ui))
        return style.wrap(row.value, max(11, round(12.5 * ui)), max(1, room)) or [""]

    @staticmethod
    def _action_caps_below(row: Row, ui: float, cw: int) -> bool:
        """Whether an action's keys go on a line under its name (name and caps with CAPS_GAP don't fit beside)."""
        if not row.value:
            return False
        name_w = style.font(text_px(ui), "semibold").size(row.label)[0]
        return (max(1, round(34 * ui)) + name_w + max(1, round(CAPS_GAP * ui))
                + key_caps_surface(row.value, ui).get_width() > cw)

    def _row_h(self, row: Row, ui: float, cw: int) -> int:
        def p(v: float) -> int:
            return max(1, round(v * ui))

        small = max(11, round(11.5 * ui))
        fs = text_px(ui)
        hint_lines = len(style.wrap(row.hint, small, cw - (switch_room(ui) if row.kind == "toggle" else 0))) if row.hint else 0
        hint_h = hint_lines * (small + p(5))
        extra = 0
        if row.kind == "toggle":  # a label too long for the room beside the switch wraps
            extra = (len(style.wrap(row.label, fs, cw - switch_room(ui))) - 1) * (fs + p(6))
        return {
            "slider": p(48) + hint_h + (p(8) if hint_h else 0) + (small + p(6) if row.normal is not None else 0),
            "toggle": p(34) + extra + hint_h + p(8),
            "seg": p(26) + segmented.bar_height(ui) + p(6),
            "note": hint_h + p(12),
            "header": p(38) if row.icons else p(34),
            "fold": p(38),
            "filters": p(40),
            "tiles": self._tiles_h(row, ui, cw),
            "action": p(46) + (self._action_caps_below(row, ui, cw) and p(28)),
            "how": max(p(32), len(style.wrap(row.label, small, cw - p(58))) * (small + p(5)) + p(8)),
            "key": max(p(32), len(self._key_lines(row, ui, cw)) * (max(11, round(12.5 * ui)) + p(5)) + p(12)),
            "info": p(28),
            "button": p(44) + hint_h,
        }.get(row.kind, p(30))

    def _draw_row(self, s: pygame.Surface, content: pygame.Rect, row: Row, x: int, y: int, w: int, h: int, ui: float,
                  settings: dict, info: dict[str, Any]) -> None:
        def p(v: float) -> int:
            return max(1, round(v * ui))

        fs, small = text_px(ui), max(11, round(11.5 * ui))

        def hit(key: str, r: pygame.Rect) -> None:  # canvas rect -> window rect, if visible
            wr = r.move(content.x, content.y)
            if wr.clip(content).h > 0:
                self._hits[key] = wr.clip(content)

        def mark(part: str, r: pygame.Rect) -> None:  # what was drawn where (``placed``), in ``surf``
            if self.placed:
                self.placed[-1][1][part] = r.move(content.x, content.y)

        def hint_at(top: int, width: int) -> None:
            for line in style.wrap(row.hint, small, width):
                s.blit(style.text(line, small, style.MUTED), (x, top))
                top += small + p(5)

        if row.kind == "slider":
            v = float(settings.get(row.key, row.lo))
            label = style.text(row.label, fs, style.TEXT)
            s.blit(label, (x, y + p(4)))
            shown = speed_text(row, v) if row.normal is not None else f"{round(v * 100)}%"
            pct = style.text(shown, fs, style.MUTED)
            s.blit(pct, (x + w - pct.get_width(), y + p(4)))
            ty = y + p(4) + label.get_height() + p(10)
            frac = slider_frac(row, v)
            track = pygame.Rect(x, ty, w, p(4))
            s.blit(style.round_rect(track.w, track.h, track.h / 2, style.TRACK), track.topleft)
            fw = max(track.h, int(track.w * frac))
            s.blit(style.round_rect(fw, track.h, track.h / 2, style.ACCENT), track.topleft)
            if row.normal is not None:  # a tick at normal speed, "Slower" / "Faster" at the ends
                nx = track.x + int(track.w * slider_frac(row, row.normal))
                s.blit(style.round_rect(p(2), p(12), p(1), style.MUTED), (nx - p(1), track.centery - p(6)))
                lo_img, hi_img = style.text("Slower", small, style.MUTED), style.text("Faster", small, style.MUTED)
                s.blit(lo_img, (x, ty + p(14)))
                s.blit(hi_img, (x + w - hi_img.get_width(), ty + p(14)))
                ty += small + p(6)  # the hint goes under them
            kd = p(18)
            kx = track.x + int(track.w * frac)
            style.blit_center(s, style.circle(kd + p(2), (0, 0, 0, 80)), (kx, track.centery + p(1)))
            style.blit_center(s, style.circle(kd, style.ON_ACCENT), (kx, track.centery))
            grab = pygame.Rect(track.x - kd // 2, track.y - p(12), track.w + kd, track.h + p(24))
            hit("slider:" + row.key, grab)
            if grab.move(content.x, content.y).clip(content).h > 0:
                self._sliders[row.key] = (track.move(content.x, content.y), row)
            if row.hint:
                hint_at(ty + p(14), w)
        elif row.kind == "toggle":
            on = row.value == "on" if row.value else bool(settings.get(row.key))  # an app's switch carries its own
            ly = y + p(6)
            words = pygame.Rect(x, ly, 0, 0)
            for line in style.wrap(row.label, fs, w - switch_room(ui)):  # never under the switch
                label = style.text(line, fs, style.TEXT)
                s.blit(label, (x, ly))
                words.union_ip(label.get_rect(topleft=(x, ly)))
                ly += fs + p(6)
            ly -= fs + p(6)
            t = switch_rect(x, y, w, ui)
            draw_switch(s, t, ui, on)  # (one in motion is drawn over this by ``draw_live``)
            mark("label", words)
            mark("switch", t)
            wt = t.move(content.x, content.y)
            self._switches[row.key] = (wt, on, wt.inflate(p(8), p(6)).clip(content), ui)
            anim = self.anims.get(row.key)
            if anim is not None:
                anim.follow(on, self.clock())  # the state drawn: the knob goes there (after a release, or a
                # change that waited, like Windows Hello's)
            hit("toggle:" + row.key, pygame.Rect(x, y, w, p(34)))
            if row.hint:
                hint_at(ly + label.get_height() + p(4), w - switch_room(ui))
        elif row.kind == "seg":  # the iPhone's segmented control, sized for a pointer (segmented.py)
            lab = style.text(row.label, fs, style.TEXT)
            s.blit(lab, (x, y + p(2)))
            mark("label", lab.get_rect(topleft=(x, y + p(2))))
            bar = pygame.Rect(x, y + p(26), w, segmented.bar_height(ui))
            cur = str(self.pending.get(row.key, settings.get(row.key, "")))  # (a choice shown before it applies)
            keys = [k for k, _l, _e in row.options]
            texts = [label for _k, label, _e in row.options]
            on = [e for _k, _l, e in row.options]
            rects = segmented.segment_rects(bar, texts, ui)
            sel = keys.index(cur) if cur in keys else None
            hov = next((i for i, k in enumerate(keys) if self.hover == f"seg:{row.key}:{k}"), None)
            hits = segmented.draw(s, bar, texts, ui, rects[sel] if sel is not None else None, on, hov)
            mark("bar", bar)
            wb = bar.move(content.x, content.y)
            self._bars[row.key] = (wb, texts, on, keys, ui, wb.inflate(p(6), p(6)).clip(content))
            glide = self.glides.get(row.key)
            if glide is not None and sel is not None and not glide.dragging:
                glide.to(*segmented.fractions(bar, rects[sel]), self.clock())  # the choice drawn: the thumb goes there
            for k, r, e in zip(keys, hits, on):
                if e:
                    hit(f"seg:{row.key}:{k}", r)
        elif row.kind == "note":
            hint_at(y + p(2), w)
        elif row.kind == "header":
            img = style.text(row.label.upper(), max(10, round(11 * ui)), style.MUTED, "semibold")
            if row.icons:  # Shortcuts: the way of input it is about
                ic = style.icon(row.icons[0], p(18), style.MUTED)
                s.blit(ic, (x, y + p(26) - ic.get_height() // 2))
                s.blit(img, (x + p(24), y + p(26) - img.get_height() // 2))
            else:
                s.blit(img, (x, y + p(14)))
        elif row.kind == "fold":  # a section that opens on a click (About › Developer)
            opened = row.key in self.open_folds
            color = style.TEXT_SOFT if self.hover == "fold:" + row.key else style.MUTED
            img = style.text(row.label.upper(), max(10, round(11 * ui)), color, "semibold")
            cy = y + p(22)
            s.blit(img, (x, cy - img.get_height() // 2))
            ax, a = x + img.get_width() + p(10), p(3.5)  # an arrow: > folded, v open
            draw_fold_arrow(s, (ax, cy), a, max(1, round(1.5 * ui)), 1.0 if opened else 0.0, color)
            self._arrow_at[row.key] = ((ax + content.x, cy + content.y), a, max(1, round(1.5 * ui)))
            hit("fold:" + row.key, pygame.Rect(x, y + p(6), w, p(32)))
        elif row.kind == "filters":  # Shortcuts: which inputs to show; a click turns one on / off
            n, gap, ch_ = len(row.options), p(6), p(28)
            rad = p(8)  # the nav's selected page has the same corners (owner 2026-12-14: capsules didn't match)
            texts = [style.text(name, max(10, round(10.5 * ui)), style.TEXT if on else style.MUTED)
                     for _icon, name, on in row.options]
            # each as wide as its words (owner 2026-12-14: "Touchscreen" touched its edge in an equal share),
            # the room left shared out evenly; narrower than that only if they can't all fit
            need = [p(14) + p(3) + t.get_width() + 2 * p(10) for t in texts]
            room = w - (n - 1) * gap
            extra = (room - sum(need)) / n
            widths = [max(1, round(nd + extra)) if extra >= 0 else max(1, room * nd // sum(need)) for nd in need]
            cx_ = x
            for k, (icon, name, on) in enumerate(row.options):
                t = texts[k]
                r = pygame.Rect(cx_, y + p(4), widths[k], ch_)
                cx_ += widths[k] + gap
                hk = f"filter:{icon}"
                if on:
                    s.blit(style.round_rect(r.w, r.h, rad, style.BUTTON), r.topleft)
                elif self.hover == hk:
                    s.blit(style.round_rect(r.w, r.h, rad, style.PILL_HOVER), r.topleft)
                s.blit(style.round_rect(r.w, r.h, rad, style.ACCENT if on else style.TRACK, p(1)), r.topleft)
                ic = style.icon(icon, p(14), style.ACCENT if on else style.MUTED)
                left = r.centerx - (ic.get_width() + p(3) + t.get_width()) // 2
                s.blit(ic, (left, r.centery - ic.get_height() // 2))
                s.blit(t, (left + ic.get_width() + p(3), r.centery - t.get_height() // 2))
                self._dim(s, r, rad, hk)
                hit(hk, r)
        elif row.kind == "action":  # Shortcuts: what it does, with its picture and its key
            top = y + p(10)
            pygame.draw.line(s, style.ROW_LINE, (x, y + p(2)), (x + w, y + p(2)))
            gs = p(28)
            frame, motion = row.icons
            s.blit(style.icon(frame, gs, style.MUTED), (x - p(1), top))
            s.blit(style.icon(motion, gs, style.ACCENT), (x - p(1), top))
            a = style.text(row.label, fs, style.TEXT, "semibold")
            s.blit(a, (x + p(34), top + (gs - a.get_height()) // 2))
            mark("label", a.get_rect(topleft=(x + p(34), top + (gs - a.get_height()) // 2)))
            if row.value:
                caps = key_caps_surface(row.value, ui)
                if self._action_caps_below(row, ui, w):  # no room beside the name: on a line under it
                    at = (x + p(34), top + gs + p(4))
                else:
                    at = (x + w - caps.get_width(), top + (gs - caps.get_height()) // 2)
                s.blit(caps, at)
                mark("caps", caps.get_rect(topleft=at))
        elif row.kind == "tiles":  # Shortcuts: a picture per input, side by side; its words show on hover
            tw, th, gap, per = tile_layout(ui, w)
            names = dict(INPUTS)
            for i, (icon, how, frame, motion) in enumerate(row.options):
                r = pygame.Rect(x + (i % per) * (tw + gap), y + (i // per) * (th + gap), tw, th)
                hk = f"tile:{row.key}:{i}"
                s.blit(style.round_rect(r.w, r.h, p(12), style.PILL_HOVER if self.hover == hk else style.BUTTON), r.topleft)
                # its picture (tileanim.py: the phone alone, or beside the mouse / touchpad); hovered, it plays
                style.blit_center(s, tileanim.still(row.key, frame, motion, tileanim.glyph_size(th)), r.center)
                badge = style.icon(icon, p(16), style.MUTED)  # which input, in the corner
                s.blit(badge, (r.right - badge.get_width() - p(6), r.bottom - badge.get_height() - p(6)))
                hit(hk, r)
                self._tiles[hk] = (r.move(content.x, content.y), (row.key, icon, frame, motion))
                if hk in self._hits:
                    self._tips[hk] = (self._hits[hk], f"{names.get(icon, '')}: {how}")
        elif row.kind == "key":  # Shortcuts: the keys as keycaps, the words right-aligned in the room left
            rh = h
            caps = key_caps_surface(row.label, ui)
            s.blit(caps, (x, y + (rh - caps.get_height()) // 2))
            mark("caps", caps.get_rect(topleft=(x, y + (rh - caps.get_height()) // 2)))
            kfs = max(11, round(12.5 * ui))
            lines = self._key_lines(row, ui, w)
            line_h = kfs + p(5)
            ly = y + (rh - (len(lines) * line_h - p(5))) // 2 - p(1)
            area = None
            for line in lines:
                b = style.text(line, kfs, style.MUTED)
                r = b.get_rect(topleft=(x + w - b.get_width(), ly))
                s.blit(b, r.topleft)
                area = r if area is None else area.union(r)
                ly += line_h
            if area is not None:
                mark("label", area)
            pygame.draw.line(s, style.ROW_LINE, (x, y + rh - 1), (x + w, y + rh - 1))
        elif row.kind == "info":
            self._info[row.label] = [row.value, pygame.Rect(x, y, w, p(28))]
            self._draw_info(s, row.label, row.value, x, y, w, ui)
        elif row.kind == "button":
            r = pygame.Rect(x, y + p(4), w, p(34))
            hov = self.hover == "button:" + row.key
            primary = row.key == "install_update"
            bg = (style.BLUE_HOVER if hov else style.BLUE) if primary else (style.PILL_HOVER if hov else style.BUTTON)
            s.blit(style.round_rect(r.w, r.h, p(9), bg), r.topleft)
            glyph = BUTTON_ICONS.get(row.key)
            if glyph:
                style.blit_center(s, style.icon(glyph, p(16), style.TEXT), (r.x + p(18), r.centery))
                if glyph == "coffee":  # its steam on hover (steam.py): where it is, when all of it shows
                    centre = (r.x + p(18) + content.x, r.centery + content.y)
                    box = pygame.Rect(0, 0, p(16) + 2, p(16) + 2)
                    box.center = centre
                    if content.contains(box):
                        self.icon_at[row.key] = (centre, p(16), style.TEXT)
                    steam.warm(p(16), style.TEXT)
            img = style.text(row.label, fs, style.ON_ACCENT if primary else style.TEXT, "semibold" if primary else "regular")
            s.blit(img, (r.x + (p(34) if glyph else p(14)), r.centery - img.get_height() // 2))
            if row.key in OPENS_BROWSER:
                style.blit_center(s, style.icon("external", p(13), style.MUTED), (r.right - p(18), r.centery))
            self._dim(s, r, p(9), "button:" + row.key)
            hit("button:" + row.key, r)
            if row.hint:
                hint_at(r.bottom + p(4), w)

    # -- input ---------------------------------------------------------------------------------
    def _dim(self, s: pygame.Surface, r: pygame.Rect, radius: int, key: str) -> None:
        """A page, button or chip held down: a slight dim over it (roadmap 10b; no glass, the owner's lesson)."""
        if key == self.pressed_shown:
            s.blit(style.round_rect(r.w, r.h, radius, style.PRESS_DIM), r.topleft)

    def release_any(self) -> bool:
        """Nothing is held down any more (without acting). True if something was (redraw)."""
        was, self.pressed_key = self.pressed_key, None
        return was is not None

    def release_button(self, pos: tuple[int, int]) -> Optional[list[tuple]]:
        """Let go of a page, button, chip or fold: over it, it acts (its actions); dragged off it, nothing ([]).
        None if none was held."""
        key, self.pressed_key = self.pressed_key, None
        if key is None:
            return None
        return self._act(key) if self.hit(pos) == key else []

    @property
    def pressed_shown(self) -> Optional[str]:
        """The held item drawn dimmed: not while the pointer or finger is off it (it fades out; back on, back in)."""
        return None if self.pressed_off else self.pressed_key

    def hovered_tile(self) -> Optional[tuple[pygame.Rect, pygame.Rect, tuple]]:
        """The gesture tile under the pointer: (its window rect, the part of it shown, (action, input, frame,
        motion)), for tileanim.Player."""
        got = self._tiles.get(self.hover or "")
        if got is None or (self.hover or "") not in self._hits:
            return None
        return got[0], self._hits[self.hover or ""], got[1]

    def hit(self, pos: tuple[int, int]) -> Optional[str]:
        for key, r in self._hits.items():
            if r.collidepoint(pos):
                return key
        return None

    def _slider_value(self, key: str, x: int) -> Optional[float]:
        entry = self._sliders.get(key)
        if entry is None:
            return None
        track, row = entry
        return slider_value(row, (x - track.x) / max(1, track.w))

    def press(self, pos: tuple[int, int]) -> list[tuple]:
        key = self.hit(pos)
        if key is None:
            return []
        kind, _, name = key.partition(":")
        if kind in ("page", "button", "filter", "fold"):  # (owner 2026-12-18: they act on release, like macOS and
            self.pressed_key, self.pressed_off = key, False  # iOS: dimmed while held, nothing if dragged off)
            return []
        if kind == "toggle":  # it changes on release (as the iPhone's); pressed, its knob stretches
            self.pressing, self._press_x = key, pos[0]
            got = self._switches.get(name)
            if got is not None:
                now = self.clock()
                anim = self.anims.get(name) or uianim.Toggle(got[1], self.anim_enabled)
                self.anims[name] = anim
                anim.press(now, on_knob=got[0].inflate(max(8, got[0].h // 2), max(8, got[0].h // 2)).collidepoint(pos))
            return []
        if kind == "seg":  # it changes on release over the row's track (dragged off it: nothing); pressed, its words dim
            row_key, _, option = name.partition(":")
            self.pressing, self._press_x = key, pos[0]
            got = self._bars.get(row_key)
            if got is not None:
                bar, texts, _on, keys, ui, _area = got
                glide = self.glides.get(row_key)
                if glide is None:
                    cur = str(self._settings.get(row_key, ""))
                    r = segmented.segment_rects(bar, texts, ui)[keys.index(cur) if cur in keys else keys.index(option)]
                    glide = self.glides[row_key] = segmented.Glide(*segmented.fractions(bar, r), self.anim_enabled)
                glide.pressed = keys.index(option)
            return []
        if kind == "slider":
            self.dragging = name
            v = self._slider_value(name, pos[0])
            return [("set", name, v)] if v is not None else []
        return []

    def _act(self, key: str) -> list[tuple]:
        """What a page, button, chip or fold does (on release over it)."""
        kind, _, name = key.partition(":")
        if kind == "page":
            self.page, self.scroll = name, 0.0
            return []
        if kind == "fold":
            self.open_folds ^= {name}
            return []
        if kind == "button":
            return [("button", name)]
        if kind == "filter":  # one input on / off (from then on the pick, not what was found); one stays on
            shown = list(self._shown)
            if name in shown:
                if len(shown) == 1:
                    return []
                shown.remove(name)
            else:
                shown.append(name)
            return [("set", "shortcut_inputs", [i for i, _ in INPUTS if i in shown])]
        return []

    def _segment_at(self, row_key: str, pos: tuple[int, int]) -> Optional[int]:
        """The segment of a choice row under ``pos`` that can be picked (on its track, a little slop above and
        below), else None."""
        got = self._bars.get(row_key)
        if got is None:
            return None
        bar, texts, on, _keys, ui, _area = got
        _on_track, k = segmented.under(bar, texts, ui, pos)
        return k if k is not None and on[k] else None

    def show_choice(self, row_key: str, option: str) -> None:
        """Show ``option`` as chosen before it's applied: the thumb glides there now (Phone size waits for it, so the
        resize morph's picture has the new choice: owner 2026-12-18)."""
        self.pending[row_key] = option
        glide, got = self.glides.get(row_key), self._bars.get(row_key)
        if glide is not None and got is not None and option in got[3]:
            bar, texts, _on, keys, ui, _area = got
            glide.to(*segmented.fractions(bar, segmented.segment_rects(bar, texts, ui)[keys.index(option)]),
                     self.clock())

    def choice_moving(self, row_key: str, now: float) -> bool:
        glide = self.glides.get(row_key)
        return glide is not None and glide.moving(now)

    def _current(self, row_key: str) -> Optional[int]:
        got = self._bars.get(row_key)
        cur = str(self._settings.get(row_key, ""))
        return got[3].index(cur) if got is not None and cur in got[3] else None

    def track_press(self, pos: tuple[int, int]) -> None:
        """The held pointer or finger moved: a knob dragged sideways goes to that side (as on the iPhone); on a
        choice row, the segment under it is the pressed one (dragged off the track: none); a held page, button,
        chip or fold loses its dim off it."""
        if self.pressed_key is not None:
            self.pressed_off = self.hit(pos) != self.pressed_key
        if self.pressing is None:
            return
        if self.pressing.startswith("seg:"):
            row_key = self.pressing[4:].partition(":")[0]
            glide, got = self.glides.get(row_key), self._bars.get(row_key)
            if glide is not None and got is not None:  # the thumb follows the pointer or finger (nothing chosen yet)
                bar, texts, on, _keys, ui, _area = got
                glide.drag(bar, texts, ui, pos, self._press_x, on, self._current(row_key), self.clock())
            return
        name = self.pressing.partition(":")[2]
        anim, got = self.anims.get(name), self._switches.get(name)
        if anim is not None and got is not None:
            t = got[0]
            anim.drag((pos[0] - t.x) / max(1, t.w), abs(pos[0] - self._press_x) >= max(3, t.h // 7), self.clock())

    def release_press(self, pos: tuple[int, int]) -> list[tuple]:
        """Let go: the switch flips, wherever the pointer or finger is now (iOS 27 does: measured 2026-12-18);
        after a sideways drag it takes the side it was dragged to (no change if that's where it was)."""
        key, self.pressing = self.pressing, None
        if key is None:
            return []
        kind, _, name = key.partition(":")
        if kind == "seg":  # chosen only now: the segment under the thumb after a drag, under the pointer after a click
            row_key = name.partition(":")[0]
            glide, got = self.glides.get(row_key), self._bars.get(row_key)
            clicked = self._segment_at(row_key, pos)
            k = glide.release(clicked) if glide is not None else clicked
            if k is None or got is None or k == self._current(row_key):
                return []
            return [("set", row_key, got[3][k])]
        anim, got = self.anims.get(name), self._switches.get(name)
        side = anim.release(self.clock()) if anim is not None else None
        if side is not None and got is not None and side == got[1]:
            if anim is not None:
                anim.follow(got[1], self.clock())  # (dragged back to where it was: it settles there)
            return []
        return [(kind, name)]

    def animating(self, now: float) -> bool:
        """A switch or a choice's thumb is still moving: keep drawing it."""
        return any(a.moving(now) for a in self.anims.values()) or any(g.moving(now) for g in self.glides.values())

    def draw_live(self, surf: pygame.Surface, now: float, force: bool = True) -> list[pygame.Rect]:
        """Draw the switches in motion (and, with ``force``, a held one at rest) over the cached panel; their
        screen rects. One that came to rest is drawn a last time at rest and forgotten, unless still held."""
        held = self.pressing.partition(":")[2] if self.pressing else None
        rects = []
        for key, anim in list(self.anims.items()):
            got = self._switches.get(key)
            moving = anim.moving(now)
            if got is None or not (moving or force or key != held):  # (not on this page / held still)
                if got is None and not moving and key != held:
                    del self.anims[key]
                continue
            t, on, area, ui = got
            if area.w > 0 and area.h > 0:
                surf.set_clip(area)
                surf.fill(style.PANEL, area)
                draw_switch(surf, t, ui, on, anim, now)
                surf.set_clip(None)
                rects.append(area)
            if not moving and key != held:
                del self.anims[key]
        held_row = self.pressing[4:].partition(":")[0] if self.pressing and self.pressing.startswith("seg:") else None
        for key, glide in list(self.glides.items()):
            got = self._bars.get(key)
            moving = glide.moving(now)
            if got is None or not (moving or force or key != held_row):
                if got is None and not moving and key != held_row:
                    del self.glides[key]
                continue
            bar, texts, on, keys, ui, area = got
            if area.w > 0 and area.h > 0:
                surf.set_clip(area)
                surf.fill(style.PANEL, area)
                hov = next((i for i, k in enumerate(keys) if self.hover == f"seg:{key}:{k}"), None)
                segmented.draw(surf, bar, texts, ui, glide.thumb(bar, now), on, hov, glide.pressed)
                surf.set_clip(None)
                rects.append(area)
            if not moving and key != held_row:
                del self.glides[key]
        return rects

    def motion(self, pos: tuple[int, int], held: bool) -> list[tuple]:
        self.hover = self.hit(pos)
        if self.pressed_key is not None:
            self.pressed_off = self.hover != self.pressed_key
        if self.pressing is not None:
            self.track_press(pos)
        if self.dragging and held:
            v = self._slider_value(self.dragging, pos[0])
            return [("set", self.dragging, v)] if v is not None else []
        if not held:
            self.dragging = None
        return []

    def release(self) -> bool:
        """True if a slider drag ended (save the settings now)."""
        was, self.dragging = self.dragging, None
        return was is not None

    def wheel(self, dy: float, ui: float) -> None:
        self.scroll = max(0.0, min(self.scroll - dy * 40 * ui, max(0, self._content_h - self._content.h)))
