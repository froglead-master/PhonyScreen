"""The settings side panel (owner's pick "Settings B"): opens beside the phone so the phone stays
live while a setting changes. Categories at the left with the connection status under them; the
content scrolls when the window is short (small phone size on a laptop at 150 %).

``SettingsPanel.handle_*`` return actions for the viewer: ("set", key, value), ("button", name).
Coordinates are window pixels; ``ui`` is Windows' scaling.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import pygame

from phonyscreen import style

NAV_W = 132
# the gesture and key lists have a page of their own: on Touch they buried the two sliders (owner 2026-12-10)
PAGES = ("General", "Touch", "Shortcuts", "Sound", "Window", "Connection", "About")
SIZE_OPTIONS = (("small", "Small"), ("medium", "Medium"), ("large", "Large"), ("actual", "Actual"))
GESTURES = (
    ("Swipe up from below the screen", "Home"),
    ("… and hold before letting go", "App Switcher"),
    ("Two fingers up at the bottom", "Home"),
    ("Swipe right", "Back"),
    ("Right-click", "Home"),
    ("Middle-click", "Lock / wake"),
    ("Ctrl + wheel, or pinch", "Zoom"),
    ("Ctrl + C, Ctrl + V", "Copy, paste"),
)
KEYS = (
    ("F1", "Home"),
    ("F2", "Lock / wake"),
    ("F4", "App Switcher"),
    ("F5, F6", "Screenshot, record"),
    ("F7", "Mini mode"),
    ("F8", "Spotlight search"),
    ("F9", "Siri"),
    ("F10", "iPhone's own screenshot"),
    ("F11, F12", "iPhone volume down, up"),
    ("Media keys", "Play / pause, next, previous"),
)


@dataclass
class Row:
    kind: str  # slider, toggle, seg, info, header, gesture, button, note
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


def speed_text(row: Row, v: float) -> str:
    """A speed slider's value next to its label: "Normal", or how much faster / slower ("1.5×", "0.8×")."""
    assert row.normal is not None
    f = (v + row.offset) / max(1e-6, row.normal + row.offset)
    return "Normal" if abs(f - 1) < 0.05 else f"{f:.1f}×".replace(".0×", "×")


