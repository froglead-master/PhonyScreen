"""Phone audio on the PC speakers.

The phone streams its system audio as RTP: one raw AAC-ELD frame (480 samples, 10 ms, 48 kHz
stereo) per packet. Two details make FFmpeg decode it:
  * the phone's AudioSpecificConfig (F8 E6 40 00) says 512-sample frames, but the frames hold
    480; flipping frameLengthFlag gives F8 E6 50 00, which FFmpeg's AAC-ELD decoder accepts;
  * the decoder needs the output sample rate / layout set explicitly.
Decoded audio goes through a small jitter buffer to the default output device: SDL2's audio (the DLL
pygame-ce loaded, called through ctypes; Arm64 build, 2026-12-11: sounddevice ships PortAudio for x64
only), else sounddevice where it is installed.
"""

from __future__ import annotations

import collections
import ctypes
import importlib
import logging
import sys
import threading
import weakref
from typing import Any, Optional

logger = logging.getLogger("phonyscreen.audio")

ASC_ELD_48K_STEREO_480 = bytes([0xF8, 0xE6, 0x50, 0x00])
RATE = 48000
FRAME_SAMPLES = 480
BYTES_PER_SAMPLE = 4  # s16 stereo
START_BUFFER_MS = 40  # wait for this much audio before starting (absorbs network jitter)
MAX_BUFFER_MS = 200  # drop the oldest audio beyond this, so sound never lags the picture


class AacEldDecoder:
    """One raw AAC-ELD frame in, interleaved s16le stereo PCM out."""

    def __init__(self) -> None:
        import av

        self._av = av
        self._ctx = av.codec.CodecContext.create("aac", "r")
        self._ctx.extradata = ASC_ELD_48K_STEREO_480
        self._ctx.sample_rate = RATE
        self._ctx.layout = "stereo"
        self._resampler = av.AudioResampler(format="s16", layout="stereo", rate=RATE)

    def decode(self, frame: bytes) -> bytes:
        out = bytearray()
        for f in self._ctx.decode(self._av.Packet(frame)):
            f.pts = None  # resample by sample count, not timestamps (keeps the length exact)
            for r in self._resampler.resample(f):
                out += bytes(r.planes[0])[: r.samples * BYTES_PER_SAMPLE]
        return bytes(out)


class JitterBuffer:
    """Thread-safe PCM FIFO between the network side and the audio callback."""

    def __init__(self) -> None:
        self._chunks: collections.deque[bytes] = collections.deque()
        self._size = 0
        self._lock = threading.Lock()
        self._started = False
        self.underruns = 0
        self.dropped_ms = 0

    @staticmethod
    def _ms(nbytes: int) -> float:
        return nbytes / BYTES_PER_SAMPLE / RATE * 1000

    def push(self, pcm: bytes) -> None:
        with self._lock:
            self._chunks.append(pcm)
            self._size += len(pcm)
            while self._chunks and self._ms(self._size) > MAX_BUFFER_MS:
                old = self._chunks.popleft()
                self._size -= len(old)
                self.dropped_ms += round(self._ms(len(old)))

    def pull(self, nbytes: int) -> bytes:
        """Exactly ``nbytes`` of audio (silence where none is available)."""
        with self._lock:
            if not self._started:
                if self._ms(self._size) < START_BUFFER_MS:
                    return bytes(nbytes)
                self._started = True
            out = bytearray()
            while len(out) < nbytes and self._chunks:
                chunk = self._chunks[0]
                take = min(len(chunk), nbytes - len(out))
                out += chunk[:take]
                if take == len(chunk):
                    self._chunks.popleft()
                else:
                    self._chunks[0] = chunk[take:]
                self._size -= take
            if len(out) < nbytes:
                self.underruns += 1
                self._started = False  # refill before resuming, instead of crackling
                out += bytes(nbytes - len(out))
            return bytes(out)

    def clear(self) -> None:
        with self._lock:
            self._chunks.clear()
            self._size = 0
            self._started = False


