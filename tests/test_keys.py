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


# -- TEXTINPUT (2026-12-08): Unicode input comes without a KEYDOWN -------------------------------------
def test_typed_text_skips_only_the_keydowns_own_character():
    t = viewer.TypedText()
    t.key_down("ı", 1.0)
    assert t.to_send("ı", 1.01) == ""  # sent on KEYDOWN
    assert t.to_send("ı", 1.02) == "ı"  # a second one is new text
    t.key_down("a", 2.0)
    assert t.to_send("b", 2.01) == "b"
    t.key_down("a", 3.0)
    assert t.to_send("a", 3.0 + viewer.TypedText.WINDOW + 0.1) == "a"  # not its KEYDOWN's any more
    t.key_down("", 4.0)  # F5, Esc ...: no character
    assert t.to_send("x", 4.0) == "x"


def test_text_input_events_like_keydown():
    K = lambda c: [("key", True, ord(c)), ("key", False, ord(c))]  # noqa: E731
    assert viewer.text_input_events("iI.") == K("i") + K("I") + K(".")
    assert viewer.text_input_events("ıİç") == [("type_text", "ıİç")]
    assert viewer.text_input_events("a😀b\n") == K("a") + [("type_text", "😀")] + K("b")


def test_textinput_reaches_the_phone_once(monkeypatch, tmp_path):
    seen = {}

    def batch(*events):  # one batch, like SDL queues them
        for t, kw in events:
            pygame.event.post(pygame.event.Event(t, **kw))
        time.sleep(0.1)

    def script(mirror):
        dn = dict(key=pygame.K_i, mod=0, scancode=12)
        # Turkish Q: the I key gives ı on KEYDOWN and TEXTINPUT
        batch((pygame.KEYDOWN, dict(dn, unicode="ı")), (pygame.TEXTINPUT, dict(text="ı")),
              (pygame.KEYUP, dict(dn, unicode="")))
        # Shift+I and "." as keys
        batch((pygame.KEYDOWN, dict(dn, mod=pygame.KMOD_LSHIFT, unicode="I")), (pygame.TEXTINPUT, dict(text="I")),
              (pygame.KEYUP, dict(dn, mod=pygame.KMOD_LSHIFT, unicode="")))
        # Unicode input: TEXTINPUT only
        batch(*[(pygame.TEXTINPUT, dict(text=c)) for c in "iIıİç"])
        time.sleep(0.4)
        seen["posted"] = [e for _, e in mirror.posted if e[0] in ("key", "type_text")]

    mirror, state, _ = run_window(monkeypatch, tmp_path, script)
    assert not state["errors"]
    I = viewer.text_input_events  # noqa: E741
    assert seen["posted"] == ([("type_text", "ı")] + [("key", True, ord("I")), ("key", False, ord("I"))]
                              + I("i") + I("I") + I("ı") + I("İ") + I("ç"))
