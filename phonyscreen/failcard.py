"""The "Couldn't reconnect" and "Couldn't connect" card (roadmap 10c, item 4; the owner's design of 2026-12-22).

One dark card in the middle, in the notification cards' colours: the mark, the title, why, when the next try comes, the way
out as a blue button as wide as the card, the rest under it. Everything follows Windows' scaling, and every button is
inside the picture at every size: a narrow phone gets shorter words, and a picture too low for the tall card (a phone on
its side) gets the words on the left and the buttons on the right. The card keeps its height from second to second, so
nothing moves under the pointer.

Pure drawing: ``card`` gives the picture and the buttons' places on it. They act when let go on the same button
(``hit``, the viewer)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Optional

import pygame

from phonyscreen import chrome, connectproblem, style

WIDTH, WIDE = 300, 460  # px at 100 %: the card at most, tall and wide
NARROW, SHORT_LABELS = 190, 240  # narrower phones: small text / short labels
TOUCH = 44  # what a finger needs to hit
SLIDE = 8  # px it comes in and goes over, fading
FADE = 0.16  # s
LABELS = {"retry": "Try again", "setup": "Open setup", "help": "Get help", "report": "Report an issue",
          "download": "Open download page", "wifi": "Use Wi-Fi too"}
SHORT = {"setup": "Setup", "help": "Help", "report": "Report", "download": "Download", "wifi": "Use Wi-Fi"}
SEARCHING = "Searching…"  # Try again just clicked (#240)
_DRAWN: dict[tuple, tuple] = {}
MUTED, WORDS = (168, 168, 176), (245, 245, 247)


@dataclass(frozen=True)
class _Look:
    small: bool  # 12 px text, tighter
    short: bool  # the problem's short sentence
    wide: bool  # words left, buttons right
    bare: bool = False  # without the orange mark (the lowest pictures: the title says it)


# tried in this order; the first that fits is taken
LOOKS = (_Look(False, False, False), _Look(False, True, False), _Look(True, True, False), _Look(False, False, True),
         _Look(True, False, True), _Look(True, True, True), _Look(True, True, True, True))


def rows(keys: list[str]) -> list[list[str]]:
    """The buttons in rows: the way out alone, the last two side by side."""
    first, rest = keys[:1], keys[1:]
    if len(rest) < 2:
        return [first] + [[k] for k in rest]
    return [first] + [[k] for k in rest[:-2]] + [rest[-2:]]


def note(problem: connectproblem.Problem, retry_in: Optional[float]) -> str:
    """One line whose height never changes: when the next try comes, or that it's under way."""
    if problem.calm:  # it waits for the cable, however long
        return "It connects by itself."
    if problem.download or problem.hold:  # no try follows by itself (v0.8.1, 0.9.1)
        return ""
    return f"Trying again in {max(1, math.ceil(retry_in))} s" if retry_in is not None else "Trying again…"


def even(words: str, size: int, width: int, weight: str = "regular") -> list[str]:
    """``style.wrap`` for centred words: as few lines, but about equally long, so no word is left alone on the last."""
    lines = style.wrap(words, size, width, weight)
    low, best = width // 2, lines
    high = width
    while len(lines) > 1 and high - low > 2:
        mid = (low + high) // 2
        got = style.wrap(words, size, mid, weight)
        if len(got) == len(lines) and " ".join(got) == " ".join(lines) and all(style.measure(ln, size, weight) <= width for ln in got):
            high, best = mid, got
        else:
            low = mid
    return best


