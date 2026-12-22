"""Settings › Sound › "Sound on this PC" starts and stops the iPhone's sound stream at once (v0.8.3, known issue #315).
Until then the switch was only read when the streams started: turned on after a start with it off, the PC stayed
silent; turned off, the stream ran on, and a recording still had the sound."""

import asyncio
import threading
import time
from collections import deque

import pytest

from phonyscreen import audio, mirror


class Player:
    made: list = []
    slow_close = 0.0

    def __init__(self):
        self.enabled, self.ok, self.closed, self.pushed = True, True, False, 0
        Player.made.append(self)

    def start(self):
        return True

    def set_level(self, level):
        pass

    def set_enabled(self, on):
        self.enabled = on

    def push(self, pcm):
        self.pushed += 1

    def close(self):
        time.sleep(Player.slow_close)
        self.closed = True


class Transport:
    made: list = []

    def __init__(self):
        self.port, self.closed = 5000, False
        Transport.made.append(self)

    async def recv(self, size):
        await asyncio.sleep(0.005)
        if self.closed:
            raise OSError("closed")
        return bytes([0x80, 101, 0, 1]) + bytes(8) + b"sound"

    def close(self):
        self.closed = True


class Service:
    """The iPhone's display service: which sound streams it was asked for, and nothing else may be asked."""
    asked: list = []
    refuse = 0
    slow = 0.0

    def __init__(self, rsd):
        pass

    async def connect(self):
        pass

    async def close(self):
        pass

    async def start_audio_stream(self, **kw):
        await asyncio.sleep(Service.slow)
        if Service.refuse:
            Service.refuse -= 1
            raise RuntimeError("a phone or VoIP call is in progress")
        running = [t for t in Transport.made[:-1] if not t.closed]
        assert not running, "two sound streams at once"
        Service.asked.append("sound")
        return {"connection": {"streamConfig": {}}}

    @staticmethod
    async def stop_all_streams(rsd):
        Service.asked.append("stop all")


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    for cls, name, value in ((Player, "made", []), (Player, "slow_close", 0.0), (Transport, "made", []),
                             (Service, "asked", []), (Service, "refuse", 0), (Service, "slow", 0.0)):
        monkeypatch.setattr(cls, name, value)
    monkeypatch.setattr(audio, "AudioPlayer", Player)
    monkeypatch.setattr(audio, "AacEldDecoder", lambda: type("D", (), {"decode": staticmethod(lambda d: b"\x10\x27" * 960)})())
    monkeypatch.setattr(mirror.vs, "DisplayService", Service)
    monkeypatch.setattr(mirror.vs, "open_media_receiver", lambda svc, sizes: (Transport(), "fd00::2"))
    monkeypatch.setattr(mirror, "save_phone_muted", lambda muted, udid: None)


def make(on=True):
    """A real LeanMirror with only its connection faked: the video, the Mute key, the input queue."""
    m = mirror.LeanMirror.__new__(mirror.LeanMirror)
    m._rsd, m._sender_ip, m._shared_session_id, m.lost = None, "fd00::1", "s", None
    m._audio_tasks, m._audio_transport, m._audio_svc, m.player, m.recorder = [], None, None, None, None
    m._audio_rtp_highest_seq, m.pc_level = 0, 1.0
    m.sound_wanted, m.mute_phone_wanted, m._phone_muted = on, True, False
    m._sound_t = m.audible_t = m._mute_press_t = -1e9
    m._mute_fails, m._mute_lock = 0, asyncio.Lock()
    m.input_buf, m.video, m.presses = deque(), [], []
    m._loop, m.input_evt, m.stop_event = asyncio.get_running_loop(), asyncio.Event(), asyncio.Event()

    async def video(what):
        m.video.append(what)

    async def press():
        m.presses.append(time.perf_counter())

    m._start_video, m._stop_video, m._press_mute = lambda: video("start"), lambda: video("stop"), press
    m._warm_hid = lambda: None
    return m


def switch(m, on):
    """As the window does it: from another thread."""
    th = threading.Thread(target=m.set_sound, args=(on,))
    th.start()
    th.join()


async def settled(m, t=0.0):
    await asyncio.sleep(t)
    for _ in range(400):
        await asyncio.sleep(0.005)
        if not m.__dict__.get("_spawned"):
            return
    raise AssertionError("still busy")


def running():
    return [t for t in Transport.made if not t.closed]


def test_on_after_a_start_with_it_off_starts_the_sound():
    async def main():
        m = make(on=False)
        await m._first_streams()
        assert m.player is None and not Transport.made
        switch(m, True)
        await settled(m)
        assert m.player is not None and len(running()) == 1 and Service.asked == ["sound"]
        await asyncio.sleep(0.05)
        assert m.player.pushed  # it plays
        assert m.video == ["start"]  # the picture wasn't touched
        await m._stop_lean_audio()

    asyncio.run(main())


