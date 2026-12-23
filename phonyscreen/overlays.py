"""What the window draws over the phone's picture (moved out of viewer.py, 2026-12-13): the locked phone,
reconnecting, "Couldn't connect", the passcode keypad, the camera pause, the protected-video note, the first
session's tips and the volume pill. Overlays are built once per state (`cached_overlay`)."""
from __future__ import annotations

from functools import lru_cache
from typing import Callable, Optional

import pygame

from phonyscreen import appicon, connectproblem, failcard, starttime, style


KEYPAD_KEYS = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "", "0", "del")
KEYPAD_HEADER = 80  # hint line + "Show passcode screen" button above the digits


def keypad_layout(w: int, h: int) -> tuple[pygame.Rect, dict[str, pygame.Rect]]:
    """Number pad over the lower part of the phone picture (w x h), in picture coordinates."""
    panel = pygame.Rect(int(w * 0.08), int(h * 0.32), int(w * 0.84), int(h * 0.60))
    head = KEYPAD_HEADER
    cols, rows = 3, 4
    cw, rh = panel.width / cols, (panel.height - head) / rows
    size = int(min(cw, rh) * 0.78)
    keys: dict[str, pygame.Rect] = {}
    for i, label in enumerate(KEYPAD_KEYS):
        if not label:
            continue
        cx = panel.left + cw * (i % cols + 0.5)
        cy = panel.top + head + rh * (i // cols + 0.5)
        keys[label] = pygame.Rect(int(cx - size / 2), int(cy - size / 2), size, size)
    bw = int(panel.width * 0.8)
    keys["show"] = pygame.Rect(panel.centerx - bw // 2, panel.top + 36, bw, 34)
    return panel, keys


_OVERLAYS: dict[tuple, pygame.Surface] = {}


def cached_overlay(key: tuple, w: int, h: int, build: Callable[[pygame.Surface], None]) -> pygame.Surface:
    """A transparent w x h surface drawn by ``build`` once per ``key`` (overlays are redrawn every
    video frame; building them takes a few ms, blitting a ready one almost nothing)."""
    surf = _OVERLAYS.get(key)
    if surf is None:
        if len(_OVERLAYS) > 32:
            _OVERLAYS.clear()
        surf = pygame.Surface((max(1, w), max(1, h)), pygame.SRCALPHA)
        build(surf)
        _OVERLAYS[key] = surf
    return surf


def text_size(h: int) -> int:
    """Body text size for a phone picture h px tall (the keypad, the drag hint)."""
    return max(14, h // 62)


def body_size(w: int, h: int, ui: float) -> int:
    """Body text on the locked, paused and connecting screens: 13 px at 100 % (12 on a narrow phone), with Windows'
    scaling (owner 2026-12-22; it was 14 px at any scaling, as small as 9 would be at 100 %), bigger on a big phone."""
    return max(round((12 if w < failcard.NARROW * ui else 13) * ui), h // 62)


KEYPAD_LETTERS = {"2": "ABC", "3": "DEF", "4": "GHI", "5": "JKL", "6": "MNO", "7": "PQRS", "8": "TUV", "9": "WXYZ"}


def draw_keypad(screen: pygame.Surface, y0: int, w: int, h: int) -> None:
    screen.blit(cached_overlay(("keypad", w, h), w, h, lambda s: _build_keypad(s, w, h)), (0, y0))


def _build_keypad(s: pygame.Surface, w: int, h: int) -> None:
    panel, keys = keypad_layout(w, h)
    ts = text_size(h)
    s.fill((0, 0, 0, 150))
    style.blit_center(s, style.text("Enter Passcode", ts + 4, style.ON_DARK, "semibold"), (panel.centerx, panel.top + 16))
    for label, r in keys.items():
        if label == "show":  # iOS may time the passcode screen out; this brings it back
            s.blit(style.round_rect(r.w, r.h, r.h / 2, (255, 255, 255, 46)), r.topleft)
            style.blit_center(s, style.text("Show passcode screen", ts, style.ON_DARK, "semibold"), r.center)
        elif label == "del":
            style.blit_center(s, style.icon("backspace", int(r.width * 0.42), style.ON_DARK), r.center)
        else:
            style.blit_center(s, style.circle(r.width, (255, 255, 255, 46)), r.center)
            letters = KEYPAD_LETTERS.get(label)
            digit = style.text(label, int(r.width * 0.40), style.ON_DARK)
            if letters:
                style.blit_center(s, digit, (r.centerx, r.centery - r.height * 0.09))
                style.blit_center(s, style.text(letters, max(9, int(r.width * 0.115)), style.ON_DARK, "semibold"),
                                  (r.centerx, r.centery + r.height * 0.24))
            else:
                style.blit_center(s, digit, r.center)
    style.blit_center(s, style.text("You can also type it on your keyboard", max(12, ts - 1), (200, 200, 208)),
                      (panel.centerx, min(h - 30, panel.bottom + 20)))


def privacy_blur(picture: pygame.Surface) -> pygame.Surface:
    """A heavily blurred, darkened copy: colours only, nothing readable (no messages on show)."""
    w, h = picture.get_size()
    tiny = pygame.transform.smoothscale(picture, (max(2, w // 96), max(2, h // 96)))  # ~6 x 13 colour blocks
    soft = pygame.transform.smoothscale(tiny, (max(2, w // 24), max(2, h // 24)))  # spread them out
    out = pygame.transform.smoothscale(soft, (w, h))
    shade = pygame.Surface((w, h), pygame.SRCALPHA)
    shade.fill((0, 0, 0, 120))
    out.blit(shade, (0, 0))
    return out


def draw_locked(screen: pygame.Surface, y0: int, w: int, h: int, title: str, ui: float = 1.0) -> None:
    screen.blit(cached_overlay(("locked", w, h, title, ui), w, h, lambda s: _build_locked(s, w, h, title, ui=ui)), (0, y0))


# Protected video (DRM): the phone blanks it in the stream, the sound still comes (Netflix, 2026-12-12)
PROTECTED_SECONDS = 4.0  # all black this long while the sound plays -> the note (longer than a fade to black)
SOUND_RECENT = 1.0  # sound heard within this long counts as playing
PROTECTED_TEXT = "If this is a protected video, watch it on the iPhone"


class BlackWithSound:
    """Notices the picture going fully black while the iPhone's sound keeps playing: a protected video
    (the phone blanks DRM video in the stream itself). Only a picture that was not black just before, and
    went black while the sound played, counts: a podcast or music app with a dark screen still has text,
    a stream that starts black never had a picture, and a fade to black is over before PROTECTED_SECONDS."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.lit = False  # the last frame had a picture
        self.black_t: Optional[float] = None  # when the picture went black
        self.armed = False  # it went black right after a picture, with sound playing

    def frame(self, black: bool, sound: bool, now: float) -> None:
        if not black:
            self.lit, self.black_t, self.armed = True, None, False
        elif self.black_t is None:
            self.black_t, self.armed = now, self.lit and sound
            self.lit = False

    def showing(self, sound: bool, screen_active: bool, now: float) -> bool:
        return (screen_active and sound and self.armed and self.black_t is not None
                and now - self.black_t >= PROTECTED_SECONDS)


def draw_protected(screen: pygame.Surface, y0: int, w: int, h: int, ui: float) -> None:
    """A quiet note in the middle of the black picture: it's not PhonyScreen that's broken."""
    def build(s: pygame.Surface) -> None:
        fs = max(12, round(13 * ui))
        pad = max(1, round(14 * ui))
        room = max(60, w - 2 * pad - round(48 * ui))
        head, _sep, tail = PROTECTED_TEXT.partition(", ")  # broken after the comma, not before "the iPhone"
        lines = [ln for part in (head + _sep.strip(), tail) if part for ln in style.wrap(part, fs, room)]
        imgs = [style.text(t, fs, style.ON_DARK_SOFT) for t in lines]
        icon = max(1, round(22 * ui))
        gap = max(1, round(8 * ui))
        bw = max(i.get_width() for i in imgs) + 2 * pad
        bh = pad + icon + gap + sum(i.get_height() for i in imgs) + pad
        box = pygame.Rect(0, 0, bw, bh)
        box.center = (w // 2, h // 2)
        s.blit(style.round_rect(bw, bh, max(1, round(16 * ui)), (28, 28, 31, 235)), box.topleft)
        s.blit(style.round_rect(bw, bh, max(1, round(16 * ui)), (255, 255, 255, 30), 1), box.topleft)
        style.blit_center(s, style.icon("speaker", icon, style.ON_DARK_MUTED), (box.centerx, box.top + pad + icon // 2))
        y = box.top + pad + icon + gap
        for img in imgs:
            style.blit_center(s, img, (box.centerx, y + img.get_height() // 2))
            y += img.get_height()

    screen.blit(cached_overlay(("protected", w, h, ui), w, h, build), (0, y0))


CAMERA_TITLE = "iPhone camera is on"
CAMERA_TEXT = "The mirror comes back when the camera closes."


# The first session's tips (v0.6 R22): what a new user can't guess, each with the Shortcuts page's picture
TIPS = ((("g_phone", "c_home"), "Home: drag up from below the screen"),
        (("g_mouse", "m_rbutton"), "Touch and hold: right-click"),
        (("dev_keyboard", ""), "Open an app: Ctrl + Space"))


def tips_card(width: int, ui: float, hover: Optional[str] = None) -> tuple[pygame.Surface, dict[str, pygame.Rect]]:
    """The tips card (dark, over the phone's picture) and its buttons in the card's own pixels."""
    def p(v: float) -> int:
        return max(1, round(v * ui))

    fs, small = max(12, round(13 * ui)), max(11, round(12 * ui))
    pad, gs, row = p(14), p(30), p(38)
    head = style.text("Quick tips", fs + 1, style.ON_DARK, "semibold")
    more = style.text("More: Settings › Input", small, style.ON_DARK_MUTED)
    bh = p(30)
    h = pad + head.get_height() + p(8) + row * len(TIPS) + p(6) + bh + pad
    s = pygame.Surface((width, h), pygame.SRCALPHA)
    s.blit(style.round_rect(width, h, p(16), (28, 28, 31, 245)), (0, 0))
    s.blit(style.round_rect(width, h, p(16), (70, 70, 76), 1), (0, 0))
    hits: dict[str, pygame.Rect] = {}
    s.blit(head, (pad, pad))
    close = pygame.Rect(width - pad - p(22), pad - p(3), p(22), p(22))
    if hover == "close":
        s.blit(style.circle(close.w, (255, 255, 255, 40)), close.topleft)
    style.blit_center(s, style.icon("close", p(13), style.ON_DARK_SOFT), close.center)
    hits["close"] = close
    y = pad + head.get_height() + p(8)
    for (frame, motion), words in TIPS:
        s.blit(style.icon(frame, gs, style.ON_DARK_MUTED), (pad, y + (row - gs) // 2))
        if motion:
            s.blit(style.icon(motion, gs, style.ACCENT), (pad, y + (row - gs) // 2))
        text = style.text(style.ellipsize(words, fs, width - 3 * pad - gs), fs, style.ON_DARK_SOFT)
        s.blit(text, (pad + gs + p(12), y + (row - text.get_height()) // 2))
        y += row
    y += p(6)
    label = style.text("Got it", small, style.ON_ACCENT, "semibold")
    ok = pygame.Rect(0, y, label.get_width() + p(28), bh)
    ok.right = width - pad
    s.blit(style.round_rect(ok.w, ok.h, ok.h / 2, style.BLUE_HOVER if hover == "ok" else style.BLUE), ok.topleft)
    style.blit_center(s, label, ok.center)
    hits["ok"] = ok
    if more.get_width() <= ok.left - pad - p(8):
        s.blit(more, (pad, ok.centery - more.get_height() // 2))
    return s, hits


# The one-time support card (support.py; owner's pick 2026-12-14: like the tips card)
SUPPORT_HEAD = "Enjoying PhonyScreen?"
SUPPORT_TEXT = "It's free and open source. If it saves you time, a tip helps keep it going."


def support_card(width: int, ui: float, hover: Optional[str] = None,
                 icon: Optional[dict] = None) -> tuple[pygame.Surface, dict[str, pygame.Rect]]:
    """The support card (dark, over the phone's picture, like the tips card): Support, Not now and ×. ``icon`` (a
    dict) gets the coffee icon's centre, size and colour, for its steam on hover (steam.py)."""
    def p(v: float) -> int:
        return max(1, round(v * ui))

    fs, small = max(12, round(13 * ui)), max(11, round(12 * ui))
    pad, bh = p(14), p(30)
    head = style.text(SUPPORT_HEAD, fs + 1, style.ON_DARK, "semibold")
    lines = style.wrap(SUPPORT_TEXT, fs, width - 2 * pad)
    line_h = style.font(fs).get_linesize()
    h = pad + head.get_height() + p(6) + line_h * len(lines) + p(12) + bh + pad
    s = pygame.Surface((width, h), pygame.SRCALPHA)
    s.blit(style.round_rect(width, h, p(16), (28, 28, 31, 245)), (0, 0))
    s.blit(style.round_rect(width, h, p(16), (70, 70, 76), 1), (0, 0))
    hits: dict[str, pygame.Rect] = {}
    s.blit(head, (pad, pad))
    close = pygame.Rect(width - pad - p(22), pad - p(3), p(22), p(22))
    if hover == "close":
        s.blit(style.circle(close.w, (255, 255, 255, 40)), close.topleft)
    style.blit_center(s, style.icon("close", p(13), style.ON_DARK_SOFT), close.center)
    hits["close"] = close
    y = pad + head.get_height() + p(6)
    for line in lines:
        s.blit(style.text(line, fs, style.ON_DARK_SOFT), (pad, y))
        y += line_h
    y += p(12)
    glyph = p(15)
    label = style.text("Support", small, style.ON_ACCENT, "semibold")
    ok = pygame.Rect(0, y, label.get_width() + glyph + p(34), bh)
    ok.right = width - pad
    s.blit(style.round_rect(ok.w, ok.h, ok.h / 2, style.BLUE_HOVER if hover == "support" else style.BLUE), ok.topleft)
    style.blit_center(s, style.icon("coffee", glyph, style.ON_ACCENT), (ok.x + p(14) + glyph // 2, ok.centery))
    if icon is not None:
        icon.update(centre=(ok.x + p(14) + glyph // 2, ok.centery), size=glyph, color=style.ON_ACCENT)
    s.blit(label, (ok.x + p(20) + glyph, ok.centery - label.get_height() // 2))
    hits["support"] = ok
    later_label = style.text("Not now", small, style.ON_DARK_SOFT)
    later = pygame.Rect(0, y, later_label.get_width() + p(28), bh)
    later.right = ok.left - p(8)
    if hover == "later":
        s.blit(style.round_rect(later.w, later.h, later.h / 2, (255, 255, 255, 30)), later.topleft)
    style.blit_center(s, later_label, later.center)
    hits["later"] = later
    return s, hits


def draw_drag_hint(screen: pygame.Surface, y0: int, w: int, h: int, title: str, sub: str, ok: bool, ui: float) -> None:
    """Files dragged over the window (v0.7 R17): the screen dims, a dashed-free outline and what a drop does."""
    def build(s: pygame.Surface) -> None:
        def p(v: float) -> int:
            return max(1, round(v * ui))

        s.fill((0, 0, 0, 170))
        m = p(14)
        color = style.ACCENT if ok else (150, 150, 158)
        s.blit(style.round_rect(w - 2 * m, h - 2 * m, p(28), color, max(2.0, 2.5 * ui)), (m, m))
        cx, cy = w // 2, int(h * 0.44)
        d = max(76, min(w, h) // 4)
        style.blit_center(s, style.circle(d, (*color[:3], 60)), (cx, cy))
        style.blit_center(s, style.icon("drop" if ok else "close", int(d * 0.46), style.ON_DARK), (cx, cy))
        y = cy + d // 2 + p(22)
        head = style.text(title, max(18, h // 36), style.ON_DARK, "semibold")
        style.blit_center(s, head, (cx, y + head.get_height() // 2))
        y += head.get_height() + p(6)
        ts = text_size(h) + 1
        for line in style.wrap(sub, ts, w - p(56)):
            img = style.text(line, ts, (222, 222, 230))
            style.blit_center(s, img, (cx, y + img.get_height() // 2))
            y += img.get_height()

    screen.blit(cached_overlay(("drag", w, h, title, sub, ok, ui), w, h, build), (0, y0))


DROP_CARD_TITLE = "On the iPhone's clipboard"



PASSCODE_CARD_TITLE = "Enter your passcode"
PASSCODE_CARD_LINE = "Type it on your keyboard."


def passcode_card(width: int, ui: float, typed: int = 0,
                  hover: Optional[str] = None) -> tuple[pygame.Surface, dict[str, pygame.Rect]]:
    """After a click woke the phone (owner 2026-12-14: the number pad only on request): type the passcode on the
    keyboard, or open the number pad. ``typed``: digits typed so far (dots, never the digits)."""
    def p(v: float) -> int:
        return max(1, round(v * ui))

    fs, small = max(12, round(13 * ui)), max(11, round(12 * ui))
    pad, bh = p(14), p(30)
    head = style.text(PASSCODE_CARD_TITLE, fs + 1, style.ON_DARK, "semibold")
    words = style.text(PASSCODE_CARD_LINE, small, style.ON_DARK_SOFT)
    dots = style.text(" ".join("\u2022" * max(1, typed)), fs + 6, style.ON_DARK)  # as on the iPhone
    line = dots if typed else words
    line_h = max(words.get_height(), dots.get_height())  # the same height either way: the card doesn't jump
    h = pad + head.get_height() + p(6) + line_h + p(12) + bh + pad
    s = pygame.Surface((width, h), pygame.SRCALPHA)
    s.blit(style.round_rect(width, h, p(16), (28, 28, 31, 245)), (0, 0))
    s.blit(style.round_rect(width, h, p(16), (70, 70, 76), 1), (0, 0))
    hits: dict[str, pygame.Rect] = {}
    s.blit(head, (pad, pad))
    close = pygame.Rect(width - pad - p(22), pad - p(3), p(22), p(22))
    if hover == "close":
        s.blit(style.circle(close.w, (255, 255, 255, 40)), close.topleft)
    style.blit_center(s, style.icon("close", p(13), style.ON_DARK_SOFT), close.center)
    hits["close"] = close
    y = pad + head.get_height() + p(6)
    s.blit(line, (pad, y + (line_h - line.get_height()) // 2))
    y += line_h + p(12)
    img = style.text("Number pad", small, style.ON_DARK, "semibold")
    r = pygame.Rect(0, y, img.get_width() + p(28), bh)
    r.right = width - pad
    s.blit(style.round_rect(r.w, r.h, r.h / 2, (255, 255, 255, 60 if hover == "pad" else 36)), r.topleft)
    style.blit_center(s, img, r.center)
    hits["pad"] = r
    return s, hits


def drop_card(width: int, ui: float, kind: str, lines: list[str], opened: bool,
              hover: Optional[str] = None) -> tuple[pygame.Surface, dict[str, pygame.Rect]]:
    """After a drop (v0.7 R17): what to do with it, and buttons that do it. ``kind`` "files": Open Files (blue until
    pressed), the lines say how to paste there (Files' own Paste: it ignores Cmd+V, dropfile.paste_where); "paste":
    Paste."""
    def p(v: float) -> int:
        return max(1, round(v * ui))

    fs, small = max(12, round(13 * ui)), max(11, round(12 * ui))
    pad, bh = p(14), p(30)
    head = style.text(DROP_CARD_TITLE, fs + 1, style.ON_DARK, "semibold")
    wrapped = [ln for t in lines for ln in style.wrap(t, small, width - 2 * pad)]
    line_h = small + p(5)
    h = pad + head.get_height() + p(6) + line_h * len(wrapped) + p(10) + bh + pad
    s = pygame.Surface((width, h), pygame.SRCALPHA)
    s.blit(style.round_rect(width, h, p(16), (28, 28, 31, 245)), (0, 0))
    s.blit(style.round_rect(width, h, p(16), (70, 70, 76), 1), (0, 0))
    hits: dict[str, pygame.Rect] = {}
    s.blit(head, (pad, pad))
    close = pygame.Rect(width - pad - p(22), pad - p(3), p(22), p(22))
    if hover == "close":
        s.blit(style.circle(close.w, (255, 255, 255, 40)), close.topleft)
    style.blit_center(s, style.icon("close", p(13), style.ON_DARK_SOFT), close.center)
    hits["close"] = close
    y = pad + head.get_height() + p(6)
    for ln in wrapped:
        s.blit(style.text(ln, small, style.ON_DARK_SOFT), (pad, y))
        y += line_h
    y += p(10)
    right = width - pad
    buttons = [("files", "Open Files", not opened)] if kind == "files" else [("paste", "Paste", True)]
    for key, label, primary in buttons:
        img = style.text(label, small, style.ON_ACCENT if primary else style.ON_DARK, "semibold")
        r = pygame.Rect(0, y, img.get_width() + p(28), bh)
        r.right = right
        if primary:
            color = style.BLUE_HOVER if hover == key else style.BLUE
        else:
            color = (255, 255, 255, 60 if hover == key else 36)
        s.blit(style.round_rect(r.w, r.h, r.h / 2, color), r.topleft)
        style.blit_center(s, img, r.center)
        hits[key] = r
        right = r.left - p(8)
    return s, hits


REPORT_CARD_TITLE = "Report saved in Downloads"
REPORT_CARD_LINES = ("Attach it to the form on GitHub. Issues there are public.",
                     "The log leaves out your name, iPhone ID, what you type, the clipboard, notifications and photos.")
REPORT_CARD_EMAIL = "No GitHub account? Send it by email"


def report_card(width: int, ui: float, hover: Optional[str] = None) -> tuple[pygame.Surface, dict[str, pygame.Rect]]:
    """After Settings › Help › Report an issue saved its zip (UX review 2026-12-15: two windows at once, the browser
    and Explorer, with no word on how they relate, confused): what it is, that GitHub is public, what the log leaves
    out; Open the form (blue), Show the file, ×, and an e-mail line for those without a GitHub account. On a narrow
    phone (Small at 150 %) the title and the e-mail line wrap and the buttons stack, the blue one on top; on the
    smallest one everything is a little closer together. Its text follows Windows' scaling at every size (0.9.0)."""
    tight = width < failcard.NARROW * ui

    def p(v: float) -> int:
        return max(1, round(v * ui))

    fs, small = max(12, round(13 * ui)), max(11, round(12 * ui))
    pad, bh, gap = p(11 if tight else 14), p(30), p(6 if tight else 8)
    inner = width - 2 * pad
    close_w = p(22)
    heads = [style.text(t, fs + 1, style.ON_DARK, "semibold")
             for t in style.wrap(REPORT_CARD_TITLE, fs + 1, inner - close_w - p(6))]
    head_h = sum(im.get_height() for im in heads)
    wrapped = [ln for t in REPORT_CARD_LINES for ln in style.wrap(t, small, inner)]
    line_h = small + p(4 if tight else 5)
    labels = (("form", "Open the form", True), ("file", "Show the file", False))
    imgs = {k: style.text(t, small, style.ON_ACCENT if primary else style.ON_DARK, "semibold") for k, t, primary in labels}
    side_by_side = sum(im.get_width() + p(28) for im in imgs.values()) + gap <= inner
    buttons_h = bh if side_by_side else 2 * bh + gap
    email_lines = style.wrap(REPORT_CARD_EMAIL, small, inner)
    email_h = len(email_lines) * line_h
    h = pad + head_h + p(6) + line_h * len(wrapped) + p(10) + buttons_h + p(12) + email_h + pad
    s = pygame.Surface((width, h), pygame.SRCALPHA)
    s.blit(style.round_rect(width, h, p(16), (28, 28, 31, 255)), (0, 0))  # opaque: over the "Couldn't connect"
    s.blit(style.round_rect(width, h, p(16), (70, 70, 76), 1), (0, 0))  # screen the app's name showed through
    hits: dict[str, pygame.Rect] = {}
    y = pad
    for im in heads:
        s.blit(im, (pad, y))
        y += im.get_height()
    close = pygame.Rect(width - pad - close_w, pad - p(3), close_w, close_w)
    if hover == "close":
        s.blit(style.circle(close.w, (255, 255, 255, 40)), close.topleft)
    style.blit_center(s, style.icon("close", p(13), style.ON_DARK_SOFT), close.center)
    hits["close"] = close
    y += p(6)
    for ln in wrapped:
        s.blit(style.text(ln, small, style.ON_DARK_SOFT), (pad, y))
        y += line_h
    y += p(10)
    right = width - pad
    for key, _label, primary in labels:
        img = imgs[key]
        if side_by_side:
            r = pygame.Rect(0, y, img.get_width() + p(28), bh)
            r.right = right
            right = r.left - gap
        else:  # stacked, full width
            r = pygame.Rect(pad, y, inner, bh)
            y += bh + gap
        if primary:
            color = style.BLUE_HOVER if hover == key else style.BLUE
        else:
            color = (255, 255, 255, 60 if hover == key else 36)
        s.blit(style.round_rect(r.w, r.h, r.h / 2, color), r.topleft)
        style.blit_center(s, img, r.center)
        hits[key] = r
    y = (y + bh if side_by_side else y - gap) + p(12)
    color = style.ACCENT if hover == "email" else style.ON_DARK_SOFT
    area = None
    for ln in email_lines:
        im = style.text(ln, small, color)
        er = im.get_rect(topleft=(pad, y))
        s.blit(im, er.topleft)
        pygame.draw.line(s, color, (er.left, er.bottom), (er.right, er.bottom))
        area = er if area is None else area.union(er)
        y += line_h
    if area is not None:
        hits["email"] = area.inflate(p(8), p(8))
    return s, hits


def draw_camera_on(screen: pygame.Surface, y0: int, w: int, h: int, ui: float = 1.0) -> None:
    """Over the blurred last picture while the phone's camera is on (streams paused: docs/FINDINGS.md #22)."""
    screen.blit(cached_overlay(("camera", w, h, ui), w, h,
                               lambda s: _build_locked(s, w, h, CAMERA_TITLE, CAMERA_TEXT, icon="camera", ui=ui)), (0, y0))


HELLO_TITLE = "iPhone hidden"
HELLO_CLICK = "Click to show it with Windows Hello"
HELLO_ASKING = "Confirm it's you in Windows Hello"


def draw_hello(screen: pygame.Surface, y0: int, w: int, h: int, asking: bool, note: str = "", ui: float = 1.0) -> None:
    """Instead of the picture until Windows Hello says it's the user (v0.7 R13; hello.py): no picture,
    not even blurred."""
    sub = note or (HELLO_ASKING if asking else HELLO_CLICK)  # (asking: "Answer Windows Hello first")
    screen.blit(cached_overlay(("hello", w, h, sub, ui), w, h,
                               lambda s: _build_locked(s, w, h, HELLO_TITLE, sub, icon="lock", ui=ui)), (0, y0))


PAUSED_TITLE = "Paused"
PAUSED_TEXT = "Not used for a while. Click to resume."


def draw_paused(screen: pygame.Surface, y0: int, w: int, h: int, ui: float = 1.0) -> None:
    """Over the blurred last picture after a while with no input (Pause when idle, v0.7 R14)."""
    screen.blit(cached_overlay(("paused", w, h, ui), w, h,
                               lambda s: _build_locked(s, w, h, PAUSED_TITLE, PAUSED_TEXT, icon="pause", ui=ui)), (0, y0))


def draw_reconnecting(screen: pygame.Surface, y0: int, w: int, h: int, status: str, t: float, ui: float = 1.0) -> None:
    """Over the blurred last picture while a lost connection is rebuilt: what is happening right now."""
    title = "Reconnecting to your iPhone"
    sub = status if status and status != "Reconnecting..." else "The connection was lost"
    screen.blit(cached_overlay(("reconnecting", w, h, sub, ui), w, h,
                               lambda s: _build_locked(s, w, h, title, sub, icon=None, ui=ui)), (0, y0))
    d, cy = _disc(w, h)
    style.blit_center(screen, style.spinner(int(d * 0.42), int(t * 12) % 12, style.ON_DARK), (w // 2, y0 + cy))


def _disc(w: int, h: int) -> tuple[int, int]:
    """The frosted disc: its size, and how far down its middle is (higher up on a phone on its side)."""
    return (max(76, min(w, h) // 4), int(h * 0.44)) if h >= 2.2 * 76 else (max(24, round(h * 0.36)), round(h * 0.26))


def _build_locked(s: pygame.Surface, w: int, h: int, title: str, sub: str = "Click to wake",
                  icon: Optional[str] = "", ui: float = 1.0) -> None:
    cx = w // 2
    d, cy = _disc(w, h)
    style.blit_center(s, style.circle(d, (255, 255, 255, 38)), (cx, cy))  # frosted disc
    style.blit_center(s, style.round_rect(d, d, d / 2, (255, 255, 255, 90), 1.5), (cx, cy))
    if icon == "":
        icon = "phone" if title.startswith("Waiting") else "lock"
    if icon:
        style.blit_center(s, style.icon(icon, int(d * 0.46), style.ON_DARK), (cx, cy))
    ts, side = body_size(w, h, ui), round(10 * ui)
    hs = max(round((14 if w < failcard.NARROW * ui else 16) * ui), h // 36)
    y = cy + d // 2 + min(round(16 * ui), h // 20)
    for words, size, color, weight in ((title, hs, style.ON_DARK, "semibold"), (sub, ts, (222, 222, 230), "regular")):
        for line in failcard.even(words, size, w - 2 * side, weight):
            img = style.text(line, size, color, weight)
            style.blit_center(s, img, (cx, y + img.get_height() // 2))
            y += img.get_height()
        y += min(round(4 * ui), h // 60)


def draw_start_steps(screen: pygame.Surface, cx: int, y: int, w: int, step: int, detail: str, t: float,
                     ts: int) -> int:
    """The connecting screen's steps (v0.7 R6): done ones ticked, the current one with a spinner, the rest
    dim; under them only what the user has to do (``detail``). Returns the y under it."""
    row = ts + max(14, ts // 2 + 8)
    labels = [style.text(name, ts, style.ON_DARK if i == step else style.ON_DARK_MUTED,
                         "semibold" if i == step else "regular") for i, name in enumerate(starttime.STEPS)]
    mark = ts + 4
    width = mark + 10 + max(img.get_width() for img in labels)
    x = cx - width // 2
    for i, img in enumerate(labels):
        c = (x + mark // 2, y + row // 2)
        if i < step:
            style.blit_center(screen, style.circle(mark, style.GREEN), c)
            style.blit_center(screen, style.icon("check", max(8, mark - 6), style.ON_ACCENT), c)
        elif i == step:
            style.blit_center(screen, style.spinner(mark, int(t * 12) % 12, style.ON_DARK), c)
        else:
            style.blit_center(screen, style.round_rect(mark, mark, mark / 2, (255, 255, 255, 70), 1.5), c)
        screen.blit(img, (x + mark + 10, y + (row - img.get_height()) // 2))
        y += row
    y += 8
    for line in style.wrap(detail, ts - 1, w - 64) if detail else ():
        img = style.text(line, ts - 1, style.ON_DARK_SOFT)
        screen.blit(img, (cx - img.get_width() // 2, y))
        y += img.get_height() + 2
    return y


def connecting_background(w: int, h: int) -> pygame.Surface:
    """The connecting / "Couldn't connect" screen's background (the report card clears the app's name with it)."""
    return style.vertical_gradient(w, h, (36, 36, 40), (14, 14, 16))


def draw_connecting(screen: pygame.Surface, y0: int, w: int, h: int, status: str, failed: bool, t: float,
                    body: bool = True, problem: Optional[connectproblem.Problem] = None,
                    retry_in: Optional[float] = None, ui: float = 1.0,
                    mouse: tuple[int, int] = (-1, -1), step: Optional[int] = None,
                    keep: Optional[list] = None, pressed: Optional[str] = None, searching: bool = False,
                    level: float = 1.0, below: int = 0) -> dict[str, pygame.Rect]:
    """Shown until the first video frame: app icon and name, then progress (spinner) or why it couldn't
    connect, on a card with Try again / Open setup / Get help (R4; failcard.py). Returns the buttons' rects (in
    ``screen``); ``keep`` (a list) gets the rect that must stay readable: the card down to its buttons (the report
    card keeps clear of it). ``level``: how far the card has come in (0..1)."""
    hits: dict[str, pygame.Rect] = {}
    screen.blit(connecting_background(w, h), (0, y0))
    if not body:
        return hits
    cx, ts = w // 2, body_size(w, h, ui)
    name = style.text("PhonyScreen", max(round(17 * ui), h // 32), style.ON_DARK, "semibold")
    if failed:
        problem = problem or connectproblem.UNKNOWN
        keys = ["download"] if problem.download else ["setup", "retry"] if problem.setup else ["retry", "setup"]
        hits, top = _failure_card(screen, y0, w, h, ui, CONNECT_FAILED_TITLE, problem, retry_in, keys + ["help"], mouse,
                                  pressed, keep, searching, level, below)
        size, gap = round(44 * ui), round(10 * ui)
        head = size + gap + name.get_height()
        if top - y0 >= head + 2 * round(14 * ui):  # the app's icon and name above it, where there's room
            y = y0 + (top - y0 - head) // 2
            style.blit_center(screen, app_icon(size), (cx, y + size // 2))
            screen.blit(name, (cx - name.get_width() // 2, y + size + gap))
        return hits
    size = max(round(44 * ui), w // 6)
    cy = y0 + int(h * 0.36)
    style.blit_center(screen, app_icon(size), (cx, cy))
    y = cy + size // 2 + 16
    screen.blit(name, (cx - name.get_width() // 2, y))
    y += name.get_height() + 30
    if step is not None:  # three named steps (v0.7 R6, starttime.py)
        draw_start_steps(screen, cx, y, w, step, starttime.detail(status), t, ts)
        return hits
    style.blit_center(screen, style.spinner(24, int(t * 12) % 12, style.ON_DARK_MUTED), (cx, y + 12))
    y += 40
    for line in style.wrap(status, ts, w - 72):
        img = style.text(line, ts, style.ON_DARK_MUTED)
        screen.blit(img, (cx - img.get_width() // 2, y))
        y += img.get_height() + 2
    return hits


CONNECT_FAILED_TITLE = "Couldn't connect"
RECONNECT_FAILED_TITLE = "Couldn't reconnect"


def draw_reconnect_failed(screen: pygame.Surface, y0: int, w: int, h: int, status: str,
                          problem: Optional[connectproblem.Problem], retry_in: Optional[float] = None,
                          ui: float = 1.0, mouse: tuple[int, int] = (-1, -1),
                          keep: Optional[list] = None, searching: bool = False, pressed: Optional[str] = None,
                          level: float = 1.0, below: int = 0) -> dict[str, pygame.Rect]:
    """Over the blurred last picture once reconnecting has taken a while (#240, ``mirror.reconnect_stuck``): why
    (``mirror.stuck_problem``), with Try again / Get help / Report an issue (Open setup first when it's the way
    out), the same card as "Couldn't connect". The tries go on behind it, so Try again is always there (during a try
    it starts the Wi-Fi search's next scan); ``searching`` = just clicked: it reads "Searching…". Returns the
    buttons' rects (in ``screen``)."""
    screen.blit(cached_overlay(("reconnect-shade", w, h), w, h, lambda s: s.fill((0, 0, 0, 70))), (0, y0))
    problem = problem or connectproblem.UNKNOWN
    keys = ["download"] if problem.download else ["setup", "retry"] if problem.setup else ["retry"]
    return _failure_card(screen, y0, w, h, ui, RECONNECT_FAILED_TITLE, problem, retry_in, keys + ["help", "report"], mouse,
                         pressed, keep, searching, level, below)[0]


def _failure_card(screen: pygame.Surface, y0: int, w: int, h: int, ui: float, title: str,
                  problem: connectproblem.Problem, retry_in: Optional[float], keys: list[str], mouse: tuple[int, int],
                  pressed: Optional[str], keep: Optional[list], searching: bool, level: float,
                  below: int = 0) -> tuple[dict[str, pygame.Rect], int]:
    """failcard.py's card in the middle of the picture: (the buttons' rects in ``screen``, its top). ``below``: what the
    report card takes at the bottom: this one moves up, or gives way to it where both don't fit."""
    surf, places, words = failcard.card(w, h, ui, title, problem, retry_in, keys, None, pressed, searching)
    if below and surf.get_height() + below + round(12 * ui) > h:
        return {}, y0
    x, y = (w - surf.get_width()) // 2, y0 + (h - below - surf.get_height()) // 2
    hover = failcard.hit(places, (mouse[0] - x, mouse[1] - y))
    if hover is not None:
        surf = failcard.card(w, h, ui, title, problem, retry_in, keys, hover, pressed, searching)[0]
    failcard.draw_at(screen, surf, (x, y), level, ui)
    failcard.shown(surf, (x, y))
    if keep is not None:
        keep.append(words.move(x, y))
    return {k: r.move(x, y) for k, r in places.items()}, y


@lru_cache(maxsize=8)
def app_icon(size: int) -> pygame.Surface:
    """The app icon (drawn by phonyscreen/appicon.py, like the exe's .ico) as a pygame surface."""
    img = appicon.render(size)
    return pygame.image.frombytes(img.tobytes(), img.size, "RGBA")
