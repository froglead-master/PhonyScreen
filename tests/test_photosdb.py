"""Reading the Photos library's hidden / recently deleted flags page by page, checked against sqlite3 on
databases made here: a table big enough for interior pages, rows with overflow pages, and changes still in
the write-ahead log (not yet in the main file)."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
from pathlib import Path

import pytest

from phonyscreen import photos, photosdb


def make_db(path: Path, n: int = 3000) -> sqlite3.Connection:
    con = sqlite3.connect(path, isolation_level=None)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA wal_autocheckpoint=0")
    con.execute("CREATE TABLE ZOTHER (Z_PK INTEGER PRIMARY KEY, ZNAME VARCHAR)")
    con.execute("""CREATE TABLE ZASSET ( Z_PK INTEGER PRIMARY KEY, Z_ENT INTEGER, ZCOMPLETE INTEGER,
        ZHIDDEN INTEGER, ZKIND INTEGER, ZTRASHEDSTATE INTEGER, ZDATECREATED TIMESTAMP, ZDIRECTORY VARCHAR,
        ZFILENAME VARCHAR, ZUUID VARCHAR, ZNOTE VARCHAR, ZDATA BLOB )""")
    con.execute("BEGIN")
    for i in range(1, n + 1):
        note = "x" * (6000 if i % 97 == 0 else 40)  # some rows spill into overflow pages
        con.execute("INSERT INTO ZASSET (Z_ENT, ZCOMPLETE, ZHIDDEN, ZKIND, ZTRASHEDSTATE, ZDATECREATED, ZDIRECTORY, "
                    "ZFILENAME, ZUUID, ZNOTE, ZDATA) VALUES (3, 1, ?, 0, ?, 1.5e8, ?, ?, ?, ?, ?)",
                    (1 if i % 50 == 0 else 0, 1 if i % 77 == 0 else 0, f"DCIM/{100 + i // 1000}APPLE",
                     f"IMG_{i:04d}.HEIC", f"uuid-{i}", note, os.urandom(30)))
    con.execute("COMMIT")
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # into the main file
    return con


def truth(con: sqlite3.Connection) -> tuple[set[str], set[str]]:
    rows = con.execute("SELECT ZDIRECTORY, ZFILENAME, ZHIDDEN, ZTRASHEDSTATE FROM ZASSET").fetchall()
    return ({f"/{d}/{f}" for d, f, h, t in rows if h}, {f"/{d}/{f}" for d, f, h, t in rows if t})


def reader(path: Path):
    data = path.read_bytes()
    calls = []

    def read_many(ranges):
        calls.append(len(ranges))
        return [data[o:o + n] for o, n in ranges]

    return read_many, calls


def test_flags_match_sqlite(tmp_path: Path) -> None:
    db = tmp_path / "Photos.sqlite"
    con = make_db(db)
    read_many, calls = reader(db)
    hidden, trashed, d = photosdb.read_flags(read_many)
    assert (hidden, trashed) == truth(con)
    assert len(hidden) == 60 and len(trashed) == 38
    assert len(calls) < 12  # level by level, not page by page
    con.close()


def test_changes_still_in_the_log_count(tmp_path: Path) -> None:
    db = tmp_path / "Photos.sqlite"
    con = make_db(db)
    con.execute("UPDATE ZASSET SET ZHIDDEN = 1 WHERE Z_PK IN (7, 1234, 2999)")  # hidden a minute ago
    con.execute("UPDATE ZASSET SET ZTRASHEDSTATE = 1 WHERE Z_PK = 42")
    con.execute("UPDATE ZASSET SET ZHIDDEN = 0 WHERE Z_PK = 50")  # shown again
    wal = (tmp_path / "Photos.sqlite-wal").read_bytes()
    assert wal, "the changes should still be in the log"
    read_many, _ = reader(db)
    without_log = photosdb.read_flags(read_many)[0]
    assert "/DCIM/101APPLE/IMG_1234.HEIC" not in without_log  # the main file alone is behind
    hidden, trashed, d = photosdb.read_flags(read_many, wal)
    assert (hidden, trashed) == truth(con)
    assert "/DCIM/100APPLE/IMG_0050.HEIC" not in hidden
    # a log cut off mid-frame (read while the phone writes): the complete transactions still count
    hidden2, _t, _d = photosdb.read_flags(read_many, wal[:len(wal) - 100])
    assert hidden2 <= hidden | without_log
    con.close()


def test_cache_saves_reads(tmp_path: Path) -> None:
    db = tmp_path / "Photos.sqlite"
    con = make_db(db)
    read_many, calls = reader(db)
    cache: dict = {}
    _h, _t, d1 = photosdb.read_flags(read_many, b"", cache)
    _h, _t, d2 = photosdb.read_flags(read_many, b"", cache)
    assert d1.fetched > 50 and d2.fetched == 0
    con.close()


def test_not_a_database() -> None:
    with pytest.raises(photosdb.DbError):
        photosdb.read_flags(lambda ranges: [b"\x00" * n for _o, n in ranges])


def test_is_flagged_live_photos_and_edits() -> None:
    flagged = photosdb.flagged_stems({"/DCIM/100APPLE/IMG_0001.HEIC"}, {"/DCIM/100APPLE/IMG_0002.MOV"})
    assert photos.is_flagged("/DCIM/100APPLE/IMG_0001.MOV", flagged)  # its Live Photo movie
    assert photos.is_flagged("/DCIM/100APPLE/IMG_E0001.HEIC", flagged)  # an edit of it
    assert photos.is_flagged("/DCIM/100APPLE/img_0002.mov", flagged)
    assert not photos.is_flagged("/DCIM/101APPLE/IMG_0001.HEIC", flagged)  # same name, another folder


class FakeAfc:
    def __init__(self, files: dict[str, bytes]):
        self.files, self.handles = files, {}
        self._afc_terminated = asyncio.Event()

    async def listdir(self, path):
        pre = path.rstrip("/") + "/"
        return sorted({p[len(pre):].split("/")[0] for p in self.files if p.startswith(pre)})

    async def stat(self, path):
        if path not in self.files:
            raise FileNotFoundError(path)
        return {"st_size": len(self.files[path]), "st_ifmt": "S_IFREG", "st_mtime": None,
                "st_birthtime": __import__("datetime").datetime(2026, 12, 1)}

    async def fopen(self, path, mode="r"):
        if path not in self.files:
            raise FileNotFoundError(path)
        h = len(self.handles) + 1
        self.handles[h] = path
        return h

    async def pread(self, h, n, o):
        return self.files[self.handles[h]][o:o + n]

    async def fclose(self, h):
        self.handles.pop(h, None)


def run_scan(files: dict[str, bytes]) -> photos.Library:
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    lib = photos.Library(lambda: (loop, object()))
    afc = FakeAfc(files)

    async def get():
        return afc

    lib.afc = get
    asyncio.run_coroutine_threadsafe(lib._scan_now(), loop).result(60)
    loop.call_soon_threadsafe(loop.stop)
    return lib


def test_library_leaves_out_hidden_and_deleted(tmp_path: Path) -> None:
    db = tmp_path / "Photos.sqlite"
    con = make_db(db, 120)  # IMG_0050 and IMG_0100 hidden, IMG_0077 trashed
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    files = {f"/DCIM/100APPLE/IMG_{i:04d}.HEIC": b"x" for i in range(1, 121) if i < 1000}
    files["/DCIM/100APPLE/IMG_0050.MOV"] = b"live"  # the hidden Live Photo's movie
    files["/DCIM/100APPLE/IMG_0007.MOV"] = b"live"  # a shown Live Photo's movie: folds into its picture
    files["/DCIM/100APPLE/IMG_9000.MOV"] = b"left over"  # a file the library doesn't know: Photos doesn't show it
    files[photos.DB_PATH] = db.read_bytes()
    lib = run_scan(files)
    names = {it.name for it in lib.items}
    assert lib.flags_ok and len(names) == 120 - 3
    assert not names & {"IMG_0050.HEIC", "IMG_0050.MOV", "IMG_0100.HEIC", "IMG_0077.HEIC"}
    con.close()


def test_library_without_the_database_says_so() -> None:
    lib = run_scan({"/DCIM/100APPLE/IMG_0001.HEIC": b"x"})
    assert not lib.flags_ok and [it.name for it in lib.items] == ["IMG_0001.HEIC"]
