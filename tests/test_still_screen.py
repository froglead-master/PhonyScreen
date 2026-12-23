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


# -- what isn't input to the iPhone (known issue #343) -----------------------------------------------------------------
NOT_INPUT = [("focus_lost",), ("clip_to_phone", "copied on the PC"), ("clip_image_to_phone", b"png")]


def wired(m):
    """``m`` with a real way for events to go: ``post_input`` -> ``input_buf`` (nothing takes them out)."""
    m._loop, m.input_evt, m.input_buf, m.pump = asyncio.get_running_loop(), asyncio.Event(), [], None
    m.camera_paused = m.tray_paused = m.idle_paused = False
    return m


@pytest.mark.parametrize("event", NOT_INPUT, ids=lambda e: e[0])
def test_switching_windows_doesnt_restart_a_still_screen(fast, event):
    """Losing the focus, and Windows' clipboard sent as it comes back: nothing on the iPhone's screen answers them, so
    the watchdog restarted a still picture for them ~6 s later, with iOS's banner."""
    async def run():
        m = wired(bare_mirror())
        m.post_input(*event)
        await watch(m, 1.0)
        assert list(m.input_buf) == [event]  # still passed on
        assert m.restarts == []

    asyncio.run(run())


@pytest.mark.parametrize("event", [("touch", "mouse", "down", 0.5, 0.5, 0.0), ("key", True, 97), ("button", (12, 64)),
                                   ("type_text", "\u00e7"), ("type_keys", [97]), ("app_switcher",)], ids=lambda e: e[0])
def test_real_input_still_counts(fast, event):
    async def run():
        m = wired(bare_mirror())
        m.post_input("clip_to_phone", "copied on the PC")  # (one before it takes nothing away)
        m.post_input(*event)
        await watch(m, 1.0)
        assert m.restarts and m.restarts[0].startswith("no video")

    asyncio.run(run())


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
