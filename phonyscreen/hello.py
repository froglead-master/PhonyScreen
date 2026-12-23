"""Windows Hello before the iPhone's screen shows (v0.7 R13; owner 2026-12-12: offered, never forced).

With setting ``hello`` on, the phone's picture stays covered when PhonyScreen opens or comes back from the
tray until Windows Hello (fingerprint, face or PIN) says it's the user. Only the picture and the input: the
connection, the sound, notifications and the tray keep working. The iPhone's passcode is still typed on the
keypad (storing it under Hello was turned down: it is the phone's master key).

``Gate`` is the timing, without Windows: no new prompt within ``GRACE`` of the last yes (a click on a
notification card brings the window forward: without one Hello would ask each time), and always one after
Windows was locked, slept or switched user (``away``). It fails closed (known issue #239): the phone never
shows because asking failed. An error keeps the cover (``TRY_AGAIN``), and "not set up" shows the phone only
once a fresh ``availability`` check agrees (``confirming``). Hiding to the tray waits while Windows' dialog is up
(``blocks_hide``): hidden mid-prompt, Windows leaves its dialog on screen even once the request is cancelled, the
return's new request opens a second one, and that can make the next prompt fail (1 of 2) with 0x80098044 until
every Hello dialog is closed (docs/FINDINGS.md #28). If a hide gets through anyway, the open request is cancelled
(``hidden``). A failed answer (0x80098044: a leftover dialog, or a key press or tray icon click while our dialog is up; why is open) is
``INTERRUPTED``: covered, never counted. Only a one-off error keeps it covered: ``ERRORS_TO_SHOW`` errors in a
row show the phone (a PC where Hello can never be asked would otherwise hide it for good, the Privacy switch included).
After ``WINDOWLESS_AFTER`` interrupted answers in a row the next request has no owner window (``windowless``:
``RequestVerificationAsync``, which verified with Shift pressed where ours failed; owner 2026-12-16, after three
face / fingerprint yeses in a row came back 0x80098044 and kept the phone covered): any other answer or a yes goes
back to the window's prompt. Still nothing shows the phone without a yes.

After the first interrupted answer the window asks again by itself (known issue #341; the owner's rules, 2026-12-23):
once, windowless (``take_retry``), only while the window is on screen, and only when ``Asker`` saw Windows' dialog
during the prompt and saw it close (``INTERRUPTED_CLOSED``): never a second dialog over one that may still be open.
Only a yes to that second prompt changes anything: every other answer keeps the cover, uncounted.

``Verifier`` asks Windows through ``UserConsentVerifier`` in plain ctypes COM (like gpuanim.py: no extra
package), for our window (``IUserConsentVerifierInterop``: the dialog belongs to it, not to whatever is in
front), and polls the async operation on a thread of its own.
"""

from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
import uuid
from ctypes import wintypes as wt
from typing import Callable, Optional

logger = logging.getLogger(__name__)

GRACE = 300.0  # seconds after a yes without a new prompt ("a few minutes": review 2026-12-13)
MESSAGE = "Show your iPhone in PhonyScreen"
POLL = 0.05  # seconds between looks at the async operation
CANCEL_WAIT = 2.0  # seconds a cancelled request may take to end before a new one is asked anyway
TRY_AGAIN = "Click to try again."  # an error's note (the cover stays; a click asks again)
LOST_TWICE = "Windows lost the answer. Click to try again, or use your PIN."  # from the 2nd interrupted answer in a row
# Windows' dialog showed but its answer failed (a Hello dialog left on screen, or a key press or a click on our
# tray icon while ours was up: docs/FINDINGS.md #28): Hello works on this PC, so it never counts toward
# ERRORS_TO_SHOW (otherwise a few key presses would show the iPhone)
INTERRUPTED = "interrupted"
INTERRUPTED_HR = 0x80098044
INTERRUPTED_CLOSED = "interrupted, its dialog closed"  # INTERRUPTED, and Windows' dialog was seen to close
DIALOG_CLASS = "Credential Dialog Xaml Host"  # the window of Windows' dialog (Windows.UI.CredDialogController.dll)
DIALOG_PROCESS = "CredentialUIBroker.exe"  # whose it is, in Windows' own System32
DIALOG_LOOK = 0.1  # seconds between looks for it while a request is open
# Windows refuses a face's answer (0x80098044, "invalid ticket") when its dialog isn't the window in front while the camera
# looks; it opens behind an administrator's window more often (docs/FINDINGS.md #28)
FRONT_SECONDS = 2.0  # how long after it opened it's brought to the front when it isn't there
STEADY = 0.3  # seconds our window is in front before PhonyScreen asks by itself
BACK_WAIT = 3.0  # seconds after the answer for the dialog to go, before our window comes back
BACK_TRIES = 5
BACK_AFTER = 0.06  # seconds Windows gets to bring the next window forward itself
RETRY_WAIT = 3.0  # seconds the automatic retry waits for our window to be in front again; then only a click asks
DIALOG_CLOSE_WAIT = 2.0  # seconds it may take to close after its answer failed; longer = it may still be open
HIDE_WAIT = "Answer Windows Hello first"  # a hide asked for while Windows' dialog is up
ERRORS_TO_SHOW = 3  # errors in a row before the phone shows without Hello (fewer: covered, ``TRY_AGAIN``)
WINDOWLESS_AFTER = 2  # interrupted answers in a row before a request uses the windowless prompt (``Gate.windowless``)