class _Draft:
    """The card laid out one way; ``h`` says whether it fits."""

    def __init__(self, look: _Look, w: int, ui: float, title: str, problem: connectproblem.Problem, line: str,
                 keys: list[str], searching: bool) -> None:
        self.look, self.ui, self.line = look, ui, line
        p = self.p
        at100 = w / ui
        side = 4 if look.small else 10
        self.w = min(w - 2 * p(side), p(WIDE if look.wide else WIDTH))
        self.pad = (p(7), p(12)) if look.small else (p(14), p(16))
        self.gap, self.bh = p(6 if look.small else 8), p(32)
        inner = self.w - 2 * self.pad[0]
        self.words_w = (inner - p(12)) // 2 if look.wide else inner
        self.buttons_w = inner - self.words_w - p(12) if look.wide else inner
        self.fs, self.lh = (p(12), p(16)) if look.small else (p(13), p(18))
        self.ts, self.tlh = (p(13), p(17)) if look.small else (p(15), p(20))
        self.note_fs, self.note_lh = p(12), p(16)
        self.title = even(title, self.ts, self.words_w, "semibold")
        self.text = even(problem.short if look.short and problem.short else problem.text, self.fs, self.words_w)
        self.mark = 0 if look.bare else p(20 if look.small else 26)
        self.rows = rows(keys)
        self.bfs = p(13)
        # short labels on a narrow phone, and wherever the full ones don't leave 10 px at each end
        full = dict(LABELS, retry=SEARCHING if searching else LABELS["retry"])
        tight = at100 < SHORT_LABELS or any(not self._row_fits(r, full) for r in self.rows)
        self.labels = dict(full, **SHORT) if tight else full
        # two that don't fit side by side even so (Try again and Help on the narrowest): under each other
        self.rows = [part for r in self.rows for part in ([r] if self._row_fits(r, self.labels) else [[k] for k in r])]
        self.labels.update({r[0]: full[r[0]] for r in self.rows if len(r) == 1 and self._row_fits(r, full)})  # (room enough)
        self.words_h = ((self.mark + self.gap if self.mark else 0) + len(self.title) * self.tlh + self.gap + len(self.text) * self.lh
                        + ((self.gap + self.note_lh) if line else 0))
        self.buttons_h = len(self.rows) * self.bh + (len(self.rows) - 1) * self.gap
        body = max(self.words_h, self.buttons_h) if look.wide else self.words_h + self.gap + p(2) + self.buttons_h
        self.h = body + 2 * self.pad[1]

    def p(self, v: float) -> int:
        return max(1, round(v * self.ui))

    def _row_fits(self, keys: list[str], labels: Mapping[str, str]) -> bool:
        need = sum(style.measure(labels[k], self.bfs, "semibold") + 2 * self.p(10) for k in keys)
        return need + self.gap * (len(keys) - 1) <= self.buttons_w

    @property
    def fits_width(self) -> bool:
        return all(self._row_fits(r, self.labels) for r in self.rows)

    def places(self) -> dict[str, pygame.Rect]:
        x0 = self.w - self.pad[0] - self.buttons_w
        y = (self.h - self.buttons_h) // 2 if self.look.wide else self.h - self.pad[1] - self.buttons_h
        out = {}
        for keys in self.rows:
            need = [style.measure(self.labels[k], self.bfs, "semibold") + 2 * self.p(10) for k in keys]
            spare, x = self.buttons_w - self.gap * (len(keys) - 1) - sum(need), x0
            for i, k in enumerate(keys):  # each as wide as its words need, and an equal share of the rest
                right = x0 + self.buttons_w if i == len(keys) - 1 else x + need[i] + spare // len(keys)
                out[k] = pygame.Rect(x, y, right - x, self.bh)
                x = right + self.gap
            y += self.bh + self.gap
        return out


def _choose(w: int, h: int, *rest: Any) -> _Draft:
    ui, room = rest[0], h - 2 * max(1, round(6 * rest[0]))
    looks = [k for k in LOOKS if (not k.wide or w > h) and (k.small or k.wide or w / ui >= NARROW)]
    drafts = [_Draft(look, w, *rest) for look in looks]
    return next((d for d in drafts if d.h <= room and d.fits_width), min(drafts, key=lambda d: d.h))


def card(w: int, h: int, ui: float, title: str, problem: connectproblem.Problem, retry_in: Optional[float], keys: list[str],
         hover: Optional[str] = None, pressed: Optional[str] = None, searching: bool = False
         ) -> tuple[pygame.Surface, dict[str, pygame.Rect], pygame.Rect]:
    """The card for a phone picture ``w`` x ``h``: (its picture, the buttons on it, the part with the words)."""
    line = note(problem, retry_in)
    key = (w, h, ui, title, problem, line, tuple(keys), hover, pressed, searching)
    if key not in _DRAWN:  # (drawn over every frame while it's up)
        if len(_DRAWN) > 12:
            _DRAWN.clear()
        _DRAWN[key] = _draw(w, h, ui, title, problem, line, keys, hover, pressed, searching)
    return _DRAWN[key]


