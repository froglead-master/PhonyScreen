"""The window around the phone: where the phone, the rail and the settings panel go, and the rail
itself (owner's pick from the v0.1.0 mockups, "Bar B", with refinements).

- Portrait: the rail stands to the RIGHT of the phone; landscape: it lies ABOVE it.
- Always shown: minimize, close, Home, App Switcher, screenshot, record, battery, settings, "⋯".
  The passcode keypad button shows only while the phone is locked. Rotate lives in the "⋯" menu.
- The resize grip (⤡) at the end of the rail resizes the window (sizing.py does the snapping).
- Empty rail space moves the window.
- The settings panel (panel.py) opens beside the phone (portrait: right of the rail).

All sizes are physical pixels (the viewer is per-monitor DPI aware); ``ui`` is Windows' scaling
(1.0 = 100 %), so the chrome is as big as other apps' at any scaling.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import pygame

from phonyscreen import style

RAIL_W = 48  # rail thickness at 100 % scaling
GAP = 8  # between the phone, the rail and the panel
PANEL_W = 440  # settings panel width at 100 % scaling
BUTTON = 36  # largest rail button
DIVIDER = 9
BATTERY_LONG = (40, 58)  # room the battery takes along the rail (portrait, landscape)
SPACER_MIN = 14

TIPS = {
    "home": "Home  ·  F1", "switcher": "App Switcher  ·  F4", "keypad": "Passcode keypad",
    "screenshot": "Screenshot  ·  F5", "record": "Record screen and sound  ·  F6",
    "record_stop": "Stop recording  ·  F6", "settings": "Settings", "more": "More",
    "grip": "Drag to resize", "minimize": "Minimize", "close": "Close", "battery": "iPhone battery",
}
MENU_ITEMS = (("rotate", "Rotate"), ("lock", "Lock iPhone  ·  F2"))


@dataclass
class Layout:
    disp: tuple[int, int]  # phone picture
    bz: int  # frame around it
    ui: float
    panel_open: bool
    portrait: bool = True
    y0: int = 0  # top of the phone frame
    frame: pygame.Rect = field(default_factory=lambda: pygame.Rect(0, 0, 0, 0))
    rail: pygame.Rect = field(default_factory=lambda: pygame.Rect(0, 0, 0, 0))
    panel: Optional[pygame.Rect] = None
    size: tuple[int, int] = (0, 0)

    @property
    def screen(self) -> pygame.Rect:
        """The phone picture in window coordinates."""
        return pygame.Rect(self.frame.x + self.bz, self.frame.y + self.bz, *self.disp)


def px(v: float, ui: float) -> int:
    return max(1, round(v * ui))


def compute(disp: tuple[int, int], bz: int, ui: float, panel_open: bool = False) -> Layout:
    lay = Layout(disp, bz, ui, panel_open, portrait=disp[1] >= disp[0])
    fw, fh = disp[0] + 2 * bz, disp[1] + 2 * bz
    rail_w, gap, panel_w = px(RAIL_W, ui), px(GAP, ui), px(PANEL_W, ui)
    if lay.portrait:
        lay.y0 = 0
        lay.frame = pygame.Rect(0, 0, fw, fh)
        lay.rail = pygame.Rect(fw + gap, 0, rail_w, fh)
        right = lay.rail.right
        height = fh
        if panel_open:
            lay.panel = pygame.Rect(right + gap, 0, panel_w, fh)
            right = lay.panel.right
        lay.size = (right, height)
    else:
        lay.y0 = rail_w + gap
        lay.rail = pygame.Rect(0, 0, fw, rail_w)
        lay.frame = pygame.Rect(0, lay.y0, fw, fh)
        right, height = fw, lay.y0 + fh
        if panel_open:
            lay.panel = pygame.Rect(fw + gap, 0, panel_w, height)
            right = lay.panel.right
        lay.size = (right, height)
    return lay


def chrome_extent(ui: float, portrait: bool, panel_open: bool = False) -> tuple[int, int]:
    """Extra (width, height) the chrome adds to the phone frame."""
    rail_w, gap = px(RAIL_W, ui), px(GAP, ui)
    w = (gap + rail_w) if portrait else 0
    h = 0 if portrait else rail_w + gap
    if panel_open:
        w += gap + px(PANEL_W, ui)
    return w, h


# -- the rail ------------------------------------------------------------------------------------
@dataclass
class RailState:
    locked: bool = False  # phone asleep / locked: show the keypad button
    keypad_on: bool = False
    settings_on: bool = False
    menu_on: bool = False
    recording: bool = False
    battery: Optional[tuple[int, bool]] = None  # (percent, charging)
    hover: Optional[str] = None


def rail_items(lay: Layout, st: RailState) -> list[str]:
    phone = ["home", "switcher"] + (["keypad"] if st.locked else [])
    tools = ["screenshot", "record"]
    tail = ["battery", "settings", "more", "grip"]
    if lay.portrait:
        return ["close", "minimize", "|"] + phone + ["|"] + tools + ["~"] + tail
    return phone + ["|"] + tools + ["~"] + tail + ["|", "minimize", "close"]


def rail_rects(lay: Layout, st: RailState) -> dict[str, pygame.Rect]:
    """Hit rectangles of the rail's items (window coordinates); "~" is the empty drag area."""
    items = rail_items(lay, st)
    r, ui = lay.rail, lay.ui
    pad = px(6, ui)
    length = (r.h if lay.portrait else r.w) - 2 * pad
    n_btn = sum(1 for i in items if i not in ("|", "~", "battery"))
    fixed = (items.count("|") * px(DIVIDER, ui) + px(BATTERY_LONG[0 if lay.portrait else 1], ui)
             + px(SPACER_MIN, ui))
    b = max(px(20, ui), min(px(BUTTON, ui), (length - fixed) // max(1, n_btn)))
    sizes = {"|": px(DIVIDER, ui), "battery": px(BATTERY_LONG[0 if lay.portrait else 1], ui)}
    used = sum(sizes.get(i, b) for i in items if i != "~")
    spacer = max(0, length - used)
    out: dict[str, pygame.Rect] = {}
    pos = pad
    thick = r.w if lay.portrait else r.h
    for i in items:
        n = spacer if i == "~" else sizes.get(i, b)
        if i != "|":
            if lay.portrait:
                out[i] = pygame.Rect(r.x + (thick - (b if i not in ("~", "battery") else thick)) // 2,
                                     r.y + pos, b if i not in ("~", "battery") else thick, n)
            else:
                out[i] = pygame.Rect(r.x + pos, r.y + (thick - (b if i not in ("~", "battery") else thick)) // 2,
                                     n, b if i not in ("~", "battery") else thick)
        pos += n
    return out


def rail_hit(lay: Layout, st: RailState, pos: tuple[int, int]) -> Optional[str]:
    """What the press at ``pos`` is on: an item name, "drag" for empty rail, or None (not the rail)."""
    if not lay.rail.collidepoint(pos):
        return None
    for name, rect in rail_rects(lay, st).items():
        if rect.collidepoint(pos):
            return "drag" if name in ("~", "battery") else name
    return "drag"


def draw_rail(surf: pygame.Surface, lay: Layout, st: RailState) -> None:
    r, ui = lay.rail, lay.ui
    radius = min(r.w, r.h) / 2.6
    surf.blit(style.round_rect(r.w, r.h, radius, style.PILL), r.topleft)
    surf.blit(style.round_rect(r.w, r.h, radius, style.PANEL_EDGE, 1), r.topleft)
    rects = rail_rects(lay, st)
    items = rail_items(lay, st)
    # dividers sit between the rects; draw them where an item list has "|"
    pos = None
    for name in items:
        if name == "|" and pos is not None:
            if lay.portrait:
                y = pos + px(DIVIDER, ui) // 2
                pygame.draw.line(surf, style.HAIRLINE, (r.x + px(12, ui), y), (r.right - px(12, ui), y), max(1, round(ui)))
            else:
                x = pos + px(DIVIDER, ui) // 2
                pygame.draw.line(surf, style.HAIRLINE, (x, r.y + px(12, ui)), (x, r.bottom - px(12, ui)), max(1, round(ui)))
            pos += px(DIVIDER, ui)
            continue
        rect = rects.get(name)
        if rect is None:
            continue
        pos = rect.bottom if lay.portrait else rect.right
        if name == "~":
            continue
        if name == "battery":
            _draw_battery(surf, rect, st.battery, lay.portrait, ui)
            continue
        active = ((name == "keypad" and st.keypad_on) or (name == "settings" and st.settings_on)
                  or (name == "more" and st.menu_on))
        hovered = st.hover == name
        bg = None
        if hovered:
            bg = style.CLOSE_HOVER if name == "close" else style.PILL_HOVER
        elif active:
            bg = style.PILL_ACTIVE
        if name == "record" and st.recording:
            bg = (90, 24, 24) if not hovered else (120, 32, 32)
        if bg:
            d = min(rect.w, rect.h) - px(4, ui)
            surf.blit(style.round_rect(d, d, d * 0.3, bg), (rect.centerx - d // 2, rect.centery - d // 2))
        icon = "stop" if (name == "record" and st.recording) else name
        color = style.RED if (name == "record" and st.recording) else style.TEXT
        size = max(12, round(min(rect.w, rect.h) * 0.5))
        style.blit_center(surf, style.icon(icon, size, color), rect.center)


def _draw_battery(surf: pygame.Surface, rect: pygame.Rect, battery: Optional[tuple[int, bool]], portrait: bool,
                  ui: float) -> None:
    level, charging = battery if battery else (None, False)
    fs = max(10, round(11 * ui))
    label = style.text(f"{level}%" if level is not None else "–", fs, style.MUTED if level is None else style.TEXT)
    gw, gh = px(22, ui), px(11, ui)  # glyph, lying down
    glyph = pygame.Surface((gw + px(3, ui), gh), pygame.SRCALPHA)
    glyph.blit(style.round_rect(gw, gh, gh * 0.32, (154, 154, 162), max(1.2, 1.3 * ui)), (0, 0))
    pygame.draw.rect(glyph, (154, 154, 162), pygame.Rect(gw, gh // 3, px(2, ui), gh - 2 * (gh // 3)),
                     border_radius=max(1, px(1, ui)))
    if level is not None:
        color = style.GREEN if charging else (style.RED if level <= 20 else (235, 235, 240))
        inner_w = max(1, round((gw - px(5, ui)) * max(0, min(100, level)) / 100))
        glyph.blit(style.round_rect(inner_w, gh - px(5, ui), max(1, gh * 0.18), color), (px(2.5, ui), px(2.5, ui)))
    if portrait:
        total = glyph.get_height() + px(3, ui) + label.get_height()
        y = rect.centery - total // 2
        surf.blit(glyph, (rect.centerx - glyph.get_width() // 2, y))
        surf.blit(label, (rect.centerx - label.get_width() // 2, y + glyph.get_height() + px(3, ui)))
    else:
        total = glyph.get_width() + px(4, ui) + label.get_width()
        x = rect.centerx - total // 2
        surf.blit(glyph, (x, rect.centery - glyph.get_height() // 2))
        surf.blit(label, (x + glyph.get_width() + px(4, ui), rect.centery - label.get_height() // 2))


def tip_for(name: str, st: RailState) -> Optional[str]:
    if name == "record" and st.recording:
        return TIPS["record_stop"]
    return TIPS.get(name)


def draw_tip(surf: pygame.Surface, lay: Layout, st: RailState) -> None:
    """Tooltip for the hovered rail item, over the phone next to it (inside the window shape)."""
    if not st.hover or st.menu_on:
        return
    text = tip_for(st.hover, st)
    rect = rail_rects(lay, st).get(st.hover)
    if not text or rect is None:
        return
    img = style.toast(text, max(12, round(12 * lay.ui)), bg=(18, 18, 20, 235))
    scr = lay.screen
    if lay.portrait:
        x = scr.right - img.get_width() - px(8, lay.ui)
        y = min(max(scr.top + px(40, lay.ui), rect.centery - img.get_height() // 2), scr.bottom - img.get_height() - px(30, lay.ui))
    else:
        x = min(max(scr.left + px(30, lay.ui), rect.centerx - img.get_width() // 2), scr.right - img.get_width() - px(30, lay.ui))
        y = scr.top + px(8, lay.ui)
    surf.blit(img, (x, y))


# -- the "⋯" menu --------------------------------------------------------------------------------
def menu_rects(lay: Layout, st: RailState) -> tuple[pygame.Rect, dict[str, pygame.Rect]]:
    ui = lay.ui
    more = rail_rects(lay, st)["more"]
    row_h, w = px(36, ui), px(190, ui)
    h = row_h * len(MENU_ITEMS) + px(12, ui)
    scr = lay.screen
    if lay.portrait:  # opens to the left of the rail, over the phone
        x = scr.right - w - px(6, ui)
        y = min(max(scr.top + px(8, ui), more.bottom - h), scr.bottom - h - px(8, ui))
    else:  # drops down from the top bar
        x = min(max(scr.left + px(8, ui), more.right - w), scr.right - w - px(8, ui))
        y = scr.top + px(6, ui)
    box = pygame.Rect(x, y, w, h)
    rows = {key: pygame.Rect(x + px(6, ui), y + px(6, ui) + i * row_h, w - px(12, ui), row_h)
            for i, (key, _label) in enumerate(MENU_ITEMS)}
    return box, rows


def menu_hit(lay: Layout, st: RailState, pos: tuple[int, int]) -> Optional[str]:
    box, rows = menu_rects(lay, st)
    for key, r in rows.items():
        if r.collidepoint(pos):
            return key
    return "box" if box.collidepoint(pos) else None


def draw_menu(surf: pygame.Surface, lay: Layout, st: RailState, hover: Optional[str] = None) -> None:
    box, rows = menu_rects(lay, st)
    ui = lay.ui
    surf.blit(style.round_rect(box.w, box.h, px(12, ui), (34, 34, 38, 248)), box.topleft)
    surf.blit(style.round_rect(box.w, box.h, px(12, ui), style.PANEL_EDGE, 1), box.topleft)
    fs = max(12, round(13 * ui))
    for key, label in MENU_ITEMS:
        r = rows[key]
        if hover == key:
            surf.blit(style.round_rect(r.w, r.h, px(8, ui), style.PILL_HOVER), r.topleft)
        isz = max(12, round(16 * ui))
        style.blit_center(surf, style.icon("rotate" if key == "rotate" else "lock", isz, style.TEXT),
                          (r.x + px(18, ui), r.centery))
        img = style.text(label, fs, style.TEXT)
        surf.blit(img, (r.x + px(36, ui), r.centery - img.get_height() // 2))


def shape_rects(lay: Layout, screen_radius: float) -> list[tuple[int, int, int, int, int]]:
    """Window shape: rounded phone frame, rail and panel (x, y, w, h, corner diameter)."""
    f = lay.frame
    out = [(f.x, f.y, f.w, f.h, max(8, int(2 * (screen_radius + lay.bz))))]
    r = lay.rail
    out.append((r.x, r.y, r.w, r.h, int(2 * min(r.w, r.h) / 2.6)))
    if lay.panel is not None:
        p = lay.panel
        out.append((p.x, p.y, p.w, p.h, px(44, lay.ui)))
    return out
