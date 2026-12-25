"""PhonyScreen started while it's already open: that window is shown, as by a click on the tray icon (0.9.2, owner 2026-12-25).

Until 0.9.1 every start closed the open copy and connected again (~10 s, the iPhone locked on the way). Now a plain start asks the
open copy first, through its tray's hidden window. Only when that is the same copy of the same version, says that it's fine, and is
then really on screen does the new start end. Anything else, anything unclear: the new start takes over, as before (``instances``).

What can be asked is a number, one of three (``ASK``, ``SHOW``, ``CLOSE``), and the answer is a number too: no text, path or command
from outside is ever taken, and what comes with the message is ignored. ``SHOW`` is the tray icon's click, Windows Hello included;
``CLOSE`` is WM_CLOSE. A copy running as administrator lets this one message through from programs without those rights
(``ChangeWindowMessageFilterEx``: Windows blocks it otherwise, WM_CLOSE too).

Only the standard library: this runs before anything heavy is loaded.
"""

from __future__ import annotations

import ctypes
import logging
import os
import sys
import threading
import time
import zlib
from ctypes import wintypes as wt
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional

from phonyscreen import __version__

logger = logging.getLogger("phonyscreen.secondstart")

MESSAGE = "PhonyScreen.SecondStart"
TRAY_CLASS = "PhonyScreenTray"  # the tray's hidden window (tray.py)
ASK, SHOW, CLOSE = 1, 2, 3
WAIT, FINE, STUCK, LEAVING = 1, 2, 3, 4  # the open copy's state. WAIT: its window hasn't answered yet
KNOWN = 0x51  # in every answer's top byte: a window that doesn't know the question says 0
SHOWN, ADMIN = 1, 2  # flags: its window is on screen; it runs as administrator
FRESH = 1.0  # s an answer of the window counts: older, it's asked again (it may hang by now)
NOT_YET = 0.2  # ... when it said that it isn't on screen: it may be on its way (the animation out of the tray)
STUCK_AFTER = 30.0  # s without a connection: whoever starts PhonyScreen again wants it to work again
PATIENCE = 3.0  # s for the window's answer, and again for it to be on screen
LOGIN = "--login"  # the start with Windows (autostart.py): an open copy is left as it is
BY_UPDATER = "PHONYSCREEN_STARTED_BY_UPDATER"  # set by the update helper (updater.py)
JUST_INSTALLED, JUST = "just-installed", 120.0  # left next to the exe by every setup, and the s in which a start counts as its own
hung = False  # the open copy's window didn't answer: closing it by asking gets less time (instances.take_over)


def copy_id() -> int:
    """Which copy this is, as a number: its folder. (The version goes beside it.)"""
    where = sys.executable if getattr(sys, "frozen", False) else str(Path(__file__).resolve().parent)
    return zlib.crc32(os.path.normcase(os.path.realpath(where)).encode("utf-8"))


def version_number(version: str = __version__) -> int:
    parts = [int(p) if p.isdigit() else 0 for p in (version.split(".") + ["0", "0"])[:3]]
    return min(parts[0], 15) << 12 | min(parts[1], 63) << 6 | min(parts[2], 63)


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001 - not Windows
        return False


class Answer(NamedTuple):
    state: int
    shown: bool
    admin: bool
    version: int
    copy: int

    def pack(self) -> int:
        return (KNOWN << 56 | self.state << 52 | (SHOWN * self.shown | ADMIN * self.admin) << 48 | self.version << 32 | self.copy)

    @staticmethod
    def unpack(n: int) -> Optional["Answer"]:
        if n >> 56 != KNOWN:
            return None
        return Answer(n >> 52 & 15, bool(n >> 48 & SHOWN), bool(n >> 48 & ADMIN), n >> 32 & 0xFFFF, n & 0xFFFFFFFF)

    @property
    def version_text(self) -> str:
        return f"{self.version >> 12}.{self.version >> 6 & 63}.{self.version & 63}"


def _user32() -> Any:
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.RegisterWindowMessageW.argtypes, u.RegisterWindowMessageW.restype = [wt.LPCWSTR], wt.UINT
    u.ChangeWindowMessageFilterEx.argtypes = [wt.HWND, wt.UINT, wt.DWORD, ctypes.c_void_p]
    u.ChangeWindowMessageFilterEx.restype = wt.BOOL
    u.FindWindowExW.argtypes, u.FindWindowExW.restype = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR], wt.HWND
    u.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM, wt.UINT, wt.UINT, ctypes.POINTER(ctypes.c_size_t)]
    u.SendMessageTimeoutW.restype = ctypes.c_ssize_t
    u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    u.AllowSetForegroundWindow.argtypes, u.AllowSetForegroundWindow.restype = [wt.DWORD], wt.BOOL
    u.GetForegroundWindow.restype = wt.HWND
    return u


