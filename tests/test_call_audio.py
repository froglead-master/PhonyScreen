"""The iPhone's speaker is muted only while its sound plays on the PC, so calls (whose audio iOS
leaves out of the mirrored sound) are heard on the phone (2026-12-01 call bug)."""

import asyncio
import threading

import numpy as np
import pytest

from pymobiledevice3.remote.core_device import hid_service as hs

from phonyscreen import mirror
from phonyscreen import viewer


def pcm(level: int, n: int = 480) -> bytes:
    a = np.zeros(n * 2, np.int16)
    a[::7] = level
    return a.tobytes()


def test_frame_is_sound():
    assert not mirror.frame_is_sound(pcm(0))
    assert not mirror.frame_is_sound(pcm(20))  # dither / noise floor
    assert mirror.frame_is_sound(pcm(2000))
    assert mirror.frame_is_sound(pcm(-3000))
    assert not mirror.frame_is_sound(b"")


def test_mute_only_while_sound_plays():
    s = mirror.SILENT_UNMUTE
    assert mirror.phone_should_mute(True, last_sound=10.0, now=10.0)
    assert mirror.phone_should_mute(True, last_sound=10.0, now=10.0 + s - 0.1)  # short pauses keep it muted
    assert not mirror.phone_should_mute(True, last_sound=10.0, now=10.0 + s + 0.1)  # a call: speaker back
    assert not mirror.phone_should_mute(False, last_sound=10.0, now=10.0)  # setting off


class Player:
    ok = True


def make_mirror(clock):
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m.mute_phone_wanted = m.sound_wanted = True
    m.player = Player()
    m._phone_muted = False
    m._mute_lock = asyncio.Lock()
    m._sound_t = -1e9
    m._mute_press_t = -1e9
    m.presses = []
    m.fail_next = 0
    m._mute_fails = 0
    m.saved = []

    class Rsd:
        udid = "PHONE-1"

    m._rsd = Rsd()

    async def press():
        if m.fail_next:
            m.fail_next -= 1
            raise ConnectionResetError("the button connection broke")
        m.presses.append(clock["t"])

    m._press_mute = press
    return m


@pytest.fixture(autouse=True)
def no_config(monkeypatch):
    saved = []
    monkeypatch.setattr(mirror, "save_phone_muted", lambda muted, udid: saved.append((muted, udid)))
    return saved


def test_a_call_unmutes_the_phone(monkeypatch):
    clock = {"t": 100.0}
    monkeypatch.setattr(viewer.time, "perf_counter", lambda: clock["t"])
    m = make_mirror(clock)

    async def step(dt):
        clock["t"] += dt
        await m._sync_phone_mute()

    async def scenario():
        await step(0.0)
        assert not m._phone_muted and not m.presses  # nothing plays yet: the phone isn't muted
        m._sound_t = clock["t"]  # music starts on the PC
        await step(0.05)
        assert m._phone_muted and len(m.presses) == 1
        for _ in range(20):  # music keeps playing
            m._sound_t = clock["t"]
            await step(0.1)
        assert m._phone_muted and len(m.presses) == 1
        # a call comes in: the mirrored sound goes silent
        for _ in range(int(mirror.SILENT_UNMUTE / 0.1) - 2):
            await step(0.1)
        assert m._phone_muted  # not yet: a pause in the music
        for _ in range(5):
            await step(0.1)
        assert not m._phone_muted and len(m.presses) == 2  # speaker back: the caller is heard on the phone
        m._sound_t = clock["t"]  # sound again right away: the minimum gap holds the press back
        await step(0.05)
        assert not m._phone_muted
        await step(mirror.MUTE_MIN_GAP)
        assert m._phone_muted and len(m.presses) == 3

    asyncio.run(scenario())


def test_closing_unmutes_at_once(monkeypatch):
    clock = {"t": 50.0}
    monkeypatch.setattr(viewer.time, "perf_counter", lambda: clock["t"])
    m = make_mirror(clock)
    m._phone_muted, m._sound_t, m._mute_press_t = True, 50.0, 50.0
    m.mute_phone_wanted = False

    asyncio.run(m._sync_phone_mute(force=True))
    assert not m._phone_muted and len(m.presses) == 1


