"""What a frame costs with Settings open (roadmap 10d, 2026-12-19): the iPhone sends one every 17 ms, and one that
arrives while the window is busy is never shown. The PC's inputs are looked up once, not on every frame."""
import os
import threading
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import config, inputdevices, panel, viewer  # noqa: E402
from tests.test_recovery import WindowMirror  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402


def with_window(tmp_path, monkeypatch, body):
    """The real window loop with Settings open; ``body(panel, phone, frame)`` on a thread, ``frame()`` = one more
    picture from the phone, drawn by the window when it returns."""
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")
    phone, panels, errors = WindowMirror(90), [], []
    real_draw, real_flip, flips = panel.SettingsPanel.draw, pygame.display.flip, []

    def draw(self, *a, **k):
        real_draw(self, *a, **k)
        if self not in panels:
            panels.append(self)

    def flip():
        real_flip()
        flips.append(phone.stats.shown[-1] if phone.stats.shown else None)

    monkeypatch.setattr(panel.SettingsPanel, "draw", draw)
    monkeypatch.setattr(pygame.display, "flip", flip)

    def frame():
        shown, data = len(phone.stats.shown), phone.slot
        with phone.slot_lock:
            phone.slot = (*data[:5], time.perf_counter(), data[6] + 1)
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        wait_until(lambda: len(phone.stats.shown) > shown and flips and flips[-1] == phone.stats.shown[-1],
                   what="the frame")

    def run():
        try:
            wait_until(lambda: phone.display_map is not None, what="the first picture")
            pygame.event.post(pygame.event.Event(viewer.TRAY_EVENT, action="settings"))
            wait_until(lambda: panels, what="Settings")
            body(panels[0], phone, frame)
        except BaseException as e:  # noqa: BLE001 - raised below
            errors.append(e)
        finally:
            post_quit()

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        box["mirror"] = phone
        ready.set()
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        threading.Thread(target=run, daemon=True).start()
        while not box.get("quit"):
            time.sleep(0.02)

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    with deadline():
        assert viewer.main([]) == 0
    if errors:
        raise errors[0]


def test_the_inputs_are_looked_up_once(tmp_path, monkeypatch):
    """Meant to be once per run since 2026-12-10, but the result was kept in a list made anew on every turn of the
    window loop: ~2 ms on every frame with Settings open."""
    calls = []
    monkeypatch.setattr(inputdevices, "detect", lambda: calls.append(1) or ("dev_mouse",))

    def body(sp, phone, frame):
        for _ in range(5):
            frame()
        sp.page = "Input"
        frame()
        assert sp._shown == ("dev_mouse",)  # (and the Input page has them)

    with_window(tmp_path, monkeypatch, body)
    assert len(calls) == 1
