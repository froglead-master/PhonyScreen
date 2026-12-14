"""What draws over what in the real window (SDL dummy driver, fake phone)."""

import os
import threading
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import chrome, config, viewer  # noqa: E402
from tests.test_lab_smoke import H, W, FakeMirror  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402


def run_window(monkeypatch, tmp_path, script, saved=None, cfg=None, box_extra=None):
    """The real window loop with a fake phone; ``script(mirror)`` runs on a thread, then it quits.
    ``saved`` (a list) collects what the window writes to config.json; ``cfg`` is what it reads."""
    mirror = FakeMirror()
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: dict(cfg or {}))
    monkeypatch.setattr(config, "update_config", lambda **kw: saved.append(kw) if saved is not None else None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        box["mirror"] = mirror
        box.update(box_extra or {})  # e.g. "reconnecting" from the start
        mirror.box = box  # (the script can change the backend's state)
        ready.set()
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    errors = []
    ended = threading.Event()  # the window loop is over

    def runner():
        try:
            for _ in range(500):  # until the window loop is up
                if mirror.display_map is not None:
                    break
                time.sleep(0.02)
            time.sleep(0.3)
            script(mirror)
        except Exception as e:  # pragma: no cover
            errors.append(e)
        finally:
            # not once the window ended by itself (the close button, the tray's Quit): the QUIT would
            # wait for the next test's window and close that one (2026-12-09)
            wait_until(lambda: ended.is_set() or post_quit(), what="pygame to take the QUIT")

    threading.Thread(target=runner, daemon=True).start()
    try:
        with deadline():
            assert viewer.main([]) == 0
    finally:
        ended.set()
    assert not errors
    return mirror


class Recorder:
    seconds = 17.0

    def stop(self):
        return None


def test_menu_draws_over_the_recording_badge(monkeypatch, tmp_path):
    """While recording, the "Recording 0:17" badge hid "Stop recording" in the "⋯" menu."""
    got = {}

    def script(mirror):
        mirror.recorder = Recorder()
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        st = chrome.BarState(recording=True)
        more = chrome.bar_rects(lay, st)["more"]
        for t in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            kw = {"rel": (0, 0), "buttons": (0, 0, 0)} if t == pygame.MOUSEMOTION else {"button": 1}
            pygame.event.post(pygame.event.Event(t, pos=more.center, touch=False, **kw))
            time.sleep(0.05)
        time.sleep(0.6)
        st.menu_on = True
        box, rows = chrome.menu_rects(lay, st)
        surf = pygame.display.get_surface().copy()
        got["rows"] = {k: r for k, r in rows.items()}
        got["box"] = box
        got["surf"] = surf
        if os.environ.get("OVERLAY_DUMP"):
            pygame.image.save(surf, os.environ["OVERLAY_DUMP"])
        # where the badge sits: centred, near the top of the screen
        badge_y = lay.screen.top + max(44, int(H * 0.065))
        got["badge_y"] = badge_y

    run_window(monkeypatch, tmp_path, script)
    surf, box = got["surf"], got["box"]
    assert "record" in got["rows"]
    # every pixel of the menu box that overlaps the badge's band must be the menu's, not the red badge
    reds = 0
    for y in range(max(box.top + 4, got["badge_y"]), min(box.bottom - 4, got["badge_y"] + 30)):
        for x in range(box.left + 40, box.right - 4, 3):  # right of the menu's own (red) record icon
            r, g, b = surf.get_at((x, y))[:3]
            if r > g + 12:  # the badge's red, even faintly through the menu
                reds += 1
    assert reds == 0


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()
