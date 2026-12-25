"""Screenshots and screen recordings.

- Screenshot: the newest decoded frame at the phone's full resolution (not the window's size),
  turned like the window shows it, saved as PNG under Pictures\\PhonyScreen and put on the Windows
  clipboard.
- Recording: every decoded frame at the phone's full resolution (cropped to its screen, kept in
  YUV), written at a steady 30 frames a second with the phone's sound into an MP4 under
  Videos\\PhonyScreen (H.264 + AAC), on a thread of its own. Recording never slows the mirror.
  (Earlier it took the pictures the window showed: at the window's size, and only as many as a
  busy PC managed to display, ~20 a second on the owner's laptop.)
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

from phonyscreen import logwords

logger = logging.getLogger(__name__)

RATE = 48000
FPS = 30  # recordings run at a steady 30 frames a second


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


def downloads_dir() -> Path:
    """The user's Downloads folder (where Report an issue saves its log zip)."""
    return _shell_folder("{374DE290-123F-4565-9164-39C4925E467B}", "Downloads")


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
    logger.info("screenshot saved in %s (%d KB)%s", logwords.folder(path), len(png) // 1024, ", copied" if copied else "")
    return path, copied


def open_folder(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606 - our own folder


def crop_yuv420(frame: Any, size: tuple[int, int]) -> Any:
    """The visible part of a decoded frame (the phone's encoder pads it without saying so), still
    in YUV 4:2:0, so nothing is converted to RGB and back."""
    import av
    import numpy as np

    if frame.format.name != "yuv420p":
        frame = frame.reformat(format="yuv420p")
    w, h = min(size[0], frame.width) // 2 * 2, min(size[1], frame.height) // 2 * 2
    if (w, h) == (frame.width, frame.height):
        return frame
    flat = frame.to_ndarray().ravel()  # Y, U, V planes one after another (PyAV's yuv420p layout)
    H, W = frame.height, frame.width
    cw, ch = W // 2, H // 2
    y = flat[: H * W].reshape(H, W)
    u = flat[H * W: H * W + ch * cw].reshape(ch, cw)
    v = flat[H * W + ch * cw: H * W + 2 * ch * cw].reshape(ch, cw)
    out = np.concatenate((y[:h, :w].ravel(), u[: h // 2, : w // 2].ravel(), v[: h // 2, : w // 2].ravel()))
    out = out.reshape(-1, w)
    return av.VideoFrame.from_ndarray(out, format="yuv420p")


class Recorder:
    """MP4 writer at the phone's full resolution and a steady frame rate. The decoder offers every
    frame it decodes (``add_frame``, never blocking it); a clock on the recorder's thread takes
    the newest one FPS times a second (repeating it while the screen doesn't change, which costs
    the encoder almost nothing) and encodes it with the phone's sound."""

    def __init__(self, path: Optional[Path] = None, visible: Optional[tuple[int, int]] = None, fps: int = FPS) -> None:
        self.path = path or videos_dir() / f"{stamp()}.mp4"
        self.visible = visible
        self.fps = fps
        self.t0 = time.perf_counter()
        self._sound: queue.Queue[Optional[tuple]] = queue.Queue()
        self._latest: Any = None  # newest decoded frame (av.VideoFrame)
        self._new = 0  # frames offered since the last tick
        self.size: Optional[tuple[int, int]] = None
        self.error: Optional[str] = None
        self.frames = 0  # written
        self.fresh = 0  # written frames that were new pictures (not repeats)
        self.skipped = 0  # ticks the encoder was too slow for
        self._written_audio = 0
        self._audio_start: Optional[float] = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="recorder", daemon=True)
        self._started = False

    @property
    def seconds(self) -> float:
        return time.perf_counter() - self.t0

    def start(self, first: Any = None) -> None:
        """``first``: the picture on screen now (av.VideoFrame). The video starts with it, at this moment: a still iPhone
        may send no new one for seconds, and a recording that never got one had nothing to save (roadmap 10i)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._latest = first
        self.t0 = time.perf_counter()
        self._started = True
        self._thread.start()
        logger.info("recording to %s", logwords.folder(self.path))

    def add_frame(self, frame: Any) -> None:
        """A decoded frame (full resolution, YUV). Called from the decoder thread: only kept."""
        if self._started:
            self._latest = frame
            self._new += 1

    def add_sound(self, pcm: bytes) -> None:
        if self._started and pcm:
            self._sound.put(("a", time.perf_counter() - self.t0, pcm))

    def stop(self) -> Optional[Path]:
        """Finish the file; its path, or None if nothing could be written."""
        if not self._started:
            return None
        self._stop.set()
        self._thread.join(timeout=20)
        self._started = False
        if self.error or not self.frames:
            logger.warning("recording failed: %s", self.error or "no pictures")
            return None
        logger.info("recording saved in %s (%.1f s, %dx%d at %d fps: %d frames, %d new pictures, %d skipped)",
                    logwords.folder(self.path), self.seconds, *(self.size or (0, 0)), self.fps, self.frames, self.fresh, self.skipped)
        return self.path

    # -- recorder thread -------------------------------------------------------------------------
    def _open_video(self, out: Any, size: tuple[int, int]) -> Any:
        last: Optional[Exception] = None
        for name, opts in (("libx264", {"preset": "superfast", "crf": "20", "tune": "zerolatency"}),
                           ("h264_mf", {}), ("mpeg4", {"qscale": "3"})):
            try:
                st = out.add_stream(name, rate=self.fps, options=opts)
                st.width, st.height = size
                st.pix_fmt = "yuv420p"
                st.codec_context.time_base = Fraction(1, self.fps)
                st.time_base = Fraction(1, self.fps)
                if name == "h264_mf":
                    st.codec_context.bit_rate = 16_000_000
                st.codec_context.open()
                logger.info("recording video with %s at %dx%d, %d fps", name, *size, self.fps)
                return st
            except Exception as e:  # noqa: BLE001 - try the next encoder
                last = e
        raise RuntimeError(f"no video encoder: {last}")

    def _run(self) -> None:
        import av

        out = vstream = astream = resampler = None
        tick = 0
        try:
            out = av.open(str(self.path), "w", format="mp4")
            astream = out.add_stream("aac", rate=RATE, layout="stereo")
            astream.codec_context.bit_rate = 160_000
            resampler = av.AudioResampler(format="fltp", layout="stereo", rate=RATE, frame_size=1024)
            while not self._stop.is_set():
                due = self.t0 + tick / self.fps  # the next tick of the steady clock
                wait = due - time.perf_counter()
                if wait > 0:
                    self._stop.wait(wait)
                    if self._stop.is_set():
                        break
                late = int((time.perf_counter() - due) * self.fps)
                if late > 0 and (vstream is not None or self._latest is None):  # (the first picture is never skipped)
                    # the encoder fell behind: skip ticks, keep the clock
                    self.skipped += late
                    tick += late
                frame = self._latest
                if frame is not None:
                    pic = crop_yuv420(frame, self.visible or (frame.width, frame.height))
                    if vstream is None:
                        self.size = (pic.width, pic.height)
                        vstream = self._open_video(out, self.size)
                    if (pic.width, pic.height) != self.size:
                        pic = pic.reformat(width=self.size[0], height=self.size[1], format="yuv420p")
                    pic.pts, pic.time_base = tick, Fraction(1, self.fps)
                    for pkt in vstream.encode(pic):
                        out.mux(pkt)
                    self.frames += 1
                    if self._new:
                        self.fresh += 1
                        self._new = 0
                tick += 1
                if vstream is not None:  # sound starts with the first picture
                    self._drain_sound(out, astream, resampler)
            if vstream is not None:
                self._drain_sound(out, astream, resampler)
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

    def _drain_sound(self, out: Any, astream: Any, resampler: Any) -> None:
        """Encode the sound that arrived so far, each chunk at its place in time: silence fills
        gaps, so sound stays in step with the pictures."""
        import av
        import numpy as np

        while True:
            try:
                item = self._sound.get_nowait()
            except queue.Empty:
                return
            if item is None:
                return
            _, t, pcm = item
            if self._audio_start is None:
                self._audio_start = t
            expected = int((t - self._audio_start) * RATE)
            if expected - self._written_audio > RATE // 10:  # more than 0.1 s missing: silence
                pcm = bytes((expected - self._written_audio) * 4) + pcm
            arr = np.frombuffer(pcm, np.int16).reshape(1, -1)
            frame = av.AudioFrame.from_ndarray(arr, format="s16", layout="stereo")
            frame.sample_rate = RATE
            frame.pts = round(self._audio_start * RATE) + self._written_audio  # on the pictures' clock
            frame.time_base = Fraction(1, RATE)
            self._written_audio += arr.shape[1] // 2
            for f in resampler.resample(frame):
                for pkt in astream.encode(f):
                    out.mux(pkt)
