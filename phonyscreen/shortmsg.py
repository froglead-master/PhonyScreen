"""Short messages over the phone's picture ("Screenshot saved") and the recording sign (roadmap 10c, item 6a; the owner's
design of 2026-12-22): one bubble however long it is, with a mark that says whether it worked, up long enough to be read; and
a Stop button on the recording sign. Until 0.9.0 every line was a capsule of its own (five in mini mode), good and bad news
looked the same, most went after 2.5 s, and a recording could only be stopped from "⋯" or with a key.

Pure drawing: the window shows one message at a time (``toast``), under the sign. Anything may set ``box["toast"]`` to a
``Message`` from any thread."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional

import pygame

from phonyscreen import chrome, failcard, style

NARROW = failcard.NARROW  # px at 100 %: here (and in mini mode) the sign shows only the time
TOP, BOTTOM, GAP = 44, 34, 6  # px at 100 %: from the picture's top; from its bottom; between the sign and the message
WORDS, INFO, REC = (245, 245, 247), (150, 150, 160), (255, 69, 58)
TICK = (31, 138, 61)


@dataclass(frozen=True)
class Message:
    text: str
    kind: str = "info"  # "ok" (done), "info" or "problem"
    stay: Optional[float] = None  # seconds, where it isn't up to its length: until something else follows ("Sending…")

    @property
    def seconds(self) -> float:
        """3 s, and 1 s for every 20 letters, up to 8; a problem at least 6 (Apple warns about what goes by itself)."""
        if self.stay is not None:
            return self.stay
        return max(min(3.0 + len(self.text) / 20, 8.0), 6.0 if self.kind == "problem" else 0.0)


def ok(text: str) -> Message:
    return Message(text, "ok")


def info(text: str, stay: Optional[float] = None) -> Message:
    return Message(text, "info", stay)


def problem(text: str) -> Message:
    return Message(text, "problem")


def up(m: Message) -> tuple[Message, float]:
    """The message as the window keeps it: until when it's up, counted from now."""
    return m, time.perf_counter() + m.seconds


def _plate(w: int, h: int, radius: float) -> pygame.Surface:
    s = pygame.Surface((w, h), pygame.SRCALPHA)
    s.blit(style.round_rect(w, h, radius, chrome.dark("PILL")), (0, 0))
    s.blit(style.round_rect(w, h, radius, chrome.dark("PANEL_EDGE"), 1), (0, 0))
    return s


_DRAWN: dict[tuple, tuple] = {}


def _kept(key: tuple, draw: Callable[[], tuple]) -> Any:
    if key not in _DRAWN:  # (drawn over every frame while it's up)
        if len(_DRAWN) > 16:
            _DRAWN.clear()
        _DRAWN[key] = draw()
    return _DRAWN[key]


def bubble(m: Message, w: int, ui: float) -> pygame.Surface:
    """The message for a phone picture ``w`` px wide."""
    return _kept(("message", m, w, ui), lambda: (_bubble(m, w, ui),))[0]


def _bubble(m: Message, w: int, ui: float) -> pygame.Surface:
    def p(v: float) -> int:
        return max(1, round(v * ui))

    narrow = w < NARROW * ui
    fs, lh, mark, gap = p(12 if narrow else 13), p(16 if narrow else 18), p(16), p(6 if narrow else 7)
    left, right, pad = p(8 if narrow else 10), p(10 if narrow else 14), p(7)
    room = w - 2 * p(6 if narrow else 10) - left - mark - gap - right
    lines = failcard.even(m.text, fs, room)
    width = left + mark + gap + max(style.measure(ln, fs) for ln in lines) + right
    s = _plate(width, 2 * pad + lh * len(lines), p(17))
    at = (left + mark / 2, pad + lh / 2)
    if m.kind == "ok":
        style.blit_center(s, style.circle(mark, TICK), at)
        style.blit_center(s, style.icon("check", round(mark * 0.7), WORDS), at)
    else:
        style.blit_center(s, style.icon("warning" if m.kind == "problem" else "info", mark,
                                        style.ON_DARK_WARN if m.kind == "problem" else INFO), at)
    y = pad
    for ln in lines:
        img = style.text(ln, fs, WORDS)
        s.blit(img, (left + mark + gap, y + (lh - img.get_height()) // 2))
        y += lh
    return s


def sign(seconds: float, w: int, ui: float, mini: bool, hover: bool = False,
         pressed: bool = False) -> tuple[pygame.Surface, pygame.Rect]:
    """The recording sign: (its picture, its Stop button)."""
    secs = max(0, int(seconds))
    clock = f"{secs // 3600}:{secs // 60 % 60:02d}:{secs % 60:02d}" if secs >= 3600 else f"{secs // 60}:{secs % 60:02d}"
    words = clock if mini or w < NARROW * ui else f"Recording {clock}"
    return _kept(("sign", words, ui, hover, pressed), lambda: _sign(words, ui, hover, pressed))


def _sign(words: str, ui: float, hover: bool, pressed: bool) -> tuple[pygame.Surface, pygame.Rect]:
    def p(v: float) -> int:
        return max(1, round(v * ui))

    h, fs, dot, cross = p(34), p(13), p(9), p(28)
    # (its width is its digits' at their widest: the button keeps its place from second to second)
    text_w = style.measure("".join("0" if c.isdigit() else c for c in words), fs, "semibold")
    width = p(13) + dot + p(8) + text_w + p(10) + cross + p(3)
    s = _plate(width, h, h / 2)
    style.blit_center(s, style.circle(dot, REC), (p(13) + dot / 2, h / 2))
    img = style.text(words, fs, WORDS, "semibold")
    s.blit(img, (p(13) + dot + p(8), (h - img.get_height()) // 2))
    r = pygame.Rect(width - p(3) - cross, (h - cross) // 2, cross, cross)
    s.blit(style.circle(cross, (255, 255, 255, 23 if pressed else 72 if hover else 38)), r.topleft)
    side = p(10)
    sq = pygame.Rect(0, 0, side, side)
    sq.center = r.center
    s.blit(style.round_rect(side, side, p(2), WORDS), sq.topleft)
    return s, r


def places(sizes: list[tuple[int, int]], screen: pygame.Rect, taken: Iterable[pygame.Rect], ui: float) -> list[tuple[int, int]]:
    """Where the sign and the message go, one under the other: near the top, or at the bottom while a card is at the top
    (they hid behind the tips card)."""
    gap = max(1, round(GAP * ui))
    height = sum(h for _w, h in sizes) + gap * (len(sizes) - 1)
    width = max((w for w, _h in sizes), default=0)
    taken = [r for r in taken if r.w and r.h]
    top = min(max(round(TOP * ui), int(screen.h * 0.065)), max(0, (screen.h - height) // 2))  # (a phone on its side is low)
    ys = [screen.y + top, screen.bottom - max(1, round(BOTTOM * ui)) - height]

    def free(y: int) -> bool:
        box = pygame.Rect(screen.centerx - width // 2, y, width, height)
        return screen.contains(box) and not any(box.colliderect(r) for r in taken)

    y = next((y for y in ys if free(y)), ys[0])
    out = []
    for w, h in sizes:
        out.append((screen.centerx - w // 2, y))
        y += h + gap
    return out
