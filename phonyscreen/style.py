"""Look of PhonyScreen's window: palette, Segoe UI fonts, antialiased shapes and icons.

pygame draws shapes without antialiasing, so every shape here is drawn as a white mask at
SS times the size, scaled down smoothly, then tinted (tinting a white mask avoids the dark
fringes you get when scaling coloured shapes on a transparent background). Results are cached:
drawing a frame only blits ready surfaces.
"""

from __future__ import annotations

import math
import os
from functools import lru_cache
from typing import Callable

import pygame

SS = 4  # supersampling factor

# Palettes (macOS/iOS-like). The names below are module attributes, set by ``set_theme``: drawing code
# reads ``style.TEXT`` and so on when it draws, never at import time (no ``color=style.TEXT`` defaults).
# Themed: the pill bar, its menu, the settings panel and the setup window. The phone's frame and everything
# drawn over the phone's picture (locked view, keypad, notes, connecting screen) stay dark: ON_DARK*.
THEMES: dict[str, dict[str, tuple]] = {
    "dark": dict(
        BACKDROP=(22, 22, 24), PANEL=(30, 30, 33), PANEL_EDGE=(64, 64, 70), HAIRLINE=(50, 50, 55),
        CONTROL=(58, 58, 64), CONTROL_OFF=(74, 74, 80), TEXT=(245, 245, 247), MUTED=(152, 152, 160),
        GREEN=(48, 209, 88), WARN=(255, 159, 10), RED=(255, 69, 58),
        PILL=(32, 32, 35), PILL_HOVER=(66, 66, 72), PILL_ACTIVE=(24, 78, 150),
        NAV_BG=(25, 25, 28), NAV_LINE=(46, 46, 51), TEXT_SOFT=(216, 216, 222), TEXT_OFF=(100, 100, 106),
        SCROLLBAR=(110, 110, 118), TRACK=(72, 72, 78), SEG_BG=(42, 42, 46), ROW_LINE=(44, 44, 49),
        BUTTON=(44, 44, 48), MENU_BG=(34, 34, 38, 255), LINK=(77, 163, 255), BODY=(226, 226, 232),
        DONE_TEXT=(200, 200, 206), NOW_ROW=(38, 50, 74), FAIL_ROW=(70, 30, 30), RING=(85, 85, 92),
        SEG_THUMB=(18, 18, 20), SEG_RIM=(255, 255, 255, 22), SEG_HOVER=(255, 255, 255, 14),
        PRESS_DIM=(0, 0, 0, 56),  # over a page, button or chip held down (roadmap 10b)
    ),
    "light": dict(
        BACKDROP=(243, 243, 246), PANEL=(250, 250, 252), PANEL_EDGE=(204, 204, 211), HAIRLINE=(216, 216, 222),
        CONTROL=(228, 228, 233), CONTROL_OFF=(188, 188, 196), TEXT=(28, 28, 30), MUTED=(100, 100, 107),
        GREEN=(52, 199, 89), WARN=(210, 120, 0), RED=(225, 45, 35),
        PILL=(248, 248, 250), PILL_HOVER=(224, 224, 230), PILL_ACTIVE=(10, 132, 255),
        NAV_BG=(238, 238, 242), NAV_LINE=(214, 214, 220), TEXT_SOFT=(58, 58, 64), TEXT_OFF=(172, 172, 180),
        SCROLLBAR=(176, 176, 184), TRACK=(208, 208, 214), SEG_BG=(230, 230, 235), ROW_LINE=(228, 228, 233),
        BUTTON=(232, 232, 237), MENU_BG=(250, 250, 252, 255), LINK=(0, 102, 221), BODY=(44, 44, 50),
        DONE_TEXT=(92, 92, 100), NOW_ROW=(222, 234, 252), FAIL_ROW=(253, 226, 226), RING=(188, 188, 196),
        SEG_THUMB=(255, 255, 255), SEG_RIM=(0, 0, 0, 14), SEG_HOVER=(0, 0, 0, 12),
        PRESS_DIM=(0, 0, 0, 22),
    ),
}
theme = "dark"
globals().update(THEMES["dark"])
# the same in both themes
ACCENT = (10, 132, 255)
ACCENT_HOVER = (40, 150, 255)
# A blue button under white words (owner 2026-12-22): 5.8 to 1, where ACCENT gives 3.6 (Apple asks for 4.5). Marks and icons
# keep ACCENT
BLUE, BLUE_HOVER, BLUE_PRESSED = (10, 99, 201), (27, 117, 220), (8, 72, 147)
ON_ACCENT = (255, 255, 255)  # text and icons on ACCENT / PILL_ACTIVE (light) / a switch's knob
CLOSE_HOVER = (232, 17, 35)
ON_DARK = (245, 245, 247)  # text and icons over the phone's picture, on notes and tooltips
ON_DARK_MUTED = (152, 152, 160)
ON_DARK_SOFT = (222, 222, 230)
ON_DARK_WARN = (255, 159, 10)
NOTE_BG = (18, 18, 20, 235)


def set_theme(name: str) -> bool:
    """Switch the palette ("dark" / "light"); True if it changed (callers redraw and drop cached drawings)."""
    global theme
    name = name if name in THEMES else "dark"
    if name == theme:
        return False
    theme = name
    globals().update(THEMES[name])
    return True


def active_on() -> tuple:
    """Colour of text and icons on PILL_ACTIVE."""
    return ON_ACCENT if theme == "light" else globals()["TEXT"]


