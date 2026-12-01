"""Screenshots and screen recordings.

- Screenshot: the newest decoded frame at the phone's full resolution (not the window's size),
  turned like the window shows it, saved as PNG under Pictures\\PhonyScreen and put on the Windows
  clipboard.
- Recording: the pictures as shown (at most 30 per second) plus the phone's sound, encoded on a
  thread of its own into an MP4 under Videos\\PhonyScreen (H.264 + AAC). Recording never slows
  the mirror: when the encoder falls behind, pictures are dropped, never sound.
"""

from __future__ import annotations

import io
import logging
import os
import queue
import sys
import threading
import time
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

RATE = 48000
MAX_FPS = 30
QUEUE_PICTURES = 20  # pictures waiting for the encoder before new ones are dropped


def _shell_folder(value: str, fallback: str) -> Path:
    """A user folder (Pictures, Videos) where Windows says it is (it may be on OneDrive)."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
                raw, _ = winreg.QueryValueEx(k, value)
            return Path(os.path.expandvars(raw))
        except OSError:
            pass
    return Path.home() / fallback


def pictures_dir() -> Path:
    return _shell_folder("My Pictures", "Pictures") / "PhonyScreen"


def videos_dir() -> Path:
    return _shell_folder("My Video", "Videos") / "PhonyScreen"


def stamp() -> str:
    return time.strftime("PhonyScreen %Y-%m-%d %H.%M.%S")


def screenshot_png(av_frame: Any, visible: tuple[int, int], rotation: int) -> bytes:
    """PNG of a decoded frame at full resolution: the visible part (no encoder padding), turned
    ``rotation`` degrees clockwise."""
    from PIL import Image

    rgb = av_frame.reformat(format="rgb24")
    img = Image.fromarray(rgb.to_ndarray()).crop((0, 0, min(visible[0], rgb.width), min(visible[1], rgb.height)))
    if rotation % 360:
        img = img.rotate(-rotation, expand=True)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def save_screenshot(av_frame: Any, visible: tuple[int, int], rotation: int,
                    to_clipboard: Optional[Callable[[bytes], bool]] = None) -> tuple[Path, bool]:
    png = screenshot_png(av_frame, visible, rotation)
    folder = pictures_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stamp()}.png"
    n = 2
    while path.exists():
        path = folder / f"{stamp()} ({n}).png"
        n += 1
    path.write_bytes(png)
    copied = bool(to_clipboard and to_clipboard(png))
    logger.info("screenshot saved: %s (%d KB)%s", path, len(png) // 1024, ", copied" if copied else "")
    return path, copied


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606 - our own folder


class Recorder:
    """MP4 writer fed from the decode thread (pictures) and the audio receiver (sound)."""

    def __init__(self, path: Optional[Path] = None) -> None:
        folder = videos_dir()
        self.path = path or folder / f"{stamp()}.mp4"
        self.t0 = time.perf_counter()
        self._q: queue.Queue[Optional[tuple]] = queue.Queue()
        self._pictures = 0  # pictures queued, not yet encoded
        self._last_pic_t = -1.0
        self.size: Optional[tuple[int, int]] = None
        self.error: Optional[str] = None
        self.frames = 0
        self._thread = threading.Thread(target=self._run, name="recorder", daemon=True)
        self._started = False

    @property
    def seconds(self) -> float:
        return time.perf_counter() - self.t0

    def start(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._started = True
        self._thread.start()
        logger.info("recording to %s", self.path)

    def add_picture(self, data: bytes, w: int, h: int, vw: int, vh: int) -> None:
        now = time.perf_counter()
        if not self._started or now - self._last_pic_t < 1.0 / MAX_FPS - 0.002 or self._pictures >= QUEUE_PICTURES:
            return
        self._last_pic_t = now
        self._pictures += 1
        self._q.put(("v", now - self.t0, data, w, h, vw, vh))

    def add_sound(self, pcm: bytes) -> None:
        if self._started and pcm:
            self._q.put(("a", time.perf_counter() - self.t0, pcm))

    def stop(self) -> Optional[Path]:
        """Finish the file; its path, or None if nothing could be written."""
        if not self._started:
            return None
        self._q.put(None)
        self._thread.join(timeout=15)
        self._started = False
        if self.error or not self.frames:
            logger.warning("recording failed: %s", self.error or "no pictures")
            return None
        logger.info("recording saved: %s (%.1f s, %d pictures)", self.path, self.seconds, self.frames)
        return self.path

    # -- encoder thread ------------------------------------------------------------------------
    def _open_video(self, out: Any, size: tuple[int, int]) -> Any:
        last: Optional[Exception] = None
        for name, opts in (("libx264", {"preset": "veryfast", "crf": "20"}), ("h264_mf", {}), ("mpeg4", {"qscale": "3"})):
            try:
                st = out.add_stream(name, rate=MAX_FPS, options=opts)
                st.width, st.height = size
                st.pix_fmt = "yuv420p"
                st.codec_context.time_base = Fraction(1, 1000)
                st.time_base = Fraction(1, 1000)
                st.codec_context.open()
                logger.info("recording video with %s at %dx%d", name, *size)
                return st
            except Exception as e:  # noqa: BLE001 - try the next encoder
                last = e
        raise RuntimeError(f"no video encoder: {last}")

    def _run(self) -> None:
        import av
        import numpy as np

        out = vstream = astream = resampler = None
        audio_samples = 0  # written so far
        audio_start: Optional[float] = None
        last_pts = -1
        try:
            out = av.open(str(self.path), "w", format="mp4")
            astream = out.add_stream("aac", rate=RATE, layout="stereo")
            astream.codec_context.bit_rate = 160_000
            resampler = av.AudioResampler(format="fltp", layout="stereo", rate=RATE, frame_size=1024)
            pending: list[tuple] = []  # sound that arrives before the first picture (sizes the video)
            while True:
                item = self._q.get()
                if item is None:
                    break
                if item[0] == "v":
                    self._pictures -= 1
                    _, t, data, w, h, vw, vh = item
                    if vstream is None:
                        self.size = (vw // 2 * 2, vh // 2 * 2)
                        vstream = self._open_video(out, self.size)
                    arr = np.frombuffer(data, np.uint8)[: w * h * 3].reshape(h, w, 3)[:vh, :vw]
                    frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(arr), format="rgb24")
                    frame = frame.reformat(width=self.size[0], height=self.size[1], format="yuv420p")
                    pts = int(t * 1000)
                    if pts <= last_pts:
                        continue
                    last_pts = pts
                    frame.pts, frame.time_base = pts, Fraction(1, 1000)
                    for pkt in vstream.encode(frame):
                        out.mux(pkt)
                    self.frames += 1
                    for p in pending:
                        audio_samples, audio_start = self._sound(out, astream, resampler, p, audio_samples, audio_start)
                    pending.clear()
                else:
                    if vstream is None:
                        pending.append(item)
                        continue
                    audio_samples, audio_start = self._sound(out, astream, resampler, item, audio_samples, audio_start)
            for st in (vstream, astream):
                if st is not None:
                    for pkt in st.encode(None):
                        out.mux(pkt)
        except Exception as e:  # noqa: BLE001 - reported by stop()
            self.error = str(e)
            logger.exception("recording failed")
        finally:
            if out is not None:
                try:
                    out.close()
                except Exception as e:  # noqa: BLE001
                    self.error = self.error or str(e)

    @staticmethod
    def _sound(out: Any, astream: Any, resampler: Any, item: tuple, written: int,
               start: Optional[float]) -> tuple[int, Optional[float]]:
        """Encode one chunk of s16 stereo sound at its place in time: silence fills gaps (the phone
        sends nothing while it's quiet), so sound stays in step with the pictures."""
        import av
        import numpy as np

        _, t, pcm = item
        if start is None:
            start = t
        expected = int((t - start) * RATE)
        if expected - written > RATE // 10:  # more than 0.1 s missing: fill with silence
            gap = expected - written
            pcm = bytes(gap * 4) + pcm
        arr = np.frombuffer(pcm, np.int16).reshape(1, -1)
        frame = av.AudioFrame.from_ndarray(arr, format="s16", layout="stereo")
        frame.sample_rate = RATE
        frame.pts = round(start * RATE) + written  # on the pictures' clock
        frame.time_base = Fraction(1, RATE)
        written += arr.shape[1] // 2
        for f in resampler.resample(frame):
            for pkt in astream.encode(f):
                out.mux(pkt)
        return written, start
