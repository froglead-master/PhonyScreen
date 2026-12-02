"""The small update notice over the top of the phone: version, the first lines of the release notes,
Install / Later / Release notes; progress while it downloads; what went wrong if it did. It never
blocks the phone: the rest of the screen stays usable, and nothing happens until Install is clicked.
"""

from __future__ import annotations

import re
from typing import Optional

import pygame

from phonyscreen import style
from phonyscreen.updater import Updater


def notes_preview(text: str, lines: int = 3) -> list[str]:
    """The first lines of release notes as plain text (Markdown marks and links dropped)."""
    out: list[str] = []
    for raw in (text or "").splitlines():
        s = raw.strip()
        if not s or s.startswith(("<!--", "**Full Changelog**", "## What's Changed")):
            continue
        s = re.sub(r"^#+\s*|^[-*+]\s+", "", s)
        s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)  # [text](link) -> text
        s = re.sub(r"https?://\S+", "", s)
        s = re.sub(r"[*_`]", "", s).strip()
        s = re.sub(r"\s+by @\S+ in\s*$", "", s)  # GitHub's generated notes: "... by @user in #12"
        if s:
            out.append(s)
        if len(out) >= lines:
            break
    return out


def draw(surf: pygame.Surface, area: pygame.Rect, ui: float, upd: Updater, hover: Optional[str] = None) -> dict[str, pygame.Rect]:
    """Draw the notice at the top of ``area`` (the phone's screen); returns the hit rectangles."""
    rel = upd.notice
    if rel is None:
        return {}

    def p(v: float) -> int:
        return max(1, round(v * ui))

    pad, fs, small = p(14), max(12, round(13 * ui)), max(11, round(12 * ui))
    w = min(area.w - p(20), p(380))
    x = area.centerx - w // 2
    inner = w - 2 * pad
    lines: list[tuple[str, int, tuple, str]] = []  # text, size, colour, weight
    buttons: list[tuple[str, str, bool]] = []  # key, label, primary
    if upd.phase == "available":
        lines.append((f"PhonyScreen {rel.version} is available", fs, style.TEXT, "semibold"))
        for n in notes_preview(rel.notes):
            for ln in style.wrap(n, small, inner)[:1]:
                lines.append(("· " + ln, small, (200, 200, 206), "regular"))
        for ln in style.wrap("Install closes PhonyScreen and opens the new version.", small, inner)[:2]:
            lines.append((ln, small, style.MUTED, "regular"))
        buttons = [("install", "Install", True), ("later", "Later", False), ("notes", "Release notes", False)]
    elif upd.phase == "downloading":
        lines.append((f"Downloading PhonyScreen {rel.version}…  {int(upd.progress * 100)} %", fs, style.TEXT, "semibold"))
    elif upd.phase == "installing":
        lines.append((f"Installing PhonyScreen {rel.version}…", fs, style.TEXT, "semibold"))
        for ln in style.wrap("PhonyScreen closes and the new version opens in a moment.", small, inner)[:2]:
            lines.append((ln, small, style.MUTED, "regular"))
    else:  # refused / error
        lines.append(("Update not installed", fs, style.TEXT, "semibold"))
        for ln in style.wrap(upd.message or "Something went wrong.", small, inner):
            lines.append((ln, small, (255, 170, 160) if upd.phase == "refused" else (200, 200, 206), "regular"))
        buttons = [("later", "Close", False), ("notes", "Release notes", False)]
    line_h = [size + p(6) for _, size, _, _ in lines]
    h = pad * 2 + sum(line_h) + (p(40) if buttons else 0) + (p(12) if upd.phase == "downloading" else 0)
    box = pygame.Rect(x, area.top + p(12), w, h)
    surf.blit(style.round_rect(box.w, box.h, p(14), (34, 34, 38, 250)), box.topleft)
    surf.blit(style.round_rect(box.w, box.h, p(14), style.PANEL_EDGE, 1), box.topleft)
    hits: dict[str, pygame.Rect] = {"box": box}
    y = box.y + pad
    for (text, size, color, weight), lh in zip(lines, line_h):
        img = style.text(text, size, color, weight)
        if img.get_width() > inner:  # one line each: cut what doesn't fit
            img = img.subsurface(pygame.Rect(0, 0, inner, img.get_height()))
        surf.blit(img, (box.x + pad, y))
        y += lh
    if upd.phase == "downloading":
        bar = pygame.Rect(box.x + pad, y + p(2), inner, p(6))
        surf.blit(style.round_rect(bar.w, bar.h, bar.h / 2, (60, 60, 66)), bar.topleft)
        done = max(bar.h, int(bar.w * min(1.0, upd.progress)))
        surf.blit(style.round_rect(done, bar.h, bar.h / 2, style.ACCENT), bar.topleft)
    bx = box.x + pad
    for key, label, primary in buttons:
        img = style.text(label, small, (255, 255, 255) if primary else ((120, 180, 255) if key == "notes" else style.TEXT),
                         "semibold" if primary else "regular")
        r = pygame.Rect(bx, box.bottom - pad - p(30), img.get_width() + (p(28) if key != "notes" else p(8)), p(30))
        if key != "notes":
            color = (style.ACCENT if hover != key else (40, 150, 255)) if primary else (style.PILL_HOVER if hover == key else (52, 52, 58))
            surf.blit(style.round_rect(r.w, r.h, p(9), color), r.topleft)
        style.blit_center(surf, img, r.center)
        hits[key] = r
        bx = r.right + p(8)
    return hits
