"""The Photos panel (v0.3, owner's pick "A": beside the phone, like Settings, so the phone stays live).

The camera roll newest first, by month, four thumbnails a row; tabs All / Videos / Screenshots. Click
selects (Ctrl adds, Shift a range), a drag out of the panel copies the selection to wherever it lands
(``dragout``), "Save to Pictures" copies it to Pictures\\iPhone. HEIC photos become JPG on the way out
unless Settings says to keep the originals.

``PhotoPanel.press`` / ``motion`` / ``release`` return actions for the viewer: ("drag", items),
("save", items), ("retry",). Coordinates are window pixels; ``ui`` is Windows' scaling.
"""

from __future__ import annotations

import dataclasses
import time
from typing import Any, Callable, Optional

import pygame

from phonyscreen import photos, segmented, style, uianim

TABS = (("all", "All"), ("videos", "Videos"), ("screenshots", "Screenshots"))
PER_ROW = 4
DRAG_PX = 6  # a press that moves this far (x ui) on a tile becomes a drag out of the window


def tab_items(items: list[photos.Item], tab: str) -> list[photos.Item]:
    if tab == "videos":
        return [it for it in items if it.kind == "video"]
    if tab == "screenshots":
        return [it for it in items if it.kind == "screenshot"]
    return items


def counts_text(items: list[photos.Item]) -> str:
    vids = sum(1 for it in items if it.kind == "video")
    pics = len(items) - vids
    parts = [f"{pics:,} photo{'s' if pics != 1 else ''}"] if pics or not vids else []
    if vids:
        parts.append(f"{vids:,} video{'s' if vids != 1 else ''}")
    return " · ".join(parts)


def duration_text(sec: Optional[float]) -> str:
    if sec is None:
        return ""
    s = int(round(sec))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def select(selected: list[str], anchor: Optional[int], order: list[str], index: int, ctrl: bool,
           shift: bool) -> tuple[list[str], Optional[int]]:
    """Explorer's selection rules: click = only this one, Ctrl = toggle it, Shift = the range from the anchor."""
    path = order[index]
    if shift and anchor is not None and 0 <= anchor < len(order):
        lo, hi = sorted((anchor, index))
        rng = order[lo:hi + 1]
        if ctrl:
            return list(dict.fromkeys(selected + rng)), anchor
        return rng, anchor
    if ctrl:
        return ([p for p in selected if p != path] if path in selected else selected + [path]), index
    return [path], index


@dataclasses.dataclass
class _Row:
    y: int
    h: int
    month: str = ""
    items: tuple = ()
    first: int = 0  # index of items[0] in the tab's list