def windows_is_light() -> bool:
    """Windows' app mode (Settings > Personalization > Colors): True for light. Dark if it can't be read."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return bool(winreg.QueryValueEx(key, "AppsUseLightTheme")[0])
    except Exception:  # noqa: BLE001 - not Windows, or the value is missing
        return False


def resolve(setting: object) -> str:
    """The theme for the setting "system" (follow Windows) / "dark" / "light"."""
    if setting in ("dark", "light"):
        return str(setting)
    return "light" if windows_is_light() else "dark"

_FONT_FILES = {"regular": "segoeui.ttf", "semibold": "seguisb.ttf", "bold": "segoeuib.ttf"}


@lru_cache(maxsize=None)
def font(size: int, weight: str = "regular") -> pygame.font.Font:
    """Segoe UI at ``size`` px. Loaded from its file: SysFont("segoeui") picks Segoe UI Light."""
    path = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", _FONT_FILES[weight])
    if os.path.exists(path):
        return pygame.font.Font(path, size)
    return pygame.font.SysFont("segoeui,arial", size, bold=weight != "regular")


def init_pygame() -> None:
    """Start pygame for a window: the display and fonts only, never ``pygame.init()``. That one also opens a
    sound device for pygame's mixer, which we never use (audio.py plays through SDL itself): on a PC with no
    sound output the open waits 8 s and fails, again on every ``pygame.init()`` (measured on GitHub's runners,
    2026-12-13), so the window opened 8 s late."""
    pygame.display.init()
    pygame.font.init()
    reset()


def reset() -> None:
    """Forget loaded fonts (they die with pygame.quit(); a later window in the same process needs new ones)."""
    font.cache_clear()
    emoji_font.cache_clear()
    _has_glyph.cache_clear()
    toast.cache_clear()


# -- emoji (2026-12-12: the owner's notification cards showed a box for a WhatsApp reaction's heart) ----------
# Segoe UI has no emoji: they come from Windows' Segoe UI Emoji (colour, drawn by SDL_ttf), run by run.
_EMOJI_FILE = "seguiemj.ttf"
_VS_TEXT, _VS_EMOJI, _ZWJ, _KEYCAP = "\ufe0e", "\ufe0f", "\u200d", "\u20e3"
_MISSING = "\U0010fffd"  # a private-use character no font here has: what a missing glyph looks like


def _joins(c: str) -> bool:
    """Characters that belong to the emoji before them: joiner, variation selectors, keycap, skin tones, tags."""
    o = ord(c)
    return c in (_ZWJ, _VS_TEXT, _VS_EMOJI, _KEYCAP) or 0x1F3FB <= o <= 0x1F3FF or 0xE0020 <= o <= 0xE007F


@lru_cache(maxsize=None)
def emoji_font(size: int) -> "pygame.font.Font | None":
    path = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", _EMOJI_FILE)
    return pygame.font.Font(path, size) if os.path.exists(path) else None


def _shape(f: pygame.font.Font, c: str) -> bytes:
    try:
        img = f.render(c, False, (255, 255, 255))
    except pygame.error:
        return b""
    return pygame.image.tobytes(img, "P") if img.get_bitsize() == 8 else pygame.image.tobytes(img, "RGBA")


@lru_cache(maxsize=4096)
def _has_glyph(which: str, c: str) -> bool:
    f = emoji_font(20) if which == "emoji" else font(20)
    if f is None:
        return False
    return _shape(f, c) != _shape(f, _MISSING)


@lru_cache(maxsize=1024)
def runs(s: str) -> tuple[tuple[str, bool], ...]:
    """``s`` cut into (text, is_emoji) runs. A character goes to the emoji font when it asks for emoji
    presentation (U+FE0F after it), is a pictograph of U+1F000 and up, or Segoe UI lacks it; joiners, skin
    tones and the like go with the emoji before them. Text runs lose stray variation selectors and joiners
    (Segoe UI draws them as boxes)."""
    if not s or max(s) < "\u2000":
        return ((s, False),)
    out: list[list] = []
    for i, c in enumerate(s):
        if _joins(c):
            if out and out[-1][1]:
                out[-1][0] += c
            continue
        nxt = s[i + 1] if i + 1 < len(s) else ""
        o = ord(c)
        if nxt == _VS_TEXT or o < 0x2000 and nxt not in (_VS_EMOJI, _KEYCAP):
            emoji = False
        elif nxt in (_VS_EMOJI, _KEYCAP) or o >= 0x1F000:
            emoji = _has_glyph("emoji", c)
        else:
            emoji = not _has_glyph("text", c) and _has_glyph("emoji", c)
        if out and out[-1][1] == emoji:
            out[-1][0] += c
        else:
            out.append([c, emoji])
    return tuple((t, e) for t, e in out if t) or (("", False),)


def _run_font(size: int, weight: str, emoji: bool) -> pygame.font.Font:
    return (emoji_font(size) if emoji else None) or font(size, weight)


def measure(s: str, size: int, weight: str = "regular") -> int:
    """The width ``text`` draws ``s`` at, emoji included."""
    return sum(_run_font(size, weight, e).size(t)[0] for t, e in runs(s) if t)


def text(s: str, size: int, color: tuple, weight: str = "regular") -> pygame.Surface:
    f = font(size, weight)
    parts = runs(s)
    if len(parts) == 1 and not parts[0][1]:
        return _plain(f, parts[0][0], color)
    imgs = []
    for t, emoji in parts:
        rf = _run_font(size, weight, emoji)
        imgs.append((_plain(rf, t, color), f.get_ascent() - rf.get_ascent() if emoji else 0))
    out = pygame.Surface((max(1, sum(i.get_width() for i, _ in imgs)), f.get_height()), pygame.SRCALPHA)
    x = 0
    for img, dy in imgs:
        out.blit(img, (x, dy))
        x += img.get_width()
    return out


def _plain(f: pygame.font.Font, s: str, color: tuple) -> pygame.Surface:
    try:
        img = f.render(s, True, color)
        if img.get_width() > 0:
            return img
    except pygame.error:  # "Text has zero width": only invisible characters (2026-12-11, WhatsApp's name)
        pass
    return pygame.Surface((1, f.get_height()), pygame.SRCALPHA)


def _cut(word: str, size: int, max_w: int, weight: str) -> int:
    """How many characters of ``word`` fit in ``max_w`` (at least one; never before a joiner); after a
    / - . ? & = _ in its second half when there is one, so a link breaks where a reader expects."""
    lo, hi = 1, len(word)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(word[:mid], size, weight) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    while lo > 1 and lo < len(word) and _joins(word[lo]):
        lo -= 1
    soft = max((word.rfind(ch, 0, lo) for ch in "/-.?&=_"), default=-1) + 1
    return soft if soft > lo // 2 else lo


def wrap(s: str, size: int, max_w: int, weight: str = "regular") -> list[str]:
    """Lines no wider than ``max_w``: broken at spaces, and a word too long for a line (a link) inside the
    word (2026-12-12: a LinkedIn link ran out of its notification card); never at or between no-break spaces."""
    lines: list[str] = []
    for paragraph in s.split("\n"):
        line = ""
        for word in (w for w in paragraph.split(" ") if w):  # not at no-break spaces ("Win + Shift")
            trial = f"{line} {word}".strip()
            if measure(trial, size, weight) <= max_w:
                line = trial
                continue
            if line:
                lines.append(line)
            while len(word) > 1 and "\u00a0" not in word and measure(word, size, weight) > max_w:  # (kept together)
                n = _cut(word, size, max_w, weight)
                lines.append(word[:n])
                word = word[n:]
            line = word
        if line:
            lines.append(line)
    return lines


def ellipsize(s: str, size: int, max_w: int, weight: str = "regular") -> str:
    """``s`` cut with "…" to fit ``max_w`` (never inside an emoji's joiners)."""
    if measure(s, size, weight) <= max_w:
        return s
    while s and measure(s + "…", size, weight) > max_w:
        s = s[:-1]
        while s and _joins(s[-1]):
            s = s[:-1]
    return s.rstrip() + "…"


# -- antialiased shapes --------------------------------------------------------------------------
def _mask(w: int, h: int, draw: Callable[[pygame.Surface, float], None]) -> pygame.Surface:
    """White AA mask: ``draw(big, scale)`` paints opaque white on a SS-times-larger surface."""
    w, h = max(1, w), max(1, h)
    big = pygame.Surface((w * SS, h * SS), pygame.SRCALPHA)
    big.fill((255, 255, 255, 0))
    draw(big, SS)
    return pygame.transform.smoothscale(big, (w, h))


def _tint(mask: pygame.Surface, color: tuple) -> pygame.Surface:
    out = mask.copy()
    rgba = tuple(color) + ((255,) if len(color) == 3 else ())
    out.fill(rgba, special_flags=pygame.BLEND_RGBA_MULT)
    return out


@lru_cache(maxsize=256)
def round_rect(w: int, h: int, radius: float, color: tuple, width: float = 0) -> pygame.Surface:
    """Filled (or ``width``-px outlined) rounded rectangle; ``color`` may carry alpha."""

    def draw(s: pygame.Surface, k: float) -> None:
        r = int(radius * k)
        pygame.draw.rect(s, (255, 255, 255, 255), s.get_rect(), border_radius=r)
        if width:
            inner = s.get_rect().inflate(-2 * int(width * k), -2 * int(width * k))
            pygame.draw.rect(s, (255, 255, 255, 0), inner, border_radius=max(0, r - int(width * k)))

    return _tint(_mask(w, h, draw), color)


def circle(d: int, color: tuple) -> pygame.Surface:
    return round_rect(d, d, d / 2, color)


def blit_center(dst: pygame.Surface, src: pygame.Surface, center: tuple) -> None:
    dst.blit(src, (round(center[0] - src.get_width() / 2), round(center[1] - src.get_height() / 2)))


# -- icons (drawn on a 24-unit grid) ----------------------------------------------------------------
def _stroke(s: pygame.Surface, pts: list, w: float, u: float, closed: bool = False) -> None:
    """Polyline with round joins and caps; points in grid units, ``u`` = px per unit (supersampled)."""
    p = [(x * u, y * u) for x, y in pts]
    if closed:
        p.append(p[0])
    width = max(1, int(w * u))
    for a, b in zip(p, p[1:]):
        pygame.draw.line(s, (255, 255, 255, 255), a, b, width)
    for q in p:
        pygame.draw.circle(s, (255, 255, 255, 255), q, width / 2)


def _arc_pts(cx: float, cy: float, r: float, a0: float, a1: float, n: int = 40) -> list:
    return [(cx + r * math.cos(a0 + (a1 - a0) * i / n), cy - r * math.sin(a0 + (a1 - a0) * i / n)) for i in range(n + 1)]


def _rrect_pts(x: float, y: float, w: float, h: float, r: float) -> list:
    pts: list = []
    for cx, cy, a in ((x + w - r, y + r, 0), (x + r, y + r, 90), (x + r, y + h - r, 180), (x + w - r, y + h - r, 270)):
        pts += _arc_pts(cx, cy, r, math.radians(a), math.radians(a + 90), 8)
    return pts


_CLEAR = (255, 255, 255, 0)
_WHITE = (255, 255, 255, 255)


def _icon_home(s, u):
    _stroke(s, [(3.5, 11.5), (12, 4), (20.5, 11.5)], 1.9, u)
    _stroke(s, [(6.5, 10), (6.5, 19.5), (17.5, 19.5), (17.5, 10)], 1.9, u)
    _stroke(s, [(10.5, 19.5), (10.5, 14.5), (13.5, 14.5), (13.5, 19.5)], 1.6, u)


def _icon_switcher(s, u):
    _stroke(s, _rrect_pts(9, 3.5, 10.5, 14, 2.2), 1.7, u, closed=True)
    front = [(x * u, y * u) for x, y in _rrect_pts(4.5, 7, 10.5, 14, 2.2)]
    pygame.draw.polygon(s, _CLEAR, front)  # the front card hides the back one
    _stroke(s, _rrect_pts(4.5, 7, 10.5, 14, 2.2), 1.7, u, closed=True)


def _icon_rotate(s, u):
    """A phone turned to the left, one arrow over its corner (owner 2026-12-22, "the tilted one": the arrow alone looked
    like "refresh", an upright phone too much like App Switcher's)."""
    cx, cy, a = 9.4, 13.9, math.radians(-32)
    body = [(cx + (x - cx) * math.cos(a) - (y - cy) * math.sin(a), cy + (x - cx) * math.sin(a) + (y - cy) * math.cos(a))
            for x, y in _rrect_pts(cx - 4.8, cy - 7, 9.6, 14, 2.3)]
    _stroke(s, body, 1.8, u, closed=True)
    _stroke(s, _arc_pts(10.4, 13.2, 10.4, math.radians(76), math.radians(38)), 1.8, u)
    pygame.draw.polygon(s, _WHITE, [(x * u, y * u) for x, y in ((20.8, 11.4), (15.9, 8.3), (21.0, 5.6))])


def _icon_wifi(s, u):  # the bar's connection sign
    pygame.draw.circle(s, _WHITE, (12 * u, 18.6 * u), 1.9 * u)
    for r, half in ((6, 0.79), (10.6, 0.79), (15, 0.77)):
        _stroke(s, _arc_pts(12, 18.6, r, math.pi / 2 - half, math.pi / 2 + half), 2.1, u)


def _icon_usb(s, u):  # a plug
    _stroke(s, _rrect_pts(7, 9, 10, 7.5, 2), 2.0, u, closed=True)
    for pts in ([(9.8, 9), (9.8, 4)], [(14.2, 9), (14.2, 4)], [(12, 16.5), (12, 21.5)]):
        _stroke(s, pts, 2.0, u)


def _icon_keypad(s, u):
    for gx in (6.5, 12, 17.5):
        for gy in (6.5, 12, 17.5):
            pygame.draw.circle(s, _WHITE, (gx * u, gy * u), 1.8 * u)


def _icon_settings(s, u):
    cx = cy = 12
    for k in range(8):
        a = k * math.pi / 4
        pts = [((cx + r * math.cos(a + da)) * u, (cy + r * math.sin(a + da)) * u)
               for r, da in ((6, -0.32), (9.6, -0.2), (9.6, 0.2), (6, 0.32))]
        pygame.draw.polygon(s, _WHITE, pts)
    pygame.draw.circle(s, _WHITE, (cx * u, cy * u), 7.4 * u)
    pygame.draw.circle(s, _CLEAR, (cx * u, cy * u), 3.1 * u)


def _icon_minimize(s, u):
    _stroke(s, [(6.5, 12.5), (17.5, 12.5)], 1.8, u)


def _icon_close(s, u):
    _stroke(s, [(7, 7), (17, 17)], 1.8, u)
    _stroke(s, [(17, 7), (7, 17)], 1.8, u)


def _speaker_body(s, u):
    pygame.draw.polygon(s, _WHITE, [(x * u, y * u) for x, y in
                                    ((3.5, 9), (7.5, 9), (12.5, 4.5), (12.5, 19.5), (7.5, 15), (3.5, 15))])


def _icon_speaker(s, u):  # sound (the protected video's note)
    _speaker_body(s, u)
    _stroke(s, _arc_pts(13, 12, 3.6, -0.75, 0.75, 16), 1.8, u)
    _stroke(s, _arc_pts(13, 12, 7.2, -0.8, 0.8, 20), 1.8, u)


def _volume_waves(n: int):
    """The bar's Volume button (roadmap 10e): a speaker with 0-3 waves."""
    def draw(s, u):
        _speaker_body(s, u)
        for r in (3.6, 6.6, 9.6)[:n]:
            _stroke(s, _arc_pts(13, 12, r, -0.75, 0.75, 20), 1.7, u)
    return draw


def _icon_volume_muted(s, u):
    _volume_waves(1)(s, u)
    pygame.draw.line(s, _CLEAR, (4.9 * u, 2.1 * u), (21.4 * u, 18.6 * u), int(3.0 * u))  # a clear line beside the slash
    _stroke(s, [(3.5, 3.5), (20, 20)], 1.8, u)


def _bezier(p0, p1, p2, p3, n: int = 24) -> list:
    """A cubic curve as points (SVG's C)."""
    return [tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d
                  for a, b, c, d in zip(p0, p1, p2, p3)) for t in (i / n for i in range(n + 1))]