# -- the open copy ------------------------------------------------------------------------------------
class Door:
    """The open copy's side. ``answer`` runs on the tray's thread, ``tell`` on the window's: the state comes from the window's own
    loop, because the tray still answers while the window hangs."""

    def __init__(self, post: Callable[[str], None]) -> None:
        self.post = post  # into the window's loop: "asked", "show" (the tray icon's), "close"
        self.leaving = False  # the window's loop has ended: a new start waits for us to be gone
        self.message = 0
        self._admin = is_admin()
        self._lock = threading.Lock()
        self._told: Optional[tuple[float, int, bool]] = None  # when, state, on screen
        self._asked_t = 0.0

    def open(self, hwnd: int) -> None:
        """The tray's window is there: this one message may reach it, also from a program with fewer rights."""
        u = _user32()
        self.message = u.RegisterWindowMessageW(MESSAGE)
        if self.message and not u.ChangeWindowMessageFilterEx(hwnd, self.message, 1, None):  # MSGFLT_ALLOW
            logger.info("second start: Windows doesn't let the question through (%d)", ctypes.get_last_error())

    def tell(self, state: int, shown: bool) -> None:
        with self._lock:
            self._told = (time.monotonic(), state, shown)

    def answer(self, what: int) -> int:
        with self._lock:
            told = self._told
            if told is not None and time.monotonic() - told[0] > (NOT_YET if what == ASK and not told[2] else FRESH):
                told = None
            if what in (SHOW, CLOSE):
                self._told, self._asked_t = None, 0.0  # what follows is asked anew
        state, shown = (LEAVING, False) if self.leaving else told[1:] if told is not None else (WAIT, False)
        if what == ASK:
            if state == WAIT and time.monotonic() - self._asked_t > 0.2:  # (a window that hangs isn't asked over and over)
                self._asked_t = time.monotonic()
                self.post("asked")
        elif what == SHOW:
            if state == FINE:
                logger.info("second start: this window is shown")
                self.post("show")
        elif what == CLOSE:
            logger.info("second start: asked to close")
            self.post("close")
        else:
            return 0
        return Answer(state, shown, self._admin, version_number(), copy_id()).pack()


# -- the new start ------------------------------------------------------------------------------------
def tray_windows() -> list[int]:
    u, found, hwnd = _user32(), [], None
    while len(found) < 8:
        hwnd = u.FindWindowExW(None, hwnd, TRAY_CLASS, None)
        if not hwnd:
            break
        found.append(hwnd)
    return found


def send(hwnd: int, what: int, seconds: float = 1.0) -> Optional[int]:
    """The answer's number; None: no answer in time. 0: it doesn't know the question, or Windows keeps it out (a copy up to 0.9.1
    running as administrator)."""
    u, res = _user32(), ctypes.c_size_t()
    if not u.SendMessageTimeoutW(hwnd, u.RegisterWindowMessageW(MESSAGE), what, 0, 0x2, int(seconds * 1000), ctypes.byref(res)):  # SMTO_ABORTIFHUNG
        return 0 if ctypes.get_last_error() == 5 else None  # ERROR_ACCESS_DENIED
    return int(res.value)


def _ask(hwnd: int, seconds: float, until: Callable[[Answer], bool]) -> tuple[Optional[Answer], str]:
    """Ask until the window's own answer fits, at most ``seconds``: (the last answer, "" or why there's none)."""
    end, a = time.monotonic() + seconds, None
    while True:
        n = send(hwnd, ASK, max(0.1, min(1.0, end - time.monotonic())))
        if n is None:
            return None, "it doesn't answer"
        a = Answer.unpack(n)
        if a is None:
            return None, "it doesn't know the question (0.9.1 or earlier)"
        if a.state != WAIT and until(a):
            return a, ""
        if time.monotonic() >= end:
            return a, "its window doesn't answer" if a.state == WAIT else ""
        time.sleep(0.03)


class Way(NamedTuple):
    shown: bool  # the open copy's window is on screen: this start is done
    why: str  # for the log


