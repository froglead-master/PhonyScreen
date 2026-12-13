"""Sound through SDL (audio.SdlOutput, Arm64 build 2026-12-11: sounddevice's PortAudio is x64 only). SDL's
"dummy" audio driver plays nothing but runs the device's thread and asks for audio at the real pace, so the
test hears nothing and checks every byte the device took. (SDL's "disk" driver refused its file here.)"""

import os
import subprocess
import sys
import textwrap

import pytest

SCRIPT = textwrap.dedent(r"""
    import sys, threading, time
    sys.path.insert(0, sys.argv[1])
    from phonyscreen import audio
    p = audio.AudioPlayer()
    from phonyscreen import style
    style.init_pygame()  # as the window does: pygame's mixer never starts, SdlOutput starts SDL's audio itself
    taken, lock = bytearray(), threading.Lock()
    pull = p.buffer.pull

    def spy(n):
        out = pull(n)
        with lock:
            taken.extend(out)
        return out

    p.buffer.pull = spy
    started = []
    opener = threading.Thread(target=lambda: started.append(p.start()))  # as the mirror does (start_player)
    opener.start()
    opener.join()
    assert started == [True] and p.backend == "SDL", p.backend
    tone = bytes(range(256)) * 15  # 3840 bytes = 20 ms of s16 stereo
    for _ in range(10):
        p.push(tone)  # 200 ms, more than START_BUFFER_MS
    time.sleep(0.6)
    p.close()
    with lock:
        data = bytes(taken)
    start = data.find(tone[:64])
    ok = start >= 0 and start % 4 == 0 and data[start:start + len(tone) * 10] == tone * 10
    print("ok" if ok else "bad", len(data), start)
""")


def is_ce() -> bool:
    import pygame

    return bool(getattr(pygame, "IS_CE", False))


@pytest.mark.skipif(sys.platform != "win32" or not is_ce(), reason="the app's platform; pygame-ce (2.6 needs a device name)")
def test_sdl_plays_exactly_what_was_pushed():
    env = dict(os.environ, SDL_AUDIODRIVER="dummy", SDL_VIDEODRIVER="dummy", PYGAME_HIDE_SUPPORT_PROMPT="1")
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, "-c", SCRIPT, repo], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.startswith("ok"), r.stdout + r.stderr


STRESS = textwrap.dedent(r"""
    import faulthandler, random, sys, time
    sys.path.insert(0, sys.argv[1])
    faulthandler.dump_traceback_later(float(sys.argv[3]), exit=True)  # a deadlock holds the GIL: only C code can say where
    from phonyscreen import audio
    import pygame
    from phonyscreen import style
    style.init_pygame()
    tone = bytes(range(256)) * 15
    random.seed(1)
    for i in range(int(sys.argv[2])):
        p = audio.AudioPlayer()
        assert p.start() and p.backend == "SDL", p.backend
        for _ in range(10):
            p.push(tone)
        end = time.perf_counter() + random.uniform(0.0, 0.05)
        while time.perf_counter() < end:  # busy Python: SDL's audio thread waits in the callback for the GIL
            pass
        p.close()  # (stop, then close)
    last = audio.SdlOutput(lambda n: bytes(n))  # left open: close_all, as the window does before pygame.quit()
    audio.close_all()
    assert not last._id and not audio._open_outputs
    pygame.quit()
    faulthandler.cancel_dump_traceback_later()
    print("ok")
""")


@pytest.mark.skipif(sys.platform != "win32" or not is_ce(), reason="the app's platform; pygame-ce")
def test_sdl_stop_and_close_never_deadlock():
    """pygame-ce's AudioDevice.pause / close kept the GIL while SDL waited for its audio thread, which sat
    in our callback waiting for the GIL (2026-12-11: CI hung; this loop hung within 1-62 cycles, every run).
    The SDL calls go through ctypes now, which lets the GIL go."""
    env = dict(os.environ, SDL_AUDIODRIVER="dummy", SDL_VIDEODRIVER="dummy", PYGAME_HIDE_SUPPORT_PROMPT="1")
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, "-c", STRESS, repo, "60", "45"], env=env, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0 and r.stdout.startswith("ok"), r.stdout + r.stderr


def test_falls_back_to_sounddevice_when_sdl_fails(monkeypatch):
    from phonyscreen import audio

    def broken(pull):
        raise RuntimeError("no SDL audio")

    monkeypatch.setattr(audio, "SdlOutput", broken)

    class FakeStream:
        def __init__(self, **kw):
            self.kw = kw

        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            pass

    import types

    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(RawOutputStream=FakeStream))
    p = audio.AudioPlayer()
    assert p.start() and p.backend == "sounddevice" and p._stream.kw["samplerate"] == audio.RATE
    p.close()