# UserConsentVerifierAvailability / UserConsentVerificationResult, in their enum order
AVAILABILITY = ("available", "no_device", "not_set_up", "disabled_by_policy", "busy")
RESULTS = ("verified", "no_device", "not_set_up", "disabled_by_policy", "busy", "retries_exhausted", "canceled")
# results that mean Windows can't ask on this PC: the phone shows without it (never hidden for good), but only
# once ``availability`` agrees (a request can say so by mistake: known issue #239)
UNAVAILABLE = ("no_device", "not_set_up", "disabled_by_policy")


class Gate:
    """When the picture is covered. ``covered`` -> the window draws the cover and sends nothing to the
    phone; ``asking`` -> Windows' dialog is up (the window doesn't ask twice)."""

    def __init__(self, enabled: bool, now: float) -> None:
        self.enabled = enabled
        self.covered = enabled  # opening asks
        self.asking = False
        self.confirming = False  # a request said "can't ask here": ``availability`` is being asked whether so
        self.errors = 0  # errors in a row (any other answer, a yes or the switch starts again)
        self.interrupted = 0  # INTERRUPTED answers in a row (any other answer, a yes or the switch starts again)
        self.retrying = False  # the open request is the one the window made by itself after an interrupted answer
        self.retry_due = False  # it should make one now (``take_retry``)
        self.left = False  # Windows locked, slept or switched user while the request was open
        self.auto = enabled  # ask by itself once the window is in front (after a No: only on a click)
        self.ok_t: Optional[float] = None  # the last yes
        self.note = ""  # under the cover's title: what happened last
        self.cover_t = now if enabled else None

    def fresh(self, now: float) -> bool:
        if os.environ.get("PHONYSCREEN_HELLO_EVERY_TIME") == "1":  # for tries by hand: each return from the tray asks
            return False
        return self.ok_t is not None and now - self.ok_t < GRACE

    def returning(self, now: float) -> None:
        """The window comes back from the tray: covered unless a yes was recent."""
        if self.enabled and not self.fresh(now):
            if not self.covered:
                self.note = ""
            self.covered = self.auto = True
            self.cover_t = now

    def away(self) -> None:
        """Windows locked, slept or switched user: the next return asks again, whatever the time."""
        self.ok_t = None
        self.left = True

    def set_enabled(self, on: bool, now: float) -> None:
        """The Privacy switch. Turned on with the window on screen: the user is here, nothing covers now
        (and it counts as a yes, so the tray's next return within GRACE doesn't ask)."""
        self.enabled = on
        self.errors = self.interrupted = 0
        if on:
            self.ok_t = now
        else:
            self.covered = False

    def blocks_hide(self) -> bool:
        """True while Windows' dialog is up: the window stays (hidden mid-prompt, Windows' dialog would be left
        on screen and the next request fail, #239); the cover says why. Minimizing isn't blocked: it leaves no
        dialog behind and the request stays open (tried 2026-12-16)."""
        if not self.asking:
            return False
        self.note = HIDE_WAIT
        return True

    def hidden(self) -> bool:
        """The window went into the tray anyway (``blocks_hide`` is the rule; this is the safety net). A
        request still open is dropped (True: the window cancels it): the cover stays and the return asks
        again. Windows' dialog stays on screen: until it's closed, the next request fails (``TRY_AGAIN``)."""
        if not self.asking:
            return False
        self.asking = False
        self.auto = True
        self.note = ""
        return True

    def can_ask(self) -> bool:
        return self.enabled and self.covered and not self.asking and not self.confirming

    def should_auto(self) -> bool:
        return self.auto and self.can_ask()

    def windowless(self) -> bool:
        """The next request has no owner window (``verify(None)``): after ``WINDOWLESS_AFTER`` interrupted answers
        in a row, a run of them would keep the phone covered for good (#239's hand tests, 2026-12-16)."""
        return self.interrupted >= WINDOWLESS_AFTER

    def begin(self, retry: bool = False) -> None:
        self.asking, self.auto = True, False
        self.retrying, self.left = retry, False
        self.note = ""

    def take_retry(self, on_screen: bool) -> bool:
        """Right after ``result``: ask once more by itself now? Asked only once per answer: with the window hidden or
        minimized there's none later either (a click, or the return from the tray, asks)."""
        due, self.retry_due = self.retry_due, False
        return due and on_screen and self.can_ask()

    def result(self, res: str, now: float) -> str:
        """Windows answered: what the window should say ("" for nothing)."""
        self.asking = False
        retrying, self.retrying = self.retrying, False
        closed = res == INTERRUPTED_CLOSED
        if closed:
            res = INTERRUPTED
        self.interrupted = self.interrupted + 1 if res == INTERRUPTED else 0  # (any other answer starts again)
        if res == "verified":
            self.covered, self.ok_t, self.errors = False, now, 0
            return ""
        if retrying and (res == "error" or res in UNAVAILABLE):  # nobody asked for this prompt: it can't bring the
            self.note = TRY_AGAIN  # iPhone any closer to showing without a yes (a click asks, and counts)
            return ""
        if res in UNAVAILABLE:  # Hello removed, or a policy turned it off? Only if ``availability`` agrees
            self.confirming = True  # (the window asks it; ``confirmed`` decides; the count waits for it)
            return ""
        if res == "error":  # Windows couldn't be asked (logged): covered, a click asks again (#239)
            return self._error()
        if res == INTERRUPTED:  # the dialog showed: covered, a click asks again; never counted, nor a reset
            self.note = LOST_TWICE if self.interrupted >= 2 else TRY_AGAIN
            self.retry_due = closed and self.interrupted == 1 and not self.left  # (the 2nd in a row: only a click)
            return ""
        self.errors = 0  # a real answer (canceled, busy, too many tries): covered, a click asks again
        self.note = {"canceled": "", "busy": "Windows Hello is busy. Click to try again.",
                     "retries_exhausted": "Too many tries. Click to try again later."}.get(res, TRY_AGAIN)
        return ""

    def confirmed(self, avail: str, now: float) -> str:
        """``availability``'s answer after a request said Windows can't ask here: what the window should say.
        Never a phone hidden for good (Hello removed, a policy): shown when Windows agrees; otherwise covered,
        a click asks again."""
        self.confirming = False
        if avail in UNAVAILABLE:
            self.errors = 0
            if not self.covered:
                return ""
            self.covered = False
            return "Windows Hello isn't set up on this PC, so the iPhone shows without it"
        return self._error()  # the check failed, or disagrees with the request: an error

    def _error(self) -> str:
        """An error: covered with "Click to try again", unless it's the ``ERRORS_TO_SHOW``th in a row."""
        self.errors += 1
        if self.errors < ERRORS_TO_SHOW or not self.covered:
            self.note = TRY_AGAIN
            return ""
        logger.warning("Windows Hello: %d errors in a row, the iPhone shows without it", self.errors)
        self.covered, self.errors = False, 0
        return "Couldn't ask Windows Hello, so the iPhone shows without it"


