"""Pause when idle (v0.7 R14, owner: agreed): after a while with no input in PhonyScreen, the iPhone's
picture and sound stop and the connection stays, as "Pause while hidden" does; a click or a key brings them
back (and is not sent to the phone).

Why: the video stream keeps the iPhone awake (phone test 2026-12-12: streaming, it never dimmed; paused, its
own Auto-Lock dimmed it 21 s later), so a forgotten PhonyScreen kept the phone unlocked for good. A long
default, because each resume shows iOS's "viewed remotely" banner. Not while the iPhone's sound plays (a
video being watched) or a recording runs. Setting ``idle_pause`` (Settings › Privacy): minutes as a string
("off" = never); ``lock_on_idle`` also presses the iPhone's Lock as it pauses (off by default).
"""

from __future__ import annotations

CHOICES = (("off", "Off"), ("5", "5 min"), ("15", "15 min"), ("60", "1 hour"))
DEFAULT = "15"


def seconds(setting: object) -> float:
    """The setting as seconds; 0 = never."""
    try:
        return max(0.0, float(str(setting))) * 60.0
    except ValueError:
        return 0.0


class IdleTimer:
    """``used`` on input, ``tick`` each turn of the window loop; ``paused`` until ``resume``."""

    def __init__(self, now: float) -> None:
        self.last = now  # the last input (or reason to stay on)
        self.paused = False

    def used(self, now: float) -> None:
        self.last = now

    def tick(self, now: float, after: float, keep: bool) -> bool:
        """True when it pauses now. ``keep``: something plays (sound, a recording): the time starts over."""
        if keep or self.paused or after <= 0:
            if keep or after <= 0:
                self.last = now
            return False
        if now - self.last >= after:
            self.paused = True
            return True
        return False

    def resume(self, now: float) -> bool:
        """True if it was paused."""
        was, self.paused, self.last = self.paused, False, now
        return was