def show_open_copy(patience: float = PATIENCE, login: bool = False) -> Way:
    """Ask the open copy to show itself. ``shown`` only when all of it is certain. ``login``: started with Windows, so an open copy
    of ours stays as it is, not even shown."""
    global hung
    hung = False
    windows = tray_windows()
    if not windows:
        return Way(False, "none is open")
    if len(windows) > 1:
        return Way(False, f"{len(windows)} copies are open")
    hwnd = windows[0]
    a, why = _ask(hwnd, patience, lambda a: True)
    if a is None or a.state == WAIT:
        hung = "doesn't answer" in why
        return Way(False, why)
    if a.version != version_number():
        return Way(False, f"the open one is another version ({a.version_text})")
    if a.copy != copy_id():
        return Way(False, "the open one runs from another folder")
    if login and a.state in (FINE, STUCK):
        return Way(True, "started with Windows: the open one stays as it is")
    if a.state != FINE:
        return Way(False, {STUCK: "the open one has no connection", LEAVING: "the open one is closing"}.get(a.state, "its answer isn't clear"))
    if is_admin() and not a.admin:
        return Way(False, "started as administrator, the open one isn't")
    u, pid = _user32(), wt.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    allowed = bool(u.AllowSetForegroundWindow(pid.value))  # whoever was just clicked may be in front: hand that on
    a = Answer.unpack(send(hwnd, SHOW) or 0)
    if a is None or a.state != FINE:
        return Way(False, "the open one didn't take it")
    a, why = _ask(hwnd, patience, lambda a: a.shown)
    if a is None or not a.shown:
        return Way(False, why or "its window didn't come")
    front = wt.DWORD()
    end = time.monotonic() + 1.0
    while time.monotonic() < end:
        u.GetWindowThreadProcessId(u.GetForegroundWindow(), ctypes.byref(front))
        if front.value == pid.value:
            return Way(True, "in front" + (", as administrator" if a.admin else ""))
        time.sleep(0.03)
    return Way(True, f"on screen, but not in front (front handed on: {'yes' if allowed else 'no'})" + (", as administrator" if a.admin else ""))


def ask_to_close(hwnd: int) -> bool:
    """Ask one open copy to close, as its Quit does. False: it doesn't know the question, or doesn't answer."""
    return Answer.unpack(send(hwnd, CLOSE) or 0) is not None


def _window_of(pid: int) -> Optional[int]:
    u, owner = _user32(), wt.DWORD()
    for hwnd in tray_windows():
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            return hwnd
    return None


def close(pid: int) -> bool:
    """Ask that copy to close (instances.end_process). WM_CLOSE doesn't reach one running as administrator: until 0.9.1 it was ended
    by force after 10 s."""
    hwnd = _window_of(pid)
    return hwnd is not None and ask_to_close(hwnd)


def is_leaving(pid: int) -> bool:
    """That copy's window has ended and it's on its way out (it lets go of the iPhone: a few seconds)."""
    hwnd = _window_of(pid)
    a = Answer.unpack(send(hwnd, ASK) or 0) if hwnd is not None else None
    return a is not None and a.state == LEAVING


# -- which starts ask ---------------------------------------------------------------------------------
def just_installed_file(folder: Optional[Path] = None) -> Path:
    return (folder or Path(sys.executable).resolve().parent) / JUST_INSTALLED


def mark_installed(folder: Optional[Path] = None) -> None:
    """The setup is about to start PhonyScreen (it runs ``tunnel-service install`` just before; the uninstaller removes the file)."""
    try:
        just_installed_file(folder).write_text("", encoding="utf-8")
    except OSError as e:
        logger.info("second start: couldn't leave the setup's mark (%s)", type(e).__name__)


def why_not(argv: list[str]) -> str:
    """Why this start doesn't ask, or "". Only the packaged PhonyScreen started without anything else does. From source a new start
    takes over: its code may have changed (PHONYSCREEN_ASK_FROM_SOURCE: for tries). A start by the updater never asks: the update
    helper waits for the new version's own window and would put the old version back."""
    by_updater = os.environ.pop(BY_UPDATER, "")  # (nothing this process starts inherits it)
    if sys.platform != "win32" or argv not in ([], [LOGIN]):
        return "started with something to do"
    if by_updater or os.environ.get("PHONYSCREEN_UPDATE_MARKER"):  # (updater.MARKER_ENV: also set by helpers up to 0.9.1)
        return "started by the updater"
    if not getattr(sys, "frozen", False):
        return "" if os.environ.get("PHONYSCREEN_ASK_FROM_SOURCE") == "1" else "started from source"
    try:
        if -5.0 <= time.time() - just_installed_file().stat().st_mtime <= JUST:
            return "just installed or updated"
    except OSError:
        pass
    return ""
