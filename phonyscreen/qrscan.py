"""QR codes in the phone's picture (v0.3, owner's pick 2026-12-10: an automatic chip, "Open link" / "Copy").

About twice a second, while the picture changes, a worker thread takes the newest decoded frame's
brightness plane (no RGB conversion), halves it, and asks zxing-cpp (Apache-2.0, a 1.2 MB wheel) for
QR codes. Nothing leaves the PC; the window shows the result as a chip under the code.

``QrScanner.offer(frame, visible, seq)`` from the window loop; ``found`` is the latest ``Found`` or None.
Only http(s) links are ever opened, in the PC's browser, after a click; anything else can be copied.
"""

from __future__ import annotations

import dataclasses
import logging
import re
import threading
import time
import unicodedata
from typing import Any, Optional
from urllib.parse import urlsplit

log = logging.getLogger("phonyscreen.qrscan")

INTERVAL = 0.5  # seconds between scans while the picture changes
KEEP = 0.8  # once newer pictures no longer show the code, its chip stays this long (a scroll, a refocus)
FOREIGN = "Foreign letters"
SHRINK = 2  # scan at half size: a phone-sized picture still has codes of 100+ px


@dataclasses.dataclass(frozen=True)
class Found:
    text: str
    corners: tuple  # ((x, y) x 4) in the frame's visible pixels, full size
    size: tuple  # (w, h) of the visible frame

    @property
    def link(self) -> Optional[str]:
        return link_of(self.text)

    @property
    def label(self) -> str:
        return label_of(self.text)


ASCII_HOST = re.compile(r"[A-Za-z0-9._-]+")  # (not re.I: that takes "\u017f" for an s and the Kelvin sign for a k)


def _address(host: str) -> bool:
    """An IP address in its usual form."""
    import ipaddress

    try:
        ipaddress.ip_address(host)  # (four numbers without leading zeros, or IPv6)
        return True
    except ValueError:
        return False


def _plain_numbers(host: str) -> bool:
    """False for an address in numbers that isn't written as everyone does (192.168.1.1): one long number, hex, fewer parts."""
    last = host.rstrip(".").rsplit(".", 1)[-1]
    return not (last.isdigit() or last.lower().startswith("0x")) or _address(host)


def _host_of(text: str) -> Optional[tuple[str, str]]:
    """Where a web link goes, as a browser reads it: (the host in ASCII, as it's looked up; the host as written, tidied up).
    None if it isn't one, or isn't plainly written: then it's only offered to copy."""
    t = text.strip()
    if any(ord(c) < 0x21 or 0x7F <= ord(c) < 0xA0 for c in t):
        return None
    # Only a plainly written site
    authority = re.match(r"https?://([^/?#]*)", t, re.I)
    if authority is None or not authority.group(1) or "\\" in authority.group(1):
        return None
    try:
        host = urlsplit(t).hostname or ""
        urlsplit(t).port  # (a port that isn't one raises here)
    except ValueError:
        return None
    if ":" in host:  # an IPv6 address
        return None if "." in host or "%" in host or not _address(host) else (f"[{host}]", f"[{host}]")
    if ASCII_HOST.fullmatch(host):
        return (host.lower(), host.lower()) if _plain_numbers(host) else None
    if not host or "%" in host or host.isascii():
        return None
    import idna

    try:
        tidy = idna.uts46_remap(host, std3_rules=True)  # (as browsers do: full-width dots, invisible characters)
        if not tidy or not all(tidy.rstrip(".").split(".")) or not _plain_numbers(tidy):
            return None
        try:
            return idna.encode(tidy).decode("ascii"), tidy
        except idna.IDNAError:  # (an emoji, say: browsers open those)
            return ".".join(p if p.isascii() else "xn--" + p.encode("punycode").decode("ascii") for p in tidy.split(".")), tidy
    except (idna.IDNAError, UnicodeError):
        return None


def link_of(text: str) -> Optional[str]:
    """The text as a web link to open, or None (only http / https: never a file, a script or an app link). It goes to exactly
    the site that ``site_of`` names: the host is written out the way it's looked up."""
    host = _host_of(text)
    if host is None:
        return None
    t = text.strip()
    scheme, rest = t.split("://", 1)
    authority = re.match(r"[^/?#]*", rest).group(0)  # type: ignore[union-attr]
    user, at, place = authority.rpartition("@")
    port = re.search(r":\d*$", place) if not place.endswith("]") else None
    return f"{scheme}://{user}{at}{host[0]}{port.group(0) if port else ''}{rest[len(authority):]}"


def _latin(name: str) -> bool:
    """Every letter from the Latin alphabet (ç and ş too), and only plain digits."""
    return all(c.isascii() or unicodedata.category(c).startswith("M")
               or (c.isalpha() and unicodedata.name(c, "").startswith("LATIN ")) for c in name)


def site_of(text: str) -> tuple[str, str]:
    """What the card says about a link's site: (title, the small line under it). A name that isn't plain ASCII also shows its
    xn-- form, the one that's really looked up. With letters that aren't Latin that form is the title: under a perfect
    "apple.com" in Cyrillic letters a small line is easy to miss (owner 2026-12-22)."""
    host = _host_of(text)
    if host is None:
        return "", ""
    plain, name = (h[4:] if h.startswith("www.") and h.count(".") > 1 else h for h in host)
    if plain == name:
        return plain, ""
    return (name, plain) if _latin(name) else (plain, f"{FOREIGN}, looks like {name}")


