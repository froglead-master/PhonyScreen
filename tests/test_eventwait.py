"""The window loop's wait (winwindow.EventWaiter, optimizations 2026-12-11): no polling, woken at once by
events other threads post, an empty list after a timeout."""

import os
import sys
import threading
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import winwindow  # noqa: E402


@pytest.fixture
def window():
    pygame.init()
    pygame.display.set_mode((50, 50))
    yield
    pygame.quit()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' wait")
def test_a_posted_event_wakes_the_wait_at_once(window):
    w = winwindow.EventWaiter()
    assert w.ok
    pygame.event.get()

    def post():
        time.sleep(0.2)
        pygame.event.post(pygame.event.Event(pygame.USEREVENT, n=1))

    threading.Thread(target=post).start()
    t0 = time.perf_counter()
    events = w.wait(2000)
    waited = time.perf_counter() - t0
    assert [e.type for e in events if e.type == pygame.USEREVENT] == [pygame.USEREVENT]
    assert 0.15 < waited < 0.6  # woken by the post, not by the 2 s timeout


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' wait")
def test_timeout_gives_nothing_and_waiting_costs_no_cpu(window):
    w = winwindow.EventWaiter()
    pygame.event.get()
    c0, t0 = time.process_time(), time.perf_counter()
    got = [e for e in w.wait(300) if e.type != pygame.WINDOWEVENT and e.type < pygame.USEREVENT]
    assert time.perf_counter() - t0 >= 0.25
    assert time.process_time() - c0 < 0.05  # blocked, not polling (pygame's wait polls every 1 ms)
    assert all(e.type != pygame.USEREVENT for e in got)


def test_queued_events_come_back_without_waiting(window):
    w = winwindow.EventWaiter()
    pygame.event.post(pygame.event.Event(pygame.USEREVENT, n=2))
    t0 = time.perf_counter()
    events = w.wait(1000)
    assert time.perf_counter() - t0 < 0.2 and any(e.type == pygame.USEREVENT for e in events)


def test_post_is_wrapped_once():
    winwindow.EventWaiter()
    first = pygame.event.post
    winwindow.EventWaiter()
    assert pygame.event.post is first
