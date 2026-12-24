"""The card under a QR code in the phone's picture (roadmap 10c, item 5; the owner's design of 2026-12-22): the site it opens
on a line of its own, always, with Open link and Copy under it, on every phone size.

Pure drawing: ``card`` gives the picture and the buttons on it, ``place`` where it goes. ``qrscan`` says what a code is."""

from __future__ import annotations

from typing import Optional

import pygame

from phonyscreen import chrome, failcard, qrscan, style

WIDTH = 290  # px at 100 %: the card at most
SMALL, NARROW = 240, 190  # narrower phones: a third line for the site; a fourth, and shorter words on the buttons
BELOW = 8  # under the code
MUTED, WORDS = (168, 168, 176), (245, 245, 247)
Look = tuple[str, str, bool, bool]  # title, small line, does the title lose its beginning (a site) or its end, a link

_DRAWN: dict[tuple, tuple] = {}


def look_of(found: qrscan.Found) -> Look:
    title, small = qrscan.site_of(found.text)
    if found.link:
        return title, small, True, True
    return qrscan.label_of(found.text, 400), "", False, False


def _break(words: str, size: int, width: int, weight: str) -> list[str]:
    """Lines at most ``width`` wide, broken after a dot, a hyphen (never in "xn--") or a space where possible, else anywhere."""
    lines, line = [], ""
    parts, part = [], ""
    for i, ch in enumerate(words):
        part += ch
        if ch in ". " or (ch == "-" and "-" not in words[i - 1:i] + words[i + 1:i + 2]):
            parts.append(part)
            part = ""
    for piece in [*parts, part]:
        if not piece:
            continue
        if style.measure((line + piece).rstrip(), size, weight) <= width:
            line += piece
            continue
        if line:
            lines.append(line)
            line = ""
        while style.measure(piece.rstrip(), size, weight) > width:  # longer than a line by itself
            n = 1
            while n < len(piece) - 1 and style.measure(piece[:n + 1], size, weight) <= width:
                n += 1
            lines.append(piece[:n])
            piece = piece[n:]
        line = piece
    return [ln.rstrip() for ln in (lines + [line] if line else lines)] or [""]


def fit(words: str, size: int, width: int, most: int, keep_end: bool, weight: str = "regular") -> list[str]:
    """In at most ``most`` lines: what doesn't fit goes at the beginning of a site ("…visitors.example"), never at its end,
    the part a site is known by; at the end of any other text."""
    whole = _break(words, size, width, weight)
    if len(whole) <= most:
        return whole
    low, high = 1, len(words) - 1  # how much goes: the least that fits
    while low < high:
        mid = (low + high) // 2
        short = "…" + words[mid:] if keep_end else words[:-mid] + "…"
        if len(_break(short, size, width, weight)) <= most:
            high = mid
        else:
            low = mid + 1
    return _break("…" + words[low:].lstrip(".") if keep_end else words[:-low].rstrip() + "…", size, width, weight)


def _drawable(words: str) -> bool:
    """Segoe UI has every letter of it (no empty boxes: "looks like □□□" says nothing)."""
    return all(style._has_glyph("text", c) or style._has_glyph("emoji", c) for c in words if not c.isspace())


def card(look: Look, w: int, h: int, ui: float, hover: Optional[str] = None, pressed: Optional[str] = None,
         copied: bool = False) -> tuple[pygame.Surface, dict[str, pygame.Rect]]:
    """The card for a phone picture ``w`` x ``h``: (its picture, the buttons on it)."""
    key = (look, w, h, ui, hover, pressed, copied)
    if key not in _DRAWN:
        if len(_DRAWN) > 12:
            _DRAWN.clear()
        for most in (4, 3, 2, 1):  # (fewer lines where it would be taller than the picture: a phone on its side)
            got = _draw(look, w, ui, most, hover, pressed, copied)
            if got[0].get_height() <= h - 2 * max(1, round(4 * ui)):
                break
        _DRAWN[key] = got
    return _DRAWN[key]