def _handset(turn: float):
    """A phone's handset lying on its back (Decline, Hang Up), or turned up (Answer)."""
    k, sn = math.cos(math.radians(turn)), math.sin(math.radians(turn))

    def at(pts: list) -> list:
        return [(12 + (x - 12) * k - (y - 13) * sn, 13 + (x - 12) * sn + (y - 13) * k) for x, y in pts]

    def draw(s, u):
        _stroke(s, at(_bezier((4.2, 15.2), (6.8, 9.6), (17.2, 9.6), (19.8, 15.2))), 3.2, u)
        for end in ([(4.4, 14.2), (5, 17.2), (8.4, 16.2), (8, 12.8)], [(19.6, 14.2), (19, 17.2), (15.6, 16.2), (16, 12.8)]):
            pygame.draw.polygon(s, _WHITE, [(x * u, y * u) for x, y in at(end)])
            _stroke(s, at(end), 1.4, u, closed=True)
    return draw


def _icon_person(s, u):  # a caller with no name
    pygame.draw.circle(s, _WHITE, (12 * u, 8.4 * u), 4 * u)
    body = _bezier((4.5, 20.5), (4.5, 15.8), (7.8, 13.8), (12, 13.8)) + _bezier((12, 13.8), (16.2, 13.8), (19.5, 15.8), (19.5, 20.5))
    pygame.draw.polygon(s, _WHITE, [(x * u, y * u) for x, y in body])