def page_rows(page: str, info: dict[str, Any]) -> list[Row]:
    if page == "General":
        return [
            Row("seg", "size_mode", "Phone size",
                options=tuple((k, label, k != "actual" or bool(info.get("actual_ok"))) for k, label in SIZE_OPTIONS)),
            Row("note", hint=("Sizes use an exact fraction of the iPhone's pixels when one is close, so text "
                              "stays crisp." + ("" if info.get("actual_ok") else
                                                " Actual size needs a monitor that reports its size."))),
            Row("header", label="Clipboard and screenshots"),
            Row("toggle", "clipboard", "Share clipboard", "Copy on one, paste on the other: text and pictures."),
            Row("button", "open_captures", "Open screenshots folder", info.get("captures", "")),
        ]
    if page == "Touch":
        return [
            Row("slider", "scroll", "Scroll speed", "Touchpad and mouse wheel.", 0.0, 1.0, 0.05, normal=0.45, offset=0.5),
            Row("slider", "pinch_speed", "Zoom speed", "Touchpad pinch and Ctrl + wheel.", 0.1, 0.9, 0.05, normal=0.5),
        ]
    if page == "Shortcuts":
        return [
            Row("header", label="Gestures"),
            *[Row("gesture", label=a, value=b) for a, b in GESTURES],
            Row("header", label="Keys"),
            *[Row("gesture", label=a, value=b) for a, b in KEYS],
        ]
    if page == "Sound":
        return [
            Row("toggle", "sound", "Sound on this PC", "The iPhone's sound plays here."),
            Row("toggle", "mute_phone", "Mute iPhone speaker", "While its sound plays on this PC."),
        ]
    if page == "Window":
        return [
            Row("seg", "theme", "Theme", options=(("system", "Auto", True), ("dark", "Dark", True),
                                                  ("light", "Light", True))),
            Row("note", hint="Auto follows Windows' light or dark mode."),
            Row("toggle", "on_top", "Keep PhonyScreen on top"),
            Row("toggle", "stats", "Show stats", "Frame rate and delay over the picture (F3)."),
            Row("header", label="Mini mode"),
            Row("slider", "mini_size", "Size", "Share of the screen's height. Turn mini mode on with F7, or in the ··· menu.",
                0.25, 0.60, 0.05),
            Row("toggle", "mini_snap", "Snap to a corner", "Drop it anywhere: it moves to the nearest corner."),
            Row("header", label="Tray and startup"),
            Row("toggle", "close_to_tray", "Close button hides it in the tray",
                "It stays connected next to the clock; Win + Shift + I shows it. Quit from the tray icon's menu "
                "or with Alt+F4."),
            Row("seg", "tray_effect", "Animation into the tray",
                options=tuple((k, label, bool(info.get("close_to_tray", True))) for k, label in
                              (("off", "Off"), ("scale", "Scale"), ("genie", "Genie")))),
            Row("toggle", "tray_pause", "Pause while hidden in the tray",
                "No picture or sound comes from the iPhone while PhonyScreen is hidden, so its camera and "
                "speaker work as usual. It stays connected and is back in a moment."),
            Row("toggle", "autostart", "Start when you log in", info.get("autostart_hint", "")),
        ]
    if page == "About":
        rows = [Row("info", label="Version", value=f"PhonyScreen {info.get('version', '')}"),
                Row("button", "check_updates", "Check for updates", info.get("update_status", ""))]
        if info.get("update_available"):
            notes = info.get("update_notes") or ()
            if notes:
                rows.append(Row("header", label=f"What's new in {info['update_available']}"))
                rows += [Row("note", hint="· " + n) for n in notes]
            rows.append(Row("button", "install_update", f"Install {info['update_available']}",
                            "PhonyScreen closes and opens the new version. The current one is kept, "
                            "and comes back by itself if the new one doesn't start."))
            rows.append(Row("button", "release_notes", "Release notes on GitHub"))
        rows += [Row("toggle", "auto_update", "Check for updates automatically",
                     "About once a day. Nothing is installed without your click."),
                 Row("note", hint="GPL-3.0 · github.com/froglead-master/PhonyScreen")]
        return rows
    return [Row("info", label=k, value=v) for k, v in info.get("connection", [])]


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

    # -- drawing -------------------------------------------------------------------------------
    def draw(self, surf: pygame.Surface, rect: pygame.Rect, ui: float, settings: dict, info: dict[str, Any]) -> None:
        def p(v: float) -> int:
            return max(1, round(v * ui))

        self._hits, self._sliders = {}, {}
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
            img = style.text(name, fs, style.active_on() if sel else style.TEXT_SOFT)
            surf.blit(img, (r.x + p(10), r.centery - img.get_height() // 2))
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
        head = style.text(self.page, max(16, round(19 * ui)), style.TEXT, "semibold")
        rows = page_rows(self.page, info)
        # lay out once to know the height, then clamp the scroll
        total = p(20) + head.get_height() + p(14) + sum(self._row_h(r, ui, cw) for r in rows) + p(16)
        self._content_h = total
        self.scroll = max(0.0, min(self.scroll, max(0, total - content.h)))
        oy = -int(self.scroll)
        canvas.blit(head, (cx, oy + p(20)))
        y = oy + p(20) + head.get_height() + p(14)
        for row in rows:
            h = self._row_h(row, ui, cw)
            self._draw_row(canvas, content, row, cx, y, cw, h, ui, settings, info)
            y += h
        surf.blit(canvas, content.topleft)
        if total > content.h:  # scroll indicator
            bar_h = max(p(24), content.h * content.h // total)
            by = content.y + int((content.h - bar_h) * self.scroll / max(1, total - content.h))
            surf.blit(style.round_rect(p(4), bar_h, p(2), style.SCROLLBAR), (content.right - p(7), by))

    def _row_h(self, row: Row, ui: float, cw: int) -> int:
        def p(v: float) -> int:
            return max(1, round(v * ui))

        small = max(11, round(11.5 * ui))
        fs = max(12, round(13.5 * ui))
        hint_lines = len(style.wrap(row.hint, small, cw - (p(56) if row.kind == "toggle" else 0))) if row.hint else 0
        hint_h = hint_lines * (small + p(5))
        extra = 0
        if row.kind == "toggle":  # a label too long for the room beside the switch wraps
            extra = (len(style.wrap(row.label, fs, cw - p(56))) - 1) * (fs + p(6))
        return {
            "slider": p(48) + hint_h + (p(8) if hint_h else 0) + (small + p(6) if row.normal is not None else 0),
            "toggle": p(34) + extra + hint_h + p(8),
            "seg": p(64),
            "note": hint_h + p(12),
            "header": p(34),
            "gesture": p(28),
            "info": p(28),
            "button": p(44) + hint_h,
        }.get(row.kind, p(30))

    def _draw_row(self, s: pygame.Surface, content: pygame.Rect, row: Row, x: int, y: int, w: int, h: int, ui: float,
                  settings: dict, info: dict[str, Any]) -> None:
        def p(v: float) -> int:
            return max(1, round(v * ui))

        fs, small = max(12, round(13.5 * ui)), max(11, round(11.5 * ui))

        def hit(key: str, r: pygame.Rect) -> None:  # canvas rect -> window rect, if visible
            wr = r.move(content.x, content.y)
            if wr.clip(content).h > 0:
                self._hits[key] = wr.clip(content)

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
            frac = (v - row.lo) / (row.hi - row.lo) if row.hi > row.lo else 0
            track = pygame.Rect(x, ty, w, p(4))
            s.blit(style.round_rect(track.w, track.h, track.h / 2, style.TRACK), track.topleft)
            fw = max(track.h, int(track.w * frac))
            s.blit(style.round_rect(fw, track.h, track.h / 2, style.ACCENT), track.topleft)
            if row.normal is not None:  # a tick at normal speed, "Slower" / "Faster" at the ends
                nx = track.x + int(track.w * (row.normal - row.lo) / (row.hi - row.lo))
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
            on = bool(settings.get(row.key))
            ly = y + p(6)
            for line in style.wrap(row.label, fs, w - p(56)):  # never under the switch
                label = style.text(line, fs, style.TEXT)
                s.blit(label, (x, ly))
                ly += fs + p(6)
            ly -= fs + p(6)
            th, tw = p(24), p(42)
            t = pygame.Rect(x + w - tw, y + p(4), tw, th)
            s.blit(style.round_rect(tw, th, th / 2, style.GREEN if on else style.CONTROL_OFF), t.topleft)
            kd = th - p(4)
            kx = t.right - p(2) - kd / 2 if on else t.left + p(2) + kd / 2
            style.blit_center(s, style.circle(kd + p(2), (0, 0, 0, 70)), (kx, t.centery + 1))
            style.blit_center(s, style.circle(kd, style.ON_ACCENT), (kx, t.centery))
            hit("toggle:" + row.key, pygame.Rect(x, y, w, p(34)))
            if row.hint:
                hint_at(ly + label.get_height() + p(4), w - p(56))
        elif row.kind == "seg":
            s.blit(style.text(row.label, fs, style.TEXT), (x, y + p(2)))
            bar = pygame.Rect(x, y + p(26), w, p(32))
            s.blit(style.round_rect(bar.w, bar.h, p(9), style.SEG_BG), bar.topleft)
            n = max(1, len(row.options))
            cur = str(settings.get(row.key, ""))
            for i, (key, label, enabled) in enumerate(row.options):
                r = pygame.Rect(bar.x + p(3) + i * (bar.w - p(6)) // n, bar.y + p(3), (bar.w - p(6)) // n - p(2), bar.h - p(6))
                hit_key = f"seg:{row.key}:{key}"
                if key == cur:
                    s.blit(style.round_rect(r.w, r.h, p(7), style.ACCENT), r.topleft)
                elif self.hover == hit_key and enabled:
                    s.blit(style.round_rect(r.w, r.h, p(7), style.PILL_HOVER), r.topleft)
                color = style.ON_ACCENT if key == cur else (style.TEXT_SOFT if enabled else style.TEXT_OFF)
                img = style.text(label, max(11, round(12.5 * ui)), color, "semibold" if key == cur else "regular")
                style.blit_center(s, img, r.center)
                if enabled:
                    hit(hit_key, r)
        elif row.kind == "note":
            hint_at(y + p(2), w)
        elif row.kind == "header":
            img = style.text(row.label.upper(), max(10, round(11 * ui)), style.MUTED, "semibold")
            s.blit(img, (x, y + p(14)))
        elif row.kind in ("gesture", "info"):
            a = style.text(row.label, max(11, round(12.5 * ui)), style.TEXT if row.kind == "gesture" else style.MUTED)
            b = style.text(row.value, max(11, round(12.5 * ui)), style.MUTED if row.kind == "gesture" else style.TEXT)
            s.blit(a, (x, y + (p(28) - a.get_height()) // 2))
            s.blit(b, (x + w - b.get_width(), y + (p(28) - b.get_height()) // 2))
            pygame.draw.line(s, style.ROW_LINE, (x, y + p(28) - 1), (x + w, y + p(28) - 1))
        elif row.kind == "button":
            r = pygame.Rect(x, y + p(4), w, p(34))
            hov = self.hover == "button:" + row.key
            primary = row.key == "install_update"
            bg = (style.ACCENT_HOVER if hov else style.ACCENT) if primary else (style.PILL_HOVER if hov else style.BUTTON)
            s.blit(style.round_rect(r.w, r.h, p(9), bg), r.topleft)
            folder = row.key == "open_captures"
            if folder:
                style.blit_center(s, style.icon("folder", p(16), style.TEXT), (r.x + p(18), r.centery))
            img = style.text(row.label, fs, style.ON_ACCENT if primary else style.TEXT, "semibold" if primary else "regular")
            s.blit(img, (r.x + (p(34) if folder else p(14)), r.centery - img.get_height() // 2))
            hit("button:" + row.key, r)
            if row.hint:
                hint_at(r.bottom + p(4), w)

    # -- input ---------------------------------------------------------------------------------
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
        frac = max(0.0, min(1.0, (x - track.x) / max(1, track.w)))
        v = row.lo + frac * (row.hi - row.lo)
        return round(round(v / row.step) * row.step, 2)

    def press(self, pos: tuple[int, int]) -> list[tuple]:
        key = self.hit(pos)
        if key is None:
            return []
        kind, _, name = key.partition(":")
        if kind == "page":
            self.page, self.scroll = name, 0.0
            return []
        if kind == "toggle":
            return [("toggle", name)]
        if kind == "seg":
            row_key, _, option = name.partition(":")
            return [("set", row_key, option)]
        if kind == "button":
            return [("button", name)]
        if kind == "slider":
            self.dragging = name
            v = self._slider_value(name, pos[0])
            return [("set", name, v)] if v is not None else []
        return []

    def motion(self, pos: tuple[int, int], held: bool) -> list[tuple]:
        self.hover = self.hit(pos)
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
