"""Helpers for tests that run a real window loop (`viewer.main`, `SetupWindow.run`) on SDL's dummy
driver. Such a loop only ends on a QUIT event, so a test must never be able to forget it: on
2026-12-02 a setup-window test's helper thread died before posting QUIT on GitHub's slower runner
(the window wasn't open yet after its fixed 0.8 s sleep) and the Tests step hung until its timeout.

- `post_quit()` never raises (pygame may not be initialised yet, or any more).
- `wait_for_surface()` / `wait_until()` poll instead of sleeping a fixed time.
- `deadline()` wraps the loop: past `seconds` it posts QUIT every 0.2 s and fails the test; if the
  loop still runs `KILL_GRACE` later (stuck outside its event loop), it prints every thread's stack
  and ends the test process, so CI fails within minutes instead of hanging.
"""

import contextlib
import faulthandler
import os
import sys
import threading
import time

import pygame

LOOP_DEADLINE = 60.0  # s: the longest window test takes a few seconds locally
KILL_GRACE = 30.0


def mouse_goes_through(hwnd: int) -> None:
    """The real mouse never reaches this test window: it may be over it, and on the cards it holds them still (a run failed for
    it, 2026-12-24). What a test sends to the window itself still arrives."""
    import ctypes

    u = ctypes.WinDLL("user32")
    u.GetWindowLongPtrW.argtypes, u.GetWindowLongPtrW.restype = [ctypes.c_void_p, ctypes.c_int], ctypes.c_ssize_t
    u.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
    u.SetWindowLongPtrW(hwnd, -20, u.GetWindowLongPtrW(hwnd, -20) | 0x20)  # GWL_EXSTYLE, WS_EX_TRANSPARENT


def post_quit() -> bool:
    try:
        pygame.event.post(pygame.event.Event(pygame.QUIT))
        return True
    except pygame.error:  # video system not initialised (not yet, or not any more)
        return False


def wait_until(cond, timeout: float = 20.0, what: str = "condition"):
    """Poll `cond()` until it returns something truthy; return that value."""
    end = time.monotonic() + timeout
    while True:
        with contextlib.suppress(pygame.error):
            value = cond()
            if value:
                return value
        if time.monotonic() > end:
            raise TimeoutError(f"timed out after {timeout:.0f} s waiting for {what}")
        time.sleep(0.02)


def find_live(cls, ready=lambda o: True, what: str = "", timeout: float = 20.0):
    """The first live object of `cls` for which `ready(o)` holds, waiting for it. A script's fixed sleep after a
    click and then a lookup of what it opened failed with a KeyError on slow CI runners (roadmap 10f): the sleep
    stays as the least wait, this waits on when the window took longer."""
    import gc

    gc.collect()  # (an earlier test's window can still be uncollected garbage: never take its objects)
    return wait_until(lambda: next((o for o in gc.get_objects() if isinstance(o, cls) and ready(o)), None),
                      timeout, what or cls.__name__)


def wait_for_surface(timeout: float = 20.0) -> pygame.Surface:
    return wait_until(pygame.display.get_surface, timeout, "the window to open")


def surface_size():
    """The window's size, or None while it isn't there (not open yet, or being recreated)."""
    with contextlib.suppress(pygame.error):
        surface = pygame.display.get_surface()
        if surface is not None:
            return surface.get_size()
    return None


def wait_for_size(ok=lambda size: True, timeout: float = 20.0, settle: float = 0.3, what: str = "the window's size"):
    """The window's size once `ok(size)` holds and the size has stayed the same for `settle` s."""
    end = time.monotonic() + timeout
    last, since = None, time.monotonic()
    while True:
        size = surface_size()
        now = time.monotonic()
        if size != last:
            last, since = size, now
        elif size is not None and ok(size) and now - since >= settle:
            return size
        if now > end:
            raise TimeoutError(f"timed out after {timeout:.0f} s waiting for {what} (last: {last})")
        time.sleep(0.02)


@contextlib.contextmanager
def deadline(seconds: float = LOOP_DEADLINE, what: str = "the window loop"):
    done = threading.Event()
    fired = []

    def watch():
        if done.wait(seconds):
            return
        fired.append(True)
        kill_at = time.monotonic() + KILL_GRACE
        while not done.wait(0.2):
            post_quit()
            if time.monotonic() > kill_at:
                sys.stderr.write(f"\n{what} still runs {seconds + KILL_GRACE:.0f} s after it started and "
                                 "ignores QUIT: ending the test run\n")
                faulthandler.dump_traceback(all_threads=True)
                sys.stderr.flush()
                os._exit(3)

    threading.Thread(target=watch, daemon=True, name="window-loop-deadline").start()
    try:
        yield
    finally:
        done.set()
    if fired:
        raise AssertionError(f"{what} ran past its {seconds:.0f} s deadline; the test had to close it")