def _icon_chevron_down(s, u):
    _stroke(s, [(6, 9.5), (12, 15.5), (18, 9.5)], 2.2, u)


def _icon_lock(s, u):
    _stroke(s, [(8, 11)] + _arc_pts(12, 8, 4, math.pi, 0, 24) + [(16, 11)], 2.0, u)
    pygame.draw.rect(s, _WHITE, pygame.Rect(5 * u, 10.5 * u, 14 * u, 10.5 * u), border_radius=int(2.6 * u))
    pygame.draw.circle(s, _CLEAR, (12 * u, 15 * u), 1.5 * u)
    pygame.draw.rect(s, _CLEAR, pygame.Rect(11.35 * u, 15 * u, 1.3 * u, 3 * u))


def _icon_camera(s, u):
    _stroke(s, _rrect_pts(3, 7, 18, 13, 3), 1.7, u, closed=True)
    _stroke(s, [(8.5, 7), (9.8, 4.6), (14.2, 4.6), (15.5, 7)], 1.7, u)
    _stroke(s, _arc_pts(12, 13.5, 3.5, 0, 2 * math.pi, 32), 1.7, u, closed=True)


def _icon_mini(s, u):  # a window with a small one in its corner
    _stroke(s, _rrect_pts(3, 5, 18, 14, 2.5), 1.7, u, closed=True)
    pygame.draw.rect(s, _WHITE, pygame.Rect(11.5 * u, 11 * u, 7 * u, 5.5 * u), border_radius=int(1.4 * u))