# -- 2026-12-01 regression: the phone left muted by an earlier window, presses that didn't land ----


def test_a_failed_press_keeps_the_state_and_is_tried_again(monkeypatch, no_config):
    clock = {"t": 10.0}
    monkeypatch.setattr(viewer.time, "perf_counter", lambda: clock["t"])
    m = make_mirror(clock)
    m._sound_t = clock["t"]  # sound plays
    m.fail_next = 1

    async def scenario():
        with pytest.raises(ConnectionResetError):
            await m._sync_phone_mute()
        assert not m._phone_muted and not m.presses and not no_config  # not counted, not saved
        clock["t"] += mirror.MUTE_MIN_GAP
        m._sound_t = clock["t"]
        await m._sync_phone_mute()
        assert m._phone_muted and len(m.presses) == 1
        assert no_config == [(True, "PHONE-1")]  # saved for the next launch

    asyncio.run(scenario())


def test_the_loop_retries_failed_presses(monkeypatch):
    m = make_mirror({"t": 0.0})
    m._sound_t = viewer.time.perf_counter() + 3600  # sound "now" for the whole test
    m.fail_next = 2

    async def scenario():
        task = asyncio.create_task(m._phone_mute_loop())
        for _ in range(100):
            await asyncio.sleep(0.05)
            if m._phone_muted:
                break
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    monkeypatch.setattr(mirror, "MUTE_MIN_GAP", 0.0)
    asyncio.run(scenario())
    assert m._phone_muted and len(m.presses) == 1 and m._mute_fails == 0


def test_a_phone_left_muted_is_unmuted_by_the_next_launch(monkeypatch, no_config):
    """The owner's session: the first window's unmute never reached the phone. The next launch
    reads that from config.json, so it unmutes when nothing plays and mutes when sound plays,
    instead of every press doing the opposite."""
    assert mirror.saved_phone_muted({"phone_muted": "PHONE-1"}, "PHONE-1")
    assert not mirror.saved_phone_muted({"phone_muted": "OTHER"}, "PHONE-1")  # another phone
    assert not mirror.saved_phone_muted({"phone_muted": None}, "PHONE-1")
    assert not mirror.saved_phone_muted({}, "PHONE-1")
    assert mirror.saved_phone_muted({"phone_muted": True}, None)

    clock = {"t": 100.0}
    monkeypatch.setattr(viewer.time, "perf_counter", lambda: clock["t"])
    m = make_mirror(clock)
    m._phone_muted = mirror.saved_phone_muted({"phone_muted": "PHONE-1"}, m._rsd.udid)

    async def scenario():
        await m._sync_phone_mute()  # start: nothing plays
        assert not m._phone_muted and len(m.presses) == 1  # the phone gets its sound back
        assert no_config[-1] == (False, "PHONE-1")
        clock["t"] += 5.0
        m._sound_t = clock["t"]  # a YouTube video starts
        await m._sync_phone_mute()
        assert m._phone_muted and len(m.presses) == 2  # really muted now (two presses from muted)

    asyncio.run(scenario())


def test_sound_off_still_unmutes_a_phone_left_muted(monkeypatch):
    clock = {"t": 100.0}
    monkeypatch.setattr(viewer.time, "perf_counter", lambda: clock["t"])
    m = make_mirror(clock)
    m.player = None  # sound off: no player
    m._phone_muted = True
    asyncio.run(m._sync_phone_mute())
    assert not m._phone_muted and len(m.presses) == 1


class FakeIndigo:
    made = []

    def __init__(self, rsd):
        self.sent, self.closed, self.broken = [], False, False
        FakeIndigo.made.append(self)

    async def connect(self):
        pass

    async def send_button(self, page, code, state):
        if self.broken:
            raise ConnectionResetError("gone")
        self.sent.append((page, code, state))

    async def close(self):
        self.closed = True


