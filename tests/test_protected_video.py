"""Protected video (v0.6): the iPhone blanks DRM video in the stream while its sound still plays (Netflix,
2026-12-12). A picture that goes fully black with the sound playing, for some seconds, gets a quiet note:
"If this is a protected video, watch it on the iPhone". Not a dark app, not a fade, not a stream that
starts black, not a screen that's asleep."""
import sys
import time

import pygame
import pytest

from phonyscreen import overlays, style, viewer
from tests.test_lab_smoke import H, PAD_W, W
from tests.test_overlays import run_window

T = overlays.PROTECTED_SECONDS


def watch(*frames):
    """A BlackWithSound fed (black, sound, t) frames."""
    b = viewer.BlackWithSound()
    for black, sound, t in frames:
        b.frame(black, sound, t)
    return b


def test_black_after_a_picture_with_sound_shows_the_note_after_a_while():
    b = watch((False, True, 0.0), (True, True, 1.0))
    assert not b.showing(True, True, 1.0 + T - 0.1)  # a fade to black is over by then
    assert b.showing(True, True, 1.0 + T)


def test_still_black_with_no_new_frames_counts_from_when_it_went_black():
    b = watch((False, True, 0.0), (True, True, 1.0), (True, True, 1.5))
    assert b.showing(True, True, 1.0 + T)


def test_no_note_without_sound():
    assert not watch((False, False, 0.0), (True, False, 1.0)).showing(False, True, 10.0)  # silent and black
    b = watch((False, True, 0.0), (True, True, 1.0))
    assert not b.showing(False, True, 10.0)  # the sound stopped


def test_no_note_when_it_went_black_in_silence_and_the_sound_came_later():
    b = watch((False, False, 0.0), (True, False, 1.0), (True, True, 2.0))
    assert not b.showing(True, True, 10.0)


def test_no_note_for_a_stream_that_starts_black():
    assert not watch((True, True, 0.0), (True, True, 1.0)).showing(True, True, 10.0)


def test_no_note_while_the_screen_is_asleep():
    assert not watch((False, True, 0.0), (True, True, 1.0)).showing(True, False, 10.0)


def test_a_picture_puts_the_note_away():
    b = watch((False, True, 0.0), (True, True, 1.0), (False, True, 9.0))
    assert not b.showing(True, True, 10.0)
    b.frame(True, True, 10.0)  # black again: the time starts over
    assert not b.showing(True, True, 10.0 + T - 0.1) and b.showing(True, True, 10.0 + T)


def test_reset_forgets_the_picture():
    b = watch((False, True, 0.0))
    b.reset()
    b.frame(True, True, 1.0)
    assert not b.showing(True, True, 10.0)


def test_the_note_fits_the_picture():
    pygame.init()
    style.reset()
    try:
        for ui, (w, h) in ((1.0, (300, 650)), (1.5, (420, 912))):
            s = pygame.Surface((w, h), pygame.SRCALPHA)
            viewer.draw_protected(s, 0, w, h, ui)
            box = s.get_bounding_rect()
            assert box.w and box.w <= w - 40 and abs(box.centerx - w // 2) <= 1 and abs(box.centery - h // 2) <= 1
    finally:  # fonts die with pygame.quit(): leave none behind for the next test
        pygame.quit()
        style.reset()
        viewer._OVERLAYS.clear()


def _frame(mirror, value, seq):
    with mirror.slot_lock:
        mirror.slot = (bytes([value]) * (PAD_W * H * 3), PAD_W, H, W, H, time.perf_counter(), seq)
    pygame.event.post(pygame.event.Event(viewer.NEWFRAME))


def _run(monkeypatch, tmp_path, sound):
    monkeypatch.setattr(overlays, "PROTECTED_SECONDS", 0.5)  # BlackWithSound lives there
    drawn = []
    real = viewer.draw_protected
    monkeypatch.setattr(viewer, "draw_protected", lambda *a: (drawn.append(time.perf_counter()), real(*a)))
    seen = {}

    def script(mirror):
        mirror.audible_t = time.perf_counter() if sound else -1e9
        _frame(mirror, 180, 2)  # a picture
        time.sleep(0.3)
        mirror.audible_t = time.perf_counter() if sound else -1e9
        _frame(mirror, 0, 3)  # all black
        end = time.perf_counter() + 1.5
        while time.perf_counter() < end:
            if sound:
                mirror.audible_t = time.perf_counter()
            time.sleep(0.05)
        seen["black"] = len(drawn)
        _frame(mirror, 180, 4)  # the picture is back
        time.sleep(0.4)
        seen["after"] = len(drawn)

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True})
    return seen


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_window_shows_the_note_and_puts_it_away(monkeypatch, tmp_path):
    seen = _run(monkeypatch, tmp_path, sound=True)
    assert seen["black"] > 0  # shown without new frames from the phone
    assert seen["after"] == seen["black"]  # gone with the picture


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_window_shows_no_note_without_sound(monkeypatch, tmp_path):
    assert _run(monkeypatch, tmp_path, sound=False) == {"black": 0, "after": 0}
