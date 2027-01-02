"""iPhone notifications and calls over Bluetooth LE (v0.4): Apple Notification Center Service (ANCS).

No app on the phone: once the iPhone is paired with Windows and "Share System Notifications" is on
(Settings > Bluetooth > (i) next to the PC), Windows' Bluetooth stack can subscribe to ANCS. Tested on the
owner's phone next to Phone Link (docs/FINDINGS.md, "v0.4 research"): new notifications arrive, an
incoming call shows its caller, Decline / Answer work, an ongoing call (category 12, undocumented) has a
negative action (Hang Up).

``AncsLink`` runs on a thread of its own with its own asyncio loop (like ``tray.py``), from PhonyScreen's
start to its quit, separate from the tunnel and from "Pause while hidden": notifications keep coming
while the window is hidden in the tray. It reports through ``on_event(kind, value)`` (called on its
thread): ("status", text), ("note", Note), ("removed", uid), ("app", (app_id, name)).

Notification text stays in memory: the log gets categories and counts only, never titles, messages,
callers or app ids (like typed text).

Protocol notes (Apple's ANCS spec, and what the tests showed):
- Notification Source: 8 bytes, event (added / modified / removed), flags, category, count, uid.
- Get Notification Attributes / Get App Attributes go to the Control Point; replies come on the Data
  Source in pieces. Phone Link subscribes to the same Data Source on the same connection, so its replies
  arrive too: ``DataParser`` finds the start of each of OUR replies by its header and skips the rest.
- Pre-existing notifications are sent only to the first subscriber (Phone Link, if it runs): we show only
  new ones (and a call that is ringing when we connect).
- iOS rebuilds the missed-call list in bursts of new uids: deduplicated by ``notify``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import struct
import threading
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from phonyscreen import logsetup
from phonyscreen.keep import keep

logger = logging.getLogger(__name__)

ANCS_SERVICE = uuid.UUID("7905F431-B5CE-4E99-A40F-4B1E122D00D0")
NOTIFICATION_SOURCE = uuid.UUID("9FBF120D-6301-42D9-8C58-25E699A21DBD")
CONTROL_POINT = uuid.UUID("69D1D8F3-45E1-49A8-9821-9BBDFDAAD9D9")
DATA_SOURCE = uuid.UUID("22EAC6E9-24D6-4BB5-BE44-B36ACE7C7BFB")

ADDED, MODIFIED, REMOVED = 0, 1, 2
F_SILENT, F_IMPORTANT, F_PREEXISTING, F_POSITIVE, F_NEGATIVE = 1, 2, 4, 8, 16
OTHER, INCOMING_CALL, MISSED_CALL, VOICEMAIL, SOCIAL, SCHEDULE, EMAIL, NEWS = 0, 1, 2, 3, 4, 5, 6, 7
ACTIVE_CALL = 12  # not in Apple's spec: an ongoing call (seen 2026-12-10; its negative action ends it)
CATEGORY_NAMES = {0: "other", 1: "incoming call", 2: "missed call", 3: "voicemail", 4: "social", 5: "schedule",
                  6: "email", 7: "news", 8: "health", 9: "business", 10: "location", 11: "entertainment",
                  12: "active call"}
CALLS = (INCOMING_CALL, ACTIVE_CALL)

# attributes asked for each notification: (id, max length or None for the ones without one)
A_APP, A_TITLE, A_SUBTITLE, A_MESSAGE, A_SIZE, A_DATE, A_POSITIVE, A_NEGATIVE = range(8)
NOTE_ATTRS = ((A_APP, None), (A_TITLE, 64), (A_SUBTITLE, 64), (A_MESSAGE, 300), (A_DATE, None),
              (A_POSITIVE, None), (A_NEGATIVE, None))
APP_DISPLAY_NAME = 0
REPLY_TIMEOUT = 4.0  # an attribute request with no reply is given up
# the phone's ANCS error "Invalid Parameter" as Windows reports it (ATT error 0xA2): the notification is gone
# already (2026-12-11: iOS rebuilds the missed-call list right after a declined call and drops the old uids)
ATT_INVALID_PARAMETER = 0x806500A2
RETRY_FIRST, RETRY_MAX = 5.0, 60.0  # looking for the phone again after a lost connection


@dataclass
class Note:
    """One notification on the iPhone (text in memory only)."""
    uid: int
    category: int
    flags: int
    event: int = ADDED
    app_id: str = ""
    title: str = ""
    subtitle: str = ""
    message: str = ""
    date: str = ""  # yyyyMMdd'T'HHmmSS, the phone's local time
    positive: str = ""  # the action labels the phone offers ("Answer", "Decline", "Clear", ...)
    negative: str = ""
    received: float = field(default_factory=time.time)

    @property
    def is_call(self) -> bool:
        return self.category in CALLS

    @property
    def preexisting(self) -> bool:
        return bool(self.flags & F_PREEXISTING)

    @property
    def silent(self) -> bool:
        return bool(self.flags & F_SILENT)


# -- the wire format -------------------------------------------------------------------------------------
def parse_source(data: bytes) -> Optional[tuple[int, int, int, int, int]]:
    """A Notification Source packet -> (event, flags, category, count, uid); None if too short."""
    if len(data) < 8:
        return None
    return struct.unpack_from("<BBBBI", data)


def note_request(uid: int) -> bytes:
    """Get Notification Attributes for ``uid``: every attribute of ``NOTE_ATTRS``."""
    out = bytearray(struct.pack("<BI", 0, uid))
    for aid, maxlen in NOTE_ATTRS:
        out.append(aid)
        if maxlen is not None:
            out += struct.pack("<H", maxlen)
    return bytes(out)


def app_request(app_id: str) -> bytes:
    """Get App Attributes: the app's display name."""
    return b"\x01" + app_id.encode("utf-8") + b"\x00" + bytes([APP_DISPLAY_NAME])