def _icon_expand(s, u):  # two arrows out to the corners
    _stroke(s, [(14, 4), (20, 4), (20, 10)], 1.7, u)
    _stroke(s, [(20, 4), (13.5, 10.5)], 1.7, u)
    _stroke(s, [(10, 20), (4, 20), (4, 14)], 1.7, u)
    _stroke(s, [(4, 20), (10.5, 13.5)], 1.7, u)


def _icon_phone(s, u):
    _stroke(s, _rrect_pts(6.5, 2.5, 11, 19, 2.8), 1.7, u, closed=True)
    _stroke(s, [(10.5, 5.2), (13.5, 5.2)], 1.6, u)


def _icon_warning(s, u):
    pygame.draw.circle(s, _WHITE, (12 * u, 12 * u), 10 * u)
    pygame.draw.rect(s, _CLEAR, pygame.Rect(10.8 * u, 6 * u, 2.4 * u, 8 * u), border_radius=int(1.2 * u))
    pygame.draw.circle(s, _CLEAR, (12 * u, 17.2 * u), 1.45 * u)


def _icon_info(s, u):
    pygame.draw.circle(s, _WHITE, (12 * u, 12 * u), 10 * u)
    pygame.draw.circle(s, _CLEAR, (12 * u, 7.2 * u), 1.45 * u)
    pygame.draw.rect(s, _CLEAR, pygame.Rect(10.8 * u, 10.2 * u, 2.4 * u, 7.8 * u), border_radius=int(1.2 * u))


def _icon_minus(s, u):
    _stroke(s, [(6, 12), (18, 12)], 2.0, u)


def _icon_plus(s, u):
    _stroke(s, [(6, 12), (18, 12)], 2.0, u)
    _stroke(s, [(12, 6), (12, 18)], 2.0, u)


def _icon_backspace(s, u):
    _stroke(s, [(8.5, 5.5), (20.5, 5.5), (20.5, 18.5), (8.5, 18.5), (2.5, 12)], 1.7, u, closed=True)
    _stroke(s, [(11.5, 9), (17, 15)], 1.7, u)
    _stroke(s, [(17, 9), (11.5, 15)], 1.7, u)


def _icon_screenshot(s, u):
    _stroke(s, _rrect_pts(3, 7, 18, 13, 2.6), 1.7, u, closed=True)
    _stroke(s, [(8.5, 7), (10, 4), (14, 4), (15.5, 7)], 1.7, u)
    _stroke(s, _arc_pts(12, 13.5, 3.6, 0, 2 * math.pi, 32), 1.7, u)


def _icon_record(s, u):
    _stroke(s, _arc_pts(12, 12, 8, 0, 2 * math.pi, 48), 1.7, u)
    pygame.draw.circle(s, _WHITE, (12 * u, 12 * u), 4.2 * u)


def _icon_stop(s, u):
    _stroke(s, _arc_pts(12, 12, 8, 0, 2 * math.pi, 48), 1.7, u)
    pygame.draw.rect(s, _WHITE, pygame.Rect(9 * u, 9 * u, 6 * u, 6 * u), border_radius=int(1.2 * u))


def _icon_more(s, u):
    for gx in (6, 12, 18):
        pygame.draw.circle(s, _WHITE, (gx * u, 12 * u), 1.9 * u)


def _icon_grip(s, u):
    _stroke(s, [(6, 18), (18, 6)], 1.7, u)
    _stroke(s, [(6, 12.5), (6, 18), (11.5, 18)], 1.7, u)
    _stroke(s, [(12.5, 6), (18, 6), (18, 11.5)], 1.7, u)


def _icon_check(s, u):
    _stroke(s, [(5.5, 12.5), (10, 17), (18.5, 7.5)], 2.2, u)


def _icon_photos(s, u):  # a picture: frame, sun, hills
    _stroke(s, _rrect_pts(3, 5, 18, 14, 2.5), 1.7, u, closed=True)
    pygame.draw.circle(s, _WHITE, (8.6 * u, 9.8 * u), 1.7 * u)
    _stroke(s, [(4, 17.5), (9.5, 12.5), (13, 15.5), (16, 12.5), (20, 16.5)], 1.7, u)


def _icon_play(s, u):  # a video's corner mark
    pygame.draw.polygon(s, _WHITE, [(8 * u, 6 * u), (8 * u, 18 * u), (18 * u, 12 * u)])


def _icon_drop(s, u):  # an arrow into a tray (files dragged over the window)
    _stroke(s, [(12, 3.5), (12, 14.5)], 1.9, u)
    _stroke(s, [(7.5, 10.5), (12, 15), (16.5, 10.5)], 1.9, u)
    _stroke(s, [(4, 14), (4, 19.5), (20, 19.5), (20, 14)], 1.9, u)


def _icon_pause(s, u):  # two rounded bars (Pause when idle's view)
    for x in (7, 14):
        pts = _rrect_pts(x, 5.5, 3.2, 13, 1.2)
        pygame.draw.polygon(s, _WHITE, [(px * u, py * u) for px, py in pts])


def _icon_qr(s, u):  # three finder squares and a few modules
    for x, y in ((3, 3), (14, 3), (3, 14)):
        _stroke(s, _rrect_pts(x, y, 7, 7, 1.2), 1.6, u, closed=True)
        pygame.draw.rect(s, _WHITE, pygame.Rect(round((x + 2.4) * u), round((y + 2.4) * u), round(2.2 * u), round(2.2 * u)))
    for x, y in ((14, 14), (18, 14), (16, 17), (14, 19.5), (19, 19.5)):
        pygame.draw.rect(s, _WHITE, pygame.Rect(round(x * u), round(y * u), round(2.4 * u), round(2.4 * u)))


def _icon_search(s, u):  # a magnifier
    _stroke(s, _arc_pts(10.5, 10.5, 6, 0, 2 * math.pi, 40), 2.0, u)
    _stroke(s, [(15, 15), (20, 20)], 2.2, u)


def _icon_apps(s, u):  # four app squares
    for x, y in ((3.5, 3.5), (13, 3.5), (3.5, 13), (13, 13)):
        pygame.draw.rect(s, _WHITE, pygame.Rect(round(x * u), round(y * u), round(7.5 * u), round(7.5 * u)),
                         border_radius=round(2.2 * u))


