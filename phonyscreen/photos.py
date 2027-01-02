"""The iPhone's photos and videos (v0.3): the camera roll as files, read over PhonyScreen's own connection.

The phone's media folder (AFC, ``com.apple.afc.shim.remote`` over the RSD tunnel) holds the camera roll
under ``/DCIM/1xxAPPLE``: the originals, as the Photos app keeps them on the phone. What lands there:

- ``IMG_1234.HEIC`` / ``.JPG`` a photo, ``.PNG`` mostly screenshots, ``.MOV`` / ``.MP4`` a video;
- a Live Photo is a picture plus a short ``.MOV`` with the same name: shown once, as the picture;
- an edited picture keeps its original and adds ``IMG_E1234.*`` (shown instead of the original), with
  ``.AAE`` side files (the edit's recipe; never shown);
- photos kept only in iCloud ("Optimize iPhone Storage") aren't here at all;
- photos in the Hidden album and in Recently Deleted are here like any other: only the Photos library's database
  says so. ``photosdb`` reads those flags from it, and the panel leaves them out (owner 2026-12-10). Nothing is
  shown until the flags are known; if they can't be read, ``flags_ok`` is False and the panel says hidden photos
  may show. The library's write-ahead log counts as read only when all of it came (0.9.2: a photo hidden a minute ago is
  only in there). Without it, what the main file or an earlier scan marks stays hidden, and every other file shows.

``Library`` is used from the window thread: it runs its phone work on the mirror's event loop (the
mirror can be replaced on a reconnect: ``provider`` returns the current (loop, rsd) or None) and
hands results back through plain attributes the window polls, never callbacks into pygame.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import dataclasses
import io
import datetime as _dt
import logging
import os
import re
import threading
import time
from typing import Any, Callable, Iterable, Optional

from phonyscreen import logwords
from phonyscreen.keep import keep

log = logging.getLogger("phonyscreen.photos")

DCIM = "/DCIM"
DB_PATH = "/PhotoData/Photos.sqlite"  # the Photos library's database (hidden / recently deleted flags)
WAL_MAX = 256 << 20  # its write-ahead log is read whole (7.5 MB on the owner's phone); a longer one counts as not read
WAL_PART = 4 << 20  # read in parts of this size, so a slow connection isn't taken for a dead one
PICTURE_EXT = {"heic", "heif", "jpg", "jpeg", "png", "gif", "tif", "tiff", "dng", "webp"}
VIDEO_EXT = {"mov", "mp4", "m4v", "hevc"}
SIDE_EXT = {"aae", "xmp", "plist"}
STAT_PARALLEL = 64  # AFC answers requests out of order: many in flight at once
READ_CHUNK = 1 << 20  # what Explorer gets per phone read
OP_TIMEOUT = 20.0

Provider = Callable[[], Optional[tuple[asyncio.AbstractEventLoop, Any]]]


@dataclasses.dataclass
class Item:
    """One photo or video as the Photos app shows it (a Live Photo's movie and an edit's original fold in)."""

    name: str  # the file shown and copied, e.g. IMG_E1234.HEIC
    path: str  # its full path on the phone
    size: int
    taken: float  # unix time: the file's birth time on the phone (when the photo was taken or saved)
    kind: str  # "photo", "video", "screenshot"
    live: Optional[str] = None  # a Live Photo's movie (path), copied only when asked for
    original: Optional[str] = None  # an edited picture's original (path)

    @property
    def ext(self) -> str:
        return self.name.rsplit(".", 1)[-1].lower() if "." in self.name else ""

    @property
    def month(self) -> str:
        d = _dt.datetime.fromtimestamp(self.taken)
        return f"{d:%B} {d.year}"


_EDIT = re.compile(r"^(?P<pre>[A-Z]+_)E(?P<num>\d+)$", re.I)


def build_items(files: list[tuple[str, int, float]]) -> list[Item]:
    """(path, size, birth time) of every file in the camera roll -> what Photos shows, newest first.

    Pure, so the grouping rules are unit-tested without a phone."""
    by_stem: dict[str, dict[str, tuple[str, int, float]]] = {}
    for path, size, taken in files:
        name = path.rsplit("/", 1)[-1]
        if name.startswith("."):
            continue
        stem, _, ext = name.rpartition(".")
        if not stem:
            continue
        folder = path.rsplit("/", 1)[0]
        by_stem.setdefault(f"{folder}/{stem.upper()}", {})[ext.lower()] = (path, size, taken)
    items: list[Item] = []
    edited_originals: set[str] = set()
    for key, exts in by_stem.items():
        folder, stem = key.rsplit("/", 1)
        m = _EDIT.match(stem)
        if m and any(e in PICTURE_EXT | VIDEO_EXT for e in exts):
            edited_originals.add(f"{folder}/{m['pre'].upper()}{m['num']}")
    for key, exts in by_stem.items():
        pics = [e for e in exts if e in PICTURE_EXT]
        vids = [e for e in exts if e in VIDEO_EXT]
        folder, stem = key.rsplit("/", 1)
        if key in edited_originals:
            continue  # the edited version stands for it
        m = _EDIT.match(stem)
        original_key = f"{folder}/{m['pre'].upper()}{m['num']}" if m else None
        original = None
        if original_key and original_key in by_stem:
            oexts = by_stem[original_key]
            pick = next((e for e in ("heic", "jpg", "jpeg", "png", "mov", "mp4") if e in oexts), None)
            original = oexts[pick][0] if pick else None
        if pics:
            ext = min(pics, key=lambda e: ("heic", "heif", "jpg", "jpeg", "png").index(e)
                      if e in ("heic", "heif", "jpg", "jpeg", "png") else 9)
            path, size, taken = exts[ext]
            live = None
            if vids:
                live = exts[vids[0]][0]
            elif original_key and original_key in by_stem:  # an edited Live Photo keeps its movie on the original
                ov = [e for e in by_stem[original_key] if e in VIDEO_EXT]
                live = by_stem[original_key][ov[0]][0] if ov else None
            kind = "screenshot" if ext == "png" else "photo"
            items.append(Item(path.rsplit("/", 1)[-1], path, size, taken, kind, live, original))
        for ext in vids if not pics else ():
            path, size, taken = exts[ext]
            items.append(Item(path.rsplit("/", 1)[-1], path, size, taken, "video", None, original))
    items.sort(key=lambda it: (it.taken, it.name), reverse=True)
    return items


def is_flagged(path: str, flagged: set[str]) -> bool:
    """``path``'s stem is in ``flagged`` (stems of hidden / deleted items, or of all assets): its own stem (a Live
    Photo's movie shares its picture's), or for an edited copy (IMG_E1234) its original's."""
    if not flagged:
        return False
    folder, _, name = path.rpartition("/")
    stem = name.rsplit(".", 1)[0].upper()
    if f"{folder}/{stem}" in flagged:
        return True
    m = _EDIT.match(stem)
    return bool(m) and f"{folder}/{m['pre'].upper()}{m['num']}" in flagged