def label_of(text: str, limit: int = 34) -> str:
    """What the chip says: a link's site (where it really goes), a Wi-Fi network's name, or the text."""
    if link_of(text):
        return site_of(text)[0]
    t = " ".join(text.split())
    if t.upper().startswith("WIFI:"):
        for part in t[5:].split(";"):
            if part.upper().startswith("S:"):
                return f"Wi-Fi: {part[2:]}"[:limit]
        return "Wi-Fi network"
    return t if len(t) <= limit else t[:limit - 1] + "…"


def luma(frame: Any, visible: tuple[int, int]) -> Any:
    """The visible part of a decoded frame's brightness plane, halved (a numpy uint8 array)."""
    import numpy as np

    if frame.format.name not in ("yuv420p", "yuvj420p", "nv12"):
        frame = frame.reformat(format="yuv420p")
    plane = frame.planes[0]
    h, w = frame.height, frame.width
    stride = plane.line_size
    y = np.frombuffer(plane, np.uint8)[: stride * h].reshape(h, stride)[:, :w]
    vw, vh = min(visible[0], w), min(visible[1], h)
    return np.ascontiguousarray(y[:vh:SHRINK, :vw:SHRINK])


def scan(gray: Any) -> list[tuple[str, tuple]]:
    """QR codes in a grayscale picture: (text, corners) each, corners in the picture's pixels."""
    import zxingcpp

    out = []
    for r in zxingcpp.read_barcodes(gray, formats=zxingcpp.BarcodeFormat.QRCode):
        if not r.valid or not r.text:
            continue
        p = r.position
        corners = tuple((pt.x, pt.y) for pt in (p.top_left, p.top_right, p.bottom_right, p.bottom_left))
        out.append((r.text, corners))
    return out


class QrScanner:
    def __init__(self) -> None:
        self.found: Optional[Found] = None
        self.version = 0  # bumps when ``found`` changes
        self._missing_since: Optional[float] = None  # first scan without the code; None while it's there
        self._last = 0.0
        self._last_seq: Any = None
        self._busy = False
        self._lock = threading.Lock()
        self.available = True
        try:
            import importlib
            importlib.import_module("zxingcpp")
        except Exception as e:  # noqa: BLE001 - no chip, everything else works
            log.warning("QR codes off: %s", e)
            self.available = False

    def clear(self) -> None:
        with self._lock:
            if self.found is not None:
                self.found = None
                self.version += 1

    def tick(self, now: float) -> None:
        """Drop a chip whose code newer pictures haven't shown for a while. A still screen sends no new
        frames: the chip stays as long as nothing changes (it used to time out, and a click meant for it
        reached the phone)."""
        with self._lock:
            if self.found is not None and self._missing_since is not None and now - self._missing_since > KEEP:
                self.found = None
                self.version += 1

    def offer(self, frame: Any, visible: tuple[int, int], seq: Any, now: float) -> None:
        """The newest frame; scanned on a worker if it's time and the picture changed."""
        if not self.available or frame is None or self._busy or seq == self._last_seq or now - self._last < INTERVAL:
            return
        self._busy, self._last, self._last_seq = True, now, seq
        threading.Thread(target=self._work, args=(frame, visible), daemon=True, name="qr-scan").start()

    def _work(self, frame: Any, visible: tuple[int, int]) -> None:
        try:
            t0 = time.perf_counter()
            codes = scan(luma(frame, visible))
            took = time.perf_counter() - t0
            with self._lock:
                if codes:
                    text, corners = codes[0]
                    full = tuple((x * SHRINK, y * SHRINK) for x, y in corners)
                    new = Found(text, full, (min(visible[0], frame.width), min(visible[1], frame.height)))
                    if self.found is None or self.found.text != new.text or self.found.corners != new.corners:
                        if self.found is None or self.found.text != new.text:
                            log.info("QR code in the picture (%s, %.0f ms)", "link" if new.link else "text", took * 1000)
                        self.found = new
                        self.version += 1
                    self._missing_since = None
                elif self._missing_since is None:
                    self._missing_since = time.monotonic()
        except Exception as e:  # noqa: BLE001 - a missed scan, the next one comes
            log.debug("QR scan failed: %s", e)
        finally:
            self._busy = False


def to_window(corners: tuple, size: tuple[int, int], rotation: int, screen: Any) -> Any:
    """A code's box in window pixels: frame pixels (visible part, ``size``) turned ``rotation`` degrees
    clockwise like the picture, scaled into ``screen`` (a pygame.Rect of the shown picture)."""
    import pygame

    w, h = size
    pts = []
    for x, y in corners:
        r = rotation % 360
        if r == 90:
            x, y = h - y, x
        elif r == 180:
            x, y = w - x, h - y
        elif r == 270:
            x, y = y, w - x
        pts.append((x, y))
    tw, th = (h, w) if rotation % 180 else (w, h)
    sx, sy = screen.w / max(1, tw), screen.h / max(1, th)
    xs = [screen.x + x * sx for x, _ in pts]
    ys = [screen.y + y * sy for _, y in pts]
    return pygame.Rect(int(min(xs)), int(min(ys)), max(1, int(max(xs) - min(xs))), max(1, int(max(ys) - min(ys))))
