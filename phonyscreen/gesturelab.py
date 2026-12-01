"""Gesture lab (developer tool): `python phonyscreen.py gesturelab`.

Mirrors the phone as usual, plus:
  * records every input event, every touch / button we send to the phone, and the gesture
    code's decisions to a JSONL file (one object per line, "t" = ms since start, µs resolution)
  * reads the touchpad's raw contacts (padraw) so finger lift is known, not guessed
  * estimates how far the phone's content moved between video frames (phase correlation
    on downscaled grayscale frames; numpy needed, otherwise off)

Recordings go to %APPDATA%\\PhonyScreen\\gesturelab. They hold input traces and frame-shift
numbers only, never pictures. While the passcode keypad shows, nothing is recorded.
Analyze with `python phonyscreen.py gesturelab analyze [FILE ...]`.
"""

from __future__ import annotations

import json
import logging
import platform
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

import pygame

logger = logging.getLogger("phonyscreen.gesturelab")

REC: Optional["Recorder"] = None  # set while the lab runs; every hook checks it first
LISTENERS: list[Callable[[dict], None]] = []  # called with every recorded event (a test driver's live view)


# -- recording ---------------------------------------------------------------------------------------
class Recorder:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.f = open(path, "w", encoding="utf-8", buffering=1 << 16)
        self.lock = threading.Lock()
        self.t0 = time.perf_counter_ns()
        self.paused = False
        self.post_seq = 0
        self.pending: dict[int, int] = {}  # id(input event tuple) -> post number

    def ms(self, perf_seconds: float) -> float:
        """A time.perf_counter() value on this file's clock."""
        return round((perf_seconds * 1e9 - self.t0) / 1e6, 3)

    def write(self, kind: str, fields: dict[str, Any], force: bool = False) -> None:
        if self.paused and not force:
            return
        t = round((time.perf_counter_ns() - self.t0) / 1e6, 3)
        event = {"t": t, "k": kind, **fields}
        line = json.dumps(event, separators=(",", ":"), default=_jsonable)
        with self.lock:
            if not self.f.closed:
                self.f.write(line + "\n")
        for fn in LISTENERS:
            fn(event)

    def flush(self) -> None:
        with self.lock:
            if not self.f.closed:
                self.f.flush()

    def close(self) -> None:
        with self.lock:
            self.f.close()


def _jsonable(o: Any) -> Any:
    if isinstance(o, (tuple, set)):
        return list(o)
    return str(o)


def rec(kind: str, **fields: Any) -> None:
    r = REC
    if r is not None:
        r.write(kind, fields)


POSTED_KINDS = ("move", "pointer", "multi", "button", "swipe_up", "app_switcher")


def on_post(event: tuple) -> None:
    """LeanMirror.post_input (window thread): an input event queued for the phone."""
    r = REC
    if r is None or event[0] not in POSTED_KINDS:
        return
    with r.lock:
        r.post_seq += 1
        n = r.post_seq
        r.pending[id(event)] = n
    r.write("post", {"n": n, "e": list(event)})


def on_dequeue(event: tuple, skipped: bool) -> None:
    """LeanMirror._input_worker (asyncio thread): the event is handled now, or dropped (coalesced)."""
    r = REC
    if r is None or event[0] not in POSTED_KINDS:
        return
    with r.lock:
        n = r.pending.pop(id(event), None)
    r.write("deq", {"n": n, "skip": skipped})


def record_event(ev: Any, fb: Callable[[tuple[int, int]], tuple[int, int]], win_size: tuple[int, int]) -> None:
    """Raw pygame input (window thread). ``fb`` maps a window position to phone-picture pixels."""
    r = REC
    if r is None or r.paused:
        return
    t = ev.type
    if t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION) and getattr(ev, "touch", False):
        return  # SDL's copies of touchscreen input; the FINGER events are recorded
    if t == pygame.MOUSEWHEEL:
        pos = pygame.mouse.get_pos()
        r.write("wheel", {
            "x": ev.x, "y": ev.y, "px": round(float(getattr(ev, "precise_x", ev.x)), 5),
            "py": round(float(getattr(ev, "precise_y", ev.y)), 5), "flip": bool(getattr(ev, "flipped", False)),
            "which": getattr(ev, "which", None), "pos": pos, "fb": fb(pos),
            "ctrl": bool(pygame.key.get_mods() & pygame.KMOD_CTRL),
        })
    elif t == pygame.MOUSEMOTION:
        r.write("mmove", {"pos": ev.pos, "rel": ev.rel, "b": ev.buttons, "fb": fb(ev.pos)})
    elif t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        r.write("mdown" if t == pygame.MOUSEBUTTONDOWN else "mup", {"b": ev.button, "pos": ev.pos, "fb": fb(ev.pos)})
    elif t in (pygame.FINGERDOWN, pygame.FINGERMOTION, pygame.FINGERUP):
        kind = {pygame.FINGERDOWN: "fdown", pygame.FINGERMOTION: "fmove", pygame.FINGERUP: "fup"}[t]
        wx, wy = int(ev.x * win_size[0]), int(ev.y * win_size[1])
        r.write(kind, {"f": ev.finger_id, "x": round(ev.x, 5), "y": round(ev.y, 5), "pos": (wx, wy), "fb": fb((wx, wy)),
                       "p": round(float(getattr(ev, "pressure", 0.0)), 3)})