def size_text(n: int) -> str:
    for unit, div in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= div:
            v = n / div
            return f"{v:.1f} {unit}" if v < 100 else f"{v:.0f} {unit}"
    return f"{n} bytes"


def months(items: list[Item]) -> list[tuple[str, list[Item]]]:
    """Items (newest first) grouped by month, in order."""
    out: list[tuple[str, list[Item]]] = []
    for it in items:
        m = it.month
        if not out or out[-1][0] != m:
            out.append((m, []))
        out[-1][1].append(it)
    return out


class PhoneGone(Exception):
    """No connection to the phone right now."""


class Library:
    """The camera roll of the connected phone. Window-thread API; phone work on the mirror's loop."""

    def __init__(self, provider: Provider):
        self.provider = provider
        self.items: list[Item] = []
        self.state = "idle"  # idle, scanning, ready, failed
        self.error = ""
        self.scanned_at = 0.0
        self.version = 0  # bumps whenever items change (the panel rebuilds its layout)
        self._afc: Any = None
        self._afc_rsd: Any = None
        self._afc_lock: Optional[asyncio.Lock] = None
        self._scan: Optional[concurrent.futures.Future] = None
        self._known: dict[str, tuple[str, int, float]] = {}  # path -> (path, size, taken), from earlier scans
        self.flagged: set[str] = set()  # stems (photosdb.stem_key) of hidden and recently deleted items
        self.assets: Optional[set[str]] = None  # stems of every library asset (None: not known, show every file)
        self.flags_ok = True  # the library was read completely, its log included
        self._db_cache: dict[int, bytes] = {}  # Photos.sqlite pages, while the main file is unchanged
        self._db_key: Any = None
        # test hook: only items taken after this unix time (phone tests show only the photos the test took)
        self.since = float(os.environ.get("PHONYSCREEN_PHOTOS_SINCE") or 0)

    # ---- on the loop
    async def afc(self) -> Any:
        """One AFC connection, re-made when the mirror's connection changed or the old one broke."""
        from pymobiledevice3.services.afc import AfcService

        got = self.provider()
        if got is None:
            raise PhoneGone("not connected")
        rsd = got[1]
        if self._afc_lock is None:
            self._afc_lock = asyncio.Lock()
        async with self._afc_lock:
            if self._afc is not None and (self._afc_rsd is not rsd or self._afc._afc_terminated.is_set()):
                old, self._afc = self._afc, None
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(old.aclose(), 2.0)
            if self._afc is None:
                svc = AfcService(rsd)
                await asyncio.wait_for(svc.__aenter__(), OP_TIMEOUT)
                self._afc, self._afc_rsd = svc, rsd
            return self._afc

    async def _drop_afc(self) -> None:
        old, self._afc = self._afc, None
        if old is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(old.aclose(), 2.0)

    async def _stat(self, afc: Any, p: str) -> Optional[tuple[str, int, float]]:
        try:
            st = await asyncio.wait_for(afc.stat(p), OP_TIMEOUT)
        except Exception as e:  # noqa: BLE001 - one odd file doesn't stop the list
            log.debug("photos: stat %s failed: %s", p, e)
            return None
        if st.get("st_ifmt") != "S_IFREG":
            return None
        born = st.get("st_birthtime") or st.get("st_mtime")
        return p, int(st["st_size"]), born.timestamp() if born else 0.0

    async def _read_log(self) -> tuple[bytes, bool]:
        """(the library's write-ahead log, is that all of it). No log, or an empty one, is normal: everything is in the main
        file then. One more try when it fails, comes short, or iOS started it over from the top while it was read."""
        from pymobiledevice3.exceptions import AfcFileNotFoundError

        path, best, why = DB_PATH + "-wal", b"", ""
        for _ in range(2):
            got = bytearray()
            try:
                afc = await self.afc()
                size = int((await asyncio.wait_for(afc.stat(path), OP_TIMEOUT))["st_size"])
                if size == 0:
                    return b"", True
                if size > WAL_MAX:
                    why = "too long"
                    break
                h = await asyncio.wait_for(afc.fopen(path, "r"), OP_TIMEOUT)
                try:
                    while len(got) < size:  # (what iOS adds meanwhile isn't needed)
                        part = await asyncio.wait_for(afc.pread(h, min(WAL_PART, size - len(got)), len(got)), OP_TIMEOUT)
                        if not part:
                            break
                        got += part
                    again = await asyncio.wait_for(afc.pread(h, 32, 0), OP_TIMEOUT)
                finally:
                    with contextlib.suppress(Exception):
                        await afc.fclose(h)
                if len(got) == size and again == got[:32]:
                    return bytes(got), True
                why = "it came short" if len(got) != size else "it was started over meanwhile"
            except (AfcFileNotFoundError, FileNotFoundError):
                return b"", True
            except Exception as e:  # noqa: BLE001 - tried again, then the panel says hidden photos may show
                why = type(e).__name__
            best = max(best, bytes(got), key=len)
        log.warning("photos: the library's log couldn't be read whole (%s): photos hidden just now may show", why)
        return best, False

    async def _read_flags(self) -> tuple[set[str], set[str], bool]:
        """(stems of the camera-roll files the Photos app hides or has in Recently Deleted, stems of every asset, was all
        of it read). ~3 s over Wi-Fi the first time, then the log and changed pages only."""
        from phonyscreen import photosdb

        t0 = time.perf_counter()
        # the log first: what iOS moves from it into the main file meanwhile is in both then, never in neither
        wal, whole = await self._read_log()
        afc = await self.afc()
        st = await asyncio.wait_for(afc.stat(DB_PATH), OP_TIMEOUT)
        key = (st.get("st_size"), str(st.get("st_mtime")))
        if key != self._db_key:
            self._db_cache, self._db_key = {}, key
        h = await asyncio.wait_for(afc.fopen(DB_PATH, "r"), OP_TIMEOUT)
        loop = asyncio.get_running_loop()
        sem = asyncio.Semaphore(STAT_PARALLEL)

        async def one(o: int, n: int) -> bytes:
            async with sem:
                return await asyncio.wait_for(afc.pread(h, n, o), OP_TIMEOUT)

        async def many(ranges: list[tuple[int, int]]) -> list[bytes]:
            return list(await asyncio.gather(*(one(o, n) for o, n in ranges)))

        def read_many(ranges: list[tuple[int, int]]) -> list[bytes]:
            return asyncio.run_coroutine_threadsafe(many(ranges), loop).result(OP_TIMEOUT * 6)

        try:
            hidden, trashed, assets, db = await asyncio.to_thread(photosdb.read_library, read_many, wal, self._db_cache)
            if wal and not whole:  # a part can also say "shown again": hidden in the main file alone stays hidden too
                h2, t2, a2, db = await asyncio.to_thread(photosdb.read_library, read_many, b"", self._db_cache)
                hidden, trashed, assets = hidden | h2, trashed | t2, assets | a2
        finally:
            with contextlib.suppress(Exception):
                await afc.fclose(h)
        # (never how many: the log goes into reports. Hidden and deleted ones are told by the difference to the list too)
        log.info("photos: %s in %.1f s", photosdb.summary(db), time.perf_counter() - t0)
        return photosdb.flagged_stems(hidden, trashed), {photosdb.stem_key(a) for a in assets}, whole

    async def _flags_or_none(self) -> Optional[tuple[set[str], set[str], bool]]:
        try:
            return await self._read_flags()
        except Exception as e:  # noqa: BLE001 - the panel says hidden photos may show
            log.warning("photos: couldn't read which photos are hidden: %s", e or type(e).__name__)
            return None

    def _visible(self, files: Iterable[tuple[str, int, float]]) -> list[tuple[str, int, float]]:
        """Files the Photos app shows: not hidden or recently deleted, and part of the library at all. That last part only
        when the library was read completely: a photo taken a moment ago is missing in the rest."""
        return [f for f in files if not is_flagged(f[0], self.flagged)
                and (self.assets is None or not self.flags_ok or is_flagged(f[0], self.assets))]

    async def _scan_now(self) -> None:
        """List the camera roll folder by folder, newest folder first, showing each as it comes; files
        seen in an earlier scan aren't asked about again (the owner's 3,422 items took 12 s the first time)."""
        t0 = time.perf_counter()
        flags = asyncio.ensure_future(self._flags_or_none())  # while the folders are listed; nothing shows before it
        try:
            afc = await self.afc()
            folders = sorted((f for f in await afc.listdir(DCIM) if not f.startswith(".")), reverse=True)
            sem = asyncio.Semaphore(STAT_PARALLEL)
            known: dict[str, tuple[str, int, float]] = {}
            seen: set[str] = set()
            asked = 0

            async def one(p: str) -> Optional[tuple[str, int, float]]:
                async with sem:
                    return await self._stat(afc, p)

            for k, f in enumerate(folders):
                try:
                    names = await asyncio.wait_for(afc.listdir(f"{DCIM}/{f}"), OP_TIMEOUT)
                except Exception as e:  # noqa: BLE001
                    log.debug("photos: listing %s failed: %s", f, e)
                    continue
                paths = [f"{DCIM}/{f}/{n}" for n in names
                         if (n.rsplit(".", 1)[-1].lower() if "." in n else "") in PICTURE_EXT | VIDEO_EXT]
                seen.update(paths)
                new = [p for p in paths if p not in self._known]
                asked += len(new)
                for g in await asyncio.gather(*(one(p) for p in new)):
                    if g is not None:
                        self._known[g[0]] = g
                known.update((p, self._known[p]) for p in paths if p in self._known and self._known[p][2] >= self.since)
                if flags.done() and new and (k < 2 or k % 3 == 2 or k == len(folders) - 1):  # the newest show first
                    self._take_flags(flags.result())
                    self.items = build_items(self._visible(known.values()))
                    self.version += 1
            self._take_flags(await flags)
        except BaseException:
            flags.cancel()
            await self._drop_afc()
            raise
        for p in [p for p in self._known if p not in seen]:  # deleted on the phone
            del self._known[p]
        items = build_items(self._visible(known.values()))
        if [i.path for i in items] != [i.path for i in self.items]:
            self.items = items
            self.version += 1
        self.state, self.error, self.scanned_at = "ready", "", time.monotonic()
        log.info("photos: %d items from %d files in %.1f s (%d asked about)", len(items), len(known),
                 time.perf_counter() - t0, asked)

    def _take_flags(self, got: Optional[tuple[set[str], set[str], bool]]) -> None:
        ok = got is not None and got[2]
        if ok != self.flags_ok:
            self.version += 1  # (the panel's warning comes or goes)
        self.flags_ok = ok
        if got is not None:  # (None: what an earlier scan knew stays)
            # when in doubt, hide more: not read completely, what an earlier scan marked stays hidden as well
            self.flagged, self.assets = (got[0] if ok else got[0] | self.flagged), got[1]

    # ---- from the window thread
    def run(self, coro: Any) -> concurrent.futures.Future:
        """Run ``coro`` on the mirror's loop; a done future with PhoneGone if there's no connection."""
        got = self.provider()
        if got is None:
            coro.close()
            f: concurrent.futures.Future = concurrent.futures.Future()
            f.set_exception(PhoneGone("not connected"))
            return f
        return keep(asyncio.run_coroutine_threadsafe(coro, got[0]))

    def refresh(self) -> None:
        """(Re)list the camera roll, unless a scan is under way."""
        if self._scan is not None and not self._scan.done():
            return
        self.state = "scanning" if not self.items else self.state
        fut = self.run(self._scan_now())

        def done(f: concurrent.futures.Future) -> None:
            e = f.exception()
            if e is not None:
                log.warning("photos: listing failed: %s", e or type(e).__name__)
                self.state, self.error = ("failed" if not self.items else "ready"), str(e) or type(e).__name__
                self.version += 1

        fut.add_done_callback(done)
        self._scan = fut

    def close(self) -> None:
        got = self.provider()
        if got is not None and self._afc is not None:
            with contextlib.suppress(Exception):
                keep(asyncio.run_coroutine_threadsafe(self._drop_afc(), got[0]))

    # ---- reading files (any thread but the loop's)
    async def read_range(self, path: str, offset: int, size: int) -> bytes:
        """``size`` bytes at ``offset`` (fewer at the end); one open / read / close."""
        afc = await self.afc()
        h = await asyncio.wait_for(afc.fopen(path, "r"), OP_TIMEOUT)
        try:
            return await asyncio.wait_for(afc.pread(h, size, offset), OP_TIMEOUT + size / 2e6)
        finally:
            with contextlib.suppress(Exception):
                await afc.fclose(h)

    def reader(self, path: str, size: Optional[int] = None) -> "PhoneFile":
        return PhoneFile(self, path, size)


