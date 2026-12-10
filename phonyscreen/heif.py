"""HEIC pictures (the iPhone's photo format) without another library: the box structure is read here, the
HEVC pictures inside are decoded by FFmpeg through PyAV, which PhonyScreen already ships for the video.

An iPhone HEIC holds a primary item that is a *grid* of 512 x 512 HEVC tiles (cropped to the output size),
a small HEVC thumbnail item ("thmb"), an Exif item ("cdsc"), and properties per item: the HEVC decoder
setup (hvcC), the colour profile (colr: an ICC profile, Display P3 on iPhones), the rotation (irot) and
mirroring (imir) to apply after decoding (the pixels are stored as the sensor saw them).

``Heif.parse(read)`` reads only the header through ``read(offset, size)``; ``thumbnail()`` and
``picture()`` fetch only the bytes of the items they decode. ``to_jpeg`` converts a whole file.
"""

from __future__ import annotations

import dataclasses
import io
import struct
from typing import Any, Callable, Optional

Read = Callable[[int, int], bytes]
HEAD_GUESS = 64 * 1024  # an iPhone HEIC's boxes before the picture data are a few KB


class HeifError(Exception):
    pass


@dataclasses.dataclass
class ItemInfo:
    id: int
    type: str  # hvc1, grid, Exif, mime, ...
    extents: list[tuple[int, int]] = dataclasses.field(default_factory=list)  # (offset, length), file offsets
    construction: int = 0  # 0 = file offsets, 1 = idat
    props: list[int] = dataclasses.field(default_factory=list)  # 1-based indexes into ipco


def _boxes(data: bytes, start: int = 0, end: Optional[int] = None):
    """(type, payload start, box end) for each box in data[start:end]."""
    end = len(data) if end is None else end
    pos = start
    while pos + 8 <= end:
        size, typ = struct.unpack_from(">I4s", data, pos)
        head = 8
        if size == 1:
            if pos + 16 > end:
                return
            size = struct.unpack_from(">Q", data, pos + 8)[0]
            head = 16
        elif size == 0:
            size = end - pos
        if size < head:
            raise HeifError("bad box size")
        yield typ.decode("latin-1"), pos + head, min(pos + size, end)
        pos += size


def _uint(data: bytes, pos: int, n: int) -> int:
    return int.from_bytes(data[pos:pos + n], "big") if n else 0


