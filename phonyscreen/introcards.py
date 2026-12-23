"""The passcode card and the first session's tips (roadmap 10c, item 6b; the owner's design of 2026-12-22): in the other
cards' look, the words wrapped instead of cut or running out of the card, and buttons big enough for a finger.

Pure drawing, in the card's own pixels; the window places them, and its buttons act when let go (``windowcard.Held``)."""

from __future__ import annotations

from typing import Optional

import pygame

from phonyscreen import chrome, failcard, style

NARROW = failcard.NARROW  # px at 100 %: smaller text, narrower edges
MUTED, WORDS = (168, 168, 176), (245, 245, 247)
Hits = dict[str, pygame.Rect]
DOTS = ((8, 7, 5), (8, 4, 5), (6, 4, 4), (5, 3, 3))  # px at 100 %: a typed digit's dot, the gap beside it, between rows

PASSCODE_TITLE, PASSCODE_LINE = "Enter your passcode", "Type it on your keyboard."
# what a new user can't guess, each with the Shortcuts page's picture (v0.6 R22)
TIPS = ((("g_phone", "c_home"), "Home", "Drag up from below the screen"),
        (("g_mouse", "m_rbutton"), "Touch and hold", "Right-click"),
        (("dev_keyboard", ""), "Open an app", "Ctrl + Space"))


def width_of(w: int, ui: float) -> int:
    """A card's width on a phone picture ``w`` px wide."""
    return w - 2 * max(1, round((6 if w < NARROW * ui else 10) * ui))