class PhoneFile:
    """A phone file read in order from another thread (the drag thread, a save): ``read(n)`` blocks.

    The file stays open on the phone between reads; the next chunk is asked for while the last one is
    handed over, so a copy runs at the connection's speed."""

    def __init__(self, lib: Library, path: str, size: Optional[int]):
        self.lib, self.path, self._size = lib, path, size
        self.handle: Optional[int] = None
        self.pos = 0
        self.buf = b""
        self.ahead: Optional[concurrent.futures.Future] = None
        self.lock = threading.Lock()

    async def _open(self) -> int:
        afc = await self.lib.afc()
        if self._size is None:
            st = await asyncio.wait_for(afc.stat(self.path), OP_TIMEOUT)
            self._size = int(st["st_size"])
        return await asyncio.wait_for(afc.fopen(self.path, "r"), OP_TIMEOUT)

    async def _chunk(self, handle: int, offset: int) -> bytes:
        afc = await self.lib.afc()
        return await asyncio.wait_for(afc.pread(handle, READ_CHUNK, offset), OP_TIMEOUT + READ_CHUNK / 2e6)

    def _wait(self, fut: concurrent.futures.Future) -> Any:
        try:
            return fut.result(OP_TIMEOUT * 2)
        except concurrent.futures.TimeoutError as e:
            fut.cancel()
            raise TimeoutError(f"the iPhone didn't send {self.path}") from e

    def size(self) -> Optional[int]:
        with self.lock:
            if self._size is None:
                self.handle = self._wait(self.lib.run(self._open()))
            return self._size

    def read(self, n: int) -> bytes:
        with self.lock:
            if self.handle is None:
                self.handle = self._wait(self.lib.run(self._open()))
            while len(self.buf) < n and (self._size is None or self.pos < self._size or self.ahead is not None):
                fut = self.ahead or self.lib.run(self._chunk(self.handle, self.pos))
                self.ahead = None
                data = self._wait(fut)
                self.pos += len(data)
                self.buf += data
                if not data:
                    break
                if self._size is None or self.pos < self._size:
                    self.ahead = self.lib.run(self._chunk(self.handle, self.pos))
            out, self.buf = self.buf[:n], self.buf[n:]
            return out

    def close(self) -> None:
        with self.lock:
            if self.ahead is not None:
                self.ahead.cancel()
                self.ahead = None
            h, self.handle = self.handle, None
        if h is not None:
            async def shut() -> None:
                afc = await self.lib.afc()
                await afc.fclose(h)
            with contextlib.suppress(Exception):
                self.lib.run(shut())


