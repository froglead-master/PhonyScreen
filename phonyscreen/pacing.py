"""The picture buffer (Settings > About > Developer, off by default; roadmap 10d, 2026-12-20).

The iPhone sends a picture every 60th of a second, but they arrive a little early or late, and some together: shown
as they come, two land on one screen refresh and the next one gets none. ``Pacer`` says when to show each so the
iPhone's own rhythm (the RTP timestamps) comes back: no later than the last two seconds' arrivals needed, at most
``CAP``, and at once while they arrive evenly. ``Shelf`` keeps the pictures until then, on its own thread."""

import queue
import threading
import time
from collections import deque
from typing import Any, Callable, Optional

CAP = 0.050  # a picture is never held longer (s)
EVEN = 0.012  # arrivals that vary less than this need no holding
SPARE = 0.004  # held this much past what 95 % of the pictures needed
WINDOW = 2.0  # judged by the arrivals of the last two seconds ...
EVERY = 0.1  # ... this often
PHONE_HZ = 24000.0  # the RTP clock: 400 ticks a picture at 60 a second (measured on iOS 27.3)
JUMP = 1.0  # the two clocks this far apart from one picture to the next: another stream
RATE_OFF = 0.2  # the RTP clock runs this much faster or slower than PHONE_HZ: not the clock we know, hold nothing


class Pacer:
    """When to show each picture. ``note`` every picture as it's decoded, in order, then ask ``due``."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._ts: Optional[int] = None
        self._phone = 0.0  # the iPhone's clock for the newest picture, in seconds
        self._seen: deque[tuple[float, float]] = deque()  # (arrived, arrived - the iPhone's clock)
        self._next = 0.0
        self.delay = 0.0  # how long pictures that came quickest are held now

    def note(self, arrived: float, ts: Optional[int]) -> None:
        if ts is None:
            self.reset()
            return
        if self._ts is not None:
            step = ((ts - self._ts) & 0xFFFFFFFF) / PHONE_HZ  # (32 bits: wraps after two days)
            if abs(step - (arrived - self._seen[-1][0])) > JUMP:
                self.reset()
            else:
                self._phone += step
        self._ts = ts
        self._seen.append((arrived, arrived - self._phone))
        while self._seen[0][0] < arrived - WINDOW:
            self._seen.popleft()
        if arrived >= self._next:
            self._next = arrived + EVERY
            self.delay = self._needed()

    def _needed(self) -> float:
        (t0, r0), (t1, r1) = self._seen[0], self._seen[-1]
        if t1 - t0 > 0.5 and abs(((t1 - r1) - (t0 - r0)) / (t1 - t0) - 1) > RATE_OFF:
            return 0.0
        late = sorted(r for _, r in self._seen)
        need = late[min(len(late) - 1, int(len(late) * 0.95))] - late[0]
        return 0.0 if need < EVEN else min(CAP, need + SPARE)

    def due(self, ready: float) -> float:
        """When to show the picture noted last, which is ``ready`` now (decoded and converted)."""
        if not self.delay or not self._seen:
            return ready
        quickest = min(r for _, r in self._seen)
        return min(max(ready, self._phone + quickest + self.delay), ready + CAP)


class Shelf:
    """Pictures waiting for their time, handed on in the order they came."""

    def __init__(self, hand_on: Callable[..., None]) -> None:
        self._hand_on = hand_on
        self._q: queue.Queue[Optional[tuple[float, tuple[Any, ...]]]] = queue.Queue()
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="picture-buffer", daemon=True)
        self._thread.start()

    def put(self, due: float, *picture: Any) -> None:
        self._q.put((due, picture))

    @property
    def empty(self) -> bool:
        return self._q.unfinished_tasks == 0

    def close(self) -> None:
        self._closed = True
        self._q.put(None)
        self._thread.join(timeout=1.0)

    def _run(self) -> None:
        while True:
            item = self._q.get()
            if item is None or self._closed:
                return
            due, picture = item
            wait = due - time.perf_counter()
            if wait > 0:
                time.sleep(min(wait, CAP))  # (precise to well under a millisecond, unlike a wait with a timeout)
            try:
                if not self._closed:
                    self._hand_on(*picture)
            finally:
                self._q.task_done()
