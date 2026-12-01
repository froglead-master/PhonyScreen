"""The iPhone's speaker is muted only while its sound plays on the PC, so calls (whose audio iOS
leaves out of the mirrored sound) are heard on the phone (2026-12-01 call bug)."""

import asyncio

import numpy as np

from phonyscreen import viewer


def pcm(level: int, n: int = 480) -> bytes:
    a = np.zeros(n * 2, np.int16)
    a[::7] = level
    return a.tobytes()


def test_frame_is_sound():
    assert not viewer.frame_is_sound(pcm(0))
    assert not viewer.frame_is_sound(pcm(20))  # dither / noise floor
    assert viewer.frame_is_sound(pcm(2000))
    assert viewer.frame_is_sound(pcm(-3000))
    assert not viewer.frame_is_sound(b"")


def test_mute_only_while_sound_plays():
    s = viewer.SILENT_UNMUTE
    assert viewer.phone_should_mute(True, last_sound=10.0, now=10.0)
    assert viewer.phone_should_mute(True, last_sound=10.0, now=10.0 + s - 0.1)  # short pauses keep it muted
    assert not viewer.phone_should_mute(True, last_sound=10.0, now=10.0 + s + 0.1)  # a call: speaker back
    assert not viewer.phone_should_mute(False, last_sound=10.0, now=10.0)  # setting off


class Player:
    ok = True


def make_mirror(clock):
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m.mute_phone_wanted = m.sound_wanted = True
    m.player = Player()
    m._phone_muted = False
    m._sound_t = -1e9
    m._mute_press_t = -1e9
    m.presses = []

    async def press(*button, down):
        if down:
            m.presses.append((clock["t"], button))

    m._send_hid_button = press
    return m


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
        for _ in range(int(viewer.SILENT_UNMUTE / 0.1) - 2):
            await step(0.1)
        assert m._phone_muted  # not yet: a pause in the music
        for _ in range(5):
            await step(0.1)
        assert not m._phone_muted and len(m.presses) == 2  # speaker back: the caller is heard on the phone
        m._sound_t = clock["t"]  # sound again right away: the minimum gap holds the press back
        await step(0.05)
        assert not m._phone_muted
        await step(viewer.MUTE_MIN_GAP)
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