# ------------------------------------------------------------------------------------------ thumbnails
THUMB_PX = 256  # longest side kept per thumbnail (tiles are ~100 px at 100 %, ~150 at 150 %)
THUMB_WORKERS = 4  # each waits on the phone most of the time
HEAD_READ = 256 * 1024


class RandomFile:
    """A phone file as a seekable, read-only file object (for PyAV and Pillow), from a worker thread.

    The file stays open on the phone until ``close``: each read is one request (an open / read / close
    per read made a video's thumbnail take 3.4 s)."""

    def __init__(self, lib: Library, path: str, size: int):
        self.lib, self.path, self.size_, self.pos = lib, path, size, 0
        self.cache: dict[int, bytes] = {}  # block index -> bytes
        self.block = 64 * 1024
        self.handle: Optional[int] = None
        self.requests = 0

    def _h(self) -> int:
        if self.handle is None:
            async def op() -> int:
                afc = await self.lib.afc()
                return await asyncio.wait_for(afc.fopen(self.path, "r"), OP_TIMEOUT)
            self.handle = self.lib.run(op()).result(OP_TIMEOUT * 2)
        return self.handle

    def _pread(self, offset: int, n: int) -> bytes:
        h = self._h()

        async def op() -> bytes:
            afc = await self.lib.afc()
            return await asyncio.wait_for(afc.pread(h, n, offset), OP_TIMEOUT + n / 2e6)
        self.requests += 1
        return self.lib.run(op()).result(OP_TIMEOUT * 2 + n / 1e6)

    def close(self) -> None:
        h, self.handle = self.handle, None
        self.cache.clear()
        if h is not None:
            async def op() -> None:
                afc = await self.lib.afc()
                await afc.fclose(h)
            with contextlib.suppress(Exception):
                self.lib.run(op())

    def read_at(self, offset: int, n: int) -> bytes:
        n = max(0, min(n, self.size_ - offset))
        if n == 0:
            return b""
        if n > 2 * self.block:  # big reads in one go, not through the cache
            return self._pread(offset, n)
        first, last = offset // self.block, (offset + n - 1) // self.block
        missing = [i for i in range(first, last + 1) if i not in self.cache]
        if missing:
            a, b = missing[0], missing[-1]
            data = self._pread(a * self.block, (b - a + 1) * self.block)
            if len(self.cache) > 256:
                self.cache.clear()
            for i in range(a, b + 1):
                self.cache[i] = data[(i - a) * self.block:(i - a + 1) * self.block]
        data = b"".join(self.cache.get(i, b"") for i in range(first, last + 1))
        s = offset - first * self.block
        return data[s:s + n]

    # file object
    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.size_ - self.pos
        data = self.read_at(self.pos, n)
        self.pos += len(data)
        return data

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = {0: offset, 1: self.pos + offset, 2: self.size_ + offset}[whence]
        return self.pos

    def tell(self) -> int:
        return self.pos

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True


