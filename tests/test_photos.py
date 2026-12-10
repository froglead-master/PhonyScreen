"""The Photos panel's pieces without a phone: grouping the camera roll, selection, the HEIC decoder (on HEIC
files built here with x265, laid out like an iPhone's: a grid of tiles, a thumbnail, rotation, Exif and a
colour profile), the drag's file descriptors, copying out through a fake phone."""

from __future__ import annotations

import fractions
import io
import os
import time
import struct
import sys

import numpy as np
import pytest

from phonyscreen import dragout, heif, photopanel, photos


# ------------------------------------------------------------------------------------ the camera roll
def test_build_items_groups_live_photos_edits_and_kinds() -> None:
    files = [
        ("/DCIM/100APPLE/IMG_0001.HEIC", 3_000_000, 100.0),
        ("/DCIM/100APPLE/IMG_0001.MOV", 2_000_000, 100.0),  # its Live Photo movie
        ("/DCIM/100APPLE/IMG_0002.PNG", 900_000, 200.0),  # a screenshot
        ("/DCIM/100APPLE/IMG_0003.MOV", 50_000_000, 300.0),  # a video
        ("/DCIM/100APPLE/IMG_0004.HEIC", 2_500_000, 400.0),  # edited: IMG_E0004 stands for it
        ("/DCIM/100APPLE/IMG_E0004.HEIC", 2_600_000, 450.0),
        ("/DCIM/100APPLE/IMG_O0004.AAE", 900, 450.0),  # the edit's recipe
        ("/DCIM/101APPLE/IMG_0005.JPG", 1_000_000, 500.0),
        ("/DCIM/101APPLE/.hidden.JPG", 10, 600.0),
    ]
    items = photos.build_items(files)
    names = [it.name for it in items]
    assert names == ["IMG_0005.JPG", "IMG_E0004.HEIC", "IMG_0003.MOV", "IMG_0002.PNG", "IMG_0001.HEIC"]
    by = {it.name: it for it in items}
    assert by["IMG_0001.HEIC"].live == "/DCIM/100APPLE/IMG_0001.MOV" and by["IMG_0001.HEIC"].kind == "photo"
    assert by["IMG_0002.PNG"].kind == "screenshot"
    assert by["IMG_0003.MOV"].kind == "video"
    assert by["IMG_E0004.HEIC"].original == "/DCIM/100APPLE/IMG_0004.HEIC"


def test_same_name_in_two_folders_stays_two_items() -> None:
    items = photos.build_items([("/DCIM/100APPLE/IMG_0001.HEIC", 1, 1.0), ("/DCIM/101APPLE/IMG_0001.HEIC", 1, 2.0)])
    assert len(items) == 2


def test_months_and_counts() -> None:
    import datetime as dt
    t1 = dt.datetime(2026, 12, 3, 12).timestamp()
    t2 = dt.datetime(2026, 11, 20, 12).timestamp()
    items = photos.build_items([("/DCIM/100APPLE/IMG_1.HEIC", 1, t1), ("/DCIM/100APPLE/IMG_2.MOV", 1, t2),
                                ("/DCIM/100APPLE/IMG_3.HEIC", 1, t2)])
    assert [m for m, _ in photos.months(items)] == ["December 2026", "November 2026"]
    assert photopanel.counts_text(items) == "2 photos · 1 video"
    assert photopanel.duration_text(75.4) == "1:15" and photopanel.duration_text(3725) == "1:02:05"
    assert photos.size_text(15_900_000) == "15.2 MB"


def test_selection_rules_like_explorer() -> None:
    order = list("abcdef")
    sel, anchor = photopanel.select([], None, order, 2, False, False)
    assert (sel, anchor) == (["c"], 2)
    sel, anchor = photopanel.select(sel, anchor, order, 4, False, True)  # Shift: c..e
    assert sel == ["c", "d", "e"]
    sel, anchor = photopanel.select(sel, anchor, order, 0, True, False)  # Ctrl adds a
    assert sel == ["c", "d", "e", "a"] and anchor == 0
    sel, anchor = photopanel.select(sel, anchor, order, 3, True, False)  # Ctrl removes d
    assert sel == ["c", "e", "a"]


