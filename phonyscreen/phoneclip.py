"""Text from the phone's clipboard when a copy carries no plain text of its own.

WebKit-based apps (Gmail, browsers, mail) offer about eight types per copy, in an order that changes
from copy to copy: HTML, a web archive, plain text, RTF, ... pymobiledevice3 asks only for each item's
first (primary) type, because asking for more can stall the phone's pasteboard daemon for a minute,
so the plain-text version often doesn't arrive. When the primary type is HTML or a web archive (which
wraps the HTML), the text is extracted here. A copy whose primary types give neither text nor a picture
but that offers a text type further down (a link, RTF first, an attributed string) is pulled in full
(`promises_text`; LeanMirror enables allow_full_pull): pymobiledevice3 pulls in full only for a promised
picture, so such copies never reached Windows (owner 2026-12-15: a phone copy that wouldn't paste).
"""

from __future__ import annotations

import asyncio
import logging
import plistlib
import re
from html.parser import HTMLParser
from typing import Any, Optional

logger = logging.getLogger("phonyscreen.viewer")  # (the window's log, like the mirror's)

UTI_HTML = "public.html"
UTI_WEB_ARCHIVES = ("Apple Web Archive pasteboard type", "com.apple.webarchive")

_BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "dd", "div", "dl", "dt", "figcaption", "figure",
    "footer", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p",
    "pre", "section", "table", "tr", "ul",
}
_SKIP_TAGS = {"head", "script", "style", "title"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def _break(self, blank_line: bool = False) -> None:
        """End the current line at a block boundary, unless it already ended (no doubled breaks)."""
        tail = "".join(self.parts[-3:]).rstrip(" ")
        if tail and not tail.endswith("\n"):
            self.parts.append("\n")
        if blank_line:
            self.parts.append("\n")

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag == "br":
            self.parts.append("\n")
        elif tag in _BLOCK_TAGS:
            self._break()

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self._break(blank_line=tag == "p")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(re.sub(r"[ \t\r\n\f]+", " ", data))  # HTML whitespace collapsing


def html_to_text(html: str) -> str:
    """Readable plain text of an HTML fragment: block elements and <br> become line breaks."""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    text = "".join(parser.parts).replace("\xa0", " ")
    text = "\n".join(line.strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _inline(data_map: dict[str, Any], uti: str) -> Optional[bytes]:
    datum = data_map.get(uti)
    raw = datum.get("data") if isinstance(datum, dict) else None
    return bytes(raw) if isinstance(raw, (bytes, bytearray)) and raw else None


def _decode(raw: bytes, encoding: Optional[str]) -> str:
    try:
        return raw.decode(encoding or "utf-8", errors="replace")
    except LookupError:  # an encoding name Python doesn't know
        return raw.decode("utf-8", errors="replace")


def web_archive_html(archive: bytes) -> Optional[str]:
    """HTML of a WebKit web archive's main resource (a binary plist), or None."""
    try:
        main = plistlib.loads(archive).get("WebMainResource") or {}
    except Exception:
        return None
    data = main.get("WebResourceData")
    if not isinstance(data, bytes) or "html" not in str(main.get("WebResourceMIMEType", "text/html")):
        return None
    return _decode(data, main.get("WebResourceTextEncodingName"))


def snapshot_html_text(snapshot: dict[str, Any]) -> Optional[str]:
    """Text of the first item that carries inline HTML or a web archive, or None."""
    pasteboard = snapshot.get("pasteboard")
    if isinstance(pasteboard, dict):
        snapshot = pasteboard
    for item in snapshot.get("items") or []:
        data_map = item.get("data") or {}
        html: Optional[str] = None
        raw = _inline(data_map, UTI_HTML)
        if raw is not None:
            html = _decode(raw, "utf-8")
        else:
            for uti in UTI_WEB_ARCHIVES:
                archive = _inline(data_map, uti)
                html = web_archive_html(archive) if archive is not None else None
                if html:
                    break
        text = html_to_text(html) if html else ""
        if text:
            return text
    return None


UTI_URL = "public.url"
UTI_UTF16 = ("public.utf16-plain-text", "public.utf16-external-plain-text")
# Types that carry text or turn into it. Any other type with "text" in its name counts too
# (public.utf8-tab-separated-values-text, ...).
TEXT_UTIS = frozenset({
    "public.utf8-plain-text", "public.plain-text", "public.text", *UTI_UTF16, UTI_URL, "public.rtf",
    "public.rtfd", "com.apple.flat-rtfd", UTI_HTML, *UTI_WEB_ARCHIVES, "com.apple.uikit.attributedstring",
})


def is_text_type(uti: str) -> bool:
    return uti in TEXT_UTIS or "text" in uti.lower()


def _items(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    pasteboard = snapshot.get("pasteboard")
    if isinstance(pasteboard, dict):
        snapshot = pasteboard
    return [item for item in snapshot.get("items") or [] if isinstance(item, dict)]


def promises_text(snapshot: dict[str, Any]) -> bool:
    """Whether a copy offers a text type it didn't carry: the primary-type read left it out, a full pull
    brings it."""
    for item in _items(snapshot):
        data_map = item.get("data") or {}
        for uti in item.get("types") or []:
            if isinstance(uti, str) and is_text_type(uti) and _inline(data_map, uti) is None:
                return True
    return False


def _url_text(raw: bytes) -> Optional[str]:
    """A link's address: plain UTF-8, or an archived NSURL (a binary plist)."""
    if raw.startswith(b"bplist"):
        try:
            value = plistlib.loads(raw)
        except Exception:
            return None
        objects = value.get("$objects") if isinstance(value, dict) else value if isinstance(value, list) else []
        found = [o for o in objects or [] if isinstance(o, str) and "://" in o]
        return found[0] if found else None
    text = _decode(raw, "utf-8").strip("\x00")
    return text or None


def snapshot_other_text(snapshot: dict[str, Any]) -> Optional[str]:
    """Text of the first item that carries UTF-16 text or a link inline, or None (pymobiledevice3 reads
    UTF-8 text only)."""
    for item in _items(snapshot):
        data_map = item.get("data") or {}
        for uti in UTI_UTF16:
            raw = _inline(data_map, uti)
            if raw is not None:
                text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-16-le", errors="replace")
                if text.strip("\x00"):
                    return text.strip("\x00")
        raw = _inline(data_map, UTI_URL)
        text = _url_text(raw) if raw is not None else None
        if text:
            return text
    return None


def snapshot_types(snapshot: dict[str, Any]) -> list[str]:
    """The types a copy offers, for the log when it gave no text: Apple's and public ones by name, the rest
    (an app's own, which name the app) only counted."""
    seen: list[str] = []
    for item in _items(snapshot):
        for uti in item.get("types") or []:
            if isinstance(uti, str) and uti not in seen:
                seen.append(uti)
    named = [u for u in seen if u.startswith(("public.", "com.apple.")) or u in UTI_WEB_ARCHIVES]
    others = len(seen) - len(named)
    return named[:10] + ([f"{others} other(s)"] if others else [])


def worth_reading(snapshot: dict[str, Any]) -> bool:
    """Whether a copy offers anything PhonyScreen brings to Windows: a text type or a picture type on some item,
    judged from its types alone (a snapshot with no data in it is enough)."""
    from pymobiledevice3.remote.core_device import pasteboard_service as pb

    for item in _items(snapshot):
        for uti in item.get("types") or []:
            if isinstance(uti, str) and (is_text_type(uti) or uti in pb.IMAGE_UTIS or uti in UTI_WEB_ARCHIVES):
                return True
    return False


# Types a copy carries to say "don't keep or show this" (nspasteboard.org; password managers on Apple's
# platforms add them). Such a phone copy is marked private on Windows too (winclip.private_formats).
CONCEALED_UTIS = frozenset({
    "org.nspasteboard.ConcealedType", "org.nspasteboard.TransientType",
    "com.agilebits.onepassword", "de.petermaurer.TransientPasteboardType",
})


def snapshot_concealed(snapshot: dict[str, Any]) -> bool:
    """Whether a phone copy marks itself private: a concealed / transient type on any item, or a local-only
    flag in its metadata (iOS's UIPasteboard ``localOnly`` option, if the phone reports it)."""
    pasteboard = snapshot.get("pasteboard")
    if isinstance(pasteboard, dict):
        snapshot = pasteboard
    for item in snapshot.get("items") or []:
        if isinstance(item, dict) and CONCEALED_UTIS.intersection(item.get("types") or []):
            return True
    for key in ("metadata", "sourceMetadata"):
        meta = snapshot.get(key)
        if isinstance(meta, dict) and any(meta.get(k) for k in ("localOnly", "isLocalOnly")):
            return True
    return False


def install() -> None:
    """Make pymobiledevice3's pasteboard reading fall back to the HTML, and mark private copies
    (``content.concealed``, snapshot_concealed). PasteboardContent.from_snapshot
    looks snapshot_text up in its module on every call, so this covers both its PasteboardMonitor and
    read_pasteboard (used by LeanMirror._clip_pull_loop)."""
    from pymobiledevice3.remote.core_device import pasteboard_service as pb

    if getattr(pb.snapshot_text, "_phonyscreen_html", False):
        return
    original = pb.snapshot_text

    def snapshot_text(snapshot: dict[str, Any]) -> Optional[str]:
        return original(snapshot) or snapshot_html_text(snapshot) or snapshot_other_text(snapshot)

    snapshot_text._phonyscreen_html = True  # type: ignore[attr-defined]
    pb.snapshot_text = snapshot_text

    # read_pasteboard pulls every representation (with allow_full_pull) only when this says a picture is
    # out of reach: a text type out of reach counts too. It looks the name up in its module at each call.
    original_promises = pb._promises_an_image

    def promises_something(snapshot: dict[str, Any]) -> bool:
        return original_promises(snapshot) or promises_text(snapshot)

    pb._promises_an_image = promises_something

    # every content read from the phone says whether the copy is private (``concealed``)
    original_from = pb.PasteboardContent.from_snapshot.__func__

    def from_snapshot(cls, snapshot: dict[str, Any]):
        content = original_from(cls, snapshot)
        object.__setattr__(content, "concealed", snapshot_concealed(snapshot))  # a frozen dataclass
        object.__setattr__(content, "types", snapshot_types(snapshot))  # for the log when it gave no text
        return content

    pb.PasteboardContent.from_snapshot = classmethod(from_snapshot)

    # Types first, data only for text or a picture (2026-12-21, docs/ROADMAP.md 10f): each read used to bring a
    # copy's primary type in full, so a file dropped on the window (44 MB) came straight back from the phone after
    # it was sent, again at every connection's start and every time the window lost focus, over the same Wi-Fi
    # link as the picture (it froze for seconds; the next connection started at ~8 frames a second). PhonyScreen
    # brings only text and pictures to Windows: a file is never read. One more small request per read (~0.2 s).
    original_read = pb.read_pasteboard

    async def read_pasteboard(rsd: Any, pasteboard_name: str = pb.GENERAL_PASTEBOARD,
                              allow_full_pull: bool = False) -> tuple[dict[str, Any], Any]:
        async with pb.PasteboardService(rsd) as service:
            promised = await service.get(pasteboard_name, pb.POLICY_ALL_PROMISED)
        if not worth_reading(promised):
            logger.debug("phone clipboard: %s, not text or a picture: not read",
                         ", ".join(snapshot_types(promised)) or "empty")
            return promised, pb.PasteboardContent.from_snapshot(promised)
        return await original_read(rsd, pasteboard_name, allow_full_pull)

    pb.read_pasteboard = read_pasteboard

    # A change PhonyScreen made itself (a drop, a typed ç, a picture from Windows) isn't read back: its change
    # number comes with the SET's reply. Only what the types-only request says is compared.
    original_check = pb.PasteboardMonitor._check

    async def _check(self: Any) -> None:
        try:
            async with pb.PasteboardService(self._rsd) as service:
                promised = await service.get(self._pasteboard_name, pb.POLICY_ALL_PROMISED)
        except Exception:  # noqa: BLE001 - the full check below says what went wrong
            return await original_check(self)
        if self._set_tasks:  # (the daemon answers in order: a SET this change came from has its reply by now)
            await asyncio.wait(list(self._set_tasks), timeout=1.0)
        change = pb._change_id(promised)
        if change is not None and (change == self._last_change or change in self._own_changes):
            self._last_change = change
            return None
        return await original_check(self)

    pb.PasteboardMonitor._check = _check
