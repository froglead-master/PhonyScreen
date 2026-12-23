"""What's on the iPhone's clipboard now, and which Windows copies are still to be sent (known issue #349).

``Held`` = one note of what the iPhone's clipboard holds: a text, a picture, dropped files or something else. It lives
with the connection (``LeanMirror.clipboard``, only its own loop changes it) and None means "can't know": after a
reconnect until it's read, after a copy that failed or wasn't confirmed, after something typed through the clipboard that
nothing could be put back over. A copy from Windows is skipped only if the note says the iPhone holds exactly that.
Until 0.9.0 the window remembered the last text and the last picture it had sent, each on its own, and neither knew when
the other, a dropped file or a copy on the iPhone had replaced it.

``WindowsCopies`` = the window's side: which state of Windows' clipboard (its change counter) was already handed over, and
which one came from the iPhone or from ourselves and never goes there."""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

logger = logging.getLogger("phonyscreen.viewer")  # (the clipboard's log lines keep their name)


@dataclass(eq=False)
class Held:
    kind: str  # "text", "picture", "files" or "other"
    key: str = ""  # a hash of the content; "" = never the same as anything
    text: Optional[str] = field(default=None, repr=False)  # put back after typing through the clipboard
    from_pc: bool = False
    before: Any = None  # the iPhone's change number just before we put this there
    change: Any = None  # ... and the one it was read at, for what was copied on the iPhone

    def same(self, other: "Optional[Held]") -> bool:
        return other is not None and bool(self.key) and (self.kind, self.key) == (other.kind, other.key)


def text(value: str, from_pc: bool = False) -> Held:
    return Held("text", hashlib.sha1(value.encode("utf-8", "surrogatepass")).hexdigest(), value, from_pc)


def picture(data: bytes, from_pc: bool = False) -> Held:
    return Held("picture", hashlib.sha1(data).hexdigest(), None, from_pc)


def read(content: Any, change: Any = None) -> Optional[Held]:
    """What a look at the iPhone's clipboard found (pymobiledevice3's PasteboardContent); None = nothing on it."""
    if getattr(content, "text", None):
        held = text(content.text)
    elif getattr(content, "image", None):
        held = picture(content.image)
    elif getattr(content, "types", None):
        held = Held("other")
    else:
        return None
    held.change = change
    return held


def dropped(drops: Iterable[Any]) -> Held:
    """Files dropped on the window (dropfile.Dropped)."""
    drops = list(drops)
    if len(drops) == 1 and drops[0].kind == "text":
        return text(drops[0].text, from_pc=True)
    if len(drops) == 1 and drops[0].kind == "picture":
        return picture(drops[0].data, from_pc=True)
    return Held("files", from_pc=True)


class WindowsCopies:
    """Which of Windows' copies go to the iPhone. Window thread only."""

    def __init__(self) -> None:
        self.seen = -1  # the counter of the last copy handed to a connection (or left out on purpose)
        self.not_ours_to_send = -1  # ... of the last one that came from the iPhone or from PhonyScreen itself
        self._told = -1
        self._conn: Any = None  # the connection ``seen`` was handed to

    def came_from_us(self, seqno: int) -> None:
        self.seen = self.not_ours_to_send = seqno

    def skip(self, seqno: int, conn: Any) -> None:
        """What Windows holds now stays here on this connection (a file is being dropped)."""
        self.seen, self._conn = seqno, conn

    def look(self, seqno: int, conn: Any, typed: bool = False) -> str:
        """"new": a copy that never reached the iPhone. "again": one that did, but over an earlier connection, or that
        failed on this one: it goes there only if nothing newer is on the iPhone's clipboard. "typed": at a Ctrl+V, a
        letter was typed through the iPhone's clipboard since (``typed``), so it may be there instead of this copy.
        "": nothing to do."""
        if seqno == self.not_ours_to_send:
            if self._told != seqno:
                self._told = seqno
                logger.info("Windows copy not sent: it came from the iPhone or PhonyScreen")
            return ""
        unsent = getattr(self._conn, "clip_unsent", False)
        if seqno != self.seen or (unsent and conn is not self._conn):
            why = "new"
        elif unsent or conn is not self._conn:
            why = "again"
        else:
            return "typed" if typed else ""
        self.seen, self._conn = seqno, conn
        return why
