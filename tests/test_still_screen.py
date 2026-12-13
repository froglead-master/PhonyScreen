"""A still phone screen sends no video: the watchdog must not restart such a stream (each restart posts iOS's
"viewed remotely" banner). The phone's RTCP reports, about one a second, say the stream is alive."""

import asyncio
import struct
import time

import pytest

from phonyscreen import mirror
from phonyscreen import viewer


def bare_mirror(**attrs):
    """A LeanMirror with only what the watchdog and still_screen use (no phone)."""
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    now = time.perf_counter()
    m.backlight = "activeOn"
    m.dirty_since = 0.0
    m.last_feed_t = m.last_frame_t = m.feed_since = now - 30.0  # no video for a long time
    m.restart_t = 0.0
    m.status = ""
    m.restarts = []

    async def restart(why):
        m.restarts.append(why)
        m.restart_t = time.perf_counter()

    m._restart_stream = restart
    m.__dict__.update(attrs)
    return m


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(mirror, "STALL_SECONDS", 0.3)
    monkeypatch.setattr(mirror, "RESTART_BACKOFF", 0.1)
    monkeypatch.setattr(mirror, "RTCP_ALIVE", 0.5)


async def watch(m, seconds, reports=True):
    """Run the watchdog for a while; the phone's RTCP reports arrive every 0.1 s if ``reports``."""

    async def phone():
        while True:
            if reports:
                m.phone_rtcp_t = time.perf_counter()
            await asyncio.sleep(0.1)

    feeder = asyncio.ensure_future(phone())
    try:
        await asyncio.wait_for(m._watchdog(), seconds)
    except asyncio.TimeoutError:
        pass
    finally:
        feeder.cancel()


def test_still_screen_is_not_restarted(fast):
    m = bare_mirror()
    asyncio.run(watch(m, 1.0))
    assert m.restarts == []


def test_dead_stream_is_still_restarted(fast):
    m = bare_mirror()
    asyncio.run(watch(m, 1.0, reports=False))
    assert m.restarts and m.restarts[0].startswith("no video")


def test_asleep_phone_keeps_the_old_rule(fast):
    m = bare_mirror(backlight="inactiveOn")
    asyncio.run(watch(m, 1.0))
    assert m.restarts


def test_phone_that_does_not_say_keeps_the_old_rule(fast):
    m = bare_mirror(backlight=None)
    asyncio.run(watch(m, 1.0))
    assert m.restarts


def test_unanswered_input_restarts(fast):
    """A touch the phone never answers with a picture: the stream may be stuck after all."""
    m = bare_mirror()
    m.last_input_t = time.perf_counter()  # after the video stopped
    asyncio.run(watch(m, 1.0))
    assert m.restarts


def test_answered_input_does_not_count(monkeypatch):
    monkeypatch.setattr(mirror, "STALL_SECONDS", 0.3)
    now = time.perf_counter()
    m = bare_mirror(last_input_t=now - 20.0, last_feed_t=now - 10.0, phone_rtcp_t=now)
    assert m.still_screen(now)  # the input before the last video was answered
    m.last_input_t = now - 1.0
    assert not m.still_screen(now)  # one after it, unanswered for longer than STALL_SECONDS


class FakeTransport:
    def __init__(self, packets):
        self.packets = list(packets)

    async def recv(self):
        if not self.packets:
            raise OSError("closed")
        return self.packets.pop(0)


def test_rtcp_reports_are_noted():
    sr = struct.pack("!BBHII", 0x80, 200, 6, 1234, 0) + bytes(20)  # a sender report
    rtp = struct.pack("!BBHII", 0x80, 96, 1, 0, 1234) + b"\x02\x01" + bytes(10)  # a video packet (PT 96)
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m._rtp_highest_seq = 0
    m.phone_rtcp_t = 0.0
    m._decoder = None

    asyncio.run(m._udp_recv_and_pipe(FakeTransport([rtp])))
    assert m.phone_rtcp_t == 0.0  # a video packet is not a report
    asyncio.run(m._udp_recv_and_pipe(FakeTransport([rtp, sr])))
    assert m.phone_rtcp_t > 0.0