# -- Windows ---------------------------------------------------------------------------------------
class HelloError(Exception):
    """Windows couldn't be asked (no WinRT, a COM call failed). ``hr``: the failing HRESULT (unsigned), if any."""

    def __init__(self, message: str, hr: Optional[int] = None) -> None:
        super().__init__(message)
        self.hr = hr


def error_result(e: BaseException) -> str:
    """What a failed ``verify`` means for the Gate: INTERRUPTED when the dialog showed and its answer failed
    (0x80098044), else "error"."""
    return INTERRUPTED if isinstance(e, HelloError) and e.hr == INTERRUPTED_HR else "error"


class GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, u: "uuid.UUID | str") -> "GUID":
        return cls.from_buffer_copy(uuid.UUID(str(u)).bytes_le)


# a parameterized interface's IID: UUID v5 of its signature in WinRT's namespace (the C++/WinRT rule)
PINTERFACE_NS = uuid.UUID("11f47ad5-7b73-42c0-abae-878b1e16adee")
IASYNC_OPERATION = "9fc2b0bb-e446-44e2-aa61-9cab8f636af2"


def pinterface_iid(signature: str) -> uuid.UUID:
    return uuid.uuid5(PINTERFACE_NS, signature)


def async_operation_iid(enum: str) -> uuid.UUID:
    """IAsyncOperation<enum> for an Int32 enum of Windows.Security.Credentials.UI."""
    return pinterface_iid(f"pinterface({{{IASYNC_OPERATION}}};enum(Windows.Security.Credentials.UI.{enum};i4))")


CLASS_NAME = "Windows.Security.Credentials.UI.UserConsentVerifier"
IID_STATICS = "af4f3f91-564c-4ddc-b8b5-973447627c65"  # IUserConsentVerifierStatics
IID_INTEROP = "39e050c3-4e74-441a-8dc0-b81104df949c"  # IUserConsentVerifierInterop (userconsentverifierinterop.h)
IID_ASYNC_INFO = "00000036-0000-0000-c000-000000000046"  # IAsyncInfo
IID_AVAILABILITY_OP = async_operation_iid("UserConsentVerifierAvailability")
IID_RESULT_OP = async_operation_iid("UserConsentVerificationResult")