@dataclasses.dataclass
class Thumb:
    w: int
    h: int
    rgb: bytes  # w * h * 3, upright
    duration: Optional[float] = None  # videos


def _shrink(img: Any) -> Any:
    from PIL import Image

    img.thumbnail((THUMB_PX, THUMB_PX), Image.BILINEAR)
    return img.convert("RGB")


def make_thumb(lib: Library, item: Item) -> Thumb:
    """Decode a small picture of ``item`` from the phone (worker thread)."""
    f = RandomFile(lib, item.path, item.size)
    try:
        return _make_thumb(f, item)
    finally:
        f.close()


def _make_thumb(f: RandomFile, item: Item) -> Thumb:
    from PIL import Image, ImageOps

    from phonyscreen import heif

    duration = None
    if item.kind == "video":
        import av

        with av.open(f, "r") as c:
            vs = c.streams.video[0]
            vs.thread_type = "AUTO"
            if c.duration:
                duration = c.duration / 1_000_000
            frame = next(c.decode(vs))
            img = frame.to_image()
            rot = 0
            with contextlib.suppress(Exception):
                rot = int(round(frame.rotation or 0))
            if rot:
                img = img.rotate(rot, expand=True)  # display matrix: degrees anticlockwise
    elif item.ext in ("heic", "heif"):
        img = Image.fromarray(heif.Heif.parse(f.read_at).thumbnail(), "RGB")
    else:
        head = f.read_at(0, min(item.size, HEAD_READ))
        img = None
        if item.ext in ("jpg", "jpeg"):  # the Exif thumbnail is enough
            with contextlib.suppress(Exception):
                probe = Image.open(io.BytesIO(head))
                th = probe.getexif().get_ifd(0x1)  # IFD1 = the thumbnail's IFD
                if th:
                    off, n = th.get(0x201), th.get(0x202)
                    if off and n:
                        raw = probe.info.get("exif", b"")
                        tiff = raw[6:] if raw[:6] == b"Exif\x00\x00" else raw
                        img = ImageOps.exif_transpose(Image.open(io.BytesIO(tiff[off:off + n])))
                        orient = probe.getexif().get(0x0112, 1)
                        if orient != 1:
                            img = _orient(img, orient)
        if img is None:
            data = head if item.size <= HEAD_READ else f.read_at(0, item.size)
            img = Image.open(io.BytesIO(data))
            img.draft("RGB", (THUMB_PX * 2, THUMB_PX * 2))
            img = ImageOps.exif_transpose(img)
    img = _shrink(img)
    return Thumb(img.width, img.height, img.tobytes(), duration)