@dataclasses.dataclass
class PhotoPanel:
    tab: str = "all"
    scroll: float = 0.0
    hover: Optional[str] = None
    selected: list = dataclasses.field(default_factory=list)  # paths, in the order picked
    anchor: Optional[int] = None
    _hits: dict = dataclasses.field(default_factory=dict)
    _rows: list = dataclasses.field(default_factory=list)
    _layout_key: tuple = ()
    _grid: pygame.Rect = dataclasses.field(default_factory=lambda: pygame.Rect(0, 0, 0, 0))
    _content_h: int = 0
    _tile: int = 0
    _gap: int = 0
    _shown: list = dataclasses.field(default_factory=list)  # the tab's items
    _press: Optional[tuple] = None  # (pos, index, was selected, ctrl, shift)
    _dragged: bool = False
    _thumb_cache: dict = dataclasses.field(default_factory=dict)  # (path, px) -> Surface
    # the tabs' thumb in motion (roadmap 10b; segmented.py, as Settings' choices)
    clock: Callable[[], float] = time.perf_counter
    anim_enabled: Callable[[], bool] = lambda: True
    tab_glide: Optional[segmented.Glide] = None
    tab_pressing: Optional[int] = None  # the tab held down (changes on release over the tabs)
    _tab_bar: Optional[tuple] = None  # (track's rect, words, keys, ui, area)
    _tab_press_x: int = 0
    pressed_key: Optional[str] = None  # Save / Try again held down: drawn dimmed, acts on release (roadmap 10b)
    pressed_off: bool = False
    # thumbnails fading in as they arrive (roadmap 10b): a tile drawn grey last time and with its picture now
    arrived: dict = dataclasses.field(default_factory=dict)  # path -> [time it arrived, its grey rect, its grey picture]
    _waiting: set = dataclasses.field(default_factory=set)  # paths drawn grey (still loading) in the last drawing
    _tile_at: dict = dataclasses.field(default_factory=dict)  # path -> its tile's window rect (the visible part)

    # ---- layout
    def _layout(self, items: list[photos.Item], width: int, ui: float, version: int) -> None:
        key = (self.tab, width, round(ui * 100), version, len(items))
        if key == self._layout_key:
            return
        self._layout_key = key
        self._shown = tab_items(items, self.tab)
        self._gap = max(2, round(3 * ui))
        self._tile = (width - (PER_ROW - 1) * self._gap) // PER_ROW
        head_h = max(26, round(30 * ui))
        rows: list[_Row] = []
        y = 0
        index = 0
        for month, group in photos.months(self._shown):
            rows.append(_Row(y, head_h, month=month))
            y += head_h
            for k in range(0, len(group), PER_ROW):
                chunk = tuple(group[k:k + PER_ROW])
                rows.append(_Row(y, self._tile + self._gap, items=chunk, first=index))
                index += len(chunk)
                y += self._tile + self._gap
            y += max(4, round(6 * ui))
        self._rows = rows
        self._content_h = y
        keep = {it.path for it in self._shown}
        self.selected = [p for p in self.selected if p in keep]

    def selection(self) -> list[photos.Item]:
        by_path = {it.path: it for it in self._shown}
        return [by_path[p] for p in self.selected if p in by_path]

    def visible(self, ahead: int = 2) -> list[photos.Item]:
        """Items on screen now, then a couple of rows below and above (for the thumbnail queue)."""
        top, bottom = self.scroll, self.scroll + self._grid.h
        on, near = [], []
        pad = ahead * (self._tile + self._gap)
        for r in self._rows:
            if not r.items:
                continue
            if r.y + r.h >= top and r.y <= bottom:
                on.extend(r.items)
            elif r.y + r.h >= top - pad and r.y <= bottom + pad:
                near.extend(r.items)
        return on + near

    # ---- drawing
    def _thumb(self, item: photos.Item, thumbs: Optional[photos.Thumbs], px: int) -> Optional[pygame.Surface]:
        if thumbs is None:
            return None
        key = (item.path, px)
        surf = self._thumb_cache.get(key)
        if surf is not None:
            return surf
        th = thumbs.done.get(item.path)
        if th is None:
            return None
        img = pygame.image.frombuffer(th.rgb, (th.w, th.h), "RGB")
        s = px / min(th.w, th.h)  # cover the square
        w, h = max(px, round(th.w * s)), max(px, round(th.h * s))
        big = pygame.transform.smoothscale(img, (w, h))
        surf = big.subsurface(pygame.Rect((w - px) // 2, (h - px) // 2, px, px)).copy()
        if len(self._thumb_cache) > 600:
            self._thumb_cache.clear()
        self._thumb_cache[key] = surf
        return surf

    def draw(self, surf: pygame.Surface, rect: pygame.Rect, ui: float, lib: Optional[photos.Library],
             thumbs: Optional[photos.Thumbs], info: dict[str, Any]) -> None:
        def p(v: float) -> int:
            return max(1, round(v * ui))

        self._hits = {}
        radius = p(22)
        surf.blit(style.round_rect(rect.w, rect.h, radius, style.PANEL), rect.topleft)
        surf.blit(style.round_rect(rect.w, rect.h, radius, style.PANEL_EDGE, 1), rect.topleft)
        fs, small = max(12, round(13 * ui)), max(11, round(11.5 * ui))
        pad = p(18)
        x0, inner_w = rect.x + pad, rect.w - 2 * pad
        title = style.text("Photos", max(16, round(19 * ui)), style.TEXT, "semibold")
        surf.blit(title, (x0, rect.y + p(18)))
        items = lib.items if lib is not None else []
        if items:
            c = style.text(counts_text(items), small, style.MUTED)
            surf.blit(c, (rect.right - pad - c.get_width(), rect.y + p(18) + title.get_height() - c.get_height() - p(2)))
        y = rect.y + p(18) + title.get_height() + p(12)
        # tabs: the same control as Settings' choices (segmented.py), as wide as their words
        texts = [lbl for _k, lbl in TABS]
        bar = pygame.Rect(x0, y, segmented.natural_width(texts, ui), segmented.bar_height(ui))
        keys = [k for k, _l in TABS]
        rects = segmented.segment_rects(bar, texts, ui)
        hov = next((i for i, k in enumerate(keys) if self.hover == "tab:" + k), None)
        hits = segmented.draw(surf, bar, texts, ui, rects[keys.index(self.tab)] if self.tab in keys else None,
                              None, hov)
        self._tab_bar = (bar, texts, keys, ui, bar.inflate(p(6), p(6)).clip(rect))
        if self.tab_glide is not None and self.tab in keys and not self.tab_glide.dragging:
            self.tab_glide.to(*segmented.fractions(bar, rects[keys.index(self.tab)]), self.clock())
        for k, r in zip(keys, hits):
            self._hits["tab:" + k] = r  # (the whole track's height: HIG c)
        y += bar.h + p(10)
        if lib is not None and not getattr(lib, "flags_ok", True) and items:
            # the Hidden album and Recently Deleted are left out only when the Photos library could be read
            for line in style.wrap("Couldn't check which photos are hidden or recently deleted: they may show here.",
                                   small, inner_w):
                surf.blit(style.text(line, small, style.WARN), (x0, y))
                y += small + p(4)
            y += p(6)
        footer_h = p(58)
        grid = pygame.Rect(x0, y, inner_w, rect.bottom - footer_h - y)
        self._grid = grid
        state = lib.state if lib is not None else "idle"
        connected = info.get("connected", False)
        if not items:
            self._rows = []
            self._shown = []
            self._layout_key = ()
            self.arrived, self._waiting, self._tile_at = {}, set(), {}
            if not connected:
                msg, sub = "Connect your iPhone to see its photos", ""
            elif state == "failed":
                msg, sub = "Couldn't read the iPhone's photos", (lib.error if lib else "")
            elif state in ("scanning", "idle"):
                msg, sub = "Reading the iPhone's photos…", ""
            else:
                msg, sub = "No photos on this iPhone", "Photos kept only in iCloud don't show here."
            cy = grid.centery - p(30)
            if state in ("scanning", "idle") and connected:
                style.blit_center(surf, style.spinner(p(22), int(info.get("tick", 0)) % 12, style.MUTED), (grid.centerx, cy))
                cy += p(28)
            for line in style.wrap(msg, fs, grid.w - p(20)):
                style.blit_center(surf, style.text(line, fs, style.TEXT_SOFT), (grid.centerx, cy))
                cy += fs + p(6)
            for line in style.wrap(sub, small, grid.w - p(20)):
                style.blit_center(surf, style.text(line, small, style.MUTED), (grid.centerx, cy))
                cy += small + p(4)
            if state == "failed" and connected:
                b = style.text("Try again", small, style.ON_ACCENT, "semibold")
                r = pygame.Rect(0, 0, b.get_width() + p(24), p(30))
                r.center = (grid.centerx, cy + p(22))
                surf.blit(style.round_rect(r.w, r.h, p(8), style.ACCENT_HOVER if self.hover == "retry" else style.ACCENT), r.topleft)
                style.blit_center(surf, b, r.center)
                self._dim(surf, r, p(8), "retry")
                self._hits["retry"] = r
        else:
            self._layout(items, grid.w, ui, lib.version if lib else 0)
            self.scroll = max(0.0, min(self.scroll, max(0, self._content_h - grid.h)))
            canvas = surf.subsurface(grid)
            sel = set(self.selected)
            top = int(self.scroll)
            waiting, tile_at, before, now = set(), {}, self._tile_at, self.clock()
            for r in self._rows:
                ry = r.y - top
                if ry + r.h < 0 or ry > grid.h:
                    continue
                if not r.items:
                    img = style.text(r.month, fs, style.TEXT_SOFT, "semibold")
                    canvas.blit(img, (0, ry + r.h - img.get_height() - p(6)))
                    continue
                for k, it in enumerate(r.items):
                    tx = k * (self._tile + self._gap)
                    tile = pygame.Rect(tx, ry, self._tile, self._tile)
                    th = self._thumb(it, thumbs, self._tile)
                    if th is not None:
                        canvas.blit(th, tile.topleft)
                        if it.path in self._waiting and self.anim_enabled():  # (just arrived: it fades in)
                            self.arrived[it.path] = [now, before.get(it.path), None]
                    else:
                        failed = thumbs is not None and it.path in thumbs.failed
                        if not failed:
                            waiting.add(it.path)
                        canvas.fill(style.CONTROL_OFF if failed else style.CONTROL, tile)
                        if failed:
                            style.blit_center(canvas, style.icon("photos" if it.kind != "video" else "play", p(18),
                                                                 style.MUTED), tile.center)
                    if it.kind == "video":
                        thd = thumbs.done.get(it.path) if thumbs is not None else None
                        dur = duration_text(thd.duration if thd else None)
                        label = (style.text(dur, max(10, round(11 * ui)), style.ON_DARK, "semibold") if dur
                                 else style.icon("play", p(13), style.ON_DARK))
                        shade = pygame.Surface((label.get_width() + p(8), label.get_height() + p(2)), pygame.SRCALPHA)
                        shade.fill((0, 0, 0, 90))
                        canvas.blit(shade, (tile.right - shade.get_width() - p(3), tile.bottom - shade.get_height() - p(3)))
                        canvas.blit(label, (tile.right - label.get_width() - p(7), tile.bottom - label.get_height() - p(4)))
                    if it.path in sel:
                        canvas.blit(style.round_rect(tile.w, tile.h, 2, style.ACCENT, p(3)), tile.topleft)
                        d = p(18)
                        dot = style.circle(d, style.ACCENT)
                        canvas.blit(dot, (tile.right - d - p(5), tile.y + p(5)))
                        style.blit_center(canvas, style.icon("check", p(13), style.ON_ACCENT),
                                          (tile.right - d // 2 - p(5), tile.y + d // 2 + p(5)))
                    elif self.hover == f"tile:{r.first + k}":
                        shade = pygame.Surface(tile.size, pygame.SRCALPHA)
                        shade.fill((255, 255, 255, 28))
                        canvas.blit(shade, tile.topleft)
                    vis = tile.clip(canvas.get_rect())
                    if vis.w and vis.h:
                        self._hits[f"tile:{r.first + k}"] = tile_at[it.path] = vis.move(grid.topleft)
            self._waiting, self._tile_at = waiting, tile_at
            self.arrived = {p_: a for p_, a in self.arrived.items() if p_ in tile_at}  # (scrolled away: done)
            if self._content_h > grid.h:
                bar_h = max(p(24), grid.h * grid.h // self._content_h)
                by = grid.y + int((grid.h - bar_h) * self.scroll / max(1, self._content_h - grid.h))
                surf.blit(style.round_rect(p(4), bar_h, p(2), style.SCROLLBAR), (rect.right - p(9), by))
        # footer
        fy = rect.bottom - footer_h
        pygame.draw.line(surf, style.HAIRLINE, (rect.x + p(1), fy), (rect.right - p(2), fy))
        chosen = self.selection()
        saving = info.get("saving")
        if saving:
            line1, line2 = saving
        elif chosen:
            line1 = f"{len(chosen)} selected · {photos.size_text(sum(it.size for it in chosen))}"
            line2 = "Drag them to a folder or an app"
        elif items:
            line1, line2 = "Click to select, Ctrl or Shift for more", "Drag to a folder or an app to copy"
        else:
            line1 = line2 = ""
        if line1:
            a = style.text(line1, fs, style.TEXT, "semibold")
            surf.blit(a, (x0, fy + p(11)))
            surf.blit(style.text(line2, small, style.MUTED), (x0, fy + p(13) + a.get_height()))
        if chosen and not saving:
            b = style.text("Save to Pictures", small, style.ON_ACCENT, "semibold")
            r = pygame.Rect(0, 0, b.get_width() + p(26), p(32))
            r.midright = (rect.right - pad, fy + footer_h // 2)
            surf.blit(style.round_rect(r.w, r.h, p(8), style.ACCENT_HOVER if self.hover == "save" else style.ACCENT), r.topleft)
            style.blit_center(surf, b, r.center)
            self._dim(surf, r, p(8), "save")
            self._hits["save"] = r

    # ---- input
    def hit(self, pos: tuple[int, int]) -> Optional[str]:
        for key, r in self._hits.items():
            if r.collidepoint(pos):
                return key
        return None

    def press(self, pos: tuple[int, int], ctrl: bool = False, shift: bool = False) -> list[tuple]:
        key = self.hit(pos)
        self._press, self._dragged = None, False
        if key is None:
            return []
        kind, _, name = key.partition(":")
        if kind in ("save", "retry"):  # they act on release over them (owner 2026-12-18), dimmed while held
            self.pressed_key, self.pressed_off = key, False
            return []
        if kind == "tab":  # it changes on release over the tabs (dragged off them: nothing); pressed, its words dim
            if self._tab_bar is not None:
                bar, texts, keys, ui, _area = self._tab_bar
                if self.tab_glide is None:
                    r = segmented.segment_rects(bar, texts, ui)[keys.index(self.tab) if self.tab in keys else 0]
                    self.tab_glide = segmented.Glide(*segmented.fractions(bar, r), self.anim_enabled)
                self.tab_pressing = self.tab_glide.pressed = keys.index(name)
                self._tab_press_x = pos[0]
            return []
        if kind == "tile":
            i = int(name)
            if not 0 <= i < len(self._shown):
                return []
            path = self._shown[i].path
            was = path in self.selected
            if not was or ctrl or shift:  # an unselected tile is picked at once, so a drag takes it
                order = [it.path for it in self._shown]
                self.selected, self.anchor = select(self.selected, self.anchor, order, i, ctrl, shift)
            self._press = (pos, i, was and not ctrl and not shift)
        return []

    def _dim(self, surf: pygame.Surface, r: pygame.Rect, radius: int, key: str) -> None:
        if key == self.pressed_shown:  # (a slight dim while held, not while dragged off it: roadmap 10b)
            surf.blit(style.round_rect(r.w, r.h, radius, style.PRESS_DIM), r.topleft)

    def release_any(self) -> bool:
        was, self.pressed_key = self.pressed_key, None
        return was is not None

    def release_button(self, pos: tuple[int, int]) -> Optional[list[tuple]]:
        """Let go of Save or Try again: over it, it acts; dragged off it, nothing. None if neither was held."""
        key, self.pressed_key = self.pressed_key, None
        if key is None:
            return None
        if self.hit(pos) != key:
            return []
        if key == "save":
            chosen = self.selection()
            return [("save", chosen)] if chosen else []
        return [("retry",)]

    @property
    def pressed_shown(self) -> Optional[str]:
        return None if self.pressed_off else self.pressed_key

    def _tab_at(self, pos: tuple[int, int]) -> Optional[int]:
        if self._tab_bar is None:
            return None
        bar, texts, _keys, ui, _area = self._tab_bar
        return segmented.under(bar, texts, ui, pos)[1]

    def drag_tab(self, pos: tuple[int, int]) -> None:
        """A tab held and moved: the thumb follows the pointer or finger, tab by tab (nothing shown until the
        release); off the tabs it glides back to the tab shown."""
        if self.tab_pressing is None or self.tab_glide is None or self._tab_bar is None:
            return
        bar, texts, keys, ui, _area = self._tab_bar
        self.tab_glide.drag(bar, texts, ui, pos, self._tab_press_x, [True] * len(keys),
                            keys.index(self.tab) if self.tab in keys else None, self.clock())

    def release_tab(self, pos: tuple[int, int]) -> bool:
        """Let go of a pressed tab: after a drag the tab under the thumb is shown, after a click the one under the
        pointer or finger. True if it changed."""
        self.tab_pressing = None
        clicked = self._tab_at(pos)
        k = self.tab_glide.release(clicked) if self.tab_glide is not None else clicked
        if k is None or self._tab_bar is None:
            return False
        name = self._tab_bar[2][k]
        if name == self.tab:
            return False
        self.tab, self.scroll, self.selected, self.anchor = name, 0.0, [], None
        self._layout_key = ()
        return True

    def animating(self, now: float) -> bool:
        return (self.tab_glide is not None and self.tab_glide.moving(now)) or bool(self.arrived)

    def grid_area(self, rect: pygame.Rect) -> pygame.Rect:
        """What changes with the tab, in the panel's own px: from the grid's top to the panel's bottom (the grid,
        its scroll bar, the footer), never the tabs (their thumb glides by itself)."""
        top = self._grid.y - rect.y
        return pygame.Rect(0, top, rect.w, rect.h - top)

    def keep_grey(self, old: pygame.Surface, at: tuple[int, int]) -> None:
        """Right after a drawing: the tiles that just got their picture keep how they looked grey (the play mark,
        the hover shade), cut from the panel's previous picture ``old`` (drawn at ``at`` in the window), to fade
        from. Moved meanwhile (scrolled, or only part of it showed): a plain grey tile instead."""
        for path, a in self.arrived.items():
            was, a[1] = a[1], None
            if was is not None and was == self._tile_at.get(path):
                part = was.move(-at[0], -at[1])
                if old.get_rect().contains(part):
                    a[2] = old.subsurface(part).copy()

    def thumb_fades(self, now: float) -> list[tuple[pygame.Rect, Optional[pygame.Surface], float]]:
        """Thumbnails fading in: (tile's window rect, how it looked grey or None = plain grey, the picture's
        weight 0 .. 1, eased). A finished one is given once more at 1, then dropped."""
        out = []
        for path, a in list(self.arrived.items()):
            r = self._tile_at.get(path)
            f = (now - a[0]) / uianim.THUMB_FADE
            if r is None or f >= 1:
                del self.arrived[path]
                if r is None:
                    continue
            out.append((r, a[2] if a[2] is not None and a[2].get_size() == r.size else None, uianim.ease_in_level(f)))
        return out

    def draw_live(self, surf: pygame.Surface, now: float, force: bool = True) -> list[pygame.Rect]:
        """The tabs' thumb in motion (or a tab held down) over the cached panel; its screen rect."""
        g = self.tab_glide
        if g is None or self._tab_bar is None:
            return []
        moving = g.moving(now)
        if not (moving or force or self.tab_pressing is None):
            return []
        bar, texts, keys, ui, area = self._tab_bar
        out = []
        if area.w > 0 and area.h > 0:
            surf.set_clip(area)
            surf.fill(style.PANEL, area)
            hov = next((i for i, k in enumerate(keys) if self.hover == "tab:" + k), None)
            segmented.draw(surf, bar, texts, ui, g.thumb(bar, now), None, hov, g.pressed)
            surf.set_clip(None)
            out.append(area)
        if not moving and self.tab_pressing is None:
            self.tab_glide = None
        return out

    def motion(self, pos: tuple[int, int], held: bool, ui: float) -> list[tuple]:
        self.hover = self.hit(pos)
        if self.pressed_key is not None:
            self.pressed_off = self.hover != self.pressed_key
        if self.tab_pressing is not None:
            self.drag_tab(pos)
        if self._press is None or not held or self._dragged:
            return []
        (px, py), _i, _was = self._press
        if abs(pos[0] - px) + abs(pos[1] - py) >= DRAG_PX * ui:
            self._dragged = True
            chosen = self.selection()
            return [("drag", chosen)] if chosen else []
        return []

    def release(self) -> None:
        press, self._press = self._press, None
        if press is not None and not self._dragged and press[2]:  # a click on a selected tile: just that one
            _pos, i, _was = press
            if 0 <= i < len(self._shown):
                self.selected, self.anchor = [self._shown[i].path], i
        self._dragged = False

    def wheel(self, dy: float, ui: float) -> None:
        self.scroll = max(0.0, min(self.scroll - dy * 60 * ui, max(0, self._content_h - self._grid.h)))

    def select_all(self) -> None:
        self.selected = [it.path for it in self._shown]

    def clear(self) -> None:
        self.selected, self.anchor = [], None

    def drag_image(self, items: list[photos.Item], thumbs: Optional[photos.Thumbs],
                   ui: float) -> Optional[tuple[int, int, bytes]]:
        """The picture under the pointer while dragging: the first thumbnail, a count badge for more."""
        px = max(48, round(96 * ui))
        th = self._thumb(items[0], thumbs, px) if items else None
        s = pygame.Surface((px + px // 4, px + px // 4), pygame.SRCALPHA)
        s.fill((0, 0, 0, 0))
        if th is not None:
            s.blit(th, (0, px // 4))
        else:
            s.blit(style.round_rect(px, px, px // 10, style.CONTROL), (0, px // 4))
        if len(items) > 1:
            n = style.text(str(len(items)), max(11, round(13 * ui)), style.ON_ACCENT, "semibold")
            d = max(n.get_width() + px // 5, px // 3)
            badge = style.round_rect(d, px // 3, px // 6, style.ACCENT)
            s.blit(badge, (px - d // 2, 0))
            style.blit_center(s, n, (px - d // 2 + d // 2, px // 6))
        with_alpha = s.copy()
        try:
            with_alpha = with_alpha.premul_alpha()
        except Exception:  # noqa: BLE001 - older pygame: unpremultiplied looks a little off, still works
            pass
        return s.get_width(), s.get_height(), pygame.image.tobytes(with_alpha, "BGRA")
