"""How the notification and call cards look (roadmap 10c, item 1; the owner's pick "B" of 2026-12-22: like the bar).

Dark in both themes, in the bar's colour. A message: who (or the app's icon), the name, "app · time", two lines of text and
"Show all" when it's cut; × always there; a stack's count on a small button. Ringing: the name on its own line, wide Decline
and Answer. In a call: one line with Hang Up. Folded (× or a swipe): a small capsule with the caller, or the call's time.

Pure drawing: ``render_card_list`` gives each card's picture and what can be clicked on it; ``notify.py`` decides what shows,
``cardwin.py`` puts it on the screen and moves it. A card whose picture wouldn't change isn't drawn again (``_CACHE``): a
call's timer redraws the call's card alone. No shadow: its pixels would take the clicks meant for what is behind."""

from __future__ import annotations

import contextlib
import time
import unicodedata
from typing import Any, Callable, Optional

import pygame

from phonyscreen import ancs, chrome, style

CARD_W, CARD_GAP, CARD_MARGIN = 344, 10, 16  # px at 100 %: width, space between cards, from the screen's edge
RADIUS, RADIUS_SLIM = 22, 26  # a card's corners; one line only (in a call, message text off)
SHELF = 7  # each note under a stack's top one shows this far
FACE, FACE_RINGING, BADGE = 36, 48, 17
TOUCH = 44  # what a finger needs to hit
GREEN, RED = (26, 127, 55), (198, 42, 30)  # under white words: 5.1 and 5.6 to 1 (Apple asks for 4.5)
LIVE = (48, 209, 88)  # the dot of a call, the folded ringing one's handset
AVATAR = (90, 90, 98)
CATEGORY_COLORS = {ancs.SOCIAL: (36, 148, 63), ancs.EMAIL: (10, 111, 220), ancs.SCHEDULE: (198, 42, 30),
                   ancs.NEWS: (200, 30, 80), ancs.MISSED_CALL: (36, 148, 63), ancs.VOICEMAIL: (36, 148, 63)}
MAX_UNFOLDED = 6  # notes shown when a stack is unfolded (the header counts them all)

# Messaging apps whose title can be a person. The iPhone never says which it is ("social" also covers likes): initials only
# for these and a title that looks like a name, the app's icon for everything else.
TALK = {"com.apple.MobileSMS", "net.whatsapp.WhatsApp", "net.whatsapp.WhatsAppSMB", "ph.telegra.Telegraph",
        "org.whispersystems.signal", "com.facebook.Messenger", "com.viber", "jp.naver.line", "com.tencent.xin"}
KINDS = {ancs.SOCIAL: "New message", ancs.EMAIL: "New email"}  # instead of the text while "Show message text" is off
UNKNOWN_CALLER = "Unknown caller"

Card = tuple[str, pygame.Surface, list, str, str]
_CACHE: dict[str, tuple] = {}  # card key -> (what it was drawn from, the card)


def kind_words(category: int) -> str:
    return KINDS.get(category, "New notification")


def looks_like_a_name(title: str, app: str) -> bool:
    """Letters only, one to four words, not the app's name, not one word in capitals (a bank's "EXAMPLEBANK")."""
    words = title.split()
    if not 1 <= len(words) <= 4 or title.casefold() == app.casefold():
        return False
    if not all(ch.isalpha() or ch in " .'’-" or unicodedata.category(ch).startswith("M") for ch in title):
        return False
    return any(ch.isalpha() for ch in title) and not (len(words) == 1 and len(title) > 1 and title.isupper())


def initials(name: str) -> str:
    words = [w for w in name.replace("+", " ").split() if w[:1].isalpha()]
    if not words:
        return ""
    return (words[0][0] + (words[-1][0] if len(words) > 1 else "")).upper()