# vtable slots: IUnknown 0-2, IInspectable 3-5, then the interface's own in dcomp-style header order
QUERY_INTERFACE, RELEASE = 0, 2
STATICS_CHECK_AVAILABILITY, STATICS_REQUEST = 6, 7
INTEROP_REQUEST_FOR_WINDOW = 6
INFO_STATUS, INFO_ERROR_CODE, INFO_CANCEL, INFO_CLOSE = 7, 8, 9, 10
OP_GET_RESULTS = 8
STARTED, COMPLETED, CANCELED, ERROR = 0, 1, 2, 3  # AsyncStatus
RO_INIT_MULTITHREADED = 1
RPC_E_CHANGED_MODE = -2147417850  # 0x80010106: the thread is in another apartment already (fine)


def _method(obj: ctypes.c_void_p, slot: int, *argtypes: object) -> Callable[..., int]:
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[slot])  # type: ignore[arg-type]


def _check(hr: int, what: str) -> None:
    if hr < 0:
        raise HelloError(f"{what} failed (0x{hr & 0xFFFFFFFF:08X})", hr & 0xFFFFFFFF)


def _release(obj: ctypes.c_void_p) -> None:
    if obj:
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(
            ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents[RELEASE])(obj)


def _query(obj: ctypes.c_void_p, iid: "uuid.UUID | str") -> ctypes.c_void_p:
    out = ctypes.c_void_p()
    g = GUID.of(iid)
    _check(_method(obj, QUERY_INTERFACE, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(
        obj, ctypes.byref(g), ctypes.byref(out)), f"QueryInterface {iid}")
    return out


class _Combase:
    def __init__(self) -> None:
        try:
            dll = ctypes.WinDLL("combase")
        except (OSError, AttributeError) as e:  # not Windows
            raise HelloError(f"no WinRT: {e}") from e
        dll.RoInitialize.restype, dll.RoInitialize.argtypes = ctypes.c_long, [ctypes.c_int]
        dll.WindowsCreateString.restype = ctypes.c_long
        dll.WindowsCreateString.argtypes = [wt.LPCWSTR, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
        dll.WindowsDeleteString.restype, dll.WindowsDeleteString.argtypes = ctypes.c_long, [ctypes.c_void_p]
        dll.RoGetActivationFactory.restype = ctypes.c_long
        dll.RoGetActivationFactory.argtypes = [ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
        self.dll = dll

    def init_thread(self) -> None:
        hr = self.dll.RoInitialize(RO_INIT_MULTITHREADED)
        if hr < 0 and hr != RPC_E_CHANGED_MODE:
            _check(hr, "RoInitialize")

    def hstring(self, text: str) -> ctypes.c_void_p:
        out = ctypes.c_void_p()
        _check(self.dll.WindowsCreateString(text, len(text), ctypes.byref(out)), "WindowsCreateString")
        return out

    def factory(self, iid: str) -> ctypes.c_void_p:
        name = self.hstring(CLASS_NAME)
        try:
            out = ctypes.c_void_p()
            g = GUID.of(iid)
            _check(self.dll.RoGetActivationFactory(name, ctypes.byref(g), ctypes.byref(out)), "RoGetActivationFactory")
            return out
        finally:
            self.dll.WindowsDeleteString(name)


def _wait(op: ctypes.c_void_p, cancel: Optional[threading.Event]) -> int:
    """Waits for an IAsyncOperation<Int32 enum> and returns its result; ``cancel`` set -> Cancel()."""
    info = _query(op, IID_ASYNC_INFO)
    try:
        status = ctypes.c_int(STARTED)
        get_status = _method(info, INFO_STATUS, ctypes.POINTER(ctypes.c_int))
        cancelled = False
        while True:
            _check(get_status(info, ctypes.byref(status)), "IAsyncInfo.get_Status")
            if status.value != STARTED:
                break
            if cancel is not None and cancel.is_set() and not cancelled:
                _method(info, INFO_CANCEL)(info)
                cancelled = True
            time.sleep(POLL)
        if status.value == CANCELED:
            return RESULTS.index("canceled")
        if status.value == ERROR:
            code = ctypes.c_long()
            _method(info, INFO_ERROR_CODE, ctypes.POINTER(ctypes.c_long))(info, ctypes.byref(code))
            _check(code.value or -1, "the async operation")
        value = ctypes.c_int()
        _check(_method(op, OP_GET_RESULTS, ctypes.POINTER(ctypes.c_int))(op, ctypes.byref(value)), "GetResults")
        _method(info, INFO_CLOSE)(info)
        return value.value
    finally:
        _release(info)


def _name(table: tuple[str, ...], value: int) -> str:
    return table[value] if 0 <= value < len(table) else f"unknown_{value}"


def availability() -> str:
    """Whether Windows Hello can ask on this PC: one of AVAILABILITY. Blocks (~50 ms); no dialog."""
    rt = _Combase()
    rt.init_thread()
    statics = rt.factory(IID_STATICS)
    try:
        op = ctypes.c_void_p()
        _check(_method(statics, STATICS_CHECK_AVAILABILITY, ctypes.POINTER(ctypes.c_void_p))(statics, ctypes.byref(op)),
               "CheckAvailabilityAsync")
        try:
            return _name(AVAILABILITY, _wait(op, None))
        finally:
            _release(op)
    finally:
        _release(statics)


def verify(hwnd: Optional[int], message: str = MESSAGE, cancel: Optional[threading.Event] = None) -> str:
    """Windows' Hello dialog for our window: one of RESULTS. Blocks until the user answers."""
    rt = _Combase()
    rt.init_thread()
    text = rt.hstring(message)
    op = ctypes.c_void_p()
    try:
        interop = None
        if hwnd:
            try:
                interop = rt.factory(IID_INTEROP)
            except HelloError as e:  # older Windows: the plain call (the dialog may open behind us)
                logger.info("Windows Hello for a window: %s", e)
        if interop is not None:
            try:
                g = GUID.of(IID_RESULT_OP)
                _check(_method(interop, INTEROP_REQUEST_FOR_WINDOW, wt.HWND, ctypes.c_void_p, ctypes.POINTER(GUID),
                               ctypes.POINTER(ctypes.c_void_p))(interop, hwnd, text, ctypes.byref(g), ctypes.byref(op)),
                       "RequestVerificationForWindowAsync")
            finally:
                _release(interop)
        else:
            statics = rt.factory(IID_STATICS)
            try:
                _check(_method(statics, STATICS_REQUEST, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                    statics, text, ctypes.byref(op)), "RequestVerificationAsync")
            finally:
                _release(statics)
        return _name(RESULTS, _wait(op, cancel))
    finally:
        _release(op)
        rt.dll.WindowsDeleteString(text)


SETUP_WAITING = "Use Windows Hello to turn it on, or Skip."
SETUP_SETTINGS_URL = "ms-settings:signinoptions"
setup_note = {"text": ""}  # what the setup step's last try said (launcher's check shows it)


def setup_turn_on(hwnd: Optional[int], save: Callable[[], None]) -> bool:
    """Setup's optional step (v0.7 R13): Windows Hello once, then ``save`` turns the setting on. True when
    on; otherwise ``setup_note`` says why (not set up on this PC: Windows' sign-in options open)."""
    about = "not asked"  # (for the log)
    try:
        avail = availability()
        if avail == "available":
            about = about_request("click in setup", hwnd)
            logger.info("setup: Windows Hello: asking (%s)", about)
            watch = DialogWatch(hwnd)
            try:
                res = verify(hwnd)
            finally:
                _enable(hwnd)
                logger.info("setup: Windows Hello: %s; %s", watch.answer(), come_back(hwnd, watch))
                watch.over.set()
        else:
            res = avail
    except Exception as e:  # noqa: BLE001 - said on the step
        logger.warning("setup: Windows Hello: %s", e)
        res = "error"
    logger.info("setup: Windows Hello %s (%s)", res, about)
    if res == "verified":
        save()
        setup_note["text"] = ""
        return True
    if res in UNAVAILABLE:
        setup_note["text"] = "Windows Hello isn't set up on this PC: set it up in Windows' sign-in options, or Skip."
        _open(SETUP_SETTINGS_URL)
    elif res == "error":
        setup_note["text"] = "Couldn't ask Windows Hello. Skip it: it's in Settings › Privacy too."
    else:
        setup_note["text"] = "Not turned on. Try again, or Skip."
    return False


def _open(url: str) -> None:
    import contextlib
    import os

    with contextlib.suppress(Exception):
        os.startfile(url)  # type: ignore[attr-defined]  # noqa: S606 - Windows' own settings page


def _process_path(user32: object, hwnd: int) -> tuple[int, str]:
    """Whose window it is: the process number and its program's path ("" when Windows doesn't say)."""
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.argtypes, k.OpenProcess.restype = [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE
    k.CloseHandle.argtypes = [wt.HANDLE]
    k.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))  # type: ignore[attr-defined]
    h = k.OpenProcess(0x1000, False, pid.value) if pid.value else None  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return pid.value, ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), wt.DWORD(1024)
        return pid.value, buf.value if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""
    finally:
        k.CloseHandle(h)


def _front_user32() -> object:
    u = ctypes.WinDLL("user32")
    u.GetForegroundWindow.argtypes, u.GetForegroundWindow.restype = [], wt.HWND
    u.SetForegroundWindow.argtypes, u.SetForegroundWindow.restype = [wt.HWND], wt.BOOL
    u.AllowSetForegroundWindow.argtypes, u.AllowSetForegroundWindow.restype = [wt.DWORD], wt.BOOL
    u.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    u.GetWindowThreadProcessId.restype = wt.DWORD
    return u


def dialog_program() -> str:
    """The program Windows' Hello dialog belongs to."""
    system = ctypes.create_unicode_buffer(260)
    ctypes.WinDLL("kernel32").GetSystemDirectoryW(system, 260)
    return os.path.join(system.value, DIALOG_PROCESS)


def windows_dialog() -> Optional[tuple[int, int]]:
    """Windows' Hello dialog on screen (window, process number), found by its class and by the program it belongs to:
    never any other window. None: none, or it can't be told."""
    try:
        u = _front_user32()
        want = os.path.normcase(dialog_program())
        for hwnd in _dialogs():
            pid, path = _process_path(u, hwnd)
            if os.path.normcase(path) == want:
                return hwnd, pid
    except (OSError, AttributeError):  # not Windows
        pass
    return None


def dialog_in_front(dialog: tuple[int, int]) -> bool:
    u = _front_user32()
    front = u.GetForegroundWindow()  # type: ignore[attr-defined]
    pid = wt.DWORD(0)
    if front:
        u.GetWindowThreadProcessId(front, ctypes.byref(pid))  # type: ignore[attr-defined]
    return bool(front) and (front == dialog[0] or pid.value == dialog[1])


def bring_dialog(dialog: tuple[int, int]) -> None:
    """Windows' dialog to the front: allowed while PhonyScreen is the program in front, else Windows refuses it."""
    u = _front_user32()
    u.AllowSetForegroundWindow(dialog[1])  # type: ignore[attr-defined]  # (it may also come by itself: only its process)
    u.SetForegroundWindow(dialog[0])  # type: ignore[attr-defined]


def dialog_open() -> Optional[bool]:
    """Whether a Windows Hello dialog is on screen, ours or one left behind; None if Windows doesn't say."""
    try:
        return bool(_dialogs())
    except (OSError, AttributeError):  # not Windows
        return None


def _dialogs() -> list[int]:
    """The windows of Windows' Hello dialog on screen."""
    user32, dwm, out = ctypes.WinDLL("user32"), ctypes.WinDLL("dwmapi"), []
    user32.FindWindowExW.argtypes = [wt.HWND, wt.HWND, wt.LPCWSTR, wt.LPCWSTR]
    user32.FindWindowExW.restype = wt.HWND
    user32.IsWindowVisible.argtypes = [wt.HWND]
    dwm.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
    hwnd = user32.FindWindowExW(None, None, DIALOG_CLASS, None)
    while hwnd:
        cloaked = wt.DWORD(0)  # (Windows can keep one ready, "visible" but not drawn)
        dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)  # DWMWA_CLOAKED
        if user32.IsWindowVisible(hwnd) and not cloaked.value:
            out.append(hwnd)
        hwnd = user32.FindWindowExW(None, hwnd, DIALOG_CLASS, None)
    return out


