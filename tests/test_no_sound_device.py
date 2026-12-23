"""A PC with no sound output (2026-12-13, found on GitHub's runners): opening a sound device waits 8 s and
fails, again on every try. pygame.init() opens one for pygame's mixer, so the window opened 8 s late; the mirror
opened the player on its asyncio loop, so the picture and the input froze 8 s each time the streams started."""

import asyncio
import os
import threading
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import mirror, setupwin, style  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_for_surface, wait_until  # noqa: E402


class SlowPlayer:
    """Opens its device in ``open_s`` seconds, like SDL with no sound output (8 s there)."""

    def __init__(self, open_s=0.3, ok=True):
        self.open_s, self.ok = open_s, ok
        self.opened = threading.Event()
        self.go = None  # an Event: the open waits for it
        self.closed = 0

    def start(self):
        if self.go is not None:
            self.go.wait(5)
        time.sleep(self.open_s)
        self.opened.set()
        return self.ok

    def close(self):
        self.closed += 1


def test_the_loop_keeps_running_while_the_sound_device_opens():
    async def main():
        player, ticks = SlowPlayer(), []

        async def ticker():
            while not player.opened.is_set():
                ticks.append(time.perf_counter())
                await asyncio.sleep(0.01)

        tick = asyncio.create_task(ticker())
        ok = await mirror.start_player(player)
        await tick
        return ok, ticks, player

    ok, ticks, player = asyncio.run(main())
    assert ok and player.closed == 0
    assert len(ticks) >= 10  # the loop ran on (the picture, the input) while the device opened
    assert max(b - a for a, b in zip(ticks, ticks[1:])) < 0.2


def test_a_cancel_while_it_opens_closes_the_player_once_open():
    async def main():
        player = SlowPlayer()
        task = asyncio.create_task(mirror.start_player(player))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert player.closed == 0  # still opening: closed by its thread once open
        await asyncio.to_thread(player.opened.wait, 5)
        await asyncio.to_thread(wait_until, lambda: player.closed, 5, "the late close")
        return player

    assert asyncio.run(main()).closed == 1  # never left playing for the garbage collector


def test_a_cancel_after_it_opened_but_before_the_answer_closes_it():
    async def main():
        player = SlowPlayer(open_s=0.0)
        player.go = threading.Event()
        task = asyncio.create_task(mirror.start_player(player))
        await asyncio.sleep(0.05)  # the task waits for its thread, the thread for go
        player.go.set()
        player.opened.wait(5)
        # The open has returned (its thread had all of this time to hand the answer over), and this blocks
        # the loop, so the task can't take the answer yet. (A cancel right after the open often came too late:
        # the task had the answer already; 2026-12-13, CI's Arm64 runner.)
        time.sleep(0.2)
        assert not task.done()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return player

    assert asyncio.run(main()).closed == 1


def test_a_failed_open_is_no_sound_and_nothing_to_close():
    player = SlowPlayer(open_s=0.0, ok=False)
    assert asyncio.run(mirror.start_player(player)) is False
    assert player.closed == 0


def _no_sound_device(monkeypatch):
    """pygame.init() and the mixer's init count as opening a sound device."""
    opened = []
    pygame.mixer.quit()  # (a test before this one may have left it on: it depended on their order)
    monkeypatch.setattr(pygame, "init", lambda: opened.append("pygame.init"))
    monkeypatch.setattr(pygame.mixer, "init", lambda *a, **k: opened.append("mixer.init"))
    return opened


def test_the_window_opens_no_sound_device(monkeypatch, tmp_path):
    opened = _no_sound_device(monkeypatch)
    seen = {}
    run_window(monkeypatch, tmp_path, lambda m: seen.update(mixer=pygame.mixer.get_init(), font=pygame.font.get_init()))
    assert opened == [] and seen == {"mixer": None, "font": True}


def test_the_setup_window_opens_no_sound_device(monkeypatch):
    opened = _no_sound_device(monkeypatch)
    win = setupwin.SetupWindow(setupwin.SetupFlow({"apple": lambda: (False, "")}))
    seen = {}

    def script():
        try:
            wait_for_surface()
            seen.update(mixer=pygame.mixer.get_init(), font=pygame.font.get_init())
        finally:
            wait_until(post_quit, what="pygame to take the QUIT")

    threading.Thread(target=script, daemon=True).start()
    with deadline():
        assert win.run() is False
    assert opened == [] and seen == {"mixer": None, "font": True}


def test_init_pygame_starts_the_display_and_fonts_only():
    pygame.quit()
    style.init_pygame()
    try:
        assert pygame.display.get_init() and pygame.font.get_init()
        assert pygame.mixer.get_init() is None and not pygame.joystick.get_init()
    finally:
        pygame.quit()