def test_out_names() -> None:
    it = photos.Item("IMG_0001.HEIC", "/DCIM/100APPLE/IMG_0001.HEIC", 1, 0.0, "photo")
    assert photos.out_name(it, True) == "IMG_0001.JPG" and photos.out_name(it, False) == "IMG_0001.HEIC"
    mov = photos.Item("IMG_0002.MOV", "/x/IMG_0002.MOV", 1, 0.0, "video")
    assert photos.out_name(mov, True) == "IMG_0002.MOV"


# ----------------------------------------------------------------------------- a HEIC made with x265
def _encode(rgb: np.ndarray) -> list[bytes]:
    """One intra picture -> its NAL units (VPS, SPS, PPS, slices), without start codes."""
    import av

    ctx = av.CodecContext.create("libx265", "w")
    ctx.width, ctx.height = rgb.shape[1], rgb.shape[0]
    ctx.pix_fmt = "yuv420p"
    ctx.time_base = fractions.Fraction(1, 25)
    ctx.options = {"x265-params": "log-level=error:keyint=1", "crf": "10"}
    frame = av.VideoFrame.from_ndarray(rgb, format="rgb24").reformat(format="yuv420p")
    data = b"".join(bytes(p) for p in ctx.encode(frame) + ctx.encode(None))
    nals, i = [], 0
    starts = []
    while True:
        j = data.find(b"\x00\x00\x01", i)
        if j < 0:
            break
        starts.append(j + 3)
        i = j + 3
    for k, s in enumerate(starts):
        e = starts[k + 1] - 3 if k + 1 < len(starts) else len(data)
        nal = data[s:e]
        while nal.endswith(b"\x00"):
            nal = nal[:-1]
        nals.append(nal)
    return nals


def _box(typ: str, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), typ.encode()) + payload


def _full(typ: str, version: int, flags: int, payload: bytes) -> bytes:
    return _box(typ, bytes([version]) + flags.to_bytes(3, "big") + payload)


def _hvcc(nals: list[bytes]) -> bytes:
    head = bytearray(23)
    head[0] = 1
    head[21] = 0xFC | 3  # 4-byte NAL lengths
    params = [n for n in nals if (n[0] >> 1) & 0x3F in (32, 33, 34)]
    head[22] = len(params)
    out = bytes(head)
    for n in params:
        out += bytes([0x80 | ((n[0] >> 1) & 0x3F)]) + struct.pack(">HH", 1, len(n)) + n
    return _box("hvcC", out)


def _sample(nals: list[bytes]) -> bytes:
    return b"".join(struct.pack(">I", len(n)) + n for n in nals if (n[0] >> 1) & 0x3F < 32)


