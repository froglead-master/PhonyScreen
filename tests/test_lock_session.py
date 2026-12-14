"""Lock the iPhone when the session ends (v0.6 R12): the video stream keeps the iPhone awake, so a session
used to end with it unlocked. Lock is a toggle: pressed only while the phone reports its screen on."""
import asyncio
import ctypes
import sys
import time

import pygame
import pytest

from phonyscreen import panel, viewer
from tests.test_overlays import run_window


def _mirror(backlight):
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m.backlight = backlight
    pressed = []

    async def press(page, code, hold=0.05):
        pressed.append((page, code))

    m._press_button = press
    return m, pressed


@pytest.mark.parametrize("light, locks", [
    ("activeOn", True), ("activeDimmed", True),  # in use, or dimming before Auto-Lock
    ("inactiveOn", False), ("off", False),  # asleep: a press would wake it
    (None, False),  # the phone reports no screen state: never guess
])
def test_lock_only_while_the_screen_is_on(light, locks):
    m, pressed = _mirror(light)
    assert asyncio.run(m.lock_phone("test")) is locks
    assert pressed == ([viewer.vs._BTN_LOCK] if locks else [])


def test_defaults_and_settings_rows():
    d = viewer.DEFAULT_SETTINGS
    assert d["lock_on_windows_lock"] is True and d["lock_on_quit"] is True and d["when_hidden"] == "mirror"
    rows = {r.key: r for r in panel.page_rows("Privacy", {})}  # (General until v0.7)
    assert rows["lock_on_windows_lock"].kind == rows["lock_on_quit"].kind == "toggle"
    assert [k for k, _l, _e in rows["when_hidden"].options] == list(viewer.WHEN_HIDDEN)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_lock_and_hide_ask_for_a_lock(monkeypatch, tmp_path):
    asked = []

    def script(mirror):
        mirror.request_lock = lambda why: asked.append(why)
        pygame.event.post(pygame.event.Event(viewer.SESSION_EVENT, change="unlock"))
        pygame.event.post(pygame.event.Event(viewer.SESSION_EVENT, change="lock"))
        time.sleep(0.4)

    run_window(monkeypatch, tmp_path, script)
    assert asked == ["Windows locked"]  # an unlock asks nothing


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_lock_setting_off(monkeypatch, tmp_path):
    asked = []

    def script(mirror):
        mirror.request_lock = lambda why: asked.append(why)
        pygame.event.post(pygame.event.Event(viewer.SESSION_EVENT, change="lock"))
        time.sleep(0.4)

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"lock_on_windows_lock": False}})
    assert asked == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_quitting_sets_lock_on_stop(monkeypatch, tmp_path):
    seen = {}

    def script(mirror):
        seen["m"] = mirror
        pygame.event.post(pygame.event.Event(pygame.QUIT))
        time.sleep(0.3)

    run_window(monkeypatch, tmp_path, script)
    assert seen["m"].lock_on_stop is True
    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"lock_on_quit": False}})
    assert seen["m"].lock_on_stop is False


def test_teardown_locks_unless_the_connection_was_lost():
    for lost, want in ((None, ["lock"]), ("the phone stopped answering", [])):
        m = viewer.LeanMirror.__new__(viewer.LeanMirror)
        m.lost, m.lock_on_stop, m._phone_muted = lost, True, False
        m._clipboard_monitor = None
        log = []

        async def nothing(*a, **k):
            pass

        async def lock(why):
            log.append("lock")
            return True

        m._close_mute_hid = m._stop_lean_audio = m._stop_hid = m._stop_video = nothing
        m.lock_phone = lock
        m._video_lock = None

        async def main():
            m._video_lock = asyncio.Lock()
            m._rsd = None
            orig = viewer.vs.DisplayService.stop_all_streams
            viewer.vs.DisplayService.stop_all_streams = staticmethod(nothing)
            try:
                await m._teardown()
            finally:
                viewer.vs.DisplayService.stop_all_streams = orig

        asyncio.run(main())
        assert log == want


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_session_watcher_reports_windows_lock():
    """The real watcher: a session-change message as Windows sends it reaches on_change."""
    from phonyscreen import session

    got = []
    w = session.SessionWatcher(got.append)
    assert w.start() and w.hwnd
    user32 = ctypes.WinDLL("user32")
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    user32.SendMessageW(w.hwnd, session.WM_WTSSESSION_CHANGE, session.WTS_SESSION_LOCK, 1)
    user32.SendMessageW(w.hwnd, session.WM_WTSSESSION_CHANGE, 0x5, 1)  # a logon: nothing
    user32.SendMessageW(w.hwnd, session.WM_WTSSESSION_CHANGE, session.WTS_SESSION_UNLOCK, 1)
    w.stop()
    assert got == ["lock", "unlock"]
