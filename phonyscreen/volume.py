"""The bar's Volume button and its slider (roadmap 10e, owner 2026-12-23: "1", the slider under the button).

PhonyScreen's own volume (setting ``pc_volume``), never the iPhone's. A click on the button mutes or puts the volume back;
holding it ``HOLD`` seconds, or pressing it and moving, opens the slider and changes the volume from where it is now (never
to the pointer's place: 20 % must not become 60 % at once); the wheel over it opens it for a moment; a finger's tap opens
it. The slider's own track goes where it's clicked. F11 / F12 show the same pill in the same place. Where the bar has no
room for the button, "⋯" has a row with the slider (chrome.py).

``Volume`` is the state (no window: tests drive it), ``place`` where the pill sits, ``draw`` its picture. The viewer passes
it the events (``vol_event``) and plays what it says."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable, Optional

import pygame

from phonyscreen import chrome, models, style, uianim
from phonyscreen.chrome import px

HOLD = 0.35  # seconds the button is held until the slider opens
STEP = 1 / 16  # a wheel notch, and F11 / F12
SHOWN = 1.6  # seconds the pill stays after a wheel notch or F11 / F12
QUIET = 0.02  # below this it counts as silent
SAME_SWIPE = 0.4  # seconds between a touchpad's scroll events that belong to one swipe
BACK = 0.25  # what a click brings back when it never was louder
FADE_IN, FADE_OUT = 0.12, 0.15
W, W_MINI, H = 204, 168, 36  # the pill, px at 100 %
SPEAKER, PCT, EDGE = 28, 32, 4  # its speaker (a mute button), the per cent's width, the margin to the picture's edges
TRACK_MIN = 56  # a shorter track takes the per cent's room


@dataclass
class Press:
    """The button held down by the pointer (``finger`` None) or a finger."""
    at: tuple[int, int]
    t0: float
    finger: Any = None
    last: tuple[int, int] = (0, 0)
    slid: bool = False  # it opened the slider: letting go isn't a click any more
    x0: int = 0  # from here on the moves count, ...
    level0: float = 0.0  # ... from this level


class Volume:
    def __init__(self, level: float, animations: Callable[[], bool] = lambda: True) -> None:
        self.level = max(0.0, min(1.0, float(level)))  # the setting; kept while muted
        self.back = self.level if self.level > QUIET else BACK  # what a click brings back from silence
        self.muted = False  # (never saved: a start that is silent for no reason anyone remembers)
        self.sound = True  # setting "Sound on this PC"; off looks and works like muted
        self.open = False
        self.until: Optional[float] = None  # it closes by itself then (the wheel, F11 / F12)
        self.press: Optional[Press] = None
        self.track: Optional[tuple[Any, pygame.Rect]] = None  # (finger or None, the track it drags on)
        self.speaker: Optional[tuple[Any, pygame.Rect]] = None  # (finger or None, the speaker held down)
        self.dirty: Optional[float] = None  # changed then, not saved yet
        self.fade = uianim.Fade(0.0, animations)
        self._rest = (0.0, -1e9)  # (what is left of the step that un-muted it, when)
        self._moving = False  # it faded at the last look: one more picture, without it or in full

    # -- the level --------------------------------------------------------------------------------------------------
    @property
    def heard(self) -> float:
        """What plays now: 0 while muted or with the sound off."""
        return 0.0 if self.muted or not self.sound else self.level

    def set(self, level: float, now: float) -> None:
        level = max(0.0, min(1.0, float(level)))
        if level <= 0 and self.heard <= 0:
            return  # (muted stays muted, with its level to come back to)
        self.level, self.dirty = level, now
        if level > 0:
            self.muted, self.sound = False, True
        if level > QUIET:
            self.back = level

    def from_settings(self, level: float, now: float) -> None:
        """Settings › Sound's slider: the level itself (it un-mutes, but leaves "Sound on this PC" above it alone)."""
        self.level, self.muted, self.dirty = max(0.0, min(1.0, float(level))), False, now
        if self.level > QUIET:
            self.back = self.level

    def step(self, direction: float, now: float) -> None:
        """A notch up or down, on the 16-step grid; a part of one (a touchpad) as it is. While muted, up brings back the
        volume from before and only the next step goes higher; down leaves it muted (owner 2026-12-23)."""
        if self.muted or not self.sound:
            if direction > 0:
                self.click(now)
                self._rest = (1.0 - direction, now)  # (a touchpad's step comes in parts: the rest of this one is used up)
            return
        rest, t = self._rest
        if direction > 0 and rest > 0 and direction < 1 and now - t < SAME_SWIPE:
            self._rest = (rest - direction, now)
            return
        self._rest = (0.0, now)
        if direction == round(direction):
            level = (round(self.heard / STEP) + direction) * STEP
        else:
            level = self.heard + direction * STEP
        self.set(level, now)

    def click(self, now: float) -> None:
        """Mute, or put the volume back."""
        if self.heard > 0:
            self.muted = True
            return
        self.muted, self.sound, self.dirty = False, True, now
        if self.level <= QUIET:
            self.level = self.back

    # -- the slider -------------------------------------------------------------------------------------------------
    def show(self, now: float, seconds: Optional[float] = None) -> None:
        """Open it: until a click elsewhere, or for ``seconds`` (an open one just stays)."""
        if seconds is None:
            self.until = None
        elif not self.open or self.until is not None:
            self.until = now + seconds
        self.open = True
        self.fade.to(1.0, now, FADE_IN)

    def close(self, now: float, at_once: bool = False) -> None:
        self.open, self.until, self.track, self.speaker = False, None, None, None
        if at_once:
            self.fade = uianim.Fade(0.0, self.fade.enabled)
        else:
            self.fade.to(0.0, now, FADE_OUT)

    @property
    def held(self) -> bool:
        return self.press is not None or self.track is not None or self.speaker is not None

    def press_down(self, pos: tuple[int, int], now: float, finger: Any = None) -> None:
        self.press = Press(pos, now, finger, pos)

    def _slide(self, now: float) -> None:
        p = self.press
        assert p is not None
        p.slid, p.x0, p.level0 = True, p.last[0], self.heard
        self.show(now)

    def press_move(self, pos: tuple[int, int], now: float, ui: float, track_w: int) -> bool:
        """The button is held and the pointer or finger moved: the slider opens (past a shaky click's few px) and the
        volume follows, from where it was. True if anything changed."""
        p = self.press
        if p is None:
            return False
        p.last = pos
        if not p.slid:
            if not chrome.dragged(p.at, pos, ui, touch=p.finger is not None):
                return False
            self._slide(now)
            return True
        self.set(p.level0 + (pos[0] - p.x0) / max(1, track_w), now)
        return True

    def tick(self, now: float) -> bool:
        """The hold's and the pill's clock; True: draw."""
        was = (self.open, self.press is not None and self.press.slid)
        if self.press is not None and not self.press.slid and now - self.press.t0 >= HOLD:
            self._slide(now)
        if self.open and self.until is not None and now >= self.until and not self.held:
            self.close(now)
        moved, self._moving = self._moving, self.fade.moving(now)
        return was != (self.open, self.press is not None and self.press.slid) or moved or self._moving

    def to_track(self, x: int, now: float) -> None:
        """The track clicked or dragged at window x: straight to there."""
        assert self.track is not None
        r = self.track[1]
        self.set((x - r.left) / max(1, r.w), now)


