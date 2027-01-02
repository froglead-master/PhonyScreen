"""Which camera-roll files the Photos app hides (Hidden album) or has thrown away (Recently Deleted).

iOS keeps those files in /DCIM like any other; only the Photos library's database says so
(``/PhotoData/Photos.sqlite``, ~200 MB on the owner's phone, plus a write-ahead log of recent changes). Reading
it whole over Wi-Fi takes ~30 s, so this reads only what it needs, straight from the phone: the database
header, the schema, and the pages of the asset table (``ZASSET``), with newer copies of pages taken from the
write-ahead log (a photo hidden a minute ago is only there). Pages are fetched many at a time.

Only five columns are read: the file name, its folder, the hidden flag, the trashed state and, where the library has
it, whether Photos folds the picture away under its burst. Nothing is
written to disk. ``read_flags(read)`` is pure apart from ``read(offset, size)`` calls, so tests run it on
databases made with sqlite3.
"""

from __future__ import annotations

import functools
import logging
import struct
from typing import Callable, Iterable, Optional

import numpy as np

log = logging.getLogger("phonyscreen.photosdb")

ReadMany = Callable[[list[tuple[int, int]]], list[bytes]]  # [(offset, size)] -> bytes each, fetched together
COLUMNS = ("ZFILENAME", "ZDIRECTORY", "ZHIDDEN", "ZTRASHEDSTATE")
VISIBILITY, LEFT_OUT = "ZVISIBILITYSTATE", 2  # 2: a burst's pictures that Photos folds under the one it shows


class DbError(Exception):
    pass


def _varint(b: bytes, i: int) -> tuple[int, int]:
    v = 0
    for k in range(9):
        c = b[i + k]
        if k == 8:
            return (v << 8) | c, i + 9
        v = (v << 7) | (c & 0x7F)
        if not c & 0x80:
            return v, i + k + 1
    raise DbError("bad varint")


@functools.lru_cache(maxsize=8)
def _weights(pairs: int) -> tuple[tuple[int, int], tuple[int, int], np.ndarray, np.ndarray]:
    """SQLite's log checksum goes over the words in pairs (x, y): s0 += x + s1, then s1 += y + s0, modulo 2^32. So after
    ``pairs`` of them each sum is a fixed mix of the two before and all the words: that mix."""
    a, b, c, d = 1, 0, 0, 1  # how the sums before the last k pairs go into (s0, s1)
    w0, w1 = [], []
    for _ in range(pairs):  # from the last pair to the first
        w0 += [b, a + b]  # y goes into s1 alone, x into both
        w1 += [d, c + d]
        a, b, c, d = (a + b) & 0xFFFFFFFF, (a + 2 * b) & 0xFFFFFFFF, (c + d) & 0xFFFFFFFF, (c + 2 * d) & 0xFFFFFFFF
    low = [np.array([v & 0xFFFFFFFF for v in reversed(w)], dtype=np.uint32) for w in (w0, w1)]
    return (a, b), (c, d), low[0], low[1]


