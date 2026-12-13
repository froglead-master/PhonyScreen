"""PhonyScreen's own volume (v0.6 R18): F11 / F12 change it while the iPhone's speaker is muted and its sound
plays on the PC (the iPhone's volume key would un-mute it, so they did nothing before); a pill shows the level."""
import struct
import sys
import time

import pygame
import pytest

from phonyscreen import audio, panel, viewer
from tests.test_overlays import run_window


def test_scaled_volume():
    pcm = struct.pack("<4h", 1000, -1000, 32767, -32768)
    assert audio.scaled(pcm, 1.0) is pcm  # full volume: untouched
    assert struct.unpack("<4h", audio.scaled(pcm, 0.5)) == (250, -250, 8191, -8192)  # level²: a quarter
    assert struct.unpack("<4h", audio.scaled(pcm, 0.0)) == (0, 0, 0, 0)
    p = audio.AudioPlayer()
    p.set_level(1.7)
    assert p.level == 1.0
    p.set_level(-1)
    assert p.level == 0.0


def test_volume_steps():
    assert viewer.volume_step(1.0, 1) == 1.0 and viewer.volume_step(0.0, -1) == 0.0
    assert viewer.volume_step(1.0, -1) == 15 / 16
    assert viewer.volume_step(0.5, 1) == 9 / 16
    assert viewer.volume_step(0.33, 1) == 6 / 16  # off-grid (the slider): onto the grid


def test_sound_page_has_the_volume():
    row = next(r for r in panel.page_rows("Sound", {}) if r.key == "pc_volume")
    assert row.kind == "slider" and row.lo == 0.0 and row.hi == 1.0
    assert viewer.DEFAULT_SETTINGS["pc_volume"] == 1.0


def test_pill_draws_every_level():
    pygame.init()
    from phonyscreen import style

    style.reset()
    try:
        for lv in (0.0, 0.3, 0.7, 1.0):
            s = viewer.volume_hud(lv, 1.5, 0.5)
            assert s.get_width() > s.get_height() > 0
    finally:  # fonts die with pygame.quit(): leave none behind for the next test
        pygame.quit()
        style.reset()


def _press(key):
    for t in (pygame.KEYDOWN, pygame.KEYUP):
        pygame.event.post(pygame.event.Event(t, key=key, mod=0, unicode="", scancode=0))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_f11_f12_are_pcs_volume_while_the_iphone_is_muted(monkeypatch, tmp_path):
    levels, saved = [], []

    def script(mirror):
        mirror.sound_here = True  # we muted the iPhone; its sound plays here
        mirror.set_pc_level = levels.append
        _press(pygame.K_F11)
        _press(pygame.K_F11)
        _press(pygame.K_F12)
        time.sleep(0.4)
        mirror.sound_here = False  # the sound went quiet: the iPhone is un-muted again
        _press(pygame.K_F12)
        time.sleep(0.4)

    run_window(monkeypatch, tmp_path, script, saved=saved)
    assert levels == [15 / 16, 14 / 16, 15 / 16]
    assert any((kw.get("settings") or {}).get("pc_volume") == 15 / 16 for kw in saved)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_f12_goes_to_the_iphone_otherwise(monkeypatch, tmp_path):
    got = {}

    def script(mirror):
        mirror.sound_here = False
        _press(pygame.K_F12)
        time.sleep(0.4)
        got["posted"] = [e for _t, e in mirror.posted]

    run_window(monkeypatch, tmp_path, script)
    assert ("button", viewer.vs._BTN_VOL_UP) in got["posted"]
