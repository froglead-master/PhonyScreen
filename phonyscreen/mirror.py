"""The connection to the iPhone (moved out of viewer.py, 2026-12-13): `LeanMirror` runs the screen stream
(HEVC over RTP through the tunnel), the sound, input to the phone, the clipboard, the camera pause, the
connection checks and the watchdog on its own asyncio thread; `LeanDecoder` decodes in software;
`run_backend` opens the tunnel and reconnects. docs/FINDINGS.md explains why it is built this way."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import queue
import threading
import time
from collections import deque
from typing import Any, Callable, Optional

import av
import pygame
from pymobiledevice3.exceptions import ConnectionTerminatedError, CoreDeviceError, PyMobileDevice3Exception
from pymobiledevice3.remote.core_device import hid_service as hs
from pymobiledevice3.remote.core_device import vnc_server as vs
from pymobiledevice3.remote.core_device.hevc_rps import parse_sps, remove_emulation_prevention
from pymobiledevice3.remote.core_device.hid_service import TouchscreenContact
from pymobiledevice3.remote.remote_service_discovery import RemoteServiceDiscoveryService
from pymobiledevice3.tunneld.api import get_tunneld_devices

from phonyscreen import capture, clipnote, connectproblem, damaged, diskimage, dropfile, logsetup, models, phoneclip, sizing, pacing, tunnelblock
from phonyscreen import gesturelab as lab
from phonyscreen import touch as tc
from phonyscreen.inputs import HOME_BUTTON, TypedWord

logger = logging.getLogger("phonyscreen.viewer")  # the log keeps its old name (moved code)


STALL_SECONDS = 6.0  # no video for this long -> restart the stream (unless the screen is just still: still_screen)
RTCP_ALIVE = 3.0  # the phone's last RTCP report on the video stream within this long -> the stream is alive
# Events the window sends by itself as it loses or gets the focus: nothing on the iPhone's screen answers them, so
# they aren't input for ``still_screen`` (known issue #343)
NOT_INPUT = ("focus_lost", "clip_to_phone", "clip_image_to_phone")
RESTART_BACKOFF = 5.0  # min gap between "no video" restart attempts
STEADY_SECONDS = 10.0  # video still arriving this long after a restart -> back-off resets
FROZEN_SECONDS = 3.0  # video data still arriving but no picture this long -> restart the stream
TOUCH_INTERVAL = 0.016  # gap between the samples of the scripted swipe up to the passcode screen


APP_SWITCHER_GAP = 0.15  # Home pressed twice this far apart opens the App Switcher (confirmed on iOS 27.2)
RESTORE_AFTER = 1.5  # after typing ç/ş/ğ through the phone's clipboard, put its old text back this much later
CLIP_FIRST_WAIT = 3.0  # an old Windows copy waits this long for the first look at the iPhone's clipboard
CLIP_ANSWER_WAIT = 95.0  # the iPhone answers a clipboard change at the latest after this (a rich copy holds it up)
PUT_BACK_ECHO = 10.0  # s: the text put back, read back by the clipboard monitor this soon, isn't a copy on the phone
BACKSPACE_GAP = 0.012  # between the reports that select the start of a word before it is pasted again
# While PhonyScreen's virtual keyboard is attached, iOS hides its own on-screen keyboard (it counts as a
# hardware keyboard). It is attached on the first key typed on the PC and detached again after this long
# without PC typing, or when the window loses focus (tested on the phone 2026-12-09).
KEYBOARD_IDLE = 10.0


# A dropped file's way onto the phone's clipboard (measured 2.5-3.2 MB/s over Wi-Fi, docs/FEATURES.md):
DROP_TIMEOUT = 20.0  # given up after this long ...
DROP_MIN_RATE = 500_000  # ... plus the time its size takes at this many bytes a second
# Any stream from the phone (video or sound) makes its camera show black (docs/FINDINGS.md #22). The camera
# driver's IORegistry entry says whether a camera is streaming, also while we stream nothing: read it every
# CAMERA_POLL s; while a camera is on, the mirror pauses; it resumes once CAMERA_OFF_POLLS reads in a row say off.
CAMERA_POLL = 1.0
CAMERA_OFF_POLLS = 2
CAMERA_BLIND = 15.0  # paused, but the camera can't be read for this long: resume rather than stay paused
KEYFRAME_WAIT = 1.0  # after a decode problem, wait this long for a keyframe before restarting
# Connection health (see LeanMirror._health_loop): a dead tunnel looks like a long stream pause, so
# the phone is asked something small when there are signs of trouble.
PROBE_TIMEOUT = 5.0  # the phone must answer a display-info request within this
PROBE_FAILS = 2  # this many unanswered requests in a row (3 while the phone sleeps) -> connection lost
PROBE_QUIET = 15.0  # no video and nothing else wrong: ask this often (seconds)
PROBE_SUSPECT = 2.0  # after a connection error (a failed touch, stream restart...): ask this soon
LINK_CHECK_INTERVAL = 2.0  # how often the tunnel itself is asked whether it's still up
RECONNECT_DELAYS = (1.0, 2.0, 4.0, 8.0, 15.0)  # between reconnect attempts that fail
RECONNECT_STUCK_AFTER = 30.0  # s after a drop with no connection back: the window shows why, and buttons (#240)
NEWFRAME = pygame.USEREVENT + 1


DEV: dict[str, Any] = {}  # live state for the developer test driver (phonyscreen/devdrive.py)


KEY_FOR_CHAR = {"\n": 0xFF0D, "\t": 0xFF09}  # a private copy typed as keys: Return, Tab; the rest is ASCII
PRIVATE_KEY_GAP = 0.012  # between the reports of a private copy typed as keys


VOLUME_BUTTONS = (vs._BTN_VOL_UP, vs._BTN_VOL_DOWN)


def _has_key_nal(annexb: bytes) -> bool:
    """True if the Annex-B access unit contains an IDR/CRA picture."""
    i = annexb.find(b"\x00\x00\x01")
    while i != -1 and i + 3 < len(annexb):
        if (annexb[i + 3] >> 1) & 0x3F in (19, 20, 21):
            return True
        i = annexb.find(b"\x00\x00\x01", i + 3)
    return False


def no_delay(service: Any) -> None:
    """Send small writes at once on this service's TCP connection (switch off Nagle's algorithm).
    pymobiledevice3 leaves Nagle on, so touch reports waited for the phone's ACK of the previous one
    and arrived in bunches. iOS times touches by their arrival, so a bunch made a flick lose its
    speed (no momentum) and a click arrive as a ~16 ms tap that buttons ignore."""
    import socket

    with contextlib.suppress(Exception):
        conn = getattr(service, "service", None)
        sock = conn.writer.get_extra_info("socket") if conn is not None else None
        if sock is not None and getattr(service, "_phonyscreen_nodelay", None) is not sock:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            service._phonyscreen_nodelay = sock
            logger.debug("TCP_NODELAY on %s", type(service).__name__)


def is_link_error(e: BaseException) -> bool:
    """An error that says the connection to the phone may be gone (not a refused request):
    WinError 121 (connect timed out), 1236 (aborted locally), "userspace dial plane is closed",
    a connection the phone or the tunnel ended, a timeout."""
    return isinstance(e, (OSError, ConnectionTerminatedError, asyncio.TimeoutError, EOFError))


def connect_problem(e: BaseException) -> str:
    """A connect failure in words for the window: one sentence and the next step (connectproblem.py)."""
    return connectproblem.explain(e).text


def describe(e: BaseException) -> str:
    text = str(e).strip()
    return f"{type(e).__name__}: {text}" if text else type(e).__name__


def stray_cancel(e: BaseException) -> bool:
    """A CancelledError that nobody asked for: raised by a library's own cleanup (2026-12-08:
    pymobiledevice3's in-process tunnel close, after the phone stopped answering over Wi-Fi), not
    by a cancel() of the task we run in. It's an error like any other; a real cancel must go on."""
    if not isinstance(e, asyncio.CancelledError):
        return False
    task = asyncio.current_task()
    return task is None or not task.cancelling()


async def settle(aw: Any, timeout: float) -> None:
    """A cleanup step: await it for at most ``timeout`` s and swallow its errors, a stray
    CancelledError included (it's a BaseException, so ``contextlib.suppress(Exception)`` let one
    through and the backend thread ended: no more reconnects)."""
    try:
        await asyncio.wait_for(aw, timeout)
    except asyncio.CancelledError as e:
        if not stray_cancel(e):
            raise
        logger.debug("cleanup step was cancelled by its own code; carrying on")
    except Exception as e:
        logger.debug("cleanup step failed: %s", describe(e))


async def start_player(player: Any) -> bool:
    """``player.start()`` on a worker thread. Opening the PC's sound device can take long: with no sound output
    it waits 8 s and fails, on every try (measured on GitHub's runners, 2026-12-13), and on this loop that froze
    the picture and the input each time the streams started. Cancelled while it opens, the player is closed once
    the open returns: never left playing for the garbage collector (see ``_start_lean_audio``)."""
    lock = threading.Lock()
    state = {"cancelled": False, "done": False}

    def start() -> bool:
        ok = player.start()
        with lock:
            state["done"] = True
            if not state["cancelled"]:
                return ok
        player.close()
        return False

    try:
        return await asyncio.to_thread(start)
    except asyncio.CancelledError:
        with lock:
            state["cancelled"] = True
            done = state["done"]
        if done:  # opened, but the result came too late
            player.close()
        raise


def userspace_no_delay() -> None:
    """Same for pymobiledevice3's in-process TCP stack (the --userspace tunnel): its sockets start
    with Nagle on and the relay can't be reached per connection, so change the default."""
    with contextlib.suppress(Exception):
        from pmd_pytcp.socket import tcp__socket

        cls = tcp__socket.TcpSocket
        if getattr(cls, "_phonyscreen_nodelay", False):
            return
        init = cls.__init__

        def patched(self: Any, *a: Any, **k: Any) -> None:
            init(self, *a, **k)
            self._tcp_nodelay = True
            session = getattr(self, "_tcp_session", None)
            if session is not None:
                session._tcp_nodelay = True

        cls.__init__ = patched
        cls._phonyscreen_nodelay = True


class Stats:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.decode_ms: deque[float] = deque(maxlen=120)
        self.convert_ms: deque[float] = deque(maxlen=120)
        self.pipeline_ms: deque[float] = deque(maxlen=120)  # packet in -> on screen
        self.held_ms: deque[float] = deque(maxlen=120)  # of that, in the picture buffer (pacing.py; only while on)
        self.shown: deque[float] = deque(maxlen=240)  # display timestamps
        self.decoded = 0
        self.skipped = 0
        self.restarts = 0

    @staticmethod
    def avg(d: deque[float]) -> float:
        return sum(d) / len(d) if d else 0.0


BATTERY_EVERY = 60.0  # seconds between battery readings
# The iPhone's speaker is muted only while its sound actually plays on the PC. iOS leaves call
# audio out of the mirrored sound, so during a call the stream is silent: after SILENT_UNMUTE the
# phone gets its speaker back and the other person is heard on the phone (2026-12-01: muted for
# the whole session, the owner couldn't hear a caller who could hear them).
SOUND_LEVEL = 64  # peak sample (16-bit) above which a 10 ms frame counts as sound (about -54 dBFS)
SILENT_UNMUTE = 2.5  # seconds without sound before the phone's speaker comes back
MUTE_MIN_GAP = 0.4  # seconds between two Mute key presses
MUTE_PRESS_TIMEOUT = 3.0  # a Mute press that isn't sent by then failed (and is tried again)
MUTE_HID_IDLE = 20.0  # a button connection unused this long is opened afresh before a Mute press