SDL_INIT_AUDIO = 0x10
AUDIO_S16LSB = 0x8010
# void SDLCALL callback(void *userdata, Uint8 *stream, int len); SDLCALL is cdecl
SDL_AUDIO_CALLBACK = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int)


class SdlAudioSpec(ctypes.Structure):
    _fields_ = [
        ("freq", ctypes.c_int),
        ("format", ctypes.c_uint16),
        ("channels", ctypes.c_uint8),
        ("silence", ctypes.c_uint8),
        ("samples", ctypes.c_uint16),
        ("padding", ctypes.c_uint16),
        ("size", ctypes.c_uint32),
        ("callback", SDL_AUDIO_CALLBACK),
        ("userdata", ctypes.c_void_p),
    ]


_sdl_lib: Optional[ctypes.CDLL] = None


def sdl_library() -> ctypes.CDLL:
    """The SDL2.dll pygame-ce loaded (never a second copy: SDL keeps its state per module), with full
    prototypes. Called through ctypes, which lets go of the GIL during each call: pygame-ce's
    ``_sdl2.audio.AudioDevice.pause`` / ``close`` keep it, and SDL waits there for its audio thread, which
    may be in our callback waiting for the GIL (deadlock; 2026-12-11, a CI run hung; a stress loop hung
    within 1-62 stops, every run)."""
    global _sdl_lib
    if _sdl_lib is None:
        importlib.import_module("pygame")  # loads SDL2.dll

        if sys.platform != "win32":
            raise RuntimeError("SDL output through ctypes is for Windows")
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
        kernel32.GetModuleHandleW.restype = ctypes.c_void_p
        handle = kernel32.GetModuleHandleW("SDL2.dll")
        if not handle:
            raise RuntimeError("SDL2.dll isn't loaded")
        lib = ctypes.CDLL("SDL2.dll", handle=handle)
        lib.SDL_InitSubSystem.argtypes = [ctypes.c_uint32]
        lib.SDL_InitSubSystem.restype = ctypes.c_int
        lib.SDL_GetError.argtypes = []
        lib.SDL_GetError.restype = ctypes.c_char_p
        lib.SDL_OpenAudioDevice.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(SdlAudioSpec),
                                            ctypes.POINTER(SdlAudioSpec), ctypes.c_int]
        lib.SDL_OpenAudioDevice.restype = ctypes.c_uint32
        lib.SDL_PauseAudioDevice.argtypes = [ctypes.c_uint32, ctypes.c_int]
        lib.SDL_PauseAudioDevice.restype = None
        lib.SDL_CloseAudioDevice.argtypes = [ctypes.c_uint32]
        lib.SDL_CloseAudioDevice.restype = None
        _sdl_lib = lib
    return _sdl_lib


_open_outputs: "weakref.WeakSet[SdlOutput]" = weakref.WeakSet()