class _Pen:
    def __init__(self, width: int, ui: float, hover: Optional[str], pressed: Optional[str]) -> None:
        self.ui, self.hover, self.pressed = ui, hover, pressed
        self.narrow = width + 2 * self.p(6) < NARROW * ui
        self.top, self.right, self.bottom, self.left = (self.p(v) for v in ((10, 8, 10, 12) if self.narrow else (12, 10, 12, 14)))
        self.fs, self.lh = (self.p(13), self.p(17)) if self.narrow else (self.p(14), self.p(19))
        self.width, self.cross_w = width, self.p(28)
        self.hits: Hits = {}

    def p(self, v: float) -> int:
        return max(1, round(v * self.ui))

    def plate(self, h: int) -> pygame.Surface:
        s = self.s = pygame.Surface((self.width, h), pygame.SRCALPHA)
        s.blit(style.round_rect(self.width, h, self.p(20), chrome.dark("PILL")), (0, 0))
        s.blit(style.round_rect(self.width, h, self.p(20), chrome.dark("PANEL_EDGE"), 1), (0, 0))
        return s

    def lit(self, name: str) -> int:
        """0 as it is, 1 the pointer on it, 2 held down."""
        return 2 if self.pressed == name else 1 if self.hover == name and self.pressed is None else 0

    def cross(self) -> None:
        r = pygame.Rect(self.width - self.right - self.cross_w, self.top - self.p(4), self.cross_w, self.cross_w)
        if self.lit("close"):
            self.s.blit(style.circle(r.w, (255, 255, 255, (0, 28, 48)[self.lit("close")])), r.topleft)
        style.blit_center(self.s, style.icon("close", self.p(14), WORDS), r.center)
        self.hits["close"] = r

    def button(self, r: pygame.Rect, words: str, name: str, blue: bool = False) -> None:
        color = ((style.BLUE, style.BLUE_HOVER, style.BLUE_PRESSED) if blue else
                 ((255, 255, 255, 38), (255, 255, 255, 58), (255, 255, 255, 23)))[self.lit(name)]
        self.s.blit(style.round_rect(r.w, r.h, r.h / 2, color), r.topleft)
        style.blit_center(self.s, style.text(words, self.p(13), style.ON_ACCENT if blue else WORDS, "semibold"), r.center)
        self.hits[name] = r

    def lines(self, words: list[str], size: int, lh: int, color: tuple, x: int, y: int, weight: str = "regular") -> int:
        for ln in words:
            img = style.text(ln, size, color, weight)
            self.s.blit(img, (x, y + (lh - img.get_height()) // 2))
            y += lh
        return y


def passcode_card(width: int, ui: float, typed: int = 0, hover: Optional[str] = None,
                  pressed: Optional[str] = None) -> tuple[pygame.Surface, Hits]:
    """After a click woke the phone (owner 2026-12-14: the number pad only on request): type the passcode on the
    keyboard, or open the number pad. ``typed``: digits typed so far (dots, never the digits), in the words' place: the
    card keeps its height however many there are."""
    pen = _Pen(width, ui, hover, pressed)
    p = pen.p
    disc = 0 if width < 220 * ui else p(36)  # (Small and mini mode: the words need the room)
    x = pen.left + (disc + p(10) if disc else 0)
    room = width - pen.right - pen.cross_w - p(4) - x
    title = style.wrap(PASSCODE_TITLE, pen.fs, room, "semibold")
    words = style.wrap(PASSCODE_LINE, p(12), room)
    line_h, words_h = p(16), len(words) * p(16)
    head = max(disc, len(title) * pen.lh + p(1) + words_h, pen.cross_w - p(4))
    bh = p(36)
    s = pen.plate(pen.top + head + p(8) + bh + pen.bottom)
    if disc:
        style.blit_center(s, style.circle(disc, (255, 255, 255, 28)), (pen.left + disc / 2, pen.top + disc / 2))
        style.blit_center(s, style.icon("lock", p(19), WORDS), (pen.left + disc / 2, pen.top + disc / 2))
    y = pen.lines(title, pen.fs, pen.lh, WORDS, x, pen.top, "semibold") + p(1)
    if not typed:
        pen.lines(words, p(12), line_h, MUTED, x, y)
    else:
        for dot, gap, down in DOTS:  # closer together until all of them fit where the words were
            dot, gap, down = p(dot), p(gap), p(down)
            per = max(1, (room + gap) // (dot + gap))
            most = max(1, (words_h + down) // (dot + down)) * per
            if typed <= per or (typed <= most and dot < p(8)):
                break
        shown = min(typed, most)  # (a very long one: no more dots than there's room for)
        rows = -(-shown // per)
        y += (words_h - rows * dot - (rows - 1) * down) // 2
        for i in range(shown):
            s.blit(style.circle(dot, WORDS), (x + i % per * (dot + gap), y + i // per * (dot + down)))
    pen.cross()
    pen.button(pygame.Rect(pen.left - p(2), pen.top + head + p(8), width - 2 * (pen.left - p(2)), bh), "Number pad", "pad")
    return s, pen.hits


def tips_card(width: int, ui: float, hover: Optional[str] = None,
              pressed: Optional[str] = None) -> tuple[pygame.Surface, Hits]:
    """The first session's tips, all three at once (owner), each a title with its line under it."""
    pen = _Pen(width, ui, hover, pressed)
    p = pen.p
    icon, gap, pad = p(26 if pen.narrow else 30), p(8 if pen.narrow else 12), p(6)
    x = pen.left + icon + gap
    room = width - pen.right - x
    head = max(len(style.wrap("Quick tips", pen.fs, width, "semibold")) * pen.lh, pen.cross_w - p(8))
    rows = []
    for picture, title, line in TIPS:
        names, lines = style.wrap(title, p(13), room, "semibold"), style.wrap(line, p(12), room)
        rows.append((picture, names, lines, max(icon, len(names) * p(18) + len(lines) * p(16))))
    bh = p(32)
    s = pen.plate(pen.top + head + sum(h + 2 * pad for *_r, h in rows) + p(8) + bh + pen.bottom)
    pen.lines(["Quick tips"], pen.fs, pen.lh, WORDS, pen.left, pen.top, "semibold")
    pen.cross()
    y = pen.top + head
    for (frame, motion), names, lines, h in rows:
        y += pad
        at = (pen.left, y + (h - icon) // 2)
        s.blit(style.icon(frame, icon, MUTED), at)
        if motion:
            s.blit(style.icon(motion, icon, style.ACCENT), at)
        t = pen.lines(names, p(13), p(18), WORDS, x, y + (h - len(names) * p(18) - len(lines) * p(16)) // 2, "semibold")
        pen.lines(lines, p(12), p(16), MUTED, x, t)
        y += h + pad
    y += p(8)
    left, between = pen.left - p(2), p(8)
    inner = width - 2 * left
    ok = max(round((inner - between) / 2.5), style.measure("Got it", p(13), "semibold") + 2 * p(10))
    more = inner - between - ok
    words = "All gestures" if style.measure("All gestures", p(13), "semibold") + 2 * p(10) <= more else "All"
    pen.button(pygame.Rect(left, y, more, bh), words, "all")
    pen.button(pygame.Rect(left + more + between, y, ok, bh), "Got it", "ok", blue=True)
    return s, pen.hits
