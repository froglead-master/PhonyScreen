"""The safety net for window-loop tests: a loop whose QUIT never comes is closed and fails the test."""

import os
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from tests.windowloop import deadline, post_quit  # noqa: E402


def test_post_quit_never_raises_without_a_window():
    pygame.quit()
    assert post_quit() is False


def test_a_loop_nobody_closes_is_closed_and_fails():
    pygame.init()
    pygame.display.set_mode((50, 50))
    t0 = time.monotonic()
    with pytest.raises(AssertionError, match="deadline"):
        with deadline(0.3):
            while not any(ev.type == pygame.QUIT for ev in pygame.event.get()):  # the forgotten QUIT
                time.sleep(0.01)
    assert time.monotonic() - t0 < 5


def test_a_loop_that_ends_in_time_passes():
    with deadline(5):
        time.sleep(0.05)


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()