def _front_owner() -> int:
    """The process number of the window in front (0: none)."""
    u, pid = _front_user32(), wt.DWORD(0)
    front = u.GetForegroundWindow()  # type: ignore[attr-defined]
    if front:
        u.GetWindowThreadProcessId(front, ctypes.byref(pid))  # type: ignore[attr-defined]
    return pid.value


def _pressed_elsewhere(dialog_pid: int) -> bool:
    """Since the last look the user clicked a window that is neither Windows' dialog nor ours, or pressed Alt + Tab or the
    Windows key: they're going somewhere else. (Which window or key it was goes nowhere.)"""
    try:
        u = _front_user32()
        u.GetAsyncKeyState.argtypes, u.GetAsyncKeyState.restype = [ctypes.c_int], ctypes.c_short  # type: ignore[attr-defined]
        u.WindowFromPoint.argtypes, u.WindowFromPoint.restype = [wt.POINT], wt.HWND  # type: ignore[attr-defined]
        down = {k: u.GetAsyncKeyState(k) for k in (0x01, 0x02, 0x04, 0x12, 0x09, 0x5B, 0x5C)}  # type: ignore[attr-defined]
        if down[0x5B] or down[0x5C] or (down[0x12] and down[0x09]):  # the Windows keys, Alt + Tab
            return True
        if not (down[0x01] or down[0x02] or down[0x04]):  # the mouse buttons
            return False
        at, pid = wt.POINT(), wt.DWORD(0)
        ctypes.WinDLL("user32").GetCursorPos(ctypes.byref(at))
        under = u.WindowFromPoint(at)  # type: ignore[attr-defined]
        if under:
            u.GetWindowThreadProcessId(under, ctypes.byref(pid))  # type: ignore[attr-defined]
        return pid.value not in (0, dialog_pid, os.getpid())
    except (OSError, AttributeError):  # not Windows
        return False


