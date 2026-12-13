"""PhonyScreen viewer: shows and controls an iPhone (iOS 27+) in a Windows window.

Reuses pymobiledevice3's own iOS 27 screen stream (keyframe recovery,
touch / keyboard / button HID) and replaces only the display side:

  * HEVC decoded in software with libavcodec (PyAV), slice-threaded
  * frames scaled to window size INSIDE the decoder (cheap), and only the
    newest frame is converted -- stale frames are skipped, so lag can't pile up
  * drawn straight into a window (no browser, no VNC hop)
  * watchdog restarts the video stream when it stops (e.g. phone locked)

Usually started by the PhonyScreen launcher, which sets up the tunnel first.
Standalone: needs `pymobiledevice3 remote tunneld` running, or --rsd HOST PORT.

Controls (window focused):
  click / drag ........ tap / swipe (up from the bottom edge: Home; up and hold: App Switcher)
  type ................ keyboard input (ç ş ğ, @ # { } ...: pasted through the phone's clipboard)
  right-click ......... touch and hold (Settings > Shortcuts: or Home)
  Ctrl + 1 .. 0, F1 .. F10: shortcuts.py (Home, App Switcher, Spotlight, ...)
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import hashlib
import math
import logging
import os
import queue
import subprocess
import sys
import threading
import time
import unicodedata
from collections import deque
from functools import lru_cache
from pathlib import Path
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

from phonyscreen import appicon, capture, chrome, dropfile, logsetup, minimize, models, phoneclip, sizing, style, winwindow
from phonyscreen import taskbar, updatecard, updater
from phonyscreen import __version__
from phonyscreen import connectproblem, inputdevices, shortcuts
from phonyscreen import panel as setpanel
from phonyscreen import appsearch, dragout, photopanel, photos, qrscan
from phonyscreen import gesturelab as lab
from phonyscreen import touch as tc

logger = logging.getLogger("phonyscreen.viewer")

STALL_SECONDS = 6.0  # no video for this long -> restart the stream (unless the screen is just still: still_screen)
RTCP_ALIVE = 3.0  # the phone's last RTCP report on the video stream within this long -> the stream is alive
RESTART_BACKOFF = 5.0  # min gap between "no video" restart attempts
STEADY_SECONDS = 10.0  # video still arriving this long after a restart -> back-off resets
FROZEN_SECONDS = 3.0  # video data still arriving but no picture this long -> restart the stream
TOUCH_INTERVAL = 0.016  # gap between the samples of the scripted swipe up to the passcode screen
HOME_SWIPE_EDGE = tc.HOME_SWIPE_EDGE
HOME_SWIPE_DISTANCE = tc.HOME_SWIPE_DISTANCE
HOME_SWIPE_PAUSE = tc.HOME_SWIPE_PAUSE
HOME_BUTTON = vs._BTN_HOME
APP_SWITCHER_GAP = 0.15  # Home pressed twice this far apart opens the App Switcher (confirmed on iOS 27.2)
RESTORE_AFTER = 1.5  # after typing ç/ş/ğ through the phone's clipboard, put its old text back this much later
PUT_BACK_ECHO = 10.0  # s: the text put back, read back by the clipboard monitor this soon, isn't a copy on the phone
BACKSPACE_GAP = 0.012  # between the reports that select the start of a word before it is pasted again
# While PhonyScreen's virtual keyboard is attached, iOS hides its own on-screen keyboard (it counts as a
# hardware keyboard). It is attached on the first key typed on the PC and detached again after this long
# without PC typing, or when the window loses focus (tested on the phone 2026-12-09).
KEYBOARD_IDLE = 10.0
OPEN_WAIT = 120.0  # a clicked notification waits this long for the iPhone to be unlocked, then its app opens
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
NEWFRAME = pygame.USEREVENT + 1
TRAY_EVENT = pygame.USEREVENT + 2  # the tray icon or the hotkey: event.action = click / toggle / show / hide / mini / quit
SESSION_EVENT = pygame.USEREVENT + 3  # Windows locked / unlocked (session.py): event.change = "lock" / "unlock"
# A click on the tray icon gives the taskbar the foreground before we hear of it: the window counts as in front if
# it had the focus this long before the click
TRAY_CLICK_FOCUS = 1.5
DEV: dict[str, Any] = {}  # live state for the developer test driver (phonyscreen/devdrive.py)

# pygame key -> X11 keysym for keys without a printable character.
SPECIAL_KEYSYMS = {
    pygame.K_BACKSPACE: 0xFF08, pygame.K_TAB: 0xFF09, pygame.K_RETURN: 0xFF0D,
    pygame.K_KP_ENTER: 0xFF8D, pygame.K_LEFT: 0xFF51, pygame.K_UP: 0xFF52,
    pygame.K_RIGHT: 0xFF53, pygame.K_DOWN: 0xFF54, pygame.K_DELETE: 0xFFFF,
    pygame.K_HOME: 0xFF50, pygame.K_END: 0xFF57, pygame.K_PAGEUP: 0xFF55,
    pygame.K_PAGEDOWN: 0xFF56, pygame.K_ESCAPE: 0xFF1B,  # Esc goes to the phone (it never quits PhonyScreen)
}
MODIFIER_KEYSYMS = {
    pygame.K_LSHIFT: 0xFFE1, pygame.K_RSHIFT: 0xFFE2,
}
CMD_KEYSYM = 0xFFEB  # Super_L -> the iPhone's Command key
KEY_FOR_CHAR = {"\n": 0xFF0D, "\t": 0xFF09}  # a private copy typed as keys: Return, Tab; the rest is ASCII
PRIVATE_KEY_GAP = 0.012  # between the reports of a private copy typed as keys
PRIVATE_TYPE_MAX = 1000  # characters: a private copy longer than this isn't typed


def keyable_text(text: str) -> Optional[str]:
    """A private Windows copy as the virtual keyboard can type it (printable ASCII, Tab, Return; Windows'
    line ends folded), or None when it holds anything else (ç, emoji: those only paste)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > PRIVATE_TYPE_MAX or any(not (0x20 <= ord(c) <= 0x7E or c in KEY_FOR_CHAR) for c in text):
        return None
    return text
SHIFT_KEYSYM = 0xFFE1
# Keys for the phone itself (v0.2). Buttons are Consumer-page usages through the same path as Home.
BTN_PLAY_PAUSE, BTN_NEXT_TRACK, BTN_PREV_TRACK = (0x0C, 0xCD), (0x0C, 0xB5), (0x0C, 0xB6)
VOLUME_BUTTONS = (vs._BTN_VOL_UP, vs._BTN_VOL_DOWN)
SIRI_HOLD = 1.0  # Siri's button starts listening only when held about this long
VOLUME_STEPS = 16  # PhonyScreen's own volume: as many steps as the iPhone's
VOLUME_HUD_SECONDS = 1.6  # the level pill over the picture after a volume key (the last 0.3 s it fades)
# right-click = touch and hold (R10): the finger stays down at least this long, so a quick click opens the menu;
# iOS opens context menus and Home Screen quick actions after ~0.5 s and starts editing the Home Screen ~1 s later
LONG_PRESS = 0.6
_SDLK = 1 << 30  # SDL keycodes of keys without a character: scancode | this (pygame names none of the media keys)
K_MEDIA_NEXT, K_MEDIA_PREV, K_MEDIA_PLAY = _SDLK | 258, _SDLK | 259, _SDLK | 261


def _chord(*keysyms: int) -> list[tuple[Any, ...]]:
    """Keys pressed in order and let go in reverse, as input events."""
    return [("key", True, k) for k in keysyms] + [("key", False, k) for k in reversed(keysyms)]


# What the phone gets for PhonyScreen's shortcut keys (shortcuts.py: Ctrl + 1 .. 0 = F1 .. F10)
SHORTCUT_EVENTS: dict[str, list[tuple[Any, ...]]] = {
    "home": [("button", vs._BTN_HOME)],
    "switcher": [("app_switcher",)],
    "spotlight": _chord(CMD_KEYSYM, 0x20),  # Cmd+Space, as on a hardware keyboard
    "control_center": [("swipe_down", 0.9)],  # down from the top right
    "notification_center": [("swipe_down", 0.2)],  # down from the top left
    "siri": [("button", vs._BTN_SIRI, 0, SIRI_HOLD)],
    "lock": [("button", vs._BTN_LOCK)],
}
# Keys outside that map (F11 / F12 and the media keys)
PHONE_SHORTCUTS: dict[int, tuple[str, list[tuple[Any, ...]]]] = {
    pygame.K_F11: ("volume down", [("button", vs._BTN_VOL_DOWN)]),
    pygame.K_F12: ("volume up", [("button", vs._BTN_VOL_UP)]),
    K_MEDIA_PLAY: ("play / pause", [("button", BTN_PLAY_PAUSE)]),
    K_MEDIA_NEXT: ("next track", [("button", BTN_NEXT_TRACK)]),
    K_MEDIA_PREV: ("previous track", [("button", BTN_PREV_TRACK)]),
}
MODIFIER_KEYS = {pygame.K_LCTRL, pygame.K_RCTRL, pygame.K_LALT, pygame.K_RALT, pygame.K_LSHIFT, pygame.K_RSHIFT, pygame.K_MODE}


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


def setup_command() -> list[str]:
    """This PhonyScreen with ``setup``: its setup window, then the connection (launcher.cmd_setup)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "setup"]
    return [sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "phonyscreen.py"),
            "setup"]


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


class TypedText:
    """Text typed on Windows comes twice: KEYDOWN (``ev.unicode``) and then TEXTINPUT. Unicode input
    (SendInput with KEYEVENTF_UNICODE, which automation tools use; likely also the emoji panel, the
    touch keyboard, IMEs and voice typing) comes only as TEXTINPUT. Keys send their character on
    KEYDOWN, so a TEXTINPUT that only repeats the KEYDOWN just before it is skipped."""

    WINDOW = 0.25  # s: the TEXTINPUT follows its KEYDOWN in the same batch of events

    def __init__(self) -> None:
        self._last = ("", 0.0)

    def key_down(self, char: str, now: float) -> None:
        self._last = (char, now)

    def to_send(self, text: str, now: float) -> str:
        """What of a TEXTINPUT still has to go to the phone ("" = its KEYDOWN sent it)."""
        char, t = self._last
        self._last = ("", 0.0)
        return "" if char and text == char and now - t <= self.WINDOW else text


def one_grapheme_each(text: str) -> bool:
    """Every character is a whole letter on the phone (one Backspace deletes it): no combining
    marks, variation selectors (❤️), joiners, skin tones, flags, keycaps, tags or control characters."""
    for c in text:
        o = ord(c)
        if (o < 0x20 or unicodedata.combining(c) or 0xFE00 <= o <= 0xFE0F or o in (0x200D, 0x20E3)
                or 0x1F3FB <= o <= 0x1F3FF or 0x1F1E6 <= o <= 0x1F1FF or 0xE0000 <= o <= 0xE007F):
            return False
    return True


class TypedWord:
    """What PhonyScreen typed since the last space, so a paste never lands right after a letter.

    Non-ASCII text is pasted (``_type_text``), and iOS's smart insert puts a space in front of a
    paste that follows a letter: k, i, ş, i came out as "ki şi" (2026-12-08). So a paste in the
    middle of a word deletes the part of the word we typed and pastes it again with the new text:
    then a space (or whatever was there before we started typing) comes before the paste.

    Only text we typed is ever deleted, and only while we know the cursor stayed behind it: a
    touch, a button, an arrow or any other key, a Cmd/Ctrl/Alt combo, the window losing focus or
    a pause of ``EXPIRE`` s forgets the word (the next paste is a plain one, as before).
    Known limit: a first letter iOS capitalized on its own (start of a sentence) comes back as typed."""

    EXPIRE = 10.0  # s without typing: the user may have touched the phone itself
    MAX = 40  # characters: longer runs aren't words, paste plainly

    def __init__(self) -> None:
        self.text = ""
        self.t = 0.0

    def forget(self) -> None:
        self.text = ""

    def _fresh(self, now: float) -> None:
        if now - self.t > self.EXPIRE:
            self.text = ""
        self.t = now

    def key(self, keysym: int, now: float) -> None:
        """A key press sent to the phone (the character's keysym, as the window sends it)."""
        self._fresh(now)
        if keysym in (0xFFE1, 0xFFE2):  # Shift doesn't move the cursor
            return
        if 0x21 <= keysym <= 0x7E:
            self.text += chr(keysym)
        elif keysym == 0xFF08:  # Backspace: our last character is gone ("" = nothing of ours left)
            self.text = self.text[:-1]
        else:  # space, Enter, Tab (a boundary), or arrows, Delete, Esc ... (the cursor may have moved)
            self.text = ""

    def paste(self, text: str, now: float) -> tuple[int, str]:
        """How to type ``text``: (characters before the cursor to paste over, what to paste). Remembers the result."""
        self._fresh(now)
        before = self.text
        if before and text and len(before) + len(text) <= self.MAX and one_grapheme_each(before + text):
            erase, out = len(before), before + text
        else:
            erase, out = 0, text
        tail = out.split()[-1] if out.split() else ""
        self.text = "" if not out or out[-1].isspace() else tail
        return erase, out


def text_input_events(text: str) -> list[tuple[Any, ...]]:
    """The phone input for a piece of text, like KEYDOWN sends it: ASCII as US key positions,
    everything else (ç ş ğ ı İ ü ö, emoji ...) pasted through the phone's clipboard."""
    out: list[tuple[Any, ...]] = []
    run = ""
    for c in text:
        if 0x20 <= ord(c) <= 0x7E:
            if run:
                out.append(("type_text", run))
                run = ""
            out += [("key", True, ord(c)), ("key", False, ord(c))]
        elif c.isprintable():
            run += c
    if run:
        out.append(("type_text", run))
    return out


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
# Mute is a toggle, and the phone can't be asked whether it is muted, so PhonyScreen must always
# know what it did. 2026-12-01: a window closed without its unmute press reaching the phone; the next
# launch assumed an unmuted phone, so its "mute" press unmuted it (sound from both, louder on the
# phone) and its "unmute" press muted it. Now: a press counts only once it was sent, and whether we
# left the phone muted is saved in config.json ("phone_muted": the phone's UDID) for the next launch.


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
        self._q: queue.Queue[Optional[tuple[bytes, float]]] = queue.Queue()
        self._last_shown = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="lean-hevc", daemon=True)
        self._thread.start()

    def _replan(self) -> None:
        """Output size for the window's current target height. Called again whenever it changes, so
        resizing the window never restarts the stream (each restart shows iOS's "viewed remotely" banner)."""
        srv = self._server
        self._planned_for = srv.target_height
        self.out_w, self.out_h, self.view_w, self.view_h, sharp = srv.plan_scale(self.width, self.height)
        self._interp = "AREA" if sharp and self.out_w < self.width else "FAST_BILINEAR"
        srv.frame_geometry = (self.width, self.height) + vs.content_size(self.width, self.height, srv._display_size)

    def feed(self, annexb: bytes) -> None:
        now = time.perf_counter()
        srv = self._server
        if now - srv.last_feed_t > 1.0:
            srv.feed_since = now  # data resumed after a pause: "no picture" counts from here
        srv.last_feed_t = now
        if srv.dirty_since and _has_key_nal(annexb):
            srv.dirty_since = 0.0  # a full frame arrived: references are clean again
        self._q.put((annexb, now))

    def close(self) -> None:
        self._stop.set()
        self._q.put(None)
        self._thread.join(timeout=2.0)

    def _run(self) -> None:
        stats = self._server.stats
        while not self._stop.is_set():
            try:
                item = self._q.get(timeout=0.05)
            except queue.Empty:
                continue
            if item is None:
                break
            annexb, t_in = item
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
            # 0.1 s, or a decoder that's behind never shows anything.
            if not self._q.empty() and t1 - self._last_shown < 0.1:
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
            self._server.deliver(data, surf_w, self.out_h, self.view_w, self.view_h, t_in)


