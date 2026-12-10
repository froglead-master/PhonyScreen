"""Drag files that are still on the iPhone out of the window into Explorer or any app ("virtual files").

Windows' way for files that don't exist on disk yet: a data object offering ``FileGroupDescriptorW``
(names, sizes, dates) and ``FileContents`` (one IStream per file, read only once dropped). Explorer
then copies them with its own progress dialog, reading each stream; ``Read`` pulls bytes from the
phone as they are asked for. The data object also offers IDataObjectAsyncCapability, so Explorer
copies on its own background thread after the drop instead of freezing its window during the drop.

Everything is plain ctypes COM (pywin32's gateways can't do the async interface or the drag image).
The drag runs on its own thread: ``DoDragDrop`` is modal, and after an async drop that thread keeps
pumping messages, because Explorer's reads come back to the apartment that handed out the streams.
``Read`` may block there while bytes come from the phone; the window thread never waits.

``start_drag(items, image)`` is the one entry point; ``DragItem.open`` returns a reader with
``read(n) -> bytes`` (blocking; b"" at the end), ``size() -> Optional[int]`` and ``close()``.
"""

from __future__ import annotations

import contextlib
import dataclasses
import logging
import sys
import threading
import time
from typing import Any, Callable, Optional, Protocol

log = logging.getLogger("phonyscreen.dragout")

S_OK, S_FALSE = 0, 1
E_NOTIMPL = -2147467263  # 0x80004001
E_NOINTERFACE = -2147467262  # 0x80004002
E_POINTER = -2147467261  # 0x80004003
E_FAIL = -2147467259  # 0x80004005
E_UNEXPECTED = -2147418113  # 0x8000FFFF
DV_E_FORMATETC = -2147221404  # 0x80040064
DV_E_TYMED = -2147221399  # 0x80040069
OLE_E_ADVISENOTSUPPORTED = -2147221501  # 0x80040003
STG_E_INVALIDFUNCTION = -2147287039  # 0x80030001
STG_E_READFAULT = -2147287010  # 0x8003001E
DATA_S_SAMEFORMATETC = 0x00040130
DRAGDROP_S_DROP = 0x00040100
DRAGDROP_S_CANCEL = 0x00040101
DRAGDROP_S_USEDEFAULTCURSORS = 0x00040102

TYMED_HGLOBAL, TYMED_ISTREAM = 1, 4
DVASPECT_CONTENT = 1
DATADIR_GET = 1
DROPEFFECT_NONE, DROPEFFECT_COPY = 0, 1
MK_LBUTTON = 0x0001
FD_ATTRIBUTES, FD_WRITESTIME, FD_FILESIZE, FD_PROGRESSUI, FD_UNICODE = 0x4, 0x20, 0x40, 0x4000, 0x80000000
FILE_ATTRIBUTE_NORMAL = 0x80
ASYNC_IDLE_LIMIT = 30 * 60.0  # an async copy that never ends (Explorer crashed): give the thread back


class Reader(Protocol):
    def read(self, n: int) -> bytes: ...
    def size(self) -> Optional[int]: ...
    def close(self) -> None: ...


@dataclasses.dataclass
class DragItem:
    name: str  # file name only, as it lands in the folder
    open: Callable[[], Reader]  # called on the drag thread when the target starts reading
    size: Optional[int] = None  # bytes if known before reading (shown in Explorer's progress)
    mtime: Optional[float] = None  # unix time, becomes the file's "modified" date


def filetime(unix: float) -> int:
    """Unix seconds -> Windows FILETIME (100 ns ticks since 1601)."""
    return int(unix * 10_000_000) + 116444736000000000