class DialogWatch:
    """Looks for Windows' dialog while a request is open, on a thread of its own. ``closed``: it was seen, and is gone.
    Never seen counts as "may still be open": then PhonyScreen can't tell. For ``FRONT_SECONDS`` after it opened it's
    brought to the front whenever it isn't there; later it's left alone (the user may want another window).
    ``said``: for the log, whether it was in front as it opened and as the answer came."""

    def __init__(self, ours: Optional[int] = None) -> None:
        self.ours = ours  # our window: switched on again as soon as the dialog is in front of it
        self.seen = False
        self.over = threading.Event()
        self.opened_front: Optional[bool] = None  # in front when first seen
        self.front: Optional[bool] = None  # at the last look
        self.brought = 0  # how often it was brought there
        self.front_after: Optional[float] = None  # seconds until it was in front
        self.behind = 0.0  # seconds in all it wasn't
        self.left = False  # the user went to another window meanwhile: ours never takes the front from it
        self.pid = 0  # the dialog's process
        self._other = 0  # looks in a row with another program in front
        self.answered = False  # then only a press says the user left: the dialog closing changes the front by itself
        threading.Thread(target=self._look, daemon=True, name="hello-dialog").start()

    def _look(self) -> None:
        first = last = None
        while not self.over.wait(DIALOG_LOOK):
            self.seen = self.seen or dialog_open() is True
            dialog = windows_dialog() if self.seen else None
            if dialog is None:
                continue
            now = time.monotonic()
            front = dialog_in_front(dialog)
            self.pid = dialog[1]
            pressed = _pressed_elsewhere(dialog[1])  # (at every look: Windows remembers a click until it's asked)
            if self.front_after is not None:  # (not before: the click on the tray icon made us ask)
                other = not self.answered and not front and _front_owner() not in (0, dialog[1], os.getpid())
                self._other = self._other + 1 if other else 0
                self.left = self.left or pressed or self._other >= 2
            if first is None:
                first, self.opened_front = now, front
            elif last is not None and not front:
                self.behind += now - last
            last, self.front = now, front
            if front:
                self._ready_for_the_end()
                self.front_after = now - first if self.front_after is None else self.front_after
            elif now - first < FRONT_SECONDS:
                self.brought += 1
                bring_dialog(dialog)

    def _ready_for_the_end(self) -> None:
        """Windows' dialog switched our window off. When the dialog goes, Windows gives the front to its owner only if that
        is on; otherwise another window comes up, and ours only after it (seen by the owner, 2026-12-23: switched on at the
        answer was too late every time). So it goes on now, and reacts to nothing until the dialog is gone (``HELD``)."""
        from phonyscreen import winwindow

        if self.ours and not self.answered and not winwindow.is_enabled(self.ours):
            winwindow.HELD.set()  # before it's on
            winwindow.enable(self.ours)

    def gone(self, seconds: float) -> bool:
        """Waits until Windows' dialog is off the screen; False: it's still there (or never was seen: nothing to wait for)."""
        until = time.monotonic() + seconds
        while self.seen:
            if dialog_open() is not True:
                return True
            if time.monotonic() >= until:
                return False
            time.sleep(0.02)
        return True

    def answer(self) -> str:
        """The answer came: what to say about the dialog."""
        self.answered = True
        return self.said()

    def said(self) -> str:
        """Never which other window was in front."""
        if self.opened_front is None:
            return "dialog not checked" if self.seen else "dialog not seen"
        opened = "in front" if self.opened_front else "not in front"
        if not self.opened_front:
            opened += (", brought there after %.1f s" % self.front_after if self.front_after is not None
                       else ", couldn't be brought there")
        return "dialog opened %s, %s at the answer%s" % (
            opened, "in front" if self.front else "not in front", ", behind for %.1f s" % self.behind if self.behind else "")

    def closed(self, cancel: threading.Event) -> bool:
        """After the answer: waits up to ``DIALOG_CLOSE_WAIT`` for it to go."""
        until = time.monotonic() + DIALOG_CLOSE_WAIT
        while self.seen and not cancel.is_set():
            if dialog_open() is False:
                return True
            if time.monotonic() >= until:
                break
            time.sleep(POLL)
        return False