def checksum(data: bytes, s0: int, s1: int, big: bool) -> tuple[int, int]:
    """In numpy since the log may be up to 256 MB long (0.9.2): word by word in Python that takes the window's time."""
    words = np.frombuffer(data, dtype=">u4" if big else "<u4").astype(np.uint32)
    (a, b), (c, d), w0, w1 = _weights(len(words) // 2)
    return ((a * s0 + b * s1 + int(np.dot(w0, words))) & 0xFFFFFFFF, (c * s0 + d * s1 + int(np.dot(w1, words))) & 0xFFFFFFFF)


def _wal_pages(wal: bytes, page_size: int) -> dict[int, bytes]:
    """The newest committed copy of each page in a write-ahead log (checksums and salts checked)."""
    if len(wal) < 32:
        return {}
    magic, _ver, psize, _ckpt, salt1, salt2, c1, c2 = struct.unpack(">IIIIIIII", wal[:32])
    if magic not in (0x377F0682, 0x377F0683) or psize != page_size:
        return {}
    big = bool(magic & 1)
    s0, s1 = checksum(wal[:24], 0, 0, big)
    if (s0, s1) != (c1, c2):
        return {}
    pages: dict[int, bytes] = {}
    pending: dict[int, bytes] = {}
    off = 32
    while off + 24 + page_size <= len(wal):
        pgno, commit, fs1, fs2, fc1, fc2 = struct.unpack(">IIIIII", wal[off:off + 24])
        if (fs1, fs2) != (salt1, salt2):
            break
        s0, s1 = checksum(wal[off:off + 8], s0, s1, big)
        data = wal[off + 24:off + 24 + page_size]
        s0, s1 = checksum(data, s0, s1, big)
        if (s0, s1) != (fc1, fc2):
            break
        pending[pgno] = data
        if commit:  # a transaction ends here: its pages count
            pages.update(pending)
            pending = {}
        off += 24 + page_size
    return pages


class Database:
    """Pages of a SQLite file read from elsewhere, newest copies from its write-ahead log."""

    def __init__(self, read_many: ReadMany, wal: bytes = b"", cache: Optional[dict[int, bytes]] = None):
        self.read_many = read_many
        head = read_many([(0, 100)])[0]
        if head[:16] != b"SQLite format 3\x00":
            raise DbError("not a SQLite database")
        ps = struct.unpack(">H", head[16:18])[0]
        self.page_size = 65536 if ps == 1 else ps
        self.reserved = head[20]
        self.usable = self.page_size - self.reserved
        self.wal = _wal_pages(wal, self.page_size)
        self.cache: dict[int, bytes] = {} if cache is None else cache  # pages of the main file (kept by the caller
        # while that file is unchanged: the log holds every newer page)
        self.fetched = 0  # pages read from the file (not the log)

    def pages(self, numbers: Iterable[int]) -> dict[int, bytes]:
        want = [n for n in dict.fromkeys(numbers) if n not in self.cache and n not in self.wal]
        if want:
            got = self.read_many([((n - 1) * self.page_size, self.page_size) for n in want])
            self.fetched += len(want)
            for n, data in zip(want, got):
                if len(data) != self.page_size:
                    raise DbError(f"page {n} came back short")
                self.cache[n] = data
        return {n: self.wal.get(n) or self.cache[n] for n in numbers}

    def page(self, n: int) -> bytes:
        return self.pages([n])[n]

    def _local(self, size: int) -> int:
        u = self.usable
        x = u - 35
        if size <= x:
            return size
        m = ((u - 12) * 32 // 255) - 23
        k = m + (size - m) % (u - 4)
        return k if k <= x else m

    def _overflow_page(self, page: bytes, start: int, size: int) -> int:
        local = self._local(size)
        if local >= size:
            return 0
        return struct.unpack(">I", page[start + local:start + local + 4])[0]

    def _payload(self, page: bytes, start: int, size: int) -> bytes:
        """A cell's whole record, following overflow pages."""
        u = self.usable
        x = u - 35
        if size <= x:
            return page[start:start + size]
        m = ((u - 12) * 32 // 255) - 23
        k = m + (size - m) % (u - 4)
        local = k if k <= x else m
        out = [page[start:start + local]]
        nxt = struct.unpack(">I", page[start + local:start + local + 4])[0]
        left = size - local
        while nxt and left > 0:
            p = self.page(nxt)
            chunk = p[4:4 + min(left, u - 4)]
            out.append(chunk)
            left -= len(chunk)
            nxt = struct.unpack(">I", p[:4])[0]
        return b"".join(out)

    def rows(self, root: int) -> Iterable[tuple[int, bytes]]:
        """(rowid, record) of every row of the table whose b-tree starts at ``root``; each level's pages,
        and the first overflow page of each of its rows, are fetched together."""
        level = [root]
        while level:
            got = self.pages(level)
            nxt: list[int] = []
            leaf_rows: list[tuple[bytes, int, int, int]] = []  # (page, rowid, payload start, size)
            for n in level:
                p = got[n]
                hdr = 100 if n == 1 else 0
                kind = p[hdr]
                count = struct.unpack(">H", p[hdr + 3:hdr + 5])[0]
                ptrs = hdr + (12 if kind in (2, 5) else 8)
                cells = [struct.unpack(">H", p[ptrs + 2 * i:ptrs + 2 * i + 2])[0] for i in range(count)]
                if kind == 5:  # interior table page: children, then the right-most child
                    nxt.extend(struct.unpack(">I", p[c:c + 4])[0] for c in cells)
                    nxt.append(struct.unpack(">I", p[hdr + 8:hdr + 12])[0])
                elif kind == 13:  # leaf table page
                    for c in cells:
                        size, i = _varint(p, c)
                        rowid, i = _varint(p, i)
                        leaf_rows.append((p, rowid, i, size))
                else:
                    raise DbError(f"page {n} isn't a table page ({kind})")
            self.pages([f for f in (self._overflow_page(p, i, size) for p, _r, i, size in leaf_rows) if f])
            for p, rowid, i, size in leaf_rows:
                yield rowid, self._payload(p, i, size)
            level = nxt

def record(data: bytes) -> list:
    """A record's values (only integers, text and NULL are decoded; others as None)."""
    hlen, i = _varint(data, 0)
    types = []
    while i < hlen:
        t, i = _varint(data, i)
        types.append(t)
    out = []
    pos = hlen
    sizes = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 6, 6: 8, 7: 8, 8: 0, 9: 0}
    for t in types:
        if t in sizes:
            n = sizes[t]
            if t == 0 or t == 7:
                out.append(None)
            elif t == 8:
                out.append(0)
            elif t == 9:
                out.append(1)
            else:
                out.append(int.from_bytes(data[pos:pos + n], "big", signed=True))
            pos += n
        elif t >= 13 and t % 2:
            n = (t - 13) // 2
            out.append(data[pos:pos + n].decode("utf-8", "replace"))
            pos += n
        else:
            n = (t - 12) // 2 if t >= 12 else 0
            out.append(None)
            pos += n
    return out


def _columns(sql: str) -> list[str]:
    """Column names of a CREATE TABLE statement, in order."""
    body = sql[sql.index("(") + 1:sql.rindex(")")]
    cols, depth, cur = [], 0, ""
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            cols.append(cur)
            cur = ""
        else:
            cur += ch
    cols.append(cur)
    names = []
    for c in cols:
        word = c.strip().split()[0].strip('"`[]') if c.strip() else ""
        if word.upper() in ("PRIMARY", "UNIQUE", "CHECK", "FOREIGN", "CONSTRAINT"):
            continue
        names.append(word)
    return names


def read_columns(read_many: ReadMany, columns: tuple[str, ...], wal: bytes = b"",
                 cache: Optional[dict[int, bytes]] = None) -> tuple[list[tuple], Database]:
    """The given ZASSET columns of every row (None for a column this library doesn't have)."""
    db = Database(read_many, wal, cache)
    table = None
    for _rowid, rec in db.rows(1):  # sqlite_master
        v = record(rec)
        if len(v) >= 5 and v[0] == "table" and v[1] == "ZASSET":
            table = (v[3], v[4])
            break
    if table is None:
        raise DbError("no ZASSET table")
    root, sql = table
    cols = _columns(sql)
    for c in COLUMNS:
        if c not in cols:
            raise DbError(f"ZASSET has no {c}")
    idx = [cols.index(c) if c in cols else -1 for c in columns]
    out = []
    for _rowid, rec in db.rows(root):
        v = record(rec)
        out.append(tuple(v[i] if 0 <= i < len(v) else None for i in idx))
    return out, db


def read_library(read_many: ReadMany, wal: bytes = b"", cache: Optional[dict[int, bytes]] = None
                 ) -> tuple[set[str], set[str], set[str], Database]:
    """(hidden, trashed, every asset): camera-roll paths ("/DCIM/121APPLE/IMG_0001.HEIC"). A file that isn't an
    asset at all (leftovers: 3 videos on the owner's phone) isn't shown by Photos either. A burst's other pictures count as
    hidden (0.9.2: Photos shows one of them)."""
    rows, db = read_columns(read_many, (*COLUMNS, VISIBILITY), wal, cache)
    hidden: set[str] = set()
    trashed: set[str] = set()
    assets: set[str] = set()
    for name, folder, hid, trash, visibility in rows:
        if not name or not folder:
            continue
        path = "/" + str(folder).strip("/") + "/" + str(name)
        assets.add(path)
        if hid or visibility == LEFT_OUT:
            hidden.add(path)
        if trash:
            trashed.add(path)
    return hidden, trashed, assets, db


def read_flags(read_many: ReadMany, wal: bytes = b"",
               cache: Optional[dict[int, bytes]] = None) -> tuple[set[str], set[str], Database]:
    """(hidden, trashed): camera-roll paths the Photos app keeps out of view."""
    hidden, trashed, _assets, db = read_library(read_many, wal, cache)
    return hidden, trashed, db

def stem_key(path: str) -> str:
    """A path without its ending, upper case: a Live Photo's movie and picture share it."""
    folder, _, name = path.rpartition("/")
    return f"{folder}/{name.rsplit('.', 1)[0].upper()}"


def keep(path: str, flagged: set[str]) -> bool:
    return stem_key(path) not in flagged


def flagged_stems(hidden: set[str], trashed: set[str]) -> set[str]:
    return {stem_key(p) for p in hidden | trashed}


def summary(db: Optional[Database]) -> str:
    return f"{db.fetched} pages read" if db else "read"
