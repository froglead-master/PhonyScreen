"""Setup asks the iPhone and Apple's service itself, and says which error it was (0.9.1, roadmap 10j).

Until 0.9.0 setup ran pymobiledevice3 as a program and only looked at "worked or not": a pairing that Apple's service couldn't
save (its answer 183: the older file is still there, known issue #383) looked like "Waiting for Trust" for good, and every try
asked the iPhone for a new pairing.

Each function here blocks (setup's own thread) and raises ``Failed``: ``kind`` says what to tell the user (setupproblem.py),
``code`` is for the small line and the log. A code is a class name, lockdown's own word or a number, never an error's text:
that can hold the iPhone's number. Nothing of a pairing record is ever logged.

Waiting for the user is no error, however long it takes: once the iPhone has been asked (``trust``) only its answer, the cable or
the window's end stops the wait. "Not answering" is only said about the questions before that."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import plistlib
import re
import time
from typing import Any, Awaitable, Callable, Optional

from phonyscreen.connectproblem import refused_save

logger = logging.getLogger(__name__)

ANSWER_SECONDS = 40.0  # a question the iPhone answers by itself, without the user
APPLE_SECONDS = 30.0  # Apple's service
WIFI_SECONDS = 30.0
PROBE_SECONDS = 10.0  # Apple's service again, after something else went wrong
STORED_SECONDS = 10.0
STORED_TRIES, STORED_WAIT = 6, 1.0  # Apple's service may give a new record back only seconds after it took it
BROKEN = {"ConnectionTerminatedError", "StreamClosedError", "ConnectionResetError", "ConnectionAbortedError", "BrokenPipeError",
          "IncompleteReadError"}
BREAKS, BREAK_WAIT = 5, 2.0  # a connection broken this often in a row is an error; the pause before the next (three without a
# pause were used up within 0.3 s, and a slow tapper saw an error: GitHub's test run, 2026-12-25)
BREAK_LASTED = 10.0  # one that held this long before it broke starts the count again: a long wait may see many
CABLE_EVERY = 2.0  # how often the wait for Trust looks whether the iPhone is still on the cable
CABLE_SECONDS, CABLE_MISSES = 5.0, 3  # ... and when Apple's service itself has gone quiet


class Failed(Exception):
    """``kind``: apple (its service isn't there), service (it's there and fails: never the iPhone's fault), silent, gone (off the cable), locked, denied, unpaired, save (Apple's service refused the
    pairing: ``number``), kept (it said yes and kept the old one), other."""

    def __init__(self, kind: str, code: str = "", number: Optional[int] = None) -> None:
        super().__init__(f"{kind}: {code}")
        self.kind, self.code, self.number = kind, code, number


class Stopped(Exception):
    """The setup window closed."""


_KINDS = {"ConnectionFailedToUsbmuxdError": "apple", "PasswordRequiredError": "locked", "PasscodeRequiredError": "locked",
          "UserDeniedPairingError": "denied", "NotPairedError": "unpaired", "NoDeviceConnectedError": "gone", "DeviceNotFoundError": "gone",
          "BadDevError": "gone"}
_WORDS = {"PasswordRequiredError": "PasswordProtected", "PasscodeRequiredError": "PasscodeRequired",
          "UserDeniedPairingError": "UserDeniedPairing"}  # as the iPhone says them


def failed(e: BaseException, seconds: float = ANSWER_SECONDS) -> Failed:
    """An exception as a ``Failed``, without its text."""
    if isinstance(e, Failed):
        return e
    number = refused_save(str(e))  # (by its text: a number can also pick another class, 5 is "no such service" there)
    if number is not None:
        return Failed("save", f"error {number}", number)
    if isinstance(e, (asyncio.TimeoutError, TimeoutError)):
        return Failed("silent", f"No answer within {seconds:.0f} seconds")
    name = type(e).__name__
    word = str(getattr(e, "error", "") or "")
    code = _WORDS.get(name) or (word if re.fullmatch(r"[A-Za-z]{3,40}", word) else name)
    return Failed(_KINDS.get(name, "other"), code)


async def _within(what: Awaitable[Any], seconds: float) -> Any:
    try:
        return await asyncio.wait_for(what, seconds)
    except ImportError:
        raise
    except Exception as e:  # noqa: BLE001 - every error gets its words
        raise failed(e, seconds) from e


def _run(job: Awaitable[Any]) -> Any:
    return asyncio.run(job)  # type: ignore[arg-type]


# -- Apple's service ------------------------------------------------------------------------------------------------
OURS = ("apple", "service")  # kinds that are about Apple's service on this PC, not about the iPhone


async def _cable(seconds: float) -> dict[str, int]:
    from pymobiledevice3 import usbmux

    try:
        return {d.serial: d.devid for d in await _within(usbmux.list_devices(), seconds) if d.is_usb}
    except Failed as f:  # only Apple's service was asked: whatever went wrong is about it
        raise f if f.kind == "apple" else Failed("service", f.code) from f


def cable(seconds: float = APPLE_SECONDS) -> dict[str, int]:
    """The iPhones on the cable: their numbers, each with the one Windows gave this plugging-in (another after the next)."""
    return _run(_cable(seconds))


NO_RECORD = 2  # what usbmuxd answers when it has no pairing for an iPhone ("no such file")


async def _stored(udid: str) -> tuple[str, Optional[dict[str, Any]]]:
    """The pairing Apple's service has for this iPhone: ("has", the record), ("none", None) only when it clearly says so, else
    (why it isn't known, None): it didn't answer, refused, or its answer can't be read."""
    from pymobiledevice3 import usbmux

    async def ask() -> dict[str, Any]:
        async with await usbmux.create_mux() as mux:
            if not isinstance(mux, usbmux.PlistMuxConnection):
                return {}
            await mux._send({"MessageType": "ReadPairRecord", "PairRecordID": udid})  # (get_pair_record makes one error of all)
            return await mux._receive(mux._tag - 1)

    try:
        answer = await asyncio.wait_for(ask(), STORED_SECONDS)
        if answer.get("PairRecordData") is not None:
            return "has", plistlib.loads(answer["PairRecordData"])
    except ImportError:
        raise
    except Exception as e:  # noqa: BLE001 - not knowing is an answer of its own here
        return type(e).__name__, None
    number = answer.get("Number")
    return ("none" if number == NO_RECORD else f"error {number}" if isinstance(number, int) else "no clear answer"), None


# -- the iPhone -------------------------------------------------------------------------------------------------------
async def _open(udid: str) -> Any:
    """A connection over the cable that never pairs by itself (``.paired`` says whether the iPhone took our pairing)."""
    from pymobiledevice3.lockdown import create_using_usbmux

    return await _within(create_using_usbmux(serial=udid, autopair=False, connection_type="USB"), ANSWER_SECONDS)


async def _with(udid: str, ask: Callable[[Any], Awaitable[Any]], paired: bool = True) -> Any:
    phone = None
    try:
        phone = await _open(udid)
        if paired and not phone.paired:
            raise Failed("unpaired", "NotPaired")
        return await ask(phone)
    except Failed as f:
        if f.kind in ("silent", "other"):  # the way to the iPhone goes through Apple's service: is that what fails? (then it says so)
            await _cable(PROBE_SECONDS)
            if f.kind == "silent" and (await _stored(udid))[0] == "TimeoutError":  # (its first question goes there: the pairing)
                raise Failed("service", f.code) from f
        raise
    finally:
        if phone is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(phone.close(), 5.0)


def details(udid: str) -> dict[str, Any]:
    """What the iPhone says about itself without Trust: its name, iOS version, number."""
    async def ask(phone: Any) -> dict[str, Any]:
        return dict(phone.short_info)

    return _run(_with(udid, ask, paired=False))


def ready(udid: str) -> None:
    """The iPhone answers and trusts this PC."""
    async def ask(phone: Any) -> None:
        return None

    _run(_with(udid, ask))


def can_connect(udid: str) -> None:
    """The tunnel over the cable can start without the iPhone asking for Trust: it takes our pairing, and Apple's service has one (the
    Tunnel service's helper may see only that one). Else ``Failed``. Never pairs."""
    async def ask(phone: Any) -> None:
        says, _record = await _stored(udid)
        if says != "has":  # (not known counts as no: the helper would ask the iPhone)
            raise Failed("unpaired" if says == "none" else "service", says)

    _run(_with(udid, ask))


def trust(udid: str, waiting: Callable[[], None], stopped: Callable[[], bool] = lambda: False) -> None:
    """The iPhone trusts this PC and Apple's service has the pairing. Asks the iPhone if it doesn't: ``waiting`` is called as the
    question goes out, and then it waits as long as the user needs."""
    _run(_trust(udid, waiting, stopped))


async def _trust(udid: str, waiting: Callable[[], None], stopped: Callable[[], bool]) -> None:
    breaks = 0  # in a row, each soon after the connection was made
    while True:  # a connection that breaks while the user is still tapping is no error of theirs: once more, after a moment
        began = time.monotonic()
        try:
            await _ask_for_trust(udid, waiting, stopped)
            return
        except Failed as f:
            if f.kind != "other" or f.code not in BROKEN:
                raise
            breaks = 1 if time.monotonic() - began >= BREAK_LASTED else breaks + 1
            if breaks >= BREAKS:
                raise
            logger.info("setup: the connection broke while waiting for Trust (%s): once more", f.code)
        again = time.monotonic() + BREAK_WAIT
        while time.monotonic() < again:
            if stopped():
                raise Stopped
            await asyncio.sleep(min(0.1, BREAK_WAIT))


async def _ask_for_trust(udid: str, waiting: Callable[[], None], stopped: Callable[[], bool]) -> None:
    async def ask(phone: Any) -> None:
        if phone.paired:
            await _hand_over(udid, phone)
            return
        # It has to answer a question of its own first: from here on, silence means that it waits for the user.
        await _within(phone.get_value("", "DevicePublicKey"), ANSWER_SECONDS)
        waiting()
        plugged = (await _cable(APPLE_SECONDS)).get(udid)
        pairing = asyncio.ensure_future(phone.pair())
        look, misses = time.monotonic() + CABLE_EVERY, 0
        try:
            while not pairing.done():
                await asyncio.wait({pairing}, timeout=0.2)
                if stopped():
                    raise Stopped
                if not pairing.done() and time.monotonic() >= look:
                    try:
                        gone, misses = (await _cable(CABLE_SECONDS)).get(udid) != plugged, 0
                    except Failed:  # Apple's service is busy for a moment: the wait goes on. Failing for good, the iPhone's answer
                        gone, misses = False, misses + 1  # can't come through it any more
                        if misses >= CABLE_MISSES:
                            raise
                    if gone:
                        raise _Unplugged
                    look = time.monotonic() + CABLE_EVERY
        except _Unplugged:
            raise Failed("gone", "unplugged") from None
        finally:
            if not pairing.done():
                pairing.cancel()
                with contextlib.suppress(BaseException):
                    await pairing
        e = pairing.exception()
        if e is not None:
            f = failed(e)
            if f.kind == "other" and (await _cable(PROBE_SECONDS)).get(udid) != plugged:  # the connection broke with the cable
                f = Failed("gone", "unplugged")
            raise f from e
        if not await _within(phone.validate_pairing(), ANSWER_SECONDS):
            raise Failed("other", "FatalPairingError")
        await _check_stored(udid, phone)

    await _with(udid, ask, paired=False)


class _Unplugged(Exception):
    pass


async def _check_stored(udid: str, phone: Any) -> None:
    """Apple's service said it saved the new pairing: does it really have that one? (The HostID says nothing: pymobiledevice3 uses
    the old one again.)"""
    ours = (phone.pair_record or {}).get("HostCertificate")
    says, stored = "", None
    for n in range(STORED_TRIES):
        if n:
            await asyncio.sleep(STORED_WAIT)
        says, stored = await _stored(udid)
        if stored is not None and stored.get("HostCertificate") == ours:
            return
    if stored is not None:
        raise Failed("kept", "the older pairing is still there")
    logger.info("setup: Apple's service doesn't give the new pairing back (%s)", says)  # (our own copy works: no reason to stop here)


async def _hand_over(udid: str, phone: Any) -> None:
    """The iPhone takes our own copy of the pairing and Apple's service has none (the older file was moved away, #383): it gets
    ours, or the Tunnel service, which only sees Apple's, would ask the iPhone once more. Only when it clearly says that it has
    none: where it has one, doesn't answer or refuses, nothing is written."""
    from pymobiledevice3 import pair_records

    says, _record = await _stored(udid)
    if says == "has" or phone.pair_record is None:
        return
    if says != "none":
        logger.info("setup: Apple's service doesn't say whether it has the pairing (%s): nothing written", says)
        return
    if os.path.lexists(pair_records.device_file_path(pair_records.OSUTILS.pair_record_path, udid, ".plist")):
        logger.info("setup: Apple's service says it has no pairing, but there is a file: nothing written")
        return
    logger.info("setup: Apple's service gets the pairing the iPhone already trusts")
    try:
        await _within(phone.save_pair_record(), APPLE_SECONDS)
    except Failed as f:  # (a file of our own that can't be written stays what it is)
        if f.kind == "silent" or f.kind == "other" and f.code in BROKEN:
            raise Failed("service", f.code) from f
        raise


def developer_mode(udid: str, reveal: bool) -> bool:
    """Whether Developer Mode is on; ``reveal`` first makes its switch show in the iPhone's Settings."""
    async def ask(phone: Any) -> bool:
        if reveal:
            from pymobiledevice3.services.amfi import AmfiService

            await _within(AmfiService(phone).reveal_developer_mode_option_in_ui(), ANSWER_SECONDS)
        return bool(await _within(phone.get_developer_mode_status(), ANSWER_SECONDS))

    return _run(_with(udid, ask))


def wifi_on(udid: str) -> None:
    """The iPhone accepts connections over Wi-Fi from now on; ``Failed`` too when it doesn't say so in time."""
    async def ask(phone: Any) -> None:
        async def both() -> bool:
            await phone.set_enable_wifi_connections(True)
            return bool(await phone.get_enable_wifi_connections())

        if not await _within(both(), WIFI_SECONDS):
            raise Failed("other", "EnableWifiConnections: off")

    _run(_with(udid, ask))
