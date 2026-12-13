"""Closed-loop test driver (developer tool, needs a phone): `python phonyscreen.py devdrive SCRIPT [viewer args]`.

Runs the real viewer window loop in gesture lab mode and, on a second thread, SCRIPT's
``run(d)`` with a :class:`Driver` ``d``. The driver feeds synthetic input into the window loop as
pygame events (the same handlers as real mouse, wheel, touchpad and touchscreen input), and
watches what the phone did through the lab's live events: the touches sent and the content
motion per video frame (``MotionTracker``). Screenshots for the developer go wherever the script
says; nothing here is stored in the repository.

Picture coordinates (x, y) are pixels of the phone picture as shown (0..w-1, 0..h-1); values
outside that range are on the frame around it. Times are ``time.perf_counter()`` seconds.

Typically run with the SDL dummy video driver (no window on the desktop, no stray real input):
``SDL_VIDEODRIVER=dummy python phonyscreen.py devdrive script.py --userspace --height 1100``.
"""

from __future__ import annotations

import asyncio
import math
import runpy
import sys
import threading
import time
from typing import Any, Callable, Optional

import pygame

from phonyscreen import gesturelab as lab
from phonyscreen import inputs
from phonyscreen import viewer


class Driver:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.events: list[dict] = []  # lab events since the last mark()
        self.mark_t = 0.0  # REC ms of the last mark
        self.mouse_pos = (0, 0)
        self.buttons = [0, 0, 0]
        self.failed: Optional[BaseException] = None
        lab.LISTENERS.append(self._on_event)

    # -- what happened -----------------------------------------------------------------------------
    def _on_event(self, e: dict) -> None:
        if e["k"] in ("frame", "touch", "multi", "hid_button", "decide", "post", "deq"):
            with self.lock:
                self.events.append(e)

    def mark(self, name: str, **fields: Any) -> None:
        """Start a new measurement: forgets earlier events and labels the recording."""
        with self.lock:
            self.events = []
        lab.rec("mark", name=name, **fields)
        self.mark_t = lab.REC.ms(time.perf_counter()) if lab.REC else 0.0

    def since_mark(self, kind: Optional[str] = None) -> list[dict]:
        with self.lock:
            evs = list(self.events)
        return [e for e in evs if kind is None or e["k"] == kind]

    def now_ms(self) -> float:
        return lab.REC.ms(time.perf_counter()) if lab.REC else 0.0

    def wait_still(self, quiet: float = 0.6, timeout: float = 6.0, px: float = 0.6) -> float:
        """Wait until the content stops moving (no frame shift above ``px`` for ``quiet`` s).
        Returns the time waited."""
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < timeout:
            time.sleep(0.05)
            cut = self.now_ms() - quiet * 1000
            frames = [f for f in self.since_mark("frame") if f["t"] >= cut and not f.get("reset")]
            moving = [f for f in frames if math.hypot(f["dx"], f["dy"]) > px]
            if time.perf_counter() - t0 > quiet and not moving and frames:
                break
        return time.perf_counter() - t0

    def content(self, t_from: Optional[float] = None, t_to: Optional[float] = None) -> tuple[float, float]:
        """Sum of the content shift (picture px) in frames that arrived between the two REC ms."""
        fr = [f for f in self.since_mark("frame") if not f.get("reset")]
        if t_from is not None:
            fr = [f for f in fr if f["tin"] >= t_from]
        if t_to is not None:
            fr = [f for f in fr if f["tin"] < t_to]
        return round(sum(f["dx"] for f in fr), 1), round(sum(f["dy"] for f in fr), 1)

    # -- geometry ----------------------------------------------------------------------------------
    def mirror(self) -> Any:
        return viewer.DEV.get("mirror")

    def size(self) -> tuple[int, int]:
        """(w, h) of the phone picture as shown."""
        m = self.mirror()
        dm = m.display_map if m is not None else None
        return (dm[0], dm[1]) if dm else (0, 0)

    def win(self, x: float, y: float) -> tuple[int, int]:
        w, h = self.size()
        bz = viewer.bezel_width(w, h)
        return int(round(bz + x)), int(round(inputs.phone_origin_y() + bz + y))

    def pt_per_px(self) -> float:
        """Phone points per picture pixel (iPhone 17: 402 x 874 pt)."""
        m = self.mirror()
        w, h = self.size()
        ds = getattr(m, "_display_size", None) or (1206, 2622)
        scale = 3.0
        short_px = min(w, h) or 1
        return (min(ds) / scale) / short_px

    def wait_ready(self, timeout: float = 60.0) -> None:
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < timeout:
            m = self.mirror()
            if m is not None and m.display_map and m.slot is not None and lab.REC is not None:
                time.sleep(0.5)
                return
            time.sleep(0.1)
        raise TimeoutError("no picture from the phone")

    # -- input -------------------------------------------------------------------------------------
    @staticmethod
    def post(type_: int, **kw: Any) -> None:
        pygame.event.post(pygame.event.Event(type_, **kw))

    def mouse_move(self, x: float, y: float) -> None:
        p = self.win(x, y)
        rel = (p[0] - self.mouse_pos[0], p[1] - self.mouse_pos[1])
        self.mouse_pos = p
        self.post(pygame.MOUSEMOTION, pos=p, rel=rel, buttons=tuple(self.buttons), touch=False)

    def mouse_down(self, x: float, y: float, button: int = 1) -> None:
        self.mouse_move(x, y)
        self.buttons[button - 1] = 1
        self.post(pygame.MOUSEBUTTONDOWN, pos=self.mouse_pos, button=button, touch=False)

    def mouse_up(self, button: int = 1) -> None:
        self.buttons[button - 1] = 0
        self.post(pygame.MOUSEBUTTONUP, pos=self.mouse_pos, button=button, touch=False)

    def wheel(self, px: float, py: float, flipped: bool = False) -> None:
        """One wheel event at the current pointer position (precise values, like SDL's)."""
        self.post(pygame.MOUSEWHEEL, x=int(px), y=int(py), precise_x=float(px), precise_y=float(py),
                  flipped=flipped, which=0, touch=False)

    def finger(self, kind: str, fid: int, x: float, y: float) -> None:
        surf = pygame.display.get_surface()  # the whole window: phone, pill bar and panel
        win_w, win_h = surf.get_size() if surf is not None else (1, 1)
        p = self.win(x, y)
        t = {"down": pygame.FINGERDOWN, "move": pygame.FINGERMOTION, "up": pygame.FINGERUP}[kind]
        self.post(t, touch_id=1, finger_id=fid, x=p[0] / win_w, y=p[1] / win_h, dx=0.0, dy=0.0,
                  pressure=0.0 if kind == "up" else 1.0)

    def pad(self, contacts: list[tuple[int, bool, float, float]], size_mm: tuple[float, float] = (120.0, 80.0)) -> None:
        """A raw touchpad report: contacts (id, touching, x mm, y mm), as padraw delivers them."""
        hook = viewer.DEV.get("pad")
        if hook is not None:
            hook(0, [list(c) for c in contacts], len(contacts), list(size_mm))

    def play(self, steps: list[tuple[float, Callable[[], None]]]) -> None:
        """Run (seconds from now, action) steps on time."""
        t0 = time.perf_counter()
        for at, action in steps:
            delay = t0 + at - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            action()

    # -- the phone -----------------------------------------------------------------------------------
    def run_coro(self, coro: Any, timeout: float = 30.0) -> Any:
        m = self.mirror()
        return asyncio.run_coroutine_threadsafe(coro, m._loop).result(timeout)

    def launch(self, bundle_id: str) -> None:
        """Open an app (killing a running copy first) through pymobiledevice3's own CLI: it brings
        up a tunnel of its own. (Over the viewer's tunnel the instruments service often never
        answers.)"""
        import subprocess

        from phonyscreen.launcher import pmd3_cmd

        res = subprocess.run(pmd3_cmd("developer", "dvt", "launch", bundle_id), capture_output=True, text=True,
                             timeout=60)
        if "launched" not in res.stdout + res.stderr:
            raise RuntimeError(f"couldn't launch {bundle_id}: {(res.stdout + res.stderr)[-300:]}")

    def home(self) -> None:
        self.mirror().post_input("button", viewer.HOME_BUTTON)

    def screenshot(self, path: str, scale: float = 0.5) -> None:
        """The current picture as a PNG (for the developer's eyes only; keep it out of the repo)."""
        from PIL import Image

        m = self.mirror()
        with m.slot_lock:
            data, w, h, vw, vh = m.slot[:5]
        img = Image.frombuffer("RGB", (w, h), data, "raw", "RGB", 0, 1).crop((0, 0, vw, vh))
        if scale != 1:
            img = img.resize((max(1, int(vw * scale)), max(1, int(vh * scale))))
        img.save(path)


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    script, viewer_args = argv[0], argv[1:]
    d = Driver()
    ns = runpy.run_path(script)
    run = ns["run"]

    def worker() -> None:
        try:
            d.wait_ready()
            run(d)
        except BaseException as e:  # noqa: BLE001 - reported below
            d.failed = e
            import traceback

            traceback.print_exc()
        finally:
            pygame.event.post(pygame.event.Event(pygame.QUIT))

    # the wheel handler asks pygame where the pointer is: answer with the driver's pointer
    pygame.mouse.get_pos = lambda: d.mouse_pos  # type: ignore[assignment]
    threading.Thread(target=worker, daemon=True, name="devdrive").start()
    rc = viewer.main(["--lab", *viewer_args])
    return 1 if d.failed else rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