def make_heic(tiles: list[np.ndarray], cols: int, out_wh: tuple[int, int], thumb: np.ndarray,
              rotate: int = 0, exif_orientation: int = 6) -> bytes:
    """An iPhone-like HEIC: grid item 1 of tiles 2.., thumbnail, Exif; ``rotate`` = irot (x 90 deg anticlockwise)."""
    rows = len(tiles) // cols
    th, tw = tiles[0].shape[:2]
    enc = [_encode(t) for t in tiles]
    enc_thumb = _encode(thumb)
    n = len(tiles)
    tile_ids = list(range(2, 2 + n))
    thumb_id, exif_id = 2 + n, 3 + n
    # Exif: a TIFF with one tag, Orientation
    tiff = b"MM\x00*" + struct.pack(">I", 8) + struct.pack(">H", 1) + struct.pack(">HHII", 0x0112, 3, 1,
                                                                                exif_orientation << 16) + b"\x00" * 4
    exif = struct.pack(">I", 0) + tiff
    samples = [_sample(e) for e in enc] + [_sample(enc_thumb), exif]
    grid = bytes([0, 0, rows - 1, cols - 1]) + struct.pack(">HH", *out_wh)
    icc = b"fake icc profile for the test"
    # properties: 1 hvcC tile, 2 ispe tile, 3 hvcC thumb, 4 ispe thumb, 5 ispe grid, 6 irot, 7 colr
    ipco = (_hvcc(enc[0]) + _full("ispe", 0, 0, struct.pack(">II", tw, th)) + _hvcc(enc_thumb)
            + _full("ispe", 0, 0, struct.pack(">II", thumb.shape[1], thumb.shape[0]))
            + _full("ispe", 0, 0, struct.pack(">II", *out_wh)) + _box("irot", bytes([rotate]))
            + _box("colr", b"prof" + icc))
    assoc = [(1, [5, 6, 7])] + [(t, [1, 2]) for t in tile_ids] + [(thumb_id, [3, 4, 6])]
    ipma = struct.pack(">I", len(assoc)) + b"".join(
        struct.pack(">HB", iid, len(ps)) + bytes(0x80 | p for p in ps) for iid, ps in assoc)
    iprp = _box("iprp", _box("ipco", ipco) + _full("ipma", 0, 0, ipma))

    def infe(iid: int, typ: str) -> bytes:
        return _full("infe", 2, 0, struct.pack(">HH", iid, 0) + typ.encode() + b"\x00")

    infes = [infe(1, "grid")] + [infe(t, "hvc1") for t in tile_ids] + [infe(thumb_id, "hvc1"), infe(exif_id, "Exif")]
    iinf = _full("iinf", 0, 0, struct.pack(">H", len(infes)) + b"".join(infes))
    iref = _full("iref", 0, 0, _box("dimg", struct.pack(">HH", 1, n) + b"".join(struct.pack(">H", t) for t in tile_ids))
                 + _box("thmb", struct.pack(">HHH", thumb_id, 1, 1)) + _box("cdsc", struct.pack(">HHH", exif_id, 1, 1)))
    pitm = _full("pitm", 0, 0, struct.pack(">H", 1))
    hdlr = _full("hdlr", 0, 0, b"\x00" * 4 + b"pict" + b"\x00" * 12 + b"\x00")
    idat = _box("idat", grid)
    ftyp = _box("ftyp", b"heic" + b"\x00\x00\x00\x00" + b"mif1heic")

    def build(mdat_start: int) -> bytes:
        # iloc v1: offset/length 4 bytes, no base, construction method per item
        entries = [struct.pack(">HHHH", 1, 1, 0, 1) + struct.pack(">II", 0, len(grid))]
        off = mdat_start
        for iid, smp in zip(tile_ids + [thumb_id, exif_id], samples):
            entries.append(struct.pack(">HHHH", iid, 0, 0, 1) + struct.pack(">II", off, len(smp)))
            off += len(smp)
        iloc = _full("iloc", 1, 0, bytes([0x44, 0x00]) + struct.pack(">H", len(entries)) + b"".join(entries))
        return _full("meta", 0, 0, hdlr + pitm + iloc + iinf + iref + iprp + idat)

    meta = build(0)
    mdat_start = len(ftyp) + len(meta) + 8
    meta = build(mdat_start)
    return ftyp + meta + _box("mdat", b"".join(samples))


def _solid(color: tuple, w: int = 64, h: int = 64) -> np.ndarray:
    a = np.zeros((h, w, 3), np.uint8)
    a[:] = color
    return a


RED, BLUE, GREEN = (220, 30, 30), (30, 30, 220), (30, 200, 30)


def _close(px: np.ndarray, color: tuple) -> bool:
    return bool(np.all(np.abs(px.astype(int) - np.array(color)) < 30))


@pytest.fixture(scope="module")
def heic() -> bytes:
    return make_heic([_solid(RED), _solid(BLUE)], 2, (100, 64), _solid(GREEN, 32, 32), rotate=1)


def test_heif_grid_is_stitched_cropped_and_turned(heic: bytes) -> None:
    h = heif.Heif.parse(lambda o, n: heic[o:o + n])
    pic = h.picture()
    # 2 tiles of 64 -> 128 x 64, cropped to 100 x 64, turned 90 deg anticlockwise -> 64 wide, 100 tall
    assert pic.shape == (100, 64, 3)
    assert _close(pic[5, 32], BLUE)  # the right tile (blue) is now at the top
    assert _close(pic[95, 32], RED)
    assert h.icc() == b"fake icc profile for the test"
    assert h.exif() is not None and h.exif()[:4] == b"MM\x00*"