def _icon_control_center(s, u):  # two switches, as on iOS's Control Center glyph
    _stroke(s, _rrect_pts(3, 4.5, 18, 6.5, 3.25), 1.6, u, closed=True)
    pygame.draw.circle(s, _WHITE, (17.6 * u, 7.75 * u), 2.2 * u)
    _stroke(s, _rrect_pts(3, 13, 18, 6.5, 3.25), 1.6, u, closed=True)
    pygame.draw.circle(s, _WHITE, (6.4 * u, 16.25 * u), 2.2 * u)


def _icon_notification_center(s, u):  # a notification with one more under it
    _stroke(s, _rrect_pts(3, 4, 18, 11, 2.6), 1.6, u, closed=True)
    _stroke(s, [(7, 8), (17, 8)], 1.5, u)
    _stroke(s, [(7, 11.2), (13.5, 11.2)], 1.5, u)
    _stroke(s, [(5.5, 18.5), (18.5, 18.5)], 1.6, u)


def _icon_folder(s, u):
    _stroke(s, [(3, 7), (3, 19), (21, 19), (21, 9), (11, 9), (9, 6), (3, 6), (3, 7)], 1.7, u)


def _icon_coffee(s, u):  # Support PhonyScreen (support.py; owner's pick 2026-12-14): a cup with steam
    _stroke(s, [(4.5, 9), (16.5, 9), (16.5, 15), (14, 19), (7, 19), (4.5, 15)], 1.7, u, closed=True)
    _stroke(s, _arc_pts(17, 12.5, 2.6, -math.pi / 2, math.pi / 2, 16), 1.6, u)
    _stroke(s, [(8.5, 3.5), (8, 5), (8.5, 6.5)], 1.4, u)
    _stroke(s, [(12.5, 3.5), (12, 5), (12.5, 6.5)], 1.4, u)


def _icon_external(s, u):  # opens in the browser (UX review 2026-12-15): a box with an arrow leaving its corner
    _stroke(s, [(11, 5), (5, 5), (5, 19), (19, 19), (19, 13)], 1.7, u)
    _stroke(s, [(11, 13), (19, 5)], 1.7, u)
    _stroke(s, [(13.5, 5), (19, 5), (19, 10.5)], 1.7, u)


# -- Settings > Input (owner 2026-12-10: pictures, and mouse / touchpad / touchscreen apart) ----------------
# A frame (the phone, or the mouse) drawn muted, and the motion over it in the accent colour. The phone frame
# ends at 19.5 so a swipe can start below it.
def _arrow(s, pts, u, w=1.6, head=2.2):
    """A polyline ending in an arrow head."""
    _stroke(s, pts, w, u)
    (x0, y0), (x1, y1) = pts[-2], pts[-1]
    d = math.hypot(x1 - x0, y1 - y0) or 1
    ux, uy = (x1 - x0) / d, (y1 - y0) / d
    _stroke(s, [(x1 - head * (ux + uy), y1 - head * (uy - ux)), (x1, y1), (x1 - head * (ux - uy), y1 - head * (uy + ux))], w, u)


def _g_phone(s, u):
    _stroke(s, _rrect_pts(6.5, 1.5, 11, 18, 2.8), 1.4, u, closed=True)


def _g_mouse(s, u):
    _stroke(s, _rrect_pts(6.5, 2.5, 11, 19, 5.5), 1.4, u, closed=True)
    _stroke(s, [(6.8, 10), (17.2, 10)], 1.2, u)
    _stroke(s, [(12, 2.8), (12, 10)], 1.2, u)


def _m_tap(s, u):
    pygame.draw.circle(s, _WHITE, (12 * u, 10.5 * u), 2.2 * u)
    _stroke(s, _arc_pts(12, 10.5, 4.4, 0, 2 * math.pi, 32), 1.1, u)


def _m_scroll(s, u, x=12.0, head=2.0):
    _arrow(s, [(x, 10.5), (x, 5.5)], u, head=head)
    _arrow(s, [(x, 10.5), (x, 15.5)], u, head=head)


def _m_home(s, u):
    _arrow(s, [(12, 23), (12, 10)], u)


def _m_hold(s, u):
    _arrow(s, [(11, 23), (11, 9)], u)
    _pause(s, u, 13.6, 9.5)  # held there


def _m_press(s, u):  # touch and hold: a fingertip pressed, held there
    pygame.draw.circle(s, _WHITE, (11 * u, 10.5 * u), 2.2 * u)
    _stroke(s, _arc_pts(11, 10.5, 4.4, 0, 2 * math.pi, 32), 1.1, u)
    _pause(s, u, 16.4, 10.5)


def _m_back(s, u):
    _arrow(s, [(8.5, 10.5), (15.5, 10.5)], u)


def _m_pinch(s, u):
    _arrow(s, [(11, 11.5), (8.5, 14)], u, head=1.9)
    _arrow(s, [(13, 9.5), (15.5, 7)], u, head=1.9)


def _m_lock(s, u):
    pygame.draw.rect(s, _WHITE, pygame.Rect(9.3 * u, 10 * u, 5.4 * u, 4.6 * u), border_radius=int(1 * u))
    _stroke(s, _arc_pts(12, 10, 1.9, 0, math.pi, 12) + [(10.1, 10.3)], 1.3, u)
    _stroke(s, [(13.9, 10), (13.9, 10.3)], 1.3, u)


def _m_copy(s, u):
    _stroke(s, _rrect_pts(8.8, 6.5, 4.6, 5.8, 0.8), 1.2, u, closed=True)
    _stroke(s, _rrect_pts(10.8, 8.7, 4.6, 5.8, 0.8), 1.2, u, closed=True)


def _m_lbutton(s, u):
    pygame.draw.polygon(s, _WHITE, [(x * u, y * u) for x, y in
                                    ((11.2, 3.4), (9.5, 3.6), (8.0, 4.6), (7.3, 6.5), (7.3, 9.2), (11.2, 9.2))])


def _m_rbutton(s, u):
    pygame.draw.polygon(s, _WHITE, [((24 - x) * u, y * u) for x, y in
                                    ((11.2, 3.4), (9.5, 3.6), (8.0, 4.6), (7.3, 6.5), (7.3, 9.2), (11.2, 9.2))])


def _m_mbutton(s, u):
    pygame.draw.rect(s, _WHITE, pygame.Rect(10.5 * u, 4.0 * u, 3.0 * u, 5.0 * u), border_radius=int(1.5 * u))