# -- where it sits, and its picture --------------------------------------------------------------------------------------
@dataclass
class Place:
    box: pygame.Rect
    speaker: pygame.Rect
    track: pygame.Rect  # (its line is thinner: ``draw``)
    pct: Optional[int]  # the per cent's right edge; None: no room for it (the smallest mini mode)
    tail: int  # the x its point is at


def anchor(lay: chrome.Layout, st: chrome.BarState) -> pygame.Rect:
    """The button it belongs to: Volume, or "⋯" where the bar has no room for that."""
    rects = chrome.bar_rects(lay, st)
    return rects.get("volume") or rects.get("more") or lay.bar


def place(lay: chrome.Layout, st: chrome.BarState) -> Place:
    """Over the top of the picture, under its button, clear of the picture's round corners."""
    ui, scr = lay.ui, lay.screen
    h, edge = px(H, ui), px(EDGE, ui)
    r, corner = h / 2, min(lay.disp) * models.corner_fraction()
    side, down = float(edge), max(0.0, corner - edge - r)
    if corner > r and down < corner - r:
        side = max(side, corner - r - math.sqrt((corner - r) ** 2 - down ** 2))
    w = min(px(W_MINI if lay.mini else W, ui), scr.w - 2 * edge)
    side_px = min(math.ceil(side), (scr.w - w) // 2)
    mid = anchor(lay, st).centerx
    box = pygame.Rect(min(max(scr.left + side_px, mid - w // 2), scr.right - side_px - w), scr.top + edge, w, h)
    speaker = pygame.Rect(box.x + px(4, ui), box.y, px(SPEAKER, ui), h)
    right = box.right - px(12, ui)
    track = pygame.Rect(speaker.right + px(10, ui), box.y, 0, h)
    track.w, pct = right - px(PCT + 8, ui) - track.x, right
    if track.w < px(TRACK_MIN, ui):
        track.w, pct = right - px(6, ui) - track.x, None
    return Place(box, speaker, track, pct, min(max(box.x + h // 2 + px(4, ui), mid), box.right - h // 2 - px(4, ui)))


def draw_track(surf: pygame.Surface, track: pygame.Rect, level: float, ui: float) -> None:
    """The slider's line, filled up to the level, and its knob (the pill's, and the menu row's)."""
    lh, knob, cy = px(6, ui), px(16, ui), track.centery
    fill = round(track.w * level)
    surf.blit(style.round_rect(track.w, lh, lh / 2, (255, 255, 255, 60)), (track.x, cy - lh // 2))
    if fill >= lh:
        surf.blit(style.round_rect(fill, lh, lh / 2, (255, 255, 255, 235)), (track.x, cy - lh // 2))
    style.blit_center(surf, style.circle(knob + px(2, ui), (0, 0, 0, 70)), (track.x + fill, cy + px(0.5, ui)))
    style.blit_center(surf, style.circle(knob, style.ON_DARK), (track.x + fill, cy))


def draw(surf: pygame.Surface, p: Place, ui: float, level: float, muted: bool, alpha: float = 1.0, tail: bool = True,
         hover: bool = False) -> None:
    up = px(6, ui)  # room for the point above the pill
    s = pygame.Surface((p.box.w, p.box.h + up), pygame.SRCALPHA)
    ox, oy = p.box.x, p.box.y - up
    body, line = chrome.dark("MENU_BG"), chrome.dark("PANEL_EDGE")
    s.blit(style.round_rect(p.box.w, p.box.h, p.box.h / 2, body), (0, up))
    s.blit(style.round_rect(p.box.w, p.box.h, p.box.h / 2, line, 1), (0, up))
    if tail:
        half, x = px(7, ui), p.tail - ox
        pygame.draw.polygon(s, body, [(x - half, up + 1), (x, 1), (x + half, up + 1)])
        pygame.draw.aalines(s, line, False, [(x - half, up), (x, 0), (x + half, up)])
    sp = p.speaker.move(-ox, -oy)
    if hover:
        style.blit_center(s, style.circle(px(26, ui), chrome.dark("PILL_HOVER")), sp.center)
    style.blit_center(s, style.icon(chrome.volume_icon(level, muted), max(12, round(17 * ui)), style.ON_DARK), sp.center)
    draw_track(s, p.track.move(-ox, -oy), level, ui)
    if p.pct is not None:
        words = style.text(f"{round(level * 100)}%", max(11, round(12 * ui)), style.ON_DARK)
        s.blit(words, (p.pct - ox - words.get_width(), up + p.box.h // 2 - words.get_height() // 2))
    if alpha < 0.999:
        s.fill((255, 255, 255, max(0, min(255, round(alpha * 255)))), special_flags=pygame.BLEND_RGBA_MULT)
    surf.blit(s, (ox, oy))