def ago(seconds: float) -> str:
    m = int(max(0.0, seconds) // 60)
    return "now" if m < 1 else f"{m} min" if m < 60 else f"{m // 60} h"


def duration(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def clamp(s: str, size: int, room: int, lines: int, weight: str = "regular") -> tuple[list[str], bool]:
    """At most ``lines`` lines, the last one ending in "…" if there was more: (the lines, was it cut)."""
    got = style.wrap(s, size, room, weight) if s else []
    if len(got) <= lines:
        return got, False
    return got[:lines - 1] + [style.ellipsize(" ".join(got[lines - 1:lines + 1]) + " …", size, room, weight)], True


def _lighter(color: tuple, k: float) -> tuple:
    return tuple(min(255, round(v * k)) for v in color[:3])


class _Pen:
    """One card's picture while it's drawn."""

    def __init__(self, ui: float, hover: Optional[str], pressed: Optional[str]) -> None:
        self.ui, self.hover, self.pressed = ui, hover, pressed
        self.hits: list = []
        self.s: pygame.Surface = None  # type: ignore[assignment]
        self.body: tuple[pygame.Rect, float] = (pygame.Rect(0, 0, 0, 0), 0)  # the card without its shelves, its corners

    def p(self, v: float) -> int:
        return max(1, round(v * self.ui))

    def plate(self, w: int, h: int, radius: float, shelves: int = 0) -> None:
        p, bg, edge = self.p, chrome.dark("PILL"), chrome.dark("PANEL_EDGE")
        self.s = pygame.Surface((w, h + round(shelves * SHELF * self.ui)), pygame.SRCALPHA)
        for i in range(shelves, 0, -1):  # the edges of the notes under the top one
            inset, sh = p(12) * i, p(30)
            r = pygame.Rect(inset, h + round(i * SHELF * self.ui) - sh, w - 2 * inset, sh)
            self.s.blit(style.round_rect(r.w, r.h, p(16), _lighter(bg, 0.86 if i == 2 else 0.93)), r.topleft)
            self.s.blit(style.round_rect(r.w, r.h, p(16), edge, 1), r.topleft)
        self.body = pygame.Rect(0, 0, w, h), p(radius)
        self.s.blit(style.round_rect(w, h, p(radius), bg), (0, 0))
        self.s.blit(style.round_rect(w, h, p(radius), edge, 1), (0, 0))

    def line(self, words: str, size: int, color: tuple, x: int, y: int, line_h: int, weight: str = "regular") -> int:
        """A line of words in a line box ``line_h`` high; its right edge."""
        img = style.text(words, size, color, weight)
        self.s.blit(img, (x, y + (line_h - img.get_height()) // 2))
        return x + img.get_width()

    def hit(self, r: pygame.Rect, name: str) -> None:
        self.hits.append(((r.x, r.y, r.w, r.h), name))

    def lit(self, name: str) -> int:
        """0 as it is, 1 the pointer on it, 2 held down."""
        return 2 if self.pressed == name else 1 if self.hover == name and self.pressed is None else 0

    def cross(self, r: pygame.Rect, name: str) -> None:
        lit = self.lit(name)
        if lit:
            self.s.blit(style.circle(r.w, (255, 255, 255, 48 if lit == 2 else 28)), r.topleft)
        style.blit_center(self.s, style.icon("close", self.p(15), style.ON_DARK if lit else chrome.SOFT), r.center)
        self.hit(r, name)

    def pill(self, right: int, cy: int, words: str, name: str, icon: str = "") -> pygame.Rect:
        """A small grey button (a stack's count, Show less), its right edge at ``right``."""
        p = self.p
        size = p(12)
        img = style.text(words, size, (222, 222, 230), "semibold")
        r = pygame.Rect(0, 0, img.get_width() + p(24) + (p(17) if icon else 0), p(28))
        r.right, r.centery = right, cy
        self.s.blit(style.round_rect(r.w, r.h, r.h / 2, (255, 255, 255, (28, 48, 66)[self.lit(name)])), r.topleft)
        self.s.blit(img, (r.x + p(12), r.centery - img.get_height() // 2))
        if icon:
            style.blit_center(self.s, style.icon(icon, p(13), (222, 222, 230)), (r.right - p(12) - p(6.5), r.centery))
        self.hit(r, name)
        return r

    def button(self, r: pygame.Rect, words: str, icon: str, color: tuple, name: str, size: int, icon_px: int, live: bool) -> None:
        """Decline, Answer, Hang Up."""
        c = _lighter(color, (1.0, 1.14, 0.82)[self.lit(name)])
        self.s.blit(style.round_rect(r.w, r.h, r.h / 2, c), r.topleft)
        img, gap = style.text(words, size, style.ON_ACCENT, "semibold"), self.p(8)
        x = r.centerx - (icon_px + gap + img.get_width()) // 2
        style.blit_center(self.s, style.icon(icon, icon_px, style.ON_ACCENT), (x + icon_px / 2, r.centery))
        self.s.blit(img, (x + icon_px + gap, r.centery - img.get_height() // 2))
        if live:
            self.hit(r, name)

    def tile(self, it: Any, r: pygame.Rect, icon: Optional[Callable[[str, int], Optional[pygame.Surface]]]) -> None:
        """The app's icon, or a coloured tile with its letter until that's there."""
        pic = None
        if icon is not None and it.app_id:
            with contextlib.suppress(Exception):
                pic = icon(it.app_id, r.w)
        if pic is not None:
            self.s.blit(pic, r.topleft)
            return
        self.s.blit(style.round_rect(r.w, r.h, r.w * 0.24, CATEGORY_COLORS.get(it.category, (110, 110, 120))), r.topleft)
        style.blit_center(self.s, style.text((it.app[:1] or "•").upper(), max(8, round(r.w * 0.47)), style.ON_ACCENT, "semibold"),
                          r.center)

    def person(self, r: pygame.Rect, name: str, known: bool = True, badge: bool = False) -> None:
        """Initials on a grey disc; a plain figure for a number or an unknown caller. ``badge``: up and left a little,
        clear of the app's icon at the disc's corner (owner 2026-12-23: it made "MO" read as "MQ")."""
        self.s.blit(style.circle(r.w, AVATAR), r.topleft)
        who = initials(name) if known and not any(ch.isdigit() for ch in name) else ""
        if who:
            img = style.text(who, round(r.w * (0.33 if badge else 0.35)), style.ON_DARK, "semibold")
            style.blit_center(self.s, img, (r.centerx - 1.5 * self.ui, r.centery - 3 * self.ui) if badge else r.center)
        else:
            style.blit_center(self.s, style.icon("person", round(r.w * 0.62), style.ON_DARK), r.center)

    def ring(self, name: str) -> None:
        """The keyboard is here: a white ring around the button, or inside the card's edge ("card:KEY")."""
        r, radius = self.body
        if not name.startswith("card:"):
            at = next((pygame.Rect(hit) for hit, n in self.hits if n == name), None)
            if at is None:
                return
            words = name.startswith("all:")  # (Show all: clear of the text above it)
            r = at.inflate(0, -2 * self.p(1)) if words else at.inflate(2 * self.p(3), 2 * self.p(3)).clip(self.s.get_rect())
            radius = self.p(7) if words else r.h / 2
        self.s.blit(style.round_rect(r.w, r.h, radius, style.ON_DARK, max(2, self.p(2))), r.topleft)

    def dim(self) -> None:
        """The card itself held down."""
        self.s.fill((225, 225, 225, 255), special_flags=pygame.BLEND_RGBA_MULT)


def _badge(pen: _Pen, it: Any, face: pygame.Rect, icon: Any) -> None:
    """The app's icon at the corner of a person's disc, with the card's colour around it."""
    p = pen.p
    b = pygame.Rect(0, 0, p(BADGE), p(BADGE))
    b.bottomright = face.right + p(8), face.bottom + p(5)
    ring = b.inflate(2 * p(1.5), 2 * p(1.5))
    pen.s.blit(style.round_rect(ring.w, ring.h, p(6), chrome.dark("PILL")), ring.topleft)
    pen.tile(it, b, icon)


def _note(pen: _Pen, key: str, it: Any, count: int, now: float, icon: Any, expanded: bool) -> bool:
    """A message, alone or on top of its stack. True if its text is cut."""
    p, w = pen.p, pen.p(CARD_W)
    fs, small, row = p(14), p(12), p(FACE)
    x, right = p(10 + FACE + 11), w - p(14)
    lines, cut = clamp(it.text, fs, right - x, 99 if expanded else 2)
    if expanded:
        cut = len(lines) > 2
    slim = not lines
    h = p(8) + row + (p(1) + len(lines) * p(19) + (p(24) if cut else 0) if lines else 0) + p(8)
    pen.plate(w, h, RADIUS_SLIM if slim else RADIUS, min(2, count - 1))
    pen.hit(pygame.Rect(0, 0, w, h), f"open:{key}")
    cy = p(8) + row // 2
    face = pygame.Rect(p(10), p(8), row, row)
    if it.app_id in TALK and it.category != ancs.MISSED_CALL and looks_like_a_name(it.title, it.app):
        pen.person(face, it.title, badge=True)
        _badge(pen, it, face, icon)
    else:
        pen.tile(it, face, icon)
    cross = pygame.Rect(w - p(8) - p(28), cy - p(14), p(28), p(28))
    pen.cross(cross, f"close:{key}")
    end = cross.left - p(8)
    if count > 1:
        end = pen.pill(cross.left - p(6), cy, str(count), f"more:{key}", "chevron_down").left - p(8)
    top = p(8) + (row - p(18) - p(16)) // 2
    pen.line(style.ellipsize(it.title, fs, end - x, "semibold"), fs, style.ON_DARK, x, top, p(18), "semibold")
    tail = f" · {ago(now - it.at)}" + (f" · {kind_words(it.category)}" if it.hidden else "")
    app = style.ellipsize(it.app, small, max(p(20), end - x - style.measure(tail, small)))
    pen.line(style.ellipsize(app + tail, small, end - x), small, chrome.SOFT, x, top + p(18), p(16))
    y = p(8) + row + p(1)
    for ln in lines:
        pen.line(ln, fs, (222, 222, 230), x, y, p(19))
        y += p(19)
    if cut:
        name = f"all:{key}"
        words = "Show less" if expanded else "Show all"
        color = (style.ON_DARK, (255, 255, 255), chrome.SOFT)[pen.lit(name)]
        end = pen.line(words, small, color, x, y, p(24), "semibold")
        pygame.draw.line(pen.s, color, (x, y + p(19)), (end, y + p(19)), max(1, round(pen.ui)))
        pen.hit(pygame.Rect(x - p(6), y, end - x + p(12), p(24)), name)
    return cut


def _header(pen: _Pen, key: str, it: Any, count: int) -> None:
    """An unfolded stack's header: the app and how many, Show less, Clear."""
    p, w, h = pen.p, pen.p(CARD_W), pen.p(38)
    pen.plate(w, h, 19)
    cross = pygame.Rect(w - p(8) - p(28), (h - p(28)) // 2, p(28), p(28))
    pen.cross(cross, f"close:{key}")
    less = pen.pill(cross.left - p(6), h // 2, "Show less", f"collapse:{key}")
    tail = f" · {count}"
    room = less.left - p(8) - p(16)
    app = style.ellipsize(it.app, p(12), room - style.measure(tail, p(12), "semibold"), "semibold")
    pen.line(app + tail, p(12), chrome.SOFT, p(16), 0, h, "semibold")


def _ringing(pen: _Pen, it: Any) -> None:
    p, w = pen.p, pen.p(CARD_W)
    fs, small, face = p(18), p(12), p(FACE_RINGING)
    x = p(14) + face + p(12)
    room = w - x - p(30) - p(14)
    lines, _cut = clamp(it.title, fs, room, 2, "semibold")
    text_h = len(lines) * p(23) + p(16)
    top_h = max(face, text_h)
    h = p(14) + top_h + p(14) + p(44) + p(14)
    pen.plate(w, h, RADIUS)
    pen.hit(pygame.Rect(0, 0, w, p(14) + top_h + p(14)), f"open:{it.key}")
    pen.person(pygame.Rect(p(14), p(14) + (top_h - face) // 2, face, face), it.title, it.title != UNKNOWN_CALLER)
    y = p(14) + (top_h - text_h) // 2
    for ln in lines:
        pen.line(ln, fs, style.ON_DARK, x, y, p(23), "semibold")
        y += p(23)
    # (answering here doesn't bring the call's sound to the PC)
    pen.line(style.ellipsize("Incoming call · sound on the iPhone", small, room), small, chrome.SOFT, x, y, p(16))
    live = it.ended is None  # (it stopped ringing: up a moment longer for "in a call" to take its place)
    bw, by = (w - 2 * p(14) - p(10)) // 2, h - p(14) - p(44)
    for i, (action, words, icon, color) in enumerate((("decline", "Decline", "handset_down", RED),
                                                      ("answer", "Answer", "handset", GREEN))):
        pen.button(pygame.Rect(p(14) + i * (bw + p(10)), by, bw, p(44)), words, icon, color, f"{action}:{it.key}", p(14),
                   p(20), live)
    pen.cross(pygame.Rect(w - p(8) - p(28), p(8), p(28), p(28)), f"fold:{it.key}")


def _in_call(pen: _Pen, it: Any, now_wall: float) -> None:
    p, w, h = pen.p, pen.p(CARD_W), pen.p(52)
    fs, small = p(14), p(12)
    pen.plate(w, h, RADIUS_SLIM)
    pen.hit(pygame.Rect(0, 0, w, h), f"open:{it.key}")
    face = pygame.Rect(p(10), p(8), p(FACE), p(FACE))
    pen.person(face, it.title, it.title != UNKNOWN_CALLER)
    cross = pygame.Rect(w - p(8) - p(28), h // 2 - p(14), p(28), p(28))
    pen.cross(cross, f"fold:{it.key}")
    bw = style.measure("Hang Up", p(13), "semibold") + p(18) + p(8) + p(25)
    b = pygame.Rect(cross.left - p(6) - bw, h // 2 - p(18), bw, p(36))
    pen.button(b, "Hang Up", "handset_down", RED, f"hangup:{it.key}", p(13), p(18), True)
    x = face.right + p(11)
    room, top = b.left - p(8) - x, p(8) + (p(FACE) - p(18) - p(16)) // 2
    pen.line(style.ellipsize(it.title, fs, room, "semibold"), fs, style.ON_DARK, x, top, p(18), "semibold")
    pen.line(style.ellipsize(f"{duration(now_wall - it.started)} · on iPhone", small, room), small, chrome.SOFT, x,
             top + p(18), p(16))


def _folded(pen: _Pen, it: Any, now_wall: float, named: bool) -> None:
    """The small capsule at the card's right end: the iPhone rings on, or the call's time. ``named``: with who it is too,
    while there is another call (owner 2026-12-23)."""
    p, w, h, small = pen.p, pen.p(CARD_W), pen.p(32), pen.p(12)
    name = f"unfold:{it.key}"
    ringing = it.kind == "ringing"
    clock = "" if ringing else duration(now_wall - it.started)
    # (the time's width is its digits' at their widest: the capsule keeps its size from second to second)
    clock_w = style.measure("".join("0" if c.isdigit() else c for c in clock), small, "semibold") if clock else 0
    who = ""
    if ringing or named:
        sep = " · " if clock else ""
        who = style.ellipsize(it.title, small, p(170) - (style.measure(sep, small, "semibold") if sep else 0), "semibold") + sep
    words, text_w = who + clock, (style.measure(who, small, "semibold") if who else 0) + clock_w
    mark = p(15) if ringing else p(9)
    r = pygame.Rect(0, 0, p(12) + mark + p(7) + text_w + p(12), h)
    r.right = w
    pen.s = pygame.Surface((w, h), pygame.SRCALPHA)
    bg = _lighter(chrome.dark("PILL"), (1.0, 1.5, 0.85)[pen.lit(name)])
    pen.s.blit(style.round_rect(r.w, r.h, r.h / 2, bg), r.topleft)
    pen.s.blit(style.round_rect(r.w, r.h, r.h / 2, chrome.dark("PANEL_EDGE"), 1), r.topleft)
    at = (r.x + p(12) + mark / 2, r.centery)
    style.blit_center(pen.s, style.icon("handset", mark, LIVE) if ringing else style.circle(mark, LIVE), at)
    pen.line(words, small, style.ON_DARK, r.x + p(12) + mark + p(7), 0, h, "semibold")
    pen.body = r, r.h / 2
    pen.hit(r, name)


def render_card_list(items: list, groups: list, ui: float, hover: Optional[str] = None, now_wall: Optional[float] = None,
                     icon: Optional[Callable[[str, int], Optional[pygame.Surface]]] = None, unfolded: Any = (),
                     pressed: Optional[str] = None, expanded: Any = (), icon_version: int = 0,
                     cut: Optional[set] = None, now: Optional[float] = None, focus: Optional[str] = None) -> list[Card]:
    """Each card on its own, top down for the top-right corner (calls first, then the newest stack): (key, picture, hit
    rectangles ((x, y, w, h), "action:key") in the card's pixels, what's on top: a new note on a stack changes it, the card
    it unfolds from / folds into or ""). ``groups`` = ``notify.stacks(items)``. A stack in ``unfolded``: its header, then
    each note (the newest keeps the stack's card). A folded call's card is "fold:KEY". ``cut`` collects the items whose text
    doesn't fit (they stay longer)."""
    now_wall = time.time() if now_wall is None else now_wall
    now = time.monotonic() if now is None else now
    # (card key, the key its clicks act on, item, notes on it, unfolds from, what it is)
    several = sum(it.kind in ("ringing", "call") for it in items) > 1
    entries: list[tuple] = [(f"fold:{it.key}" if it.folded else it.key, it.key, it, 1, "", "folded" if it.folded else it.kind)
                            for it in items if it.kind in ("ringing", "call")]
    for k, notes in groups:
        if k in unfolded and len(notes) > 1:
            entries.append((f"head:{k}", k, notes[0], len(notes), k, "head"))
            entries += [(k if i == 0 else n.key, n.key, n, 1, "" if i == 0 else k, "note")
                        for i, n in enumerate(notes[:MAX_UNFOLDED])]
        else:
            entries.append((k, k, notes[0], len(notes), "", "note"))
    out: list[Card] = []
    for card_key, key, it, count, origin, what in entries:
        mine = lambda t: t if t is not None and t.partition(":")[2] == key else None  # noqa: E731, B023
        hov, prs = mine(hover), mine(pressed)
        foc = focus if focus == f"card:{card_key}" else None if (focus or "").startswith("card:") else mine(focus)
        timed = duration(now_wall - it.started) if it.kind == "call" else ago(now - it.at) if what == "note" else ""
        sig = (what, it.key, it.title, it.text, it.app, it.app_id, it.category, it.hidden, it.ended is None, count, ui, hov, prs, foc,
               timed, it.key in expanded, icon_version, it.kind, several and what == "folded", id(style.font(max(1, round(14 * ui)))))
        old = _CACHE.get(card_key)
        if old is None or old[0] != sig:
            pen, was_cut = _Pen(ui, hov, prs), False
            if what == "head":
                _header(pen, key, it, count)
            elif what == "note":
                was_cut = _note(pen, key, it, count, now, icon, it.key in expanded)
            elif what == "folded":
                _folded(pen, it, now_wall, several)
            elif what == "ringing":
                _ringing(pen, it)
            else:
                _in_call(pen, it, now_wall)
            if prs is not None and prs.startswith("open:"):
                pen.dim()
            if foc is not None:
                pen.ring(foc)
            old = _CACHE[card_key] = (sig, pen.s, pen.hits, was_cut)
        if old[3] and cut is not None:
            cut.add(it.key)
        out.append((card_key, old[1], old[2], it.key, origin))
    for gone in set(_CACHE) - {e[0] for e in entries}:
        del _CACHE[gone]
    return out


def is_call(card: tuple) -> bool:
    return any(name.startswith(("hangup:", "answer:", "decline:", "fold:", "unfold:")) for _r, name in card[2])


def fit(cards: list[Card], gap: int, room: int) -> tuple[list[Card], list[Card]]:
    """The cards that fit into ``room`` px, and those that wait for it: calls always stay, messages give way, the oldest
    first (owner 2026-12-23)."""
    calls = [c for c in cards if is_call(c)]
    used = sum(c[1].get_height() + gap for c in calls)
    shown, waiting = list(calls), []
    for c in cards:
        if c in calls:
            continue
        h = c[1].get_height()
        if not waiting and used + h <= room:
            shown.append(c)
            used += h + gap
        else:
            waiting.append(c)
    return shown, waiting


def top_offset(cards: list[Card], gap: int, work_h: int, ui: float, top: int) -> int:
    """How far down the stack starts: ``top``, or less where the calls alone wouldn't fit under it."""
    calls = [c[1].get_height() for c in cards if is_call(c)]
    need = sum(calls) + gap * max(0, len(calls) - 1)
    return max(min(top, work_h - round(CARD_MARGIN * ui) - need), min(top, round(4 * ui)))