def _m_wheel(s, u):
    _m_mbutton(s, u)
    _arrow(s, [(12, 15.5), (12, 12.5)], u, w=1.3, head=1.5)
    _arrow(s, [(12, 15.5), (12, 18.8)], u, w=1.3, head=1.5)


def _dev_mouse(s, u):
    _stroke(s, _rrect_pts(7, 3, 10, 18, 5), 1.7, u, closed=True)
    _stroke(s, [(12, 6.5), (12, 9.5)], 1.7, u)


def _dev_touchpad(s, u):  # wider than tall, like a laptop's touchpad (owner 2026-12-10)
    _stroke(s, _rrect_pts(2.6, 6.5, 18.8, 11.5, 2.2), 1.7, u, closed=True)
    for x in (10, 14):
        pygame.draw.circle(s, _WHITE, (x * u, 12.25 * u), 1.5 * u)


def _dev_touch(s, u):  # a hand touching, a burst over the fingertip: like Windows' own touch icon (owner 2026-12-10)
    finger = [(9.6, 15.2), (9.6, 9.4)] + _arc_pts(11, 9.4, 1.4, math.pi, 0, 10) + [(12.4, 9.4), (12.4, 13.2)]
    palm = [(12.4, 13.2), (16.2, 13.2)] + _arc_pts(16.2, 14.4, 1.2, math.pi / 2, 0, 6) + [
        (17.4, 17.4), (16.4, 19.8), (14.6, 21.2), (11.4, 21.2), (9.2, 19.6), (7.0, 16.6), (7.4, 15.0), (8.4, 14.8), (9.6, 15.9)]
    _stroke(s, finger + palm[1:], 1.5, u)
    for a, b in (((11, 5.4), (11, 3.4)), ((8.6, 6.3), (7.2, 4.9)), ((13.4, 6.3), (14.8, 4.9))):
        _stroke(s, [a, b], 1.4, u)


def _dev_keyboard(s, u):
    _stroke(s, _rrect_pts(2, 6, 20, 12.5, 2), 1.7, u, closed=True)
    for gy in (9.6, 12.6):
        for gx in (6, 9.4, 12.8, 16.2, 19.6)[:4 if gy > 10 else 5]:
            pygame.draw.circle(s, _WHITE, ((gx - (0 if gy < 10 else -1.7)) * u, gy * u), 0.95 * u)
    _stroke(s, [(8, 15.6), (16, 15.6)], 1.5, u)


# How each kind of input does an action (Settings > Input, one picture per line): touchscreen = a fingertip
# dot on the phone, mouse = the pointer on the phone, touchpad = fingers on a touchpad.
def _pause(s, u, x, y):
    """Held there: a small pause sign beside (x, y)."""
    for dx in (0, 1.9):
        _stroke(s, [(x + dx, y - 1.6), (x + dx, y + 1.6)], 1.2, u)


def _dot(s, u, x, y, r=1.6):
    pygame.draw.circle(s, _WHITE, (x * u, y * u), r * u)


def _pointer(s, u, x, y, k=0.75):
    """The mouse pointer, its tip at (x, y)."""
    shape = ((0, 0), (0, 7.4), (1.8, 5.8), (3.1, 8.6), (4.4, 8.0), (3.1, 5.3), (5.4, 5.2))
    pygame.draw.polygon(s, _WHITE, [((x + k * a) * u, (y + k * b) * u) for a, b in shape])


def _t_scroll(s, u):
    _dot(s, u, 12, 10.5)
    _arrow(s, [(12, 8.0), (12, 4.8)], u, w=1.4, head=1.6)
    _arrow(s, [(12, 13.0), (12, 16.2)], u, w=1.4, head=1.6)


def _t_home(s, u):
    _dot(s, u, 12, 18)
    _arrow(s, [(12, 15.6), (12, 6.5)], u)


def _t_hold(s, u):
    _dot(s, u, 11, 18)
    _arrow(s, [(11, 15.6), (11, 6.5)], u)
    _pause(s, u, 13.6, 7.0)


def _t_press(s, u):
    _dot(s, u, 11, 10.5)
    _pause(s, u, 14.2, 10.5)


def _t_back(s, u):
    _dot(s, u, 8.6, 10.5)
    _arrow(s, [(10.8, 10.5), (15.6, 10.5)], u, head=1.9)


def _t_pinch(s, u):
    _dot(s, u, 10.6, 12.0, 1.4)
    _dot(s, u, 13.4, 9.0, 1.4)
    _arrow(s, [(9.6, 13.1), (7.9, 14.9)], u, w=1.4, head=1.6)
    _arrow(s, [(14.4, 7.9), (16.1, 6.1)], u, w=1.4, head=1.6)


def _c_tap(s, u):
    _stroke(s, _arc_pts(10.5, 9, 2.8, 0, 2 * math.pi, 24), 1.1, u)
    _pointer(s, u, 10.5, 9, 0.85)


def _c_home(s, u):  # dragged from the frame below the screen
    _arrow(s, [(10, 16.6), (10, 6.5)], u)
    _pointer(s, u, 10.4, 17.4, 0.78)


def _c_hold(s, u):
    _arrow(s, [(10, 16.6), (10, 6.5)], u)
    _pause(s, u, 13.2, 7.0)
    _pointer(s, u, 10.4, 17.4, 0.78)


def _c_press(s, u):  # the button held down on the spot
    _stroke(s, _arc_pts(10.5, 9, 2.8, 0, 2 * math.pi, 24), 1.1, u)
    _pause(s, u, 14.6, 6.2)
    _pointer(s, u, 10.5, 9, 0.85)


def _c_back(s, u):
    _arrow(s, [(8.4, 7.6), (15.6, 7.6)], u, head=1.9)
    _pointer(s, u, 8.8, 10.0, 0.78)


def _g_pad(s, u):
    _stroke(s, _rrect_pts(2.6, 5.5, 18.8, 13, 2.2), 1.4, u, closed=True)


def _p_click(s, u):
    _dot(s, u, 12, 12)
    _stroke(s, _arc_pts(12, 12, 3.4, 0, 2 * math.pi, 24), 1.1, u)