class Heif:
    def __init__(self, read: Read, meta: bytes, meta_offset: int):
        self.read = read
        self.meta = meta
        self.meta_offset = meta_offset
        self.primary = 0
        self.items: dict[int, ItemInfo] = {}
        self.refs: dict[str, list[tuple[int, list[int]]]] = {}
        self.props: list[tuple[str, bytes]] = []
        self.idat = b""
        self._span: Optional[tuple[int, bytes]] = None  # (file offset, bytes) read ahead for many items
        self._parse_meta()

    @classmethod
    def parse(cls, read: Read) -> "Heif":
        head = read(0, HEAD_GUESS)
        pos = 0
        while pos + 8 <= len(head):
            size, typ = struct.unpack_from(">I4s", head, pos)
            hsize = 8
            if size == 1:
                size, hsize = struct.unpack_from(">Q", head, pos + 8)[0], 16
            if typ == b"ftyp" and pos == 0:
                brands = head[pos + 8:pos + size]
                if not any(b in brands for b in (b"heic", b"heix", b"mif1", b"hevc", b"heim", b"heis")):
                    raise HeifError("not a HEIF file")
            if typ == b"meta":
                if pos + size > len(head):
                    head = head[:pos] + read(pos, size)
                    return cls(read, head[pos + hsize:pos + size], pos + hsize)
                return cls(read, head[pos + hsize:pos + size], pos + hsize)
            if size < 8:
                break
            pos += size
            if pos + 16 > len(head):
                head = head[:pos] + read(pos, HEAD_GUESS)
                if len(head) <= pos:
                    break
        raise HeifError("no meta box")

    # ---- boxes
    def _parse_meta(self) -> None:
        m = self.meta
        # meta is a full box: 4 bytes of version / flags, then boxes
        for typ, s, e in _boxes(m, 4):
            if typ == "pitm":
                self.primary = _uint(m, s + 4, 2 if m[s] == 0 else 4)
            elif typ == "iinf":
                self._iinf(m, s, e)
            elif typ == "iloc":
                self._iloc(m, s, e)
            elif typ == "iref":
                self._iref(m, s, e)
            elif typ == "iprp":
                self._iprp(m, s, e)
            elif typ == "idat":
                self.idat = m[s:e]
        if self.primary not in self.items:
            raise HeifError("no primary picture")

    def _iinf(self, m: bytes, s: int, e: int) -> None:
        ver = m[s]
        first = s + 4 + (2 if ver == 0 else 4)
        for typ, bs, be in _boxes(m, first, e):
            if typ != "infe":
                continue
            v = m[bs]
            if v < 2:
                continue
            p = bs + 4
            iid = _uint(m, p, 2 if v == 2 else 4)
            p += 2 if v == 2 else 4
            p += 2  # protection index
            itype = m[p:p + 4].decode("latin-1")
            self.items.setdefault(iid, ItemInfo(iid, itype)).type = itype

    def _iloc(self, m: bytes, s: int, e: int) -> None:
        ver = m[s]
        p = s + 4
        off_size, len_size = m[p] >> 4, m[p] & 15
        base_size, idx_size = m[p + 1] >> 4, (m[p + 1] & 15) if ver in (1, 2) else 0
        p += 2
        count = _uint(m, p, 2 if ver < 2 else 4)
        p += 2 if ver < 2 else 4
        for _ in range(count):
            iid = _uint(m, p, 2 if ver < 2 else 4)
            p += 2 if ver < 2 else 4
            method = 0
            if ver in (1, 2):
                method = _uint(m, p, 2) & 15
                p += 2
            p += 2  # data reference index
            base = _uint(m, p, base_size)
            p += base_size
            n = _uint(m, p, 2)
            p += 2
            item = self.items.setdefault(iid, ItemInfo(iid, ""))
            item.construction = method
            for _ in range(n):
                p += idx_size
                off = _uint(m, p, off_size)
                p += off_size
                length = _uint(m, p, len_size)
                p += len_size
                item.extents.append((base + off, length))

    def _iref(self, m: bytes, s: int, e: int) -> None:
        ver = m[s]
        w = 2 if ver == 0 else 4
        for typ, bs, be in _boxes(m, s + 4, e):
            src = _uint(m, bs, w)
            n = _uint(m, bs + w, 2)
            dst = [_uint(m, bs + w + 2 + i * w, w) for i in range(n)]
            self.refs.setdefault(typ, []).append((src, dst))

    def _iprp(self, m: bytes, s: int, e: int) -> None:
        for typ, bs, be in _boxes(m, s, e):
            if typ == "ipco":
                self.props = [(t, m[ps:pe]) for t, ps, pe in _boxes(m, bs, be)]
            elif typ == "ipma":
                ver, flags = m[bs], _uint(m, bs + 1, 3)
                p = bs + 4
                n = _uint(m, p, 4)
                p += 4
                for _ in range(n):
                    iid = _uint(m, p, 2 if ver < 1 else 4)
                    p += 2 if ver < 1 else 4
                    k = m[p]
                    p += 1
                    item = self.items.setdefault(iid, ItemInfo(iid, ""))
                    for _ in range(k):
                        if flags & 1:
                            item.props.append(_uint(m, p, 2) & 0x7FFF)
                            p += 2
                        else:
                            item.props.append(m[p] & 0x7F)
                            p += 1

    # ---- items
    def prop(self, item: ItemInfo, typ: str) -> Optional[bytes]:
        for i in item.props:
            if 0 < i <= len(self.props) and self.props[i - 1][0] == typ:
                return self.props[i - 1][1]
        return None

    def data(self, item: ItemInfo) -> bytes:
        if item.construction == 1:
            return b"".join(self.idat[o:o + n] for o, n in item.extents)
        sp = self._span
        if sp is not None and all(sp[0] <= o and o + n <= sp[0] + len(sp[1]) for o, n in item.extents):
            return b"".join(sp[1][o - sp[0]:o - sp[0] + n] for o, n in item.extents)
        return b"".join(self.read(o, n) for o, n in item.extents)

    def read_ahead(self, items: list[ItemInfo], limit: int = 32 << 20) -> None:
        """Fetch the bytes of many items (a grid's tiles) in one read: over the phone each read is a round trip."""
        ext = [(o, n) for it in items if it.construction == 0 for o, n in it.extents]
        if len(ext) < 2:
            return
        lo, hi = min(o for o, _ in ext), max(o + n for o, n in ext)
        if hi - lo <= limit:
            self._span = (lo, self.read(lo, hi - lo))

    def referenced(self, kind: str, to: int) -> list[int]:
        """Items that point at ``to`` with a reference of ``kind`` (thmb, cdsc: thumbnail, Exif)."""
        return [src for src, dst in self.refs.get(kind, []) if to in dst]

    def tiles(self, grid: int) -> list[int]:
        for src, dst in self.refs.get("dimg", []):
            if src == grid:
                return dst
        return []

    def size(self, item: ItemInfo) -> Optional[tuple[int, int]]:
        ispe = self.prop(item, "ispe")
        return struct.unpack_from(">II", ispe, 4) if ispe and len(ispe) >= 12 else None

    def icc(self) -> Optional[bytes]:
        colr = self.prop(self.items[self.primary], "colr")
        if colr and colr[:4] in (b"prof", b"rICC"):
            return colr[4:]
        return None

    def exif(self) -> Optional[bytes]:
        """The Exif block as TIFF bytes (without the HEIF offset field)."""
        for iid in self.referenced("cdsc", self.primary):
            item = self.items.get(iid)
            if item and item.type == "Exif":
                d = self.data(item)
                if len(d) < 4:
                    return None
                skip = struct.unpack_from(">I", d)[0]
                tiff = d[4 + skip:]
                if tiff[:4] in (b"MM\x00*", b"II*\x00"):
                    return tiff
        return None

    # ---- decoding
    def _hevc(self, item: ItemInfo) -> tuple[bytes, int]:
        """hvcC -> Annex B parameter sets, and the NAL length size."""
        hvcc = self.prop(item, "hvcC")
        if not hvcc or len(hvcc) < 23:
            raise HeifError(f"item {item.id} has no HEVC setup")
        length_size = (hvcc[21] & 3) + 1
        out = []
        p = 23
        for _ in range(hvcc[22]):
            p += 1
            n = _uint(hvcc, p, 2)
            p += 2
            for _ in range(n):
                k = _uint(hvcc, p, 2)
                p += 2
                out.append(b"\x00\x00\x00\x01" + hvcc[p:p + k])
                p += k
        return b"".join(out), length_size

    @staticmethod
    def _annexb(data: bytes, length_size: int) -> bytes:
        out, p = [], 0
        while p + length_size <= len(data):
            n = _uint(data, p, length_size)
            p += length_size
            out.append(b"\x00\x00\x00\x01" + data[p:p + n])
            p += n
        return b"".join(out)

    def _decode(self, items: list[ItemInfo]) -> list[Any]:
        """Decode HEVC items (each one picture) -> numpy RGB arrays, in order."""
        import av

        ctx = av.CodecContext.create("hevc", "r")
        frames: list[Any] = []
        for it in items:
            params, ls = self._hevc(it)
            pkt = av.Packet(params + self._annexb(self.data(it), ls))
            frames.extend(ctx.decode(pkt))
        frames.extend(ctx.decode(None))
        if len(frames) != len(items):
            raise HeifError(f"decoded {len(frames)} of {len(items)} pictures")
        return [f.to_ndarray(format="rgb24") for f in frames]

    def _transform(self, item: ItemInfo, rgb: Any) -> Any:
        import numpy as np

        imir = self.prop(item, "imir")
        irot = self.prop(item, "irot")
        # HEIF order: crop, then mirror and rotate in the order the properties are listed
        ops = []
        for i in item.props:
            if 0 < i <= len(self.props) and self.props[i - 1][0] in ("irot", "imir"):
                ops.append(self.props[i - 1])
        if not ops:
            ops = [(t, d) for t, d in (("imir", imir), ("irot", irot)) if d]
        for typ, d in ops:
            if typ == "irot":
                rgb = np.rot90(rgb, d[0] & 3)  # anticlockwise, like irot
            elif typ == "imir":
                rgb = rgb[:, ::-1] if (d[0] & 1) == 0 else rgb[::-1]
        return np.ascontiguousarray(rgb)

    def picture_of(self, item: ItemInfo) -> Any:
        """One item (a picture or a grid of tiles) -> numpy RGB, rotated as it should be shown."""
        import numpy as np

        if item.type == "grid":
            g = self.data(item)
            if len(g) < 8:
                raise HeifError("bad grid")
            wide = g[1] & 1
            rows, cols = g[2] + 1, g[3] + 1
            ow, oh = (struct.unpack_from(">II", g, 4) if wide else struct.unpack_from(">HH", g, 4))
            tile_items = [self.items[t] for t in self.tiles(item.id)]
            if len(tile_items) != rows * cols:
                raise HeifError("grid tiles missing")
            self.read_ahead(tile_items)
            try:
                tiles = self._decode(tile_items)
            finally:
                self._span = None
            th, tw = tiles[0].shape[:2]
            canvas = np.zeros((rows * th, cols * tw, 3), np.uint8)
            for k, t in enumerate(tiles):
                r, c = divmod(k, cols)
                canvas[r * th:r * th + t.shape[0], c * tw:c * tw + t.shape[1]] = t
            rgb = canvas[:oh, :ow]
        elif item.type == "hvc1":
            rgb = self._decode([item])[0]
            sz = self.size(item)
            if sz:
                rgb = rgb[:sz[1], :sz[0]]
        else:
            raise HeifError(f"can't decode a {item.type!r} item")
        return self._transform(item, rgb)

    def picture(self) -> Any:
        return self.picture_of(self.items[self.primary])

    def thumbnail(self) -> Any:
        """The small picture iOS stores with the photo (~320 px), or the full one if there is none."""
        for iid in self.referenced("thmb", self.primary):
            item = self.items.get(iid)
            if item and item.type == "hvc1":
                return self.picture_of(item)
        return self.picture()


def to_jpeg(data: bytes, quality: int = 92) -> bytes:
    """A whole HEIC file -> JPEG bytes, keeping the colour profile and the Exif (orientation reset, as
    the pixels are turned upright here)."""
    from PIL import Image

    h = Heif.parse(lambda o, n: data[o:o + n])
    img = Image.fromarray(h.picture(), "RGB")
    kw: dict[str, Any] = {"quality": quality, "subsampling": 0 if quality >= 95 else 2, "optimize": True}
    icc = h.icc()
    if icc:
        kw["icc_profile"] = icc
    tiff = h.exif()
    if tiff:
        try:
            ex = Image.Exif()
            ex.load(b"Exif\x00\x00" + tiff)
            ex[0x0112] = 1  # upright already
            kw["exif"] = ex.tobytes()
        except Exception:  # noqa: BLE001 - a picture without its Exif beats no picture
            pass
    out = io.BytesIO()
    img.save(out, "JPEG", **kw)
    return out.getvalue()
