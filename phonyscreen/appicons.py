"""The iPhone apps' icons for notifications, kept on disk (polish pass, 2026-12-11).

Notifications come over Bluetooth (ancs.py), which names the app (its bundle id) but has no icon. The
icon comes from SpringBoard over the mirror's connection (``get_icon_pngdata``, ~0.1-0.3 s, as the app
search box does) and is saved as a small rounded PNG in ``%APPDATA%\\PhonyScreen\\app-icons\\`` (owner
2026-12-11: on disk, so the copies in Windows' list can show it too (their app logo has to be a file),
and so icons are there with only Bluetooth connected or right after a start). Only apps that have sent
a notification get one; config.json already lists those apps and their names (Settings > Notifications),
so the files tell nothing new. Notification text is never saved. An icon is fetched again at most once
a day while the phone is connected (an app may change its icon); a failed fetch waits ``RETRY`` before
the next try. The uninstaller's "remove settings" removes the folder with the rest of %APPDATA%\\PhonyScreen.

Window-thread API (``want``, ``path``, ``surface``); the fetching runs on the mirror's loop, one app at a
time; saving (Pillow) happens there too, off the window thread.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import io
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from phonyscreen.keep import keep

log = logging.getLogger("phonyscreen.appicons")

Provider = Callable[[], Optional[tuple[asyncio.AbstractEventLoop, Any]]]
SIZE = 96  # px: sharp on the cards (38 pt) and in Windows' list at 200 %
MAX_AGE = 24 * 3600  # fetched again after a day (while connected)
RETRY = 600  # seconds before trying an app again after a failed fetch
OP_TIMEOUT = 20.0
CORNER = 0.225  # the phone's rounded square (as appsearch draws icons)


def icons_dir() -> Path:
    from phonyscreen.config import CONFIG_PATH

    return CONFIG_PATH.parent / "app-icons"


_SAFE = re.compile(r"[^A-Za-z0-9._-]")


def file_name(app_id: str) -> Optional[str]:
    """``com.apple.MobileSMS`` -> ``com.apple.MobileSMS.png``; nothing that could leave the folder."""
    name = _SAFE.sub("_", app_id.strip())[:120].strip(".")
    return f"{name}.png" if name else None


def rounded_png(png: bytes, size: int = SIZE) -> bytes:
    """The phone's square icon shrunk to ``size`` with its rounded corners (smooth edges)."""
    from PIL import Image, ImageDraw

    img = Image.open(io.BytesIO(png)).convert("RGBA").resize((size, size), Image.LANCZOS)
    big = size * 4
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=round(big * CORNER), fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    alpha = Image.new("L", (size, size), 0)
    alpha.paste(img.getchannel("A"), (0, 0), mask)
    img.putalpha(alpha)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


class IconCache:
    """The icons on disk; ``on_new(app_id)`` (window thread via the caller's queue) when one arrives."""

    def __init__(self, provider: Provider, folder: Optional[Path] = None,
                 on_new: Callable[[str], None] = lambda app_id: None) -> None:
        self.provider = provider
        self.folder = folder or icons_dir()
        self.on_new = on_new
        self._wanted: dict[str, None] = {}  # app ids to fetch, oldest first
        self._failed: dict[str, float] = {}  # app id -> monotonic time of the last failure
        self._busy = False
        self._lock = threading.Lock()
        self._surfaces: dict[tuple[str, int], Any] = {}
        self.version = 0

    # -- the window thread -------------------------------------------------------------------------
    def path(self, app_id: str) -> Optional[Path]:
        """The icon's file if there is one."""
        name = file_name(app_id) if app_id else None
        if name is None:
            return None
        p = self.folder / name
        return p if p.is_file() else None

    def needs(self, app_id: str, now: Optional[float] = None) -> bool:
        """No icon yet, or one older than a day; not while a failed fetch is recent."""
        if not app_id or file_name(app_id) is None:
            return False
        if time.monotonic() - self._failed.get(app_id, -1e9) < RETRY:
            return False
        p = self.path(app_id)
        if p is None:
            return True
        with contextlib.suppress(OSError):
            return (now if now is not None else time.time()) - p.stat().st_mtime > MAX_AGE
        return True

    def want(self, app_id: str) -> None:
        """Fetch this app's icon if it needs one (now if connected, else at the next ``retry``)."""
        if self.needs(app_id):
            with self._lock:
                self._wanted[app_id] = None
            self.retry()

    def retry(self) -> None:
        """Start fetching what is wanted, if the phone is connected and nothing is under way."""
        with self._lock:
            if self._busy or not self._wanted:
                return
            got = self.provider()
            if got is None:
                return
            self._busy = True
        fut = keep(asyncio.run_coroutine_threadsafe(self._fetch(got[1]), got[0]))  # (dropped, it could be collected mid-fetch)
        fut.add_done_callback(self._done)

    def surface(self, app_id: str, px: int) -> Any:
        """The icon as a pygame surface of ``px`` (None: no icon yet)."""
        key = (app_id, px)
        if key in self._surfaces:
            return self._surfaces[key]
        p = self.path(app_id)
        if p is None:
            return None
        surf = None
        with contextlib.suppress(Exception):
            import pygame

            img = pygame.image.load(str(p))
            img = img.convert_alpha() if pygame.display.get_init() and pygame.display.get_surface() else img
            surf = pygame.transform.smoothscale(img, (px, px)) if img.get_size() != (px, px) else img
        self._surfaces[key] = surf
        return surf

    # -- the mirror's loop ---------------------------------------------------------------------------
    def _done(self, f: concurrent.futures.Future) -> None:
        with self._lock:
            self._busy = False
        e = f.exception()
        if e is not None:
            log.info("app icons: fetching stopped: %s", type(e).__name__)

    async def _fetch(self, rsd: Any) -> None:
        from pymobiledevice3.services.springboard import SpringBoardServicesService

        async with SpringBoardServicesService(rsd) as sb:
            while True:
                with self._lock:
                    if not self._wanted:
                        return
                    app_id = next(iter(self._wanted))
                    del self._wanted[app_id]
                try:
                    png = await asyncio.wait_for(sb.get_icon_pngdata(app_id), OP_TIMEOUT)
                    if not png:
                        raise ValueError("no icon")
                    self._save(app_id, rounded_png(png))
                except Exception as e:  # noqa: BLE001 - the letter tile stays
                    self._failed[app_id] = time.monotonic()
                    log.info("app icons: one couldn't be fetched (%s)", type(e).__name__)  # (no app names in the log)
                    continue
                self._failed.pop(app_id, None)
                for key in [k for k in self._surfaces if k[0] == app_id]:
                    self._surfaces.pop(key, None)
                self.version += 1
                with contextlib.suppress(Exception):
                    self.on_new(app_id)

    def _save(self, app_id: str, data: bytes) -> None:
        name = file_name(app_id)
        if name is None:
            raise ValueError("bad app id")
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.folder / (name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(self.folder / name)
