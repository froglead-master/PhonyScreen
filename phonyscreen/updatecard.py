"""Text for the update rows in Settings › About: the first lines of a release's notes.

(Until 0.1.2 a notice box sat over the top of the phone; the owner found it in the way, 2026-12-09:
the update now shows in Settings › About, and a dot on the settings button says one is there.)
"""

from __future__ import annotations

import re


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
