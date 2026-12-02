"""Keys in the real window loop (SDL dummy driver, fake phone): Esc never quits PhonyScreen."""

import os
import threading
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import config, viewer  # noqa: E402
from tests.test_lab_smoke import FakeMirror  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402


def run_window(monkeypatch, tmp_path, script):
    mirror = FakeMirror()
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        box["mirror"] = mirror
        ready.set()
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    state = {"quit_by_test": False, "errors": []}

    def runner():
        try:
            for _ in range(500):  # until the window loop is up
                if mirror.display_map is not None:
                    break
                time.sleep(0.02)
            time.sleep(0.3)
            script(mirror)
        except Exception as e:  # pragma: no cover
            state["errors"].append(e)
        finally:
            state["quit_by_test"] = True
            wait_until(post_quit, what="pygame to take the QUIT")

    threading.Thread(target=runner, daemon=True).start()
    t0 = time.perf_counter()
    with deadline():
        assert viewer.main([]) == 0
    return mirror, state, time.perf_counter() - t0


def key(k, mod=0, unicode=""):
    for t in (pygame.KEYDOWN, pygame.KEYUP):
        pygame.event.post(pygame.event.Event(t, key=k, mod=mod, unicode=unicode, scancode=0))
        time.sleep(0.05)


def test_esc_never_quits(monkeypatch, tmp_path):
    seen = {}

    def script(mirror):
        key(pygame.K_ESCAPE, unicode="\x1b")
        key(pygame.K_ESCAPE, unicode="\x1b")
        time.sleep(0.6)
        seen["after_esc"] = list(mirror.posted)

    mirror, state, _ = run_window(monkeypatch, tmp_path, script)
    assert state["quit_by_test"] and not state["errors"]  # the window was still open when the test closed it
    esc = [e for _, e in seen["after_esc"] if e[0] == "key" and e[2] == 0xFF1B]
    assert esc == [("key", True, 0xFF1B), ("key", False, 0xFF1B)] * 2  # went to the phone instead


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()


def test_ctrl_plus_minus_zero_go_to_the_phone(monkeypatch, tmp_path):
    """The size shortcuts are gone (2026-12-02): Ctrl+= / Ctrl+- / Ctrl+0 are Cmd shortcuts on the phone."""
    seen = {}

    def script(mirror):
        seen["h0"] = mirror.target_height
        for k in (pygame.K_EQUALS, pygame.K_MINUS, pygame.K_0):
            key(k, mod=pygame.KMOD_LCTRL)
        time.sleep(0.5)
        seen["posted"] = list(mirror.posted)
        seen["h1"] = mirror.target_height

    mirror, state, _ = run_window(monkeypatch, tmp_path, script)
    keys = [e for _, e in seen["posted"] if e[0] == "key"]
    for k in (pygame.K_EQUALS, pygame.K_MINUS, pygame.K_0):
        assert [("key", True, viewer.CMD_KEYSYM), ("key", True, k), ("key", False, k),
                ("key", False, viewer.CMD_KEYSYM)] == keys[:4]
        keys = keys[4:]
    assert seen["h1"] == seen["h0"]  # the phone's size didn't change