def file_group_descriptor(items: list[DragItem]) -> bytes:
    """FILEGROUPDESCRIPTORW: a count, then one 592-byte FILEDESCRIPTORW per file."""
    import struct
    out = [struct.pack("<I", len(items))]
    for it in items:
        flags = FD_UNICODE | FD_PROGRESSUI | FD_ATTRIBUTES
        ft = 0
        if it.mtime is not None:
            flags |= FD_WRITESTIME
            ft = filetime(it.mtime)
        size = 0
        if it.size is not None:
            flags |= FD_FILESIZE
            size = it.size
        name = safe_name(it.name).encode("utf-16-le")[:259 * 2]
        out.append(struct.pack("<I16s8s8sI8s8sQII520s", flags, b"", b"", b"", FILE_ATTRIBUTE_NORMAL,
                               b"", b"", ft, size >> 32, size & 0xFFFFFFFF, name))
    return b"".join(out)


def safe_name(name: str) -> str:
    """A file name Windows accepts: no path, no reserved characters."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join("_" if c in '<>:"|?*' or ord(c) < 32 else c for c in name).strip(" .")
    return name or "file"


# --------------------------------------------------------------------------------------- ctypes COM

_ole32 = _shell32 = _kernel32 = _user32 = _gdi32 = None
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    HRESULT = ctypes.c_long

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

        @classmethod
        def parse(cls, text: str) -> "GUID":
            import uuid
            u = uuid.UUID(text)
            return cls.from_buffer_copy(u.bytes_le)

        def __eq__(self, other: object) -> bool:
            return isinstance(other, GUID) and bytes(self) == bytes(other)

        __hash__ = None  # type: ignore[assignment]

    class FORMATETC(ctypes.Structure):
        _fields_ = [("cfFormat", wintypes.WORD), ("ptd", ctypes.c_void_p), ("dwAspect", wintypes.DWORD),
                    ("lindex", wintypes.LONG), ("tymed", wintypes.DWORD)]

    class STGMEDIUM(ctypes.Structure):
        _fields_ = [("tymed", wintypes.DWORD), ("data", ctypes.c_void_p), ("pUnkForRelease", ctypes.c_void_p)]

    class STATSTG(ctypes.Structure):
        _fields_ = [("pwcsName", ctypes.c_void_p), ("type", wintypes.DWORD), ("cbSize", ctypes.c_uint64),
                    ("mtime", ctypes.c_uint64), ("ctime", ctypes.c_uint64), ("atime", ctypes.c_uint64),
                    ("grfMode", wintypes.DWORD), ("grfLocksSupported", wintypes.DWORD), ("clsid", GUID),
                    ("grfStateBits", wintypes.DWORD), ("reserved", wintypes.DWORD)]

    class SHDRAGIMAGE(ctypes.Structure):
        _fields_ = [("sizeDragImage", wintypes.SIZE), ("ptOffset", wintypes.POINT),
                    ("hbmpDragImage", wintypes.HBITMAP), ("crColorKey", wintypes.DWORD)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                    ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    IID_IUnknown = GUID.parse("00000000-0000-0000-C000-000000000046")
    IID_IDataObject = GUID.parse("0000010e-0000-0000-C000-000000000046")
    IID_IDropSource = GUID.parse("00000121-0000-0000-C000-000000000046")
    IID_IStream = GUID.parse("0000000c-0000-0000-C000-000000000046")
    IID_ISequentialStream = GUID.parse("0c733a30-2a1c-11ce-ade5-00aa0044773d")
    IID_IDataObjectAsyncCapability = GUID.parse("3D8B0590-F691-11d2-8EA9-006097DF5BD4")
    CLSID_DragDropHelper = GUID.parse("4657278A-411B-11d2-839A-00C04FD918D0")
    IID_IDragSourceHelper = GUID.parse("DE5BF786-477A-11D2-839D-00C04FD918D0")

    P = ctypes.c_void_p
    PGUID = ctypes.POINTER(GUID)
    PP = ctypes.POINTER(ctypes.c_void_p)
    QI_T = ctypes.WINFUNCTYPE(HRESULT, P, PGUID, PP)
    REF_T = ctypes.WINFUNCTYPE(wintypes.ULONG, P)

    with contextlib.suppress(OSError):
        _ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        _user32 = ctypes.WinDLL("user32", use_last_error=True)
        _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        _ole32.OleInitialize.argtypes = [P]
        _ole32.OleInitialize.restype = HRESULT
        _ole32.OleUninitialize.argtypes = []
        _ole32.OleUninitialize.restype = None
        _ole32.DoDragDrop.argtypes = [P, P, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        _ole32.DoDragDrop.restype = HRESULT
        _ole32.ReleaseStgMedium.argtypes = [ctypes.POINTER(STGMEDIUM)]
        _ole32.ReleaseStgMedium.restype = None
        _ole32.CoCreateInstance.argtypes = [PGUID, P, wintypes.DWORD, PGUID, PP]
        _ole32.CoCreateInstance.restype = HRESULT
        _shell32.SHCreateStdEnumFmtEtc.argtypes = [wintypes.UINT, ctypes.POINTER(FORMATETC), PP]
        _shell32.SHCreateStdEnumFmtEtc.restype = HRESULT
        _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        _kernel32.GlobalLock.restype = P
        _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        _kernel32.GlobalUnlock.restype = wintypes.BOOL
        _kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
        _kernel32.GlobalSize.restype = ctypes.c_size_t
        _kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
        _kernel32.GlobalFree.restype = wintypes.HGLOBAL
        _kernel32.GetCurrentThreadId.argtypes = []
        _kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        _user32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
        _user32.RegisterClipboardFormatW.restype = wintypes.UINT
        _user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        _user32.GetMessageW.restype = wintypes.BOOL
        _user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT,
                                         wintypes.UINT]
        _user32.PeekMessageW.restype = wintypes.BOOL
        _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        _user32.TranslateMessage.restype = wintypes.BOOL
        _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        _user32.DispatchMessageW.restype = wintypes.LPARAM
        _user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        _user32.PostThreadMessageW.restype = wintypes.BOOL
        _user32.MsgWaitForMultipleObjects.argtypes = [wintypes.DWORD, P, wintypes.BOOL, wintypes.DWORD,
                                                      wintypes.DWORD]
        _user32.MsgWaitForMultipleObjects.restype = wintypes.DWORD
        _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        _user32.AttachThreadInput.restype = wintypes.BOOL
        _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        _user32.ReleaseCapture.argtypes = []
        _user32.ReleaseCapture.restype = wintypes.BOOL
        _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        _user32.GetAsyncKeyState.restype = ctypes.c_short
        _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        _user32.GetSystemMetrics.restype = ctypes.c_int
        _gdi32.CreateDIBSection.argtypes = [wintypes.HDC, P, wintypes.UINT, PP, wintypes.HANDLE, wintypes.DWORD]
        _gdi32.CreateDIBSection.restype = wintypes.HBITMAP
        _gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        _gdi32.DeleteObject.restype = wintypes.BOOL


def available() -> bool:
    return _ole32 is not None


def _hglobal(data: bytes) -> int:
    h = _kernel32.GlobalAlloc(0x0002, max(1, len(data)))  # GMEM_MOVEABLE
    if not h:
        raise MemoryError("GlobalAlloc")
    p = _kernel32.GlobalLock(h)
    ctypes.memmove(p, data, len(data))
    _kernel32.GlobalUnlock(h)
    return h


def _hglobal_bytes(h: int) -> bytes:
    n = _kernel32.GlobalSize(h)
    p = _kernel32.GlobalLock(h)
    if not p:
        return b""
    try:
        return ctypes.string_at(p, n)
    finally:
        _kernel32.GlobalUnlock(h)


def _vcall(ptr: int, index: int, restype: Any, argtypes: list, *args: Any) -> Any:
    """Call method ``index`` of the COM interface at ``ptr``."""
    vtbl = ctypes.cast(ctypes.c_void_p.from_address(ptr).value, ctypes.POINTER(ctypes.c_void_p))
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])
    return fn(ptr, *args)


def _release(ptr: Optional[int]) -> None:
    if ptr:
        _vcall(ptr, 2, wintypes.ULONG, [])


class _ComObject:
    """A COM object made in Python: one interface struct (a pointer to a vtable) per interface.

    Interface structs are ctypes arrays of one pointer; their address is the interface pointer handed
    out. ``_live`` keeps every object alive while COM holds a reference."""

    _live: dict[int, "_ComObject"] = {}
    _lock = threading.Lock()

    def __init__(self, interfaces: list[tuple[list["GUID"], list[Any]]]):
        self._refs = 0
        self._vtables = []  # keep the ctypes callbacks and arrays alive
        self._ifaces: list[tuple[list[GUID], Any]] = []
        for iids, methods in interfaces:
            funcs = [QI_T(self._qi), REF_T(self._addref), REF_T(self._release)] + methods
            vt = (ctypes.c_void_p * len(funcs))(*[ctypes.cast(f, ctypes.c_void_p) for f in funcs])
            box = (ctypes.c_void_p * 1)(ctypes.addressof(vt))
            self._vtables.append((funcs, vt))
            self._ifaces.append((iids, box))

    def ptr(self, i: int = 0) -> int:
        return ctypes.addressof(self._ifaces[i][1])

    def new_ref(self, i: int = 0) -> int:
        """The interface pointer with one reference for the caller."""
        self._addref(None)
        return self.ptr(i)

    def _qi(self, this: int, riid: Any, out: Any) -> int:
        try:
            if not out:
                return E_POINTER
            want = riid.contents
            for i, (iids, _box) in enumerate(self._ifaces):
                if want == IID_IUnknown and i == 0 or any(want == g for g in iids):
                    out[0] = self.new_ref(i)
                    return S_OK
            out[0] = None
            return E_NOINTERFACE
        except Exception:
            log.exception("QueryInterface")
            return E_FAIL

    def _addref(self, this: Any) -> int:
        with self._lock:
            self._refs += 1
            if self._refs == 1:
                _ComObject._live[id(self)] = self
            return self._refs

    def _release(self, this: Any) -> int:
        with self._lock:
            self._refs -= 1
            n = self._refs
            if n <= 0:
                _ComObject._live.pop(id(self), None)
        if n <= 0:
            self.on_final_release()
        return max(n, 0)

    def on_final_release(self) -> None:
        pass


def _hr(fn: Callable[..., int]) -> Callable[..., int]:
    """Callbacks must never raise into COM."""
    def wrapper(*a: Any) -> int:
        try:
            return fn(*a)
        except Exception:
            log.exception("drag callback %s", fn.__name__)
            return E_FAIL
    wrapper.__name__ = fn.__name__
    return wrapper


class _Stream(_ComObject):
    """A read-only IStream over one phone file. Explorer reads it from start to end."""

    def __init__(self, item: DragItem, on_done: Callable[[], None]):
        T = ctypes.WINFUNCTYPE
        U = wintypes.ULONG
        methods = [
            T(HRESULT, P, P, U, ctypes.POINTER(U))(_hr(self.Read)),
            T(HRESULT, P, P, U, ctypes.POINTER(U))(_hr(self.Write)),
            T(HRESULT, P, ctypes.c_int64, wintypes.DWORD, ctypes.POINTER(ctypes.c_uint64))(_hr(self.Seek)),
            T(HRESULT, P, ctypes.c_uint64)(lambda *a: STG_E_INVALIDFUNCTION),  # SetSize
            T(HRESULT, P, P, ctypes.c_uint64, P, P)(lambda *a: E_NOTIMPL),  # CopyTo
            T(HRESULT, P, wintypes.DWORD)(lambda *a: S_OK),  # Commit
            T(HRESULT, P)(lambda *a: E_NOTIMPL),  # Revert
            T(HRESULT, P, ctypes.c_uint64, ctypes.c_uint64, wintypes.DWORD)(lambda *a: STG_E_INVALIDFUNCTION),
            T(HRESULT, P, ctypes.c_uint64, ctypes.c_uint64, wintypes.DWORD)(lambda *a: STG_E_INVALIDFUNCTION),
            T(HRESULT, P, ctypes.POINTER(STATSTG), wintypes.DWORD)(_hr(self.Stat)),
            T(HRESULT, P, PP)(lambda *a: E_NOTIMPL),  # Clone
        ]
        super().__init__([([IID_IStream, IID_ISequentialStream], methods)])
        self.item = item
        self.reader: Optional[Reader] = None
        self.pos = 0
        self.failed = False
        self.on_done = on_done

    def _open(self) -> Reader:
        if self.reader is None:
            self.reader = self.item.open()
        return self.reader

    def Read(self, this: Any, buf: int, cb: int, pread: Any) -> int:
        if self.failed:
            return STG_E_READFAULT
        try:
            data = self._open().read(cb) if cb else b""
        except Exception as e:
            log.warning("drag: reading %s failed at %d: %s", self.item.name, self.pos, e)
            self.failed = True
            return STG_E_READFAULT
        n = len(data)
        if n:
            ctypes.memmove(buf, data, n)
        self.pos += n
        if pread:
            pread[0] = n
        return S_OK if n == cb else S_FALSE

    def Write(self, this: Any, buf: Any, cb: int, pwritten: Any) -> int:
        return STG_E_INVALIDFUNCTION

    def Seek(self, this: Any, move: int, origin: int, newpos: Any) -> int:
        # Readers stream forward only: allow asking where we are and seeking to where we already are
        target = {0: move, 1: self.pos + move}.get(origin)
        if origin == 2:
            size = self._size()
            target = None if size is None else size + move
        if target != self.pos:
            return STG_E_INVALIDFUNCTION
        if newpos:
            newpos[0] = self.pos
        return S_OK

    def _size(self) -> Optional[int]:
        if self.item.size is not None:
            return self.item.size
        try:
            return self._open().size()
        except Exception as e:
            log.warning("drag: size of %s failed: %s", self.item.name, e)
            return None

    def Stat(self, this: Any, st: Any, flag: int) -> int:
        ctypes.memset(st, 0, ctypes.sizeof(STATSTG))
        s = st.contents
        s.type = 2  # STGTY_STREAM
        size = self._size()
        s.cbSize = size or 0
        if self.item.mtime is not None:
            s.mtime = s.ctime = s.atime = filetime(self.item.mtime)
        return S_OK

    def on_final_release(self) -> None:
        r, self.reader = self.reader, None
        if r is not None:
            with contextlib.suppress(Exception):
                r.close()
        self.on_done()


class _DataObject(_ComObject):
    def __init__(self, items: list[DragItem], drag: "Drag"):
        T = ctypes.WINFUNCTYPE
        PF = ctypes.POINTER(FORMATETC)
        PM = ctypes.POINTER(STGMEDIUM)
        data_methods = [
            T(HRESULT, P, PF, PM)(_hr(self.GetData)),
            T(HRESULT, P, PF, PM)(lambda *a: E_NOTIMPL),  # GetDataHere
            T(HRESULT, P, PF)(_hr(self.QueryGetData)),
            T(HRESULT, P, PF, PF)(_hr(self.GetCanonicalFormatEtc)),
            T(HRESULT, P, PF, PM, wintypes.BOOL)(_hr(self.SetData)),
            T(HRESULT, P, wintypes.DWORD, PP)(_hr(self.EnumFormatEtc)),
            T(HRESULT, P, PF, wintypes.DWORD, P, P)(lambda *a: OLE_E_ADVISENOTSUPPORTED),
            T(HRESULT, P, wintypes.DWORD)(lambda *a: OLE_E_ADVISENOTSUPPORTED),
            T(HRESULT, P, PP)(lambda *a: OLE_E_ADVISENOTSUPPORTED),
        ]
        B = wintypes.BOOL
        async_methods = [
            T(HRESULT, P, B)(_hr(self.SetAsyncMode)),
            T(HRESULT, P, ctypes.POINTER(B))(_hr(self.GetAsyncMode)),
            T(HRESULT, P, P)(_hr(self.StartOperation)),
            T(HRESULT, P, ctypes.POINTER(B))(_hr(self.InOperation)),
            T(HRESULT, P, HRESULT, P, wintypes.DWORD)(_hr(self.EndOperation)),
        ]
        super().__init__([([IID_IDataObject], data_methods), ([IID_IDataObjectAsyncCapability], async_methods)])
        self.items = items
        self.drag = drag
        self.cf_descriptor = _user32.RegisterClipboardFormatW("FileGroupDescriptorW")
        self.cf_contents = _user32.RegisterClipboardFormatW("FileContents")
        self.cf_effect = _user32.RegisterClipboardFormatW("Preferred DropEffect")
        self.stored: dict[int, bytes] = {}  # formats the drop target / drag image helper set on us
        self.async_mode = True
        self.in_op = False

    def _formats(self) -> list[tuple[int, int, int]]:
        own = [(self.cf_descriptor, -1, TYMED_HGLOBAL), (self.cf_effect, -1, TYMED_HGLOBAL)]
        own += [(self.cf_contents, i, TYMED_ISTREAM) for i in range(len(self.items))]
        return own + [(cf, -1, TYMED_HGLOBAL) for cf in self.stored]

    def GetData(self, this: Any, pfe: Any, pmed: Any) -> int:
        fe = pfe.contents
        med = pmed.contents
        med.pUnkForRelease = None
        if fe.cfFormat == self.cf_contents:
            if not fe.tymed & TYMED_ISTREAM:
                return DV_E_TYMED
            i = fe.lindex if fe.lindex >= 0 else 0
            if i >= len(self.items):
                return DV_E_FORMATETC
            stream = _Stream(self.items[i], self.drag.stream_done)
            self.drag.stream_opened()
            med.tymed = TYMED_ISTREAM
            med.data = stream.new_ref()
            return S_OK
        if not fe.tymed & TYMED_HGLOBAL:
            return DV_E_TYMED
        if fe.cfFormat == self.cf_descriptor:
            data = file_group_descriptor(self.items)
        elif fe.cfFormat == self.cf_effect:
            data = DROPEFFECT_COPY.to_bytes(4, "little")
        elif fe.cfFormat in self.stored:
            data = self.stored[fe.cfFormat]
        else:
            return DV_E_FORMATETC
        med.tymed = TYMED_HGLOBAL
        med.data = _hglobal(data)
        return S_OK

    def QueryGetData(self, this: Any, pfe: Any) -> int:
        fe = pfe.contents
        for cf, _i, tymed in self._formats():
            if cf == fe.cfFormat:
                return S_OK if fe.tymed & tymed else DV_E_TYMED
        return DV_E_FORMATETC

    def GetCanonicalFormatEtc(self, this: Any, pin: Any, pout: Any) -> int:
        if pout:
            pout.contents.ptd = None
        return DATA_S_SAMEFORMATETC

    def SetData(self, this: Any, pfe: Any, pmed: Any, release: int) -> int:
        fe, med = pfe.contents, pmed.contents
        if med.tymed != TYMED_HGLOBAL or not med.data:
            return E_NOTIMPL
        self.stored[fe.cfFormat] = _hglobal_bytes(med.data)
        if release:
            _ole32.ReleaseStgMedium(pmed)
        return S_OK

    def EnumFormatEtc(self, this: Any, direction: int, out: Any) -> int:
        if direction != DATADIR_GET:
            return E_NOTIMPL
        fmts = self._formats()
        arr = (FORMATETC * len(fmts))()
        for k, (cf, idx, tymed) in enumerate(fmts):
            arr[k].cfFormat, arr[k].ptd, arr[k].dwAspect, arr[k].lindex, arr[k].tymed = cf, None, \
                DVASPECT_CONTENT, idx, tymed
        return _shell32.SHCreateStdEnumFmtEtc(len(fmts), arr, out)

    # IDataObjectAsyncCapability: Explorer copies on its own thread after the drop
    def SetAsyncMode(self, this: Any, on: int) -> int:
        self.async_mode = bool(on)
        return S_OK

    def GetAsyncMode(self, this: Any, out: Any) -> int:
        out[0] = 1 if self.async_mode else 0
        return S_OK

    def StartOperation(self, this: Any, bind: Any) -> int:
        self.in_op = True
        self.drag.async_started()
        return S_OK

    def InOperation(self, this: Any, out: Any) -> int:
        out[0] = 1 if self.in_op else 0
        return S_OK

    def EndOperation(self, this: Any, hr: int, bind: Any, effect: int) -> int:
        self.in_op = False
        self.drag.async_ended(hr)
        return S_OK


class _DropSource(_ComObject):
    def __init__(self) -> None:
        T = ctypes.WINFUNCTYPE
        methods = [T(HRESULT, P, wintypes.BOOL, wintypes.DWORD)(self.QueryContinueDrag),
                   T(HRESULT, P, wintypes.DWORD)(lambda *a: DRAGDROP_S_USEDEFAULTCURSORS)]
        super().__init__([([IID_IDropSource], methods)])

    def QueryContinueDrag(self, this: Any, escape: int, keys: int) -> int:
        if escape:
            return DRAGDROP_S_CANCEL
        # the button state from the key mask, and the real one: the drag thread doesn't own the press
        down = keys & MK_LBUTTON or _user32.GetAsyncKeyState(_left_button()) & 0x8000
        return S_OK if down else DRAGDROP_S_DROP


def _left_button() -> int:
    return 0x02 if _user32.GetSystemMetrics(23) else 0x01  # SM_SWAPBUTTON -> VK_RBUTTON / VK_LBUTTON


def _drag_bitmap(image: tuple[int, int, bytes]) -> int:
    """A 32-bit premultiplied DIB from (w, h, BGRA rows top to bottom)."""
    w, h, bgra = image
    bih = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    bits = ctypes.c_void_p()
    hbmp = _gdi32.CreateDIBSection(None, ctypes.byref(bih), 0, ctypes.byref(bits), None, 0)
    if not hbmp:
        return 0
    ctypes.memmove(bits, bgra, min(len(bgra), w * h * 4))
    return hbmp


def _set_drag_image(data_obj: _DataObject, image: tuple[int, int, bytes], offset: tuple[int, int]) -> None:
    helper = ctypes.c_void_p()
    hr = _ole32.CoCreateInstance(ctypes.byref(CLSID_DragDropHelper), None, 1, ctypes.byref(IID_IDragSourceHelper),
                                 ctypes.byref(helper))
    if hr != S_OK or not helper.value:
        return
    try:
        hbmp = _drag_bitmap(image)
        if not hbmp:
            return
        sdi = SHDRAGIMAGE(wintypes.SIZE(image[0], image[1]), wintypes.POINT(*offset), hbmp, 0xFFFFFFFF)
        hr = _vcall(helper.value, 3, HRESULT, [ctypes.POINTER(SHDRAGIMAGE), ctypes.c_void_p], ctypes.byref(sdi),
                    data_obj.ptr(0))
        if hr != S_OK:  # on success the helper owns the bitmap
            _gdi32.DeleteObject(hbmp)
    finally:
        _release(helper.value)


class Drag:
    """One drag, on its own thread. ``result`` once finished: "copied", "cancelled" or "failed"."""

    def __init__(self, items: list[DragItem], image: Optional[tuple[int, int, bytes]],
                 offset: tuple[int, int], window_thread: Optional[int],
                 on_finish: Optional[Callable[["Drag"], None]]):
        self.items = items
        self.image = image
        self.offset = offset
        self.window_thread = window_thread
        self.on_finish = on_finish
        self.result: Optional[str] = None
        self.effect = DROPEFFECT_NONE
        self.thread_id = 0
        self.async_running = False
        self.streams_open = 0
        self.streams_failed = False
        self.finished = threading.Event()
        self._last_activity = time.monotonic()
        self.thread = threading.Thread(target=self._run, name="drag-out", daemon=True)

    # called on the drag thread by the COM objects
    def stream_opened(self) -> None:
        self.streams_open += 1
        self._last_activity = time.monotonic()

    def stream_done(self) -> None:
        self.streams_open -= 1
        self._last_activity = time.monotonic()

    def async_started(self) -> None:
        self.async_running = True

    def async_ended(self, hr: int) -> None:
        self.async_running = False
        if hr < 0:
            self.streams_failed = True
        _user32.PostThreadMessageW(self.thread_id, 0x0012, 0, 0)  # WM_QUIT ends the pump

    def _pump_until_async_done(self) -> None:
        msg = wintypes.MSG()
        while self.async_running:
            r = _user32.MsgWaitForMultipleObjects(0, None, False, 500, 0x04FF)  # QS_ALLINPUT
            while _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                if msg.message == 0x0012:
                    return
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
            if r != 0 and time.monotonic() - self._last_activity > ASYNC_IDLE_LIMIT:
                log.warning("drag: the async copy never ended; giving up")
                return

    def _run(self) -> None:
        self.thread_id = _kernel32.GetCurrentThreadId()
        attached = False
        hr = _ole32.OleInitialize(None)
        try:
            if self.window_thread:
                # share the window thread's input state, so DoDragDrop sees the press that started the drag
                attached = bool(_user32.AttachThreadInput(self.thread_id, self.window_thread, True))
                _user32.ReleaseCapture()
            data_obj = _DataObject(self.items, self)
            source = _DropSource()
            data_ptr, source_ptr = data_obj.new_ref(), source.new_ref()
            try:
                if self.image is not None:
                    with contextlib.suppress(Exception):
                        _set_drag_image(data_obj, self.image, self.offset)
                effect = wintypes.DWORD(0)
                r = _ole32.DoDragDrop(data_ptr, source_ptr, DROPEFFECT_COPY, ctypes.byref(effect))
                if attached:
                    _user32.AttachThreadInput(self.thread_id, self.window_thread, False)
                    attached = False
                self.effect = effect.value
                if r == DRAGDROP_S_DROP and data_obj.in_op:
                    log.info("drag: dropped, copying in the background")
                    self._pump_until_async_done()
                if r == DRAGDROP_S_DROP and effect.value != DROPEFFECT_NONE and not self.streams_failed:
                    self.result = "copied"
                elif r in (DRAGDROP_S_CANCEL, DRAGDROP_S_DROP):
                    self.result = "failed" if self.streams_failed else "cancelled"
                else:
                    log.warning("drag: DoDragDrop returned 0x%08x", r & 0xFFFFFFFF)
                    self.result = "failed"
            finally:
                _release(data_ptr)
                _release(source_ptr)
        except Exception:
            log.exception("drag failed")
            self.result = "failed"
        finally:
            if attached:
                _user32.AttachThreadInput(self.thread_id, self.window_thread, False)
            if hr >= 0:
                _ole32.OleUninitialize()
            log.info("drag of %d file(s): %s", len(self.items), self.result)
            self.finished.set()
            if self.on_finish is not None:
                with contextlib.suppress(Exception):
                    self.on_finish(self)


def window_thread_of(hwnd: Optional[int]) -> Optional[int]:
    if not hwnd or _user32 is None:
        return None
    return _user32.GetWindowThreadProcessId(hwnd, None) or None


def start_drag(items: list[DragItem], image: Optional[tuple[int, int, bytes]] = None,
               offset: tuple[int, int] = (0, 0), hwnd: Optional[int] = None,
               on_finish: Optional[Callable[[Drag], None]] = None) -> Optional[Drag]:
    """Start dragging ``items`` now (the left button must be down). Returns at once; None off Windows.

    ``image``: (width, height, premultiplied BGRA top-down) shown under the pointer at ``offset``.
    ``hwnd``: the window the press happened in (its thread's input state is shared during the drag)."""
    if not available() or not items:
        return None
    drag = Drag(items, image, offset, window_thread_of(hwnd), on_finish)
    drag.thread.start()
    return drag