def test_off_stops_only_the_sound_and_on_starts_it_again():
    async def main():
        m = make()
        await m._first_streams()
        first = m.player
        switch(m, False)
        await settled(m)
        assert m.player is None and not running() and first.closed and not m._audio_tasks
        assert not m.sound_here
        switch(m, True)
        await settled(m)
        assert m.player is not None and m.player is not first and len(running()) == 1
        assert Service.asked == ["sound", "sound"]  # never "stop all": that would stop the picture too
        assert m.video == ["start"]
        await m._stop_lean_audio()

    asyncio.run(main())


def test_off_gives_the_iphone_its_speaker_back_at_once():
    """Not after the stop, however long that takes, and not through post_input (it counts as input the iPhone never
    answers: on a still screen the watchdog would restart the picture)."""
    async def main():
        m = make()
        Player.slow_close = 0.3
        await m._first_streams()
        await asyncio.sleep(0.05)  # sound is heard
        loop = asyncio.create_task(m._phone_mute_loop())
        await asyncio.sleep(0.15)
        assert m._phone_muted and len(m.presses) == 1
        await asyncio.sleep(mirror.MUTE_MIN_GAP)
        before, t0 = m.last_input_t, time.perf_counter()
        switch(m, False)
        assert m.audible_t < t0 + 0.01
        await asyncio.sleep(0.2)
        assert not m._phone_muted and len(m.presses) == 2 and m.presses[-1] - t0 < 0.2
        assert ("phone_mute_sync",) in m.input_buf  # also right away, not only on the loop's next look
        assert m.last_input_t == before
        await settled(m)
        loop.cancel()

    asyncio.run(main())


def test_the_picture_runs_on_while_the_sound_output_closes():
    async def main():
        m = make()
        Player.slow_close = 0.25
        await m._first_streams()
        switch(m, False)
        longest, last = 0.0, time.perf_counter()
        for _ in range(40):
            await asyncio.sleep(0.005)
            now = time.perf_counter()
            longest, last = max(longest, now - last), now
        assert longest < 0.15  # the loop the picture arrives on never waited for the close
        await settled(m)

    asyncio.run(main())


@pytest.mark.parametrize("taps", [2, 3, 6, 7])
def test_quick_taps_end_where_the_switch_is(taps):
    async def main():
        m = make()
        Service.slow, Player.slow_close = 0.02, 0.01
        await m._first_streams()
        on = True
        for _ in range(taps):
            on = not on
            switch(m, on)
            await asyncio.sleep(0.004)
        await settled(m)
        assert (m.player is not None) == on and len(running()) == (1 if on else 0)
        if on:
            assert m.player.enabled
            await asyncio.sleep(0.05)
            assert m.player.pushed
        await m._stop_lean_audio()
        assert all(p.closed for p in Player.made)

    asyncio.run(main())


def test_while_paused_it_is_only_noted():
    async def main():
        m = make(on=False)
        await m._first_streams()
        await m._set_tray_paused(True)
        switch(m, True)
        await settled(m)
        assert m.player is None  # hidden: nothing may stream (the iPhone's camera would go black)
        await m._set_tray_paused(False)
        assert m.player is not None and len(running()) == 1
        await m._set_idle_paused(True)
        switch(m, False)
        await settled(m)
        await m._set_idle_paused(False)
        assert m.player is None and not running()
        assert Service.asked.count("sound") == 1

    asyncio.run(main())


def test_a_pause_and_the_switch_at_once():
    async def main():
        m = make(on=False)
        await m._first_streams()
        Service.slow = 0.03
        switch(m, True)
        await asyncio.sleep(0.01)  # the sound is starting as the camera opens
        await m._pause_for_camera()
        await settled(m)
        assert m.player is None and not running()

    asyncio.run(main())


def test_before_and_during_the_first_start():
    async def main():
        m = make(on=False)
        switch(m, True)  # connected, nothing started yet: the first start reads it
        await settled(m)
        assert not Transport.made
        Service.slow = 0.03
        first = asyncio.create_task(m._first_streams())
        await asyncio.sleep(0.01)
        switch(m, False)  # while the sound starts
        await first
        await settled(m)
        assert m.player is None and not running()
        m2 = make()
        m2._loop = None  # not connected: only noted
        m2.set_sound(False)
        assert m2.sound_wanted is False

    asyncio.run(main())


def test_a_refused_start_leaves_the_mirror_running_and_can_be_tried_again():
    async def main():
        m = make(on=False)
        await m._first_streams()
        Service.refuse = 1  # a call is in progress
        switch(m, True)
        await settled(m)
        assert m.player is None and not running() and all(p.closed for p in Player.made) and m.lost is None
        switch(m, False)
        switch(m, True)
        await settled(m)
        assert m.player is not None and len(running()) == 1
        await m._stop_lean_audio()

    asyncio.run(main())


def test_closing_leaves_no_sound_behind():
    async def main():
        m = make(on=False)
        await m._first_streams()
        Service.slow = 0.05
        switch(m, True)
        await asyncio.sleep(0.02)
        m.stop_event.set()  # PhonyScreen closes while the sound starts
        await m._stop_lean_audio()  # (the teardown's)
        await settled(m)
        assert m.player is None and not running() and all(p.closed for p in Player.made)
        switch(m, True)  # after that, nothing starts
        await settled(m)
        assert m.player is None and not running()

    asyncio.run(main())
