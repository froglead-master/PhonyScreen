"""Time to picture (v0.7 R6): the connecting screen's named steps, and one log line per start with when each
step was reached, counted from when the process started.

The launcher says what it does (``launcher.say``: "Looking for your iPhone...", "Opening a Wi-Fi tunnel...",
"Tunnel up.", the disk image, then the mirror's "Starting video..."); ``step_of`` turns those into three steps
the user can follow. Only a message that asks something of the user (unlock the iPhone, plug it in) or isn't a
routine one is shown under them (``detail``): the routine ones are what the steps already say.
``tests/test_start_time.py`` checks launcher.py still says the messages matched here.

Measured from the owner's log before this (79 starts, 2026-12-01 .. 12-13; docs/ROADMAP.md R6): a Wi-Fi start
with the iPhone awake took ~13 s to the first picture (window 1.5 s, iPhone found ~3.5 s, tunnel up ~9 s,
disk image checked ~11 s, video ~12.5 s); waiting for an asleep iPhone 20-65 s.
"""

from __future__ import annotations

import logging
import sys
import time
from typing import Optional

logger = logging.getLogger(__name__)

STEPS = ("Finding your iPhone", "Connecting", "Starting the picture")
# message starts -> step (launcher.say and the mirror's status)
STEP_OF = (
    ("Looking for your iPhone", 0), ("Finding your iPhone on Wi-Fi", 0), ("Waiting for your iPhone", 0),
    ("Closing the PhonyScreen that was already running", 0),
    ("Starting the USB tunnel", 1), ("Opening a Wi-Fi tunnel", 1), ("Tunnel up", 1),
    ("Mounting the developer disk image", 1),
    ("Developer disk image ready", 1), ("Mount reported a problem", 1),
    ("Starting video", 2),
)
# routine messages: the step's name says it already (the rest, e.g. "Waiting ... Unlock it", shows under it)
ROUTINE = ("Looking for your iPhone", "Finding your iPhone on Wi-Fi", "Starting the USB tunnel",
           "Opening a Wi-Fi tunnel", "Tunnel up", "Mounting the developer disk image", "Developer disk image ready",
           "Starting video", "Connecting")


def step_of(status: str) -> Optional[int]:
    for start, step in STEP_OF:
        if status.startswith(start):
            return step
    return None


def detail(status: str) -> str:
    """What to show under the steps: "" for a routine message."""
    s = (status or "").strip()
    return "" if not s or s.startswith(ROUTINE) else s


def process_start() -> float:
    """When this process started (time.time() seconds): Windows knows; elsewhere, now."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            k = ctypes.WinDLL("kernel32")
            k.GetCurrentProcess.restype = wintypes.HANDLE
            k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            k.GetProcessTimes.restype = wintypes.BOOL
            ft = [wintypes.FILETIME() for _ in range(4)]
            if k.GetProcessTimes(k.GetCurrentProcess(), *[ctypes.byref(f) for f in ft]):
                ticks = (ft[0].dwHighDateTime << 32) | ft[0].dwLowDateTime  # 100 ns since 1601
                return ticks / 1e7 - 11644473600.0
        except Exception:  # noqa: BLE001 - now is close enough
            pass
    return time.time()


class Timeline:
    """When each moment of one start was first reached (time.time() seconds), then one log line."""

    MOMENTS = ("window", "found", "connected", "picture")  # window up; steps 1 and 2 reached; first picture

    def __init__(self, t0: float) -> None:
        self.t0 = t0
        self.at: dict[str, float] = {}
        self.logged = False

    def mark(self, moment: str, now: float) -> None:
        self.at.setdefault(moment, now)

    def see(self, status: str, now: float) -> Optional[int]:
        """The status shown now: its step (marks "found" / "connected" as steps 1 / 2 are reached)."""
        step = step_of(status)
        if step is not None and step >= 1:
            self.mark("found", now)
        if step == 2:
            self.mark("connected", now)
        return step

    def line(self, mode: str) -> str:
        parts = [f"{name} {self.at[name] - self.t0:.1f} s" for name in self.MOMENTS if name in self.at]
        total = self.at["picture"] - self.t0
        how = {"usb": " over USB", "wifi": " over Wi-Fi"}.get(mode, "")
        return f"time to picture: {total:.1f} s{how} ({', '.join(parts)})"

    def picture(self, now: float, mode: str) -> Optional[str]:
        """The first picture: the start's log line, once."""
        self.mark("picture", now)
        if self.logged:
            return None
        self.logged = True
        text = self.line(mode)
        logger.info("%s", text)
        return text