def _enable(hwnd: Optional[int]) -> None:
    from phonyscreen import winwindow

    winwindow.enable(hwnd)


def about_request(why: str, hwnd: Optional[int]) -> str:
    """For the log (owner 2026-12-23: 4 of 7 answers failed, and nothing said why each was asked): what made us ask,
    whether our window was the one in front, whether we run as administrator. Never another window's title or name."""
    from phonyscreen import winwindow

    front = winwindow.is_foreground(hwnd)
    try:
        admin = "as administrator" if ctypes.windll.shell32.IsUserAnAdmin() else "not as administrator"
    except (OSError, AttributeError):  # not Windows
        admin = "rights unknown"
    return f"{why}, {'in front unknown' if front is None else 'in front' if front else 'not in front'}, {admin}"


def come_back(hwnd: Optional[int], watch: DialogWatch) -> str:
    """After the answer: our window is the one in front again, once Windows' dialog is really gone. Windows does that by
    itself when our window is on again by then (``winwindow.enable``); if it picked another one, we take the front back.
    Never from a window the user went to. For the log: what happened."""
    from phonyscreen import winwindow

    gone = watch.gone(BACK_WAIT)
    winwindow.HELD.clear()
    if not gone:
        return "its dialog is still there, PhonyScreen stays behind it"
    for n in range(BACK_TRIES):
        time.sleep(BACK_AFTER)  # (Windows brings the next window forward)
        front = winwindow.is_foreground(hwnd)
        if front is not False:
            return "in front unknown" if front is None else "PhonyScreen is in front" + (", brought back" if n else "")
        if watch.left or _pressed_elsewhere(watch.pid):
            return "PhonyScreen stays behind: the user went to another window"
        if not winwindow.is_on_screen(hwnd):
            return "PhonyScreen is hidden or minimized"
        winwindow.take_front(hwnd)
    return "PhonyScreen couldn't come to the front"


