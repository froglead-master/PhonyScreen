"""Reading the Photos library's hidden / recently deleted flags page by page, checked against sqlite3 on
databases made here: a table big enough for interior pages, rows with overflow pages, and changes still in
the write-ahead log (not yet in the main file)."""

from __future__ import annotations

import asyncio
import os
import sqlite3
import struct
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


def run_scan(files: dict[str, bytes], *more: FakeAfc) -> photos.Library:
    """One scan of ``files``, then one more per iPhone in ``more``, with the same list."""
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    lib = photos.Library(lambda: (loop, object()))
    for afc in (files if isinstance(files, FakeAfc) else FakeAfc(files), *more):
        async def get(afc=afc):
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


# -- the library's write-ahead log: read completely or not at all (0.9.2) -----------------------------------------------
WAL = photos.DB_PATH + "-wal"


def plain_checksum(data: bytes, s0: int, s1: int, big: bool) -> tuple[int, int]:
    """SQLite's rule, word by word."""
    words = struct.unpack((">%dI" if big else "<%dI") % (len(data) // 4), data)
    for k in range(0, len(words), 2):
        s0 = (s0 + words[k] + s1) & 0xFFFFFFFF
        s1 = (s1 + words[k + 1] + s0) & 0xFFFFFFFF
    return s0, s1


@pytest.mark.parametrize("size", [8, 24, 512, 4096, 65536])
def test_the_log_checksum_is_sqlites(size: int) -> None:
    for data in (os.urandom(size), b"\xff" * size, bytes(size)):
        for big in (False, True):
            for s0, s1 in ((0, 0), (0xFFFFFFFF, 0xFFFFFFFF), (123456789, 3987654321)):
                assert photosdb.checksum(data, s0, s1, big) == plain_checksum(data, s0, s1, big)


class LogAfc(FakeAfc):
    """An iPhone whose library's log can't be read properly: ``how``, for the first ``times`` tries."""

    def __init__(self, files, how="whole", times=99):
        super().__init__(files)
        self.how, self.times, self.tries = how, times, 0

    def bad(self, how: str) -> bool:
        return self.how == how and self.tries <= self.times

    async def stat(self, path):
        if path == WAL:
            self.tries += 1
            if self.bad("no answer about it"):
                raise TimeoutError
        return await super().stat(path)

    async def fopen(self, path, mode="r"):
        if path == WAL and self.bad("can't be opened"):
            raise OSError("made up")
        return await super().fopen(path, mode)

    async def pread(self, h, n, o):
        got = await super().pread(h, n, o)
        if self.handles[h] != WAL:
            return got
        if self.bad("fails"):
            raise ConnectionError("made up")
        if self.bad("times out"):
            raise asyncio.TimeoutError
        half = len(self.files[WAL]) // 2
        if self.bad("comes short"):
            return got[:max(0, half - o)]
        if self.bad("fails half way") and o + n > half:
            raise ConnectionError("made up")
        if self.bad("starts over") and n == 32:  # (read once more at the end: another header)
            return bytes(32)
        return got


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    """120 photos. In the main file: 50 and 100 hidden, 77 deleted. Only in the log: 7 hidden, 500 taken a moment ago."""
    db = tmp_path_factory.mktemp("lib") / "Photos.sqlite"
    con = make_db(db, 120)
    con.execute("UPDATE ZASSET SET ZHIDDEN = 1 WHERE Z_PK = 7")
    con.execute("INSERT INTO ZASSET (ZHIDDEN, ZTRASHEDSTATE, ZDIRECTORY, ZFILENAME) VALUES (0, 0, 'DCIM/100APPLE', 'IMG_0500.HEIC')")
    files = {f"/DCIM/100APPLE/IMG_{i:04d}.HEIC": b"x" for i in [*range(1, 121), 500]}
    files["/DCIM/100APPLE/IMG_9000.MOV"] = b"left over"  # the library doesn't know it
    files[photos.DB_PATH] = db.read_bytes()
    files[WAL] = Path(str(db) + "-wal").read_bytes()
    con.close()
    return files


def shown(lib: photos.Library) -> set[int]:
    return {int(i.name[4:8]) for i in lib.items}


ALL = {*range(1, 121), 500} - {50, 77, 100}
FAILS = ["no answer about it", "can't be opened", "fails", "times out", "comes short", "fails half way", "starts over"]


@pytest.mark.parametrize("how", FAILS)
def test_a_log_that_cant_be_read_hides_what_it_can_and_warns(library, how: str, caplog) -> None:
    afc = LogAfc(library, how)
    lib = run_scan(afc)
    assert not lib.flags_ok and afc.tries == 2  # the panel warns
    assert not shown(lib) & {50, 77, 100}  # what the main file marks stays hidden
    assert {500, 9000} <= shown(lib) and ALL - {7} <= shown(lib)  # files it doesn't know show: one of them is the new photo
    assert "couldn't be read whole" in caplog.text and "IMG_" not in caplog.text and "DCIM" not in caplog.text


@pytest.mark.parametrize("how", FAILS)
def test_the_second_try_counts(library, how: str) -> None:
    lib = run_scan(LogAfc(library, how, times=1))
    assert lib.flags_ok and shown(lib) == ALL - {7}


@pytest.mark.parametrize("how", FAILS)
def test_what_an_earlier_scan_hid_stays_hidden(library, how: str) -> None:
    """Photo 7 is hidden only in the log. Read once, it stays hidden although the log can't be read any more."""
    lib = run_scan(LogAfc(library), LogAfc(library, how))
    assert not lib.flags_ok and 7 not in shown(lib) and {500, 9000} <= shown(lib)


def test_a_good_scan_after_a_bad_one_is_exact_again(library) -> None:
    again = dict(library)
    lib = run_scan(LogAfc(library), LogAfc(library, "fails"), LogAfc(again))
    assert lib.flags_ok and shown(lib) == ALL - {7}
    # shown again on the iPhone: no old mark stays behind
    del again[WAL]
    lib = run_scan(LogAfc(library), LogAfc(library, "fails"), LogAfc(again))
    assert lib.flags_ok and 7 in shown(lib)


@pytest.mark.parametrize("log", [None, b""])
def test_no_log_or_an_empty_one_is_normal(library, log, caplog) -> None:
    files = {k: v for k, v in library.items() if k != WAL}
    if log is not None:
        files[WAL] = log
    lib = run_scan(files)
    assert lib.flags_ok and not lib.flagged & {"/DCIM/100APPLE/IMG_0007"} and "couldn't be read" not in caplog.text


def test_a_long_log_is_read_in_parts(library, monkeypatch) -> None:
    monkeypatch.setattr(photos, "WAL_PART", 1000)
    lib = run_scan(LogAfc(library))
    assert lib.flags_ok and shown(lib) == ALL - {7}


def test_a_log_over_the_limit_counts_as_not_read(library, monkeypatch) -> None:
    assert photos.WAL_MAX == 256 << 20
    monkeypatch.setattr(photos, "WAL_MAX", len(library[WAL]) - 1)
    afc = LogAfc(library)
    lib = run_scan(afc)
    assert not lib.flags_ok and afc.tries == 1 and not shown(lib) & {50, 77, 100} and 500 in shown(lib)
    monkeypatch.setattr(photos, "WAL_MAX", len(library[WAL]))
    assert run_scan(LogAfc(library)).flags_ok


def test_a_log_that_grows_while_its_read_is_fine(library) -> None:
    class Growing(LogAfc):
        async def fopen(self, path, mode="r"):
            if path == WAL:
                self.files = {**self.files, WAL: self.files[WAL] + b"more"}
            return await super().fopen(path, mode)

    lib = run_scan(Growing(library))
    assert lib.flags_ok and shown(lib) == ALL - {7}


def test_part_of_a_log_still_hides(library) -> None:
    """Hidden in the log's first half, the rest never comes: it stays hidden, and so does what the main file marks."""
    afc = LogAfc({**library, WAL: library[WAL] * 2}, "comes short")  # (the half that comes is the whole real log)
    lib = run_scan(afc)
    assert not lib.flags_ok and not shown(lib) & {7, 50, 77, 100}


def test_the_warning_goes_once_the_library_is_read_again(library) -> None:
    lib = run_scan(LogAfc(library, "fails"))
    was = lib.version
    lib._take_flags((lib.flagged, lib.assets, True))
    assert lib.flags_ok and lib.version > was  # (the panel draws by the version)


def test_a_burst_shows_one_picture(tmp_path) -> None:
    """Photos shows the picked one and folds the others away (ZVISIBILITYSTATE 2). Picked ones and any other state stay."""
    db = tmp_path / "Photos.sqlite"
    con = make_db(db, 20)
    con.execute("ALTER TABLE ZASSET ADD COLUMN ZVISIBILITYSTATE INTEGER")
    con.execute("UPDATE ZASSET SET ZVISIBILITYSTATE = 0")
    con.execute("UPDATE ZASSET SET ZVISIBILITYSTATE = 2 WHERE Z_PK IN (4, 5, 7)")  # 6 is the one shown
    con.execute("UPDATE ZASSET SET ZVISIBILITYSTATE = 1 WHERE Z_PK = 9")  # (not known to be folded away)
    con.execute("UPDATE ZASSET SET ZVISIBILITYSTATE = NULL WHERE Z_PK = 10")
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    files = {f"/DCIM/100APPLE/IMG_{i:04d}.HEIC": b"x" for i in range(1, 21)}
    files[photos.DB_PATH] = db.read_bytes()
    lib = run_scan(files)
    con.close()
    assert lib.flags_ok and shown(lib) == set(range(1, 21)) - {4, 5, 7}


def test_a_library_without_that_column_shows_all(tmp_path) -> None:
    db = tmp_path / "Photos.sqlite"
    make_db(db, 20).close()
    files = {f"/DCIM/100APPLE/IMG_{i:04d}.HEIC": b"x" for i in range(1, 21)}
    files[photos.DB_PATH] = db.read_bytes()
    lib = run_scan(files)
    assert lib.flags_ok and len(lib.items) == 20