class LeanMirror(vs.VncStreamServer):
    """pymobiledevice3's stream server with the VNC side replaced by a local window."""

    restart_t = 0.0  # when the stream was last restarted (any reason)
    camera_paused = False  # the phone's camera is on: streams stopped until it is off again (_camera_loop)
    tray_paused = False  # hidden in the tray with "Pause while hidden" on: streams stopped until it is shown
    lock_on_stop = False  # press Lock as the session ends (the window sets it on a quit: "Lock the iPhone when PhonyScreen quits")
    _streams_stopped = False  # what _apply_pause last did (the two flags above say what is wanted)
    phone_rtcp_t = 0.0  # when the phone last sent an RTCP report on the video stream (about once a second)
    last_input_t = 0.0  # when the window last sent the phone a touch, key or button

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
        # The phone clipboard's real text as far as we know (from Windows, a phone copy, or at start);
        # put back after typing. Not read back before typing: a read right after one of our writes
        # can return stale contents.
        self._clip_known: Optional[str] = None
        self._put_back: tuple[Optional[str], float] = (None, 0.0)  # (text, when) we restored after typing
        self._clip_restore_task: Optional[asyncio.Task[None]] = None
        self.drop_result: Optional[tuple[int, str]] = None  # (sequence, message) of the last file drop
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
        self.last_input_t = time.perf_counter()  # still_screen: input the phone never answered with a picture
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
                    if self._clipboard_monitor is not None:
                        await self._clipboard_monitor.set_text(ev[1])
                        self._clip_known = ev[1]
                        await self._clipboard_set_done()  # a Ctrl+V right behind must paste this
                elif ev[0] == "clip_image_to_phone":
                    if self._clipboard_monitor is not None:
                        self._pushed_images.add(hashlib.sha1(ev[1]).hexdigest())
                        await self._clipboard_monitor.set_image(ev[1], "public.png")
                        self._clip_known = None  # typing ç/ş can't put a picture back
                        await self._clipboard_set_done()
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
        if not player.start():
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
        if self._audio_svc is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._audio_svc.close(), timeout=2.0)
        if self.player is not None:
            self.player.close()
        self._audio_transport = self._audio_svc = self.player = None

    def set_sound(self, on: bool) -> None:
        self.sound_wanted = on
        if self.player is not None:
            self.player.set_enabled(on)
        self.post_input("phone_mute_sync")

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
        self.mute_phone_wanted = on
        self.post_input("phone_mute_sync")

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
        self._drop_task = asyncio.ensure_future(self._send_drop(drops))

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
            if monitor is not None:  # the monitor recognises its own change
                await asyncio.wait_for(monitor._set(dropfile.items(drops), pb._fingerprint(payload), 5.0), timeout)
                await self._clipboard_set_done(timeout)
                if monitor._set_tasks:
                    raise TimeoutError("the iPhone didn't confirm it")
            else:
                async with pb.PasteboardService(self._rsd) as service:
                    await asyncio.wait_for(service.set(dropfile.items(drops)), timeout)
            self._clip_known = first.text if len(drops) == 1 and first.kind == "text" else None
            logger.info("dropped %s -> phone clipboard (%s as %s, %.1f s)", "file" if len(drops) == 1 else f"{len(drops)} files",
                        dropfile.size_text(total), ", ".join(sorted({d.uti or "text" for d in drops})),
                        time.perf_counter() - t0)
            msg = dropfile.done_message(drops)
        except Exception as e:  # noqa: BLE001 - told to the user
            if is_link_error(e):
                self.note_link_error("file drop", e)
            logger.warning("dropped file not sent (%s): %s", dropfile.size_text(total), describe(e) or type(e).__name__)
            msg = f"Couldn't send {name} to the iPhone"
        self.drop_result = ((self.drop_result[0] if self.drop_result else 0) + 1, msg)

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
                continue
            change = pb._change_id(snapshot)
            if first:  # what the phone holds at start isn't a new copy
                first, self._clip_change = False, change
                self._clip_known = self._clip_known or content.text
                continue
            if change == self._clip_change:
                continue
            self._clip_change = change
            self._on_device_clipboard(content)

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
            logger.info("typed %d character(s) through the phone clipboard%s", len(text),
                        f" (the word again, over the last {erase} character(s))" if erase else "")
        finally:
            self._clip_restore_task = asyncio.create_task(self._restore_phone_clipboard())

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
        logger.info("typed a private Windows copy as keys (%d characters)", len(text))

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
            self._put_back = (self._clip_known, time.monotonic())
            with contextlib.suppress(Exception):
                await self._set_phone_clipboard(self._clip_known)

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
            if hashlib.sha1(image).hexdigest() in self._pushed_images:
                return  # the picture Windows sent, read back
            logger.info("phone clipboard changed (picture, %d KB, %s)", len(image) // 1024, getattr(content, "image_uti", "?"))
            self._clip_known = None
            self._clip_seq += 1
            self.phone_image = (self._clip_seq, image, bool(getattr(content, "concealed", False)))
            return
        concealed = bool(getattr(content, "concealed", False))  # a password manager's copy on the phone
        logger.info("phone clipboard changed (%s%s)", f"{len(text)} chars of text" if text else "no text",
                    ", marked private" if concealed else "")
        if text:
            self._clip_known = text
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

        self._warm_task = asyncio.ensure_future(warm())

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
        """No video or sound from the phone on purpose: its camera is on, or PhonyScreen is hidden in
        the tray. The connection stays (tunnel, buttons, clipboard, battery)."""
        return self.camera_paused or self.tray_paused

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
        showed up as a restart in Settings > Connection (owner 2026-12-10)."""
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

    async def _apply_pause(self, why: str) -> None:
        """Stop or start the streams to match ``streams_paused``. One at a time: a quick hide and show,
        or the camera closing while hidden, must not start and stop them at once."""
        lock = self.__dict__.setdefault("_pause_lock", asyncio.Lock())
        async with lock:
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

    async def _battery_loop(self) -> None:
        """The phone's battery for Settings > Connection: the diagnostics relay's IOPMPowerSource entry (~0.2 s),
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
            await self._start_video()
            self._clients.add(self.client)
            self._warm_hid()
            if self.sound_wanted:
                try:
                    await self._start_lean_audio()
                except Exception as e:  # sound is a nice-to-have; never block mirroring on it
                    logger.warning("phone audio unavailable: %s", describe(e))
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
    last connect failure), "reconnecting" (why the connection was lost), and sets "quit"."""

    def set_status(text: str) -> None:
        box["status"] = text
        with contextlib.suppress(Exception):
            pygame.event.post(pygame.event.Event(NEWFRAME))

    link = prepare if hasattr(prepare, "open") else None

    async def connect() -> tuple[Any, Callable[[], Any], Optional[Callable[[], Optional[str]]]]:
        """A connected RSD, how to close it, and a tunnel liveness check."""
        addr = rsd_addr
        if link is not None:  # launcher work (mount, tunnel) runs here so its progress shows in the window
            addr = await asyncio.to_thread(link.open, set_status) or addr
        elif prepare is not None:
            addr = await asyncio.to_thread(prepare, set_status) or addr
        set_status("Starting video...")
        check = getattr(link, "check", None)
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
            await asyncio.wait_for(rsd.connect(), 30.0)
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
                failures += 1
                delay = RECONNECT_DELAYS[min(failures, len(RECONNECT_DELAYS)) - 1]
                logger.warning("connect attempt %d failed: %s", failures, describe(e),
                               exc_info=not isinstance(e, (RuntimeError, OSError, asyncio.TimeoutError,
                                                           PyMobileDevice3Exception)))
                box["error"] = e
                set_status(f"Couldn't connect: {connect_problem(e)}")
                await release()
                await pause(delay)
                continue
            failures = 0
            box.pop("error", None)
            mirror = LeanMirror(rsd, int(box.get("target_h") or target_height))
            with contextlib.suppress(Exception):
                from phonyscreen.config import load_config

                saved = load_config().get("settings") or {}
                mirror.sound_wanted = bool(saved.get("sound", True))
                mirror.mute_phone_wanted = bool(saved.get("mute_phone", True))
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
                if getattr(mirror, "frame_seq", 0) > 0 and hasattr(link, "mark_ok"):
                    link.mark_ok()  # it worked: the next connection needn't mount the disk image again
                await settle(close(), 5.0)
            if mirror.lost is None or box.get("quit"):
                return  # the window closed
            state["lost"] = mirror.lost
            if state["muted"]:
                logger.info("the iPhone speaker stays muted until the connection is back (Mute is a toggle)")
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


# -- window chrome -----------------------------------------------------------------
EDGE_MARGIN = 0.03  # touches starting this close to an edge snap to it (fraction of size)
BEZEL_FRACTION = 0.035  # dark frame around the screen, as a fraction of its short side ...
BEZEL_MIN, BEZEL_MAX = 12, 20  # ... in pixels
BEZEL_DRAG = 6  # a press on the frame becomes a touch at the nearest screen edge once it moves this far
BEZEL_COLOR = (12, 12, 14)
BEZEL_BAND = (64, 64, 70)  # thin outer edge, like a phone's metal band
# The locked-phone view follows the phone's own backlight state when it reports one (LeanMirror.backlight).
# The stream pauses for a few seconds now and then while the phone is in use, so missing video alone
# isn't "locked":
WAIT_SECONDS = 10.0  # screen on but no video this long -> "Waiting for your iPhone"
IDLE_SECONDS = 5.0  # backlight unknown: no video this long -> locked-phone view
BLACK_SECONDS = 2.0  # backlight unknown: only pure-black frames this long -> screen off -> locked-phone view
DARK_LEVEL = 14  # average byte value below which a frame counts as "screen off"
DEFAULT_SETTINGS = {
    # size: share of the monitor's height for a free size; size_mode: small / medium / large / actual /
    # fit, or "" for the free size (sizing.py; a saved sharp<k> of v0.2.1 and older is mapped on load)
    "size": 0.70, "size_mode": "medium", "scroll": 0.45, "pinch_speed": 0.5, "sound": True, "mute_phone": True,
    "pc_volume": 1.0,  # PhonyScreen's own volume, 0..1 in 16 steps (v0.6 R18)
    "clipboard": True, "on_top": False, "stats": False,
    # Settings > Shortcuts shows these inputs: None = the ones this PC has (owner 2026-12-10), else the ones picked
    "shortcut_inputs": None,
    # Ctrl + 1 .. 0 and F1 .. F10 ("both"), or F keys only ("fkeys": Ctrl + numbers go to the iPhone); shortcuts.py
    "shortcut_keys": shortcuts.DEFAULT_MODE,
    # Lock the iPhone when... (v0.6 R12; the video stream keeps it awake, so a session left it unlocked)
    "lock_on_windows_lock": True, "lock_on_quit": True, "lock_on_hide": False,
    "right_click": "hold",  # touch and hold at the pointer (like Apple's Control-click), or "home" (before v0.6)
    "middle_click_lock": False,  # middle-click locks / wakes the iPhone (before v0.6 always on)
    "tray_effect": "off",  # hiding in the tray: off / scale / genie into the tray icon (minimize is Windows' own)
    "mini_size": sizing.MINI_SHARE,  # mini mode's phone: share of the monitor's height (Settings > Window)
    "mini_snap": True,  # mini mode sits in a corner of the screen (dropped elsewhere: moves to the nearest one)
    # hidden in the tray: no picture or sound from the phone, the connection stays (owner 2026-12-09: optional)
    "tray_pause": False,
    "close_to_tray": True,  # the window's close button hides PhonyScreen in the tray (Alt+F4 and the tray's Quit quit)
    "autostart": False,  # start with Windows (a scheduled task; autostart.py); mirrors the task, checked at start
    "theme": "system",  # "system" = like Windows' light / dark app mode, or "dark" / "light" (Settings > Window)
    "auto_update": True,  # check GitHub for a new version about once a day (installing always needs a click)
    "photos_format": "jpg",  # Photos panel: HEIC photos copied out as JPG (owner 2026-12-10), or "original"
    "qr_codes": True,  # a chip over a QR code in the picture: Open link / Copy (owner 2026-12-10)
    # iPhone notifications and calls over Bluetooth (v0.4; notify.py, Settings > Notifications)
    "notify": True, "notify_calls": True, "notify_text": True, "notify_sound": False,
    "notify_front": "show",  # while the window is in front: "show" / "hide" (the mirror shows them too)
    "notify_corner": "top",  # the cards: top right (owner 2026-12-10) or bottom right (v0.6 R16)
    "notify_clear_phone": False,  # dismissing one here clears it on the phone
    "notify_list": True,  # a silent copy of each in Windows' notification list (owner 2026-12-10)
}
KEYPAD_KEYS = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "", "0", "del")


_ORIGIN_Y = chrome.origin_y(1.0)  # top of the phone frame in the window: below the pill bar (x Windows' scaling)


def shown_rotation(phone_rot: int, flipped: bool) -> int:
    """Clockwise degrees to turn the picture: the phone's own orientation, never upside down
    (180 is shown upright); ``flipped`` (Rotate in the "⋯" menu) swaps portrait and landscape."""
    base = int(phone_rot) % 360
    if base == 180:
        base = 0
    if not flipped:
        return base
    return 90 if base == 0 else 0


def phone_origin_y() -> int:
    return _ORIGIN_Y


def set_phone_origin_y(y: int) -> None:
    global _ORIGIN_Y
    _ORIGIN_Y = int(y)


def bezel_width(w: int, h: int) -> int:
    """The frame around a w x h phone picture: 12..20 px, growing with the phone."""
    return max(BEZEL_MIN, min(BEZEL_MAX, round(min(w, h) * BEZEL_FRACTION)))


def screen_radius(w: int, h: int) -> float:
    """The phone screen's corner radius at this picture size (the connected model's own; models.py)."""
    return max(4.0, min(w, h) * models.corner_fraction())


def window_to_picture(pos: tuple[int, int], disp: tuple[int, int], bezel: int) -> tuple[int, int]:
    """Window position -> phone-picture pixels, clamped to the screen: a point on the frame maps to
    the nearest screen edge (a corner of the frame to the screen's corner)."""
    x = max(0, min(disp[0] - 1, pos[0] - bezel))
    y = max(0, min(disp[1] - 1, pos[1] - phone_origin_y() - bezel))
    return x, y


def on_bottom_frame(pos: tuple[int, int], disp: tuple[int, int], bezel: int) -> bool:
    """On the frame below the screen (window coordinates): where a two-finger swipe up means Home."""
    top = phone_origin_y() + bezel + disp[1]
    return 0 <= pos[0] < disp[0] + 2 * bezel and top <= pos[1] < top + bezel


PAD_HOME_ZONE = 0.08  # two-finger Home zone: the frame below the screen plus this much of the screen's bottom


def in_pad_home_zone(pos: tuple[int, int], disp: tuple[int, int], bezel: int) -> bool:
    """Where a two-finger touchpad swipe up means Home (window coordinates): the frame below the
    screen plus the bottom PAD_HOME_ZONE of the screen. The frame alone (12-20 px) was too thin to
    hit reliably with a touchpad pointer (owner, 2026-12-01). In the screen part, sideways and
    downward two-finger moves still scroll; a scroll upward started there goes Home instead (1 of 38
    recorded upward strokes started there)."""
    if on_bottom_frame(pos, disp, bezel):
        return True
    top = phone_origin_y() + bezel
    return (bezel <= pos[0] < bezel + disp[0]
            and top + disp[1] * (1 - PAD_HOME_ZONE) <= pos[1] < top + disp[1])


def touchpad_up_sign() -> int:
    """Sign of the wheel's precise_y when two fingers move UP on the touchpad. Windows' setting
    (Settings > Touchpad > Scrolling direction; registry value PrecisionTouchPad / ScrollDirection):
    0 = "Down motion scrolls up" (the default; fingers up give negative values, measured on the
    owner's PC on 2026-11-24 from raw touchpad contacts), 1 = "Down motion scrolls down"."""
    if sys.platform != "win32":
        return -1
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\PrecisionTouchPad") as k:
            value, _ = winreg.QueryValueEx(k, "ScrollDirection")
        return 1 if int(value) == 1 else -1
    except (OSError, ValueError):
        return -1


def on_bezel(pos: tuple[int, int], disp: tuple[int, int], bezel: int) -> bool:
    """On the frame around the screen (window coordinates)?"""
    y0 = phone_origin_y()
    outer = pygame.Rect(0, y0, disp[0] + 2 * bezel, disp[1] + 2 * bezel)
    return outer.collidepoint(pos) and not pygame.Rect(bezel, y0 + bezel, *disp).collidepoint(pos)


class BezelDrag:
    """A press on the frame waits. Moved BEZEL_DRAG px, it becomes a touch that starts at the nearest
    screen edge (where iOS starts Home, Back, Notification and Control Center); let go before that,
    it was a tap on the frame and does nothing. Keyed by "mouse" or a touchscreen finger id."""

    def __init__(self) -> None:
        self.pending: dict[Any, tuple[tuple[int, int], tuple[int, int]]] = {}  # key -> (press pos, edge point)
        self.systems: set[Any] = set()  # pending presses on the bottom frame: system gestures (SystemSwipe)

    def press(self, key: Any, pos: tuple[int, int], edge: tuple[int, int], system: bool = False) -> None:
        self.pending[key] = (pos, edge)
        if system:
            self.systems.add(key)
        else:
            self.systems.discard(key)
        lab.rec("decide", what="bezel_press", key=key, pos=pos, edge=edge, system=system)

    def system(self, key: Any) -> bool:
        """A pending press on the bottom frame (ask before ``move`` turns it into a drag)."""
        return key in self.systems and key in self.pending

    def move(self, key: Any, pos: tuple[int, int]) -> Optional[tuple[int, int]]:
        """The edge point where the touch starts, once the press has moved far enough; else None."""
        p = self.pending.get(key)
        if p is None or max(abs(pos[0] - p[0][0]), abs(pos[1] - p[0][1])) < BEZEL_DRAG:
            return None
        del self.pending[key]
        lab.rec("decide", what="bezel_drag_start", key=key, edge=p[1], system=key in self.systems)
        return p[1]

    def release(self, key: Any) -> bool:
        """True if this was a pending press (a tap on the frame: ignore it)."""
        self.systems.discard(key)
        if self.pending.pop(key, None) is None:
            return False
        lab.rec("decide", what="bezel_tap_ignored", key=key)
        return True

    def waiting(self, key: Any) -> bool:
        return key in self.pending


class SystemSwipe:
    """A drag that starts on the frame below the screen is a system gesture: no touches reach the
    phone (iOS took the injected drag as one in the app and scrolled a scrollable page a little),
    and when it lets go, up and lifted = Home, up and held = App Switcher (tc.HomeSwipe's rules).
    Drags that start on the screen stay ordinary touches. Keyed like BezelDrag."""

    def __init__(self) -> None:
        self.active: dict[Any, tc.HomeSwipe] = {}

    def start(self, key: Any, y: float, h: float, t: float) -> None:
        s = tc.HomeSwipe()
        s.down(h - 1, h, t)  # from the bottom edge of the screen
        s.move(y, t)
        self.active[key] = s
        lab.rec("decide", what="system_swipe_start", key=key)

    def owns(self, key: Any) -> bool:
        return key in self.active

    def move(self, key: Any, y: float, t: float) -> None:
        s = self.active.get(key)
        if s is not None:
            s.move(y, t)

    def end(self, key: Any, y: float, t: float) -> Optional[str]:
        s = self.active.pop(key, None)
        return s.up(y, t) if s is not None else None

    def cancel(self) -> None:
        self.active.clear()


def draw_bezel(screen: pygame.Surface, y0: int, w: int, h: int, b: int) -> None:
    """The phone frame, drawn over the picture's square corners; the window shape is its outline.
    No home bar of our own on it: iOS shows its own at the bottom of the screen."""

    def build(s: pygame.Surface) -> None:
        ow, oh, r = w + 2 * b, h + 2 * b, screen_radius(w, h)
        s.fill((0, 0, 0, 255))  # outside the curve: the window shape cuts it away; dark at its jagged edge
        s.blit(style.round_rect(ow, oh, r + b, BEZEL_COLOR), (0, 0))
        s.blit(style.round_rect(ow, oh, r + b, BEZEL_BAND, 1.5), (0, 0))
        # cut the screen out: subtracting an opaque shape leaves alpha 0 there (soft at the curve)
        s.blit(style.round_rect(w, h, r, (0, 0, 0)), (b, b), special_flags=pygame.BLEND_RGBA_SUB)

    screen.blit(cached_overlay(("bezel", w, h, b, round(screen_radius(w, h), 1)), w + 2 * b, h + 2 * b, build), (0, y0))


def snap_to_edges(x: int, y: int, w: int, h: int) -> tuple[int, int]:
    """iOS starts system gestures (Home, Control Center, back) only from the very edge."""
    mx = max(6, round(w * EDGE_MARGIN))
    my = max(6, round(h * EDGE_MARGIN * 0.6))
    x0, y0 = x, y
    if x < mx:
        x = 0
    elif x > w - 1 - mx:
        x = w - 1
    if y < my:
        y = 0
    elif y > h - 1 - my:
        y = h - 1
    if lab.REC is not None and (x, y) != (x0, y0):
        lab.rec("decide", what="edge_snap", frm=(x0, y0), to=(x, y), size=(w, h))
    return x, y


def frame_is_dark(data: bytes) -> bool:
    sample = data[:: max(1, len(data) // 600)]
    return (sum(sample) / max(1, len(sample))) < DARK_LEVEL


def frame_is_black(data: bytes) -> bool:
    """Screen off: a locked iPhone keeps streaming, but every pixel is (almost) pure black.
    Strict on purpose: dark mode, dark wallpapers and the lock screen are never this black."""
    sample = data[:: max(1, len(data) // 4000)]
    return max(sample, default=0) <= 24 and (sum(sample) / max(1, len(sample))) < 3


PASSCODE_IDLE = 8.0  # seconds after which iOS has probably left the passcode screen
KEYPAD_HEADER = 80  # hint line + "Show passcode screen" button above the digits


def keypad_layout(w: int, h: int) -> tuple[pygame.Rect, dict[str, pygame.Rect]]:
    """Number pad over the lower part of the phone picture (w x h), in picture coordinates."""
    panel = pygame.Rect(int(w * 0.08), int(h * 0.32), int(w * 0.84), int(h * 0.60))
    head = KEYPAD_HEADER
    cols, rows = 3, 4
    cw, rh = panel.width / cols, (panel.height - head) / rows
    size = int(min(cw, rh) * 0.78)
    keys: dict[str, pygame.Rect] = {}
    for i, label in enumerate(KEYPAD_KEYS):
        if not label:
            continue
        cx = panel.left + cw * (i % cols + 0.5)
        cy = panel.top + head + rh * (i // cols + 0.5)
        keys[label] = pygame.Rect(int(cx - size / 2), int(cy - size / 2), size, size)
    bw = int(panel.width * 0.8)
    keys["show"] = pygame.Rect(panel.centerx - bw // 2, panel.top + 36, bw, 34)
    return panel, keys


SCROLL_MIN, SCROLL_MAX = 0.10, 0.50  # what 0% and 100% on the Scroll speed row mean


def scroll_factor(settings: dict) -> float:
    return SCROLL_MIN + (SCROLL_MAX - SCROLL_MIN) * float(settings["scroll"])


def load_settings(saved: Optional[dict]) -> dict:
    saved = dict(saved or {})
    if "scroll" not in saved and "scroll_speed" in saved:  # older builds stored the raw factor
        old = float(saved.pop("scroll_speed"))
        saved["scroll"] = round(min(1.0, max(0.0, (old - SCROLL_MIN) / (SCROLL_MAX - SCROLL_MIN))) / 0.05) * 0.05
    saved.pop("scroll_speed", None)
    if "pinch_speed" in saved:  # the slider spans 0.1-0.9 since 2026-12-10 (normal 0.5 in its middle); it was 0.1-2.0
        saved["pinch_speed"] = min(0.9, max(0.1, float(saved["pinch_speed"])))
    if saved.get("tray_effect") not in (None, *minimize.EFFECTS):
        saved["tray_effect"] = "off"
    if saved.get("shortcut_inputs") is not None:
        saved["shortcut_inputs"] = list(setpanel.shortcut_inputs(saved["shortcut_inputs"]))
    if saved.get("size_mode") in sizing.OLD_SHARP:  # the Sharp row is gone (2026-12-10)
        saved["size_mode"] = sizing.OLD_SHARP[saved["size_mode"]]
    return {**DEFAULT_SETTINGS, **{k: v for k, v in saved.items() if k in DEFAULT_SETTINGS}}


_OVERLAYS: dict[tuple, pygame.Surface] = {}


def cached_overlay(key: tuple, w: int, h: int, build: Callable[[pygame.Surface], None]) -> pygame.Surface:
    """A transparent w x h surface drawn by ``build`` once per ``key`` (overlays are redrawn every
    video frame; building them takes a few ms, blitting a ready one almost nothing)."""
    surf = _OVERLAYS.get(key)
    if surf is None:
        if len(_OVERLAYS) > 32:
            _OVERLAYS.clear()
        surf = pygame.Surface((max(1, w), max(1, h)), pygame.SRCALPHA)
        build(surf)
        _OVERLAYS[key] = surf
    return surf


def text_size(h: int) -> int:
    """Body text size for a phone picture h px tall."""
    return max(14, h // 62)


def phone_pt_per_px(mirror: Any, disp: tuple[int, int]) -> float:
    """Phone points per picture pixel (iPhone screens are 3x: 1206 px = 402 pt)."""
    ds = getattr(mirror, "_display_size", None) or (1206, 2622)
    return (min(ds) / 3.0) / max(1, min(disp))


def scroll_gain(settings: dict) -> float:
    """"Scroll speed" as a multiplier for the touchpad and the mouse wheel: 0.5x .. 1.5x (default 0.95x)."""
    return 0.5 + float(settings["scroll"])


PAD_SCREENS = 1.0  # a two-finger stroke across the whole touchpad height moves the content one phone screen (at 1x)
PAD_WHEEL_QUIET = 1.2  # Windows keeps sending wheel events this long after the fingers lift (its own coasting)


class ScrollGesture:
    """Touchpad scrolling when only wheel events arrive (no raw touchpad contacts): a one-finger drag
    on the phone that follows the wheel deltas and lifts RELEASE_AFTER after they stop. Windows' own
    coasting arrives as more deltas, and the finger then rests before lifting, so nothing flings
    twice.

    One exception: two fingers swiping UP with the pointer on the bottom frame (below the screen)
    press Home. Only the frame: with the old zone (bottom 6 % of the screen too), scrolling a list
    with the pointer resting near the bottom went Home by accident (gesture lab, 2026-11-24)."""

    RELEASE_AFTER = 0.12
    HOME_DISTANCE = 0.08  # fingers up this far (fraction of the screen height) on the bottom frame: Home
    HOME_QUIET = 1.0  # after Home, swallow the rest of that swipe (Windows' own coasting) this long

    def __init__(self, up_sign: int = -1) -> None:
        self.stroke: Optional[tc.Stroke] = None
        self.last = 0.0
        self.up_sign = up_sign  # sign of dy when the fingers move up (Windows' scroll direction setting)
        self.home: Optional[list] = None  # [fingers-up px so far, Home sent] during a swipe on the bottom frame
        self.home_quiet_until = 0.0

    @property
    def active(self) -> bool:
        return self.stroke is not None or self.home is not None

    def feed(self, start: tuple[int, int], dx: float, dy: float, w: int, h: int, now: float,
             home_bar: bool = False, pt: float = 1.0) -> list[tuple]:
        """``home_bar``: the pointer is on the bottom frame. Returns ("touch", ...) events, or
        ('button', HOME_BUTTON) for a swipe up on the bottom frame."""
        out: list[tuple] = []
        if not self.active and now < self.home_quiet_until:
            self.home_quiet_until = now + self.HOME_QUIET  # still coasting: keep swallowing
            return out
        if not self.active and home_bar and abs(dy) >= abs(dx) and dy * self.up_sign > 0:
            self.home = [0.0, False]
            lab.rec("decide", what="scroll_home_start", start=start)
        if self.home is not None:
            self.last = now
            self.home[0] += dy * self.up_sign
            if self.home[1]:
                self.home_quiet_until = now + self.HOME_QUIET
            elif self.home[0] >= h * self.HOME_DISTANCE:
                self.home[1] = True
                self.home_quiet_until = now + self.HOME_QUIET
                logger.info("touchpad swipe up on the bottom frame -> Home")
                lab.rec("decide", what="home", src="wheel")
                return [("button", HOME_BUTTON)]
            return out  # no touches during a swipe on the bottom frame
        if not dx and not dy:
            return out
        if self.stroke is None:
            scr = tc.Screen(w, h, pt)
            self.stroke = tc.Stroke("scroll", scr, start, tc.axis_lock(dx, dy), (dx, dy), now, out, timeshift=True)
            lab.rec("decide", what="scroll_start", start=start, at=self.stroke.pos)
        self.stroke.move(dx, dy, now, out)
        self.last = now
        return out

    def tick(self, now: float) -> list[tuple]:
        out: list[tuple] = []
        if self.active and now - self.last > self.RELEASE_AFTER:
            if self.home is not None:
                lab.rec("decide", what="scroll_home_end", sent=self.home[1])
                self.home = None
                return out
            if self.stroke is not None and now >= self.stroke.rest_until:
                lab.rec("decide", what="scroll_release", quiet=round(now - self.last, 3))
                self.stroke.lift(now, out)
                self.stroke = None
        return out


class PinchGesture:
    """Ctrl+wheel (what a touchpad pinch sends on Windows when raw contacts aren't available)
    -> two fingers pinching on the phone."""

    RELEASE_AFTER = 0.15

    def __init__(self) -> None:
        self.active = False
        self.center = (0, 0)
        self.dist = 0.0
        self.last = 0.0
        self.limits = (20.0, 200.0)

    def _points(self) -> list[tuple[float, float]]:
        cx, cy = self.center
        half = self.dist / 2
        return [(cx - half, float(cy)), (cx + half, float(cy))]

    def feed(self, center: tuple[int, int], amount: float, w: int, h: int, now: float, speed: float = 1.0) -> list[tuple]:
        short = min(w, h)
        amount *= speed
        phase = "move"
        if not self.active:
            self.limits = (24.0, short * 0.8)
            self.dist = short * 0.25
            half = self.limits[1] / 2 + 2
            self.center = (int(min(max(center[0], half), w - 1 - half)), int(min(max(center[1], 30), h - 31)))
            self.active, phase = True, "down"
            lab.rec("decide", what="pinch_start", center=self.center, wanted=center, dist=self.dist)
        self.dist = min(max(self.dist * (1.12 ** amount), self.limits[0]), self.limits[1])
        self.last = now
        return [("touch", f"pinch{i}", phase, x, y, now) for i, (x, y) in enumerate(self._points())]

    def tick(self, now: float) -> list[tuple]:
        if self.active and now - self.last > self.RELEASE_AFTER:
            self.active = False
            lab.rec("decide", what="pinch_end", dist=self.dist)
            return [("touch", f"pinch{i}", "up", x, y, now) for i, (x, y) in enumerate(self._points())]
        return []


class FingerTracker:
    """Touchscreen fingers -> fingers on the phone, 1:1 with their real timing. A lone finger near an
    edge snaps to it (iOS starts edge gestures only at the very edge); one that swipes up from the
    bottom edge presses Home (iOS ignores injected Home swipes), held still first: App Switcher."""

    def __init__(self) -> None:
        self.down_ids: set[int] = set()
        self.solo: Optional[int] = None  # the lone finger that may be a Home swipe
        self.swipe = tc.HomeSwipe()
        self.home_swipe = False  # set by up() when that finger swiped up: the caller presses Home
        self.app_switcher = False  # set by up() when it swiped up and held still: the caller opens the App Switcher

    def down(self, finger: int, x: int, y: int, w: int, h: int, now: Optional[float] = None) -> list[tuple]:
        now = time.perf_counter() if now is None else now
        if finger in self.down_ids or len(self.down_ids) >= 5:
            return []
        if not self.down_ids:  # a lone finger near the edge starts an edge gesture
            x, y = snap_to_edges(x, y, w, h)
            self.solo = finger
            self.swipe.down(y, h, now)
        else:
            self.solo = None  # a second finger: not a Home swipe
            self.swipe.cancel()
        self.down_ids.add(finger)
        return [("touch", ("f", finger), "down", x, y, now)]

    def move(self, finger: int, x: int, y: int, now: Optional[float] = None) -> list[tuple]:
        now = time.perf_counter() if now is None else now
        if finger not in self.down_ids:
            return []
        if self.solo == finger:
            self.swipe.move(y, now)
        return [("touch", ("f", finger), "move", x, y, now)]

    def up(self, finger: int, x: Optional[int] = None, y: Optional[int] = None, now: Optional[float] = None) -> list[tuple]:
        now = time.perf_counter() if now is None else now
        if finger not in self.down_ids:
            return []
        self.down_ids.discard(finger)
        if self.solo == finger:
            self.solo = None
            what = self.swipe.up(y if y is not None else 0, now) if y is not None else None
            if what == "home":
                self.home_swipe = True
            elif what == "switcher":
                self.app_switcher = True
        return [("touch", ("f", finger), "up", x, y if y is not None else 0.0, now) if x is not None
                else ("touch", ("f", finger), "up", None, 0.0, now)]


class PadBridge:
    """Raw touchpad contacts (padraw, its own thread) -> PadGesture -> the phone. ``context()``
    describes the window when a gesture starts; ``post(event)`` sends one to the phone."""

    def __init__(self, context: Callable[[], Optional[tc.PadContext]], post: Callable[[tuple], None],
                 natural: bool = True) -> None:
        self.context = context
        self.post = post
        self.frames = tc.PadFrames()
        self.gesture = tc.PadGesture(natural)
        self.lock = threading.Lock()
        self.last_down = -1e9  # last frame with fingers on the touchpad
        self.size_mm = (120.0, 80.0)
        self.seen = False

    def on_report(self, dev: int, contacts: list, count: int, size_mm: list, t: Optional[float] = None) -> None:
        t = time.perf_counter() if t is None else t
        if lab.REC is not None:
            lab.rec("pad", d=dev, n=count, c=contacts, size=size_mm)
        with self.lock:
            self.seen = True
            if size_mm and size_mm[1] > 10:
                self.size_mm = (float(size_mm[0]), float(size_mm[1]))
            frame = self.frames.report(contacts, count)
            if frame is None:
                return
            if frame:
                self.last_down = t
            events = self.gesture.frame(t, frame, self.context)
        for e in events:
            self.post(e)

    def tick(self, t: float) -> None:
        with self.lock:
            events = self.gesture.tick(t)
        for e in events:
            self.post(e)

    def owns_wheel(self, t: float) -> bool:
        """Wheel events now come from the touchpad (fingers on it, or Windows still coasting after
        they lifted): the raw contacts already drive the phone, so ignore them."""
        return self.gesture.active or t - self.last_down < PAD_WHEEL_QUIET


def pointer_in_window(hwnd: Optional[int]) -> Optional[tuple[int, int]]:
    """Where the pointer is in our window's client area, or None if another window is under it."""
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.WinDLL("user32")
        user32.WindowFromPoint.argtypes = [wt.POINT]
        user32.WindowFromPoint.restype = wt.HWND
        user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
        user32.GetAncestor.restype = wt.HWND
        user32.ScreenToClient.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
        pt = wt.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return None
        under = user32.WindowFromPoint(pt)
        if not under or (user32.GetAncestor(under, 2) or under) != hwnd:  # GA_ROOT
            return None
        user32.ScreenToClient(hwnd, ctypes.byref(pt))
        return pt.x, pt.y
    except Exception:
        return None


def apply_window_shape(lay: "chrome.Layout") -> None:
    """Window shape: the rounded phone (screen plus frame), the pill bar and the open settings panel."""
    with contextlib.suppress(Exception):
        hwnd = pygame.display.get_wm_info()["window"]
        winwindow.set_shape(hwnd, chrome.shape_rects(lay, screen_radius(*lay.disp)))


def set_always_on_top(on: bool) -> None:
    """HWND_TOPMOST on or off. pygame's set_mode drops it on every resize (SDL repositions with
    HWND_NOTOPMOST), so it is set again after each one, and the window loop checks it twice a second."""
    with contextlib.suppress(Exception):
        winwindow.set_topmost(pygame.display.get_wm_info()["window"], on)


def start_window_drag() -> None:
    if sys.platform != "win32":
        return
    with contextlib.suppress(Exception):
        import ctypes

        hwnd = pygame.display.get_wm_info()["window"]
        ctypes.windll.user32.ReleaseCapture()
        ctypes.windll.user32.SendMessageW(hwnd, 0xA1, 2, 0)  # WM_NCLBUTTONDOWN, HTCAPTION


def window_position() -> Optional[tuple[int, int]]:
    if sys.platform != "win32":
        return None
    with contextlib.suppress(Exception):
        import ctypes
        import ctypes.wintypes

        rect = ctypes.wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(pygame.display.get_wm_info()["window"], ctypes.byref(rect))
        return rect.left, rect.top
    return None


def position_on_screen(x: int, y: int) -> bool:
    if sys.platform != "win32":
        return True
    with contextlib.suppress(Exception):
        import ctypes

        gsm = ctypes.windll.user32.GetSystemMetrics
        vx, vy, vw, vh = gsm(76), gsm(77), gsm(78), gsm(79)  # virtual screen (all monitors)
        return vx <= x <= vx + vw - 100 and vy <= y <= vy + vh - 100
    return False


CORNERS = ("tl", "tr", "bl", "br")


def nearest_corner(rect: tuple[int, int, int, int], area: tuple[int, int, int, int]) -> str:
    """The corner of ``area`` (left, top, right, bottom) nearest to the middle of ``rect``."""
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    return ("t" if cy < (area[1] + area[3]) / 2 else "b") + ("l" if cx < (area[0] + area[2]) / 2 else "r")


def corner_position(corner: str, size: tuple[int, int], area: tuple[int, int, int, int], margin: int) -> tuple[int, int]:
    """Top-left of a window of ``size`` in ``corner`` of ``area``, ``margin`` from its edges."""
    x = area[0] + margin if corner.endswith("l") else area[2] - size[0] - margin
    y = area[1] + margin if corner.startswith("t") else area[3] - size[1] - margin
    return x, y


def saved_position(pos: Any) -> Optional[tuple[int, int]]:
    """A window position from config.json, if it is still on a monitor."""
    if isinstance(pos, (list, tuple)) and len(pos) == 2:
        with contextlib.suppress(TypeError, ValueError):
            x, y = int(pos[0]), int(pos[1])
            if position_on_screen(x, y):
                return x, y
    return None


KEYPAD_LETTERS = {"2": "ABC", "3": "DEF", "4": "GHI", "5": "JKL", "6": "MNO", "7": "PQRS", "8": "TUV", "9": "WXYZ"}


def draw_keypad(screen: pygame.Surface, y0: int, w: int, h: int) -> None:
    screen.blit(cached_overlay(("keypad", w, h), w, h, lambda s: _build_keypad(s, w, h)), (0, y0))


def _build_keypad(s: pygame.Surface, w: int, h: int) -> None:
    panel, keys = keypad_layout(w, h)
    ts = text_size(h)
    s.fill((0, 0, 0, 150))
    style.blit_center(s, style.text("Enter Passcode", ts + 4, style.ON_DARK, "semibold"), (panel.centerx, panel.top + 16))
    for label, r in keys.items():
        if label == "show":  # iOS may time the passcode screen out; this brings it back
            s.blit(style.round_rect(r.w, r.h, r.h / 2, (255, 255, 255, 46)), r.topleft)
            style.blit_center(s, style.text("Show passcode screen", ts, style.ON_DARK, "semibold"), r.center)
        elif label == "del":
            style.blit_center(s, style.icon("backspace", int(r.width * 0.42), style.ON_DARK), r.center)
        else:
            style.blit_center(s, style.circle(r.width, (255, 255, 255, 46)), r.center)
            letters = KEYPAD_LETTERS.get(label)
            digit = style.text(label, int(r.width * 0.40), style.ON_DARK)
            if letters:
                style.blit_center(s, digit, (r.centerx, r.centery - r.height * 0.09))
                style.blit_center(s, style.text(letters, max(9, int(r.width * 0.115)), style.ON_DARK, "semibold"),
                                  (r.centerx, r.centery + r.height * 0.24))
            else:
                style.blit_center(s, digit, r.center)
    style.blit_center(s, style.text("You can also type it on your keyboard", max(12, ts - 1), (200, 200, 208)),
                      (panel.centerx, min(h - 30, panel.bottom + 20)))


def privacy_blur(picture: pygame.Surface) -> pygame.Surface:
    """A heavily blurred, darkened copy: colours only, nothing readable (no messages on show)."""
    w, h = picture.get_size()
    tiny = pygame.transform.smoothscale(picture, (max(2, w // 96), max(2, h // 96)))  # ~6 x 13 colour blocks
    soft = pygame.transform.smoothscale(tiny, (max(2, w // 24), max(2, h // 24)))  # spread them out
    out = pygame.transform.smoothscale(soft, (w, h))
    shade = pygame.Surface((w, h), pygame.SRCALPHA)
    shade.fill((0, 0, 0, 120))
    out.blit(shade, (0, 0))
    return out


def draw_locked(screen: pygame.Surface, y0: int, w: int, h: int, title: str) -> None:
    screen.blit(cached_overlay(("locked", w, h, title), w, h, lambda s: _build_locked(s, w, h, title)), (0, y0))


# Protected video (DRM): the phone blanks it in the stream, the sound still comes (Netflix, 2026-12-12)
PROTECTED_SECONDS = 4.0  # all black this long while the sound plays -> the note (longer than a fade to black)
SOUND_RECENT = 1.0  # sound heard within this long counts as playing
PROTECTED_TEXT = "If this is a protected video, watch it on the iPhone"


class BlackWithSound:
    """Notices the picture going fully black while the iPhone's sound keeps playing: a protected video
    (the phone blanks DRM video in the stream itself). Only a picture that was not black just before, and
    went black while the sound played, counts: a podcast or music app with a dark screen still has text,
    a stream that starts black never had a picture, and a fade to black is over before PROTECTED_SECONDS."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.lit = False  # the last frame had a picture
        self.black_t: Optional[float] = None  # when the picture went black
        self.armed = False  # it went black right after a picture, with sound playing

    def frame(self, black: bool, sound: bool, now: float) -> None:
        if not black:
            self.lit, self.black_t, self.armed = True, None, False
        elif self.black_t is None:
            self.black_t, self.armed = now, self.lit and sound
            self.lit = False

    def showing(self, sound: bool, screen_active: bool, now: float) -> bool:
        return (screen_active and sound and self.armed and self.black_t is not None
                and now - self.black_t >= PROTECTED_SECONDS)


def draw_protected(screen: pygame.Surface, y0: int, w: int, h: int, ui: float) -> None:
    """A quiet note in the middle of the black picture: it's not PhonyScreen that's broken."""
    def build(s: pygame.Surface) -> None:
        fs = max(12, round(13 * ui))
        pad = max(1, round(14 * ui))
        room = max(60, w - 2 * pad - round(48 * ui))
        head, _sep, tail = PROTECTED_TEXT.partition(", ")  # broken after the comma, not before "the iPhone"
        lines = [ln for part in (head + _sep.strip(), tail) if part for ln in style.wrap(part, fs, room)]
        imgs = [style.text(t, fs, style.ON_DARK_SOFT) for t in lines]
        icon = max(1, round(22 * ui))
        gap = max(1, round(8 * ui))
        bw = max(i.get_width() for i in imgs) + 2 * pad
        bh = pad + icon + gap + sum(i.get_height() for i in imgs) + pad
        box = pygame.Rect(0, 0, bw, bh)
        box.center = (w // 2, h // 2)
        s.blit(style.round_rect(bw, bh, max(1, round(16 * ui)), (28, 28, 31, 235)), box.topleft)
        s.blit(style.round_rect(bw, bh, max(1, round(16 * ui)), (255, 255, 255, 30), 1), box.topleft)
        style.blit_center(s, style.icon("speaker", icon, style.ON_DARK_MUTED), (box.centerx, box.top + pad + icon // 2))
        y = box.top + pad + icon + gap
        for img in imgs:
            style.blit_center(s, img, (box.centerx, y + img.get_height() // 2))
            y += img.get_height()

    screen.blit(cached_overlay(("protected", w, h, ui), w, h, build), (0, y0))


CAMERA_TITLE = "iPhone camera is on"
CAMERA_TEXT = "The mirror comes back when the camera closes."


# The first session's tips (v0.6 R22): what a new user can't guess, each with the Shortcuts page's picture
TIPS = ((("g_phone", "c_home"), "Home: drag up from below the screen"),
        (("g_mouse", "m_rbutton"), "Touch and hold: right-click"),
        (("dev_keyboard", ""), "Open an app: Ctrl + Space"))


def tips_card(width: int, ui: float, hover: Optional[str] = None) -> tuple[pygame.Surface, dict[str, pygame.Rect]]:
    """The tips card (dark, over the phone's picture) and its buttons in the card's own pixels."""
    def p(v: float) -> int:
        return max(1, round(v * ui))

    fs, small = max(12, round(13 * ui)), max(11, round(12 * ui))
    pad, gs, row = p(14), p(30), p(38)
    head = style.text("Quick tips", fs + 1, style.ON_DARK, "semibold")
    more = style.text("More: ··· › Gestures and keys", small, style.ON_DARK_MUTED)
    bh = p(30)
    h = pad + head.get_height() + p(8) + row * len(TIPS) + p(6) + bh + pad
    s = pygame.Surface((width, h), pygame.SRCALPHA)
    s.blit(style.round_rect(width, h, p(16), (28, 28, 31, 245)), (0, 0))
    s.blit(style.round_rect(width, h, p(16), (70, 70, 76), 1), (0, 0))
    hits: dict[str, pygame.Rect] = {}
    s.blit(head, (pad, pad))
    close = pygame.Rect(width - pad - p(22), pad - p(3), p(22), p(22))
    if hover == "close":
        s.blit(style.circle(close.w, (255, 255, 255, 40)), close.topleft)
    style.blit_center(s, style.icon("close", p(13), style.ON_DARK_SOFT), close.center)
    hits["close"] = close
    y = pad + head.get_height() + p(8)
    for (frame, motion), words in TIPS:
        s.blit(style.icon(frame, gs, style.ON_DARK_MUTED), (pad, y + (row - gs) // 2))
        if motion:
            s.blit(style.icon(motion, gs, style.ACCENT), (pad, y + (row - gs) // 2))
        text = style.text(style.ellipsize(words, fs, width - 3 * pad - gs), fs, style.ON_DARK_SOFT)
        s.blit(text, (pad + gs + p(12), y + (row - text.get_height()) // 2))
        y += row
    y += p(6)
    label = style.text("Got it", small, style.ON_ACCENT, "semibold")
    ok = pygame.Rect(0, y, label.get_width() + p(28), bh)
    ok.right = width - pad
    s.blit(style.round_rect(ok.w, ok.h, ok.h / 2, style.ACCENT_HOVER if hover == "ok" else style.ACCENT), ok.topleft)
    style.blit_center(s, label, ok.center)
    hits["ok"] = ok
    if more.get_width() <= ok.left - pad - p(8):
        s.blit(more, (pad, ok.centery - more.get_height() // 2))
    return s, hits


def volume_step(level: float, direction: int) -> float:
    """One step of PhonyScreen's volume up (+1) or down (-1), on the 16-step grid."""
    steps = round(max(0.0, min(1.0, level)) * VOLUME_STEPS) + direction
    return max(0, min(VOLUME_STEPS, steps)) / VOLUME_STEPS


def volume_hud(level: float, ui: float, alpha: float = 1.0) -> pygame.Surface:
    """The level pill (v0.6 R18): a speaker (struck through at 0) and a bar, dark like the iPhone's own."""
    def p(v: float) -> int:
        return max(1, round(v * ui))

    w, h = p(176), p(36)
    s = pygame.Surface((w, h), pygame.SRCALPHA)
    s.blit(style.round_rect(w, h, h / 2, (24, 24, 27, 235)), (0, 0))
    s.blit(style.round_rect(w, h, h / 2, (255, 255, 255, 30), 1), (0, 0))
    name = "speaker_off" if level <= 0 else "speaker_low" if level < 0.5 else "speaker"
    style.blit_center(s, style.icon(name, p(20), style.ON_DARK), (p(24), h // 2))
    cy = h // 2
    bar = pygame.Rect(p(46), cy - p(3), w - p(46) - p(16), p(6))
    s.blit(style.round_rect(bar.w, bar.h, bar.h / 2, (255, 255, 255, 60)), bar.topleft)
    fill = round(bar.w * max(0.0, min(1.0, level)))
    if fill >= bar.h:
        s.blit(style.round_rect(fill, bar.h, bar.h / 2, (255, 255, 255, 235)), bar.topleft)
    if alpha < 0.999:
        v = max(0, min(255, round(alpha * 255)))
        s.fill((255, 255, 255, v), special_flags=pygame.BLEND_RGBA_MULT)
    return s


def draw_camera_on(screen: pygame.Surface, y0: int, w: int, h: int) -> None:
    """Over the blurred last picture while the phone's camera is on (streams paused: docs/FINDINGS.md #22)."""
    screen.blit(cached_overlay(("camera", w, h), w, h,
                               lambda s: _build_locked(s, w, h, CAMERA_TITLE, CAMERA_TEXT, icon="camera")), (0, y0))


def draw_reconnecting(screen: pygame.Surface, y0: int, w: int, h: int, status: str, t: float) -> None:
    """Over the blurred last picture while a lost connection is rebuilt: what is happening right now."""
    title = "Reconnecting to your iPhone"
    sub = status if status and status != "Reconnecting..." else "The connection was lost"
    screen.blit(cached_overlay(("reconnecting", w, h, sub), w, h,
                               lambda s: _build_locked(s, w, h, title, sub, icon=None)), (0, y0))
    d = max(76, min(w, h) // 4)
    style.blit_center(screen, style.spinner(int(d * 0.42), int(t * 12) % 12, style.ON_DARK), (w // 2, y0 + int(h * 0.44)))


def _build_locked(s: pygame.Surface, w: int, h: int, title: str, sub: str = "Click to wake",
                  icon: Optional[str] = "") -> None:
    cx, cy = w // 2, int(h * 0.44)
    d = max(76, min(w, h) // 4)
    style.blit_center(s, style.circle(d, (255, 255, 255, 38)), (cx, cy))  # frosted disc
    style.blit_center(s, style.round_rect(d, d, d / 2, (255, 255, 255, 90), 1.5), (cx, cy))
    if icon == "":
        icon = "phone" if title.startswith("Waiting") else "lock"
    if icon:
        style.blit_center(s, style.icon(icon, int(d * 0.46), style.ON_DARK), (cx, cy))
    head = style.text(title, max(20, h // 36), style.ON_DARK, "semibold")
    y = cy + d // 2 + 22
    style.blit_center(s, head, (cx, y + head.get_height() // 2))
    y += head.get_height() + 6
    ts = text_size(h) + 1
    for line in style.wrap(sub, ts, w - 56):
        img = style.text(line, ts, (222, 222, 230))
        style.blit_center(s, img, (cx, y + img.get_height() // 2))
        y += img.get_height() + 2


def draw_connecting(screen: pygame.Surface, y0: int, w: int, h: int, status: str, failed: bool, t: float,
                    body: bool = True, problem: Optional[connectproblem.Problem] = None,
                    retry_in: Optional[float] = None, ui: float = 1.0,
                    mouse: tuple[int, int] = (-1, -1)) -> dict[str, pygame.Rect]:
    """Shown until the first video frame: app icon and name, then progress (spinner) or why it couldn't
    connect, with Try again / Open setup / Get help (R4). Returns the buttons' rects (in ``screen``)."""
    hits: dict[str, pygame.Rect] = {}
    screen.blit(style.vertical_gradient(w, h, (36, 36, 40), (14, 14, 16)), (0, y0))
    if not body:
        return hits
    cx, cy = w // 2, y0 + int(h * (0.28 if failed else 0.36))
    size = max(64, w // 6) if not failed else max(48, w // 8)
    style.blit_center(screen, app_icon(size), (cx, cy))
    name = style.text("PhonyScreen", max(22, h // 32), style.ON_DARK, "semibold")
    y = cy + size // 2 + 16
    screen.blit(name, (cx - name.get_width() // 2, y))
    y += name.get_height() + (22 if failed else 30)
    ts = text_size(h)
    if not failed:
        style.blit_center(screen, style.spinner(24, int(t * 12) % 12, style.ON_DARK_MUTED), (cx, y + 12))
        y += 40
        for line in style.wrap(status, ts, w - 72):
            img = style.text(line, ts, style.ON_DARK_MUTED)
            screen.blit(img, (cx - img.get_width() // 2, y))
            y += img.get_height() + 2
        return hits
    problem = problem or connectproblem.UNKNOWN
    style.blit_center(screen, style.icon("warning", 30, style.ON_DARK_WARN), (cx, y + 15))
    y += 42
    head = style.text("Couldn't connect", ts + 2, style.ON_DARK, "semibold")
    screen.blit(head, (cx - head.get_width() // 2, y))
    y += head.get_height() + 6
    for line in style.wrap(problem.text, ts, w - 64):
        img = style.text(line, ts, style.ON_DARK_SOFT)
        screen.blit(img, (cx - img.get_width() // 2, y))
        y += img.get_height() + 2
    y += 8
    if retry_in is not None:
        note = f"Trying again in {max(1, math.ceil(retry_in))} s"
    else:  # a try is under way: its progress
        note = status if status and not status.startswith("Couldn't connect") else "Trying again…"
    for line in style.wrap(note, ts - 1, w - 64):
        img = style.text(line, ts - 1, style.ON_DARK_MUTED)
        screen.blit(img, (cx - img.get_width() // 2, y))
        y += img.get_height() + 2
    # the buttons: the way out first (filled), the others beside / under it
    fs = max(12, round(text_size(h) * 0.95))
    bh = max(30, round(34 * ui))
    gap = max(8, round(10 * ui))
    keys = ["setup", "retry"] if problem.setup else ["retry", "setup"]
    if retry_in is None:
        keys.remove("retry")  # trying right now
    keys.append("help")
    labels = {"retry": "Try again", "setup": "Open setup", "help": "Get help"}
    imgs = {k: style.text(labels[k], fs, style.ON_ACCENT if i == 0 else style.ON_DARK, "semibold")
            for i, k in enumerate(keys)}
    rects = {k: pygame.Rect(0, 0, img.get_width() + round(32 * ui), bh) for k, img in imgs.items()}
    y += 3 * gap
    first, rest = keys[0], keys[1:]
    rects[first].midtop = (cx, y)
    row = sum(rects[k].w for k in rest) + gap * (len(rest) - 1)
    if row <= w - 48:  # the others side by side under the first
        x = cx - row // 2
        for k in rest:
            rects[k].topleft = (x, y + bh + gap)
            x += rects[k].w + gap
    else:
        for i, k in enumerate(rest):
            rects[k].midtop = (cx, y + (i + 1) * (bh + gap))
    for i, k in enumerate(keys):
        r = rects[k]
        hover = r.collidepoint(mouse)
        if i == 0:
            screen.blit(style.round_rect(r.w, r.h, r.h / 2, style.ACCENT_HOVER if hover else style.ACCENT), r.topleft)
        else:
            screen.blit(style.round_rect(r.w, r.h, r.h / 2, (255, 255, 255, 50 if hover else 28)), r.topleft)
        style.blit_center(screen, imgs[k], r.center)
        hits[k] = r
    return hits


def main(
    argv: Optional[list[str]] = None,
    prepare: Optional[Callable[[Callable[[str], None]], Optional[tuple[str, int]]]] = None,
) -> int:
    """Open the viewer. ``prepare(set_status)`` (from the launcher) runs first in the background and
    may return an ``(host, port)`` tunnel address; its progress and errors show in the window."""
    from phonyscreen import lockdowntls
    from phonyscreen.config import load_config, update_config

    lockdowntls.install()  # standalone runs too (--userspace-wifi): over the network, only the paired iPhone
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--height", type=int, default=0, help="phone height in pixels (default: remembered, or ~85%% of screen)")
    parser.add_argument(
        "--rsd", nargs=2, metavar=("HOST", "PORT"),
        help="use this tunnel instead of tunneld (the --rsd HOST PORT printed by `lockdown start-tunnel`)",
    )
    parser.add_argument("--stats", action="store_true", help="show the stats overlay at start (Settings > About > Show stats)")
    parser.add_argument("--userspace", action="store_true",
                        help="connect over pymobiledevice3's in-process tunnel (no admin rights; for development)")
    parser.add_argument("--userspace-wifi", metavar="IP", help=argparse.SUPPRESS)  # dev: in-process tunnel over Wi-Fi
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--lab", action="store_true", help=argparse.SUPPRESS)  # gesture lab (launcher: gesturelab)
    args = parser.parse_args(argv)
    logsetup.setup(args.verbose, role="viewer")  # usually done by the launcher already; then this only adds -v

    winwindow.make_dpi_aware()  # real pixels, not Windows-scaled blur (usually done by the launcher already)

    cfg = load_config()
    # the shortcut keys changed in v0.6 (shortcuts.py): say so once to someone who used the old ones
    keys_note = not cfg.get("keys_note_shown")
    if keys_note and not cfg.get("udid"):  # a first run: nothing to unlearn
        update_config(keys_note_shown=True)
        keys_note = False
    tips_on = not cfg.get("tips_shown")  # the first session's tips (v0.6 R22), until "Got it" or ×
    tips_hits: dict[str, pygame.Rect] = {}
    mini = bool(cfg.get("mini")) and not args.height  # closed in mini mode: open in it again
    normal_pos = saved_position(cfg.get("window_pos"))  # where the full-size window goes
    mini_pos = saved_position(cfg.get("mini_pos"))  # where mini mode goes (None: bottom-right corner)
    pos = mini_pos if mini else normal_pos
    if pos is not None:
        os.environ["SDL_VIDEO_WINDOW_POS"] = f"{pos[0]},{pos[1]}"
    os.environ.setdefault("SDL_TOUCH_MOUSE_EVENTS", "0")  # touchscreen handled as real fingers
    winwindow.sdl_click_through()  # the first click on the inactive window counts (a button, a tap)

    pygame.init()
    pygame.mixer.quit()  # (pygame.init opens the sound device for its mixer, which we never use: audio.py plays through SDL itself)
    style.reset()
    info = pygame.display.Info()
    screen_wh = (info.current_w if info.current_w > 0 else 1920, info.current_h if info.current_h > 0 else 1080)
    settings = load_settings(cfg.get("settings"))
    style.set_theme(style.resolve(settings.get("theme")))
    _OVERLAYS.clear()
    if args.lab:
        lab.start(settings)
    if sys.platform == "win32" and not getattr(sys, "frozen", False):
        # A taskbar button of our own with our icon (else it joins Python's): the minimize animation
        # finds it. Not for the .exe: it already has our icon, and its pinned shortcut must match it.
        with contextlib.suppress(Exception):
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Froglead.PhonyScreen")
    # A first window to learn the monitor (DPI, work area), then the real size
    screen = pygame.display.set_mode((400, 800), pygame.NOFRAME)
    pygame.display.set_caption("PhonyScreen")
    with contextlib.suppress(Exception):
        pygame.display.set_icon(app_icon(64))
    hwnd: Optional[int] = None
    with contextlib.suppress(Exception):
        hwnd = pygame.display.get_wm_info()["window"]
    ui = winwindow.ui_scale(hwnd)

    def room() -> tuple[int, int, Optional[int]]:
        """(phone heights that fit, the phone's full height in px, Actual size) on the window's monitor."""
        wa = winwindow.work_area(hwnd, screen_wh)
        work_h = wa[3] - wa[1]
        bz_guess = bezel_width(int(work_h * 0.33), work_h)
        avail = sizing.available(work_h, chrome.origin_y(ui), bz_guess)
        g = box.get("mirror").frame_geometry if box.get("mirror") is not None else None
        content_h = int(g[3]) if g else models.display()[1]
        return avail, content_h, sizing.actual_height(winwindow.raw_dpi(hwnd), models.display())

    def size_from_settings() -> int:
        avail, content_h, actual = room()
        return sizing.target_height(str(settings.get("size_mode", "")), float(settings["size"]), content_h, avail, actual)

    def mini_size() -> int:
        wa = winwindow.work_area(hwnd, screen_wh)
        return sizing.mini_height(wa[3] - wa[1], room()[0], ui, float(settings.get("mini_size", sizing.MINI_SHARE)))

    def wanted_height() -> int:
        """The phone height for the current mode: mini mode's, or the size setting's."""
        return mini_size() if mini else size_from_settings()

    def on_top_now() -> bool:
        return mini or bool(settings["on_top"])

    box: dict[str, Any] = {}
    target_h = args.height or (mini_size() if mini else max(sizing.min_height(ui), size_from_settings()))
    placeholder = (int(target_h * 0.46), target_h)
    bz = bezel_width(*placeholder)  # the frame around the screen; the picture sits at (bz, y0 + bz)
    lay = chrome.compute(placeholder, bz, ui, mini=mini)
    set_phone_origin_y(lay.y0)
    y0 = lay.y0
    win_size = lay.size
    screen = pygame.display.set_mode(win_size, pygame.NOFRAME)
    apply_window_shape(lay)
    set_always_on_top(on_top_now())
    with contextlib.suppress(Exception):  # drops from Explorer, although we run as admin
        winwindow.allow_drops(pygame.display.get_wm_info()["window"])
    minimizer = minimize.Minimizer(str(settings.get("tray_effect", "off")))
    waiter = winwindow.EventWaiter()  # the loop's wait for events (optimizations, 2026-12-11)
    minimizer.attach(hwnd)  # Windows' own minimize animation
    if minimize.use_gpu():  # the animations' GPU devices (~0.1 s), before the first one needs them
        threading.Thread(target=minimize.gpuanim.warm, name="gpu-warm", daemon=True).start()

    box.update({"status": "Connecting...", "userspace": args.userspace, "target_h": target_h,
                "userspace_wifi": args.userspace_wifi})
    ready = threading.Event()
    rsd_addr = (args.rsd[0], int(args.rsd[1])) if args.rsd else None
    backend = threading.Thread(
        target=run_backend, args=(box, target_h, ready, rsd_addr, prepare), daemon=True, name="backend"
    )
    backend.start()

    show_stats = args.stats or bool(settings["stats"])
    settings_on = False
    photos_on = False  # the Photos panel (v0.3) sits where Settings does; one of the two at a time
    last_clip_seq = 0
    last_image_seq = 0
    drop_paths: list[str] = []
    last_clip_seqno = -1  # Windows' clipboard counter when we last read or wrote it
    last_synced_clip: Optional[str] = None
    last_seq = -1
    got_picture = False  # until the first frame, the connecting screen shows (with a spinner)
    bright: Optional[tuple] = None  # last frame with the screen on, shown while locked
    disp = placeholder  # size of the phone picture as shown
    rot_flip = False  # Rotate in the "⋯" menu: portrait <-> landscape
    rot_shown = 0
    pressed_keysyms: dict[int, int] = {}
    typed = TypedText()  # KEYDOWN and TEXTINPUT both carry a typed character: send it once
    touch_down = False  # a mouse button holds a finger on the phone
    vol_hud: Optional[tuple[float, float]] = None  # PhonyScreen's volume level shown over the picture, until
    touch_button = 1  # which one: 1, or 3 for right-click's touch and hold
    hold_t0 = 0.0  # when right-click's finger went down (it stays at least LONG_PRESS)
    fail_hits: dict[str, pygame.Rect] = {}  # the "Couldn't connect" screen's buttons (window coordinates)
    mouse_home = tc.HomeSwipe()
    keypad_on = False
    keypad_last = 0.0
    keypad_digits = 0
    bar = chrome.BarState()
    spanel = setpanel.SettingsPanel()
    ppanel = photopanel.PhotoPanel()

    def photo_provider() -> Optional[tuple[asyncio.AbstractEventLoop, Any]]:
        m = box.get("mirror")
        loop, rsd = getattr(m, "_loop", None), getattr(m, "_rsd", None)
        if m is None or loop is None or rsd is None or loop.is_closed():
            return None
        return loop, rsd

    photo_lib: Optional[photos.Library] = None  # made the first time the Photos panel opens
    photo_thumbs: Optional[photos.Thumbs] = None
    photo_saver: Optional[photos.Saver] = None
    photo_drags: list[dragout.Drag] = []
    photo_cache: dict[str, Any] = {}
    qr = qrscan.QrScanner()
    qr_hits: dict[str, pygame.Rect] = {}  # the chip's parts in window pixels, as last drawn
    qr_dismissed: Optional[str] = None  # the code whose chip was closed: not shown again until it goes away
    qr_seen_version = -1
    apps_on = False  # the app search box over the phone (v0.3)
    app_list: Optional[appsearch.AppList] = None
    asearch = appsearch.AppSearch()
    recent_apps: list[str] = [str(b) for b in (cfg.get("recent_apps") or [])][:appsearch.RECENT]
    apps_swallow_space = 0.0  # Ctrl+Space can also type a space: not into the box

    def photo_versions() -> tuple:
        return (photo_lib.version if photo_lib else 0, photo_thumbs.version if photo_thumbs else 0,
                photo_saver.done if photo_saver else 0)
    menu_on = False
    menu_hover: Optional[str] = None
    panel_cache: dict[str, Any] = {}
    toast: Optional[tuple[str, float]] = None  # (message, until)
    upd = updater.Updater(on_quit=lambda: pygame.event.post(pygame.event.Event(pygame.QUIT)))
    upd_auto_at = time.perf_counter() + 20.0  # first automatic check: a little after the start
    upd_marked = False
    upd_seen: tuple = ()
    upd_result_at = 0.0  # look again for an update's result once the helper heard from us

    def update_result_toast() -> Optional[tuple[str, float]]:
        """What the last update did (once): after it, or after a rollback."""
        with contextlib.suppress(Exception):
            res = updater.take_result()
            if res:
                logger.info("update result: %s", res)
                ver, prev = res.get("version", ""), res.get("previous", "")
                if res["phase"] == "done":
                    return (f"Updated to PhonyScreen {ver}", time.perf_counter() + 6.0)
                return (f"PhonyScreen {ver} didn't start, so {prev} is back. Details in the log.",
                        time.perf_counter() + 10.0)
        return None

    toast = update_result_toast() or toast
    flash_until = 0.0  # screenshot flash
    panel_shift = 0  # how far the window moved left so the open panel fits the monitor
    place_mini = mini and mini_pos is None  # put the mini window in the corner once it has its size
    mini_corner = cfg.get("mini_corner") if cfg.get("mini_corner") in CORNERS else "br"  # where mini mode snaps to
    scroll, pinch, fingers = ScrollGesture(touchpad_up_sign()), PinchGesture(), FingerTracker()
    wheel = tc.WheelScroll()
    geom: dict[str, Any] = {"disp": disp, "bz": bz, "hwnd": None, "blocked": True}  # read by the touchpad thread

    def pad_context() -> Optional[tc.PadContext]:
        m, g = box.get("mirror"), geom
        if m is None or g["blocked"]:
            return None
        pos = DEV.get("pad_pointer") or pointer_in_window(g["hwnd"])
        if pos is None:
            return None
        d, b = g["disp"], g["bz"]
        inside = b <= pos[0] < b + d[0] and y0 + b <= pos[1] < y0 + b + d[1]
        pointer = window_to_picture(pos, d, b) if inside else None
        gain = d[1] * PAD_SCREENS * scroll_gain(settings) / pad.size_mm[1]
        return tc.PadContext(tc.Screen(d[0], d[1], phone_pt_per_px(m, d)), pointer, in_pad_home_zone(pos, d, b), gain)

    def pad_post(e: tuple) -> None:
        m = box.get("mirror")
        if m is None:
            return
        if e[0] == "home":
            logger.info("touchpad swipe up on the bottom frame -> Home")
            lab.rec("decide", what="home", src="pad")
            m.post_input("button", HOME_BUTTON)
        elif e[0] == "app_switcher":
            logger.info("touchpad swipe up on the bottom frame and hold -> App Switcher")
            lab.rec("decide", what="app_switcher", src="pad")
            m.post_input("app_switcher")
        else:
            m.post_input(*e)

    pad = PadBridge(pad_context, pad_post, natural=touchpad_up_sign() < 0)
    DEV["pad"] = pad.on_report
    pad_reader = None
    if sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_RAW_TOUCHPAD"):
        with contextlib.suppress(Exception):
            from phonyscreen.padraw import TouchpadReader

            pad_reader = TouchpadReader(pad.on_report)
            if not pad_reader.start():
                pad_reader = None
    autostart_state = {"busy": False, "error": ""}  # Settings > Window > Start PhonyScreen when you log in
    old_hits: dict[str, pygame.Rect] = {}  # the older-copy card's buttons, as last drawn

    def autostart_check() -> None:
        from phonyscreen import autostart

        settings["autostart"] = autostart.sync(previous=bool(settings.get("autostart")))
        with contextlib.suppress(Exception):
            pygame.event.post(pygame.event.Event(NEWFRAME))

    def old_copies_check() -> None:
        """The packaged app: shortcuts to this copy, and an earlier copy on disk offered for removal (v0.3)."""
        from phonyscreen import oldcopies

        here = oldcopies.current_dir()
        if here is None:
            return
        try:
            cfg_ = load_config()
            dirs = oldcopies.remember(cfg_, here)
            versions = oldcopies.record_version(cfg_, here, __version__)
            update_config(install_dirs=dirs, install_versions=versions)
            targets = oldcopies.shortcut_targets()
            exe = os.path.normcase(str(here / oldcopies.EXE))
            if any(os.path.normcase(t) != exe for t in targets):
                from phonyscreen import launcher

                logger.info("old copies: the shortcuts started %s; pointing them here", ", ".join(targets))
                launcher.create_shortcuts()
            from phonyscreen import install

            if install.is_installed(here):
                install.remove_setup_dir()
                moved = cfg_.get("remove_after_install")
                if moved:
                    remove_moved_copy(Path(moved), here)
            elif upd.can_move and cfg_.get("udid") and not cfg_.get("install_offered"):
                box["offer_install"] = True
                pygame.event.post(pygame.event.Event(NEWFRAME))
            from phonyscreen import launcher as _launcher

            found = oldcopies.candidates(here, dirs[1:], targets, cfg_.get("kept_copies") or [], __version__, versions,
                                         admin=_launcher.is_admin())
            if found:
                logger.info("old copies: an earlier copy is in %s", found[0])
                box["old_copy"] = found[0]
                pygame.event.post(pygame.event.Event(NEWFRAME))
        except Exception as e:  # noqa: BLE001 - only a convenience
            logger.warning("old copies: check failed: %s", describe(e) or type(e).__name__)

    def remove_moved_copy(folder: Path, here: Path) -> None:
        """The zip copy this installed copy replaced (it asked for that): remove its folder. It may still be
        closing (the takeover waits for it), so a few tries."""
        from phonyscreen import oldcopies

        why: Optional[str] = None
        if os.path.normcase(str(folder)) != os.path.normcase(str(here)) and oldcopies.looks_like_app(folder):
            for _ in range(6):
                why = oldcopies.remove(folder, here)
                if why is None:
                    box["toast"] = "PhonyScreen is installed. The zip copy is removed."
                    break
                time.sleep(5.0)
            if why is not None:
                logger.warning("install: couldn't remove the zip copy in %s: %s", folder, why)
        update_config(remove_after_install=None)
        with contextlib.suppress(Exception):
            pygame.event.post(pygame.event.Event(NEWFRAME))

    def install_app() -> None:
        """A zip copy: install PhonyScreen with the latest signed setup (Settings > About, or the offer card)."""
        here = Path(sys.executable).resolve().parent
        from phonyscreen import install

        def before_start() -> None:
            target = install.program_files()
            if target is None or os.path.normcase(str(target / "PhonyScreen")) != os.path.normcase(str(here)):
                update_config(remove_after_install=str(here))  # the installed copy removes this folder

        update_config(install_offered=True)
        upd.move_to_install(before_start)

    def autostart_toggle() -> None:
        from phonyscreen import autostart

        want = not settings["autostart"]
        autostart_state.update(busy=True, error="")

        def work() -> None:
            try:
                err = autostart.enable() if want else autostart.disable()
            except Exception as e:  # never let the window loop see it
                err = f"Something went wrong: {e}"
            if not err:
                settings["autostart"] = want
                with contextlib.suppress(Exception):
                    update_config(settings=settings)
            autostart_state.update(busy=False, error=err or "")
            with contextlib.suppress(Exception):
                pygame.event.post(pygame.event.Event(NEWFRAME))

        threading.Thread(target=work, daemon=True, name="autostart").start()

    def autostart_hint() -> str:
        from phonyscreen import autostart

        if autostart_state["busy"]:
            return "Setting it up…"
        if autostart_state["error"]:
            return autostart_state["error"]
        why = None if settings["autostart"] else autostart.unavailable_reason()
        return why or "No admin prompt."

    if sys.platform == "win32":
        threading.Thread(target=autostart_check, daemon=True, name="autostart-check").start()
    if getattr(sys, "frozen", False):
        threading.Thread(target=old_copies_check, daemon=True, name="old-copies").start()
    tray = None  # the tray icon and the Win + Shift + I hotkey (tray.py)
    quit_for = ""  # why the window closes, when it isn't the user quitting ("setup"): no Lock then
    session_watch = None  # Windows locking (session.py): "Lock the iPhone when Windows locks"
    if sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_SESSION"):
        with contextlib.suppress(Exception):
            from phonyscreen import session as sessionmod

            def session_change(change: str) -> None:
                with contextlib.suppress(Exception):
                    pygame.event.post(pygame.event.Event(SESSION_EVENT, change=change))

            session_watch = sessionmod.SessionWatcher(session_change)
            if not session_watch.start():
                session_watch = None
    window_hidden = False  # hidden in the tray
    focus = {"on": False, "lost_t": -1e9}  # whether the window had the focus just before a tray click
    if sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_TRAY"):
        with contextlib.suppress(Exception):
            from phonyscreen import tray as traymod

            def tray_event(action: str) -> None:
                with contextlib.suppress(Exception):
                    pygame.event.post(pygame.event.Event(TRAY_EVENT, action=action))

            tray = traymod.Tray(tray_event, lambda: (not window_hidden and winwindow.is_on_screen(hwnd), mini))
            if not tray.start():
                logger.info("no tray icon: the close button quits")

    # iPhone notifications and calls over Bluetooth (v0.4): from start to quit, also while hidden in the tray
    # and with "Pause while hidden" on (the link is separate from the tunnel and the streams)
    from phonyscreen import ancs as ancsmod
    from phonyscreen import notify as notifymod

    notify_q: queue.Queue = queue.Queue()

    def notify_post(kind: str, value: Any) -> None:  # any thread
        notify_q.put((kind, value))
        with contextlib.suppress(Exception):
            pygame.event.post(pygame.event.Event(NEWFRAME))

    def make_toaster() -> Any:  # the silent copies in Windows' list (toasts.py)
        from phonyscreen import toasts

        return toasts.Toaster(lambda key, action: notify_post("toast", (key, action)))

    from phonyscreen import appicons

    # the apps' icons on disk (polish pass, 2026-12-11), fetched over the mirror's connection
    app_icons = appicons.IconCache(photo_provider, on_new=lambda app_id: notify_post("icon", app_id))
    pending_open: dict[str, Any] = {}  # a clicked notification's app, waiting for the phone to be unlocked

    def open_from_notification(app_id: str) -> None:
        """A click on a notification: its app opens on the phone, as a tap on the notification there
        would (ANCS can't open the notification itself: the app opens where it was). A sleeping or locked
        phone opens it once unlocked (within ``OPEN_WAIT``)."""
        if photo_provider() is None:
            box["toast"] = "Not connected to the iPhone"
            return
        if is_idle(box.get("mirror")):
            pending_open.update(app=app_id, until=time.monotonic() + OPEN_WAIT)
            logger.info("notifications: the app opens once the iPhone is unlocked")
            return
        pending_open.clear()
        logger.info("notifications: opening the app on the phone")  # (no app names in the log)
        fut = appsearch.open_on_phone(photo_provider, app_id)

        def done(f: Any) -> None:
            e = f.exception()
            if e is not None:
                logger.info("notifications: the app didn't open (%s)", describe(e) or type(e).__name__)
                box["toast"] = "Couldn't open it on the iPhone"
                with contextlib.suppress(Exception):
                    pygame.event.post(pygame.event.Event(NEWFRAME))

        fut.add_done_callback(done)

    link: Optional[ancsmod.AncsLink] = None
    center = notifymod.NotificationCenter(
        settings, dict(load_config().get("notify_apps") or {}),
        perform=lambda uid, positive: link.perform(uid, positive) if link is not None else None,
        open_window=lambda: pygame.event.post(pygame.event.Event(TRAY_EVENT, action="show")),
        save_apps=lambda apps: update_config(notify_apps=apps),
        ask_app_name=lambda app_id: link.ask_app_name(app_id) if link is not None else None,
        toaster_factory=make_toaster, icons=app_icons, open_app=open_from_notification)
    if sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_ANCS"):
        try:
            link = ancsmod.AncsLink(lambda kind, value: notify_post("link", (kind, value)))
            link.start()
        except Exception:  # noqa: BLE001 - the mirror works without it
            logger.exception("notifications over Bluetooth didn't start")
            link = None
            center.status = "unavailable"
    else:
        center.status = "unavailable"

    phone_link_seen = {"t": -1e9, "on": False}

    def phone_link_running() -> bool:
        """Phone Link shows the same notifications (Settings > Notifications says so); looked up every 10 s."""
        now = time.monotonic()
        if now - phone_link_seen["t"] > 10.0:
            phone_link_seen.update(t=now, on=ancsmod.phone_link_running())
        return bool(phone_link_seen["on"])

    def window_front() -> bool:
        return bool(not window_hidden and focus["on"] and winwindow.is_on_screen(hwnd))

    def update_cards() -> None:
        """PhonyScreen's own cards in the screen's corner."""
        items = center.cards()
        win = box.get("cards_win")
        if not items:
            if win is not None:  # the last ones slide out
                win.show_cards([], 0, 0, 0, 0, animate=minimize.animations_enabled())
            return
        if win is None:
            from phonyscreen import cardwin

            win = cardwin.CardWindow(lambda kind, target: notify_post("cards", (kind, target)))
            if not win.start():
                logger.warning("notifications: no card window")
                return
            box["cards_win"] = win
        ui_c = winwindow.ui_scale(hwnd) if hwnd else 1.0
        cards = notifymod.render_card_list(items, ui_c, center.hover, icon=app_icons.surface, unfolded=center.unfolded)
        if not cards:
            win.hide()
            return
        x, y, area_h = notifymod.card_area(cards[0][1].get_size(), winwindow.work_area(hwnd), ui_c,
                                           settings["notify_corner"])
        # slide room: to the work area's right edge, so a card never slides onto the next monitor
        win.show_cards(cards, x, y, round(notifymod.CARD_MARGIN * ui_c), max(1, round(notifymod.CARD_GAP * ui_c)),
                       animate=minimize.animations_enabled(), area_h=area_h)

    def notify_pump() -> None:
        while True:
            try:
                kind, value = notify_q.get_nowait()
            except queue.Empty:
                break
            try:
                if kind == "link":
                    k, v = value
                    center.on_link(k, v, front=window_front(),
                                   quiet=k == "note" and not notifymod.windows_accepts_notifications())
                elif kind == "toast":  # a click on a copy in Windows' list
                    center.press(*value)
                elif kind == "icon":  # an app's icon has arrived (appicons.py)
                    center.icon_ready(value)
                elif kind == "cards":
                    ev_kind, target = value
                    if ev_kind == "click" and target:
                        action, _, key = target.partition(":")
                        center.press(key, action)
                    elif ev_kind in ("hover", "leave"):
                        center.set_hover(target)
            except Exception:  # noqa: BLE001 - never stop the window over a notification
                logger.exception("notifications: handling an event failed")
        app_icons.retry()  # icons wanted while the phone wasn't connected
        if pending_open and (time.monotonic() > pending_open["until"] or not is_idle(box.get("mirror"))):
            app_id = pending_open.pop("app")
            if time.monotonic() <= pending_open.pop("until"):
                open_from_notification(app_id)
        if center.tick():
            try:
                update_cards()
            except Exception:  # noqa: BLE001 - never stop the window over a card
                logger.exception("notifications: couldn't draw the cards")
    bezel = BezelDrag()  # presses on the frame around the screen
    system = SystemSwipe()  # drags from the frame below the screen: Home / App Switcher, no touches

    def to_fb(pos: tuple[int, int], snap: bool = False) -> tuple[int, int]:
        x, y = window_to_picture(pos, disp, bz)
        if snap:
            x, y = snap_to_edges(x, y, disp[0], disp[1])
        return x, y

    def relayout(force: bool = False) -> None:
        """Window size and shape for the current picture size, orientation and panel."""
        nonlocal lay, y0, win_size, screen, panel_shift, place_mini
        new = chrome.compute(disp, bz, ui, settings_on or photos_on, mini=mini)
        opening, closing = new.panel is not None and lay.panel is None, new.panel is None and lay.panel is not None
        if not force and new.size == win_size and new.y0 == lay.y0 and new.disp == lay.disp and not (opening or closing):
            lay = new
            return
        lay = new
        set_phone_origin_y(lay.y0)
        y0 = lay.y0
        if lay.size != win_size:
            win_size = lay.size
            screen = pygame.display.set_mode(win_size, pygame.NOFRAME)
        apply_window_shape(lay)
        set_always_on_top(on_top_now())
        minimizer.attach(hwnd)
        wr, wa = winwindow.window_rect(hwnd), winwindow.work_area(hwnd, screen_wh)
        if mini and wr is not None and settings["mini_snap"]:  # in its corner at any size (the window grows from its top-left)
            winwindow.move_window(hwnd, *corner_position(mini_corner, lay.size, wa, px_ui(16)))
        elif place_mini and mini and wr is not None and (box.get("mirror") is None or max(disp) <= target_h + 2):
            place_mini = False  # at its mini size now: the bottom-right corner of the monitor
            winwindow.move_window(hwnd, *corner_position("br", lay.size, wa, px_ui(16)))
        if opening and wr is not None:  # keep the panel on the monitor
            over = min(wr[2] - wa[2], wr[0] - wa[0])
            if over > 0:
                panel_shift = over
                winwindow.move_window(hwnd, wr[0] - over, wr[1])
        elif closing and panel_shift and wr is not None:
            winwindow.move_window(hwnd, wr[0] + panel_shift, wr[1])
            panel_shift = 0

    def predicted_disp(m: Any, rot: int) -> Optional[tuple[int, int]]:
        """The picture size the decoder makes for the current target height (rotated as shown)."""
        g = getattr(m, "frame_geometry", None)
        if not g:
            return None
        _ow, _oh, vw, vh, _sharp = sizing.plan(*g, int(m.target_height))
        return (vh, vw) if rot in (90, 270) else (vw, vh)

    def set_target(h: int) -> None:
        """New phone height: the decoder rescales (no stream restart); the window follows."""
        nonlocal target_h
        avail, _content_h, _actual = room()
        floor = min(avail, round(sizing.MINI_MIN * max(1.0, ui))) if mini else sizing.min_height(ui)
        target_h = max(floor, min(avail, int(h)))
        box["target_h"] = target_h
        m = box.get("mirror")
        if m is not None:
            m.target_height = target_h

    def fit_on_monitor() -> None:
        """Move the window back inside its monitor's work area if it sticks out (its top-left first)."""
        wr = winwindow.window_rect(hwnd)
        if wr is None or wr[0] < -30000 or (mini and settings["mini_snap"]):  # (mini mode keeps its corner itself)
            return
        wa = winwindow.work_area(hwnd, screen_wh)
        w, h = wr[2] - wr[0], wr[3] - wr[1]
        x = max(wa[0], min(wr[0], wa[2] - w))
        y = max(wa[1], min(wr[1], wa[3] - h))
        if (x, y) != (wr[0], wr[1]):
            winwindow.move_window(hwnd, x, y)

    def refit_to_monitor(work: tuple[int, int, int, int]) -> None:
        """The window is on another monitor (same scaling) or its work area changed: the size preset (or
        mini mode's share) is taken again for this monitor, with the resize morph, and the window kept on it."""
        want = wanted_height()
        if want != target_h:
            logger.info("another monitor's area (%dx%d): phone %d px -> %d px", work[2] - work[0], work[3] - work[1],
                        target_h, want)
            begin_resize_morph()
            set_target(want)
            end_resize()
        fit_on_monitor()

    def shaped_snapshot() -> pygame.Surface:
        """The window as it looks now, cut to its shape (for the minimize animation)."""
        surf = pygame.Surface(screen.get_size(), pygame.SRCALPHA)
        surf.blit(screen, (0, 0))
        mask = pygame.Surface(screen.get_size(), pygame.SRCALPHA)
        for x, y, w, h, d in chrome.shape_rects(lay, screen_radius(*disp)):
            mask.blit(style.round_rect(w, h, d / 2, (255, 255, 255)), (x, y))
        surf.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
        return surf

    DEV["snapshot"] = shaped_snapshot  # the test driver's window pictures (README screenshots)

    def morph_parts() -> dict:
        """The window's parts for the resize morph (morphplan: each moves on its own)."""
        return {"frame": tuple(lay.frame), "bar": tuple(lay.bar), "rot": rot_shown,
                "panel": tuple(lay.panel) if lay.panel is not None else None, "panel_radius": chrome.px(44, lay.ui) / 2}

    def adopt_disp(new_disp: tuple[int, int], rot: int) -> None:
        """The window takes a new picture size / orientation (touch mapping, frame, layout)."""
        nonlocal disp, rot_shown, remap, bz
        m = box.get("mirror")
        disp, rot_shown, remap = new_disp, rot, False
        signed = -90 if rot == 270 else rot
        if m is not None:
            m.display_map = (disp[0], disp[1], signed)
            m._fb_width, m._fb_height, m._fb_rotation = disp[0], disp[1], signed
        bz = bezel_width(*disp)
        relayout(force=True)
        if lab.REC is not None:
            lab.rec("display", disp=disp, rot=rot, win=win_size, bezel=bz, dpi=lab.window_dpi(),
                    phone=getattr(m, "_display_size", None))

    def begin_resize_morph() -> None:
        """Before a size preset, mini mode or Rotate changes the window (owner 2026-12-10: smooth, not
        instant): its picture goes into an overlay; ``end_resize`` takes the new size at once, and the
        morph plays after the next drawn frame (minimize.Minimizer.finish_morph)."""
        if not window_hidden and not minimizer.morphing and winwindow.is_shown(hwnd):
            if minimizer.begin_morph(hwnd, winwindow.window_rect(hwnd), shaped_snapshot, morph_parts()):
                box["morph_t"] = time.perf_counter()

    def end_resize() -> None:
        """The window takes the size it is going to have now (not when the decoder's next frame comes)."""
        m = box.get("mirror")
        if m is None:
            return
        rot = shown_rotation(getattr(m, "_rotation", 0), rot_flip)
        new = predicted_disp(m, rot)
        if new is not None and (new != disp or rot != rot_shown):
            adopt_disp(new, rot)

    def px_ui(v: float) -> int:
        return max(1, round(v * ui))

    def in_phone(pos: tuple[int, int]) -> bool:
        """Over the phone (screen or frame)?"""
        return lay.frame.collidepoint(pos)

    def keypad_hit(pos: tuple[int, int]) -> Optional[str]:
        if not keypad_on:
            return None
        panel, keys = keypad_layout(*disp)
        p = (pos[0] - bz, pos[1] - y0 - bz)
        for label, r in keys.items():
            if r.collidepoint(p):
                return label
        return "panel" if panel.collidepoint(p) else None

    shown_mirror: Optional[LeanMirror] = None  # the connection whose frames are on screen
    last_slot: Optional[tuple] = None  # the last frame, shown blurred while reconnecting
    remap = False  # a new connection: give it the picture size for touch mapping
    passcode_swipe_t = 0.0  # when we last swiped up to the passcode screen
    black_since: Optional[float] = None  # when the stream started sending only black frames
    black_sound = BlackWithSound()  # a protected video: black picture, sound playing
    protected = False  # its note shows
    blur_cache: dict[str, Any] = {}
    stream_stopped = False  # no video for a while (wake() restarts it)
    screen_off = False  # the phone says its screen is off (or only the always-on lock screen shows)

    def is_idle(m: Optional[LeanMirror]) -> bool:
        """Show the locked-phone view? Screen off per the phone, or (if it doesn't say) the video
        stopped or only sends black frames."""
        nonlocal stream_stopped, screen_off
        if m is None or "error" in box:
            return False
        if m.camera_paused or getattr(m, "tray_paused", False):  # no video on purpose
            stream_stopped = screen_off = False
            return False
        now = time.perf_counter()
        quiet = now - m.last_feed_t
        if m.backlight is not None:
            # "activeOn" / "activeDimmed" (idle dimming before auto-lock): in use. "inactiveOn" (always-on
            # lock screen) / "off": asleep.
            screen_off = not m.backlight.startswith("active")
            still = getattr(m, "still_screen", None)  # a still screen keeps its last picture, not "Waiting"
            stream_stopped = quiet > (IDLE_SECONDS if screen_off else WAIT_SECONDS) and not (still and still(now))
            return screen_off or stream_stopped
        screen_off = False
        stream_stopped = quiet > IDLE_SECONDS
        return stream_stopped or (black_since is not None and time.perf_counter() - black_since > BLACK_SECONDS)

    running = True
    dpi_checked = 0.0
    seen_work = winwindow.work_area(hwnd, screen_wh)  # the monitor's area the size was fitted to
    size_fix = False
    while running:
        busy = scroll.active or pinch.active or wheel.active or pad.gesture.active or (box.get("mirror") and box["mirror"].phone_clip
                                                                and box["mirror"].phone_clip[0] != last_clip_seq)
        busy = busy or (not got_picture and "error" not in box) or "reconnecting" in box  # keep the spinner turning
        recording = box.get("mirror") is not None and box["mirror"].recorder is not None
        busy = busy or recording or toast is not None or time.perf_counter() < flash_until or vol_hud is not None
        busy = busy or upd.phase in ("checking", "downloading", "installing")
        busy = busy or apps_on  # the caret blinks
        if photos_on:  # thumbnails arriving, a scan or a save under way: keep the panel moving
            busy = busy or photo_cache.get("seen") != photo_versions() or (photo_lib is not None and photo_lib.state == "scanning")                 or (photo_saver is not None and not photo_saver.finished)
        events = waiter.wait(30 if busy else 250)  # (winwindow.EventWaiter: no 1 ms polling)
        notify_pump()
        now = time.perf_counter()
        redraw = False
        mirror: Optional[LeanMirror] = box.get("mirror")
        DEV["mirror"] = mirror
        if minimizer.morphing and now - box.get("morph_t", now) > 1.0:  # never left invisible
            minimizer.finish_morph(hwnd, None, shaped_snapshot)
        if minimizer.morphing:
            redraw = True
        idle = is_idle(mirror)
        if upd_result_at and now >= upd_result_at:
            upd_result_at = 0.0
            toast = update_result_toast() or toast
            redraw = True
        if (upd.phase, int(upd.progress * 100), upd.message, upd.dismissed) != upd_seen:  # the notice changed
            upd_seen = (upd.phase, int(upd.progress * 100), upd.message, upd.dismissed)
            redraw = True
        if settings["auto_update"] and now >= upd_auto_at:  # about once a day (also across restarts)
            upd_auto_at = now + 3600.0
            last = float(load_config().get("update_checked") or 0)
            if time.time() - last >= updater.CHECK_EVERY:
                upd.check()
                update_config(update_checked=time.time())
        def tray_state() -> tuple[str, str]:
            """The tray icon's look and tooltip (v0.6 R5): connected / asleep or paused / not connected."""
            m = mirror
            mode = getattr(prepare, "mode", None) or ("wifi" if args.userspace_wifi else "usb" if args.userspace else None)
            paused = ("camera in use" if getattr(m, "camera_paused", False) else
                      "paused" if getattr(m, "tray_paused", False) else "") if m is not None else ""
            backlight = getattr(m, "backlight", None) or ""
            return traymod.state_and_tip(
                connected=m is not None and not m.status, asleep=bool(backlight) and not backlight.startswith("active"),
                paused=paused, failed="error" in box, reconnecting="reconnecting" in box,
                model=models.model_name(getattr(getattr(m, "_rsd", None), "product_type", None)) if m is not None else "",
                mode={"usb": "USB", "wifi": "Wi-Fi"}.get(str(mode), "") if mode else "",
                battery=getattr(m, "battery", None) if m is not None else None)

        if now - dpi_checked >= 0.5:  # moved to a monitor with other scaling, or the setting changed
            dpi_checked = now
            if tray is not None and tray.ok and hasattr(tray, "set_state"):
                tray.set_state(*tray_state())
            if style.set_theme(style.resolve(settings.get("theme"))):  # Windows switched between light and dark
                logger.info("theme: %s", style.theme)
                _OVERLAYS.clear()
                redraw = True
            if on_top_now() and winwindow.is_topmost(hwnd) is False:  # something took it away (a resize)
                set_always_on_top(True)
            new_ui = winwindow.ui_scale(hwnd)
            work_now = winwindow.work_area(hwnd, screen_wh)
            if abs(new_ui - ui) > 0.01:
                logger.info("Windows scaling here: %d %% (was %d %%): redrawing at the new size", round(new_ui * 100),
                            round(ui * 100))
                ui = new_ui
                seen_work = work_now
                set_target(wanted_height())  # the size presets (and mini mode) are shares of this monitor
                relayout(force=True)
                fit_on_monitor()
                redraw = True
            else:  # SDL resizes the window to Windows' suggestion on a DPI change, without telling us
                size_fix = True
                if work_now != seen_work and not window_hidden and winwindow.is_shown(hwnd):
                    # another monitor with the same scaling (owner 2026-12-11: moved to a smaller screen, the
                    # phone kept its size and ran under the taskbar), or this one's resolution / taskbar changed
                    seen_work = work_now
                    refit_to_monitor(work_now)
        if size_fix:  # resized from outside (Windows' suggested size on a DPI change): back to ours
            size_fix = False
            wr = winwindow.window_rect(hwnd)
            if wr is not None and wr[0] > -30000 and (wr[2] - wr[0], wr[3] - wr[1]) != win_size:
                win_size = (0, 0)
                relayout(force=True)
                redraw = True

        def press_key(keysym: int) -> None:
            mirror.post_input("key", True, keysym)  # type: ignore[union-attr]
            mirror.post_input("key", False, keysym)  # type: ignore[union-attr]

        def wake() -> None:
            nonlocal keypad_on, keypad_last, keypad_digits
            nonlocal passcode_swipe_t
            mirror.post_input("button", vs._BTN_HOME)  # type: ignore[union-attr]
            if stream_stopped:  # video ended while asleep: start it again once the screen is on
                mirror.request_restart("wake", delay=1.0)  # type: ignore[union-attr]
            # Face ID waits on the lock screen; swipe up so the passcode screen is ready for the keypad
            # (if Face ID unlocks first, the same swipe just opens the Home Screen)
            mirror.post_input("swipe_up", 0.9)  # type: ignore[union-attr]
            passcode_swipe_t = now
            keypad_on, keypad_last, keypad_digits = True, now, 0

        def system_decide(what: Optional[str], src: str) -> None:
            """A drag from the bottom frame ended (no touches were sent): press what it asked for."""
            if mirror is None:
                return
            if what == "home":
                logger.info("bottom-frame swipe up -> Home (%s)", src)
                lab.rec("decide", what="home", src=src, system=True)
                mirror.post_input("button", HOME_BUTTON)  # type: ignore[union-attr]
            elif what == "switcher":
                logger.info("bottom-frame swipe up and hold -> App Switcher (%s)", src)
                lab.rec("decide", what="app_switcher", src=src, system=True)
                mirror.post_input("app_switcher")  # type: ignore[union-attr]

        def keypad_press(label: str) -> None:
            nonlocal keypad_last, keypad_digits, passcode_swipe_t
            if label == "show" or (
                label.isdigit() and keypad_digits == 0 and now - max(passcode_swipe_t, keypad_last) > PASSCODE_IDLE
            ):
                # iOS drops back to the Face ID lock screen after a few idle seconds
                mirror.post_input("swipe_up", 0.0)  # type: ignore[union-attr]
                passcode_swipe_t = now
            keypad_last = now
            if label == "del":
                press_key(0xFF08)
                keypad_digits = max(0, keypad_digits - 1)
            elif label.isdigit():
                press_key(ord(label))
                keypad_digits += 1

        def push_windows_clipboard(then_paste: bool = False) -> bool:
            """Windows -> phone, so a paste on the phone gets what was copied on the PC. A picture is
            converted on another thread (big ones take a second); with ``then_paste`` that thread
            presses Cmd+V once the picture is on the phone, and this returns True."""
            nonlocal last_synced_clip, last_clip_seqno
            if not settings["clipboard"] or mirror is None:
                return False
            from phonyscreen import winclip

            seqno = winclip.sequence_number()
            again = then_paste and box.get("private_seqno") == seqno  # a private copy is typed at each Ctrl+V
            if seqno == last_clip_seqno and not again:
                return False  # unchanged since we last looked, or what we put there from the phone
            last_clip_seqno = seqno
            text, private = winclip.read_text()
            if private or (not text and winclip.is_private()):
                # a password manager's copy: never on the phone's clipboard (apps read it, Universal
                # Clipboard shares it). An explicit paste types it instead, key by key.
                if not again:
                    logger.info("Windows copy marked private: not sent to the phone's clipboard")
                box["private_seqno"] = seqno
                if not then_paste:
                    return False
                keys = keyable_text(text or "")
                if keys:
                    mirror.post_input("type_keys", keys)
                else:
                    box["toast"] = ("Private copy: only plain letters can be typed in", 3.0)
                return True
            if text:
                if text != last_synced_clip:
                    last_synced_clip = text
                    mirror.post_input("clip_to_phone", text)
                return False
            if not winclip.has_image():
                return False
            target = mirror

            def send_picture() -> None:
                png = winclip.get_image_png()
                digest = hashlib.sha1(png).hexdigest() if png else ""
                if png and digest != box.get("last_picture_sent"):  # Snipping Tool updates the clipboard twice
                    box["last_picture_sent"] = digest
                    logger.info("Windows picture -> phone clipboard (%d KB)", len(png) // 1024)
                    target.post_input("clip_image_to_phone", png)
                if then_paste:
                    for e in (("key", True, CMD_KEYSYM), ("key", True, pygame.K_v), ("key", False, pygame.K_v),
                              ("key", False, CMD_KEYSYM)):
                        target.post_input(*e)

            threading.Thread(target=send_picture, daemon=True, name="clipboard-picture").start()
            return then_paste

        def send_dropped(paths: list[str]) -> None:
            """Files dropped on the window: read on another thread (big ones take a moment), then onto
            the phone's clipboard as what they are (dropfile.py)."""
            nonlocal toast, last_clip_seqno
            target = mirror
            if target is None:
                toast = ("Not connected to the iPhone yet", now + 2.5)
                return
            with contextlib.suppress(Exception):
                from phonyscreen import winclip

                # what Windows' clipboard holds now counts as seen: the click into the window after the
                # drop (focus gained) or the Ctrl+V must not send it to the phone over the dropped file
                last_clip_seqno = winclip.sequence_number()
            if box.get("dropping") is not None:
                toast = ("Still sending the last one", now + 2.5)
                return
            box["dropping"], box["drop_seq"] = target, (getattr(target, "drop_result", None) or (0,))[0]

            def work() -> None:
                try:
                    drops = [dropfile.read(p) for p in paths]
                    total = sum(d.size for d in drops)
                    if total > dropfile.MAX_BYTES:
                        raise dropfile.DropRefused(f"Too big together ({dropfile.size_text(total)}; up to "
                                                   f"{dropfile.size_text(dropfile.MAX_BYTES)})")
                except dropfile.DropRefused as e:
                    box["toast"], box["dropping"] = str(e), None
                    return
                except Exception:  # noqa: BLE001
                    logger.exception("dropped file not read")
                    box["toast"], box["dropping"] = "Couldn't read the dropped file", None
                    return
                box["toast"] = (f"Sending {dropfile.what(drops)} ({dropfile.size_text(total)}) to the iPhone…", 600.0)
                target.send_drop(drops)

            threading.Thread(target=work, daemon=True, name="file-drop").start()

        def panel_info() -> dict[str, Any]:
            m = mirror
            st = (m.status if m is not None else box.get("status", "")) or ("Connected" if m is not None else "")
            rows: list[tuple[str, str]] = [("Status", st or "Connecting")]
            mode = getattr(prepare, "mode", None) or ("wifi" if args.userspace_wifi else "usb" if args.userspace else None)
            mode_name = {"usb": "USB", "wifi": "Wi-Fi"}.get(str(mode), str(mode)) if mode else ""
            if mode_name:
                rows.append(("Connection", mode_name))
            if m is not None:
                rows.append(("iPhone", models.model_name(getattr(getattr(m, "_rsd", None), "product_type", None))))
                ver = getattr(getattr(m, "_rsd", None), "product_version", None)
                if ver:
                    rows.append(("iOS", str(ver)))
                if m.battery:
                    rows.append(("Battery", f"{m.battery[0]}%" + (", charging" if m.battery[1] else "")))
                with m.stats.lock:
                    fps = sum(1 for t in m.stats.shown if now - t <= 2.0) / 2.0
                n = m.stats.restarts
                rows.append(("Video", f"{fps:.0f} fps · {n} restart{'' if n == 1 else 's'}"))
                if m.frame_geometry:
                    rows.append(("Picture", f"{disp[0]} × {disp[1]} px"))
            connected = m is not None and not m.status
            short = ("Connected" if connected else (st or "Connecting")) + (f" · {mode_name}" if connected and mode_name else "")
            avail, content_h, actual = room()
            ustatus = {"checking": "Checking…", "uptodate": "PhonyScreen is up to date.",
                       "available": f"PhonyScreen {upd.release.version} is available." if upd.release else "",
                       "downloading": f"Downloading… {int(upd.progress * 100)} %", "installing": "Installing…",
                       "refused": upd.message, "error": upd.message}.get(upd.phase, "")
            if upd.phase not in ("downloading", "installing") and upd.message and upd.phase not in ("refused", "error"):
                ustatus = upd.message
            if upd.checked_at and upd.phase in ("uptodate", "available"):
                ustatus += time.strftime(" Checked at %H:%M.", time.localtime(upd.checked_at))
            return {"connection": rows, "status_short": short, "connected": connected, "actual_ok": actual is not None,
                    "captures": str(capture.pictures_dir()), "version": __version__,
                    "update_status": ustatus,
                    "update_available": upd.release.version if upd.phase == "available" and upd.release else "",
                    "update_notes": tuple(updatecard.notes_preview(upd.release.notes))
                    if upd.phase == "available" and upd.release else (),
                    "notify_status": notifymod.STATUS_TEXT.get(center.status, center.status),
                    "notify_state": center.status,
                    "notify_phone_link": phone_link_running(),
                    "notify_apps": tuple(sorted(((aid, notifymod.app_label(aid, center.apps), bool(e.get("muted")))
                                                 for aid, e in center.apps.items()), key=lambda a: a[1].casefold())),
                    "can_install_app": upd.can_move,
                    "install_app_status": {"downloading": f"Downloading… {int(upd.move_progress * 100)} %",
                                           "starting": "Starting the setup…", "error": upd.move_message,
                                           }.get(upd.move_phase, "Into Program Files and the Start menu."),
                    "autostart_hint": autostart_hint(), "close_to_tray": bool(settings["close_to_tray"]),
                    "inputs_found": inputs_found(), "shortcut_keys": settings["shortcut_keys"],
                    "right_click": settings["right_click"], "middle_click_lock": bool(settings["middle_click_lock"])}

        inputs_cache: list = []

        def inputs_found() -> tuple[str, ...]:
            """The kinds of input this PC has: looked at once, the first time Settings needs it (owner 2026-12-10:
            no rechecking; the filters change what's shown)."""
            if not inputs_cache:
                inputs_cache.append(inputdevices.detect())
            return inputs_cache[0]

        def open_apps() -> None:
            nonlocal apps_on, app_list
            apps_on = True
            asearch.query, asearch.selected, asearch.top = "", 0, 0
            if app_list is None:
                app_list = appsearch.AppList(photo_provider)
            if app_list.state != "ready" or time.monotonic() - app_list.loaded_at > 60:
                app_list.refresh()

        def close_apps() -> None:
            nonlocal apps_on
            apps_on = False

        def launch_app(app: appsearch.App) -> None:
            nonlocal toast, recent_apps
            close_apps()
            if app_list is None:
                return
            if idle:
                toast = ("Unlock the iPhone first", now + 2.5)
                return
            recent_apps = [app.bundle] + [b for b in recent_apps if b != app.bundle][:appsearch.RECENT - 1]
            with contextlib.suppress(Exception):
                update_config(recent_apps=recent_apps)
            fut = app_list.launch(app)

            def done(f: Any) -> None:
                e = f.exception()
                if e is not None:
                    logger.warning("apps: couldn't open %s: %s", app.bundle, describe(e) or type(e).__name__)
                    box["toast"] = f"Couldn't open {app.name}"
                    with contextlib.suppress(Exception):
                        pygame.event.post(pygame.event.Event(NEWFRAME))

            fut.add_done_callback(done)

        def app_press(pos: tuple[int, int]) -> bool:
            """A click while the search box is open: a match opens, elsewhere on the phone closes the box.
            True if the click was the box's (a click on the pill closes it and still counts as a pill click)."""
            hit = asearch.click(pos)
            if hit is not None:
                launch_app(hit[1])
                return True
            close_apps()
            return lay.screen.collidepoint(pos)

        def qr_press(pos: tuple[int, int]) -> bool:
            """A click on the QR chip: open the link, copy the text, or close the chip. True if it was the chip's."""
            nonlocal qr_dismissed, toast, last_clip_seqno
            found = qr.found
            if found is None or not qr_hits:
                return False
            hit = next((k for k, r in qr_hits.items() if r.collidepoint(pos)), None)
            if hit is None:
                return False
            if hit == "open" and found.link:
                import webbrowser

                logger.info("QR code: opening its link in the browser")
                webbrowser.open(found.link)
            elif hit == "copy":
                from phonyscreen import winclip

                if winclip.set_text(found.text, hwnd):
                    last_clip_seqno = winclip.sequence_number()  # from the phone: don't send it back
                    toast = ("Copied", now + 1.5)
            elif hit == "close":
                qr_dismissed = found.text
            return True

        def draw_qr_chip() -> None:
            """Under the code (over it near the bottom): its site or text, Open (links only), Copy, ×."""
            qr_hits.clear()
            found = qr.found
            if found is None or found.text == qr_dismissed or not got_picture or keypad_on or idle:
                return
            box_ = qrscan.to_window(found.corners, found.size, rot_shown, lay.screen)
            fs = max(12, round(13 * ui))
            pad, h = px_ui(10), px_ui(34)
            label = style.text(found.label, fs, style.ON_DARK, "semibold")
            parts: list[tuple[str, pygame.Surface]] = []
            if found.link:
                parts.append(("open", style.text("Open link", fs, style.ON_ACCENT, "semibold")))
            parts.append(("copy", style.text("Copy", fs, style.ON_DARK, "semibold")))
            parts.append(("close", style.icon("close", px_ui(14), style.ON_DARK)))
            bw = [img.get_width() + 2 * pad for _, img in parts]
            w = pad + px_ui(22) + label.get_width() + pad + sum(bw) + px_ui(4) * len(parts)
            w = min(w, lay.screen.w - px_ui(16))
            x = max(lay.screen.x + px_ui(8), min(box_.centerx - w // 2, lay.screen.right - px_ui(8) - w))
            y = box_.bottom + px_ui(10)
            if y + h > lay.screen.bottom - px_ui(40):
                y = max(lay.screen.y + px_ui(8), box_.top - h - px_ui(10))
            room = w - (pad + px_ui(22)) - pad - sum(bw) - px_ui(4) * len(parts)
            if room < px_ui(48):  # a small window: the buttons only (the site shows again when there's room)
                w = sum(bw) + px_ui(4) * (len(parts) + 1)
                x = max(lay.screen.x + px_ui(8), min(box_.centerx - w // 2, lay.screen.right - px_ui(8) - w))
            chip = pygame.Rect(x, y, w, h)
            screen.blit(style.round_rect(w, h, h / 2, (24, 24, 27, 238)), chip.topleft)
            if room >= px_ui(48):
                style.blit_center(screen, style.icon("qr", px_ui(16), style.ON_DARK), (x + pad + px_ui(8), chip.centery))
                if label.get_width() > room:
                    label = label.subsurface(pygame.Rect(0, 0, room, label.get_height()))
                screen.blit(label, (x + pad + px_ui(22), chip.centery - label.get_height() // 2))
            bx = chip.right - px_ui(4) - sum(bw) - px_ui(4) * (len(parts) - 1)
            mouse = pygame.mouse.get_pos()
            for (key, img), wpart in zip(parts, bw):
                r = pygame.Rect(bx, chip.y + px_ui(4), wpart if key != "close" else h - px_ui(8), h - px_ui(8))
                hover = r.collidepoint(mouse)
                if key == "open":
                    screen.blit(style.round_rect(r.w, r.h, r.h / 2, style.ACCENT_HOVER if hover else style.ACCENT), r.topleft)
                elif hover:
                    screen.blit(style.round_rect(r.w, r.h, r.h / 2, (255, 255, 255, 40)), r.topleft)
                style.blit_center(screen, img, r.center)
                qr_hits[key] = r
                bx += r.w + px_ui(4)

        def open_photos() -> None:
            """The Photos panel opened: list the camera roll (again after a while: new photos)."""
            nonlocal photo_lib, photo_thumbs
            if photo_lib is None:
                photo_lib = photos.Library(photo_provider)
                photo_thumbs = photos.Thumbs(photo_lib)
            if photo_lib.state != "ready" or time.monotonic() - photo_lib.scanned_at > 20:
                photo_lib.refresh()
                if photo_thumbs is not None:
                    photo_thumbs.forget_failures()

        def photo_actions(actions: list[tuple]) -> None:
            nonlocal photo_saver, toast
            for act in actions:
                if act[0] == "retry":
                    open_photos()
                elif act[0] == "drag" and photo_lib is not None:
                    items = act[1]
                    convert = settings["photos_format"] != "original"
                    drag_items = [dragout.DragItem(photos.out_name(it, convert), photos.opener(photo_lib, it, convert),
                                                   None if convert and it.ext in ("heic", "heif") else it.size, it.taken)
                                  for it in items]
                    image = ppanel.drag_image(items, photo_thumbs, ui)
                    off = (image[0] // 3, image[1] * 2 // 3) if image else (0, 0)
                    d = dragout.start_drag(drag_items, image, off, hwnd, on_finish=lambda d: box.__setitem__("drag_done", d))
                    if d is not None:
                        photo_drags.append(d)
                        logger.info("photos: dragging %d item(s) out", len(items))
                elif act[0] == "save" and photo_lib is not None:
                    if photo_saver is not None and not photo_saver.finished:
                        toast = ("Still saving the last ones", now + 2.5)
                        continue
                    folder = str(capture.pictures_dir().parent / "iPhone")
                    photo_saver = photos.Saver(photo_lib, act[1], folder, settings["photos_format"] != "original")
                    photo_cache["save_told"] = False

        def draw_photos() -> None:
            info = {"connected": photo_provider() is not None, "tick": int(now * 10)}
            sv = photo_saver
            if sv is not None and not sv.finished:
                info["saving"] = (f"Saving {sv.done + 1} of {len(sv.items)}…", sv.current)
            key = (lay.panel.size, ui, ppanel.tab, int(ppanel.scroll), ppanel.hover, tuple(ppanel.selected),
                   photo_versions(), info.get("saving"), info["connected"], style.theme,
                   info["tick"] if photo_lib is None or photo_lib.state == "scanning" else 0)
            if photo_cache.get("key") != key:
                surf = pygame.Surface(win_size, pygame.SRCALPHA)
                ppanel.draw(surf, lay.panel, ui, photo_lib, photo_thumbs, info)
                photo_cache.update(key=key, surf=surf.subsurface(lay.panel).copy(), seen=photo_versions())
                if photo_thumbs is not None:
                    photo_thumbs.want(ppanel.visible())
            screen.blit(photo_cache["surf"], lay.panel.topleft)

        def panel_actions(actions: list[tuple]) -> None:
            nonlocal show_stats
            for act in actions:
                if act[0] == "set" and act[1] == "size_mode":
                    avail, content_h, actual = room()
                    mode = act[2]
                    if mode == "actual" and actual is None:
                        continue
                    settings["size_mode"] = mode
                    begin_resize_morph()
                    set_target(sizing.target_height(mode, float(settings["size"]), content_h, avail, actual))
                    end_resize()
                    update_config(settings=settings)
                elif act[0] == "set" and act[1] == "theme":
                    settings["theme"] = act[2]
                    update_config(settings=settings)
                    if style.set_theme(style.resolve(act[2])):
                        _OVERLAYS.clear()
                elif act[0] == "set" and act[1] == "tray_effect":
                    settings["tray_effect"] = act[2]
                    minimizer.set_effect(act[2])
                    update_config(settings=settings)
                elif act[0] == "set":
                    settings[act[1]] = act[2]
                    if act[1] == "pc_volume" and mirror is not None:  # the slider: heard as it moves
                        mirror.set_pc_level(float(act[2]))
                    if act[1] in ("shortcut_inputs", "shortcut_keys", "right_click", "photos_format", "notify_front",
                                  "notify_corner"):  # a click: saved now
                        update_config(settings=settings)
                    if act[1] == "notify_corner":
                        update_cards()  # the cards on screen move there
                elif act[0] == "toggle" and act[1].startswith("notify_app:"):
                    entry = center.apps.setdefault(act[1].partition(":")[2], {})
                    entry["muted"] = not entry.get("muted")
                    update_config(notify_apps=center.apps)
                elif act[0] == "toggle" and act[1] == "autostart":
                    if not autostart_state["busy"]:
                        autostart_toggle()
                elif act[0] == "toggle":
                    key = act[1]
                    settings[key] = not settings[key]
                    show_stats = bool(settings["stats"])
                    if key == "sound" and mirror is not None:
                        mirror.set_sound(bool(settings["sound"]))
                    if key == "mute_phone" and mirror is not None:
                        mirror.set_mute_phone(bool(settings["mute_phone"]))
                    if key == "on_top":
                        set_always_on_top(on_top_now())
                    update_config(settings=settings)
                elif act[0] == "button" and act[1] == "open_captures":
                    capture.open_folder(capture.pictures_dir())
                elif act[0] == "button" and act[1] == "check_updates":
                    upd.check(manual=True)
                    update_config(update_checked=time.time())
                elif act[0] == "button" and act[1] == "install_update":
                    upd.install(restart_args())
                elif act[0] == "button" and act[1] == "install_app":
                    install_app()
                elif act[0] == "button" and act[1] == "notify_bluetooth":
                    with contextlib.suppress(Exception):
                        os.startfile("ms-settings:bluetooth")  # type: ignore[attr-defined]
                elif act[0] == "button" and act[1] == "notify_mobile_devices":  # where Phone Link's are turned off
                    with contextlib.suppress(Exception):
                        os.startfile("ms-settings:mobile-devices")  # type: ignore[attr-defined]
                elif act[0] == "button" and act[1] == "notify_test":
                    center.test_note()
                    update_cards()
                elif act[0] == "button" and act[1] == "notify_test_call":
                    center.test_call()
                    update_cards()
                elif act[0] == "button" and act[1] == "release_notes" and upd.release is not None:
                    import webbrowser

                    webbrowser.open(upd.release.page)

        def tips_press(pos: tuple[int, int]) -> bool:
            """The tips card: Got it / × put it away for good."""
            nonlocal tips_on
            if not any(r.collidepoint(pos) for r in tips_hits.values()):
                return False
            tips_on = False
            tips_hits.clear()
            with contextlib.suppress(Exception):
                update_config(tips_shown=True)
            logger.info("tips: put away")
            return True

        def draw_tips() -> None:
            """Near the top of the phone, after the first picture; not over the keypad, mini mode or another card."""
            mouse = pygame.mouse.get_pos()
            hover = next((k for k, r in tips_hits.items() if r.collidepoint(mouse)), None)  # as last drawn
            tips_hits.clear()
            if (not tips_on or not got_picture or mini or keypad_on or idle or apps_on or menu_on
                    or box.get("old_copy") is not None or box.get("offer_install")):
                return
            w = lay.screen.w - px_ui(24)
            card, hits = tips_card(w, ui, hover)
            x, y = lay.screen.x + px_ui(12), lay.screen.y + max(px_ui(52), int(lay.screen.h * 0.07))
            screen.blit(card, (x, y))
            tips_hits.update({k: r.move(x, y) for k, r in hits.items()})

        def old_copy_press(pos: tuple[int, int]) -> bool:
            hit = next((k for k, r in old_hits.items() if r.collidepoint(pos)), None)
            folder = box.get("old_copy")
            if hit in ("install", "notnow") and box.get("offer_install"):
                box["offer_install"] = False
                old_hits.clear()
                if hit == "install":
                    install_app()
                else:
                    update_config(install_offered=True)
                    logger.info("install: offer declined (Settings > About still has it)")
                return True
            if hit is None or folder is None:
                return False
            box["old_copy"] = None
            old_hits.clear()
            if hit == "keep":
                with contextlib.suppress(Exception):
                    kept = list(load_config().get("kept_copies") or [])
                    update_config(kept_copies=(kept + [str(folder)])[-20:])
                logger.info("old copies: kept %s", folder)
            elif hit == "remove":
                def work() -> None:
                    from phonyscreen import oldcopies

                    size = oldcopies.folder_size(folder)
                    why = oldcopies.remove(folder, oldcopies.current_dir())
                    box["toast"] = (f"Removed the older copy ({size // (1 << 20)} MB)" if why is None
                                    else f"Couldn't remove it: {why}")
                    with contextlib.suppress(Exception):
                        pygame.event.post(pygame.event.Event(NEWFRAME))

                threading.Thread(target=work, daemon=True, name="old-copy-remove").start()
            return True

        def wrap_path(text: str, size: int, max_w: int) -> list[str]:
            """A folder path in lines that break after a backslash (it has no spaces to break at)."""
            f = style.font(size)
            parts = [p_ + "\\" for p_ in text.split("\\")]
            parts[-1] = parts[-1][:-1]
            out, line = [], ""
            for part in parts:
                if line and f.size(line + part)[0] > max_w:
                    out.append(line)
                    line = part
                else:
                    line += part
            return out + ([line] if line else [])

        def draw_old_copy_card() -> None:
            """Near the top of the phone: where the older copy is, Remove / Keep."""
            old_hits.clear()
            folder = box.get("old_copy")
            offer = folder is None and box.get("offer_install")
            if (folder is None and not offer) or keypad_on:
                return
            fs, small = max(12, round(13 * ui)), max(11, round(12 * ui))
            pad = px_ui(14)
            w = lay.screen.w - px_ui(24)
            if offer:  # a zip copy, once (owner 2026-12-10: try it from the zip, then install)
                lines = [("Install PhonyScreen?", style.ON_DARK, "semibold"),
                         ("Into Program Files and the Start menu;", style.ON_DARK_SOFT, "regular"),
                         ("this zip folder is removed.", style.ON_DARK_SOFT, "regular"),
                         ("Your settings stay.", style.ON_DARK, "regular")]
                buttons = (("install", "Install", True), ("notnow", "Not now", False))
            else:
                lines = [("An older PhonyScreen is in", style.ON_DARK, "semibold")]
                path_lines = wrap_path(str(folder), small, w - 2 * pad)
                lines += [(ln, style.ON_DARK_SOFT, "regular") for ln in path_lines[:3]]
                lines.append(("Remove it? Your settings stay.", style.ON_DARK, "regular"))
                buttons = (("remove", "Remove", True), ("keep", "Keep", False))
            imgs = [style.text(t, fs if k == 0 or k == len(lines) - 1 else small, c, wt) for k, (t, c, wt) in enumerate(lines)]
            bh = px_ui(32)
            h = pad + sum(i.get_height() + px_ui(3) for i in imgs) + px_ui(8) + bh + pad
            x, y = lay.screen.x + px_ui(12), lay.screen.y + max(px_ui(52), int(lay.screen.h * 0.07))
            screen.blit(style.round_rect(w, h, px_ui(16), (28, 28, 31, 245)), (x, y))
            screen.blit(style.round_rect(w, h, px_ui(16), (70, 70, 76), 1), (x, y))
            ty = y + pad
            for img in imgs:
                screen.blit(img, (x + pad, ty))
                ty += img.get_height() + px_ui(3)
            ty += px_ui(8)
            mouse = pygame.mouse.get_pos()
            bx = x + w - pad
            for key, label, filled in buttons:
                img = style.text(label, small, style.ON_ACCENT if filled else style.ON_DARK, "semibold")
                r = pygame.Rect(0, ty, img.get_width() + px_ui(28), bh)
                r.right = bx
                hover = r.collidepoint(mouse)
                if filled:
                    screen.blit(style.round_rect(r.w, r.h, r.h / 2, style.ACCENT_HOVER if hover else style.ACCENT), r.topleft)
                else:
                    screen.blit(style.round_rect(r.w, r.h, r.h / 2, (255, 255, 255, 50 if hover else 28)), r.topleft)
                style.blit_center(screen, img, r.center)
                old_hits[key] = r
                bx = r.x - px_ui(8)

        def take_screenshot() -> None:
            nonlocal toast, flash_until
            m = mirror
            frame = getattr(m, "last_av_frame", None) if m is not None else None
            g = getattr(m, "frame_geometry", None)
            if frame is None or not g:
                toast = ("No picture to save yet", now + 2.0)
                return
            flash_until = now + 0.25
            hwnd_now, rot_now, share = hwnd, rot_shown, bool(settings["clipboard"]) or True

            def clip(png: bytes) -> bool:
                from phonyscreen import winclip

                formats = winclip.image_formats(png)
                ok = bool(formats) and winclip.set_formats(formats, hwnd_now)
                box["clip_seqno"] = winclip.sequence_number()  # ours: don't send it to the phone
                return ok

            def work() -> None:
                try:
                    _path, copied = capture.save_screenshot(frame, (g[2], g[3]), rot_now, clip if share else None)
                    box["toast"] = "Screenshot saved" + (" and copied" if copied else "")
                except Exception as e:
                    logger.warning("screenshot failed: %s", describe(e))
                    box["toast"] = "Couldn't save the screenshot"
                with contextlib.suppress(Exception):
                    pygame.event.post(pygame.event.Event(NEWFRAME))

            threading.Thread(target=work, daemon=True, name="screenshot").start()

        def toggle_recording() -> None:
            nonlocal toast
            m = mirror
            if m is None:
                return
            if m.recorder is None:
                g = m.frame_geometry
                rec = capture.Recorder(visible=(g[2], g[3]) if g else None)
                try:
                    rec.start()
                except Exception as e:
                    toast = (f"Couldn't record: {describe(e)}", now + 3.0)
                    return
                m.recorder = rec
                if not settings["sound"]:
                    toast = ("Recording without sound: Sound on this PC is off", now + 3.0)
            else:
                rec, m.recorder = m.recorder, None
                toast = ("Saving the recording…", now + 10.0)

                def finish() -> None:
                    path = rec.stop()
                    box["toast"] = "Recording saved in Videos > PhonyScreen" if path else "Recording failed"
                    with contextlib.suppress(Exception):
                        pygame.event.post(pygame.event.Event(NEWFRAME))

                threading.Thread(target=finish, daemon=True, name="recorder-stop").start()

        def apply_tray_pause() -> None:
            """Hidden in the tray with the setting on: the phone sends no picture or sound (its camera and
            speaker are its own again), the connection stays. Not while recording. Also called every
            turn of the loop: a connection made while hidden pauses too."""
            m = mirror
            if m is None or not hasattr(m, "set_tray_paused"):
                return
            want = bool(window_hidden and settings["tray_pause"] and m.recorder is None)
            if want != m.tray_paused:
                m.set_tray_paused(want)

        apply_tray_pause()

        def tray_target() -> Optional[taskbar.Target]:
            """Where the tray animation flies: our tray icon (Windows says where), else the ^ arrow."""
            if tray is None or not tray.ok or not settings["close_to_tray"]:
                return None  # (the animation belongs to the close button's setting: greyed out without it)
            with contextlib.suppress(Exception):
                rect = tray.icon_rect() if hasattr(tray, "icon_rect") else None
                return taskbar.locate_tray(rect)
            return None

        def hide_to_tray() -> None:
            """The close button (setting on) and the hotkey: hidden, still connected; the tray brings it back."""
            nonlocal window_hidden, menu_on
            menu_on = False
            bar.hover = None
            minimizer.hide(winwindow.window_rect(hwnd), tray_target(), shaped_snapshot,
                           lambda: winwindow.hide_window(hwnd),  # Settings > Window > Tray animation
                           arrived=tray.pulse if tray is not None and hasattr(tray, "pulse") else None)
            window_hidden = True
            logger.info("hidden in the tray")
            if settings["lock_on_hide"] and mirror is not None:  # before the streams pause (it needs the screen state)
                mirror.request_lock("hidden in the tray")
            apply_tray_pause()
            if tray is not None and not load_config().get("tray_hint_shown"):
                tray.notify("PhonyScreen is still running",
                            f"It's in the tray, next to the clock. {traymod.HOTKEY_TEXT} shows it again. "
                            "To quit, right-click the icon.")
                with contextlib.suppress(Exception):
                    update_config(tray_hint_shown=True)

        def show_from_tray() -> None:
            nonlocal window_hidden
            if not window_hidden:  # on screen already (behind other windows) or minimized: to the front, and the tray
                winwindow.show_window(hwnd)  # animation only from the tray (owner 2026-12-10: it played on every
                return  # tray click while the window was on screen)
            minimizer.show(winwindow.window_rect(hwnd), tray_target(), shaped_snapshot,
                           lambda: winwindow.show_window(hwnd))
            window_hidden = False
            apply_tray_pause()

        def set_mini(on: bool) -> None:
            """Mini mode on / off: a small phone, always on top, slim pill; each mode keeps its own position."""
            nonlocal mini, settings_on, menu_on, normal_pos, mini_pos, place_mini
            if on == mini:
                return
            begin_resize_morph()
            wp = window_position()
            if on:
                normal_pos = wp or normal_pos
                settings_on = menu_on = False
                mini = True
                place_mini = mini_pos is None
                set_target(mini_size())
                relayout(force=True)  # snapping: into its corner of this monitor
                if mini_pos is not None and not settings["mini_snap"]:
                    winwindow.move_window(hwnd, *mini_pos)
            else:
                mini_pos = wp or mini_pos
                mini = False
                place_mini = False
                set_target(size_from_settings())
                relayout(force=True)
                if normal_pos is not None:
                    winwindow.move_window(hwnd, *normal_pos)
            bar.mini = mini
            end_resize()  # (its relayout keeps mini mode in its corner; the full size grows from its top-left)
            logger.info("mini mode %s", "on" if mini else "off")
            with contextlib.suppress(Exception):
                update_config(mini=mini, **({"mini_pos": list(mini_pos)} if mini_pos else {}),
                              **({"window_pos": list(normal_pos)} if normal_pos else {}))

        def snap_after_drag() -> None:
            """Mini mode, dropped after a drag: slide into the nearest corner of the monitor it's on now."""
            nonlocal mini_corner, mini_pos
            wr = winwindow.window_rect(hwnd)
            if not (mini and settings["mini_snap"]) or wr is None:
                return
            wa = winwindow.work_area(hwnd, screen_wh)
            mini_corner = nearest_corner(wr, wa)
            x1, y1 = corner_position(mini_corner, (wr[2] - wr[0], wr[3] - wr[1]), wa, px_ui(16))
            x0, y0_ = wr[0], wr[1]
            steps = 8
            for i in range(1, steps + 1):  # ~0.1 s, easing out
                f = 1 - (1 - i / steps) ** 3
                winwindow.move_window(hwnd, round(x0 + (x1 - x0) * f), round(y0_ + (y1 - y0_) * f))
                time.sleep(0.012)
            mini_pos = (x1, y1)
            with contextlib.suppress(Exception):
                update_config(mini_corner=mini_corner, mini_pos=list(mini_pos))

        def bar_action(hit: str) -> None:
            nonlocal running, keypad_on, keypad_last, keypad_digits, settings_on, menu_on, photos_on
            if hit == "close":
                if settings["close_to_tray"] and tray is not None and tray.ok:
                    hide_to_tray()
                else:
                    running = False
            elif hit == "minimize":
                bar.hover = None
                minimizer.minimize(hwnd)
            elif hit == "keypad":
                keypad_on, keypad_last, keypad_digits = not keypad_on, now, 0
            elif hit == "photos":
                photos_on = not photos_on
                settings_on = False
                if photos_on:
                    open_photos()
                relayout()
            elif hit == "settings":
                settings_on = not settings_on
                photos_on = False
                if settings_on and bar.update:  # the dot brought them here: show the update
                    spanel.page, spanel.scroll = "About", 0.0
                relayout()
            elif hit == "more":
                menu_on = not menu_on
            elif hit == "home" and mirror is not None:
                mirror.post_input("button", vs._BTN_HOME)
            elif hit == "switcher" and mirror is not None:
                mirror.post_input("app_switcher")
            elif hit == "screenshot":
                take_screenshot()
            elif hit == "record":
                toggle_recording()
            elif hit == "drag":
                start_window_drag()  # returns when the mouse button is let go (Windows' move loop)
                snap_after_drag()
            elif hit == "expand":
                set_mini(False)

        def menu_action(hit: Optional[str]) -> None:
            nonlocal menu_on, rot_flip, settings_on, photos_on
            menu_on = False
            if hit == "gestures":  # Settings > Shortcuts (v0.6 R22)
                settings_on, photos_on = True, False
                spanel.page, spanel.scroll = "Shortcuts", 0.0
                relayout()
                return
            if hit == "rotate":
                begin_resize_morph()
                rot_flip = not rot_flip
                end_resize()
            elif hit == "mini":
                set_mini(True)
            elif hit == "screenshot":
                take_screenshot()
            elif hit == "record":
                toggle_recording()
            elif hit == "apps":
                open_apps()
            elif hit in ("control_center", "notification_center"):
                run_shortcut(hit)

        def run_shortcut(act: str) -> None:
            """Ctrl + 1 .. 0 / F1 .. F10 (shortcuts.py), and the "⋯" menu's Control Center / Notification Center."""
            if act == "screenshot":
                take_screenshot()
            elif act == "record":
                toggle_recording()
            elif act == "mini":
                set_mini(not mini)
            elif mirror is not None and act in SHORTCUT_EVENTS:
                logger.info("shortcut -> %s", act)
                for e in SHORTCUT_EVENTS[act]:
                    mirror.post_input(*e)

        def connect_failure_action(what: str) -> None:
            """The "Couldn't connect" screen's buttons (R4)."""
            nonlocal quit_for
            logger.info("couldn't connect: %s", what)
            if what == "retry":
                box["retry_now"] = True
            elif what == "help":
                import webbrowser

                with contextlib.suppress(Exception):
                    webbrowser.open(connectproblem.guide_url(connectproblem.explain(box.get("error"))))
            elif what == "setup":  # the setup window, then PhonyScreen connects: a new start in its place
                quit_for = "setup"
                try:
                    subprocess.Popen(setup_command(), close_fds=True)
                except OSError:
                    logger.exception("couldn't start setup")
                    return
                pygame.event.post(pygame.event.Event(pygame.QUIT))

        def restart_args() -> list[str]:
            return [a for a in sys.argv[1:] if a != "setup"]

        def press_chrome(pos: tuple[int, int]) -> bool:
            """A press on the pill, the "⋯" menu or the panel; True if it was theirs."""
            if menu_on:
                h = chrome.menu_hit(lay, bar, pos)
                if h != "box":
                    menu_action(h)
                if h is not None or not lay.bar.collidepoint(pos):
                    return True
            h = chrome.bar_hit(lay, bar, pos)
            if h:
                bar_action(h)
                return True
            if lay.panel is not None and lay.panel.collidepoint(pos):
                if photos_on:
                    mods = pygame.key.get_mods()
                    photo_actions(ppanel.press(pos, bool(mods & pygame.KMOD_CTRL), bool(mods & pygame.KMOD_SHIFT)))
                else:
                    panel_actions(spanel.press(pos))
                return True
            return False

        if lab.REC is not None:
            lab.REC.paused = keypad_on  # never record passcode taps
        for ev in events:
            if lab.REC is not None:
                lab.record_event(ev, to_fb, win_size)
            if ev.type == pygame.QUIT:  # Alt+F4, a new launch taking over (WM_CLOSE), an update: always quits
                running = False
            elif ev.type == SESSION_EVENT:
                if getattr(ev, "change", "") == "lock":
                    logger.info("Windows locked")
                    if settings["lock_on_windows_lock"] and mirror is not None:
                        mirror.request_lock("Windows locked")
            elif ev.type == TRAY_EVENT:
                action = getattr(ev, "action", "")
                if action == "quit":
                    running = False
                elif action == "mini":
                    set_mini(not mini)
                    show_from_tray()
                elif action == "click":  # the tray icon: hides it if it was in front, else brings it there
                    was_front = focus["on"] or time.perf_counter() - focus["lost_t"] < TRAY_CLICK_FOCUS
                    if not window_hidden and winwindow.is_on_screen(hwnd) and was_front:
                        hide_to_tray()
                    else:
                        show_from_tray()
                elif action == "hide":
                    if not window_hidden:
                        hide_to_tray()
                elif action == "show" or (action == "toggle" and (window_hidden or not winwindow.is_shown(hwnd))):
                    show_from_tray()
                elif action == "toggle":
                    hide_to_tray()
                redraw = True
            elif ev.type == NEWFRAME:
                redraw = True
            elif ev.type in (getattr(pygame, "WINDOWDISPLAYCHANGED", -1), getattr(pygame, "WINDOWSIZECHANGED", -1)):
                # On another monitor Windows reports a new DPI and SDL takes Windows' suggested size
                # (2/3 of it going from 150 % to 100 %): look at the scaling now, and give the window
                # its own size back if nothing else changed
                dpi_checked = 0.0
                size_fix = True  # checked against the window's real size below
            elif ev.type == getattr(pygame, "WINDOWFOCUSLOST", -1):
                focus.update(on=False, lost_t=time.perf_counter())
                if mirror is not None:
                    mirror.post_input("focus_lost")  # the user may type on the phone itself now
                if mirror is not None and settings["clipboard"]:
                    mirror.pull_phone_clipboard()
            elif ev.type == getattr(pygame, "WINDOWFOCUSGAINED", -1):
                focus["on"] = True
                push_windows_clipboard()
            elif ev.type == pygame.DROPBEGIN:
                drop_paths = []
            elif ev.type == pygame.DROPFILE:
                drop_paths.append(ev.file)
            elif ev.type == pygame.DROPCOMPLETE:
                if drop_paths:
                    send_dropped(drop_paths)
                    drop_paths, redraw = [], True
            elif ev.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION) and getattr(
                ev, "touch", False
            ):
                continue  # synthesized from the touchscreen; handled as FINGER events
            elif ev.type == pygame.MOUSEBUTTONDOWN and apps_on and (ev.button != 1 or app_press(ev.pos)):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and tips_press(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and old_copy_press(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and qr_press(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and press_chrome(ev.pos):
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1 and not menu_on and (
                    fail := next((k for k, r in fail_hits.items() if r.collidepoint(ev.pos)), None)):
                connect_failure_action(fail)
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button in (1, 2, 3) and in_phone(ev.pos):
                if menu_on:
                    menu_on, redraw = False, True
                    continue
                if mirror is None:
                    continue
                if on_bezel(ev.pos, disp, bz):
                    if ev.button == 1 and not idle and not touch_down:
                        bezel.press("mouse", ev.pos, to_fb(ev.pos), system=on_bottom_frame(ev.pos, disp, bz))
                    continue
                k = keypad_hit(ev.pos) if ev.button == 1 else None
                if k:
                    if k != "panel":
                        keypad_press(k)
                    redraw = True
                    continue
                right_hold = ev.button == 3 and settings["right_click"] == "hold"
                if idle and (ev.button == 1 or right_hold):
                    wake()
                    redraw = True
                    continue
                if keypad_on and ev.button == 1:
                    keypad_on = False  # tapping elsewhere dismisses the pad
                if ev.button == 3 and not right_hold:
                    mirror.post_input("button", vs._BTN_HOME)  # right-click: Home (the setting)
                elif ev.button == 2:
                    if settings["middle_click_lock"]:
                        mirror.post_input("button", vs._BTN_LOCK)  # middle click: lock / wake
                elif not touch_down:
                    touch_down, touch_button = True, ev.button
                    fx, fy = to_fb(ev.pos, snap=True)
                    mirror.post_input("touch", "mouse", "down", fx, fy, now)
                    if ev.button == 1:
                        mouse_home.down(fy, disp[1], now)
                    else:  # right-click: touch and hold here (moving it drags, e.g. a Home Screen icon)
                        hold_t0 = now
                        lab.rec("decide", what="touch_and_hold", src="pointer")
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and photos_on and ppanel._press is not None:
                ppanel.release()
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and spanel.dragging:
                if spanel.release():
                    update_config(settings=settings)
                redraw = True
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and bezel.release("mouse"):
                pass  # a tap on the frame: nothing
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1 and system.owns("mouse"):
                system_decide(system.end("mouse", to_fb(ev.pos)[1], now), "pointer")
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 3 and touch_down and touch_button == 3:
                touch_down = False
                if mirror is not None:  # a quick click still holds the finger LONG_PRESS
                    fx, fy = to_fb(ev.pos)
                    mirror.post_input("touch", "mouse", "up", fx, fy, max(now, hold_t0 + LONG_PRESS))
            elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
                if mirror is None or not touch_down or touch_button != 1:
                    continue
                touch_down = False
                fx, fy = to_fb(ev.pos)
                mirror.post_input("touch", "mouse", "up", fx, fy, now)
                what = mouse_home.up(fy, now)
                if what == "home":  # iOS ignores the injected Home swipe: press Home once the finger is up
                    logger.info("bottom-edge swipe up -> Home")
                    lab.rec("decide", what="home", src="pointer")
                    mirror.post_input("button", HOME_BUTTON, 0.12)
                elif what == "switcher":
                    logger.info("bottom-edge swipe up and hold -> App Switcher")
                    lab.rec("decide", what="app_switcher", src="pointer")
                    mirror.post_input("app_switcher", 0.12)
            elif ev.type == pygame.MOUSEMOTION and apps_on:
                redraw = asearch.motion(ev.pos) or redraw
                if lay.bar.collidepoint(ev.pos) or menu_on:  # the pill still lights up
                    new_hover = chrome.bar_hit(lay, bar, ev.pos)
                    bar.hover = None if new_hover == "drag" else new_hover
            elif ev.type == pygame.MOUSEMOTION:
                if qr_hits:  # the chip's buttons light up under the pointer
                    near = pygame.Rect(qr_hits[next(iter(qr_hits))]).unionall(list(qr_hits.values())).inflate(40, 40)
                    redraw = redraw or near.collidepoint(ev.pos)
                if photos_on and lay.panel is not None and (lay.panel.collidepoint(ev.pos) or ppanel._press is not None):
                    before = ppanel.hover
                    photo_actions(ppanel.motion(ev.pos, bool(ev.buttons[0]), ui))
                    redraw = redraw or ppanel.hover != before
                elif photos_on and ppanel.hover is not None:
                    ppanel.hover, redraw = None, True
                elif lay.panel is not None and (lay.panel.collidepoint(ev.pos) or spanel.dragging):
                    before = spanel.hover
                    panel_actions(spanel.motion(ev.pos, bool(ev.buttons[0])))
                    redraw = redraw or spanel.dragging is not None or spanel.hover != before
                elif spanel.hover is not None:
                    spanel.hover, redraw = None, True
                if bezel.waiting("mouse") and mirror is not None:
                    from_bottom = bezel.system("mouse")
                    edge = bezel.move("mouse", ev.pos) if ev.buttons[0] else None
                    if not ev.buttons[0]:
                        bezel.release("mouse")  # let go outside the window
                    elif edge is not None and from_bottom:
                        system.start("mouse", to_fb(ev.pos)[1], disp[1], now)
                    elif edge is not None:
                        touch_down, touch_button = True, 1
                        mirror.post_input("touch", "mouse", "down", edge[0], edge[1], now)
                        mouse_home.down(edge[1], disp[1], now)
                        fx, fy = to_fb(ev.pos)
                        mirror.post_input("touch", "mouse", "move", fx, fy, now + 0.001)
                        mouse_home.move(fy, now)
                elif system.owns("mouse"):
                    system.move("mouse", to_fb(ev.pos)[1], now)
                elif touch_down and mirror is not None:
                    fx, fy = to_fb(ev.pos)
                    mirror.post_input("touch", "mouse", "move", fx, fy, now)
                    if touch_button == 1:
                        mouse_home.move(fy, now)
                new_hover = chrome.bar_hit(lay, bar, ev.pos)
                new_hover = None if new_hover == "drag" else new_hover
                if new_hover != bar.hover:
                    bar.hover, redraw = new_hover, True
                if menu_on:
                    mh = chrome.menu_hit(lay, bar, ev.pos)
                    if mh != menu_hover:
                        menu_hover, redraw = mh, True
            elif ev.type == pygame.MOUSEWHEEL and apps_on:
                asearch.wheel(float(getattr(ev, "precise_y", ev.y)))
                redraw = True
            elif ev.type == pygame.MOUSEWHEEL:
                mpos = pygame.mouse.get_pos()
                if lay.panel is not None and lay.panel.collidepoint(mpos):
                    (ppanel if photos_on else spanel).wheel(float(getattr(ev, "precise_y", ev.y)), ui)
                    redraw = True
                    continue
                if mirror is None or touch_down or not in_phone(mpos) or idle:
                    continue
                if pad.owns_wheel(now):
                    continue  # the raw touchpad contacts drive the phone (and this may be Windows' coasting)
                sign = -1 if getattr(ev, "flipped", False) else 1
                py = float(getattr(ev, "precise_y", ev.y)) * sign
                px = float(getattr(ev, "precise_x", ev.x)) * sign
                mods = pygame.key.get_mods()
                notched = (px or py) and all(abs(v - round(v)) < 1e-3 for v in (px, py))
                if lab.REC is not None:
                    lab.rec("wheel_used", px=px, py=py, notched=bool(notched),
                            step=round(disp[1] * 0.06 * scroll_factor(settings), 3))
                if mods & pygame.KMOD_CTRL:  # touchpad pinch arrives as Ctrl+wheel
                    for e in pinch.feed(to_fb(mpos), py, disp[0], disp[1], now, speed=settings["pinch_speed"]):
                        mirror.post_input(*e)
                elif notched and not scroll.active:  # a mouse wheel: glide a fixed distance per notch
                    if mods & pygame.KMOD_SHIFT and py and not px:
                        px, py = -py, 0.0  # Shift + wheel scrolls sideways
                    scr = tc.Screen(disp[0], disp[1], phone_pt_per_px(mirror, disp))
                    for e in wheel.feed(now, to_fb(mpos), px, py, scr, scroll_gain(settings)):
                        mirror.post_input(*e)
                elif not wheel.active:  # touchpad without raw contacts, or a free-spinning wheel
                    step = disp[1] * 0.06 * scroll_factor(settings)
                    for e in scroll.feed(to_fb(mpos), -px * step, py * step, disp[0], disp[1], now,
                                         home_bar=in_pad_home_zone(mpos, disp, bz), pt=phone_pt_per_px(mirror, disp)):
                        mirror.post_input(*e)
            elif ev.type in (pygame.FINGERDOWN, pygame.FINGERMOTION, pygame.FINGERUP):
                wx, wy = int(ev.x * win_size[0]), int(ev.y * win_size[1])
                if ev.type == pygame.FINGERDOWN and not in_phone((wx, wy)) and press_chrome((wx, wy)):
                    redraw = True
                    continue
                if mirror is None:
                    continue
                if ev.type == pygame.FINGERDOWN:
                    if menu_on:
                        menu_on, redraw = False, True
                        continue
                    k = keypad_hit((wx, wy))
                    if k:
                        if k != "panel":
                            keypad_press(k)
                        redraw = True
                        continue
                    if idle:
                        wake()
                        redraw = True
                        continue
                    if wy < y0 or not in_phone((wx, wy)):
                        continue
                    if on_bezel((wx, wy), disp, bz):
                        lone = not fingers.down_ids and not system.active
                        bezel.press(ev.finger_id, (wx, wy), to_fb((wx, wy)),
                                    system=lone and on_bottom_frame((wx, wy), disp, bz))
                        continue
                    system.cancel()  # a finger on the screen: no system gesture
                    report = fingers.down(ev.finger_id, *to_fb((wx, wy)), disp[0], disp[1], now)
                elif ev.type == pygame.FINGERMOTION:
                    if system.owns(ev.finger_id):
                        system.move(ev.finger_id, to_fb((wx, wy))[1], now)
                        continue
                    if bezel.waiting(ev.finger_id):
                        from_bottom = bezel.system(ev.finger_id)
                        edge = bezel.move(ev.finger_id, (wx, wy))
                        if edge is None:
                            continue
                        if from_bottom:
                            system.start(ev.finger_id, to_fb((wx, wy))[1], disp[1], now)
                            continue
                        for e in fingers.down(ev.finger_id, *edge, disp[0], disp[1], now):
                            mirror.post_input(*e)
                        now += 0.001
                    report = fingers.move(ev.finger_id, *to_fb((wx, wy)), now)
                else:
                    if bezel.release(ev.finger_id):
                        continue  # a tap on the frame: nothing
                    if system.owns(ev.finger_id):
                        system_decide(system.end(ev.finger_id, to_fb((wx, wy))[1], now), "touch")
                        continue
                    report = fingers.up(ev.finger_id, *to_fb((wx, wy)), now)
                for e in report:
                    mirror.post_input(*e)
                if fingers.home_swipe:  # iOS ignores the injected edge swipe, so press Home for it
                    fingers.home_swipe = False
                    logger.info("touchscreen swipe from the bottom edge -> Home")
                    lab.rec("decide", what="home", src="touch")
                    mirror.post_input("button", HOME_BUTTON, 0.12)
                if fingers.app_switcher:
                    fingers.app_switcher = False
                    logger.info("touchscreen swipe from the bottom edge and hold -> App Switcher")
                    lab.rec("decide", what="app_switcher", src="touch")
                    mirror.post_input("app_switcher", 0.12)
            elif ev.type == pygame.KEYDOWN:
                typed.key_down(ev.unicode, now)
                # Windows reports AltGr as Ctrl+Alt: AltGr+Q (@ on Turkish Q) is a character, not Ctrl+Q
                altgr = bool(ev.unicode) and ev.unicode.isprintable() and bool(
                    ev.mod & (pygame.KMOD_RALT | pygame.KMOD_MODE)
                    or (ev.mod & pygame.KMOD_CTRL and ev.mod & pygame.KMOD_ALT)
                )
                ctrl = bool(ev.mod & pygame.KMOD_CTRL) and not altgr
                if ev.key == pygame.K_SPACE and ctrl and not ev.mod & (pygame.KMOD_ALT | pygame.KMOD_SHIFT):
                    if apps_on:  # Ctrl+Space: the app search box (was Cmd+Space, iPhone search: Ctrl+3 / F3 does that)
                        close_apps()
                    else:
                        open_apps()
                    apps_swallow_space, redraw = now + 0.3, True
                    continue
                if apps_on:
                    act = asearch.key(ev.key, ctrl)
                    if act is not None and act[0] == "close":
                        close_apps()
                    elif act is not None and act[0] == "launch":
                        launch_app(act[1])
                    redraw = True
                    continue
                if ev.mod & (pygame.KMOD_CTRL | pygame.KMOD_ALT | pygame.KMOD_MODE) and ev.key not in MODIFIER_KEYS:
                    logger.debug("key %s mod 0x%04X altgr=%s", pygame.key.name(ev.key), ev.mod, altgr)  # not plain typing
                if photos_on and lay.panel is not None and ev.key == pygame.K_a and ev.mod & pygame.KMOD_CTRL \
                        and lay.panel.collidepoint(pygame.mouse.get_pos()):
                    ppanel.select_all()  # Ctrl+A over the Photos panel picks every photo of the tab
                    redraw = True
                    continue
                if ev.key == pygame.K_ESCAPE and (menu_on or settings_on or keypad_on or photos_on):
                    # Esc closes what PhonyScreen has open; otherwise it goes to the phone (dismisses
                    # things there). It never quits: only the close button (and Alt+F4) does.
                    if menu_on:
                        menu_on, redraw = False, True
                    elif settings_on:
                        settings_on, redraw = False, True
                        relayout()
                    elif photos_on and ppanel.selected:
                        ppanel.clear()
                        redraw = True
                    elif photos_on:
                        photos_on, redraw = False, True
                        relayout()
                    else:
                        keypad_on, redraw = False, True
                elif mirror is None:
                    continue
                elif (act := shortcuts.action_for(ev.key, getattr(ev, "scancode", 0), ev.mod,
                                                  settings["shortcut_keys"], altgr)) is not None:
                    run_shortcut(act)
                    redraw = True
                elif (ev.key in (pygame.K_F11, pygame.K_F12) and not ev.mod & (pygame.KMOD_CTRL | pygame.KMOD_ALT)
                      and getattr(mirror, "sound_here", False)):
                    # the sound plays here, the iPhone's speaker is muted: its own volume key would unmute it
                    # (_press_volume refuses it then), so F11 / F12 are PhonyScreen's volume (v0.6 R18)
                    level = volume_step(settings["pc_volume"], 1 if ev.key == pygame.K_F12 else -1)
                    settings["pc_volume"] = level
                    mirror.set_pc_level(level)
                    vol_hud = (level, now + VOLUME_HUD_SECONDS)
                    update_config(settings=settings)
                    redraw = True
                elif ev.key in PHONE_SHORTCUTS and not ev.mod & (pygame.KMOD_CTRL | pygame.KMOD_ALT):
                    what, events = PHONE_SHORTCUTS[ev.key]
                    logger.info("key %s -> %s", pygame.key.name(ev.key) or hex(ev.key), what)
                    for e in events:
                        mirror.post_input(*e)
                else:
                    if ev.key in MODIFIER_KEYSYMS:
                        keysym = MODIFIER_KEYSYMS[ev.key]
                    elif ev.key in SPECIAL_KEYSYMS:
                        keysym = SPECIAL_KEYSYMS[ev.key]
                    elif altgr:  # @ # $ { } [ ] \ | ~ €: where they sit depends on the phone's layout
                        mirror.post_input("type_text", ev.unicode)
                        keysym = 0
                    elif not ctrl and ev.unicode and 0x20 <= ord(ev.unicode) <= 0x7E:
                        keysym = ord(ev.unicode)
                    elif not ctrl and ev.unicode and ev.unicode.isprintable():
                        mirror.post_input("type_text", ev.unicode)  # ç ş ğ ı İ ü ö ...: pasted on the phone
                        keysym = 0
                    elif ctrl and 0x20 <= ev.key <= 0x7E:
                        # Ctrl+C / V / X / A / Z ... -> Command+key, the iPhone's shortcuts
                        deferred = ev.key == pygame.K_v and push_windows_clipboard(then_paste=True)
                        if not deferred:  # (a picture pastes once it's on the phone)
                            for e in (("key", True, CMD_KEYSYM), ("key", True, ev.key), ("key", False, ev.key),
                                      ("key", False, CMD_KEYSYM)):
                                mirror.post_input(*e)
                        if ev.key in (pygame.K_c, pygame.K_x) and settings["clipboard"]:
                            mirror.pull_phone_clipboard(0.5)  # the copy lands on the phone, then comes here
                        keysym = 0
                    else:
                        keysym = 0
                    if keysym:
                        pressed_keysyms[ev.key] = keysym
                        mirror.post_input("key", True, keysym)
            elif ev.type == pygame.TEXTINPUT and apps_on:
                text_ = ev.text
                if text_ == " " and now < apps_swallow_space:
                    continue
                if text_.isprintable():
                    asearch.type(text_)
                    redraw = True
            elif ev.type == pygame.TEXTINPUT:
                # Unicode input (automation tools, likely the emoji panel, touch keyboard, IMEs and
                # voice typing) comes only as TEXTINPUT; normal typing also as KEYDOWN, sent above
                text = typed.to_send(ev.text, now)
                if text and mirror is not None:
                    for e in text_input_events(text):
                        mirror.post_input(*e)
            elif ev.type == pygame.KEYUP:
                keysym = pressed_keysyms.pop(ev.key, 0)
                if keysym and mirror is not None:
                    mirror.post_input("key", False, keysym)

        if mirror is not None:
            for e in scroll.tick(now) + pinch.tick(now) + wheel.tick(now):
                mirror.post_input(*e)
            pad.tick(now)
            clip = mirror.phone_clip
            if clip is not None and clip[0] != last_clip_seq:
                last_clip_seq = clip[0]
                if settings["clipboard"] and clip[1] != last_synced_clip:
                    from phonyscreen import winclip

                    last_synced_clip = clip[1]
                    private = len(clip) > 2 and bool(clip[2])  # marked private on the phone: the same here
                    ok = winclip.set_text(clip[1], pygame.display.get_wm_info().get("window"), private=private)
                    last_clip_seqno = winclip.sequence_number()  # ours: don't send it back
                    logger.info("phone copy -> Windows clipboard (%d chars)%s%s", len(clip[1]),
                                " marked private" if private else "", "" if ok else " FAILED")
            phone_pic = mirror.phone_image
            if phone_pic is not None and phone_pic[0] != last_image_seq:
                last_image_seq = phone_pic[0]
                if settings["clipboard"]:
                    from phonyscreen import winclip

                    def convert(data: bytes = phone_pic[1], private: bool = len(phone_pic) > 2 and bool(phone_pic[2])) -> None:
                        formats = winclip.image_formats(data)  # big photos take a second: not here
                        box["clip_formats"] = (formats and formats + (winclip.private_formats() if private else []), len(data))
                        with contextlib.suppress(Exception):
                            pygame.event.post(pygame.event.Event(NEWFRAME))

                    threading.Thread(target=convert, daemon=True, name="clipboard-picture").start()
            converted = box.pop("clip_formats", None)
            if converted is not None:
                from phonyscreen import winclip

                formats, size = converted
                ok = bool(formats) and winclip.set_formats(formats, pygame.display.get_wm_info().get("window"))
                last_clip_seqno = winclip.sequence_number()
                logger.info("phone picture -> Windows clipboard (%d KB)%s", size // 1024, "" if ok else " FAILED")
        geom.update(disp=disp, bz=bz, blocked=bool(idle or keypad_on or mirror is None or touch_down))
        if geom["hwnd"] is None:
            with contextlib.suppress(Exception):
                geom["hwnd"] = pygame.display.get_wm_info()["window"]
        if mirror is not None:
            models.set_display(getattr(mirror, "_display_size", None))
            if mirror.target_height != target_h:  # a new connection starts with the size it was given
                mirror.target_height = target_h
        msg = box.pop("toast", None)
        if msg:  # text, or (text, seconds)
            toast, redraw = ((msg[0], now + msg[1]) if isinstance(msg, tuple) else (msg, now + 2.5)), True
        if box.get("dropping") is not None:  # a file drop on its way to the phone
            res = getattr(box["dropping"], "drop_result", None)
            if box["dropping"] is not mirror:  # the connection went away under it
                box["dropping"], toast, redraw = None, ("Couldn't send it: the connection dropped", now + 4.0), True
            elif res is not None and res[0] != box.get("drop_seq"):
                box["dropping"], toast, redraw = None, (res[1], now + 5.0), True
        if "clip_seqno" in box:
            last_clip_seqno = box.pop("clip_seqno")
        done_drag = box.pop("drag_done", None)
        if done_drag is not None:
            if done_drag in photo_drags:
                photo_drags.remove(done_drag)
            if done_drag.result == "failed":
                toast, redraw = ("Couldn't copy from the iPhone", now + 3.0), True
        if photo_saver is not None and photo_saver.finished and not photo_cache.get("save_told"):
            photo_cache["save_told"] = True
            n, bad = len(photo_saver.saved), len(photo_saver.failed)
            msg = f"Saved {n} to Pictures › iPhone" if not bad else f"Saved {n}, {bad} couldn't be copied"
            if not photo_saver.saved and not bad:
                msg = "Already in Pictures › iPhone"
            toast, redraw = (msg, now + 3.0), True
            if photo_saver.saved:
                with contextlib.suppress(Exception):
                    os.startfile(photo_saver.folder)  # noqa: S606 - our own folder
        if toast is not None and now > toast[1]:
            toast, redraw = None, True
        if vol_hud is not None:  # the volume pill shows, then fades
            redraw = True
            if now > vol_hud[1]:
                vol_hud = None
        if now < flash_until + 0.05 or (mirror is not None and mirror.recorder is not None):
            redraw = True
        bar.locked = bool(idle or keypad_on)
        bar.keypad_on, bar.settings_on, bar.menu_on = keypad_on, settings_on, menu_on
        bar.photos_on = photos_on
        qr.tick(time.monotonic())
        if idle or keypad_on or not settings["qr_codes"] or mirror is None:
            qr.clear()
        if qr.found is None or qr.found.text != qr_dismissed:
            qr_dismissed = None if qr.found is None else qr_dismissed
        if qr.version != qr_seen_version:
            qr_seen_version, redraw = qr.version, True
        if apps_on:
            redraw = True  # the caret, icons arriving

        bar.recording = mirror is not None and mirror.recorder is not None
        bar.mini = mini
        bar.keys = settings["shortcut_keys"]
        bar.update = upd.notice is not None  # a dot on the settings button; the update itself is in Settings › About
        bar.landscape = rot_shown in (90, 270)
        if keypad_on and keypad_digits >= 4 and now - keypad_last > 2.0:
            keypad_on, redraw = False, True  # passcode entered; get out of the way

        rot = shown_rotation(getattr(mirror, "_rotation", 0) if mirror is not None else 0, rot_flip)
        if rot != rot_shown:
            redraw = True
        status = mirror.status if mirror is not None and "error" not in box else box.get("status", "")
        reconnecting = mirror is None and "reconnecting" in box
        if idle:
            status = ""  # the locked view explains it
        camera_on = mirror is not None and mirror.camera_paused
        if camera_on:
            status = ""
        sounding = mirror is not None and now - getattr(mirror, "audible_t", -1e9) < SOUND_RECENT
        was_protected, protected = protected, (
            mirror is not None and not idle and not camera_on and not reconnecting
            and black_sound.showing(sounding, str(getattr(mirror, "backlight", None) or "").startswith("active"), now))
        if protected != was_protected:
            logger.info("picture black while the sound plays: %s", "maybe a protected video, note shown"
                        if protected else "note gone")
        if not (redraw or status or reconnecting or (idle, camera_on, protected) != box.get("_idle_drawn")):
            continue
        box["_idle_drawn"] = (idle, camera_on, protected)
        if mirror is not None:
            mirror.newframe_pending.clear()
        slot = None
        if mirror is not shown_mirror:  # connected again: a new LeanMirror, frames counted from 0
            shown_mirror, last_seq, remap = mirror, -1, mirror is not None
            black_sound.reset()
        if mirror is not None:
            with mirror.slot_lock:
                slot = mirror.slot
        if slot is not None:
            last_slot = slot
        if slot is not None and slot[6] != last_seq:
            last_seq = slot[6]
            if settings["qr_codes"] and not idle and not keypad_on and mirror is not None:
                g = getattr(mirror, "frame_geometry", None)
                if g:
                    qr.offer(getattr(mirror, "last_av_frame", None), (g[2], g[3]), last_seq, now)
            if not frame_is_dark(slot[0]):
                bright = slot
            black = frame_is_black(slot[0])
            black_sound.frame(black, sounding, now)
            if protected and not black:  # the picture is back: no note on it
                protected = False
                logger.info("picture black while the sound plays: note gone")
            if black:
                black_since = black_since or now
            else:
                black_since = None
            with mirror.stats.lock:  # type: ignore[union-attr]
                mirror.stats.shown.append(now)  # type: ignore[union-attr]
                mirror.stats.pipeline_ms.append((now - slot[5]) * 1000)  # type: ignore[union-attr]
        show = bright if (idle and bright is not None) else (last_slot if reconnecting else slot)
        picture = None
        if show is not None:
            data, w, h, vw, vh = show[:5]
            picture = pygame.image.frombuffer(data, (w, h), "RGB").subsurface(pygame.Rect(0, 0, vw, vh))
            if rot:
                picture = pygame.transform.rotate(picture, -rot)  # clockwise
            new_disp = (predicted_disp(mirror, rot) if mirror is not None else None) or picture.get_size()
            if picture.get_size() != new_disp:  # a frame from before a resize: scaled until new ones come
                picture = pygame.transform.smoothscale(picture, new_disp)
            if (new_disp != disp or rot != rot_shown or remap) and mirror is not None:
                adopt_disp(new_disp, rot)
        screen.fill((0, 0, 0))
        view = screen.subsurface(pygame.Rect(bz, bz, disp[0], y0 + disp[1]))
        fail_hits.clear()
        if picture is not None and (idle or reconnecting or camera_on):
            key = (show[6], disp, rot_shown)  # type: ignore[index]
            if blur_cache.get("key") != key:
                blur_cache.update(key=key, surf=privacy_blur(picture))
            view.blit(blur_cache["surf"], (0, y0))
        elif picture is not None:
            view.blit(picture, (0, y0))
        else:  # no video yet: app name and progress, or why it couldn't connect
            ox, oy = view.get_abs_offset()
            mx, my = pygame.mouse.get_pos()
            retry_at = box.get("retry_at")
            hits = draw_connecting(view, y0, disp[0], disp[1], status, "error" in box, now, body=not idle,
                                   problem=connectproblem.explain(box.get("error")) if "error" in box else None,
                                   retry_in=retry_at - now if retry_at else None, ui=ui, mouse=(mx - ox, my - oy))
            fail_hits.update({k: r.move(ox, oy) for k, r in hits.items()})
        got_picture = got_picture or picture is not None
        if keys_note and got_picture and toast is None and not tips_hits:  # after the tips are put away
            toast, keys_note = ("Shortcut keys changed: see Settings › Shortcuts", now + 6.0), False
            update_config(keys_note_shown=True)
        if reconnecting and picture is not None:
            draw_reconnecting(view, y0, disp[0], disp[1], status, now)
        elif camera_on:
            draw_camera_on(view, y0, disp[0], disp[1])
        elif idle and not keypad_on:
            title = "Waiting for your iPhone" if stream_stopped and not screen_off else "iPhone is locked"
            draw_locked(view, y0, disp[0], disp[1], title)
        elif protected and picture is not None and not keypad_on:
            draw_protected(view, y0, disp[0], disp[1], ui)
        if keypad_on and picture is not None:
            draw_keypad(view, y0, disp[0], disp[1])
        draw_bezel(screen, y0, disp[0], disp[1], bz)  # also rounds off the corners of what's under it
        if lay.disp != disp or lay.bz != bz:
            relayout()
        chrome.draw_bar(screen, lay, bar)
        if lay.panel is not None and photos_on:
            draw_photos()
        elif lay.panel is not None:
            info = panel_info()
            pkey = (lay.panel.size, ui, spanel.page, int(spanel.scroll), spanel.hover, tuple(sorted(settings.items())),
                    tuple(info["connection"]), info["status_short"], info["update_status"], info["update_available"],
                    info["update_notes"], info["autostart_hint"], info["install_app_status"], info["notify_status"],
                    info["notify_apps"], info["notify_phone_link"])
            if panel_cache.get("key") != pkey:
                surf = pygame.Surface(win_size, pygame.SRCALPHA)
                spanel.draw(surf, lay.panel, ui, settings, info)
                panel_cache.update(key=pkey, surf=surf.subsurface(lay.panel).copy())
            screen.blit(panel_cache["surf"], lay.panel.topleft)
        notes: list[tuple[str, tuple]] = []
        if mirror is not None and mirror.recorder is not None:
            secs = int(mirror.recorder.seconds)
            notes.append((f"●  Recording  {secs // 60}:{secs % 60:02d}", (120, 20, 20, 230)))
        if toast is not None:
            notes.append((toast[0], (18, 18, 20, 235)))
        ny = lay.screen.top + max(px_ui(44), int(disp[1] * 0.065))
        for text_, bg in notes:  # wrapped to the screen: a long message (an update that rolled back) stays readable
            nfs = max(12, round(13 * ui))
            for line in style.wrap(text_, nfs, max(60, lay.screen.w - px_ui(56))):
                img = style.toast(line, nfs, bg=bg)
                screen.blit(img, (lay.screen.centerx - img.get_width() // 2, ny))
                ny += img.get_height() + px_ui(2)
            ny += px_ui(4)
        if vol_hud is not None:  # under the Dynamic Island, like the iPhone's own volume indicator
            fade = max(0.0, min(1.0, (vol_hud[1] - now) / 0.3))
            pill = volume_hud(vol_hud[0], ui, fade)
            screen.blit(pill, (lay.screen.centerx - pill.get_width() // 2,
                               lay.screen.top + max(px_ui(44), int(disp[1] * 0.065))))
        draw_old_copy_card()
        draw_tips()
        if apps_on:
            st_ = "Unlock the iPhone first" if idle else ("Not connected to the iPhone" if photo_provider() is None else "")
            want = asearch.draw(screen, lay.screen, ui, app_list, recent_apps, st_)
            if app_list is not None and want:
                app_list.want_icons(want)
        else:
            draw_qr_chip()
        # the "⋯" menu and tooltips go over the notes: the Recording badge hid "Stop recording"
        if menu_on:
            chrome.draw_menu(screen, lay, bar, menu_hover)
        else:
            chrome.draw_tip(screen, lay, bar)
        if now < flash_until:  # screenshot taken
            a = int(200 * (flash_until - now) / 0.25)
            fl = pygame.Surface(disp, pygame.SRCALPHA)
            fl.fill((255, 255, 255, max(0, min(255, a))))
            screen.blit(fl, lay.screen.topleft)

        lines: list[str] = []
        if status and picture is not None and not reconnecting:  # without a picture, the connecting screen shows it
            lines.extend(style.wrap(status, max(13, disp[1] // 66), disp[0] - 64))
        if show_stats and mirror is not None:
            st = mirror.stats
            with st.lock:
                fps = sum(1 for t in st.shown if now - t <= 2.0) / 2.0  # frames shown in the last 2 s
                lines.append(f"{fps:4.1f} fps | in->screen {Stats.avg(st.pipeline_ms):4.0f} ms")
                lines.append(
                    f"decode {Stats.avg(st.decode_ms):4.1f} ms | convert {Stats.avg(st.convert_ms):4.1f} ms"
                    f" | restarts {st.restarts}"
                )
        y = y0 + max(44, int(disp[1] * 0.065)) + (len(notes) * px_ui(34))  # below the corners, the camera and the notes
        for line in lines:
            img = style.toast(line, max(13, disp[1] // 66))
            view.blit(img, ((disp[0] - img.get_width()) // 2, y))
            y += img.get_height() + 6
        pygame.display.flip()
        if minimizer.morphing:  # drawn at the new size: morph into it, then show the window
            minimizer.finish_morph(hwnd, winwindow.window_rect(hwnd), shaped_snapshot, morph_parts())
            pygame.display.flip()  # (it isn't layered any more: Windows repaints it)
        if not upd_marked:  # the window is up: an update helper waiting for this version can stop waiting
            upd_marked = True
            if os.environ.get(updater.MARKER_ENV):  # started by the update helper: it writes "done" in a moment
                upd_result_at = time.perf_counter() + 2.0
            updater.mark_started()

    m_last = box.get("mirror")
    if m_last is not None and m_last.recorder is not None:
        rec, m_last.recorder = m_last.recorder, None
        rec.stop()
    box["quit"] = True  # the backend stops reconnecting
    wp = window_position()
    if mini:  # the mini window's place; the full-size window keeps where it was
        mini_pos, wp = wp or mini_pos, normal_pos
    with contextlib.suppress(Exception):
        update_config(mini=mini, mini_corner=mini_corner, **({"window_pos": list(wp)} if wp else {}),
                      **({"mini_pos": list(mini_pos)} if mini_pos else {}))
    for d in photo_drags:  # an unfinished copy into Explorer still reads from the phone: give it a moment
        d.finished.wait(2.0)
    if photo_thumbs is not None:
        photo_thumbs.stop()
    if photo_lib is not None:
        photo_lib.close()
    mirror = box.get("mirror")
    if mirror is not None:
        # "Lock the iPhone when PhonyScreen quits", not when it closes to update itself or to open setup
        mirror.lock_on_stop = bool(settings["lock_on_quit"]) and not quit_for and not updater.quitting_for_update
        mirror.request_stop()
    backend.join(timeout=8.0)  # let the backend release the device's media session
    if pad_reader is not None:
        pad_reader.stop()
    if tray is not None:
        tray.stop()
    if session_watch is not None:
        session_watch.stop()
    with contextlib.suppress(Exception):
        center.clear()  # a ringing call's notification shouldn't outlive PhonyScreen
    if box.get("cards_win") is not None:
        box["cards_win"].stop()
    if link is not None:
        link.stop()
    lab.stop()
    from phonyscreen import audio

    audio.close_all()  # a backend still running past its join: SDL_Quit would close the device holding the GIL
    pygame.quit()
    style.reset()  # its fonts died with pygame.quit(): nothing later in this process may draw with them
    return 0


@lru_cache(maxsize=8)
def app_icon(size: int) -> pygame.Surface:
    """The app icon (drawn by phonyscreen/appicon.py, like the exe's .ico) as a pygame surface."""
    img = appicon.render(size)
    return pygame.image.frombytes(img.tobytes(), img.size, "RGBA")


if __name__ == "__main__":
    sys.exit(main())