def action_request(uid: int, positive: bool) -> bytes:
    """Perform Notification Action: positive (Answer, ...) or negative (Decline, Hang Up, Clear)."""
    return struct.pack("<BIB", 2, uid, 0 if positive else 1)


class DataParser:
    """Data Source bytes -> the replies to OUR requests. Phone Link's replies come on the same
    characteristic: each of our replies is found by its header (command, uid or app id, first attribute
    id) and read attribute by attribute; anything else is skipped."""

    MAX_BUFFER = 32 * 1024

    def __init__(self) -> None:
        self.buf = bytearray()
        self.notes: dict[int, float] = {}  # uid -> when asked
        self.apps: dict[str, float] = {}

    def expect_note(self, uid: int, now: Optional[float] = None) -> None:
        self.notes[uid] = time.monotonic() if now is None else now

    def expect_app(self, app_id: str, now: Optional[float] = None) -> None:
        self.apps[app_id] = time.monotonic() if now is None else now

    def forget(self, uid: int) -> None:
        self.notes.pop(uid, None)

    @property
    def waiting(self) -> bool:
        return bool(self.notes or self.apps)

    def expire(self, now: Optional[float] = None, timeout: float = REPLY_TIMEOUT) -> list:
        """Requests with no reply in time (given up); returns their keys."""
        now = time.monotonic() if now is None else now
        gone = [("note", u) for u, t in self.notes.items() if now - t > timeout]
        gone += [("app", a) for a, t in self.apps.items() if now - t > timeout]
        for kind, key in gone:
            (self.notes if kind == "note" else self.apps).pop(key, None)
        if not self.waiting:
            self.buf.clear()
        return gone

    @staticmethod
    def _attrs(buf: bytearray, off: int, ids: list[int]) -> Optional[tuple[dict[int, str], int] | str]:
        """Read attributes ``ids`` in order from ``off``: (values, end), "more" if cut short, or None if
        the bytes there aren't this reply."""
        out: dict[int, str] = {}
        for want in ids:
            if len(buf) < off + 3:
                return "more"
            aid, ln = struct.unpack_from("<BH", buf, off)
            if aid != want:
                return None
            if len(buf) < off + 3 + ln:
                return "more"
            out[aid] = bytes(buf[off + 3:off + 3 + ln]).decode("utf-8", "replace")
            off += 3 + ln
        return out, off

    def feed(self, data: bytes) -> list[tuple[str, Any, dict[int, str]]]:
        """Add Data Source bytes; returns the complete replies: ("note", uid, attrs) / ("app", app_id, attrs)."""
        if not self.waiting:
            return []  # nothing asked: these are someone else's replies
        self.buf += data
        out: list[tuple[str, Any, dict[int, str]]] = []
        progress = True
        while progress and self.waiting:
            progress = False
            for uid in list(self.notes):
                hit = self._find(struct.pack("<BI", 0, uid), [a for a, _ in NOTE_ATTRS])
                if hit is not None:
                    self.notes.pop(uid, None)
                    out.append(("note", uid, hit))
                    progress = True
            for app_id in list(self.apps):
                hit = self._find(b"\x01" + app_id.encode("utf-8") + b"\x00", [APP_DISPLAY_NAME])
                if hit is not None:
                    self.apps.pop(app_id, None)
                    out.append(("app", app_id, hit))
                    progress = True
        if not self.waiting:
            self.buf.clear()
        elif len(self.buf) > self.MAX_BUFFER:
            del self.buf[:-4096]
        return out

    def _find(self, header: bytes, ids: list[int]) -> Optional[dict[int, str]]:
        start = 0
        while True:
            at = self.buf.find(header, start)
            if at < 0:
                return None
            res = self._attrs(self.buf, at + len(header), ids)
            if isinstance(res, tuple):
                values, end = res
                del self.buf[at:end]
                return values
            if res == "more":
                return None  # wait for the rest
            start = at + 1  # same header, other attributes: another client's reply