def _orient(img: Any, orient: int) -> Any:
    from PIL import Image

    ops = {2: [Image.FLIP_LEFT_RIGHT], 3: [Image.ROTATE_180], 4: [Image.FLIP_TOP_BOTTOM],
           5: [Image.FLIP_LEFT_RIGHT, Image.ROTATE_90], 6: [Image.ROTATE_270],
           7: [Image.FLIP_LEFT_RIGHT, Image.ROTATE_270], 8: [Image.ROTATE_90]}
    for op in ops.get(orient, []):
        img = img.transpose(op)
    return img


class Thumbs:
    """Thumbnails decoded on worker threads, newest wish first. Memory only: none are written to disk."""

    def __init__(self, lib: Library, maker: Callable[[Library, Item], Thumb] = make_thumb, limit: int = 3000):
        self.lib, self.maker, self.limit = lib, maker, limit
        self.done: dict[str, Thumb] = {}
        self.failed: set[str] = set()
        self.version = 0  # bumps on each new thumbnail
        self._wanted: list[Item] = []
        self._busy: set[str] = set()
        self._cv = threading.Condition()
        self._stop = False
        self._threads = [threading.Thread(target=self._work, name=f"thumbs-{i}", daemon=True)
                         for i in range(THUMB_WORKERS)]
        for t in self._threads:
            t.start()

    def want(self, items: list[Item]) -> None:
        """The items on screen now (first = most wanted); earlier wishes are dropped."""
        with self._cv:
            self._wanted = [it for it in items if it.path not in self.done and it.path not in self.failed
                            and it.path not in self._busy]
            if self._wanted:
                self._cv.notify_all()

    def forget_failures(self) -> None:
        with self._cv:
            self.failed.clear()

    def stop(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify_all()

    def _work(self) -> None:
        while True:
            with self._cv:
                while not self._stop and not self._wanted:
                    self._cv.wait()
                if self._stop:
                    return
                item = self._wanted.pop(0)
                self._busy.add(item.path)
            try:
                th = self.maker(self.lib, item)
                with self._cv:
                    if len(self.done) >= self.limit:
                        self.done.pop(next(iter(self.done)))
                    self.done[item.path] = th
                    self.version += 1
            except PhoneGone:
                pass
            except Exception as e:  # noqa: BLE001 - a grey tile, not a crash
                log.info("photos: no thumbnail for %s: %s", item.name, e or type(e).__name__)
                with self._cv:
                    self.failed.add(item.path)
                    self.version += 1
            finally:
                with self._cv:
                    self._busy.discard(item.path)


# ------------------------------------------------------------------------------------ copying out
def out_name(item: Item, convert: bool) -> str:
    """The name a copy gets on Windows: HEIC -> .JPG when converting."""
    stem, _, ext = item.name.rpartition(".")
    if convert and ext.lower() in ("heic", "heif"):
        return f"{stem}.JPG"
    return item.name


class Converted:
    """A HEIC from the phone as a JPEG: read whole, converted on first use (the size is known only then)."""

    def __init__(self, lib: Library, item: Item):
        self.lib, self.item = lib, item
        self.data: Optional[bytes] = None
        self.pos = 0

    def _make(self) -> bytes:
        if self.data is None:
            from phonyscreen import heif

            raw = PhoneFile(self.lib, self.item.path, self.item.size)
            try:
                parts, got = [], 0
                while got < self.item.size:
                    b = raw.read(READ_CHUNK)
                    if not b:
                        break
                    parts.append(b)
                    got += len(b)
            finally:
                raw.close()
            t0 = time.perf_counter()
            self.data = heif.to_jpeg(b"".join(parts))
            log.info("photos: one -> JPEG in %.2f s", time.perf_counter() - t0)  # (a file name only when something failed)
        return self.data

    def size(self) -> Optional[int]:
        return len(self._make())

    def read(self, n: int) -> bytes:
        data = self._make()
        out = data[self.pos:self.pos + n]
        self.pos += len(out)
        return out

    def close(self) -> None:
        self.data = None


def opener(lib: Library, item: Item, convert: bool) -> Callable[[], Any]:
    if convert and item.ext in ("heic", "heif"):
        return lambda: Converted(lib, item)
    return lambda: PhoneFile(lib, item.path, item.size)


def unique_path(folder: str, name: str) -> str:
    import os

    stem, ext = os.path.splitext(name)
    path, k = os.path.join(folder, name), 2
    while os.path.exists(path):
        path, k = os.path.join(folder, f"{stem} ({k}){ext}"), k + 1
    return path


class Saver:
    """Copies items into a folder on its own thread. ``progress`` = (done, total, current name)."""

    def __init__(self, lib: Library, items: list[Item], folder: str, convert: bool):
        self.lib, self.items, self.folder, self.convert = lib, items, folder, convert
        self.done = 0
        self.failed: list[str] = []
        self.saved: list[str] = []
        self.current = ""
        self.finished = False
        self.cancelled = False
        self.thread = threading.Thread(target=self._run, name="photos-save", daemon=True)
        self.thread.start()

    def _run(self) -> None:
        import os

        os.makedirs(self.folder, exist_ok=True)
        for it in self.items:
            if self.cancelled:
                break
            name = out_name(it, self.convert)
            self.current = name
            target = os.path.join(self.folder, name)
            if os.path.exists(target) and not (self.convert and it.ext in ("heic", "heif")) \
                    and os.path.getsize(target) == it.size:
                self.done += 1  # already there
                continue
            target = unique_path(self.folder, name)
            part = target + ".part"
            reader = opener(self.lib, it, self.convert)()
            try:
                with open(part, "wb") as out:
                    while True:
                        b = reader.read(READ_CHUNK)
                        if not b:
                            break
                        out.write(b)
                        if self.cancelled:
                            break
                if self.cancelled:
                    os.remove(part)
                    break
                os.replace(part, target)
                with contextlib.suppress(OSError):
                    os.utime(target, (it.taken, it.taken))
                self.saved.append(target)
            except Exception as e:  # noqa: BLE001 - told to the user
                log.warning("photos: saving %s failed: %s", it.name, e or type(e).__name__)
                self.failed.append(it.name)
                with contextlib.suppress(OSError):
                    os.remove(part)
            finally:
                with contextlib.suppress(Exception):
                    reader.close()
            self.done += 1
        self.finished = True
        log.info("photos: saved %d of %d in %s (%d failed)", len(self.saved), len(self.items), logwords.folder(self.folder),
                 len(self.failed))