def frame_is_sound(pcm: bytes) -> bool:
    """A decoded audio frame (s16le) with something audible in it."""
    import numpy as np

    if len(pcm) < 2:
        return False
    a = np.frombuffer(pcm[: len(pcm) // 2 * 2], np.int16)
    return int(np.abs(a.astype(np.int32)).max()) > SOUND_LEVEL


def phone_should_mute(wanted: bool, last_sound: float, now: float) -> bool:
    """Mute the phone's speaker now? Only while its sound plays on the PC (and the user wants it)."""
    return wanted and now - last_sound < SILENT_UNMUTE


def saved_phone_muted(cfg: dict, udid: Optional[str]) -> bool:
    """Did an earlier PhonyScreen leave this phone muted (config.json "phone_muted")?"""
    v = cfg.get("phone_muted")
    return bool(v) and (v is True or not udid or v == udid)


def save_phone_muted(muted: bool, udid: Optional[str]) -> None:
    from phonyscreen.config import update_config

    update_config(phone_muted=(udid or True) if muted else None)


PASSCODE_PHONES = 8  # iPhones whose passcode readings are kept (config "passcode_seen", by UDID)
# "no" this many connections in a row (and never a "yes" since): no passcode. Review of #212: at the owner's
# rate of wrong "no" (2 of 7, as if independent) a run of 3 comes within 20 connections 28 % of the time; with 10,
# under 0.1 % within 200. Only iPhones without a passcode pay for it: the card on their first 10 connections
NO_PASSCODE_AFTER = 10
# a connection that reads "no" reads again this many seconds after its start: any "yes" wins (both wrong "no" in
# the owner's log came right after an asleep iPhone was woken for the reconnect)
PASSCODE_REREAD = (5.0, 30.0)


def passcode_seen(cfg: dict, udid: Optional[str]) -> tuple[bool, int]:
    """What this iPhone said before (config.json "passcode_seen"): (a "yes" since the last run of "no"s that
    counted, how many "no" in a row)."""
    got = (cfg.get("passcode_seen") or {}).get(udid or "") if udid else None
    if isinstance(got, list) and len(got) == 2:
        return bool(got[0]), int(got[1] or 0)
    return False, 0


def save_passcode_seen(udid: Optional[str], yes: bool, no_run: int) -> None:
    from phonyscreen.config import load_config, update_config

    if not udid:
        return
    seen = {u: v for u, v in (load_config().get("passcode_seen") or {}).items() if u != udid}
    seen[udid] = [yes, no_run]
    update_config(passcode_seen=dict(list(seen.items())[-PASSCODE_PHONES:]))


def passcode_from(value: Optional[bool], yes: bool, no_run: int) -> tuple[Optional[bool], bool, int]:
    """``has_passcode`` from lockdown's PasswordProtected and what this iPhone said before, and what to keep:
    (has_passcode, yes, no_run). The reading isn't steady: the owner's iPhone (a passcode, used all day) read "no"
    on two of seven connections on 2026-12-14, and a "no" means neither the passcode card nor the number pad,
    which leaves an iPhone with a passcode impossible to unlock from the PC; a card shown to one without a
    passcode only goes away by itself. So "no" counts only after NO_PASSCODE_AFTER connections in a row said it
    (review of #212): until then it's unknown, and the card shows. A "yes" holds until such a run (the passcode
    removed); unknown readings change nothing."""
    if value is True:
        return True, True, 0
    if value is False:
        no_run += 1
        if no_run >= NO_PASSCODE_AFTER:
            return False, False, no_run
        return (True if yes else None), yes, no_run
    if no_run >= NO_PASSCODE_AFTER:
        return False, yes, no_run
    return (True if yes else None), yes, no_run


def camera_streaming(props: Any) -> Optional[bool]:
    """From the camera driver's IORegistry entry (AppleH16CamIn on an iPhone 17): is any camera streaming?
    Keys like BackCameraStreaming, BackSuperWideCameraStreaming, FrontCameraStreaming. Face ID's infrared
    camera (FrontIRCameraStreaming) doesn't count: unlocking would pause the mirror. None = no such keys."""
    if not isinstance(props, dict):
        return None
    flags = {k: v for k, v in props.items() if isinstance(k, str) and k.endswith("CameraStreaming")}
    if not flags:
        return None
    return any(bool(v) for k, v in flags.items() if "IR" not in k)


def find_camera_driver(plane: Any) -> Optional[str]:
    """The camera driver's class in an IOService plane dump (AppleH16CamIn; the number follows the chip)."""
    import re

    stack = [plane]
    while stack:
        n = stack.pop()
        if isinstance(n, dict):
            cls = n.get("className")
            if isinstance(cls, str) and re.fullmatch(r"AppleH\d+CamIn", cls):
                return cls
            stack.extend(n.get("children") or [])
    return None


def parse_battery(info: dict[str, Any]) -> Optional[tuple[int, bool]]:
    """(percent, charging) from the IOPMPowerSource registry entry, or None."""
    cur, top = info.get("CurrentCapacity"), info.get("MaxCapacity")
    if not isinstance(cur, (int, float)):
        return None
    pct = round(100 * cur / top) if isinstance(top, (int, float)) and top > 0 and top != 100 else round(cur)
    charging = bool(info.get("IsCharging")) or (bool(info.get("ExternalConnected")) and not info.get("FullyCharged"))
    return max(0, min(100, int(pct))), charging


def smooth_picture(saved: dict[str, Any]) -> bool:
    """Whether the saved settings want the picture buffer: on unless it was turned off (owner 2026-12-20)."""
    return bool(saved.get("smooth_picture", True))


class LeanDecoder:
    """Drop-in for pymobiledevice3's HevcToBgraTranscoder (feed/close/width/height)."""

    def __init__(self, server: "LeanMirror", vps: bytes, sps: bytes, pps: bytes) -> None:
        st = parse_sps(remove_emulation_prevention(sps[2:]))
        self.width = st.pic_width_in_luma_samples
        self.height = st.pic_height_in_luma_samples
        self._server = server
        self._planned_for = -1
        self._replan()
        self._codec: Any = av.codec.CodecContext.create("hevc", "r")
        # The stream uses wavefront (WPP) coding, so slice threading parallelises
        # each frame without the extra frames of delay that frame threading adds.
        self._codec.thread_type = "SLICE"
        self._codec.thread_count = max(2, min(8, os.cpu_count() or 2))
        with contextlib.suppress(Exception):
            list(self._codec.decode(av.Packet(b"".join(b"\x00\x00\x00\x01" + n for n in (vps, sps, pps)))))
        self._q: queue.Queue[Optional[tuple[bytes, float, Optional[int]]]] = queue.Queue()
        self._last_shown = 0.0
        self._pacer = pacing.Pacer()
        self._shelf: Optional[pacing.Shelf] = None  # made when the picture buffer is first used
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="lean-hevc", daemon=True)
        self._thread.start()

    def _replan(self) -> None:
        """Output size for the window's current target height. Called again whenever it changes, so
        resizing the window never restarts the stream (each restart shows iOS's "viewed remotely" banner)."""
        srv = self._server
        self._planned_for = srv.target_height
        self.out_w, self.out_h, self.view_w, self.view_h, _exact = srv.plan_scale(self.width, self.height)
        # The area filter counts every pixel of the iPhone's; FAST_BILINEAR skips some, so at sizes that aren't an exact
        # 1/2, 1/3 or 1/4 text came out jagged (0.9.0; ~1.5 ms more a picture at Actual, docs/ROADMAP.md 10h)
        self._interp = "AREA" if self.out_w < self.width else "FAST_BILINEAR"
        srv.frame_geometry = (self.width, self.height) + vs.content_size(self.width, self.height, srv._display_size)

    def feed(self, annexb: bytes) -> None:
        now = time.perf_counter()
        srv = self._server
        if now - srv.last_feed_t > 1.0:
            srv.feed_since = now  # data resumed after a pause: "no picture" counts from here
        srv.last_feed_t = now
        if srv.dirty_since and _has_key_nal(annexb):
            srv.dirty_since = 0.0  # a full frame arrived: references are clean again
        self._q.put((annexb, now, srv.frame_ts))

    def close(self) -> None:
        self._stop.set()
        self._q.put(None)
        self._thread.join(timeout=2.0)
        if self._shelf is not None:
            self._shelf.close()

    def _hand_on(self, paced: bool, *picture: Any) -> None:
        """To the window: at once, or through the picture buffer (also after it's turned off, until it's empty:
        the pictures stay in order)."""
        now = time.perf_counter()
        if not paced and (self._shelf is None or self._shelf.empty):
            self._server.deliver(*picture)
            return
        due = self._pacer.due(now) if paced else now
        if paced:
            with self._server.stats.lock:
                self._server.stats.held_ms.append((due - now) * 1000)
        if self._shelf is None:
            self._shelf = pacing.Shelf(self._server.deliver)
        self._shelf.put(due, *picture)

    def _run(self) -> None:
        stats = self._server.stats
        while not self._stop.is_set():
            try:
                item = self._q.get(timeout=0.05)
            except queue.Empty:
                continue
            if item is None:
                break
            annexb, t_in, ts = item
            paced = self._server.picture_buffer
            self._pacer.note(t_in, ts)  # also while it's off: it knows the arrivals when it's turned on
            t0 = time.perf_counter()
            try:
                frames = list(self._codec.decode(av.Packet(annexb)))
            except Exception as e:
                logger.debug("decode rejected AU: %s", e)
                self._server._on_decode_error_from_worker()
                continue
            t1 = time.perf_counter()
            with stats.lock:
                stats.decode_ms.append((t1 - t0) * 1000)
                stats.decoded += len(frames)
            if not frames:
                self._server._on_decode_error_from_worker()
                continue
            self._server.last_av_frame = frames[-1]  # full resolution, for screenshots
            rec = self._server.recorder
            if rec is not None:  # every decoded frame, even ones the window skips
                for f in frames:
                    rec.add_frame(f)
            # Every AU must be decoded (later frames reference it), but only the
            # newest one needs converting for display -- yet show one at least every
            # 0.1 s, or a decoder that's behind never shows anything. With the picture buffer
            # on, frames that came together are all shown, unless the decoder itself is behind.
            if not self._q.empty() and t1 - self._last_shown < 0.1 and (not paced or t1 - t_in > 0.1):
                with stats.lock:
                    stats.skipped += 1
                continue
            self._last_shown = t1
            frame = frames[-1]
            if self._server.target_height != self._planned_for:
                self._replan()
            rgb = frame.reformat(width=self.out_w, height=self.out_h, format="rgb24", interpolation=self._interp)
            plane = rgb.planes[0]
            data = bytes(plane)
            row, pitch, surf_w = self.out_w * 3, plane.line_size, self.out_w
            if pitch != row:  # rows padded for alignment
                if pitch % 3 == 0:
                    surf_w = pitch // 3  # padding becomes extra columns right of the visible area
                else:
                    data = b"".join(data[i * pitch : i * pitch + row] for i in range(self.out_h))
            with stats.lock:
                stats.convert_ms.append((time.perf_counter() - t1) * 1000)
            self._hand_on(paced, data, surf_w, self.out_h, self.view_w, self.view_h, t_in)


class LeanMirror(vs.VncStreamServer):
    """pymobiledevice3's stream server with the VNC side replaced by a local window."""

    restart_t = 0.0  # when the stream was last restarted (any reason)
    status_since = 0.0  # when ``status`` became what it is: "Starting video..." may begin hours after the window opened (secondstart.py)
    camera_paused = False  # the phone's camera is on: streams stopped until it is off again (_camera_loop)
    tray_paused = False  # hidden in the tray with "Pause while hidden" on: streams stopped until it is shown
    idle_paused = False  # nothing used PhonyScreen for a while (v0.7 R14): streams stopped until a click
    lock_on_stop = False  # press Lock as the session ends (the window sets it on a quit: "Lock the iPhone when PhonyScreen quits")
    _streams_stopped = False  # what _apply_pause last did (the two flags above say what is wanted)
    _streams_begun = False  # _first_streams is done: from then on set_sound starts and stops the sound stream
    picture_buffer = True  # even out the pictures (pacing.py): setting "smooth_picture", Settings > About > Developer
    frame_ts: Optional[int] = None  # the iPhone's timestamp on the newest video packet (RTP)
    phone_rtcp_t = 0.0  # when the phone last sent an RTCP report on the video stream (about once a second)
    last_input_t = 0.0  # when the window last sent the phone a touch, key or button
    clipboard: Optional[clipnote.Held] = None  # what's on the iPhone's clipboard now; None = can't know (clipnote.py)
    clip_unsent = False  # the last Windows copy didn't get there: the window offers it again
    clip_typed_since = False  # something was typed through the clipboard since the last copy went there (the window asks)
    _clip_typed = False  # ç, ş ... typed through the clipboard is on it now, ``clipboard`` is to be put back

    def __init__(self, rsd: Any, target_height: int) -> None:
        phoneclip.install()  # Gmail/browser copies often carry only HTML inline: read their text from it
        super().__init__(rsd, decoder="av", share_clipboard=True)  # creates the pasteboard monitor
        if self._clipboard_monitor is not None:
            # A rich copy whose primary type isn't text/HTML: pull every representation. Can take up
            # to ~64 s for a Notes copy (pasteboard only, not video); otherwise it never arrives.
            self._clipboard_monitor._allow_full_pull = True
        self.target_height = target_height
        self.frame_geometry: Optional[tuple[int, int, int, int]] = None  # stream frame w, h, visible w, h
        self.last_av_frame: Any = None  # newest decoded frame (screenshots)
        self.recorder: Optional[capture.Recorder] = None
        self.battery: Optional[tuple[int, bool]] = None  # (percent, charging), polled every BATTERY_EVERY s
        self.has_passcode: Optional[bool] = None  # lockdown's PasswordProtected, read once (None: not known)
        self.last_frame_t = time.perf_counter()  # last picture handed to the window
        self.feed_since = self.last_frame_t  # when video data last started flowing after a pause
        self.backlight: Optional[str] = None  # the phone's screen state, once known (see _apply_display)
        self.stats = Stats()
        self.last_feed_t = time.perf_counter()
        self.slot: Optional[tuple[bytes, int, int, int, int, float, int]] = None
        self.slot_lock = threading.Lock()
        self.newframe_pending = threading.Event()
        self.status = "Starting video..."
        # Set when the decoder may hold broken references (decode error, lost
        # packets); cleared by the next full frame. Too long -> restart stream.
        self.dirty_since = 0.0
        self.last_pli_t = 0.0
        self.frame_seq = 0
        self.input_buf: deque[tuple[Any, ...]] = deque()
        self.input_evt: Optional[asyncio.Event] = None
        self.stop_event: Optional[asyncio.Event] = None
        # (width, height, rotation) of the picture as shown in the window; touch coordinates are
        # mapped back to the phone through it. Set by the window thread; None = unrotated frame.
        self.display_map: Optional[tuple[int, int, int]] = None
        # The base server only runs keyframe recovery while a client is attached.
        self.client = vs._VncClient(None, None)  # type: ignore[arg-type]
        self.pump: Optional[tc.TouchPump] = None  # plays the virtual fingers to the phone (touch.py)
        self.phone_clip: Optional[tuple[int, str, bool]] = None  # (sequence, text, private) last copied on the phone
        self.phone_image: Optional[tuple[int, bytes, bool]] = None  # (sequence, PNG/JPEG..., private) picture copied on the phone
        self._pushed_images: set[str] = set()  # hashes of pictures sent from Windows (not phone copies)
        self.player: Optional[Any] = None  # phonyscreen.audio.AudioPlayer, when sound is on
        self.sound_wanted = True
        self.pc_level = 1.0  # PhonyScreen's own volume (Settings > Sound; F11 / F12 while the iPhone is muted)
        self.mute_phone_wanted = True  # mute the phone's own speaker while its sound plays here
        self._phone_muted = False
        self._sound_t = -1e9  # when the phone's sound was last audible in the stream
        self.audible_t = -1e9  # the same, only from real sound (the protected-video note; _sound_t is also set by hand)
        self._mute_press_t = -1e9  # last Mute key press
        self._mute_hid: Optional[hs.IndigoHIDService] = None  # button connection for Mute presses
        self._mute_hid_t = -1e9  # when it was last used
        self._mute_fails = 0  # Mute presses in a row that couldn't be sent
        self._mute_lock = asyncio.Lock()  # Mute presses and volume keys, one at a time
        self._clip_pull_evt: Optional[asyncio.Event] = None
        self._clip_change: Any = None  # pasteboard state last seen by pull_phone_clipboard
        self._audio_tasks: list[asyncio.Task[None]] = []
        self._clip_seq = 0
        # Typing what the virtual keyboard can't (ç, ş, ğ, @ via AltGr, ...) goes through the phone's clipboard:
        self._typed_texts: set[str] = set()  # texts put there to type them: never a copy on the phone
        self._typed_word = TypedWord()  # a paste mid-word pastes the whole word (iOS's smart insert)
        self._kb_used_t = 0.0  # last PC typing through the virtual keyboard (KEYBOARD_IDLE)
        self._clip_first = asyncio.Event()  # what the phone's clipboard held at the start has been read
        self._put_back: tuple[Optional[str], float] = (None, 0.0)  # (text, when) we restored after typing
        self._clip_restore_task: Optional[asyncio.Task[None]] = None
        self.drop_result: Optional[tuple] = None  # (sequence, message, card or None) of the last file drop
        self._drop_task: Optional[asyncio.Task[None]] = None
        # Connection health. ``lost`` is set (and run() returns) once the tunnel or the phone stops
        # answering; the backend then builds a new tunnel and a new LeanMirror.
        self.lost: Optional[str] = None
        self.link_check: Optional[Callable[[], Optional[str]]] = None  # tunnel dead? (blocking; a thread runs it)
        self.clear_stale = False  # stop the phone's leftover media sessions before starting (reconnects)
        self._suspect_t = 0.0  # last connection error seen anywhere
        self._link_errors_logged = 0.0  # rate limit for one-line error reports

    # -- decode side ---------------------------------------------------------
    def plan_scale(self, w: int, h: int) -> tuple[int, int, int, int, bool]:
        """Scale so the visible part of the frame (minus encoder padding) is the window's height."""
        cw, ch = vs.content_size(w, h, self._display_size)
        return sizing.plan(w, h, cw, ch, int(self.target_height))

    def _new_transcoder(self, vps: bytes, sps: bytes, pps: bytes) -> Any:
        return LeanDecoder(self, vps, sps, pps)

    def _apply_display(self, display: dict[str, Any]) -> bool:
        """Also note the screen's backlight: "activeOn", "activeDimmed" (idle, before auto-lock),
        "inactiveOn" (always-on lock screen) or "off". The display monitor sees every change within
        ~1 s; the window's locked view follows it."""
        light = display.get("backlightState", self.backlight)
        if light != self.backlight:
            logger.info("phone screen: %s", light)
            self.backlight = light
        return super()._apply_display(display)

    def _fire_decoder_refresh(self, now: float, *, reason: str) -> None:
        """Replaces the base behaviour, which PAUSES decoding until the phone answers a
        keyframe request -- this phone rarely answers, so video froze. Here decoding
        continues; we ask once for a keyframe and let the watchdog restart the stream
        (which always yields a fresh keyframe) if none arrives within KEYFRAME_WAIT."""
        t = time.perf_counter()
        if not self.dirty_since:
            self.dirty_since = t
            logger.debug("references may be broken (%s) - requesting keyframe", reason)
        if t - self.last_pli_t > 0.5:
            self.last_pli_t = t
            task = asyncio.create_task(self._send_rtcp_pli())
            self._pli_tasks.add(task)
            task.add_done_callback(self._pli_tasks.discard)

    def deliver(self, data: bytes, w: int, h: int, vw: int, vh: int, t_in: float) -> None:
        self.last_frame_t = time.perf_counter()  # the watchdog's "picture still moving" signal
        with self.slot_lock:
            self.frame_seq += 1
            self.slot = (data, w, h, vw, vh, t_in, self.frame_seq)
        if lab.MOTION is not None:
            lab.MOTION.offer(data, w, h, vw, vh, t_in, self.frame_seq)
        loop = self._loop
        if loop is not None:
            # Keeps the base class's keyframe-recovery bookkeeping and pointer
            # mapping (it maps clicks against _fb_width/_fb_height = view size).
            fb_w, fb_h, rot = self.display_map or (vw, vh, 0)
            loop.call_soon_threadsafe(self._broadcast_frame, data, fb_w, fb_h, rot)
        if not self.newframe_pending.is_set():
            self.newframe_pending.set()
            with contextlib.suppress(Exception):
                pygame.event.post(pygame.event.Event(NEWFRAME))

    # -- input side ------------------------------------------------------------
    def post_input(self, *event: Any) -> None:
        if lab.REC is not None:
            lab.on_post(event)
        if self.streams_paused and event[0] in ("touch", "key", "type_text", "swipe_up", "swipe_down"):
            return  # no stream: the phone takes no touches or keys (and the window says why)
        if event[0] not in NOT_INPUT:
            self.last_input_t = time.perf_counter()  # still_screen: input the phone never answered with a picture
        if event[0] in ("clip_to_phone", "clip_image_to_phone"):
            self.clip_typed_since = False
            if event[-1] != "typed":  # (that one was there already)
                self.clip_unsent = True  # until it's there, also if the connection drops before its turn
        elif event[0] == "type_text":
            self.clip_typed_since = True
        loop = self._loop
        if loop is None or self.input_evt is None:
            return
        if event[0] == "touch":  # straight to the pump: not queued behind slow events (typing, buttons)
            if self.pump is not None:
                loop.call_soon_threadsafe(self.pump.feed, *event[1:])
            if event[2] == "down":  # may move the cursor: in order with the typing queued before it
                loop.call_soon_threadsafe(self._push_input, ("cursor_moved",))
            return
        loop.call_soon_threadsafe(self._push_input, event)

    # -- the iPhone's clipboard (clipnote.py) -----------------------------------
    @property
    def _clip_known(self) -> Optional[str]:
        """The text to put back after typing through the clipboard, None if it wasn't one or we can't know. Not read
        back before typing: a read right after one of our writes can return stale contents."""
        return self.clipboard.text if self.clipboard is not None else None

    @_clip_known.setter
    def _clip_known(self, text: Optional[str]) -> None:
        self.clipboard = clipnote.text(text) if text is not None else None

    def _clip_change_now(self) -> Any:
        """The number of the last change of the iPhone's clipboard that the monitor saw."""
        return getattr(getattr(self, "_clipboard_monitor", None), "_last_change", None)

    def _own_clip_changes(self) -> list[Any]:
        return list(getattr(getattr(self, "_clipboard_monitor", None), "_own_changes", None) or [])

    def _phone_holds(self) -> Optional[clipnote.Held]:
        """What's on the iPhone's clipboard now; None = can't know."""
        held = self.clipboard
        if held is None or self._clip_typed:
            return None
        return clipnote.Held("other") if self._phone_moved_on(held) else held

    def _phone_moved_on(self, held: Optional[clipnote.Held]) -> bool:
        """The iPhone's clipboard was changed there since ``held``. The monitor doesn't report a copy without text or
        picture, but its number moved on."""
        last = self._clip_change_now()
        known = (held.before, held.change) if held is not None else ()
        return last is not None and last not in known and last not in self._own_clip_changes()

    def _typed_over(self, copy: clipnote.Held) -> bool:
        """A letter typed through the iPhone's clipboard is on it now instead of ``copy`` (a picture can't be put back),
        and nothing newer from the iPhone was or is there."""
        held = self.clipboard
        return self._clip_typed and (held is None or copy.same(held)) and not self._phone_moved_on(held)

    async def _windows_copy(self, copy: clipnote.Held, size: str, why: str, send: Callable[[Any], Any]) -> None:
        """A copy made on the PC -> the iPhone's clipboard, unless it's known to hold exactly that. ``why`` "again": an old
        copy for a connection that never got it; it must not replace something newer on the iPhone. "typed": it was
        there, and goes back only if a letter typed since replaced it (``_typed_over``)."""
        again = why == "again"
        monitor = self._clipboard_monitor
        if monitor is None:
            self.clip_unsent = True
            logger.info("Windows %s not sent: the iPhone's clipboard can't be reached", copy.kind)
            return
        if again:
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self._clip_first.wait(), CLIP_FIRST_WAIT)
        held = self._phone_holds()
        if copy.same(held) or (again and held is not None) or (why == "typed" and not self._typed_over(copy)):
            if why != "typed":
                self.clip_unsent = False
            logger.info("Windows %s not sent: the iPhone's clipboard has %s", copy.kind,
                        "it already" if copy.same(held) else "something newer")
            return
        copy.before, own = self._clip_change_now(), self._own_clip_changes()
        self.clipboard, self.clip_unsent = None, True  # (should it fail)
        await send(monitor)
        self.clipboard, self.clip_unsent, self._clip_typed = copy, False, False
        logger.info("Windows %s -> phone clipboard (%s%s)", copy.kind, size,
                    ", again: a typed letter had replaced it" if why == "typed" else "")
        await self._clipboard_set_done()  # a Ctrl+V right behind must paste this
        if monitor._set_tasks:  # a big picture: the answer comes later, the queue goes on
            self._spawn(self._confirm_copy(copy, own))
        else:
            await self._confirm_copy(copy, own)

    async def _confirm_copy(self, copy: clipnote.Held, own: list[Any]) -> None:
        """No answer from the iPhone (it names the change our copy made): we can't know whether it's there."""
        await self._clipboard_set_done(CLIP_ANSWER_WAIT)
        if self._own_clip_changes() == own and self.clipboard is copy:
            self.clipboard, self.clip_unsent = None, True
            logger.info("Windows %s: the iPhone didn't confirm it", copy.kind)

    def _push_input(self, event: tuple[Any, ...]) -> None:
        self.input_buf.append(event)
        assert self.input_evt is not None
        self.input_evt.set()

    async def _input_worker(self) -> None:
        assert self.input_evt is not None
        buf = self.input_buf
        while True:
            if not buf:
                self.input_evt.clear()
                await self.input_evt.wait()
                continue
            ev = buf.popleft()
            if lab.REC is not None:
                lab.on_dequeue(ev, False)
            try:
                if ev[0] == "key":
                    await self._handle_key(self.client, ev[1], ev[2])
                    self._kb_used_t = time.perf_counter()
                    if ev[1]:
                        c = self.client
                        if c.mod_cmd or c.mod_ctrl or c.mod_alt:  # Cmd+V, Cmd+A ...: not typing
                            self._typed_word.forget()
                        else:
                            self._typed_word.key(ev[2], time.perf_counter())
                elif ev[0] == "cursor_moved":  # a touch down ...
                    self._typed_word.forget()
                elif ev[0] == "focus_lost":  # the user may type on the phone itself now
                    self._typed_word.forget()
                    await self._release_keyboard("the window lost focus")
                elif ev[0] == "release_keyboard":
                    await self._release_keyboard(ev[1])
                elif ev[0] == "phone_mute_sync":
                    await self._sync_phone_mute()
                elif ev[0] == "swipe_up":
                    self._typed_word.forget()
                    await self._swipe_up_from_bottom(ev[1])
                elif ev[0] == "swipe_down":
                    self._typed_word.forget()
                    await self._swipe_down_from_top(ev[1])
                elif ev[0] == "app_switcher":
                    self._typed_word.forget()
                    if len(ev) > 1 and ev[1]:
                        await asyncio.sleep(ev[1])  # after the touch that asked for it has lifted
                    await self._open_app_switcher()
                elif ev[0] == "type_text":
                    text = ev[1]
                    while buf and buf[0][0] == "type_text":  # typed during the last paste: one paste
                        text += buf.popleft()[1]
                    erase, text = self._typed_word.paste(text, time.perf_counter())
                    await self._type_text(text, erase)
                    self._kb_used_t = time.perf_counter()
                elif ev[0] == "type_keys":  # a private Windows copy, pasted: keys only, never the clipboard
                    self._typed_word.forget()
                    await self._type_keys(ev[1])
                    self._kb_used_t = time.perf_counter()
                elif ev[0] == "clip_to_phone":
                    text = ev[1]
                    await self._windows_copy(clipnote.text(text, from_pc=True), f"{len(text)} chars", ev[2] if len(ev) > 2 else "",
                                             lambda monitor: monitor.set_text(text))
                elif ev[0] == "clip_image_to_phone":
                    data = ev[1]
                    await self._windows_copy(clipnote.picture(data, from_pc=True), f"{len(data) // 1024} KB", ev[2] if len(ev) > 2 else "",
                                             lambda monitor: monitor.set_image(data, "public.png"))
                elif ev[0] == "button":
                    self._typed_word.forget()
                    page, code = ev[1]
                    if len(ev) > 2 and ev[2]:
                        await asyncio.sleep(ev[2])  # after the touch that asked for it has lifted
                    hold = ev[3] if len(ev) > 3 else 0.05
                    if (page, code) in VOLUME_BUTTONS:
                        await self._press_volume(page, code, hold)
                    else:
                        await self._press_button(page, code, hold)
            except Exception as e:
                if is_link_error(e):
                    self.note_link_error(f"input {ev[0]}", e)
                else:
                    logger.exception("input event failed: %r", ev[0])

    async def _handle_pointer(self, client: Any, button_mask: int, x: int, y: int) -> None:
        if lab.REC is not None:
            lab.rec("touch", x=x, y=y, m=button_mask, was=client.pressed, interp=False,
                    fb=(self._fb_width, self._fb_height))
        await super()._handle_pointer(client, button_mask, x, y)

    async def _send_touch(self, contacts: list[tuple[int, int, int, bool]]) -> None:
        """One mainTouchscreen report: (identity 0..4, u, v 0..65535, touching) per finger."""
        await self._ensure_hid()
        assert self._uhs is not None and self._touch_service_id is not None
        report = hs.build_multitouch_report([TouchscreenContact(*c) for c in contacts])
        await self._uhs.send_report(self._touch_service_id, report)

    async def _send_touch_safe(self, contacts: list) -> None:
        try:
            await self._send_touch(contacts)
        except Exception as e:
            if is_link_error(e):
                self.note_link_error("touch", e)
                if self._uhs is not None:  # a broken HID connection: connect again on the next touch
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(self._stop_hid(), 2.0)
            else:
                logger.exception("touch report failed")

    def _to_unit(self, x: float, y: float) -> tuple[float, float]:
        return vs.framebuffer_to_display(x, y, max(2, self._fb_width), max(2, self._fb_height), self._fb_rotation)

    def _lab_touch_sent(self, report: list) -> None:
        if lab.REC is not None:
            lab.rec("touchrep", c=report, fb=(self._fb_width, self._fb_height), rot=self._fb_rotation)

    async def _send_hid_button(self, page: int, code: int, *, down: bool) -> None:
        if lab.REC is not None:
            lab.rec("hid_button", page=page, code=code, down=down)
        await super()._send_hid_button(page, code, down=down)

    async def _press_button(self, page: int, code: int, hold: float = 0.05) -> None:
        await self._send_hid_button(page, code, down=True)
        try:
            await asyncio.sleep(hold)
        finally:  # never leave a button held down, even when cancelled
            await self._send_hid_button(page, code, down=False)

    async def _press_volume(self, page: int, code: int, hold: float = 0.05) -> None:
        """A volume key un-mutes a muted iPhone (tested 2026-12-09: Mute, Volume Up, Mute again muted
        it again), and Mute is a toggle we can only count: while we hold the phone muted the key is
        not sent, or every later Mute press would be inverted. Nothing is lost: the speaker is silent
        then, and the sound on the PC doesn't follow the phone's volume."""
        async with self._mute_lock:
            if self._phone_muted:
                logger.info("volume key not sent: the iPhone's speaker is muted while its sound plays on this PC")
                return
            await self._press_button(page, code, hold)

    async def _swipe_up_from_bottom(self, delay: float) -> None:
        """A finger-paced swipe up from the bottom edge (opens the passcode screen from the lock screen)."""
        if delay:
            await asyncio.sleep(delay)
        w, h = self._fb_width, self._fb_height
        if w <= 0 or h <= 0:
            return
        x, steps = w // 2, 12
        for i in range(steps + 1):
            y = round((h - 1) - (h * 0.45) * i / steps)
            await self._handle_pointer(self.client, 1, x, y)
            await asyncio.sleep(TOUCH_INTERVAL)
        await self._handle_pointer(self.client, 0, x, y)
        await asyncio.sleep(0.5)  # let the passcode field appear before digits arrive

    async def _swipe_down_from_top(self, x_frac: float) -> None:
        """A finger-paced swipe down from the top edge at ``x_frac`` of the width: Control Center from the top
        right, Notification Center from the top left (Ctrl + 4 / 5). The virtual keyboard has no Globe key for
        the iPad's Globe + C / N. In the phone's own portrait coordinates: in a landscape app the top edge is
        elsewhere and this may do nothing."""
        w, h = self._fb_width, self._fb_height
        if w <= 0 or h <= 0:
            return
        x, steps = round((w - 1) * x_frac), 12
        for i in range(steps + 1):
            y = round((h * 0.4) * i / steps)
            await self._handle_pointer(self.client, 1, x, y)
            await asyncio.sleep(TOUCH_INTERVAL)
        await self._handle_pointer(self.client, 0, x, y)

    async def _open_app_switcher(self) -> None:
        """Home pressed twice quickly: iOS opens the App Switcher, as with a physical Home button."""
        for i in range(2):
            if i:
                await asyncio.sleep(APP_SWITCHER_GAP)
            await self._send_hid_button(*HOME_BUTTON, down=True)
            await asyncio.sleep(0.05)
            await self._send_hid_button(*HOME_BUTTON, down=False)

    async def _start_lean_audio(self) -> None:
        """Ask the phone for its system audio (paired with the video session, as Xcode does),
        decode it with FFmpeg and play it on the PC."""
        from phonyscreen.audio import AacEldDecoder, AudioPlayer

        player = AudioPlayer()
        player.set_level(self.pc_level)
        if not await start_player(player):
            return
        svc: Any = None
        transport: Any = None
        try:
            svc = vs.DisplayService(self._rsd)
            await svc.connect()
            transport, receiver_ip = vs.open_media_receiver(svc, (4 * 1024 * 1024, 1024 * 1024))
            answer = await svc.start_audio_stream(
                receiver_ip=receiver_ip,
                receiver_port=transport.port,
                sender_ip=self._sender_ip,
                client_session_id=self._shared_session_id,
            )
        except BaseException:
            # The phone can refuse (2026-12-11: "a phone or VoIP call is in progress", when the window came back
            # from the tray during a call). The player was already playing: left unclosed, Python freed it a few
            # seconds later while PortAudio's thread still called into it, and PhonyScreen crashed (access
            # violation, no Python frame). Close everything that was opened.
            player.close()
            if transport is not None:
                with contextlib.suppress(Exception):
                    transport.close()
            if svc is not None:
                await settle(svc.close(), 2.0)
            raise
        cfg = answer["connection"].get("streamConfig", {})
        source_port = int(cfg.get("SourcePort", 0))
        self._audio_local_ssrc = int(cfg.get("RemoteSSRC", 0))
        self._audio_remote_ssrc = int(cfg.get("LocalSSRC", 0))
        self._audio_rtcp_dest = (self._sender_ip, source_port) if source_port else None
        self._audio_transport, self._audio_svc, self.player = transport, svc, player
        self._audio_rtp_highest_seq = 0  # a new stream numbers its packets from anywhere
        decoder = AacEldDecoder()
        self._audio_tasks.append(asyncio.create_task(self._lean_audio_recv(transport, decoder, player)))
        if self._audio_rtcp_dest and self._audio_local_ssrc and self._audio_remote_ssrc:
            # receiver reports keep the phone from ending the audio session after ~20 s
            self._audio_tasks.append(asyncio.create_task(self._audio_rtcp_send_loop(transport)))
        logger.info("phone audio on")

    async def _lean_audio_recv(self, transport: Any, decoder: Any, player: Any) -> None:
        errors = 0
        while True:
            try:
                data = await transport.recv(65535)
            except (OSError, asyncio.CancelledError):
                return
            if len(data) < 12 or 64 <= (data[1] & 0x7F) <= 95:  # too short / RTCP
                continue
            if not self.sound_wanted:  # switched off: from this moment nothing plays or is recorded (#315)
                continue
            seq = int.from_bytes(data[2:4], "big")
            cur = self._audio_rtp_highest_seq
            cycles, last16 = (cur >> 16) & 0xFFFF, cur & 0xFFFF
            if seq < last16 and last16 - seq > 0x8000:
                cycles = (cycles + 1) & 0xFFFF
            ext = (cycles << 16) | seq
            if cur == 0 or ((ext - cur) & 0xFFFFFFFF) < 0x80000000:
                self._audio_rtp_highest_seq = ext
            off = 12 + 4 * (data[0] & 0x0F)
            if data[0] & 0x10:
                off += 4 + 4 * int.from_bytes(data[off + 2 : off + 4], "big")
            try:
                pcm = decoder.decode(data[off:])
                if frame_is_sound(pcm):
                    self._sound_t = self.audible_t = time.perf_counter()
                player.push(pcm)
                rec = self.recorder
                if rec is not None:
                    rec.add_sound(pcm)
                errors = 0
            except Exception as e:
                errors += 1
                if errors in (1, 50):
                    logger.debug("audio frame dropped: %s", e)

    async def _stop_lean_audio(self) -> None:
        for t in self._audio_tasks:
            t.cancel()
        for t in self._audio_tasks:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        self._audio_tasks.clear()
        for closer in (getattr(self._audio_transport, "close", None),):
            with contextlib.suppress(Exception):
                if closer:
                    closer()
        svc, player = self._audio_svc, self.player
        self._audio_transport = self._audio_svc = self.player = None
        if svc is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(svc.close(), timeout=2.0)
        if player is not None:
            await asyncio.to_thread(player.close)  # ~30 ms: the picture runs on meanwhile (set_sound)

    def set_sound(self, on: bool) -> None:
        """"Sound on this PC" (the window's thread): starts and stops the phone's sound stream at once (#315, owner
        2026-12-22). Off counts from this moment, also for a recording: ``_lean_audio_recv`` drops what still
        arrives while the stream stops. Before the first streams, and while a pause holds, it's only noted:
        their start reads it."""
        self.sound_wanted = on
        player = self.player
        if player is not None:
            player.set_enabled(on)
        loop = self._loop
        if loop is not None:
            with contextlib.suppress(RuntimeError):  # the backend's loop is already closed
                loop.call_soon_threadsafe(lambda: self._spawn(self._sync_sound()))

    async def _sync_sound(self) -> None:
        """Start or stop the sound stream to match the switch, under the pauses' lock; the video runs on. Not
        ``post_input`` for the mute: it counts as input, and on a still screen that no picture answers, the
        watchdog would restart the video for it."""
        self._push_input(("phone_mute_sync",))  # off: the phone gets its speaker back now, not after the stop
        async with self._pause_lock():
            ending = self.lost is not None or (self.stop_event is not None and self.stop_event.is_set())
            if not self._streams_begun or self._streams_stopped or self.streams_paused or ending:
                return
            if self.sound_wanted == (self.player is not None):
                return
            if not self.sound_wanted:
                await settle(self._stop_lean_audio(), 3.0)
                logger.info("phone audio off: Sound on this PC is off")
                return
            try:
                await self._start_lean_audio()
            except Exception as e:
                logger.warning("phone audio unavailable: %s", describe(e))
            if self.stop_event is not None and self.stop_event.is_set():  # the teardown's stop came before it was up
                await settle(self._stop_lean_audio(), 3.0)

    def set_pc_level(self, level: float) -> None:
        """PhonyScreen's own volume (any thread: the player reads it per 10 ms frame)."""
        self.pc_level = max(0.0, min(1.0, float(level)))
        if self.player is not None:
            self.player.set_level(self.pc_level)

    @property
    def sound_here(self) -> bool:
        """The iPhone's sound plays on this PC and not on its speaker (we muted it): F11 / F12 are ours then."""
        return bool(self._phone_muted and self.sound_wanted and self.player is not None)

    def set_mute_phone(self, on: bool) -> None:
        """"Mute iPhone speaker" (Settings › Sound). Not through ``post_input``: that counts as input to the iPhone, and
        on a still screen the watchdog would restart the picture for it, with iOS's banner (roadmap 10i, 2026-12-22)."""
        self.mute_phone_wanted = on
        if self._loop is not None and self.input_evt is not None:
            self._loop.call_soon_threadsafe(self._push_input, ("phone_mute_sync",))

    def _mute_wanted(self) -> bool:
        base = bool(self.mute_phone_wanted and self.sound_wanted and self.player is not None and self.player.ok)
        return phone_should_mute(base, self._sound_t, time.perf_counter())

    async def _press_mute(self) -> None:
        """One press of the phone's Mute key; raises if it couldn't be sent (the caller then keeps
        its idea of the phone's state and tries again). On a connection of its own, opened afresh
        when it sat unused for MUTE_HID_IDLE (a long-idle connection is the one press that matters
        most, the unmute when PhonyScreen closes)."""
        page, code = vs._BTN_MUTE
        if lab.REC is not None:
            lab.rec("hid_button", page=page, code=code, down=True, mute=True)
        now = time.perf_counter()
        if self._mute_hid is not None and now - self._mute_hid_t > MUTE_HID_IDLE:
            await self._close_mute_hid()
        try:
            if self._mute_hid is None:
                ihs = hs.IndigoHIDService(self._rsd)
                await ihs.connect()
                self._mute_hid = ihs
            ihs = self._mute_hid
            await ihs.send_button(page, code, hs.HID_BUTTON_STATE_DOWN)
            try:
                await asyncio.sleep(0.05)
            finally:  # never leave the key held down, even when cancelled
                await ihs.send_button(page, code, hs.HID_BUTTON_STATE_UP)
            self._mute_hid_t = time.perf_counter()
        except BaseException:
            await self._close_mute_hid()
            raise

    async def _close_mute_hid(self) -> None:
        ihs, self._mute_hid = self._mute_hid, None
        if ihs is not None:
            await settle(ihs.close(), 1.0)

    async def _sync_phone_mute(self, force: bool = False) -> None:
        """Mute is a toggle on iOS: press it to mute while the phone's sound plays on the PC, press
        again to give the phone its sound back (its volume level is untouched). Captured audio isn't
        affected. Not more often than MUTE_MIN_GAP, unless ``force`` (closing). The state changes
        only after the press was sent, and is saved for the next launch. Raises if it wasn't sent."""
        want = self._mute_wanted()
        if want == self._phone_muted:
            return
        now = time.perf_counter()
        if not force and now - self._mute_press_t < MUTE_MIN_GAP:
            return
        self._mute_press_t = now
        async with self._mute_lock:
            await asyncio.wait_for(self._press_mute(), MUTE_PRESS_TIMEOUT)
            self._phone_muted = want
        self._mute_fails = 0
        udid = getattr(self._rsd, "udid", None)
        try:
            await asyncio.to_thread(save_phone_muted, want, udid)
        except Exception as e:  # noqa: BLE001 - the state in memory is still right
            logger.warning("couldn't save the iPhone speaker state: %s", describe(e))
        if want:
            logger.info("iPhone speaker muted (its sound plays on this PC)")
        else:
            logger.info("iPhone speaker unmuted (%s)",
                        "PhonyScreen is closing" if force
                        else f"no sound for {SILENT_UNMUTE:.1f} s: calls and other sounds play on the phone"
                        if self.mute_phone_wanted and self.sound_wanted and self.player is not None
                        else "not playing its sound on this PC")

    def _muted_from_before(self) -> None:
        """A connection that starts with the phone muted (an earlier connection or launch left it so)
        waits SILENT_UNMUTE for the stream's first sound before unmuting: otherwise it unmuted and
        muted again within 0.3 s while a video played (measured on the phone, 2026-12-01)."""
        if self._phone_muted:
            logger.info("the iPhone speaker is muted from before: it stays muted while its sound plays here, "
                        "else it gets its sound back in %.1f s", SILENT_UNMUTE)
            self._sound_t = time.perf_counter()

    async def _phone_mute_loop(self) -> None:
        """Follow the phone's sound: mute its speaker while sound plays here, unmute when it stops
        (also with sound off: a phone left muted by an earlier launch gets its sound back)."""
        while True:
            await asyncio.sleep(0.1)
            if self._mute_wanted() == self._phone_muted:
                continue
            try:
                await self._sync_phone_mute()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self._mute_fails += 1
                if self._mute_fails in (1, 10) or self._mute_fails % 100 == 0:
                    logger.warning("Mute key press failed (%d in a row; trying again): %s",
                                   self._mute_fails, describe(e) or type(e).__name__)

    def send_drop(self, drops: list["dropfile.Dropped"]) -> None:
        """Files dropped on the window go on the phone's clipboard (thread-safe). Not through the
        input queue: typing and buttons don't wait for a big file. ``drop_result`` says how it went."""
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(self._start_drop, drops)

    def _start_drop(self, drops: list["dropfile.Dropped"]) -> None:
        self._drop_task = self._spawn(self._send_drop(drops))  # (a second drop replaces the attribute)

    async def _send_drop(self, drops: list["dropfile.Dropped"]) -> None:
        from pymobiledevice3.remote.core_device import pasteboard_service as pb

        name, total, t0 = dropfile.what(drops), sum(d.size for d in drops), time.perf_counter()
        try:
            if self._clip_restore_task is not None and not self._clip_restore_task.done():
                self._clip_restore_task.cancel()  # "put the old text back" after a typed ç would replace the file
            for d in drops:
                if d.kind == "picture":  # not a copy made on the phone when it is read back
                    self._pushed_images.add(hashlib.sha1(d.data).hexdigest())
            first = drops[0]
            payload = first.text.encode("utf-8") if first.kind == "text" else first.data
            timeout = DROP_TIMEOUT + total / DROP_MIN_RATE
            monitor = self._clipboard_monitor
            held, self.clipboard = clipnote.dropped(drops), None  # (can't know until it's there)
            held.before = self._clip_change_now()
            if monitor is not None:  # the monitor recognises its own change
                await asyncio.wait_for(monitor._set(dropfile.items(drops), pb._fingerprint(payload), 5.0), timeout)
                await self._clipboard_set_done(timeout)
                if monitor._set_tasks:
                    raise TimeoutError("the iPhone didn't confirm it")
            else:
                async with pb.PasteboardService(self._rsd) as service:
                    await asyncio.wait_for(service.set(dropfile.items(drops)), timeout)
            self.clipboard, self._clip_typed, self.clip_unsent = held, False, False
            logger.info("dropped %s -> phone clipboard (%s as %s, %.1f s)", "file" if len(drops) == 1 else f"{len(drops)} files",
                        dropfile.size_text(total), ", ".join(sorted({d.uti or "text" for d in drops})),
                        time.perf_counter() - t0)
            msg, card = dropfile.done_message(drops), dropfile.card(drops)
        except Exception as e:  # noqa: BLE001 - told to the user
            if is_link_error(e):
                self.note_link_error("file drop", e)
            logger.warning("dropped file not sent (%s): %s", dropfile.size_text(total), describe(e) or type(e).__name__)
            msg, card = f"Couldn't send {name} to the iPhone", None
        # (sequence, message, the card after it (v0.7 R17) or None when it failed)
        self.drop_result = ((self.drop_result[0] if self.drop_result else 0) + 1, msg, card)

    def pull_phone_clipboard(self, delay: float = 0.0) -> None:
        """Ask for a fresh look at the phone's clipboard (thread-safe), e.g. when PhonyScreen loses
        focus: the user may have copied something on the phone and is about to paste in Windows."""
        loop, evt = self._loop, self._clip_pull_evt
        if loop is not None and evt is not None:
            loop.call_soon_threadsafe(lambda: loop.call_later(delay, evt.set))

    async def _clip_pull_loop(self) -> None:
        from pymobiledevice3.remote.core_device import pasteboard_service as pb

        assert self._clip_pull_evt is not None
        first = True
        while True:
            if not first:
                await self._clip_pull_evt.wait()
            self._clip_pull_evt.clear()
            try:
                # allow_full_pull: see __init__; read_pasteboard bounds that pull at 90 s itself
                snapshot, content = await asyncio.wait_for(pb.read_pasteboard(self._rsd, allow_full_pull=True), 95.0)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.info("couldn't read the phone clipboard: %s: %s", type(e).__name__, e)
                self._clip_first.set()
                continue
            change = pb._change_id(snapshot)
            if first:  # what the phone holds at start isn't a new copy
                first, self._clip_change = False, change
                if self.clipboard is None and not self.clip_unsent:
                    self.clipboard = clipnote.read(content, change)
                self._clip_first.set()
                continue
            if change == self._clip_change:
                continue
            self._clip_change = change
            if not await self._told_already(change, content):
                self._on_device_clipboard(content)

    async def _told_already(self, change: Any, content: Any) -> bool:
        """What a look at the clipboard found is our own copy, or one the monitor has reported."""
        monitor = self._clipboard_monitor
        if monitor is None:
            return False
        await self._clipboard_set_done(1.0)  # the answer to a copy of ours that this look shows has come by then
        if change is not None and change in self._own_clip_changes():
            return True
        found, held = clipnote.read(content), self.clipboard
        if held is not None and held.from_pc:  # ours, but its answer never came
            image = getattr(content, "image", None)
            if held.same(found) or (held.kind == "files" and image
                                    and hashlib.sha1(image).hexdigest() in self._pushed_images):
                return True
        if change is not None and change == self._clip_change_now():
            return found is not None and found.kind != "other"  # (one with no text or picture it doesn't report)
        monitor._last_change = change  # it needn't report it again
        return False

    async def _type_text(self, text: str, erase: int = 0) -> None:
        """Type text the virtual keyboard can't (it sends US key positions, so no ç, ş, ğ, ı, emoji,
        and AltGr symbols depend on the phone's layout): put it on the phone's clipboard and press
        Cmd+V, over the last ``erase`` characters (the start of the word, pasted again: see TypedWord). The
        clipboard's real text comes back once typing pauses (RESTORE_AFTER).

        Those characters are selected with Shift+Left and pasted over, not deleted with Backspace: where iOS
        completes as you type (Spotlight's "i" -> "i[nstagram] — Open"), the first Backspace only removed the
        completion, so "i" + "ş" came out "i iş" (owner, 2026-12-10; phone-tested both ways, docs/FINDINGS.md
        #25). A forward Delete first didn't remove it either."""
        if self._clip_restore_task is not None and not self._clip_restore_task.done():
            self._clip_restore_task.cancel()  # still typing: restore after the last paste
        try:
            if not self._clip_typed:  # (still typing: the note is of what was there before)
                held = self._phone_holds()
                self.clipboard, self._clip_typed = held, True
            self._typed_texts.add(text)
            if len(self._typed_texts) > 500:
                self._typed_texts = {text}
            await self._set_phone_clipboard(text)
            await self._ensure_keyboard()
            assert self._uhs is not None and self._kb_service_id is not None
            held = set(self.client.pressed_keys)  # e.g. Shift for Ç: Cmd+Shift+V would be another command
            if erase:  # explicit reports: whatever the user holds, this is Shift+Left n times
                shift = {hs.KEY_LEFT_SHIFT}
                for keys in [shift] + [shift | {hs.KEY_LEFT}, shift] * erase + [set()]:
                    await self._uhs.send_keyboard(self._kb_service_id, keys)
                    await asyncio.sleep(BACKSPACE_GAP)
            for keys in ({hs.KEY_LEFT_GUI}, {hs.KEY_LEFT_GUI, hs.KEY_V}, {hs.KEY_LEFT_GUI}):
                await self._uhs.send_keyboard(self._kb_service_id, keys)
                await asyncio.sleep(0.03)
            await self._uhs.send_keyboard(self._kb_service_id, held)
            # (never how many: a passcode's length is nobody's business either; owner 2026-12-23)
            logger.info("typed text through the phone clipboard%s", " (the word again)" if erase else "")
        finally:
            self._clip_restore_task = self._spawn(self._restore_phone_clipboard())

    async def _type_keys(self, text: str) -> None:
        """Type ``text`` key by key on the virtual keyboard (only what keyable_text allows). For a copy
        Windows marks private (a password): it never goes through the phone's clipboard, which other
        apps can read and Universal Clipboard shares with the user's other devices."""
        for ch in text:
            keysym = KEY_FOR_CHAR.get(ch, ord(ch))
            await self._handle_key(self.client, True, keysym)
            await asyncio.sleep(PRIVATE_KEY_GAP)
            await self._handle_key(self.client, False, keysym)
            await asyncio.sleep(PRIVATE_KEY_GAP)
        logger.info("typed a private Windows copy as keys")

    async def _set_phone_clipboard(self, text: str) -> None:
        """Put text on the phone's clipboard and wait until it's there (the monitor doesn't report
        its own changes as copies on the phone)."""
        monitor = self._clipboard_monitor
        if monitor is not None:
            await monitor.set_text(text)  # the monitor recognises its own changes
            await self._clipboard_set_done()
        else:
            from pymobiledevice3.remote.core_device import pasteboard_service as pb

            async with pb.PasteboardService(self._rsd) as service:
                await asyncio.wait_for(service.set_text(text), 3.0)

    async def _clipboard_set_done(self, timeout: float = 3.0) -> None:
        """Wait for the monitor's pending SETs: their SET_REPLY means the phone's clipboard holds it."""
        pending = list(self._clipboard_monitor._set_tasks) if self._clipboard_monitor is not None else []
        if pending:
            await asyncio.wait(pending, timeout=timeout)

    async def _restore_phone_clipboard(self) -> None:
        await asyncio.sleep(RESTORE_AFTER)
        if self._clip_known is not None:  # unknown (e.g. a picture): the typed text stays
            held = self.clipboard
            self._put_back = (self._clip_known, time.monotonic())
            with contextlib.suppress(Exception):
                before = self._clip_change_now()
                await self._set_phone_clipboard(self._clip_known)
                if self.clipboard is held and held is not None:  # (nothing newer meanwhile)
                    held.before, self._clip_typed = before, False

    def _on_device_clipboard(self, content: Any) -> None:
        """Called by the pasteboard monitor when something is copied on the phone."""
        text = getattr(content, "text", None)
        if text in self._typed_texts:
            return  # put there to type it (possibly read back stale), not a copy on the phone
        back, back_t = self._put_back
        if text is not None and text == back and time.monotonic() - back_t < PUT_BACK_ECHO:
            # what we put back after typing, read back as a change: not a copy on the phone, and not for
            # Windows' clipboard (owner 2026-12-11: it replaced what was copied there; after a dropped file,
            # the file's text would have gone to Windows)
            self._put_back = (None, 0.0)
            logger.info("phone clipboard: our own put-back read back (not a copy)")
            return
        image = getattr(content, "image", None)
        if image and not text:
            logger.info("phone clipboard changed (picture, %d KB, %s)", len(image) // 1024, getattr(content, "image_uti", "?"))
            self.clipboard, self._clip_typed = clipnote.read(content, self._clip_change_now()), False
            self._clip_seq += 1
            self.phone_image = (self._clip_seq, image, bool(getattr(content, "concealed", False)))
            return
        concealed = bool(getattr(content, "concealed", False))  # a password manager's copy on the phone
        types = None if text else getattr(content, "types", None)  # which kinds, never the content
        logger.info("phone clipboard changed (%s%s%s)", f"{len(text)} chars of text" if text else "no text",
                    ", marked private" if concealed else "", f"; types: {', '.join(types)}" if types else "")
        self.clipboard, self._clip_typed = clipnote.read(content, self._clip_change_now()), False
        if text:
            self._clip_seq += 1
            self.phone_clip = (self._clip_seq, text, concealed)

    def request_restart(self, why: str, delay: float = 0.0) -> None:
        """Restart the video stream from any thread (e.g. shortly after waking the phone)."""
        loop = self._loop
        if loop is None:
            return

        def fire() -> None:
            self._spawn(self._restart_stream(why))

        loop.call_soon_threadsafe(lambda: loop.call_later(delay, fire))

    async def _ensure_hid(self) -> None:
        await super()._ensure_hid()
        no_delay(self._uhs)

    async def _ensure_indigo(self) -> None:
        await super()._ensure_indigo()
        no_delay(self._indigo)

    async def _release_keyboard(self, why: str) -> None:
        """Detach the virtual keyboard so the iPhone shows its own on-screen keyboard again.

        pymobiledevice3 has no call to remove a registered keyboard; closing the connection it was
        registered on removes it (tested on the phone 2026-12-09: the iPhone's keyboard came back on
        the next tap in a text field). Touch reports share that connection, so a new one is opened
        straight away (``_warm_hid``), and nothing happens while a finger is down: closing would cut
        the drag (the idle check tries again a second later). Keys still held are let go with it."""
        if self._kb_service_id is None:
            return
        if self.pump is not None and self.pump.fingers:
            return
        c = self.client
        c.pressed_keys.clear()
        c.active_typing.clear()
        c.mod_ctrl = c.mod_shift = c.mod_alt = c.mod_cmd = False
        self._typed_word.forget()
        async with self._hid_lock:
            uhs, self._uhs = self._uhs, None
            self._kb_service_id = self._touch_service_id = None
        if uhs is not None:
            await settle(uhs.close(), 2.0)
        logger.info("PC keyboard detached from the phone (%s): the iPhone's own keyboard can show again", why)
        self._warm_hid()

    async def _keyboard_idle_loop(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            if self._kb_service_id is not None and time.perf_counter() - self._kb_used_t > KEYBOARD_IDLE:
                self._push_input(("release_keyboard", f"no typing on the PC for {KEYBOARD_IDLE:.0f} s"))

    def _warm_hid(self) -> None:
        """Connect the touch surface now: done on the first touch instead, it takes ~200 ms, and a
        click's release then follows its press almost at once (iOS ignores such short taps)."""

        async def warm() -> None:
            with contextlib.suppress(Exception):
                await self._ensure_hid()

        self._warm_task = self._spawn(warm())  # (each call replaces the attribute)

    # -- connection health -------------------------------------------------------
    def note_link_error(self, where: str, e: BaseException) -> None:
        """A request failed in a way that may mean the connection is gone: check it soon. One line
        per error (at most every 2 s), not a traceback per touch."""
        now = time.perf_counter()
        self._suspect_t = now
        if now - self._link_errors_logged >= 2.0:
            self._link_errors_logged = now
            logger.warning("connection problem (%s): %s", where, describe(e))

    async def _probe(self) -> Optional[str]:
        """Ask the phone something small over a new connection; None if it answered, else why not."""

        async def ask() -> None:
            async with vs.DeviceInfoService(self._rsd) as info:
                await info.get_display_info()

        try:
            await asyncio.wait_for(ask(), PROBE_TIMEOUT)
            return None
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            return f"no answer within {PROBE_TIMEOUT:.0f} s"
        except Exception as e:
            return describe(e)

    def _lose(self, reason: str) -> None:
        if self.lost is None:
            self.lost = reason
            logger.warning("connection to the phone lost: %s", reason)
            self.status = "Connection lost"
            if self.stop_event is not None:
                self.stop_event.set()

    @property
    def status(self) -> str:
        """What the window says instead of the picture ("": nothing)."""
        return self.__dict__.get("_status", "")

    @status.setter
    def status(self, text: str) -> None:
        if text != self.status:
            self.status_since = time.perf_counter()
        self.__dict__["_status"] = text

    async def _health_loop(self) -> None:
        """Notice a dead tunnel or connection, which otherwise looks like a long stream pause (the
        watchdog then retries forever on the same dead tunnel, as on 2026-12-01: WinError 121 on every
        connect). Signs: the tunnel itself says so (``link_check``: helper process exited, in-process
        tunnel torn down), connection errors from touches / buttons / stream restarts, or no video.
        Then the phone is asked for its display info; PROBE_FAILS unanswered requests in a row mean
        the connection is lost and run() returns so the backend can rebuild everything."""
        fails = 0
        last_probe, last_check = 0.0, time.perf_counter()
        while self.lost is None:
            await asyncio.sleep(0.5)
            now = time.perf_counter()
            if self.link_check is not None and now - last_check >= LINK_CHECK_INTERVAL:
                last_check = now
                try:
                    reason = await asyncio.to_thread(self.link_check)
                except Exception as e:
                    reason = None
                    logger.debug("link check failed: %s", describe(e))
                if reason:
                    self._lose(reason)
                    return
            asleep = self.backlight is not None and not self.backlight.startswith("active")
            suspect = self._suspect_t > last_probe
            quiet = now - self.last_feed_t > STALL_SECONDS
            if fails:
                due = last_probe + PROBE_SUSPECT
            elif suspect:  # let a burst of errors settle a moment; no more than one probe per PROBE_SUSPECT
                due = max(self._suspect_t + 0.5, last_probe + PROBE_SUSPECT)
            elif quiet:  # once as soon as the video stalls, then now and then
                first = self.last_feed_t + STALL_SECONDS
                due = first if last_probe < first else last_probe + PROBE_QUIET * (2 if asleep else 1)
            else:
                continue
            if now < due:
                continue
            last_probe = time.perf_counter()
            why = await self._probe()
            if why is None:
                if fails:
                    logger.info("the phone answers again")
                fails = 0
                continue
            fails += 1
            needed = PROBE_FAILS + (1 if asleep else 0)
            logger.warning("the phone didn't answer (%d/%d): %s", fails, needed, why)
            if fails >= needed or "dial plane is closed" in why:
                self._lose(f"the phone stopped answering ({why})")
                return

    async def _camera_loop(self) -> None:
        """Pause the mirror while the phone's camera is on, resume when it's off (docs/FINDINGS.md #22).

        Measured 2026-12-09 (iPhone 17, iOS 27.2): any media stream makes the Camera app show black;
        with all streams stopped its picture comes back within ~10 s. The camera driver's IORegistry entry
        (diagnostics relay, ~0.1-0.3 s a read) says BackCameraStreaming / FrontCameraStreaming ... = True
        while a camera is on, with or without our streams, and False once the camera app closes."""
        from pymobiledevice3.services.diagnostics import DiagnosticsService

        driver: Optional[str] = None
        off = 0
        blind_since = 0.0  # paused and the last reads failed since then
        while self.lost is None:
            try:
                async with DiagnosticsService(self._rsd) as diag:
                    if driver is None:
                        driver = find_camera_driver(await asyncio.wait_for(diag.ioregistry(plane="IOService"), 20.0))
                        if driver is None:
                            logger.info("camera driver not found: no pause while the phone's camera is on")
                            return
                    while self.lost is None:
                        on = camera_streaming(await asyncio.wait_for(diag.ioregistry(ioclass=driver), 10.0))
                        blind_since = 0.0
                        if on:
                            off = 0
                            if not self.camera_paused:
                                await self._pause_for_camera()
                        elif on is False and self.camera_paused:
                            off += 1
                            if off >= CAMERA_OFF_POLLS:
                                off = 0
                                await self._resume_after_camera("the phone's camera is off")
                        await asyncio.sleep(CAMERA_POLL)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.debug("camera check failed: %s", describe(e))
                if self.camera_paused:
                    now = time.perf_counter()
                    blind_since = blind_since or now
                    if now - blind_since >= CAMERA_BLIND:
                        blind_since = 0.0
                        await self._resume_after_camera(f"the camera couldn't be checked for {CAMERA_BLIND:.0f} s")
                await asyncio.sleep(3.0)

    @property
    def streams_paused(self) -> bool:
        """No video or sound from the phone on purpose: its camera is on, PhonyScreen is hidden in the
        tray, or nothing used it for a while. The connection stays (tunnel, buttons, clipboard, battery)."""
        return self.camera_paused or self.tray_paused or self.idle_paused

    async def _pause_for_camera(self) -> None:
        logger.info("the phone's camera is on: mirror paused (any stream from the phone blanks its camera)")
        self.camera_paused = True
        self.status = ""
        await self._apply_pause("the phone's camera is on")

    async def _resume_after_camera(self, why: str) -> None:
        if not self.camera_paused:
            return
        self.camera_paused = False
        await self._apply_pause(why)

    def request_lock(self, why: str) -> None:
        """Lock the iPhone (thread-safe; v0.6 R12): Windows locked, or PhonyScreen hid in the tray."""
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(lambda: self._spawn(self.lock_phone(why)))

    async def lock_phone(self, why: str) -> bool:
        """Press Lock, only while the phone reports its screen on: Lock is a toggle, and on a sleeping
        phone it would wake it (the always-on lock screen, "inactiveOn", counts as asleep). A phone that
        reports no screen state isn't pressed either. True if pressed."""
        light = self.backlight or ""
        if not light.startswith("active"):
            logger.info("not locking the iPhone (%s): its screen is %s", why, light or "unknown")
            return False
        try:
            await asyncio.wait_for(self._press_button(*vs._BTN_LOCK), 3.0)
        except (Exception, asyncio.TimeoutError) as e:
            logger.warning("locking the iPhone (%s) failed: %s", why, describe(e))
            return False
        logger.info("locked the iPhone (%s)", why)
        return True

    def set_tray_paused(self, on: bool) -> None:
        """Hidden in the tray / shown again (thread-safe): stop the streams, keep the connection."""
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(lambda: self._spawn(self._set_tray_paused(on)))

    def _spawn(self, coro: Any) -> "asyncio.Task[Any]":
        """A task started from another thread's callback: kept referenced until it ends. asyncio holds tasks only
        weakly, and an unreferenced one can be collected mid-way: a resume from the tray died that way while it
        started the video ("Task was destroyed but it is pending!"), and the watchdog's restart 6 s later
        showed up as a restart in Settings > About (owner 2026-12-10)."""
        tasks = self.__dict__.setdefault("_spawned", set())
        task = asyncio.ensure_future(coro)
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return task

    async def _set_tray_paused(self, on: bool) -> None:
        if on == self.tray_paused:
            return
        self.tray_paused = on
        await self._apply_pause("hidden in the tray" if on else "shown again")

    def set_idle_paused(self, on: bool) -> None:
        """Nothing used PhonyScreen for a while / a click (thread-safe; v0.7 R14): like the tray's pause."""
        loop = self._loop
        if loop is not None:
            loop.call_soon_threadsafe(lambda: self._spawn(self._set_idle_paused(on)))

    async def _set_idle_paused(self, on: bool) -> None:
        if on == self.idle_paused:
            return
        self.idle_paused = on
        await self._apply_pause("not used for a while" if on else "used again")

    def _pause_lock(self) -> asyncio.Lock:
        """One stop / start of the streams at a time: the pauses' and the connection's own first start."""
        lock: asyncio.Lock = self.__dict__.setdefault("_pause_lock_obj", asyncio.Lock())
        return lock

    async def _first_streams(self) -> None:
        """The connection's own start of the video and the sound, under the pauses' lock, and not while a pause
        already holds. Owner's log 2026-12-14: reconnected while hidden in the tray with "Pause", the tray's pause
        came first (nothing to stop yet, ``_streams_stopped`` set), then this started both streams anyway; they
        ran hidden for good (the PC played the phone's sound), and the camera's pause, finding them "stopped",
        stopped nothing: the Camera app stayed black. Now they wait for the resume, which starts them."""
        async with self._pause_lock():
            self._streams_begun = True
            if self.streams_paused:
                self._streams_stopped = True
                logger.info("streams not started: %s", "the phone's camera is on" if self.camera_paused
                            else "hidden in the tray" if self.tray_paused else "not used for a while")
                self.status = ""  # connected, only paused: nothing is starting (#350)
                return
            await self._start_video()  # (a failure here ends this connection's start, as before)
            self._streams_stopped = False
            if self.sound_wanted:
                try:
                    await self._start_lean_audio()
                except Exception as e:  # sound is a nice-to-have; never block mirroring on it
                    logger.warning("phone audio unavailable: %s", describe(e))

    async def _apply_pause(self, why: str) -> None:
        """Stop or start the streams to match ``streams_paused``. One at a time: a quick hide and show,
        or the camera closing while hidden, must not start and stop them at once."""
        async with self._pause_lock():
            want = self.streams_paused
            if want == self._streams_stopped:
                return
            self._streams_stopped = want
            if want:
                logger.info("mirror paused: %s", why)
                # Tell the phone first: closing our end only makes it give up on the session after ~10 s, and
                # until then it keeps the camera blocked (owner 2026-12-10: Camera black for ~10 s). Stops our
                # sound session too, which is stopping here anyway.
                t0 = time.perf_counter()
                await settle(self._release_phone_streams(), 6.0)
                logger.info("the phone's media sessions stopped (%.1f s)", time.perf_counter() - t0)
                await settle(self._stop_lean_audio(), 3.0)
                await settle(self._stop_video(), 5.0)
                self._push_input(("phone_mute_sync",))  # no sound here now: the phone gets its speaker back
            else:
                logger.info("mirror resumed: %s", why)
                if getattr(self, "slot", None) is None:  # (connected while paused: no picture of this connection yet)
                    self.status = "Starting video..."
                await self._start_streams()

    async def _release_phone_streams(self) -> None:
        await vs.DisplayService.stop_all_streams(self._rsd)

    async def _start_streams(self) -> None:
        now = time.perf_counter()
        self.restart_t = self.last_feed_t = self.feed_since = self.last_frame_t = now  # the watchdog waits as after a restart
        try:
            await self._start_video()
            self._warm_hid()
        except Exception as e:
            logger.warning("couldn't start the video again (%s); the watchdog retries", describe(e))
        if self.sound_wanted:
            try:
                await self._start_lean_audio()
            except Exception as e:
                logger.warning("phone audio unavailable: %s", describe(e))
        self._push_input(("phone_mute_sync",))

    async def _read_passcode_set(self) -> None:
        """Whether the phone has a passcode (lockdown's PasswordProtected, through the tunnel), read once: with none,
        waking it shows no passcode card or number pad (owner 2026-12-14). Unknown on any failure: they show."""
        from phonyscreen.config import load_config

        udid = getattr(self._rsd, "udid", None)
        yes, no_run = passcode_seen(await asyncio.to_thread(load_config), udid)
        self.has_passcode = passcode_from(None, yes, no_run)[0]  # meanwhile: what it said before
        t0 = time.perf_counter()
        value: Optional[bool] = None
        for wait in (0.0, *PASSCODE_REREAD):
            await asyncio.sleep(max(0.0, t0 + wait - time.perf_counter()))
            if self.lost is not None:
                return
            got = await self._read_password_protected()
            if got is None:  # a reading failed: this connection says nothing (unknown changes nothing)
                value = None
                break
            value = got
            if got:  # any "yes" wins
                break
            logger.info("passcode set: no (%.0f s after the start)%s", time.perf_counter() - t0,
                        "" if wait == PASSCODE_REREAD[-1] else ": reading again")
        has, yes2, no_run2 = passcode_from(value, yes, no_run)
        self.has_passcode = has
        if value is not None:
            logger.info("passcode set: %s -> %s", "yes" if value else f"no ({no_run2} in a row)",
                        {True: "yes", False: "no", None: "unknown: the card shows"}[has])
        if (yes2, no_run2) != (yes, no_run):
            await asyncio.to_thread(save_passcode_seen, udid, yes2, no_run2)

    async def _read_password_protected(self) -> Optional[bool]:
        try:
            v = await asyncio.wait_for(self._rsd.get_value(key="PasswordProtected"), 10.0)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.info("passcode set: unknown (%s)", describe(e) or type(e).__name__)
            return None
        return v if isinstance(v, bool) else None

    async def _battery_loop(self) -> None:
        """The phone's battery for Settings > About: the diagnostics relay's IOPMPowerSource entry (~0.2 s),
        every BATTERY_EVERY s. Never essential: failures only leave it out."""
        from pymobiledevice3.services.diagnostics import DiagnosticsService

        while self.lost is None:
            try:
                async with DiagnosticsService(self._rsd) as diag:
                    info = await asyncio.wait_for(diag.ioregistry(ioclass="IOPMPowerSource"), 10.0) or {}
                level = parse_battery(info)
                if level is not None and level != self.battery:
                    logger.info("iPhone battery: %d%%%s", level[0], " (charging)" if level[1] else "")
                self.battery = level
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.debug("battery unavailable: %s", describe(e))
            await asyncio.sleep(BATTERY_EVERY)

    async def _start_video(self) -> None:
        """Stale media sessions on the phone (left by a connection that died) can make it refuse a new
        stream; "camera or microphone in use" is what it then says. On a connection's first start, stop
        every session and try once more. Not on later restarts: that would also stop our own audio (the
        phone refuses briefly while its screen goes off, too; the watchdog tries again)."""
        if self.clear_stale:
            self.clear_stale = False
            await self._clear_stale_streams()
        first, self._video_started = not getattr(self, "_video_started", False), True
        try:
            await super()._start_video()
        except CoreDeviceError as e:
            if not first:
                raise
            logger.warning("the phone refused the video stream (%s); stopping its old sessions and retrying", describe(e))
            await self._clear_stale_streams()
            await super()._start_video()

    async def _clear_stale_streams(self) -> None:
        try:
            await asyncio.wait_for(vs.DisplayService.stop_all_streams(self._rsd), timeout=6.0)
            logger.info("stopped the phone's old media sessions")
        except Exception as e:
            logger.info("couldn't stop the phone's old media sessions: %s", describe(e))

    # -- stream watchdog -----------------------------------------------------
    async def _restart_stream(self, why: str) -> None:
        if self.streams_paused:
            return  # a stream would take the phone's camera away again / paused in the tray
        logger.info("restarting stream: %s", why)
        self.restart_t = time.perf_counter()
        try:
            await self._switch_video()
            self.stats.restarts += 1
            self._warm_hid()
        except Exception as e:
            logger.warning("stream restart failed: %s", describe(e))
            if is_link_error(e):
                self.note_link_error("stream restart", e)
        self.dirty_since = 0.0

    async def _udp_recv_and_pipe(self, transport: Any) -> None:
        """The base class's video receive loop, noting the phone's RTCP reports (it drops them). The phone sends
        one about every second, also while it sends no picture because nothing on its screen changes
        (measured 2026-12-12): they tell a still screen from a dead stream (still_screen)."""
        recv = transport.recv

        async def recv_noting_reports() -> bytes:
            data = await recv()
            if len(data) >= 8 and 200 <= data[1] <= 204:  # RTCP SR / RR / SDES / BYE / APP
                self.phone_rtcp_t = time.perf_counter()
            elif len(data) >= 12:  # a piece of a picture: the base class feeds the decoder on its last one
                self.frame_ts = int.from_bytes(data[4:8], "big")
            return data

        transport.recv = recv_noting_reports
        await super()._udp_recv_and_pipe(transport)

    def still_screen(self, now: float) -> bool:
        """No video, but only because nothing on the phone's screen changes: its screen is on and its stream
        still reports (RTCP), and no input since the video stopped has gone unanswered for STALL_SECONDS.
        The watchdog used to restart such a stream every 15-45 s, each restart posting iOS's "viewed
        remotely" banner (217 of 251 "no video" restarts in the owner's log, 2026-11-23 .. 2026-12-12).
        An asleep phone, or one that doesn't say, keeps the old rule."""
        if self.backlight is None or not self.backlight.startswith("active"):
            return False
        if now - self.phone_rtcp_t > RTCP_ALIVE:
            return False
        unanswered = self.last_input_t > self.last_feed_t and now - self.last_input_t >= STALL_SECONDS
        return not unanswered

    async def _watchdog(self) -> None:
        backoff = RESTART_BACKOFF
        while True:
            await asyncio.sleep(0.1)
            if self.streams_paused:
                continue
            now = time.perf_counter()
            # 1) Broken references and the phone ignored our keyframe request.
            if self.dirty_since and now - self.dirty_since > KEYFRAME_WAIT:
                await self._restart_stream(f"no keyframe {now - self.dirty_since:.1f}s after a decode problem")
                continue
            # 2) No video at all (phone asleep, stream died). Each restart makes iOS post a
            #    "viewed remotely" notification, so back off while nothing comes through;
            #    clicking "wake" restarts right away (request_restart). Every restart
            #    opens with a keyframe burst even from an asleep phone, so the back-off
            #    resets only once frames still arrive STEADY_SECONDS after the restart.
            idle = now - self.last_feed_t
            # 3) Data keeps coming but no picture comes out (e.g. packets lost while a big
            #    clipboard picture crossed the tunnel, and decoding never resynced). Check 1
            #    misses it once a keyframe *arrives*, check 2 because data arrives.
            #    Counted from when data resumed: after a normal pause the first new picture
            #    takes a moment, and the picture before the pause is old by then.
            frozen = now - max(self.last_frame_t, self.feed_since)
            if idle < 1.0 and frozen > FROZEN_SECONDS and now - self.restart_t >= max(FROZEN_SECONDS, backoff):
                await self._restart_stream(f"video data but no picture for {frozen:.1f}s")
                backoff = min(backoff * 2, 30.0)
                continue
            if idle < STALL_SECONDS:
                self.status = ""
                if self.last_frame_t - self.restart_t >= STEADY_SECONDS:  # pictures, not just data
                    backoff = RESTART_BACKOFF
                continue
            if self.still_screen(now):  # nothing to show, nothing broken: a restart would only post a banner
                self.status = ""
                continue
            if now - self.restart_t >= backoff:  # counted from any restart, "wake" included
                await self._restart_stream(f"no video for {idle:.1f}s (next try in {min(backoff * 2, 30):.0f}s)")
                backoff = min(backoff * 2, 30.0)

    # -- lifecycle ---------------------------------------------------------------
    async def run(self) -> None:
        vs.require_video_stream_support(self._rsd)
        await vs.require_service(self._rsd, vs.DisplayService.SERVICE_NAME)
        self._loop = asyncio.get_running_loop()
        self.input_evt = asyncio.Event()
        self.stop_event = asyncio.Event()
        tasks: list[asyncio.Task[Any]] = []
        try:
            try:
                async with vs.DeviceInfoService(self._rsd) as info:
                    display = vs.select_display(await asyncio.wait_for(info.get_display_info(), 10.0), None)
                self._apply_display(display)
            except Exception as e:
                logger.warning("couldn't query displays (%s); using display %d", describe(e), self._display_id)
            await self._first_streams()
            self._clients.add(self.client)
            self._warm_hid()
            self._clip_pull_evt = asyncio.Event()
            self._muted_from_before()
            with contextlib.suppress(Exception):
                await self._sync_phone_mute()
            if self._clipboard_monitor is not None:
                try:
                    await self._clipboard_monitor.start()
                except Exception as e:  # clipboard sync is a nice-to-have; never block mirroring on it
                    logger.warning("clipboard sync unavailable: %s", describe(e))
                    self._clipboard_monitor = None
            # Note: the base class's _decoder_refresh_loop is deliberately NOT started --
            # its periodic "refresh" pauses decoding and waits for a keyframe the phone
            # rarely sends (that was the 7-second freeze).
            self.pump = tc.TouchPump(self._send_touch_safe, self._to_unit, on_sent=self._lab_touch_sent)
            tasks = [
                asyncio.create_task(self._display_monitor_loop()),
                asyncio.create_task(self._input_worker()),
                asyncio.create_task(self._watchdog()),
                asyncio.create_task(self.pump.run()),
                asyncio.create_task(self._health_loop()),
                asyncio.create_task(self._battery_loop()),
                asyncio.create_task(self._read_passcode_set()),
                asyncio.create_task(self._phone_mute_loop()),
                asyncio.create_task(self._keyboard_idle_loop()),
                asyncio.create_task(self._clip_pull_loop()),  # not with the audio tasks: those stop with the sound
                asyncio.create_task(self._camera_loop()),
            ]
            await self.stop_event.wait()
        except Exception as e:
            if self.lost is None:  # e.g. the video stream wouldn't start: let the backend try again
                self.lost = f"couldn't start: {describe(e)}"
            raise
        finally:
            for t in tasks:
                t.cancel()
            for t in tasks:
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await t
            await self._teardown()

    async def _teardown(self) -> None:
        """Release everything. After a lost connection nothing is asked of the phone (each request
        would only wait for its timeout): the phone stays muted (the next connection knows,
        ``_phone_muted`` is carried over) and its media sessions are stopped by the next connection."""
        lost = self.lost is not None
        if self._phone_muted and not lost:  # give the phone its sound back, first thing
            self.mute_phone_wanted = False
            for attempt in (1, 2):
                try:
                    await self._sync_phone_mute(force=True)
                    break
                except (Exception, asyncio.CancelledError) as e:
                    logger.warning("unmuting the iPhone speaker failed (try %d): %s", attempt,
                                   describe(e) or type(e).__name__)
            if self._phone_muted:
                logger.warning("the iPhone speaker stays muted: the next PhonyScreen launch unmutes it")
        await self._close_mute_hid()
        if self.lock_on_stop and not lost:  # "Lock the iPhone when PhonyScreen quits" (v0.6 R12)
            await settle(self.lock_phone("PhonyScreen quit"), 4.0)
        if self._clipboard_monitor is not None:
            await settle(self._clipboard_monitor.stop(), 1.0 if lost else 3.0)
        await settle(self._stop_lean_audio(), 3.0)
        await settle(self._stop_hid(), 2.0)

        async def stop_video() -> None:
            async with self._video_lock:
                await asyncio.wait_for(self._stop_video(), 3.0)

        await settle(stop_video(), 4.0)
        if not lost:
            await settle(vs.DisplayService.stop_all_streams(self._rsd), 6.0)

    def request_stop(self) -> None:
        if self._loop is not None and self.stop_event is not None:
            with contextlib.suppress(RuntimeError):  # the backend's loop is already closed
                self._loop.call_soon_threadsafe(self.stop_event.set)


async def disk_image_mounted(rsd: Any) -> bool:
    """Whether the phone has the developer disk image mounted, asked over the tunnel (a fraction of a second;
    pymobiledevice3's is_image_mounted also covers iOS 27's personalized image with an empty signature)."""
    from pymobiledevice3.services.mobile_image_mounter import MobileImageMounterService, image_type_for_device

    async with MobileImageMounterService(lockdown=rsd) as mounter:
        return bool(await mounter.is_image_mounted(image_type_for_device(rsd)))


DISPLAY_SERVICE = "com.apple.coredevice.displayservice"  # the video; the developer disk image brings it


def listed_services(rsd: Any) -> set[str]:
    """The services the phone listed when the tunnel's RSD connected (empty when unknown)."""
    with contextlib.suppress(Exception):
        return set((getattr(rsd, "peer_info", None) or {}).get("Services") or {})
    return set()


async def ensure_disk_image(rsd: Any, addr: tuple[str, int], link: Any) -> Any:
    """The developer disk image before the video (v0.7 R6, time to picture): asked in-process first; the
    launcher's mount helper (a process of its own, ~2 s even when it only finds the image mounted) runs only
    when it isn't there, or when the phone couldn't be asked. After a mount the RSD is opened again: the services
    the image brings weren't in its list. Returns the RSD to use."""
    if DISPLAY_SERVICE in listed_services(rsd):  # only the mounted image brings it: nothing to ask
        logger.info("developer disk image: mounted (its services are listed)")
        return rsd
    t0 = time.perf_counter()
    try:
        mounted: Optional[bool] = await asyncio.wait_for(disk_image_mounted(rsd), 10.0)
    except Exception as e:  # noqa: BLE001 - the old way below
        logger.info("developer disk image: couldn't ask the phone (%s)", describe(e) or type(e).__name__)
        mounted = None
    if mounted:
        logger.info("developer disk image: mounted (asked in %.2f s)", time.perf_counter() - t0)
        return rsd
    logger.info("developer disk image: %s", "not mounted" if mounted is False else "unknown")
    try:
        if not await asyncio.to_thread(link.mount, addr, mounted is False):
            return rsd  # (not mounted again: the last connection had video)
    except diskimage.ImageNotAddedError as e:  # no internet: only a problem if the image really isn't there
        try:
            there = await asyncio.wait_for(disk_image_mounted(rsd), 10.0)
        except Exception:  # noqa: BLE001 - then what the helper said counts
            there = False
        if not there:
            raise
        logger.info("developer disk image: mounted after all (%s)", e)
    with contextlib.suppress(Exception):
        await rsd.close()
    fresh = RemoteServiceDiscoveryService(addr)
    await tunnelblock.connect(fresh, 30.0)
    return fresh


def userspace_wifi_tunnel(ip: str) -> Any:
    """The in-process tunnel over Wi-Fi (developer runs without admin rights): CoreDeviceProxy over a
    lockdown connection to the phone's IP with the existing pairing, like `lockdown start-tunnel
    --mobdev2-host IP` but with no network adapter."""
    from pymobiledevice3.lockdown import create_using_mobdev2
    from pymobiledevice3.remote import tunnel_service
    from pymobiledevice3.remote.userspace_tunnel import TunnelProvider, UserspaceRsdTunnel

    async def provider() -> Any:
        lockdown = await create_using_mobdev2(ip)
        try:
            service = await tunnel_service.CoreDeviceTunnelProxy.create(lockdown)
        except BaseException:
            await lockdown.close()
            raise
        DEV["provider"] = (service, lockdown)  # the test driver cuts it to fake a Wi-Fi drop
        return TunnelProvider(service, lockdown)

    return UserspaceRsdTunnel(provider_factory=provider)


def connected_phone(rsd: Any) -> str:
    """``models.phone_line`` for a connected RSD: its handshake's ProductType, OSVersion and BuildVersion (read
    from what's there; a part that can't be read is said so)."""
    def part(name: str) -> Optional[str]:
        try:
            value = getattr(rsd, name, None)
        except Exception:  # noqa: BLE001 - e.g. no BuildVersion in the handshake (KeyError), not connected
            return None
        return str(value) if value else None

    return models.phone_line(part("product_type"), part("product_version"), part("product_build_version"))


def reconnect_stuck(box: dict[str, Any], now: float) -> bool:
    """While reconnecting: ``RECONNECT_STUCK_AFTER`` since the connection dropped and still no connection, so the
    window shows why (``stuck_problem``) and the "Couldn't connect" buttons over the blurred picture (#240), also
    while the first try still runs (a Wi-Fi search lasts a minute). ``now`` is ``time.perf_counter()``. Tries go on
    behind it; a connection back ends it (``run_backend`` drops "reconnecting" and "error"). At once when
    PhonyScreen's own files are damaged (v0.8.1) or the pairing couldn't be saved (0.9.1): no try follows by itself."""
    if "reconnecting" in box and "error" in box and (why := connectproblem.explain(box["error"])) and (why.download or why.hold):
        return True
    since = box.get("reconnect_since")
    return "reconnecting" in box and since is not None and now - since >= RECONNECT_STUCK_AFTER


def stuck_problem(box: dict[str, Any]) -> connectproblem.Problem:
    """Why, on "Couldn't reconnect": the latest failed try's reason, or before any try has failed (a Wi-Fi
    search still runs) what that search says when it doesn't find the iPhone (``connectproblem.NO_WIFI``)."""
    return connectproblem.explain(box["error"]) if "error" in box else connectproblem.NO_WIFI


def run_backend(
    box: dict[str, Any],
    target_height: int,
    ready: threading.Event,
    rsd_addr: Optional[tuple[str, int]],
    prepare: Any = None,
) -> None:
    """Connect, mirror, and when the connection is lost, connect again (until the window closes).

    ``prepare`` (from the launcher) sets up the tunnel: either a callable ``prepare(set_status)``
    returning an ``(host, port)`` address or None (tunneld), or an object with ``open(set_status)``
    (the same), ``close()`` (stop the tunnel helpers) and ``check()`` (why the tunnel is dead, or
    None). The window reads ``box``: "mirror" (None while reconnecting), "status", "error" (the
    last connect failure), "reconnecting" (why the connection was lost), "reconnect_since" (when it was lost:
    ``reconnect_stuck``), "retry_at" (the next try), and sets "retry_now" (Try again: the next try now, or during
    a Wi-Fi search its next scan) and "quit"."""

    def set_status(text: str) -> None:
        box["status"] = text
        with contextlib.suppress(Exception):
            pygame.event.post(pygame.event.Event(NEWFRAME))

    link = prepare if hasattr(prepare, "open") else None

    async def connect() -> tuple[Any, Callable[[], Any], Optional[Callable[[], Optional[str]]]]:
        """A connected RSD, how to close it, and a tunnel liveness check."""
        addr = rsd_addr
        if link is not None:  # launcher work (mount, tunnel) runs here so its progress shows in the window
            addr = await searching() or addr
        elif prepare is not None:
            addr = await asyncio.to_thread(prepare, set_status) or addr
        set_status("Starting video...")
        check = getattr(link, "check", None)
        if box.get("userspace_wifi") and box.get("cable_only"):  # (the developer option too)
            raise RuntimeError("only the USB cable: no connection over Wi-Fi")
        if addr is None and (box.get("userspace") or box.get("userspace_wifi")):
            # No admin rights needed: pymobiledevice3's in-process tunnel (a Python TCP/IP stack).
            userspace_no_delay()
            if box.get("userspace_wifi"):
                tunnel = userspace_wifi_tunnel(box["userspace_wifi"])
                handle = tunnel
            else:
                from pymobiledevice3.remote.rsd_tunnel import PreferredRsdTunnel

                tunnel = PreferredRsdTunnel()
                handle = None
            rsd = await asyncio.wait_for(tunnel.aopen(), 60.0)
            handle = handle or getattr(tunnel, "_handle", None)
            DEV["tunnel"] = handle  # the test driver breaks it on purpose (recovery tests)

            def userspace_check() -> Optional[str]:
                # The tunnel tears itself down when its transport dies (cable out, usbmuxd closed it,
                # Wi-Fi gone, the phone dropped it); every later connection then fails with "dial plane is closed".
                return "the in-process tunnel closed" if handle is not None and handle.rsd is None else None

            return rsd, tunnel.aclose, userspace_check
        if addr is not None:
            # A tunnel started by hand, e.g. `lockdown start-tunnel --mobdev2-host <phone IP>` (Wi-Fi).
            rsd = RemoteServiceDiscoveryService(addr)
            await tunnelblock.connect(rsd, 30.0)
            if link is not None and hasattr(link, "mount"):
                rsd = await ensure_disk_image(rsd, addr, link)
            return rsd, rsd.close, check
        rsds = await get_tunneld_devices()
        if not rsds:
            raise RuntimeError(
                "tunneld has no device. Is `pymobiledevice3 remote tunneld` running and the iPhone reachable?"
            )
        for extra in rsds[1:]:
            with contextlib.suppress(Exception):
                await extra.close()
        return rsds[0], rsds[0].close, check

    async def searching() -> Any:
        """``link.open`` on a thread. Try again meanwhile (the window's "retry_now", #240) goes to its Wi-Fi
        search (``wake``): the next scan starts at once."""
        job = asyncio.ensure_future(asyncio.to_thread(link.open, set_status))
        wake = getattr(link, "wake", None)
        try:
            while not job.done():
                await asyncio.wait({job}, timeout=0.1)
                if wake is not None and box.pop("retry_now", False):
                    logger.info("Try again during the search")
                    wake()
        except BaseException:
            job.cancel()  # (its thread ends by itself, as with a plain to_thread)
            raise
        return job.result()

    async def release() -> None:
        if link is not None:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(link.close)

    async def pause(seconds: float) -> None:
        end = time.perf_counter() + seconds
        box["retry_at"] = end  # the window counts down; its Try again sets "retry_now"
        try:
            while time.perf_counter() < end and not box.get("quit") and not box.pop("retry_now", False):
                await asyncio.sleep(0.1)
        finally:
            box.pop("retry_at", None)

    # Carried across connections, and across a restart of the event loop below:
    # "muted" = the phone's speaker is muted by us (Mute is a toggle on the phone; None = not known
    # yet, read from config.json), "lost" = why the last connection ended.
    state: dict[str, Any] = {"muted": None, "lost": None}

    async def main() -> None:
        asyncio.get_running_loop().set_exception_handler(logsetup.asyncio_exception_handler)
        failures = 0  # connect attempts in a row that failed
        while not box.get("quit"):
            try:
                rsd, close, check = await connect()
            except (Exception, asyncio.CancelledError) as e:
                if not isinstance(e, Exception) and not stray_cancel(e):
                    raise
                if box.get("quit"):
                    return
                if damaged.is_damage(e) and damaged.confirms(e):  # raised here, not by a helper
                    e = damaged.FilesDamagedError(describe(e))
                failures += 1
                delay = RECONNECT_DELAYS[min(failures, len(RECONNECT_DELAYS)) - 1]
                logger.warning("connect attempt %d failed: %s", failures, describe(e),
                               exc_info=not isinstance(e, (RuntimeError, OSError, asyncio.TimeoutError,
                                                           PyMobileDevice3Exception)))
                box["error"] = e
                set_status(f"Couldn't connect: {connect_problem(e)}")
                await release()
                if connectproblem.explain(e).download:  # our own files: trying again can't help, and the setup
                    logger.error("PhonyScreen's files are damaged: no more tries")  # closes this window itself
                    while not box.get("quit"):
                        await asyncio.sleep(0.1)
                    return
                if connectproblem.explain(e).hold:  # each try can make the iPhone ask again: only on a click (0.9.1)
                    logger.info("no more tries by themselves: Try again or Open setup")
                    while not box.get("quit") and not box.pop("retry_now", False):
                        await asyncio.sleep(0.1)
                    continue
                await pause(delay)
                continue
            failures = 0
            box.pop("error", None)
            logger.info("connected: %s", connected_phone(rsd))
            mirror = LeanMirror(rsd, int(box.get("target_h") or target_height))
            with contextlib.suppress(Exception):
                from phonyscreen.config import load_config

                saved = load_config().get("settings") or {}
                mirror.sound_wanted = bool(saved.get("sound", True))
                mirror.mute_phone_wanted = bool(saved.get("mute_phone", True))
                mirror.picture_buffer = smooth_picture(saved)
                mirror.pc_level = float(saved.get("pc_volume", 1.0))
            if state["muted"] is None:
                with contextlib.suppress(Exception):
                    from phonyscreen.config import load_config

                    state["muted"] = saved_phone_muted(load_config(), getattr(rsd, "udid", None))
            mirror._phone_muted = bool(state["muted"])
            mirror.link_check = check
            mirror.clear_stale = state["lost"] is not None  # the dead connection's media sessions may linger
            if state["lost"] is not None:
                logger.info("reconnected")
            box["mirror"] = mirror
            box.pop("reconnecting", None)
            ready.set()
            try:
                await mirror.run()
            except (Exception, asyncio.CancelledError) as e:
                if not isinstance(e, Exception) and not stray_cancel(e):
                    raise
                logger.warning("mirroring stopped: %s", describe(e), exc_info=not is_link_error(e))
                if mirror.lost is None:
                    mirror.lost = describe(e)
            finally:
                state["muted"] = mirror._phone_muted
                if box.pop("relink", None) and mirror.lost is None and not box.get("quit"):
                    mirror.lost = "only the USB cable from now on"  # (closed properly: the iPhone's speaker is on again)
                if getattr(mirror, "frame_seq", 0) > 0 or getattr(mirror, "_streams_stopped", False):
                    box.pop("reconnect_since", None)  # it showed pictures (or was paused, none was to come): a later drop counts from then
                if getattr(mirror, "frame_seq", 0) > 0:
                    if hasattr(link, "mark_ok"):
                        link.mark_ok()  # it worked: the next connection needn't mount the disk image again
                await settle(close(), 5.0)
            if mirror.lost is None or box.get("quit"):
                return  # the window closed
            state["lost"] = mirror.lost
            if state["muted"]:
                logger.info("the iPhone speaker stays muted until the connection is back (Mute is a toggle)")
            box.setdefault("reconnect_since", time.perf_counter())  # (kept if the last one never showed a picture)
            box["reconnecting"] = state["lost"]
            box["mirror"] = None
            set_status("Reconnecting...")
            await release()  # a new tunnel: the old one may be what died
            await pause(1.0)

    crashes = 0  # the event loop ended with an error; a new one connects again (never leave a dead window)
    try:
        while True:
            try:
                asyncio.run(main())
                return
            except (Exception, asyncio.CancelledError) as e:
                if box.get("quit"):
                    return
                crashes += 1
                logger.exception("backend stopped (%s); connecting again", describe(e))
                state["lost"] = state["lost"] or describe(e)
                box["mirror"] = None  # its event loop is gone
                box.setdefault("reconnect_since", time.perf_counter())
                box["reconnecting"] = state["lost"]
                set_status("Reconnecting...")
                if link is not None:
                    with contextlib.suppress(Exception):
                        link.close()
                end = time.perf_counter() + RECONNECT_DELAYS[min(crashes, len(RECONNECT_DELAYS)) - 1]
                while time.perf_counter() < end and not box.get("quit"):
                    time.sleep(0.1)
    finally:
        ready.set()
        with contextlib.suppress(Exception):
            pygame.event.post(pygame.event.Event(NEWFRAME))