def clean(s: str) -> str:
    """Without invisible formatting characters (Unicode Cf: WhatsApp's name starts with a left-to-right mark,
    which drew as nothing and broke its card, 2026-12-11), apart from the zero-width joiner inside emoji."""
    return "".join(c for c in s if c == "‍" or unicodedata.category(c) != "Cf").strip()


def note_from(attrs: dict[int, str], uid: int, category: int, flags: int, event: int) -> Note:
    def a(key: int) -> str:
        return clean(attrs.get(key, ""))

    return Note(uid=uid, category=category, flags=flags, event=event, app_id=attrs.get(A_APP, ""),
                title=a(A_TITLE), subtitle=a(A_SUBTITLE), message=a(A_MESSAGE),
                date=attrs.get(A_DATE, ""), positive=a(A_POSITIVE), negative=a(A_NEGATIVE))


def wanted(event: int, flags: int, category: int) -> bool:
    """Whether a Notification Source event is worth asking about: new ones, changes, and a call that is
    already ringing or under way when we connect (other pre-existing ones were there before). Missed calls that were there
    before too: iOS sends them again with the next one, as new ones, and ``notify`` has to know them then (0.9.2)."""
    if event == REMOVED:
        return False
    return not (flags & F_PREEXISTING) or category in CALLS or category == MISSED_CALL


# -- the link ------------------------------------------------------------------------------------------
PHONE_LINK_EXE = "phoneexperiencehost.exe"  # Phone Link's process: it shows the same notifications


def phone_link_running() -> bool:
    try:
        from phonyscreen import instances

        return PHONE_LINK_EXE in instances.running_names()
    except Exception:  # noqa: BLE001
        return False


SETUP_STATUS = {"not paired": "Not paired with Windows yet.",
                "no notifications shared": "Paired. Waiting for Allow on the iPhone.",
                "no bluetooth": "No Bluetooth on this PC: Skip."}


class NotReady(LookupError):
    """No paired iPhone offers ANCS; ``status``: "no bluetooth", "not paired" or "no notifications shared"."""

    def __init__(self, status: str, why: str) -> None:
        super().__init__(why)
        self.status = status


GATT_ANSWERS = {0: "answered without it", 1: "didn't answer", 2: "answered with an error",
                3: "Windows refused access"}  # GattCommunicationStatus, when no ANCS came with it