class SdlOutput:
    """The default output device through SDL2 (the DLL pygame-ce ships): s16 stereo 48 kHz, the same 10 ms
    blocks; SDL converts if the device wants another format. ``stop`` / ``close`` like sounddevice's stream.
    Every SDL call goes through ctypes, without the GIL (``sdl_library``)."""

    def __init__(self, pull: Any) -> None:
        sdl = sdl_library()
        # SDL's audio subsystem on its own: the window never starts pygame's mixer (style.init_pygame); it
        # counts, so it's harmless where it is up already. With no sound output the open below waits 8 s and
        # fails (2026-12-13): the mirror starts the player on a worker thread.
        if sdl.SDL_InitSubSystem(SDL_INIT_AUDIO) != 0:
            raise RuntimeError(f"SDL audio: {(sdl.SDL_GetError() or b'').decode(errors='replace')}")
        self.name = "SDL"
        self.pull = pull
        self._lock = threading.Lock()
        self._id = 0

        def callback(_userdata: Any, stream: int, length: int) -> None:  # SDL's audio thread
            try:
                data = pull(length)
                ctypes.memmove(stream, data, min(len(data), length))
                if len(data) < length:
                    ctypes.memset(stream + len(data), 0, length - len(data))
            except BaseException:  # noqa: BLE001 - never let garbage play; ctypes would only print it
                ctypes.memset(stream, 0, length)

        # Kept here (not the callback referencing self): SDL calls it until the device is closed, and
        # nothing holds self in a cycle, so __del__ closes a device left open.
        self._callback = SDL_AUDIO_CALLBACK(callback)
        want = SdlAudioSpec(freq=RATE, format=AUDIO_S16LSB, channels=2, samples=FRAME_SAMPLES,
                            callback=self._callback)
        got = SdlAudioSpec()
        self._id = sdl.SDL_OpenAudioDevice(None, 0, ctypes.byref(want), ctypes.byref(got), 0)
        if not self._id:
            raise RuntimeError(f"SDL audio: {(sdl.SDL_GetError() or b'').decode(errors='replace')}")
        _open_outputs.add(self)
        sdl.SDL_PauseAudioDevice(self._id, 0)  # (starts playing)

    def stop(self) -> None:
        with self._lock:
            if self._id:
                sdl_library().SDL_PauseAudioDevice(self._id, 1)

    def close(self) -> None:
        with self._lock:
            dev, self._id = self._id, 0
        if dev:
            # Waits for SDL's audio thread to end, our callback included: it gets the GIL meanwhile.
            sdl_library().SDL_CloseAudioDevice(dev)
        _open_outputs.discard(self)

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001 - interpreter shutdown
            pass


def close_all() -> None:
    """Close every SDL output still open, before ``pygame.quit()``: SDL_Quit closes open devices too, but
    with the GIL held (the same deadlock as above)."""
    for out in list(_open_outputs):
        out.close()


def scaled(pcm: bytes, level: float) -> bytes:
    """s16 PCM at a volume level 0..1 (gain level²: halfway is a quarter, about -12 dB)."""
    if level >= 0.999:
        return pcm
    import numpy as np

    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) * (level * level)
    return samples.astype(np.int16).tobytes()


class AudioPlayer:
    """Plays pushed PCM on the default output device."""

    def __init__(self) -> None:
        self.buffer = JitterBuffer()
        self.enabled = True
        self.level = 1.0  # PhonyScreen's own volume, 0..1 (v0.6 R18); played at level² (even steps to the ear)
        self._stream: Optional[Any] = None
        self.backend = ""

    def start(self) -> bool:
        try:
            self._stream = SdlOutput(self.buffer.pull)
            self.backend = "SDL"
            return True
        except Exception as e:  # noqa: BLE001 - sounddevice, where there is one
            logger.info("SDL audio unavailable (%s): trying sounddevice", e)
            self._stream = None
        try:
            import sounddevice as sd

            def callback(outdata, frames, _time, _status) -> None:
                outdata[:] = self.buffer.pull(frames * BYTES_PER_SAMPLE)

            self._stream = sd.RawOutputStream(
                samplerate=RATE, channels=2, dtype="int16", blocksize=FRAME_SAMPLES, latency="low", callback=callback
            )
            self._stream.start()
            self.backend = "sounddevice"
            return True
        except Exception as e:
            logger.warning("no audio output: %s", e)
            self._stream = None
            return False

    @property
    def ok(self) -> bool:
        """Playing to a real output device."""
        return self._stream is not None

    def push(self, pcm: bytes) -> None:
        if self.enabled and self._stream is not None:
            self.buffer.push(scaled(pcm, self.level))

    def set_level(self, level: float) -> None:
        self.level = max(0.0, min(1.0, float(level)))

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        if not on:
            self.buffer.clear()

    def __del__(self) -> None:
        # Never let a playing stream be freed unclosed: PortAudio's thread would call into freed memory and
        # crash the process (2026-12-11, during a phone call; reproduced with an unclosed RawOutputStream).
        # SDL's device is closed the same way.
        try:
            self.close()
        except Exception:  # noqa: BLE001 - interpreter shutdown
            pass

    def close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