def _draw(look: Look, w: int, ui: float, most: int, hover: Optional[str], pressed: Optional[str],
          copied: bool) -> tuple[pygame.Surface, dict[str, pygame.Rect]]:
    def p(v: float) -> int:
        return max(1, round(v * ui))

    title, small, site, link = look
    narrow = w < NARROW * ui
    width = w - p(8) if narrow else min(w - p(16), p(WIDTH))
    left, right, top, bottom, gap = p(12), p(8), p(8), p(10), p(7)
    cross, mark = p(28), 0 if narrow else p(17)
    x = left + (mark + gap if mark else 0)
    room = width - right - cross - gap - x
    fs, lh, ss, sh = p(13), p(17), p(12), p(16)
    lines = fit(title, fs, room, min(most, 4 if narrow else 3 if w < SMALL * ui else 2), site, "semibold")
    if small.startswith(qrscan.FOREIGN) and not _drawable(small):
        small = qrscan.FOREIGN
    notes = fit(small, ss, room, min(most, 4 if narrow else 3), True) if small and not small.startswith(qrscan.FOREIGN) else (
        _foreign(small, ss, room, max(2, min(most, 4))) if small else [])
    words_h = len(lines) * lh + (p(2) + len(notes) * sh if notes else 0)
    head = max(cross, words_h)
    bh, bgap = p(32), p(5 if narrow else 8)
    height = top + head + p(6) + bh + bottom
    s = pygame.Surface((width, height), pygame.SRCALPHA)
    s.blit(style.round_rect(width, height, p(18), chrome.dark("PILL")), (0, 0))
    s.blit(style.round_rect(width, height, p(18), chrome.dark("PANEL_EDGE"), 1), (0, 0))
    y = top + (head - words_h) // 2
    if mark:
        style.blit_center(s, style.icon("qr", mark, WORDS), (left + mark / 2, y + lh / 2 if notes or len(lines) > 1 else top + head / 2))
    for ln in lines:
        img = style.text(ln, fs, WORDS, "semibold")
        s.blit(img, (x, y + (lh - img.get_height()) // 2))
        y += lh
    y += p(2) if notes else 0
    for ln in notes:
        img = style.text(ln, ss, MUTED)
        s.blit(img, (x, y + (sh - img.get_height()) // 2))
        y += sh
    hits: dict[str, pygame.Rect] = {}

    def lit(name: str) -> int:
        return 2 if pressed == name else 1 if hover == name and pressed is None else 0

    r = pygame.Rect(width - right - cross, top + (head - cross) // 2 if len(lines) == 1 and not notes else top, cross, cross)
    if lit("close"):
        s.blit(style.circle(r.w, (255, 255, 255, (0, 28, 48)[lit("close")])), r.topleft)
    style.blit_center(s, style.icon("close", p(14), WORDS), r.center)
    hits["close"] = r
    names = [("open", "Open" if narrow else "Open link")] if link else []
    names.append(("copy", "Copied" if copied else "Copy"))
    x0, x1 = p(6 if narrow else 8), width - p(6 if narrow else 12)
    need = [max(style.measure(t, fs, "semibold"), style.measure("Copied", fs, "semibold") if k == "copy" else 0)
            + 2 * p(8 if narrow else 10) for k, t in names]  # (Copy keeps its width as it says Copied)
    spare = x1 - x0 - sum(need) - bgap * (len(names) - 1)
    bx, by = x0, top + head + p(6)
    for i, (k, t) in enumerate(names):
        end = x1 if i == len(names) - 1 else bx + need[i] + spare // len(names)
        r = pygame.Rect(bx, by, end - bx, bh)
        color = (style.BLUE, style.BLUE_HOVER, style.BLUE_PRESSED)[lit(k)] if k == "open" else (255, 255, 255, (38, 58, 23)[lit(k)])
        s.blit(style.round_rect(r.w, r.h, r.h / 2, color), r.topleft)
        style.blit_center(s, style.text(t, fs, style.ON_ACCENT if k == "open" else WORDS, "semibold"), r.center)
        hits[k] = r
        bx = end + bgap
    return s, hits


def _foreign(small: str, size: int, room: int, most: int) -> list[str]:
    """"Foreign letters, looks like apple.com": those words whole, the name losing its beginning if it's too long."""
    lines = style.wrap(small, size, room)
    if len(lines) <= most and all(style.measure(ln, size) <= room for ln in lines):
        return failcard.even(small, size, room) if len(lines) > 1 else lines
    words, _, name = small.rpartition(" ")
    first = style.wrap(words, size, room)
    return first + fit(name, size, room, max(1, most - len(first)), True)


def place(code: pygame.Rect, screen: pygame.Rect, size: tuple[int, int], ui: float) -> tuple[int, int]:
    """Under the code; a card too tall for the room there moves up over it, never past the picture's edge."""
    side, edge = max(1, round(4 * ui)), max(1, round((10 if screen.h > 260 * ui else 4) * ui))
    x = max(screen.x + side, min(code.centerx - size[0] // 2, screen.right - side - size[0]))
    y = min(code.bottom + max(1, round(BELOW * ui)), screen.bottom - edge - size[1])
    return x, max(screen.y + side, y)