async def find_phone(phone_name: str = "", check_adapter: bool = False) -> tuple[Any, Any]:
    """The paired device that offers ANCS, an iPhone first (the one named ``phone_name`` before that):
    (BluetoothLEDevice, GattDeviceService); raises ``NotReady``."""
    from winrt.windows.devices.bluetooth import BluetoothAdapter, BluetoothCacheMode, BluetoothLEDevice
    from winrt.windows.devices.enumeration import DeviceInformation

    if check_adapter and await BluetoothAdapter.get_default_async() is None:
        raise NotReady("no bluetooth", "this PC has no Bluetooth (or it's turned off in Device Manager)")
    sel = BluetoothLEDevice.get_device_selector_from_pairing_state(True)
    infos = list(await DeviceInformation.find_all_async_aqs_filter(sel))
    if not infos:
        raise NotReady("not paired", "no paired Bluetooth LE device")
    name = (phone_name or "").casefold()
    infos.sort(key=lambda i: (not (name and i.name.casefold() == name), "iphone" not in i.name.casefold()))
    why = []  # for the log, a device by its kind: never its name or address
    for info in infos:
        kind = "iPhone" if "iphone" in info.name.casefold() or (name and info.name.casefold() == name) else "other device"
        dev = await BluetoothLEDevice.from_id_async(info.id)
        if dev is None:
            why.append(f"{kind}: couldn't be opened")
            continue
        res = await dev.get_gatt_services_for_uuid_async(ANCS_SERVICE, BluetoothCacheMode.UNCACHED)
        services = list(res.services) if res is not None and res.services is not None else []
        if services:
            return dev, services[0]
        why.append(f"{kind}: {GATT_ANSWERS.get(int(res.status), 'no answer known') if res is not None else 'no answer known'}")
        dev.close()
    # paired, but Share System Notifications is off, the phone is away or its Bluetooth is off
    raise NotReady("no notifications shared", f"no paired device offers ANCS ({', '.join(why)})")


def probe(phone_name: str = "", timeout: float = 10.0) -> tuple[str, str]:
    """For setup (any thread, blocks): ("ready", the device's name) or (a ``NotReady`` status, "")."""
    async def run() -> tuple[str, str]:
        dev, svc = await find_phone(phone_name, check_adapter=True)
        try:
            return "ready", str(dev.name or "iPhone")
        finally:
            with contextlib.suppress(Exception):
                svc.close()
            with contextlib.suppress(Exception):
                dev.close()

    try:
        return asyncio.run(asyncio.wait_for(run(), timeout))
    except NotReady as e:
        return e.status, ""
    except asyncio.TimeoutError:
        return "no notifications shared", ""  # Windows didn't get the phone's services in time: out of range


