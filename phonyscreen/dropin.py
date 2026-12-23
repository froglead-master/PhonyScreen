"""Files dragged over the window (v0.7 R17, guided file drop): "Drop to send to iPhone" while they are over it.

SDL 2 learns of a file only once it's dropped (DragAcceptFiles -> WM_DROPFILES), so PhonyScreen registers
its own OLE drop target (IDropTarget, plain ctypes COM like dragout.py) on a thread of its own: an STA that
pumps messages, where Windows calls DragEnter / DragOver / DragLeave / Drop. With it registered, the drop
comes here instead of SDL's DROPFILE events; ``on_event("drop", paths)`` hands the paths over.

Only for a window without administrator rights (the installed copy, dev runs): Explorer can't reach an
elevated window's OLE drop target (UIPI), and a registered one would also take away the WM_DROPFILES path
that does work there (``winwindow.allow_drops``). An elevated window keeps today's drop, without the hint.

``describe(paths)`` (pure, tested without Windows) says what the hint shows for what's being dragged.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
from dataclasses import dataclass
from typing import Any, Callable, Optional

from phonyscreen import dropfile

log = logging.getLogger("phonyscreen.dropin")


@dataclass
class Hint:
    ok: bool  # can be dropped (folders alone can't)
    title: str
    sub: str


def describe(paths: list[str]) -> Hint:
    """The hint for files being dragged over the window: what happens to them, and up front that the
    iPhone names a file by its type (the pasteboard can't pass a name, docs/FEATURES.md)."""
    files = [p for p in paths if not os.path.isdir(p)]
    if not files:
        return Hint(False, "Folders can't be sent", "Drop files")
    kinds = []
    for p in files:
        name = os.path.basename(p)
        ext = os.path.splitext(name)[1].lower()
        kinds.append("picture" if ext in dropfile.PICTURES or ext in dropfile.CONVERTED
                     else "text" if ext == ".txt" else "file")
    title = "Drop to send to iPhone"
    if all(k == "picture" for k in kinds):
        return Hint(True, title, "Then paste it, such as in a message" if len(files) == 1 else "Then paste them, such as in a message")
    if len(files) == 1 and kinds[0] == "text":
        return Hint(True, title, "Its text, ready to paste")
    if len(files) == 1:
        name = os.path.basename(files[0])
        short = name if len(name) <= 24 else name[:21] + "…"
        keep = f"not “{short}”".replace(" ", " ")  # (no-break spaces: the name stays on one line)
        return Hint(True, title, f"The iPhone names it by its type, {keep}")
    return Hint(True, title, "The iPhone names each file by its type")


# --------------------------------------------------------------------------------------- ctypes COM
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    from phonyscreen import dragout as _d

    IID_IDropTarget = _d.GUID.parse("00000122-0000-0000-C000-000000000046")
    CF_HDROP = 15
    DRAGDROP_E_ALREADYREGISTERED = -2147221247  # 0x80040101
    WM_QUIT = 0x0012

    _ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _ole32.RegisterDragDrop.argtypes = [wintypes.HWND, ctypes.c_void_p]
    _ole32.RegisterDragDrop.restype = ctypes.c_long
    _ole32.RevokeDragDrop.argtypes = [wintypes.HWND]
    _ole32.RevokeDragDrop.restype = ctypes.c_long
    _shell32.DragQueryFileW.argtypes = [ctypes.c_void_p, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    _shell32.DragQueryFileW.restype = wintypes.UINT

    def _paths(data_obj: int) -> list[str]:
        """The CF_HDROP file list of a data object; [] if it has none (a link, text, a phone photo)."""
        fmt = _d.FORMATETC(CF_HDROP, None, _d.DVASPECT_CONTENT, -1, _d.TYMED_HGLOBAL)
        med = _d.STGMEDIUM()
        hr = _d._vcall(data_obj, 3, ctypes.c_long, [ctypes.POINTER(_d.FORMATETC), ctypes.POINTER(_d.STGMEDIUM)],
                       ctypes.byref(fmt), ctypes.byref(med))  # IDataObject::GetData
        if hr != 0 or not med.data:
            return []
        try:
            p = _d._kernel32.GlobalLock(med.data)
            if not p:
                return []
            try:
                n = _shell32.DragQueryFileW(p, 0xFFFFFFFF, None, 0)
                out = []
                for i in range(n):
                    size = _shell32.DragQueryFileW(p, i, None, 0) + 1
                    buf = ctypes.create_unicode_buffer(size)
                    _shell32.DragQueryFileW(p, i, buf, size)
                    out.append(buf.value)
                return out
            finally:
                _d._kernel32.GlobalUnlock(med.data)
        finally:
            _d._ole32.ReleaseStgMedium(ctypes.byref(med))

    class _DropTarget(_d._ComObject):
        """IDropTarget: QueryInterface, AddRef, Release, DragEnter, DragOver, DragLeave, Drop. POINTL comes
        by value (8 bytes in one register on x64 and Arm64): taken as an int64."""

        def __init__(self, on_event: Callable[[str, Any], None]) -> None:
            T = ctypes.WINFUNCTYPE
            PDW = ctypes.POINTER(wintypes.DWORD)
            methods = [T(ctypes.c_long, _d.P, _d.P, wintypes.DWORD, ctypes.c_int64, PDW)(_d._hr(self.DragEnter)),
                       T(ctypes.c_long, _d.P, wintypes.DWORD, ctypes.c_int64, PDW)(_d._hr(self.DragOver)),
                       T(ctypes.c_long, _d.P)(_d._hr(self.DragLeave)),
                       T(ctypes.c_long, _d.P, _d.P, wintypes.DWORD, ctypes.c_int64, PDW)(_d._hr(self.Drop))]
            super().__init__([([IID_IDropTarget], methods)])
            self.on_event = on_event
            self.accept = False

        def DragEnter(self, this: Any, data_obj: int, keys: int, pt: int, effect: Any) -> int:
            paths = _paths(data_obj) if data_obj else []
            hint = describe(paths) if paths else None
            self.accept = bool(hint and hint.ok)
            effect[0] = _d.DROPEFFECT_COPY if self.accept else _d.DROPEFFECT_NONE
            if hint is not None:
                self.on_event("enter", hint)
            return _d.S_OK

        def DragOver(self, this: Any, keys: int, pt: int, effect: Any) -> int:
            effect[0] = _d.DROPEFFECT_COPY if self.accept else _d.DROPEFFECT_NONE
            return _d.S_OK

        def DragLeave(self, this: Any) -> int:
            self.on_event("leave", None)
            return _d.S_OK

        def Drop(self, this: Any, data_obj: int, keys: int, pt: int, effect: Any) -> int:
            paths = _paths(data_obj) if data_obj and self.accept else []
            effect[0] = _d.DROPEFFECT_COPY if paths else _d.DROPEFFECT_NONE
            self.on_event("drop", paths)  # (empty: the hint goes away)
            return _d.S_OK


class DropTargetThread:
    """Registers the drop target for ``hwnd`` on its own STA thread. ``on_event(kind, value)``: "enter"
    (a Hint), "leave", "drop" (paths); called on that thread."""

    def __init__(self, hwnd: int, on_event: Callable[[str, Any], None]) -> None:
        self.hwnd = hwnd
        self.on_event = on_event
        self.ok = False
        self.thread_id = 0
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="drop-in")

    def start(self, timeout: float = 3.0) -> bool:
        self._thread.start()
        self._ready.wait(timeout)
        return self.ok

    def stop(self) -> None:
        if self.thread_id and sys.platform == "win32":
            _d._user32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)
        self._thread.join(timeout=2.0)

    def _run(self) -> None:
        target: Optional[Any] = None
        try:
            if sys.platform != "win32":
                raise OSError("not Windows")
            hr = _d._ole32.OleInitialize(None)
            if hr < 0:
                raise OSError(f"OleInitialize 0x{hr & 0xFFFFFFFF:08X}")
            self.thread_id = _d._kernel32.GetCurrentThreadId()
            target = _DropTarget(self.on_event)
            hr = _ole32.RegisterDragDrop(self.hwnd, target.new_ref())
            if hr != 0:
                raise OSError(f"RegisterDragDrop 0x{hr & 0xFFFFFFFF:08X}")
            self.ok = True
            log.info("files dragged over the window: hint on")
        except Exception as e:  # noqa: BLE001 - the plain drop (SDL's) still works
            log.info("files dragged over the window: no hint (%s)", e)
            self._ready.set()
            return
        self._ready.set()
        msg = wintypes.MSG()
        while _d._user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            _d._user32.TranslateMessage(ctypes.byref(msg))
            _d._user32.DispatchMessageW(ctypes.byref(msg))
        _ole32.RevokeDragDrop(self.hwnd)
        _d._ole32.OleUninitialize()