def test_heif_thumbnail_reads_only_its_bytes(heic: bytes) -> None:
    reads: list[tuple[int, int]] = []

    def read(o: int, n: int) -> bytes:
        reads.append((o, n))
        return heic[o:o + n]

    h = heif.Heif.parse(read)
    reads.clear()
    th = h.thumbnail()
    assert th.shape == (32, 32, 3) and _close(th[16, 16], GREEN)
    assert sum(n for _o, n in reads) < 2000  # the thumbnail item only, not the tiles


def test_heic_to_jpeg_keeps_profile_and_resets_orientation(heic: bytes) -> None:
    from PIL import Image

    jpg = heif.to_jpeg(heic)
    img = Image.open(io.BytesIO(jpg))
    assert img.format == "JPEG" and img.size == (64, 100)
    assert img.info.get("icc_profile") == b"fake icc profile for the test"
    assert img.getexif().get(0x0112) == 1  # upright already: viewers mustn't turn it again
    assert _close(np.asarray(img.convert("RGB"))[5, 32], BLUE)


def test_not_heif_is_refused() -> None:
    with pytest.raises(heif.HeifError):
        heif.Heif.parse(lambda o, n: (b"\x00\x00\x00\x10ftypisom\x00\x00\x00\x00" + b"\x00" * 64)[o:o + n])


# ------------------------------------------------------------------------------------ drag descriptors
def test_file_group_descriptor_layout() -> None:
    items = [dragout.DragItem("IMG_0001.JPG", lambda: None, size=5_000_000_000, mtime=0.0),
             dragout.DragItem('bad:name?.mov', lambda: None, size=None, mtime=None)]
    d = dragout.file_group_descriptor(items)
    assert len(d) == 4 + 2 * 592 and struct.unpack_from("<I", d)[0] == 2
    flags, = struct.unpack_from("<I", d, 4)
    assert flags & dragout.FD_FILESIZE and flags & dragout.FD_WRITESTIME and flags & dragout.FD_UNICODE
    hi, lo = struct.unpack_from("<II", d, 4 + 592 - 520 - 8)
    assert (hi << 32) | lo == 5_000_000_000
    ft, = struct.unpack_from("<Q", d, 4 + 592 - 520 - 16)
    assert ft == 116444736000000000  # 1970-01-01 in FILETIME
    name = d[4 + 592 + 72:4 + 2 * 592].decode("utf-16-le").rstrip("\x00")
    assert name == "bad_name_.mov"
    flags2, = struct.unpack_from("<I", d, 4 + 592)
    assert not flags2 & dragout.FD_FILESIZE


# ------------------------------------------------------------------------------- copying through a fake phone
class FakeAfc:
    def __init__(self, files: dict[str, bytes]):
        self.files = files
        self.handles: dict[int, str] = {}
        import asyncio
        self._afc_terminated = asyncio.Event()

    async def fopen(self, path: str, mode: str = "r") -> int:
        h = len(self.handles) + 1
        self.handles[h] = path
        return h

    async def pread(self, h: int, size: int, offset: int) -> bytes:
        return self.files[self.handles[h]][offset:offset + size]

    async def fclose(self, h: int) -> None:
        self.handles.pop(h, None)

    async def stat(self, path: str) -> dict:
        return {"st_size": len(self.files[path]), "st_ifmt": "S_IFREG"}


@pytest.fixture()
def fake_lib():
    import asyncio
    import threading

    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    lib = photos.Library(lambda: (loop, object()))
    yield lib
    loop.call_soon_threadsafe(loop.stop)
    t.join(2)


