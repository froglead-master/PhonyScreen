"""The window around the phone: the bar above it, the "⋯" menu and where the settings panel goes.

The bar (roadmap 10g, owner 2026-12-22: "A", after Apple's Simulator toolbar): one dark capsule above the phone, in both
orientations, never wider than the phone.
- Left to right: the title (the iPhone's model with Wi-Fi or USB under it), the phone's buttons and "⋯", a divider,
  minimize and close. What fits depends on the phone's width (``ROWS``); the rest is in "⋯" (``missing``).
- The passcode keypad takes App Switcher's place while the phone is locked (Rotate's in mini mode): nothing moves.
- Volume has its place but no button yet (10e): empty bar for now.
- The title and the empty parts move the window; a button pressed and moved (``DRAG``) does too, and doesn't act.
- The settings panel (panel.py) opens to the right of the phone; the phone stays usable.
- Mini mode (v0.2, owner's pick "small, fully usable", 2026-12-09): a small phone, always on top, with a slim bar: the
  connection's sign, Home, Rotate, [Volume], back to full size, close. No settings panel and no "⋯" menu while mini.
- Phone sizes are worked out from the room the window had with the 32 px bar of 0.8.3 (``sizing_room``), so the taller
  bar changes none of them; where the window then misses the monitor by a few px, the gap and then the bar give them
  (``squeeze``; owner 2026-12-22).

All sizes are physical pixels (the viewer is per-monitor DPI aware); ``ui`` is Windows' scaling
(1.0 = 100 %), so the chrome is as big as other apps' at any scaling.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Optional

import pygame

from phonyscreen import models, shortcuts, style


def dark(name: str) -> tuple:
    """The bar and its menu stay dark in both themes (owner 2026-12-10: a white pill over the desktop
    was distracting); the theme is for the settings panel."""
    return style.THEMES["dark"][name]

BAR_H, GAP = 40, 6  # the bar's height at 100 % scaling, and the gap between it and the phone
MIN_BAR_H, MIN_GAP = 35, 4  # ... as low as they go to keep a size on the monitor (``squeeze``)
OLD_BAR_H = 32  # until 0.8.3: the phone's sizes are still shares of the room it left (``sizing_room``)
PANEL_GAP = 8  # between the phone and the settings panel
PANEL_W = 440  # settings panel width at 100 % scaling
PAD = 4  # from the capsule's end to its first and last item
DIVIDER = 9
PRESS_DIM_ALPHA = 70  # a button held down: black at this alpha over it (roadmap 10b)
DRAG, DRAG_TOUCH = 6, 14  # a button pressed and moved this far (px at 100 %; a finger's further) moves the window
ALL = ("home", "switcher", "rotate", "volume", "photos", "settings", "more")
# what fits: (from this phone width with its frame, button, title (0: the connection's sign alone), sign, buttons);
# px at 100 %, the first that fits. Below 409 each width is what its row needs
ROWS = (
    (409, 32, 84, 0, ALL),
    (341, 28, 72, 0, ALL),
    (313, 28, 72, 0, ("home", "switcher", "rotate", "volume", "settings", "more")),
    (285, 28, 72, 0, ("home", "switcher", "rotate", "volume", "more")),
    (241, 28, 0, 28, ("home", "switcher", "rotate", "volume", "more")),
    (213, 28, 0, 28, ("home", "switcher", "rotate", "more")),
    (0, 28, 0, 24, ("home", "switcher", "more")),
)
MINI_GAP = 4
MINI_ROWS = ((168, 30, 28, 20), (0, 28, 26, 15))  # (from this width, bar height, button, sign)
MINI_ITEMS = ("home", "rotate", "volume")

TIPS = {
    "home": "Home", "switcher": "App Switcher", "keypad": "Passcode keypad", "settings": "Settings",
    "photos": "iPhone photos",
    # (no-break spaces: a tooltip too wide for the phone wraps, never inside these names; UX review of #231)
    "more": "Screenshot, record, Control\u00a0Center, mini\u00a0mode", "minimize": "Minimize", "close": "Close",
    "expand": "Back to full size", "rotate": "Rotate", "volume": "Volume",
}
TIP_KEYS = {"home": "home", "switcher": "switcher", "expand": "mini"}  # pill item -> its shortcut (shortcuts.py)


def with_key(text: str, action: str, keys: str) -> str:
    """ "Home" -> "Home  ·  Ctrl+1" ("F1" with F keys only)."""
    key = shortcuts.short_key(action, keys)
    return f"{text}  ·  {key}" if key else text


@dataclass
class Layout:
    disp: tuple[int, int]  # phone picture
    bz: int  # frame around it
    ui: float
    panel_open: bool
    portrait: bool = True
    mini: bool = False
    y0: int = 0  # top of the phone frame
    frame: pygame.Rect = field(default_factory=lambda: pygame.Rect(0, 0, 0, 0))
    bar: pygame.Rect = field(default_factory=lambda: pygame.Rect(0, 0, 0, 0))
    panel: Optional[pygame.Rect] = None
    size: tuple[int, int] = (0, 0)
    button: int = 0  # the bar's buttons, title and sign (px), and which buttons are on it (unlocked)
    title: int = 0
    sign: int = 0
    buttons: tuple[str, ...] = ()

    @property
    def screen(self) -> pygame.Rect:
        """The phone picture in window coordinates."""
        return pygame.Rect(self.frame.x + self.bz, self.frame.y + self.bz, *self.disp)


def px(v: float, ui: float) -> int:
    return max(1, round(v * ui))


def origin_y(ui: float, mini: bool = False, squeezed: int = 0) -> int:
    """Top of the phone frame: below the bar."""
    if mini:
        return px(MINI_ROWS[0][1], ui) + px(MINI_GAP, ui)  # (at its smallest 2 px less: ``compute``)
    return px(BAR_H, ui) + px(GAP, ui) - squeezed


def sizing_room(ui: float) -> int:
    """What the bar and the gap took until 0.8.3. The phone's sizes are worked out from the room that left, so none
    changed with the taller bar (owner 2026-12-22: no screen may lose a sharp size); ``squeeze`` does the rest."""
    return px(OLD_BAR_H, ui) + px(GAP, ui)


def squeeze(disp: tuple[int, int], bz: int, ui: float, work_h: int) -> int:
    """How many px the gap and then the bar give so the window fits a work area ``work_h`` high: 0 where it fits
    (or where even all they can give isn't enough). sizing's margin at the monitor's edges is used up before."""
    over = origin_y(ui) + disp[1] + 2 * bz - work_h
    most = origin_y(ui) - px(MIN_BAR_H, ui) - px(MIN_GAP, ui)
    return over if 0 < over <= most else 0


def _bar_width(ui: float, b: int, title: int, sign: int, n: int, divider: bool) -> int:
    return 2 * px(PAD, ui) + (px(title, ui) if title else px(sign, ui)) + n * px(b, ui) + (px(DIVIDER, ui) if divider else 0)


def compute(disp: tuple[int, int], bz: int, ui: float, panel_open: bool = False, mini: bool = False,
            squeezed: int = 0) -> Layout:
    panel_open = panel_open and not mini
    lay = Layout(disp, bz, ui, panel_open, portrait=disp[1] >= disp[0], mini=mini)
    fw, fh = disp[0] + 2 * bz, disp[1] + 2 * bz
    if mini:
        for i, (width, h, b, sign) in enumerate(MINI_ROWS):
            need = _bar_width(ui, b, 0, sign, len(MINI_ITEMS) + 2, False)
            if fw >= max(need, width * ui) or i == len(MINI_ROWS) - 1:
                break
        lay.button, lay.sign, lay.buttons = px(b, ui), px(sign, ui), MINI_ITEMS
        bar_h, gap = px(h, ui), px(MINI_GAP, ui)
    else:
        for i, (width, b, title, sign, items) in enumerate(ROWS):
            need = _bar_width(ui, b, title, sign, len(items) + 2, True)
            if (fw >= need and (i > 0 or fw >= width * ui)) or i == len(ROWS) - 1:
                break
        lay.button, lay.buttons = px(b, ui), items
        lay.title, lay.sign = (px(title, ui) if title else 0), (px(sign, ui) if sign else 0)
        from_gap = min(squeezed, px(GAP, ui) - px(MIN_GAP, ui))
        bar_h, gap = px(BAR_H, ui) - (squeezed - from_gap), px(GAP, ui) - from_gap
    if need > fw:  # the smallest phones at 200 % and more (their frame isn't scaled): buttons a few px narrower
        n = len(lay.buttons) + 2
        cut = -(-(need - fw) // n)
        lay.button, need = lay.button - cut, need - cut * n
    pw = min(fw, need)
    lay.bar = pygame.Rect((fw - pw) // 2, 0, pw, bar_h)
    lay.y0 = bar_h + gap
    lay.frame = pygame.Rect(0, lay.y0, fw, fh)
    height = lay.y0 + fh
    right = fw
    if panel_open:
        lay.panel = pygame.Rect(fw + px(PANEL_GAP, ui), 0, px(PANEL_W, ui), height)
        right = lay.panel.right
    lay.size = (right, height)
    return lay


def chrome_extent(ui: float, panel_open: bool = False) -> tuple[int, int]:
    """Extra (width, height) the chrome adds to the phone frame."""
    w = px(PANEL_GAP, ui) + px(PANEL_W, ui) if panel_open else 0
    return w, origin_y(ui)


# -- the bar -------------------------------------------------------------------------------------
@dataclass
class BarState:
    locked: bool = False  # phone asleep / locked: show the keypad button
    keypad_on: bool = False
    settings_on: bool = False
    photos_on: bool = False
    menu_on: bool = False
    recording: bool = False
    update: bool = False  # an update is available (or on its way): a dot on the settings button
    landscape: bool = False  # the picture is shown sideways now
    turn: int = 0  # the user's turn (inputs.TURNS): the mini bar's rotate button / the "⋯" in the accent colour
    mini: bool = False  # mini mode: the slim pill
    keys: str = shortcuts.DEFAULT_MODE  # setting shortcut_keys: which keys the tooltips and the menu name
    model: str = ""  # the iPhone's model ("iPhone 17"), "" until it's known; never the iPhone's own name
    link: str = ""  # "wifi" / "usb" ("on": connected, the kind not known: developer runs), or "" while there's no connection
    lost: bool = False  # ... because it dropped or can't be made: the warning colour
    inactive: bool = False  # another window is in front: the bar goes quieter (HIG, windows)
    hover: Optional[str] = None
    levels: Optional[dict] = None  # each button's hover fill 0..1 as it fades (None: the hovered one full, at once)
    pressed: Optional[str] = None  # the button held down (it acts on release over it)
    press_off: bool = False  # ... and the pointer or finger is off it now (no dim; letting go there: nothing)
    press_level: tuple = (None, 0.0)  # (button, its press dim 0..1 as it fades)
    volume: float = 1.0  # PhonyScreen's volume as it plays now (0 while muted)
    muted: bool = False  # by the button, or "Sound on this PC" is off
    sound: bool = True  # setting "Sound on this PC"
    volume_open: bool = False  # its slider shows (volume.py)


def volume_icon(level: float, muted: bool) -> str:
    """A speaker with 0-3 waves by the level, struck through while muted (like Apple's speaker symbols)."""
    if muted:
        return "volume_muted"
    return "volume_0" if level <= 0.02 else "volume_1" if level < 0.34 else "volume_2" if level < 0.67 else "volume_3"


def bar_items(lay: Layout, st: BarState) -> list[str]:
    """Left to right: "title" (or the connection's sign), the buttons, "|" the divider."""
    swap = "rotate" if st.mini else "switcher"  # the keypad takes its place while the phone is locked
    items = ["keypad" if i == swap and st.locked else i for i in lay.buttons]
    return ["title", *items] + (["expand", "close"] if lay.mini else ["|", "minimize", "close"])


def missing(lay: Layout) -> tuple[str, ...]:
    """The buttons this phone width has no room for: they are in the "⋯" menu."""
    return () if lay.mini else tuple([i for i in ALL if i not in lay.buttons])


def _places(lay: Layout, st: BarState) -> list[tuple[str, pygame.Rect]]:
    r, x, out = lay.bar, lay.bar.x + px(PAD, lay.ui), []
    for i in bar_items(lay, st):
        w = (lay.title or lay.sign) if i == "title" else px(DIVIDER, lay.ui) if i == "|" else lay.button
        out.append((i, pygame.Rect(x, r.y, w, r.h)))
        x += w
    return out


def bar_rects(lay: Layout, st: BarState) -> dict[str, pygame.Rect]:
    """Hit rectangles of the bar's items (window coordinates): a button takes the bar's full height."""
    return {i: rect for i, rect in _places(lay, st) if i != "|"}


def bar_hit(lay: Layout, st: BarState, pos: tuple[int, int]) -> Optional[str]:
    """What the press at ``pos`` is on: a button's name, "drag" for the title and the empty parts, or None (not the
    bar)."""
    if not lay.bar.collidepoint(pos):
        return None
    for name, rect in bar_rects(lay, st).items():
        if rect.collidepoint(pos):
            return "drag" if name == "title" else name
    return "drag"


def dragged(start: tuple[int, int], pos: tuple[int, int], ui: float, touch: bool = False) -> bool:
    """A press at ``start`` that is at ``pos`` now moves the window (a shaky click stays a click)."""
    return math.hypot(pos[0] - start[0], pos[1] - start[1]) > (DRAG_TOUCH if touch else DRAG) * ui


QUIET = (150, 150, 158)  # the bar's words and icons while another window is in front
SOFT = (168, 168, 176)  # the title's second line


def title_lines(st: BarState) -> tuple[str, str, str]:
    """(the model, what's under it, its sign's icon)."""
    word, sign = {"wifi": ("Wi-Fi", "wifi"), "usb": ("USB", "usb"), "on": ("Connected", "check")}.get(
        st.link, ("Searching", "warning" if st.lost else "search"))
    return st.model or "iPhone", word, sign


def _fit_title(model: str, size: int, room: int) -> str:
    """A long model loses its first word ("17 Pro Max"); only then its end."""
    if style.measure(model, size, "semibold") > room and " " in model:
        model = model.split(" ", 1)[1]
    return style.ellipsize(model, size, room, "semibold")


def _draw_title(surf: pygame.Surface, lay: Layout, st: BarState, rect: pygame.Rect) -> None:
    ui = lay.ui
    model, word, sign = title_lines(st)
    warn = st.lost and not st.link
    second = dark("WARN") if warn else QUIET if st.inactive else SOFT
    if not lay.title:  # the sign alone
        size = max(10, round((15 if not lay.mini else 13 if lay.sign >= px(20, ui) else 10) * ui))
        color = dark("WARN") if warn else QUIET if st.inactive else (190, 190, 198)
        style.blit_center(surf, style.icon(sign, size, color), (rect.centerx + px(1, ui), rect.centery))
        return
    left, room = rect.x + px(8, ui), rect.w - px(5, ui)  # (3 px into the next button's empty edge: "17 Pro Max")
    fs, small = max(11, round(13 * ui)), max(10, round(11 * ui))
    top = style.text(_fit_title(model, fs, room), fs, QUIET if st.inactive else dark("TEXT"), "semibold")
    under = style.text(word, small, second)
    y = rect.centery - px(15, ui)
    surf.blit(top, (left, y + px(15, ui) // 2 - top.get_height() // 2 + px(1, ui)))
    mid = y + px(15, ui) + px(13, ui) // 2 + px(1, ui)
    ic = max(9, round(11 * ui))
    style.blit_center(surf, style.icon(sign, ic, second), (left + ic / 2, mid))
    surf.blit(under, (left + ic + px(3, ui), mid - under.get_height() // 2))


def _mark(surf: pygame.Surface, rect: pygame.Rect, ui: float, color: tuple) -> None:
    """A button's dot, up and right of its icon, with the bar's colour around it."""
    at = (rect.centerx + round(9.5 * ui), rect.centery - round(9.5 * ui))
    style.blit_center(surf, style.circle(px(10, ui), dark("PILL")), at)
    style.blit_center(surf, style.circle(px(7, ui), color), at)


def update_on(lay: Layout, st: BarState) -> Optional[str]:
    """The button with the update's blue dot: Settings, or "⋯" while Settings is in there (a recording's red dot comes
    first on "⋯"; the menu's Settings row keeps the blue one)."""
    if not st.update or lay.mini:
        return None
    return "settings" if "settings" in lay.buttons else None if st.recording else "more"


def draw_bar(surf: pygame.Surface, lay: Layout, st: BarState) -> None:
    r, ui = lay.bar, lay.ui
    surf.blit(style.round_rect(r.w, r.h, r.h / 2, dark("PILL")), r.topleft)
    surf.blit(style.round_rect(r.w, r.h, r.h / 2, dark("PANEL_EDGE"), 1), r.topleft)
    blue = update_on(lay, st)
    rects = bar_rects(lay, st)
    if "minimize" in rects:
        x, half = rects["minimize"].left - px(DIVIDER, ui) // 2 - 1, round(r.h * 0.23)
        pygame.draw.line(surf, dark("CONTROL_OFF"), (x, r.centery - half), (x, r.centery + half), max(1, round(ui)))
    for name, rect in rects.items():
        if name == "title":
            _draw_title(surf, lay, st, rect)
            continue
        active = ((name == "keypad" and st.keypad_on) or (name == "settings" and st.settings_on)
                  or (name == "photos" and st.photos_on)
                  or (name == "more" and st.menu_on))
        lvl = st.levels.get(name, 0.0) if st.levels is not None else (1.0 if st.hover == name else 0.0)
        if name == "volume" and st.volume_open:
            lvl = 1.0  # (its slider hangs from it: lit, not blue like a panel's button)
        d = min(rect.w - px(2, ui), rect.h - px(2, ui), px(30, ui))
        if active:
            style.blit_center(surf, style.circle(d, dark("PILL_ACTIVE")), rect.center)
        if lvl > 0.01:  # the hover fill, fading in and out (roadmap 10b; it snapped before)
            fill = style.circle(d, style.CLOSE_HOVER if name == "close" else dark("PILL_HOVER"))
            if lvl < 0.99:
                fill = fill.copy()
                fill.set_alpha(round(255 * lvl))
            style.blit_center(surf, fill, rect.center)
        held, plvl = st.press_level
        if held == name and plvl > 0.01:  # held down: a slight dim
            style.blit_center(surf, style.circle(d, (0, 0, 0, round(PRESS_DIM_ALPHA * plvl))), rect.center)
        size = max(12, round(min(rect.w, px(30, ui)) * 0.6))
        on = (style.ON_ACCENT if name == "close" and lvl > 0.5 else
              QUIET if st.inactive and lvl <= 0.5 and not active else dark("TEXT"))
        if st.turn and (name == "rotate" or (name == "more" and "rotate" not in lay.buttons
                                            and not st.recording and not st.menu_on)):
            # a turn is on: the cause of a sideways picture is in sight (#224), on Rotate itself, or on the "⋯" that
            # has it (UX review of #231): blue on hover too (grey under it); not while its menu is open (that
            # background is blue) nor with a recording's red dot, which comes first
            on = style.ACCENT
        style.blit_center(surf, style.icon(volume_icon(st.volume, st.muted) if name == "volume" else name, size, on), rect.center)
        if name == "more" and st.recording:
            _mark(surf, rect, ui, dark("RED"))
        elif name == blue:
            _mark(surf, rect, ui, style.ACCENT)


def tip_pos(lay: Layout, rect: pygame.Rect, img: pygame.Surface) -> tuple[int, int]:
    """Over the top of the phone picture, below the Dynamic Island."""
    scr = lay.screen
    x = min(max(scr.left + px(8, lay.ui), rect.centerx - img.get_width() // 2), scr.right - img.get_width() - px(8, lay.ui))
    return x, scr.top + round(min(scr.w, scr.h) * 0.12)


def tip_text(st: BarState, lay: Optional[Layout] = None) -> Optional[str]:
    """The hovered pill item's tooltip, with what its mark means (an update, a turned picture) and its key."""
    if not st.hover or st.menu_on or (st.hover == "volume" and st.volume_open):
        return None
    if st.hover == "volume":  # what a click does, and the way to the slider, which nothing else shows
        return ("Sound on this PC is off  ·  Click to turn it on" if not st.sound else
                f"{'Unmute' if st.muted or st.volume <= 0 else 'Mute'}  ·  Hold or scroll for the slider")
    text = TIPS.get(st.hover)
    if text and lay is not None and st.hover == update_on(lay, st):  # the blue dot's words
        text = f"{text}  ·  Update available"
    if text and st.hover == "more" and st.turn and (lay is None or "rotate" not in lay.buttons):
        # the blue dots' words (UX review of #231), like the update's
        text = f"{text}  ·  Picture turned"
    if text and st.hover in TIP_KEYS:
        text = with_key(text, TIP_KEYS[st.hover], st.keys)
    return text


def tip_lines(text: str, size: int, inner: int) -> list[str]:
    """A tooltip too wide for one line: its " · " parts on lines of their own, each in lines of about equal length
    (no one-word last line); never split at a no-break space."""
    lines: list[str] = []
    for part in text.split("  ·  "):
        w = style.font(size).size(part)[0]
        n = -(-w // inner)
        lines += style.wrap(part, size, min(inner, -(-w // n) + size * 2) if n > 1 else inner)
    return lines


def tip_image(text: str, size: int, max_w: int) -> pygame.Surface:
    """The tooltip's bubble: one line, or, wider than ``max_w`` (the phone's picture), its " · " parts on lines of
    their own, each wrapped if need be (#231's "… · Picture turned" was cut off at the phone's left edge; the plain
    "⋯" tooltip already was on the smallest phone at 150 %)."""
    one = style.toast(text, size, bg=style.NOTE_BG)
    if one.get_width() <= max_w:
        return one
    pad_x, pad_y = int(size * 0.9), int(size * 0.35)
    imgs = [style.text(ln, size, style.ON_DARK) for ln in tip_lines(text, size, max(1, max_w - 2 * pad_x))]
    w = max(im.get_width() for im in imgs) + 2 * pad_x
    h = sum(im.get_height() for im in imgs) + 2 * pad_y
    out = style.round_rect(w, h, min(h / 2, size * 0.9), style.NOTE_BG).copy()
    y = pad_y
    for im in imgs:
        out.blit(im, (pad_x, y))
        y += im.get_height()
    return out


def draw_tip(surf: pygame.Surface, lay: Layout, st: BarState) -> None:
    text = tip_text(st, lay)
    rect = bar_rects(lay, st).get(st.hover) if st.hover else None
    if not text or rect is None:
        return
    img = tip_image(text, max(12, round(12.5 * lay.ui)), lay.screen.w - 2 * px(8, lay.ui))
    surf.blit(img, tip_pos(lay, rect, img))


# -- the "⋯" menu --------------------------------------------------------------------------------
# In groups with dividers (v0.7.3, review 2 N6; until then in the order they were added): what has no room on the bar,
# places on the iPhone, PhonyScreen's tools. ("Gestures and keys" is in Settings › Help since 10g.)
MENU_GROUPS = (("photos", "settings"), ("apps", "control_center", "notification_center"),
               ("screenshot", "record", "rotate", "volume", "mini"))
MENU_DIVIDER = 9  # px x ui between two groups, a hairline in its middle


def menu_items(st: BarState, off_bar: tuple[str, ...] = ()) -> list[tuple[str, str, str]]:
    """(key, label, icon), group after group (``MENU_GROUPS``). ``off_bar``: the buttons the bar has no room for
    (``missing``); App Switcher always has."""
    k = st.keys
    items = {key: (key, label, icon) for key, label, icon in (
        ("photos", TIPS["photos"], "photos"),
        ("settings", TIPS["settings"], "settings"),
        ("apps", "Open an app  ·  Ctrl+Space", "apps"),
        ("control_center", with_key("Control Center", "control_center", k), "control_center"),
        ("notification_center", with_key("Notification Center", "notification_center", k), "notification_center"),
        ("screenshot", with_key("Screenshot", "screenshot", k), "screenshot"),
        ("record", with_key("Stop recording" if st.recording else "Record screen", "record", k),
         "stop" if st.recording else "record"),
        ("rotate", TIPS["rotate"], "rotate"),  # upright, right, left and back, as on the bar
        ("volume", TIPS["volume"], "volume"),  # a row with its slider (``MenuPlan.track``); its speaker mutes
        ("mini", with_key("Mini mode", "mini", k), "mini"),
    )}
    return [items[key] for group in MENU_GROUPS for key in group
            if key not in ("photos", "settings", "rotate", "volume") or key in off_bar]


def menu_dividers(st: BarState, off_bar: tuple[str, ...] = ()) -> list[str]:
    """The items a divider comes before: each group's first but the first group's."""
    keys = [key for key, _l, _i in menu_items(st, off_bar)]
    firsts = [next((k for k in g if k in keys), None) for g in MENU_GROUPS]
    return [k for k in firsts if k is not None][1:]


MENU_ROW, MENU_ROW_MIN = 36, 24  # row height at 100 %; a small phone gets lower rows (28 on the smallest, sideways)
MENU_FONT, MENU_FONT_SMALL = 13, 12
MENU_PAD, MENU_ICON = 6, 17  # px x ui: the box's edge to its rows; the icons' size
MENU_SIDE = 12  # from the box's edge to the first icon, and from the longest label to the other edge
MENU_LEFT = MENU_GROUPS[0] + MENU_GROUPS[1]  # two columns: what the bar has no room for and the iPhone's places


@dataclass
class MenuPlan:
    """The menu as laid out for this window: ``menu_rects``, ``menu_hit`` and ``draw_menu`` all follow it."""
    box: pygame.Rect
    rows: dict[str, pygame.Rect]
    labels: dict[str, str]
    dividers: list[str]  # the rows with a hairline above them
    font: int
    icon_x: float  # the icon's middle from the row's left edge
    text_x: int
    track: Optional[pygame.Rect] = None  # the Volume row's slider


VOLUME_TRACK, VOLUME_GAP, VOLUME_END = 56, 10, 14  # px x ui: its slider at least, before it, from it to the row's end


def _without_key(label: str) -> str:
    return label.split("  ·  ")[0]


def _menu_words(key: str, label: str, fs: int, ui: float) -> int:
    """How wide a row's words are; the Volume row's with its slider."""
    w = style.measure(label, fs) if label else 0
    return w if key != "volume" else (w + px(VOLUME_GAP, ui) if label else 0) + px(VOLUME_TRACK + VOLUME_END - MENU_SIDE + MENU_PAD, ui)


def _with_track(plan: MenuPlan, ui: float) -> MenuPlan:
    r = plan.rows.get("volume")
    if r is not None:
        label = plan.labels["volume"]
        x = r.x + plan.text_x + (style.measure(label, plan.font) + px(VOLUME_GAP, ui) if label else px(4, ui))
        plan.track = pygame.Rect(x, r.y, r.right - px(VOLUME_END, ui) - x, r.h)
    return plan


_PLAN: dict[str, Any] = {}  # the last menu laid out, and what it was laid out for


def menu_plan(lay: Layout, st: BarState) -> MenuPlan:
    """``_menu_plan``, kept until something it depends on changes (owner 2026-12-22: it measured every word anew twice
    per picture while the menu was open, 0.2-0.4 ms each): where the picture and the "⋯" are, Windows' scaling, the
    rows with their words (a recording, the key setting, the bar's room), the font and the screen's corners.
    ``tests/test_sideways_menu.py`` has a case per input: a stale plan would bring #318 back."""
    rows = tuple(menu_items(st, missing(lay)))
    big, small = (style.font(max(12, round(f * lay.ui))) for f in (MENU_FONT, MENU_FONT_SMALL))
    key = (tuple(lay.screen), tuple(bar_rects(lay, st)["more"]), lay.ui, rows, id(big), id(small),
           models.corner_fraction())
    if _PLAN.get("key") != key:
        _PLAN.update(key=key, fonts=(big, small), plan=_menu_plan(lay, st))  # (the fonts are kept: their ids stay theirs)
    return _PLAN["plan"]


def _menu_plan(lay: Layout, st: BarState) -> MenuPlan:
    """Every row inside the picture, at every size (#318: a sideways phone cut the menu off, with the row that turns
    it back). One column under the "⋯" where it fits; else two, the iPhone's places on the left,
    PhonyScreen's tools on the right, with lower rows and then smaller words where they must; a phone too narrow
    for two (upright) keeps one column, and a label that doesn't fit there leaves out its key."""
    ui, scr = lay.ui, lay.screen
    off_bar = missing(lay)
    items = [(key, label) for key, label, _icon in menu_items(st, off_bar)]
    pad, gap, margin = px(MENU_PAD, ui), px(MENU_DIVIDER, ui), px(6, ui)
    side, icon = px(MENU_SIDE, ui), max(12, round(MENU_ICON * ui))
    room_w, room_h = scr.w - 2 * margin, scr.h - 2 * margin
    fonts = [max(12, round(f * ui)) for f in (MENU_FONT, MENU_FONT_SMALL)]

    def widest(keys: list[str], fs: int, labels: Optional[dict[str, str]] = None) -> int:
        return max(_menu_words(key, label, fs, ui) for key, label in (labels or dict(items)).items() if key in keys)

    def rows_of(keys: list[str], x: int, w: int, y: int, row_h: int, starts: list[str]) -> dict[str, pygame.Rect]:
        out, top = {}, y + pad
        for key in keys:
            top += gap if key in starts else 0
            out[key] = pygame.Rect(x, top, w, row_h)
            top += row_h
        return out

    def place(w: int, side_room: int) -> int:  # under the "⋯", inside the picture
        return min(max(scr.left + side_room, bar_rects(lay, st)["more"].centerx - w // 2), scr.right - w - side_room)

    # clear of the picture's rounded corner (the box's own is round too), where there's room for it
    reach = max(4.0, min(lay.disp) * models.corner_fraction()) - px(12, ui)
    clear = math.ceil(reach - max(0.0, reach ** 2 - max(0.0, reach - margin) ** 2) ** 0.5) if reach > 0 else 0
    keys = [key for key, _label in items]
    starts = menu_dividers(st, off_bar)
    y, row_h = scr.top + margin, px(MENU_ROW, ui)
    fixed = 2 * pad + gap * len(starts)
    tight = side - pad + icon + px(4, ui)  # the words, from the row's left edge, where room is short

    if fixed + row_h * len(keys) > room_h:
        left, right = [k for k in keys if k in MENU_LEFT], [k for k in keys if k not in MENU_LEFT]
        lines = max(len(left), len(right))
        breaks = [k for k in starts if k in left]
        low = min(row_h, (room_h - 2 * pad) // lines, (room_h - 2 * pad - gap * len(breaks)) // len(left))
        short = {key: "" if key == "volume" else _without_key(label) for key, label in items}  # (its speaker says it)
        for fs, labels in ((fonts[0], dict(items)), (fonts[1], dict(items)), (fonts[1], short)):
            lw, rw = widest(left, fs, labels), widest(right, fs, labels)
            words = tight + (px(4, ui) if fs == fonts[0] else 0)
            need = 2 * pad + words + lw + words + rw + side - pad  # the two columns' rows side by side
            edge = margin if fs == fonts[0] else px(3, ui)
            spare = min(px(10, ui), scr.w - 2 * edge - need)  # between the left column's words and the right one's row
            if low < px(MENU_ROW_MIN, ui) or spare < px(1.5, ui):
                continue
            w = need + spare
            x = place(w, max(edge, min(clear, (scr.w - w) // 2)))
            split = x + pad + words + lw + spare
            rows = rows_of(left, x + pad, split - x - pad, y, low, breaks)
            rows |= rows_of(right, split, x + w - pad - split, y, low, [])
            box = pygame.Rect(x, y, w, max(r.bottom for r in rows.values()) + pad - y)
            return _with_track(MenuPlan(box, {k: rows[k] for k in keys}, labels, breaks, fs, side - pad + icon / 2, words), ui)
        row_h = min(row_h, (room_h - fixed) // len(keys))

    fs, icon_x, words = fonts[0], px(18, ui), px(38, ui)
    w = min(max(px(220, ui), 2 * pad + words + widest(keys, fs) + side - pad), room_w)
    if 2 * pad + words + widest(keys, fs) + side - pad > w:  # too narrow (upright, small): closer together, smaller words
        fs, icon_x, words = fonts[1], side - pad + icon / 2, tight
        need = 2 * pad + tight - px(1, ui) + widest(keys, fs) + side - pad
        if w < need <= scr.w - 2 * px(3, ui):  # a few px short of every key: a slimmer edge, as with two columns
            w, words, margin = need, tight - px(1, ui), (scr.w - need) // 2
    room = w - pad - words - side
    labels = {k: t if _menu_words(k, t, fs, ui) <= room else "" if k == "volume" else _without_key(t) for k, t in items}
    x = place(w, max(margin, min(clear, (scr.w - w) // 2)))
    rows = rows_of(keys, x + pad, w - 2 * pad, y, row_h, starts)
    return _with_track(MenuPlan(pygame.Rect(x, y, w, fixed + row_h * len(keys)), rows, labels, starts, fs, icon_x, words), ui)


def menu_rects(lay: Layout, st: BarState) -> tuple[pygame.Rect, dict[str, pygame.Rect]]:
    plan = menu_plan(lay, st)
    return plan.box, plan.rows


def menu_hit(lay: Layout, st: BarState, pos: tuple[int, int]) -> Optional[str]:
    box, rows = menu_rects(lay, st)
    for key, r in rows.items():
        if r.collidepoint(pos):
            return key
    return "box" if box.collidepoint(pos) else None


def draw_menu(surf: pygame.Surface, lay: Layout, st: BarState, hover: Optional[str] = None) -> None:
    plan = menu_plan(lay, st)
    box, rows = plan.box, plan.rows
    ui = lay.ui
    surf.blit(style.round_rect(box.w, box.h, px(12, ui), dark("MENU_BG")), box.topleft)  # opaque: nothing shows through
    surf.blit(style.round_rect(box.w, box.h, px(12, ui), dark("PANEL_EDGE"), 1), box.topleft)
    for key in plan.dividers:  # a hairline in the gap above each group
        r = rows[key]
        ly = r.top - px(MENU_DIVIDER, ui) // 2 - 1
        pygame.draw.line(surf, dark("PANEL_EDGE"), (r.x + px(8, ui), ly), (r.right - px(8, ui), ly), max(1, round(ui)))
    for key, _label, icon in menu_items(st, missing(lay)):
        r = rows[key]
        if hover == key:
            surf.blit(style.round_rect(r.w, r.h, px(8, ui), dark("PILL_HOVER")), r.topleft)
        color = dark("RED") if key == "record" and st.recording else dark("TEXT")
        icon = volume_icon(st.volume, st.muted) if key == "volume" else icon
        style.blit_center(surf, style.icon(icon, max(12, round(MENU_ICON * ui)), color), (r.x + plan.icon_x, r.centery))
        if key == "volume" and plan.track is not None:
            from phonyscreen import volume

            volume.draw_track(surf, plan.track, st.volume, ui)
        if not plan.labels[key]:
            continue
        img = style.text(plan.labels[key], plan.font, dark("TEXT"))
        surf.blit(img, (r.x + plan.text_x, r.centery - img.get_height() // 2))
        if key == "settings" and st.update:  # the update's dot, also while a recording's red one is on the "⋯"
            style.blit_center(surf, style.circle(px(7, ui), style.ACCENT),
                              (r.x + plan.text_x + img.get_width() + px(10, ui), r.centery))


def shape_rects(lay: Layout, screen_radius: float, bar: bool = True) -> list[tuple[int, int, int, int, int]]:
    """Window shape: rounded phone frame, bar and panel (x, y, w, h, corner diameter). ``bar`` False: the bar has
    faded away (pillfade.py); its place lets clicks through to what is behind."""
    f, b = lay.frame, lay.bar
    out = [(f.x, f.y, f.w, f.h, max(8, int(2 * (screen_radius + lay.bz))))]
    if bar:
        out.append((b.x, b.y, b.w, b.h, b.h))
    if lay.panel is not None:
        p = lay.panel
        out.append((p.x, p.y, p.w, p.h, px(44, lay.ui)))
    return out