# -- what the phone did: content motion between frames ------------------------------------------------
class MotionTracker:
    """Phase correlation between consecutive decoded frames (downscaled grayscale, the middle of the
    screen without status bar and bottom bar). Records the content shift in phone-picture pixels."""

    TARGET_ROWS = 320
    CROP = (0.12, 0.84)

    def __init__(self) -> None:
        __import__("numpy")  # ImportError -> the lab runs without motion

        self.lock = threading.Lock()
        self.evt = threading.Event()
        self.latest: Optional[tuple] = None
        self.stopped = False
        self._window: dict[tuple[int, int], Any] = {}
        self.thread = threading.Thread(target=self._run, daemon=True, name="lab-motion")
        self.thread.start()

    def offer(self, data: bytes, w: int, h: int, vw: int, vh: int, t_in: float, seq: int) -> None:
        with self.lock:
            self.latest = (data, w, h, vw, vh, t_in, seq)
        self.evt.set()

    def stop(self) -> None:
        self.stopped = True
        self.evt.set()

    def gray(self, data: bytes, w: int, h: int, vw: int, vh: int) -> tuple[Any, int]:
        import numpy as np

        k = max(1, vh // self.TARGET_ROWS)
        img = np.frombuffer(data, np.uint8).reshape(h, w, 3)[:vh, :vw, 1]
        top, bottom = int(vh * self.CROP[0]), int(vh * self.CROP[1])
        img = img[top:bottom]
        rows, cols = img.shape[0] // k, img.shape[1] // k
        small = img[: rows * k, : cols * k].reshape(rows, k, cols, k).mean(axis=(1, 3), dtype=np.float32)
        return small, k

    SEARCH_MIN = 24  # downscaled px: how far the shift may differ from the previous frame's

    def shift(self, a: Any, b: Any, prior: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float, float]:
        """Content displacement (dx, dy) from a to b in downscaled pixels, and the peak height (0..1).

        Only shifts near ``prior`` (the previous frame's shift) are considered: content keeps its
        speed from frame to frame, while text lines and list rows repeat every few dozen pixels and
        give look-alike peaks far from the real one."""
        import numpy as np

        win = self._window.get(a.shape)
        if win is None:
            win = self._window[a.shape] = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1])).astype(np.float32)
        fa = np.fft.rfft2((a - a.mean()) * win)
        fb = np.fft.rfft2((b - b.mean()) * win)
        cross = fb * np.conj(fa)
        cross /= np.abs(cross) + 1e-9
        r = np.fft.irfft2(cross, s=a.shape)
        ny, nx = r.shape
        sy = (np.arange(ny) + ny // 2) % ny - ny // 2  # signed shift of each row / column
        sx = (np.arange(nx) + nx // 2) % nx - nx // 2
        wy = max(self.SEARCH_MIN, 0.6 * abs(prior[1]))
        wx = max(self.SEARCH_MIN, 0.6 * abs(prior[0]))
        ok = (np.abs(sy - prior[1]) <= wy)[:, None] & (np.abs(sx - prior[0]) <= wx)[None, :]
        masked = np.where(ok, r, -np.inf)
        iy, ix = np.unravel_index(int(np.argmax(masked)), r.shape)
        peak = float(r[iy, ix])

        def sub(c: int, n: int, axis: int) -> float:
            idx = [iy, ix]
            idx[axis] = (c - 1) % n
            lo = r[tuple(idx)]
            idx[axis] = (c + 1) % n
            hi = r[tuple(idx)]
            den = lo - 2 * r[iy, ix] + hi
            off = 0.5 * (lo - hi) / den if den else 0.0
            v = c + off
            return v - n if v > n / 2 else v

        return sub(ix, r.shape[1], 1), sub(iy, r.shape[0], 0), peak

    def _run(self) -> None:
        prev: Optional[tuple] = None  # (gray, k, seq, t_in)
        prior = (0.0, 0.0)
        while not self.stopped:
            self.evt.wait(0.5)
            self.evt.clear()
            with self.lock:
                item, self.latest = self.latest, None
            if item is None or REC is None:
                continue
            data, w, h, vw, vh, t_in, seq = item
            try:
                g, k = self.gray(data, w, h, vw, vh)
            except Exception:
                logger.exception("motion: frame")
                continue
            if prev is not None and prev[0].shape == g.shape:
                dx, dy, peak = self.shift(prev[0], g, prior)
                gap = max(1, seq - prev[2])
                prior = (dx / gap, dy / gap) if peak >= 0.2 else (0.0, 0.0)
                rec("frame", seq=seq, gap=seq - prev[2], tin=REC.ms(t_in), dx=round(dx * k, 2), dy=round(dy * k, 2),
                    peak=round(peak, 3), fb=(vw, vh))
            else:
                prior = (0.0, 0.0)
                rec("frame", seq=seq, tin=REC.ms(t_in), reset=True, fb=(vw, vh))
            prev = (g, k, seq, t_in)


# -- start / stop ------------------------------------------------------------------------------------------
_pad_reader: Any = None
MOTION: Optional[MotionTracker] = None


def lab_dir() -> Path:
    from phonyscreen.config import CONFIG_PATH

    return CONFIG_PATH.parent / "gesturelab"


def start(settings: dict) -> Path:
    """Start recording (dev mode). Returns the recording's path."""
    global REC, MOTION, _pad_reader
    path = lab_dir() / time.strftime("lab-%Y%m%d-%H%M%S.jsonl")
    REC = Recorder(path)
    from phonyscreen import __version__

    rec("session", version=__version__, python=sys.version.split()[0], platform=platform.platform(),
        settings=settings, system=_system_info())
    try:
        MOTION = MotionTracker()
    except ImportError:
        logger.warning("gesture lab: numpy missing, content motion is off")
    if sys.platform == "win32":
        try:
            from phonyscreen.padraw import TouchpadReader

            def on_report(dev: int, contacts: list, count: int, size_mm: list) -> None:
                rec("pad", d=dev, n=count, c=contacts, size=size_mm)

            _pad_reader = TouchpadReader(on_report)
            if not _pad_reader.start():
                _pad_reader = None
        except Exception:
            logger.exception("gesture lab: touchpad raw input")
    logger.info("gesture lab: recording to %s", path)
    return path


def stop() -> None:
    global REC, MOTION, _pad_reader
    if MOTION is not None:
        MOTION.stop()
        MOTION = None
    if _pad_reader is not None:
        _pad_reader.stop()
        _pad_reader = None
    if REC is not None:
        rec("session_end")
        REC.close()
        logger.info("gesture lab: saved %s", REC.path)
        REC = None


def window_dpi() -> Optional[int]:
    """The window's DPI (96 = 100 % scaling): screen pixels per inch where the phone is shown."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        return int(ctypes.windll.user32.GetDpiForWindow(pygame.display.get_wm_info()["window"]))
    except Exception:
        return None


def _system_info() -> dict[str, Any]:
    info: dict[str, Any] = {}
    if sys.platform != "win32":
        return info
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.windll.user32
        v = wt.UINT()
        if user32.SystemParametersInfoW(0x0068, 0, ctypes.byref(v), 0):  # SPI_GETWHEELSCROLLLINES
            info["wheel_lines"] = v.value
        if user32.SystemParametersInfoW(0x006C, 0, ctypes.byref(v), 0):  # SPI_GETWHEELSCROLLCHARS
            info["wheel_chars"] = v.value
        mouse = (ctypes.c_int * 3)()
        if user32.SystemParametersInfoW(0x0003, 0, mouse, 0):  # SPI_GETMOUSE: thresholds + acceleration
            info["pointer_accel"] = list(mouse)
        if user32.SystemParametersInfoW(0x0070, 0, ctypes.byref(v), 0):  # SPI_GETMOUSESPEED (1..20)
            info["pointer_speed"] = v.value
        info["dpi"] = user32.GetDpiForSystem()
    except Exception as e:
        info["error"] = str(e)
    return info