class Asker:
    """Runs ``verify`` on a thread; ``done(result)`` is called there ("error" if Windows couldn't be asked).
    A cancelled request's answer is dropped: each request has its own cancel event."""

    def __init__(self, done: Callable[[str], None], verify_fn: Optional[Callable[..., str]] = None,
                 back: Optional[Callable[[], None]] = None) -> None:
        self.done = done
        self.back = back  # called there once Windows' dialog is gone and our window's place is settled
        self.verify_fn = verify_fn
        self.cancel = threading.Event()
        self.cancel_t: Optional[float] = None  # when the open request was cancelled
        self.thread: Optional[threading.Thread] = None
        self.watch: Optional[DialogWatch] = None  # the open request's

    def ask(self, hwnd: Optional[int], windowless: bool = False, about: str = "") -> None:
        """A request for our window ``hwnd``, or with no owner window (``windowless``: ``Gate.windowless``). ``about``:
        only for the log, with the question and its answer (``about_request``)."""
        cancel = self.cancel = threading.Event()
        self.cancel_t = None
        ours = hwnd
        hwnd = None if windowless else hwnd
        about = "%s%s prompt" % (about + ", " if about else "", "window" if hwnd else "windowless")
        logger.info("Windows Hello: asking (%s)", about)

        def work() -> None:
            from phonyscreen import winwindow

            t0 = time.perf_counter()
            watch = self.watch = DialogWatch(ours)
            front = ""
            try:
                try:
                    res = (self.verify_fn or verify)(hwnd, MESSAGE, cancel)  # (looked up now: tests swap it)
                finally:
                    front = watch.answer()  # (as the answer came: right after it, it closes)
                    _enable(ours)  # before the dialog goes: then Windows gives the front back to us, not to another window
            except Exception as e:  # noqa: BLE001 - said in the log; the window decides what to show
                logger.warning("Windows Hello: %s", e)
                res = error_result(e)  # (0x80098044: "interrupted", never counted as an error)
                if res == INTERRUPTED and watch.closed(cancel):
                    res = INTERRUPTED_CLOSED
            if cancel.is_set():
                watch.over.set()
                winwindow.HELD.clear()
                logger.info("Windows Hello: cancelled (%s, %s, %.1f s)", res, about, time.perf_counter() - t0)
                return
            logger.info("Windows Hello: %s (%s, %s, %.1f s)", res, about, front, time.perf_counter() - t0)
            self.done(res)
            logger.info("Windows Hello: %s", come_back(ours, watch))
            watch.over.set()
            if self.back is not None:
                self.back()

        def run() -> None:
            from phonyscreen import winwindow

            try:
                work()
            finally:  # (whatever happened: our window takes input again)
                if self.thread is threading.current_thread():
                    winwindow.HELD.clear()

        self.thread = threading.Thread(target=run, daemon=True, name="hello")
        self.thread.start()

    def bring(self) -> None:
        """The open request's dialog to the front (the user clicked the tray icon: our window stays behind it)."""
        dialog = windows_dialog()
        if dialog is not None and not (self.watch is not None and self.watch.answered):  # (closing: leave it)
            bring_dialog(dialog)

    def cancel_ask(self) -> None:
        """Drops the open request: its answer never reaches ``done``. Windows' dialog stays on screen (the
        user closes it); only the async operation ends."""
        if not self.cancel.is_set():
            self.cancel.set()
            self.cancel_t = time.monotonic()

    def busy(self) -> bool:
        """A cancelled request still ending (a new one could meet Windows' dialog still up): wait, but at most
        ``CANCEL_WAIT``, so a request Windows never ends can't keep the phone covered for good."""
        return (self.thread is not None and self.thread.is_alive() and self.cancel_t is not None
                and time.monotonic() - self.cancel_t < CANCEL_WAIT)

    def stop(self) -> None:
        self.cancel.set()
        if self.thread is not None:
            self.thread.join(timeout=1.0)
