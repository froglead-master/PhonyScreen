"""Files dropped on the window go on the iPhone's clipboard as what they are (v0.2, docs/FEATURES.md).

A PDF or other document is pasted in the Files app (Ctrl+V in a folder) and shared from there; a
picture pastes into any app that takes pictures; a small text file arrives as text. The pasteboard
service can't pass a file name (docs/FEATURES.md), so Files names the paste after its type
("PDF document").

``read(path)`` turns one dropped path into a ``Dropped``; ``items(drops)`` builds the pasteboard
items for one SET. No phone and no window here: unit-tested in tests/test_dropfile.py.
"""

from __future__ import annotations

import io
import os
from dataclasses import dataclass
from typing import Any, Optional

MAX_BYTES = 100 * 1024 * 1024  # 50 MB was tested (16 s over Wi-Fi); the file is held in memory
MAX_TEXT_BYTES = 256 * 1024  # a .txt up to this size arrives as text; bigger ones as a file

PICTURES = {  # sent as they are: iOS reads these
    ".png": "public.png", ".jpg": "public.jpeg", ".jpeg": "public.jpeg", ".gif": "com.compuserve.gif",
    ".heic": "public.heic", ".heif": "public.heif",
}
CONVERTED = {".bmp", ".webp", ".tif", ".tiff", ".ico"}  # pictures iOS's pasteboard may not take: sent as PNG
FILES = {  # extension -> Apple's type name (UTI)
    ".pdf": "com.adobe.pdf",
    ".doc": "com.microsoft.word.doc", ".docx": "org.openxmlformats.wordprocessingml.document",
    ".xls": "com.microsoft.excel.xls", ".xlsx": "org.openxmlformats.spreadsheetml.sheet",
    ".ppt": "com.microsoft.powerpoint.ppt", ".pptx": "org.openxmlformats.presentationml.presentation",
    ".zip": "public.zip-archive", ".csv": "public.comma-separated-values-text", ".rtf": "public.rtf",
    ".html": "public.html", ".htm": "public.html", ".json": "public.json", ".xml": "public.xml",
    ".txt": "public.plain-text", ".md": "net.daringfireball.markdown",
    ".mp3": "public.mp3", ".m4a": "com.apple.m4a-audio", ".wav": "com.microsoft.waveform-audio",
    ".mp4": "public.mpeg-4", ".mov": "com.apple.quicktime-movie", ".m4v": "com.apple.m4v-video",
    ".epub": "org.idpf.epub-container", ".svg": "public.svg-image", ".vcf": "public.vcard",
    ".ics": "com.apple.ical.ics",
}
# Any other file. Files pastes "public.content" as a file named "content" without an ending, which the user
# renames; it ignores a paste of "public.data" and "public.item" (phone test 2026-12-09).
OTHER = "public.content"


class DropRefused(Exception):
    """The dropped thing can't go to the phone; the message is for the user."""


@dataclass
class Dropped:
    kind: str  # "text", "picture" or "file"
    name: str  # the file's name on the PC (for messages; the phone doesn't get it)
    uti: str = ""
    data: bytes = b""
    text: str = ""

    @property
    def size(self) -> int:
        return len(self.data) if self.kind != "text" else len(self.text.encode("utf-8"))


def _as_text(data: bytes) -> Optional[str]:
    for enc in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        if "\x00" not in text:
            return text
    return None


def _to_png(data: bytes) -> bytes:
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        out = io.BytesIO()
        img.convert("RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB").save(out, "PNG")
        return out.getvalue()


def read(path: str) -> Dropped:
    name = os.path.basename(path.rstrip("\\/")) or path
    if os.path.isdir(path):
        raise DropRefused(f"{name} is a folder: drop files")
    try:
        size = os.path.getsize(path)
        if size > MAX_BYTES:
            raise DropRefused(f"{name} is too big ({size // (1024 * 1024)} MB; up to {MAX_BYTES // (1024 * 1024)} MB)")
        with open(path, "rb") as f:
            data = f.read(MAX_BYTES + 1)
    except OSError as e:
        raise DropRefused(f"Couldn't read {name}: {e.strerror or e}") from e
    if len(data) > MAX_BYTES:
        raise DropRefused(f"{name} is too big (up to {MAX_BYTES // (1024 * 1024)} MB)")
    if not data:
        raise DropRefused(f"{name} is empty")
    ext = os.path.splitext(name)[1].lower()
    if ext == ".txt" and len(data) <= MAX_TEXT_BYTES:
        text = _as_text(data)
        if text is not None and text.strip():
            return Dropped("text", name, text=text)
    if ext in PICTURES:
        return Dropped("picture", name, PICTURES[ext], data)
    if ext in CONVERTED:
        try:
            return Dropped("picture", name, "public.png", _to_png(data))
        except Exception:  # noqa: BLE001 - not a picture after all: as a file
            pass
    return Dropped("file", name, FILES.get(ext, OTHER), data)