def _p_press(s, u):
    _dot(s, u, 11, 12)
    _pause(s, u, 14.4, 12)


def _p_scroll(s, u):
    _dot(s, u, 8.6, 12, 1.4)
    _dot(s, u, 11.8, 12, 1.4)
    _arrow(s, [(16.4, 12), (16.4, 8.0)], u, w=1.3, head=1.5)
    _arrow(s, [(16.4, 12), (16.4, 16.0)], u, w=1.3, head=1.5)


def _p_up(s, u):
    _dot(s, u, 10.3, 15.6, 1.4)
    _dot(s, u, 13.7, 15.6, 1.4)
    _arrow(s, [(12, 13.4), (12, 7.8)], u, w=1.4, head=1.7)


def _p_rest(s, u):
    _dot(s, u, 10.3, 15.6, 1.4)
    _dot(s, u, 13.7, 15.6, 1.4)
    _arrow(s, [(12, 13.4), (12, 7.8)], u, w=1.4, head=1.7)
    _pause(s, u, 14.6, 9.0)


def _p_click2(s, u):
    for x in (10.2, 13.8):
        _dot(s, u, x, 12, 1.4)
    _stroke(s, _rrect_pts(7.0, 9.0, 10, 6, 3), 1.1, u, closed=True)


def _p_right(s, u):
    _dot(s, u, 7.8, 10.3, 1.4)
    _dot(s, u, 7.8, 13.7, 1.4)
    _arrow(s, [(10.2, 12), (16.6, 12)], u, w=1.4, head=1.7)


def _p_pinch(s, u):
    _dot(s, u, 10.6, 13.2, 1.3)
    _dot(s, u, 13.4, 10.8, 1.3)
    _arrow(s, [(9.6, 14.2), (7.6, 16.0)], u, w=1.3, head=1.5)
    _arrow(s, [(14.4, 9.8), (16.4, 8.0)], u, w=1.3, head=1.5)


_ICONS = {
    "home": _icon_home, "switcher": _icon_switcher, "rotate": _icon_rotate, "wifi": _icon_wifi, "usb": _icon_usb, "keypad": _icon_keypad,
    "speaker": _icon_speaker,
    "volume_0": _volume_waves(0), "volume_1": _volume_waves(1), "volume_2": _volume_waves(2), "volume_3": _volume_waves(3),
    "volume_muted": _icon_volume_muted,
    "handset": _handset(-132), "handset_down": _handset(0), "person": _icon_person, "chevron_down": _icon_chevron_down,
    "settings": _icon_settings, "minimize": _icon_minimize, "close": _icon_close, "lock": _icon_lock,
    "phone": _icon_phone, "camera": _icon_camera, "mini": _icon_mini, "expand": _icon_expand, "warning": _icon_warning, "info": _icon_info, "minus": _icon_minus, "plus": _icon_plus,
    "backspace": _icon_backspace, "screenshot": _icon_screenshot, "record": _icon_record, "stop": _icon_stop,
    "more": _icon_more, "grip": _icon_grip, "check": _icon_check, "folder": _icon_folder, "coffee": _icon_coffee,
    "external": _icon_external,
    "photos": _icon_photos, "play": _icon_play, "pause": _icon_pause, "drop": _icon_drop, "qr": _icon_qr, "search": _icon_search, "apps": _icon_apps,
    "control_center": _icon_control_center, "notification_center": _icon_notification_center,
    "g_phone": _g_phone, "g_mouse": _g_mouse, "m_tap": _m_tap, "m_scroll": _m_scroll,
    "m_home": _m_home, "m_hold": _m_hold, "m_press": _m_press, "m_back": _m_back,
    "m_pinch": _m_pinch, "m_lbutton": _m_lbutton, "m_rbutton": _m_rbutton,
    "m_mbutton": _m_mbutton, "m_wheel": _m_wheel, "dev_mouse": _dev_mouse, "dev_touchpad": _dev_touchpad,
    "dev_touch": _dev_touch, "dev_keyboard": _dev_keyboard, "m_lock": _m_lock, "m_copy": _m_copy,
    "t_scroll": _t_scroll, "t_home": _t_home, "t_hold": _t_hold, "t_press": _t_press, "t_back": _t_back, "t_pinch": _t_pinch,
    "c_tap": _c_tap, "c_home": _c_home, "c_hold": _c_hold, "c_press": _c_press, "c_back": _c_back, "g_pad": _g_pad, "p_click": _p_click, "p_press": _p_press,
    "p_scroll": _p_scroll, "p_up": _p_up, "p_rest": _p_rest, "p_click2": _p_click2, "p_right": _p_right,
    "p_pinch": _p_pinch,
}


@lru_cache(maxsize=256)
def icon(name: str, size: int, color: tuple) -> pygame.Surface:
    draw = _ICONS[name]
    return _tint(_mask(size, size, lambda s, k: draw(s, size * k / 24)), color)


@lru_cache(maxsize=64)
def spinner(size: int, step: int, color: tuple, steps: int = 12) -> pygame.Surface:
    """Frame ``step`` of a spinning 270-degree arc."""
    a0 = -2 * math.pi * step / steps

    def draw(s: pygame.Surface, k: float) -> None:
        u = size * k / 24
        _stroke(s, _arc_pts(12, 12, 9, a0, a0 + math.radians(270), 48), 2.4, u)

    return _tint(_mask(size, size, draw), color)


@lru_cache(maxsize=8)
def vertical_gradient(w: int, h: int, top: tuple, bottom: tuple) -> pygame.Surface:
    s = pygame.Surface((max(1, w), max(1, h)))
    for y in range(s.get_height()):
        t = y / max(1, s.get_height() - 1)
        s.fill(tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)), pygame.Rect(0, y, s.get_width(), 1))
    return s


@lru_cache(maxsize=64)
def toast(s: str, size: int, color: tuple = ON_DARK, bg: tuple = (0, 0, 0, 175), weight: str = "regular") -> pygame.Surface:
    """Text on a rounded translucent capsule."""
    img = text(s, size, color, weight)
    pad_x, pad_y = int(size * 0.9), int(size * 0.35)
    w, h = img.get_width() + 2 * pad_x, img.get_height() + 2 * pad_y
    out = round_rect(w, h, h / 2, bg).copy()
    out.blit(img, (pad_x, pad_y))
    return out
