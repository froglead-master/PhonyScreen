"""A recording made with "Sound on this PC" off has no sound (owner 2026-12-22). Until docs/ROADMAP.md 10i's sound
switch is built, one made after switching it off while running still has the iPhone's sound, although the window says
"Recording without sound": the recording takes it from the stream, not from the player."""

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


def record(path, switch_on):
    """About a second recorded while the sound stream runs, the switch set just before: the loudest sample in it."""
    av = pytest.importorskip("av")
    m = mirror.LeanMirror.__new__(mirror.LeanMirror)
    m.sound_wanted, m.player, m.recorder, m._audio_rtp_highest_seq = True, Player(), None, 0
    m.post_input = lambda *a: None
    rec = capture.Recorder(path, visible=(64, 128))

    async def run():
        sound = asyncio.create_task(m._lean_audio_recv(Transport(), Decoder(), m.player))
        await asyncio.sleep(0.1)
        m.set_sound(switch_on)
        rec.start()
        m.recorder = rec
        for i in range(30):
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
        sounds = [f.to_ndarray() for s in c.streams.audio for f in c.decode(s)]
    return max((float(np.abs(a).max()) for a in sounds), default=0.0)


def test_with_the_switch_on_the_recording_has_the_iphones_sound(tmp_path):
    assert record(tmp_path / "on.mp4", True) > 0.1


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="docs/ROADMAP.md 10i: the sound switch isn't built yet")
def test_with_the_switch_off_the_recording_has_no_sound(tmp_path):
    loudest = record(tmp_path / "off.mp4", False)
    assert loudest < 0.001, f"the iPhone's sound is in it (loudest sample {loudest:.2f})"