def items(drops: list[Dropped]) -> list[dict[str, Any]]:
    """The pasteboard items of one SET: one per dropped file."""
    from pymobiledevice3.remote.core_device import pasteboard_service as pb

    return [pb.text_item(d.text) if d.kind == "text" else pb.data_item(d.uti, d.data) for d in drops]


def size_text(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.0f} MB" if n >= 10 * 1024 * 1024 else f"{n / (1024 * 1024):.1f} MB"
    return f"{max(1, n // 1024)} KB"


def what(drops: list[Dropped]) -> str:
    """Short name of what was dropped, for messages."""
    if len(drops) == 1:
        return drops[0].name if len(drops[0].name) <= 28 else drops[0].name[:25] + "…"
    return f"{len(drops)} files"


def paste_where(right_click_holds: bool = True) -> str:
    """How a file gets into Files: Files' own Paste, in a folder's touch-and-hold menu. Not Cmd+V: in the 0.7.3 hand
    pass Files ignored the card's Cmd+V ten times in a row in a folder (with the PC keyboard attached before or
    after Files came forward, after a tap in the folder), while the menu's Paste pasted the same PDF at once; an
    earlier phone test the same day had seen Cmd+V paste twice. Right-click is touch and hold unless the setting
    makes it Home."""
    how = "right-click" if right_click_holds else "click and hold"
    return f"In a folder in Files, {how} an empty spot, then Paste."


PASTE_WHERE = paste_where()


def _not_for_files(kinds: set[str]) -> str:
    """The dropped things that go over as themselves, not as files: "Pictures paste", "Text pastes"."""
    names = [n for k, n in (("picture", "pictures"), ("text", "text")) if k in kinds]
    return " and ".join(names).capitalize() + (" pastes" if names == ["text"] else " paste")


def card(drops: list[Dropped]) -> tuple[str, list[str]]:
    """After a drop (v0.7 R17): the card's kind ("files": Open Files and how to paste there; "paste": Paste) and its
    lines (a file's first line is ``PASTE_WHERE``: the viewer words it for its right-click setting)."""
    kinds = {d.kind for d in drops}
    if kinds <= {"text", "picture"}:
        return "paste", ["Paste it where you want it, such as in a message."]
    lines = [PASTE_WHERE]
    if kinds & {"text", "picture"}:  # (Files has no Paste for those: owner 2026-12-23)
        lines.append(f"{_not_for_files(kinds)} elsewhere, such as in a message.")
    unknown = [d for d in drops if d.kind == "file" and d.uti == OTHER]
    if unknown:
        ext = os.path.splitext(unknown[0].name)[1]
        lines.append("Then rename “content”" + (f" to end in {ext}." if ext and len(ext) <= 8 else "."))
    return "files", lines


def done_message(drops: list[Dropped]) -> str:
    kinds = {d.kind for d in drops}
    # short: a note wider than the phone's picture wraps (the owner's first drop: "Ctrl+V" alone on a line)
    if kinds <= {"text", "picture"}:
        return "On the iPhone's clipboard: Ctrl+V pastes it"
    if kinds & {"text", "picture"}:
        return f"On the iPhone's clipboard: files paste in Files, {_not_for_files(kinds).lower()} elsewhere"
    unknown = [d for d in drops if d.kind == "file" and d.uti == OTHER]
    if unknown:
        ext = os.path.splitext(unknown[0].name)[1]
        return ("On the iPhone's clipboard: Paste in Files, then rename \"content\""
                + (f" to end in {ext}" if ext and len(ext) <= 8 else " to its real name"))
    return "On the iPhone's clipboard: Paste in Files"