def test_mute_press_connection(monkeypatch):
    """Down and up on a connection of its own, opened afresh after sitting idle; a failed press
    drops it so the retry connects again."""
    clock = {"t": 0.0}
    monkeypatch.setattr(viewer.time, "perf_counter", lambda: clock["t"])
    monkeypatch.setattr(hs, "IndigoHIDService", FakeIndigo)
    FakeIndigo.made.clear()
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m._rsd = None
    m._mute_hid, m._mute_hid_t = None, -1e9

    async def scenario():
        await m._press_mute()
        a = FakeIndigo.made[0]
        assert [s for _, _, s in a.sent] == [hs.HID_BUTTON_STATE_DOWN, hs.HID_BUTTON_STATE_UP]
        assert a.sent[0][:2] == (0x0C, 0xE2)
        clock["t"] += 1.0
        await m._press_mute()
        assert len(FakeIndigo.made) == 1  # reused while fresh
        clock["t"] += mirror.MUTE_HID_IDLE + 1
        await m._press_mute()
        assert len(FakeIndigo.made) == 2 and a.closed  # idle: a new connection
        FakeIndigo.made[1].broken = True
        with pytest.raises(ConnectionResetError):
            await m._press_mute()
        assert m._mute_hid is None and FakeIndigo.made[1].closed  # dropped: the retry reconnects
        await m._press_mute()
        assert len(FakeIndigo.made) == 3

    asyncio.run(scenario())


def test_closing_unmutes_first_and_retries(monkeypatch, no_config):
    from contextlib import asynccontextmanager

    m = make_mirror({"t": 0.0})
    m._phone_muted, m._sound_t = True, viewer.time.perf_counter()
    m.lost = None
    m.fail_next = 1  # the first unmute press fails
    order = []

    class Monitor:
        async def stop(self):
            order.append(("clipboard", m._phone_muted))

    m._clipboard_monitor = Monitor()
    m._mute_hid = None

    async def nothing():
        return None

    m._stop_lean_audio = m._stop_hid = m._stop_video = nothing

    @asynccontextmanager
    async def lock():
        yield

    m._video_lock = lock()

    class DS:
        @staticmethod
        async def stop_all_streams(rsd):
            return None

    monkeypatch.setattr(viewer.vs, "DisplayService", DS)
    asyncio.run(m._teardown())
    assert not m._phone_muted and len(m.presses) == 1
    assert order == [("clipboard", False)]  # unmuted before anything else
    assert no_config[-1] == (False, "PHONE-1")


def test_config_updates_from_two_threads_lose_nothing(monkeypatch, tmp_path):
    from phonyscreen import config

    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "OLD_CONFIG_PATH", tmp_path / "none.json")
    config.save_config({"udid": "PHONE-1", "settings": {"sound": True}})

    def writer(key):
        for i in range(60):
            config.update_config(**{key: i})

    ts = [threading.Thread(target=writer, args=(k,)) for k in ("phone_muted", "window_pos")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    cfg = config.load_config()
    assert cfg["udid"] == "PHONE-1" and cfg["settings"] == {"sound": True}
    assert cfg["phone_muted"] == 59 and cfg["window_pos"] == 59
    assert not list(tmp_path.glob("*.tmp"))


def test_a_connection_muted_from_before_waits_for_the_first_sound(monkeypatch):
    """A video plays while PhonyScreen starts: no unmute-and-mute-again before the stream's first
    sound arrives (measured on the phone: two presses 0.27 s apart before this)."""
    clock = {"t": 100.0}
    monkeypatch.setattr(viewer.time, "perf_counter", lambda: clock["t"])
    m = make_mirror(clock)
    m._phone_muted = True
    m._muted_from_before()

    async def scenario():
        await m._sync_phone_mute()  # right at the start: no sound decoded yet
        assert m._phone_muted and not m.presses
        clock["t"] += 0.3
        m._sound_t = clock["t"]  # the video's sound arrives
        await m._sync_phone_mute()
        assert m._phone_muted and not m.presses  # no presses at all
        clock["t"] += mirror.SILENT_UNMUTE + 0.1  # it stops
        await m._sync_phone_mute()
        assert not m._phone_muted and len(m.presses) == 1

    asyncio.run(scenario())
    m2 = make_mirror(clock)
    m2._muted_from_before()  # not muted: nothing changes
    assert m2._sound_t == -1e9
