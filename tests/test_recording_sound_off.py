"""A recording made with "Sound on this PC" off has no sound (owner 2026-12-22; known issue #315). Until v0.8.3 one made
after switching it off while running still had the iPhone's sound, although the window said "Recording without sound":
the recording takes it from the stream, not from the player."""

import asyncio

import numpy as np
import pytest

from phonyscreen import capture, mirror

TONE = np.repeat((np.sin(np.arange(480) * 2 * np.pi / 48) * 12000).astype(np.int16), 2).tobytes()  # 10 ms, 1 kHz


class Player:
    ok = True

    def push(self, pcm):
        pass

    def set_enabled(self, on):
        pass


class Decoder:
    def decode(self, data):
        return TONE


class Transport:
    """The iPhone's sound: a packet every 10 ms, whatever PhonyScreen's switch says."""
    seq = 0

    async def recv(self, size):
        await asyncio.sleep(0.01)
        self.seq += 1
        return bytes([0x80, 101]) + self.seq.to_bytes(2, "big") + bytes(8) + b"sound"


def record(path, switch_on, switch_at=None, then=None):
    """About a second recorded while the sound stream runs (packets keep arriving whatever the switch says), the
    switch set just before, and to ``then`` at picture ``switch_at``: the loudest sample before and after 0.2 s
    past that picture."""
    av = pytest.importorskip("av")
    m = mirror.LeanMirror.__new__(mirror.LeanMirror)
    m.sound_wanted, m.player, m.recorder, m._audio_rtp_highest_seq = True, Player(), None, 0
    m._loop = None  # (the stream isn't stopped here: what still arrives is what this test is about)
    rec = capture.Recorder(path, visible=(64, 128))
    box = {"t": -1.0}

    async def run():
        sound = asyncio.create_task(m._lean_audio_recv(Transport(), Decoder(), m.player))
        await asyncio.sleep(0.1)
        m.set_sound(switch_on)
        rec.start()
        m.recorder = rec
        for i in range(30):
            if i == switch_at:
                m.set_sound(then)
                box["t"] = rec.seconds
            rec.add_frame(av.VideoFrame.from_ndarray(np.full((192, 64), i, np.uint8), format="yuv420p"))
            await asyncio.sleep(0.03)
        m.recorder = None
        sound.cancel()
        await asyncio.gather(sound, return_exceptions=True)

    asyncio.run(run())
    assert rec.stop() == path
    with av.open(str(path)) as c:
        assert sum(1 for _ in c.decode(video=0)) > 10
    with av.open(str(path)) as c:
        sounds = [(f.time, float(np.abs(f.to_ndarray()).max())) for s in c.streams.audio for f in c.decode(s)]
    cut = box["t"] + 0.2
    return max((v for t, v in sounds if t < box["t"] - 0.1), default=0.0), max((v for t, v in sounds if t > cut), default=0.0)


def test_with_the_switch_on_the_recording_has_the_iphones_sound(tmp_path):
    assert record(tmp_path / "on.mp4", True)[1] > 0.1


def test_with_the_switch_off_the_recording_has_no_sound(tmp_path):
    loudest = record(tmp_path / "off.mp4", False)[1]
    assert loudest < 0.001, f"the iPhone's sound is in it (loudest sample {loudest:.2f})"


def test_switched_off_during_a_recording_the_rest_is_silent(tmp_path):
    before, after = record(tmp_path / "part.mp4", True, switch_at=15, then=False)
    assert before > 0.1 and after < 0.001


def test_switched_on_during_a_recording_the_sound_comes_in(tmp_path):
    before, after = record(tmp_path / "part.mp4", False, switch_at=15, then=True)
    assert before < 0.001 and after > 0.1