class AncsLink:
    """The Bluetooth connection to the paired iPhone's ANCS, on its own thread."""

    def __init__(self, on_event: Callable[[str, Any], None], phone_name: Optional[str] = None) -> None:
        self.on_event = on_event
        self.phone_name = phone_name
        self.status = "starting"
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop: Optional[asyncio.Event] = None
        self._cp: Any = None
        self._thread = threading.Thread(target=self._run, daemon=True, name="ancs")
        self.counts: dict[str, int] = {}

    # -- from the window thread ------------------------------------------------------------------
    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        loop, stop = self._loop, self._stop
        if loop is not None and stop is not None:
            loop.call_soon_threadsafe(stop.set)
        self._thread.join(timeout=3.0)

    def perform(self, uid: int, positive: bool) -> None:
        """Answer / Decline / Hang Up / Clear on the phone."""
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(lambda: keep(asyncio.ensure_future(self._write(action_request(uid, positive), "action"))))

    # -- the thread --------------------------------------------------------------------------------
    def _set_status(self, status: str) -> None:
        if status != self.status:
            self.status = status
            logger.info("notifications over Bluetooth: %s", status)
            self._emit("status", status)

    def _emit(self, kind: str, value: Any) -> None:
        try:
            self.on_event(kind, value)
        except Exception:  # noqa: BLE001 - never let the window's handler stop the link
            logger.exception("notifications: the window's handler failed")

    def _run(self) -> None:
        try:
            asyncio.run(self._main())
        except Exception:  # noqa: BLE001
            logger.exception("notifications over Bluetooth stopped")
            self._set_status("error")

    async def _main(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._loop.set_exception_handler(logsetup.asyncio_exception_handler)  # names a task that goes wrong
        self._stop = asyncio.Event()
        delay = RETRY_FIRST
        while not self._stop.is_set():
            t0 = time.monotonic()
            try:
                await self._session()
            except Exception as e:  # noqa: BLE001 - Bluetooth off, phone away, a WinRT error
                logger.info("notifications: Bluetooth session ended: %s", type(e).__name__ + (f": {e}" if str(e) else ""))
            if self._stop.is_set():
                break
            if time.monotonic() - t0 > 120:  # it had been connected a while: try again soon
                delay = RETRY_FIRST
            try:
                await asyncio.wait_for(self._stop.wait(), delay)
            except asyncio.TimeoutError:
                pass
            delay = min(RETRY_MAX, delay * 2)
        self._set_status("off")

    async def _find_phone(self) -> tuple[Any, Any]:
        """The paired iPhone that offers ANCS: (device, service), or raises LookupError (``NotReady``)."""
        try:
            return await find_phone(self.phone_name)
        except NotReady as e:
            self._set_status(e.status)
            raise

    async def _session(self) -> None:
        from winrt.windows.devices.bluetooth import BluetoothCacheMode, BluetoothConnectionStatus
        from winrt.windows.devices.bluetooth.genericattributeprofile import (
            GattClientCharacteristicConfigurationDescriptorValue as CCCD,
            GattCommunicationStatus,
            GattSession,
            GattSessionStatus,
            GattSharingMode,
        )
        from winrt.windows.storage.streams import DataReader

        loop = asyncio.get_running_loop()
        if self.status not in ("not paired", "no notifications shared"):
            self._set_status("connecting")
        dev, svc = await self._find_phone()
        session = None
        closed = asyncio.Event()
        parser = DataParser()
        sources: dict[int, tuple[int, int, int]] = {}  # uid -> (category, flags, event) while asking
        queue: asyncio.Queue = asyncio.Queue()
        tokens: list = []
        try:
            session = await GattSession.from_device_id_async(dev.bluetooth_device_id)
            session.maintain_connection = True  # Windows drops an idle LE link otherwise
            tokens.append(("session", session.add_session_status_changed(
                lambda s, a: loop.call_soon_threadsafe(closed.set) if a.status == GattSessionStatus.CLOSED else None)))
            tokens.append(("dev", dev.add_connection_status_changed(
                lambda d, a: loop.call_soon_threadsafe(closed.set)
                if d.connection_status == BluetoothConnectionStatus.DISCONNECTED else None)))
            await svc.open_async(GattSharingMode.SHARED_READ_AND_WRITE)  # Phone Link may have it open too
            chars = {c.uuid: c for c in (await svc.get_characteristics_async(BluetoothCacheMode.UNCACHED)).characteristics}
            ns, cp, ds = chars[NOTIFICATION_SOURCE], chars[CONTROL_POINT], chars[DATA_SOURCE]
            self._cp = cp

            def raw(buf: Any) -> bytes:
                r = DataReader.from_buffer(buf)
                out = bytearray(buf.length)
                r.read_bytes(out)
                return bytes(out)

            def on_ns(_c: Any, args: Any) -> None:
                data = raw(args.characteristic_value)
                loop.call_soon_threadsafe(handle_source, data)

            def on_ds(_c: Any, args: Any) -> None:
                data = raw(args.characteristic_value)
                loop.call_soon_threadsafe(handle_data, data)

            def handle_source(data: bytes) -> None:
                p = parse_source(data)
                if p is None:
                    return
                event, flags, category, _count, uid = p
                key = f"{('added', 'modified', 'removed')[event] if event < 3 else event} {CATEGORY_NAMES.get(category, category)}"
                self.counts[key] = self.counts.get(key, 0) + 1
                if event == REMOVED:
                    sources.pop(uid, None)
                    parser.forget(uid)
                    self._emit("removed", uid)
                    return
                if not wanted(event, flags, category):
                    return
                logger.debug("notification: %s%s", key, " (pre-existing)" if flags & F_PREEXISTING else "")
                sources[uid] = (category, flags, event)
                queue.put_nowait(("note", uid))

            def handle_data(data: bytes) -> None:
                for kind, key, attrs in parser.feed(data):
                    if kind == "note":
                        src = sources.pop(key, None)
                        if src is not None:
                            category, flags, event = src
                            self._emit("note", note_from(attrs, key, category, flags, event))
                    else:
                        self._emit("app", (key, clean(attrs.get(APP_DISPLAY_NAME, ""))))

            ds.add_value_changed(on_ds)
            ns.add_value_changed(on_ns)
            for c, what in ((ds, "data source"), (ns, "notification source")):
                st = await c.write_client_characteristic_configuration_descriptor_async(CCCD.NOTIFY)
                if st != GattCommunicationStatus.SUCCESS:
                    raise OSError(f"couldn't subscribe to the {what}: {GattCommunicationStatus(st).name}")
            self._set_status("connected")
            asked_apps: set[str] = set()

            async def worker() -> None:
                """One request at a time: the Data Source answers them in order."""
                while True:
                    kind, key = await queue.get()
                    if kind == "note":
                        if key not in sources:
                            continue  # removed meanwhile
                        parser.expect_note(key)
                        if not await self._write(note_request(key), "attributes"):
                            parser.forget(key)  # no reply will come: don't wait REPLY_TIMEOUT for it
                            sources.pop(key, None)
                            continue
                    else:
                        parser.expect_app(key)
                        await self._write(app_request(key), "app name")
                    end = time.monotonic() + REPLY_TIMEOUT
                    while parser.waiting and time.monotonic() < end:
                        await asyncio.sleep(0.05)
                    for gone_kind, gone in parser.expire():
                        logger.info("notifications: no reply to a %s request", gone_kind)
                        if gone_kind == "note":
                            sources.pop(gone, None)

            def ask_app(app_id: str) -> None:
                if app_id and app_id not in asked_apps:
                    asked_apps.add(app_id)
                    queue.put_nowait(("app", app_id))

            self._ask_app = ask_app
            task = asyncio.ensure_future(worker())
            try:
                stop_wait = asyncio.ensure_future(self._stop.wait())
                closed_wait = asyncio.ensure_future(closed.wait())
                await asyncio.wait({stop_wait, closed_wait}, return_when=asyncio.FIRST_COMPLETED)
                for f in (stop_wait, closed_wait):
                    f.cancel()
            finally:
                task.cancel()
            if not self._stop.is_set():
                self._set_status("connecting")
                logger.info("notifications: the phone's Bluetooth connection ended (%s)",
                            ", ".join(f"{k} {v}" for k, v in sorted(self.counts.items())) or "nothing received")
            with _quiet():
                for c in (ns, ds):
                    await c.write_client_characteristic_configuration_descriptor_async(CCCD.NONE)
        finally:
            self._cp = None
            self._ask_app = None
            with _quiet():
                for kind, tok in tokens:
                    if kind == "session" and session is not None:
                        session.remove_session_status_changed(tok)
                    elif kind == "dev":
                        dev.remove_connection_status_changed(tok)
            for obj in (svc, session, dev):
                with _quiet():
                    if obj is not None:
                        obj.close()

    _ask_app: Optional[Callable[[str], None]] = None

    def ask_app_name(self, app_id: str) -> None:
        """The app's display name ("app" event); once per connection."""
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(lambda: self._ask_app(app_id) if self._ask_app else None)

    async def _write(self, data: bytes, what: str) -> bool:
        from winrt.windows.devices.bluetooth.genericattributeprofile import GattCommunicationStatus, GattWriteOption
        from winrt.windows.storage.streams import DataWriter

        cp = self._cp
        if cp is None:
            logger.info("notifications: not connected; %s not sent", what)
            return False
        w = DataWriter()
        w.write_bytes(data)
        try:
            st = await cp.write_value_with_option_async(w.detach_buffer(), GattWriteOption.WRITE_WITH_RESPONSE)
        except OSError as e:
            if (getattr(e, "winerror", 0) or 0) & 0xFFFFFFFF == ATT_INVALID_PARAMETER:
                logger.debug("notifications: %s: that notification is gone already", what)
            else:
                logger.info("notifications: %s failed: %s", what, e)
            return False
        if st != GattCommunicationStatus.SUCCESS:
            logger.info("notifications: %s: %s", what, GattCommunicationStatus(st).name)
            return False
        if what == "action":
            logger.info("notifications: action sent")
        return True


class _quiet:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: Any) -> bool:
        return exc[0] is not None and issubclass(exc[0], Exception)
