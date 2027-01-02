"""Search the phone's apps and open one from Windows (v0.3, owner's pick 2026-12-10: a search box over the phone).

Ctrl+Space (or "⋯" > Open an app) opens a field over the phone's picture; typing narrows the list, Enter
or a click opens the app on the phone. The list comes from CoreDevice's app service (``list_apps``,
~0.2 s, names as the phone shows them), icons from SpringBoard (PNG, ~0.1-0.3 s each, memory only), and
the launch is CoreDevice's ``launch_application`` without stopping a running copy: on iOS 27.2.1 it
opens system apps too (Files, Settings: ~0.1 s), so there is one path for every app.

``AppList`` is used from the window thread with the mirror's loop, like ``photos.Library``.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import dataclasses
import logging
import threading
import time
import unicodedata
from typing import Any, Callable, Optional

import pygame

from phonyscreen import logwords, style
from phonyscreen.keep import keep

log = logging.getLogger("phonyscreen.appsearch")

Provider = Callable[[], Optional[tuple[asyncio.AbstractEventLoop, Any]]]
ROWS = 7  # matches shown at once
HINTS = ("Open an app on the iPhone", "Open an app")  # the first one that fits (mini mode is narrow)
RECENT = 5  # apps remembered as opened from here (config "recent_apps")
OP_TIMEOUT = 20.0


@dataclasses.dataclass(frozen=True)
class App:
    bundle: str
    name: str


def fold(s: str) -> str:
    """For matching: no case, no accents, Turkish dotless / dotted i alike ("İşlem" ~ "islem")."""
    s = s.replace("İ", "i").replace("ı", "i").casefold()
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def matches(apps: list[App], query: str, recent: list[str] = ()) -> list[App]:
    """Apps for ``query``, best first: name starts with it, then a word in it does, then it's anywhere
    (also in the bundle id's last part). An empty query lists the recent ones, then all A to Z."""
    q = fold(query.strip())
    by_name = sorted(apps, key=lambda a: fold(a.name))
    if not q:
        rec = [a for b in recent for a in apps if a.bundle == b]
        return rec + [a for a in by_name if a not in rec]
    scored = []
    for a in by_name:
        n = fold(a.name)
        words = n.replace("-", " ").split()
        if n.startswith(q):
            rank = 0
        elif any(w.startswith(q) for w in words):
            rank = 1
        elif q in n:
            rank = 2
        elif q in fold(a.bundle.rsplit(".", 1)[-1]):
            rank = 3
        else:
            continue
        rank -= 0.5 if a.bundle in recent else 0
        scored.append((rank, a))
    scored.sort(key=lambda t: t[0])
    return [a for _, a in scored]


class AppList:
    """The phone's apps and their icons. Window-thread API; phone work on the mirror's loop."""

    def __init__(self, provider: Provider):
        self.provider = provider
        self.apps: list[App] = []
        self.state = "idle"  # idle, loading, ready, failed
        self.loaded_at = 0.0
        self.icons: dict[str, bytes] = {}  # bundle -> PNG
        self.version = 0
        self._icon_wanted: list[str] = []
        self._icon_busy = False
        self._lock = threading.Lock()
        self._fut: Optional[concurrent.futures.Future] = None

    def run(self, coro: Any) -> concurrent.futures.Future:
        got = self.provider()
        if got is None:
            coro.close()
            f: concurrent.futures.Future = concurrent.futures.Future()
            f.set_exception(ConnectionError("not connected"))
            return f
        return keep(asyncio.run_coroutine_threadsafe(coro, got[0]))

    def _rsd(self) -> Any:
        got = self.provider()
        if got is None:
            raise ConnectionError("not connected")
        return got[1]

    async def _load(self) -> None:
        from pymobiledevice3.remote.core_device.app_service import AppServiceService

        t0 = time.perf_counter()
        async with AppServiceService(self._rsd()) as svc:
            got = await asyncio.wait_for(svc.list_apps(include_app_clips=False, include_hidden_apps=False,
                                                       include_internal_apps=False), OP_TIMEOUT)
        apps = []
        for a in got:
            if a.get("isHidden") or a.get("isInternal") or a.get("isAppClip"):
                continue
            bundle, name = a.get("bundleIdentifier"), a.get("name")
            if bundle and name:
                apps.append(App(str(bundle), str(name)))
        apps.sort(key=lambda a: fold(a.name))
        self.apps, self.state, self.loaded_at = apps, "ready", time.monotonic()
        self.version += 1
        log.info("apps: %d in %.2f s", len(apps), time.perf_counter() - t0)

    def refresh(self) -> None:
        """(Re)load the list unless a load is under way (new apps show the next time the box opens)."""
        if self._fut is not None and not self._fut.done():
            return
        if not self.apps:
            self.state = "loading"
        fut = self.run(self._load())

        def done(f: concurrent.futures.Future) -> None:
            e = f.exception()
            if e is not None:
                log.warning("apps: listing failed: %s", e or type(e).__name__)
                self.state = "failed" if not self.apps else "ready"
                self.version += 1

        fut.add_done_callback(done)
        self._fut = fut

    def want_icons(self, bundles: list[str]) -> None:
        with self._lock:
            self._icon_wanted = [b for b in bundles if b not in self.icons]
            if not self._icon_wanted or self._icon_busy:
                return
            self._icon_busy = True
        fut = self.run(self._fetch_icons())
        fut.add_done_callback(lambda f: setattr(self, "_icon_busy", False))

    async def _fetch_icons(self) -> None:
        from pymobiledevice3.services.springboard import SpringBoardServicesService

        try:
            async with SpringBoardServicesService(self._rsd()) as sb:
                while True:
                    with self._lock:
                        todo = [b for b in self._icon_wanted if b not in self.icons]
                        if not todo:
                            return
                        bundle = todo[0]
                    try:
                        png = await asyncio.wait_for(sb.get_icon_pngdata(bundle), OP_TIMEOUT)
                    except Exception as e:  # noqa: BLE001 - no icon: a letter tile instead
                        log.debug("apps: no icon for one: %s", logwords.error(e))
                        png = b""
                    with self._lock:
                        self.icons[bundle] = png
                        self.version += 1
        finally:
            self._icon_busy = False

    def launch(self, app: App) -> concurrent.futures.Future:
        """Open ``app`` on the phone (a running copy is brought forward, not restarted)."""
        return open_on_phone(self.provider, app.bundle)


def open_on_phone(provider: Provider, bundle: str) -> concurrent.futures.Future:
    """Open the app ``bundle`` on the phone over the mirror's connection (CoreDevice's launcher; a running
    copy is brought forward, not restarted). Also used by a click on a notification (notify.py). The log says that one was
    opened, how long it took and why it failed, never which (0.9.1: it goes into reports for public issues)."""
    from pymobiledevice3.remote.core_device.app_service import AppServiceService

    got = provider()
    if got is None:
        f: concurrent.futures.Future = concurrent.futures.Future()
        f.set_exception(ConnectionError("not connected"))
        return f
    loop, rsd = got

    async def go() -> None:
        t0 = time.perf_counter()
        try:
            async with AppServiceService(rsd) as svc:
                await asyncio.wait_for(svc.launch_application(bundle, kill_existing=False), OP_TIMEOUT)
        except Exception as e:
            log.warning("apps: one couldn't be opened after %.2f s: %s", time.perf_counter() - t0, logwords.error(e))
            raise
        log.info("apps: opened one in %.2f s", time.perf_counter() - t0)

    return keep(asyncio.run_coroutine_threadsafe(go(), loop))  # callers only add a callback


@dataclasses.dataclass
class AppSearch:
    """The search box's state and drawing; the viewer feeds it keys, text and clicks."""

    query: str = ""
    selected: int = 0
    top: int = 0  # first row shown
    hover: Optional[int] = None
    _rows: dict = dataclasses.field(default_factory=dict)  # row index -> window Rect
    _shown: list = dataclasses.field(default_factory=list)
    _icon_cache: dict = dataclasses.field(default_factory=dict)

    def results(self, apps: list[App], recent: list[str]) -> list[App]:
        self._shown = matches(apps, self.query, recent)
        self.selected = max(0, min(self.selected, len(self._shown) - 1))
        if self.selected < self.top:
            self.top = self.selected
        elif self.selected >= self.top + ROWS:
            self.top = self.selected - ROWS + 1
        self.top = max(0, min(self.top, max(0, len(self._shown) - ROWS)))
        return self._shown

    def visible(self) -> list[App]:
        return self._shown[self.top:self.top + ROWS]

    def type(self, text: str) -> None:
        self.query += text
        self.selected = self.top = 0

    def key(self, key: int, ctrl: bool = False) -> Optional[tuple]:
        """A key while the box is open: ("launch", app), ("close",) or None."""
        if key == pygame.K_ESCAPE:
            if self.query:
                self.query, self.selected, self.top = "", 0, 0
                return None
            return ("close",)
        if key == pygame.K_BACKSPACE:
            if ctrl:
                self.query = self.query.rstrip().rsplit(" ", 1)[0] if " " in self.query.strip() else ""
            else:
                self.query = self.query[:-1]
            self.selected = self.top = 0
        elif key == pygame.K_DOWN:
            self.selected = min(self.selected + 1, max(0, len(self._shown) - 1))
        elif key == pygame.K_UP:
            self.selected = max(0, self.selected - 1)
        elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            if self._shown:
                return ("launch", self._shown[self.selected])
        return None

    def click(self, pos: tuple[int, int]) -> Optional[tuple]:
        for i, r in self._rows.items():
            if r.collidepoint(pos) and i < len(self._shown):
                return ("launch", self._shown[i])
        return None

    def motion(self, pos: tuple[int, int]) -> bool:
        h = next((i for i, r in self._rows.items() if r.collidepoint(pos)), None)
        changed = h != self.hover
        self.hover = h
        return changed

    def wheel(self, dy: float) -> None:
        step = -1 if dy > 0 else 1
        self.top = max(0, min(self.top + step, max(0, len(self._shown) - ROWS)))

    def _icon(self, app: App, icons: dict[str, bytes], px: int) -> Optional[pygame.Surface]:
        key = (app.bundle, px)
        if key in self._icon_cache:
            return self._icon_cache[key]
        png = icons.get(app.bundle)
        if png is None:
            return None
        surf = None
        if png:
            with contextlib.suppress(Exception):
                import io
                img = pygame.image.load(io.BytesIO(png)).convert_alpha()
                img = pygame.transform.smoothscale(img, (px, px))
                mask = style.round_rect(px, px, px * 0.225, (255, 255, 255))  # the phone's rounded square
                surf = img.copy()
                surf.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
        self._icon_cache[key] = surf
        return surf

    def draw(self, surf: pygame.Surface, screen: pygame.Rect, ui: float, lst: Optional[AppList],
             recent: list[str], status: str = "") -> list[str]:
        """Over the phone's picture (``screen``): the field and the matches. Returns bundles whose icons
        are wanted."""
        def p(v: float) -> int:
            return max(1, round(v * ui))

        dim = pygame.Surface(screen.size, pygame.SRCALPHA)
        dim.fill((0, 0, 0, 150))
        surf.blit(dim, screen.topleft)
        apps = lst.apps if lst is not None else []
        results = self.results(apps, recent)
        w = screen.w - p(24)
        x = screen.x + p(12)
        y = screen.y + max(p(48), int(screen.h * 0.07))
        fs = max(13, round(15 * ui))
        row_h = p(44)
        field_h = p(44)
        shown = self.visible()
        n_rows = len(shown) if shown else 1
        box_h = field_h + p(1) + n_rows * row_h + p(8)
        panel = pygame.Rect(x, y, w, box_h)
        surf.blit(style.round_rect(panel.w, panel.h, p(14), (30, 30, 33, 245)), panel.topleft)
        surf.blit(style.round_rect(panel.w, panel.h, p(14), (70, 70, 76), 1), panel.topleft)
        style.blit_center(surf, style.icon("search", p(18), style.ON_DARK_MUTED), (x + p(22), y + field_h // 2))
        tx = x + p(40)
        if self.query:
            img = style.text(self.query, fs, style.ON_DARK)
            room = w - p(52)
            if img.get_width() > room:
                img = img.subsurface(pygame.Rect(img.get_width() - room, 0, room, img.get_height()))
            surf.blit(img, (tx, y + field_h // 2 - img.get_height() // 2))
            cx = tx + img.get_width() + p(1)
        else:
            words = next((t for t in HINTS if style.measure(t, fs) <= w - p(52)), HINTS[-1])
            hint = style.text(style.ellipsize(words, fs, w - p(52)), fs, style.ON_DARK_MUTED)
            surf.blit(hint, (tx, y + field_h // 2 - hint.get_height() // 2))
            cx = tx
        if int(time.monotonic() * 2) % 2 == 0:  # the caret
            pygame.draw.line(surf, style.ACCENT, (cx, y + p(12)), (cx, y + field_h - p(12)), max(1, p(2)))
        pygame.draw.line(surf, (60, 60, 66), (x + p(10), y + field_h), (x + w - p(10), y + field_h))
        self._rows = {}
        ry = y + field_h + p(5)
        wanted = []
        if not shown:
            state = lst.state if lst is not None else "idle"
            msg = status or ("Loading the iPhone's apps…" if state in ("idle", "loading") else
                             "Couldn't read the iPhone's apps" if state == "failed" else "No app matches")
            ms = max(12, round(13 * ui))
            lines = [style.text(t, ms, style.ON_DARK_MUTED) for t in style.wrap(msg, ms, w - p(52))[:2]]  # (the row holds two)
            ly = ry + (row_h - sum(i.get_height() for i in lines)) // 2
            for img in lines:
                surf.blit(img, (tx, ly))
                ly += img.get_height()
            return wanted
        isz = p(30)
        for k, app in enumerate(shown):
            i = self.top + k
            r = pygame.Rect(x + p(6), ry, w - p(12), row_h - p(2))
            if i == self.selected:
                surf.blit(style.round_rect(r.w, r.h, p(10), style.ACCENT), r.topleft)
            elif i == self.hover:
                surf.blit(style.round_rect(r.w, r.h, p(10), (255, 255, 255, 30)), r.topleft)
            icon = self._icon(app, lst.icons if lst else {}, isz)
            ix, iy = r.x + p(8), r.centery - isz // 2
            if icon is not None:
                surf.blit(icon, (ix, iy))
            else:
                surf.blit(style.round_rect(isz, isz, isz * 0.225, (70, 70, 76)), (ix, iy))
                letter = style.text(app.name[:1].upper(), max(11, round(13 * ui)), style.ON_DARK, "semibold")
                style.blit_center(surf, letter, (ix + isz // 2, iy + isz // 2))
                if app.bundle not in (lst.icons if lst else {}):
                    wanted.append(app.bundle)
            name = style.text(app.name, max(12, round(14 * ui)), style.ON_DARK)
            room = r.right - (ix + isz + p(12)) - p(52)
            if name.get_width() > room > 0:
                name = name.subsurface(pygame.Rect(0, 0, room, name.get_height()))
            surf.blit(name, (ix + isz + p(12), r.centery - name.get_height() // 2))
            if i == self.selected:
                enter = style.text("Open", max(11, round(12 * ui)), style.ON_ACCENT, "semibold")
                surf.blit(enter, (r.right - p(12) - enter.get_width(), r.centery - enter.get_height() // 2))
            self._rows[i] = r
            ry += row_h
        if len(results) > ROWS:  # a hint that there's more below / above
            more = style.text(f"{len(results)} apps", max(11, round(11.5 * ui)), style.ON_DARK_MUTED)
            surf.blit(more, (panel.right - p(12) - more.get_width(), panel.bottom + p(6)))
        return wanted