def _draw(w: int, h: int, ui: float, title: str, problem: connectproblem.Problem, line: str, keys: list[str],
          hover: Optional[str], pressed: Optional[str], searching: bool
          ) -> tuple[pygame.Surface, dict[str, pygame.Rect], pygame.Rect]:
    d = _choose(w, h, ui, title, problem, line, keys, searching)
    p = d.p
    s = pygame.Surface((d.w, d.h), pygame.SRCALPHA)
    s.blit(style.round_rect(d.w, d.h, p(20), chrome.dark("PILL")), (0, 0))
    s.blit(style.round_rect(d.w, d.h, p(20), chrome.dark("PANEL_EDGE"), 1), (0, 0))
    cx = d.pad[0] + d.words_w // 2
    y = top = (d.h - d.words_h) // 2 if d.look.wide else d.pad[1]
    if d.mark:
        style.blit_center(s, style.icon("usb", d.mark, WORDS) if problem.calm else style.icon("warning", d.mark, style.ON_DARK_WARN), (cx, y + d.mark / 2))
        y += d.mark + d.gap

    def lines(words: list[str], size: int, lh: int, color: tuple, weight: str = "regular") -> None:
        nonlocal y
        for ln in words:
            style.blit_center(s, style.text(ln, size, color, weight), (cx, y + lh / 2))
            y += lh

    lines(d.title, d.ts, d.tlh, WORDS, "semibold")
    y += d.gap
    lines(d.text, d.fs, d.lh, WORDS)
    if line:
        y += d.gap
        lines([line], d.note_fs, d.note_lh, MUTED)
    places = d.places()
    for i, (k, r) in enumerate(places.items()):
        lit = 2 if pressed == k else 1 if hover == k and pressed is None else 0
        blue = i == 0 and not problem.calm  # (plugging it in is what helps, and no button does that)
        color = (style.BLUE, style.BLUE_HOVER, style.BLUE_PRESSED)[lit] if blue else (255, 255, 255, (38, 58, 23)[lit])
        s.blit(style.round_rect(r.w, r.h, r.h / 2, color), r.topleft)
        style.blit_center(s, style.text(d.labels[k], d.bfs, style.ON_ACCENT if blue else WORDS, "semibold"), r.center)
    return s, places, pygame.Rect(0, 0, d.w, places[keys[0]].top) if not d.look.wide else pygame.Rect(
        0, top, d.pad[0] + d.words_w, d.words_h)


_LAST: dict[str, Any] = {"card": None}


def shown(surf: pygame.Surface, at: tuple[int, int]) -> None:
    """The card as it's drawn now, for ``draw_leaving``."""
    _LAST["card"] = (surf, at)


def draw_leaving(screen: pygame.Surface, level: float, ui: float) -> None:
    """The last card on its way out (``level`` from 1 to 0), over the picture that has come back."""
    last = _LAST["card"]
    if last is None or level <= 0:
        _LAST["card"] = None
        return
    draw_at(screen, *last, level, ui)


def draw_at(screen: pygame.Surface, surf: pygame.Surface, at: tuple[int, int], level: float, ui: float) -> None:
    if level < 1:
        surf = surf.copy()
        surf.fill((255, 255, 255, round(255 * max(0.0, level))), special_flags=pygame.BLEND_RGBA_MULT)
    screen.blit(surf, (at[0], at[1] + round(SLIDE * ui * (1 - level))))


def hit(hits: Mapping[str, pygame.Rect], pos: tuple[int, int], touch: int = 0) -> Optional[str]:
    """The button at ``pos``; for a finger (``touch`` px it needs) the nearest one within that."""
    for k, r in hits.items():
        if r.collidepoint(pos):
            return k
    near = [(abs(pos[1] - r.centery), k) for k, r in hits.items()
            if touch and r.inflate(max(0, touch - r.w), max(0, touch - r.h)).collidepoint(pos)]
    return min(near)[1] if near else None