def test_phone_file_reads_in_order(fake_lib, monkeypatch) -> None:
    data = os.urandom(photos.READ_CHUNK * 2 + 12345)
    afc = FakeAfc({"/DCIM/100APPLE/IMG_0003.MOV": data})

    async def get_afc():
        return afc

    monkeypatch.setattr(fake_lib, "afc", get_afc)
    r = fake_lib.reader("/DCIM/100APPLE/IMG_0003.MOV")
    assert r.size() == len(data)
    got = b""
    while True:
        b = r.read(300_000)
        if not b:
            break
        got += b
    r.close()
    assert got == data
    t0 = time.monotonic()
    while afc.handles and time.monotonic() - t0 < 2:  # closed on the phone's loop, a moment later
        time.sleep(0.01)
    assert not afc.handles


def test_saver_converts_heic_and_keeps_others(fake_lib, monkeypatch, tmp_path, heic) -> None:
    mov = os.urandom(50_000)
    afc = FakeAfc({"/DCIM/100APPLE/IMG_0001.HEIC": heic, "/DCIM/100APPLE/IMG_0002.MOV": mov})

    async def get_afc():
        return afc

    monkeypatch.setattr(fake_lib, "afc", get_afc)
    items = [photos.Item("IMG_0001.HEIC", "/DCIM/100APPLE/IMG_0001.HEIC", len(heic), 1_700_000_000.0, "photo"),
             photos.Item("IMG_0002.MOV", "/DCIM/100APPLE/IMG_0002.MOV", len(mov), 1_700_000_100.0, "video")]
    sv = photos.Saver(fake_lib, items, str(tmp_path), convert=True)
    sv.thread.join(30)
    assert sv.finished and not sv.failed
    assert sorted(os.listdir(tmp_path)) == ["IMG_0001.JPG", "IMG_0002.MOV"]
    assert (tmp_path / "IMG_0002.MOV").read_bytes() == mov
    assert (tmp_path / "IMG_0001.JPG").read_bytes()[:2] == b"\xff\xd8"
    assert abs(os.path.getmtime(tmp_path / "IMG_0002.MOV") - 1_700_000_100.0) < 2
    sv2 = photos.Saver(fake_lib, items[1:], str(tmp_path), convert=True)  # the same file again: not copied twice
    sv2.thread.join(10)
    assert sorted(os.listdir(tmp_path)) == ["IMG_0001.JPG", "IMG_0002.MOV"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows COM")
def test_data_object_offers_descriptor_and_streams() -> None:
    """The drag's data object answers like Explorer asks: descriptor, then each file's stream, read to the end."""
    import ctypes

    payload = os.urandom(200_000)

    class R:
        def __init__(self):
            self.pos = 0

        def read(self, n):
            b = payload[self.pos:self.pos + n]
            self.pos += len(b)
            return b

        def size(self):
            return len(payload)

        def close(self):
            pass

    drag = dragout.Drag([dragout.DragItem("a.bin", R, size=len(payload))], None, (0, 0), None, None)
    obj = dragout._DataObject(drag.items, drag)
    fe = dragout.FORMATETC(obj.cf_descriptor, None, 1, -1, dragout.TYMED_HGLOBAL)
    med = dragout.STGMEDIUM()
    assert obj.GetData(None, ctypes.pointer(fe), ctypes.pointer(med)) == 0
    assert dragout._hglobal_bytes(med.data)[:4] == struct.pack("<I", 1)
    dragout._kernel32.GlobalFree(med.data)
    fe = dragout.FORMATETC(obj.cf_contents, None, 1, 0, dragout.TYMED_ISTREAM)
    med = dragout.STGMEDIUM()
    assert obj.GetData(None, ctypes.pointer(fe), ctypes.pointer(med)) == 0
    stream = med.data
    buf = ctypes.create_string_buffer(65536)
    got = ctypes.c_ulong()
    out = b""
    while True:
        hr = dragout._vcall(stream, 3, ctypes.c_long, [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)],
                            buf, 65536, ctypes.byref(got))
        out += buf.raw[:got.value]
        if hr != 0 or not got.value:
            break
    assert out == payload
    st = dragout.STATSTG()
    assert dragout._vcall(stream, 12, ctypes.c_long, [ctypes.POINTER(dragout.STATSTG), ctypes.c_ulong],
                          ctypes.byref(st), 1) == 0
    assert st.cbSize == len(payload)
    assert drag.streams_open == 1
    dragout._release(stream)
    assert drag.streams_open == 0
