"""The window around the phone: the pill bar above it, the "⋯" menu and where the settings panel goes.

Owner's choice (2026-12-01, after trying the side rail): the pill bar above the phone, in both
orientations ("Bar A").
- Always on the pill: Home, App Switcher, settings, "⋯", minimize, close. The passcode keypad
  button shows only while the phone is locked. (No resize grip, owner 2026-12-01: sizes are the
  presets in Settings, sharp sizes included.)
- "⋯" menu: Screenshot, Record / Stop recording, Rotate, Mini mode, Open an app, Control Center, Notification Center.
- Empty pill space moves the window.
- The settings panel (panel.py) opens to the right of the phone; the phone stays usable.
- Mini mode (v0.2, owner's pick "small, fully usable", 2026-12-09): a small phone, always on top, with a
  slim pill: Home, [keypad], back to full size, close. No settings panel and no "⋯" menu while mini.

All sizes are physical pixels (the viewer is per-monitor DPI aware); ``ui`` is Windows' scaling
(1.0 = 100 %), so the chrome is as big as other apps' at any scaling.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

import pygame

from phonyscreen import models, shortcuts, style


def dark(name: str) -> tuple:
    """The pill bar and its menu stay dark in both themes (owner 2026-12-10: a white pill over the desktop
    was distracting); the theme is for the settings panel."""
    return style.THEMES["dark"][name]

BAR_H = 32  # pill height at 100 % scaling
GAP = 6  # between the pill and the phone
PANEL_GAP = 8  # between the phone and the settings panel
PANEL_W = 440  # settings panel width at 100 % scaling
PILL_W = 290  # preferred pill width (never wider than the phone)
BUTTON = 30  # largest pill button
DIVIDER = 9
PRESS_DIM_ALPHA = 70  # a pill button held down: black at this alpha over it (roadmap 10b)
SPACER_MIN = 12
# mini mode's pill: shorter, and only as wide as its buttons (+ a little room to drag it by), not the phone's width
MINI_BAR_H = 26
MINI_GAP = 4
MINI_BUTTON = 24
MINI_DRAG = 28

TIPS = {
    "home": "Home", "switcher": "App Switcher", "keypad": "Passcode keypad", "settings": "Settings",
    "photos": "iPhone photos",
    # (no-break spaces: a tooltip too wide for the phone wraps, never inside these names; UX review of #231)
    "more": "Screenshot, record, Control\u00a0Center, mini\u00a0mode", "minimize": "Minimize", "close": "Close",
    "expand": "Back to full size", "rotate": "Rotate",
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

    @property
    def screen(self) -> pygame.Rect:
        """The phone picture in window coordinates."""
        return pygame.Rect(self.frame.x + self.bz, self.frame.y + self.bz, *self.disp)


def px(v: float, ui: float) -> int:
    return max(1, round(v * ui))


def origin_y(ui: float, mini: bool = False) -> int:
    """Top of the phone frame: below the pill."""
    return px(MINI_BAR_H, ui) + px(MINI_GAP, ui) if mini else px(BAR_H, ui) + px(GAP, ui)


def compute(disp: tuple[int, int], bz: int, ui: float, panel_open: bool = False, mini: bool = False) -> Layout:
    panel_open = panel_open and not mini
    lay = Layout(disp, bz, ui, panel_open, portrait=disp[1] >= disp[0], mini=mini)
    fw, fh = disp[0] + 2 * bz, disp[1] + 2 * bz
    lay.y0 = origin_y(ui, mini)
    lay.frame = pygame.Rect(0, lay.y0, fw, fh)
    if mini:  # room for 5 buttons (home, keypad, rotate, expand, close) and a bit to drag it by
        pw = min(fw, px(5 * MINI_BUTTON + MINI_DRAG + 8, ui))
        lay.bar = pygame.Rect((fw - pw) // 2, 0, pw, px(MINI_BAR_H, ui))
    else:
        pw = min(fw, max(px(PILL_W, ui), round(fw * 0.62)))
        lay.bar = pygame.Rect((fw - pw) // 2, 0, pw, px(BAR_H, ui))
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


# -- the pill ------------------------------------------------------------------------------------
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
    hover: Optional[str] = None
    levels: Optional[dict] = None  # each button's hover fill 0..1 as it fades (None: the hovered one full, at once)
    pressed: Optional[str] = None  # the button held down (it acts on release over it)
    press_off: bool = False  # ... and the pointer or finger is off it now (no dim; letting go there: nothing)
    press_level: tuple = (None, 0.0)  # (button, its press dim 0..1 as it fades)


def bar_items(st: BarState) -> list[str]:
    """Left to right; "~" is the empty part that moves the window, "|" a divider."""
    if st.mini:
        return ["home"] + (["keypad"] if st.locked else []) + ["~", "rotate", "expand", "close"]
    return ["home", "switcher"] + (["keypad"] if st.locked else []) + ["~", "photos", "settings", "more", "|", "minimize", "close"]


def bar_rects(lay: Layout, st: BarState) -> dict[str, pygame.Rect]:
    """Hit rectangles of the pill's items (window coordinates)."""
    items = bar_items(st)
    r, ui = lay.bar, lay.ui
    pad = px(4, ui)

    def room(items: list[str]) -> int:
        n_btn = sum(1 for i in items if i not in ("|", "~"))
        fixed = items.count("|") * px(DIVIDER, ui) + px(SPACER_MIN, ui)
        return (r.w - 2 * pad - fixed) // max(1, n_btn)

    b = max(px(16, ui), min(px(MINI_BUTTON if st.mini else BUTTON, ui), r.h, room(items)))
    used = sum(px(DIVIDER, ui) if i == "|" else b for i in items if i != "~")
    spacer = max(0, r.w - 2 * pad - used)
    out: dict[str, pygame.Rect] = {}
    x = r.x + pad
    for i in items:
        n = spacer if i == "~" else (px(DIVIDER, ui) if i == "|" else b)
        if i == "~":
            out[i] = pygame.Rect(x, r.y, n, r.h)
        elif i != "|":
            out[i] = pygame.Rect(x, r.y + (r.h - b) // 2, b, b)
        x += n
    return out


def bar_hit(lay: Layout, st: BarState, pos: tuple[int, int]) -> Optional[str]:
    """What the press at ``pos`` is on: an item name, "drag" for empty pill, or None (not the pill)."""
    if not lay.bar.collidepoint(pos):
        return None
    for name, rect in bar_rects(lay, st).items():
        if rect.collidepoint(pos):
            return "drag" if name == "~" else name
    return "drag"


def draw_bar(surf: pygame.Surface, lay: Layout, st: BarState) -> None:
    r, ui = lay.bar, lay.ui
    surf.blit(style.round_rect(r.w, r.h, r.h / 2, dark("PILL")), r.topleft)
    surf.blit(style.round_rect(r.w, r.h, r.h / 2, dark("PANEL_EDGE"), 1), r.topleft)
    rects = bar_rects(lay, st)
    if "minimize" in rects:
        x = rects["minimize"].left - px(DIVIDER, ui) // 2 - 1
        pygame.draw.line(surf, dark("HAIRLINE"), (x, r.y + px(9, ui)), (x, r.bottom - px(9, ui)), max(1, round(ui)))
    for name, rect in rects.items():
        if name == "~":
            continue
        active = ((name == "keypad" and st.keypad_on) or (name == "settings" and st.settings_on)
                  or (name == "photos" and st.photos_on)
                  or (name == "more" and st.menu_on))
        lvl = st.levels.get(name, 0.0) if st.levels is not None else (1.0 if st.hover == name else 0.0)
        d = min(rect.w, rect.h) - px(2, ui)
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
        size = max(12, round(min(rect.w, rect.h) * 0.58))
        on = style.ON_ACCENT if name == "close" and lvl > 0.5 else dark("TEXT")
        if st.turn and (name == "rotate" or (name == "more" and not st.recording and not st.menu_on)):
            # a turn is on: the cause of a sideways picture is in sight (#224), in mini mode on its button, at full
            # size on the "⋯" that has Rotate left / right (UX review of #231): blue on hover too (grey under it);
            # not while its menu is open (that background is blue) nor with a recording's red dot, which comes first
            on = style.ACCENT
        style.blit_center(surf, style.icon(name, size, on), rect.center)
        if (name == "more" and st.recording) or (name == "settings" and st.update):  # red: recording; blue: update
            dot = px(7, ui)
            color = dark("RED") if name == "more" else style.ACCENT
            style.blit_center(surf, style.circle(dot, color), (rect.right - dot // 2 - px(1, ui), rect.top + dot // 2 + px(1, ui)))


def tip_pos(lay: Layout, rect: pygame.Rect, img: pygame.Surface) -> tuple[int, int]:
    """Over the top of the phone picture, below the Dynamic Island."""
    scr = lay.screen
    x = min(max(scr.left + px(8, lay.ui), rect.centerx - img.get_width() // 2), scr.right - img.get_width() - px(8, lay.ui))
    return x, scr.top + round(min(scr.w, scr.h) * 0.12)


def tip_text(st: BarState) -> Optional[str]:
    """The hovered pill item's tooltip, with what its mark means (an update, a turned picture) and its key."""
    if not st.hover or st.menu_on:
        return None
    text = "Settings  ·  Update available" if st.hover == "settings" and st.update else TIPS.get(st.hover)
    if text and st.hover == "more" and st.turn:  # the blue dots' words (UX review of #231), like the update's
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
    text = tip_text(st)
    rect = bar_rects(lay, st).get(st.hover) if st.hover else None
    if not text or rect is None:
        return
    img = tip_image(text, max(12, round(12.5 * lay.ui)), lay.screen.w - 2 * px(8, lay.ui))
    surf.blit(img, tip_pos(lay, rect, img))


# -- the "⋯" menu --------------------------------------------------------------------------------
# In groups with dividers (v0.7.3, review 2 N6; until then in the order they were added): places on the iPhone,
# PhonyScreen's tools, then help
MENU_GROUPS = (("apps", "control_center", "notification_center"),
               ("screenshot", "record", "rotate_left", "rotate_right", "mini"), ("gestures",))
MENU_DIVIDER = 9  # px x ui between two groups, a hairline in its middle


def menu_items(st: BarState) -> list[tuple[str, str, str]]:
    """(key, label, icon), group after group (``MENU_GROUPS``)."""
    k = st.keys
    items = {key: (key, label, icon) for key, label, icon in (
        ("apps", "Open an app  ·  Ctrl+Space", "apps"),
        ("control_center", with_key("Control Center", "control_center", k), "control_center"),
        ("notification_center", with_key("Notification Center", "notification_center", k), "notification_center"),
        ("screenshot", with_key("Screenshot", "screenshot", k), "screenshot"),
        ("record", with_key("Stop recording" if st.recording else "Record screen", "record", k),
         "stop" if st.recording else "record"),
        ("rotate_left", "Rotate left", "rotate_left"),  # (#224: until then one switch, portrait / landscape)
        ("rotate_right", "Rotate right", "rotate"),
        ("mini", with_key("Mini mode", "mini", k), "mini"),
        ("gestures", "Gestures and keys", "dev_keyboard"),  # Settings > Input (v0.6 R22)
    )}
    hidden = {90: "rotate_right", 270: "rotate_left"}.get(st.turn)  # the way to upside down: not offered
    return [items[key] for group in MENU_GROUPS for key in group if key != hidden]


def menu_dividers(st: BarState) -> list[str]:
    """The items a divider comes before: each group's first but the first group's."""
    keys = [key for key, _l, _i in menu_items(st)]
    return [g[0] for g in MENU_GROUPS[1:] if g[0] in keys]


MENU_ROW, MENU_ROW_MIN = 36, 24  # row height at 100 %; a small phone gets lower rows (28 on the smallest, sideways)
MENU_FONT, MENU_FONT_SMALL = 13, 12
MENU_PAD, MENU_ICON = 6, 17  # px x ui: the box's edge to its rows; the icons' size
MENU_SIDE = 12  # from the box's edge to the first icon, and from the longest label to the other edge
MENU_LEFT = ("apps", "control_center", "notification_center", "gestures")  # two columns: the iPhone's places and help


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


def _without_key(label: str) -> str:
    return label.split("  ·  ")[0]


def menu_plan(lay: Layout, st: BarState) -> MenuPlan:
    """Every row inside the picture, at every size (#318: a sideways phone cut the menu off, with the row that turns
    it back). One column under the "⋯" where it fits; else two, the iPhone's places and help on the left,
    PhonyScreen's tools on the right, with lower rows and then smaller words where they must; a phone too narrow
    for two (upright) keeps one column, and a label that doesn't fit there leaves out its key."""
    ui, scr = lay.ui, lay.screen
    items = [(key, label) for key, label, _icon in menu_items(st)]
    pad, gap, margin = px(MENU_PAD, ui), px(MENU_DIVIDER, ui), px(6, ui)
    side, icon = px(MENU_SIDE, ui), max(12, round(MENU_ICON * ui))
    room_w, room_h = scr.w - 2 * margin, scr.h - 2 * margin
    fonts = [max(12, round(f * ui)) for f in (MENU_FONT, MENU_FONT_SMALL)]

    def widest(keys: list[str], fs: int, labels: Optional[dict[str, str]] = None) -> int:
        return max(style.measure(label, fs) for key, label in (labels or dict(items)).items() if key in keys)

    def rows_of(keys: list[str], x: int, w: int, y: int, row_h: int, starts: list[str]) -> dict[str, pygame.Rect]:
        out, top = {}, y + pad
        for key in keys:
            top += gap if key in starts else 0
            out[key] = pygame.Rect(x, top, w, row_h)
            top += row_h
        return out

    def place(w: int, side_room: int) -> int:  # under the "⋯", inside the picture
        return min(max(scr.left + side_room, bar_rects(lay, st)["more"].centerx - w // 2), scr.right - w - side_room)

    keys = [key for key, _label in items]
    starts = menu_dividers(st)
    y, row_h = scr.top + margin, px(MENU_ROW, ui)
    fixed = 2 * pad + gap * len(starts)
    tight = side - pad + icon + px(4, ui)  # the words, from the row's left edge, where room is short

    if fixed + row_h * len(keys) > room_h:
        left, right = [k for k in keys if k in MENU_LEFT], [k for k in keys if k not in MENU_LEFT]
        lines = max(len(left), len(right))
        low = min(row_h, (room_h - 2 * pad) // lines, (room_h - 2 * pad - gap) // len(left))
        short = {key: _without_key(label) for key, label in items}
        for fs, labels in ((fonts[0], dict(items)), (fonts[1], dict(items)), (fonts[1], short)):
            lw, rw = widest(left, fs, labels), widest(right, fs, labels)
            words = tight + (px(4, ui) if fs == fonts[0] else 0)
            need = 2 * pad + words + lw + words + rw + side - pad  # the two columns' rows side by side
            edge = margin if fs == fonts[0] else px(3, ui)
            spare = min(px(10, ui), scr.w - 2 * edge - need)  # between the left column's words and the right one's row
            if low < px(MENU_ROW_MIN, ui) or spare < px(1.5, ui):
                continue
            w = need + spare
            # clear of the picture's rounded corner (the box's own is round too), where there's room for it
            reach = max(4.0, min(lay.disp) * models.corner_fraction()) - px(12, ui)
            clear = reach - max(0.0, reach ** 2 - max(0.0, reach - margin) ** 2) ** 0.5 if reach > 0 else 0.0
            x = place(w, max(edge, min(math.ceil(clear), (scr.w - w) // 2)))
            split = x + pad + words + lw + spare
            rows = rows_of(left, x + pad, split - x - pad, y, low, ["gestures"])
            rows |= rows_of(right, split, x + w - pad - split, y, low, [])
            box = pygame.Rect(x, y, w, max(r.bottom for r in rows.values()) + pad - y)
            return MenuPlan(box, {k: rows[k] for k in keys}, labels, ["gestures"], fs, side - pad + icon / 2, words)
        row_h = min(row_h, (room_h - fixed) // len(keys))

    fs, icon_x, words = fonts[0], px(18, ui), px(38, ui)
    w = min(max(px(220, ui), 2 * pad + words + widest(keys, fs) + side - pad), room_w)
    if 2 * pad + words + widest(keys, fs) + side - pad > w:  # too narrow (upright, small): closer together, smaller words
        fs, icon_x, words = fonts[1], side - pad + icon / 2, tight
    room = w - pad - words - side
    labels = {k: t if style.measure(t, fs) <= room else _without_key(t) for k, t in items}
    x = place(w, margin)
    rows = rows_of(keys, x + pad, w - 2 * pad, y, row_h, starts)
    return MenuPlan(pygame.Rect(x, y, w, fixed + row_h * len(keys)), rows, labels, starts, fs, icon_x, words)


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
    for key, _label, icon in menu_items(st):
        r = rows[key]
        if hover == key:
            surf.blit(style.round_rect(r.w, r.h, px(8, ui), dark("PILL_HOVER")), r.topleft)
        color = dark("RED") if key == "record" and st.recording else dark("TEXT")
        style.blit_center(surf, style.icon(icon, max(12, round(MENU_ICON * ui)), color), (r.x + plan.icon_x, r.centery))
        img = style.text(plan.labels[key], plan.font, dark("TEXT"))
        surf.blit(img, (r.x + plan.text_x, r.centery - img.get_height() // 2))


def shape_rects(lay: Layout, screen_radius: float, bar: bool = True) -> list[tuple[int, int, int, int, int]]:
    """Window shape: rounded phone frame, pill and panel (x, y, w, h, corner diameter). ``bar`` False: the pill
    has faded away (pillfade.py), and its place lets clicks through to what is behind."""
    f, b = lay.frame, lay.bar
    out = [(f.x, f.y, f.w, f.h, max(8, int(2 * (screen_radius + lay.bz))))]
    if bar:
        out.append((b.x, b.y, b.w, b.h, b.h))
    if lay.panel is not None:
        p = lay.panel
        out.append((p.x, p.y, p.w, p.h, px(44, lay.ui)))
    return out
