"""The tray icon, the close button's setting and the show / hide hotkey (v0.2, owner's choices 2026-12-09)."""

import os
import sys
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import panel, tray, viewer, winwindow  # noqa: E402
from tests.test_lab_smoke import H, W  # noqa: E402
from tests.test_overlays import Recorder, run_window  # noqa: E402


class FakeTray:
    instances: list = []

    def __init__(self, on_event, state):
        self.on_event, self.state = on_event, state
        self.ok, self.hotkey_ok, self.notes, self.stopped = True, True, [], False
        FakeTray.instances.append(self)

    def start(self):
        return True

    def stop(self):
        self.stopped = True

    def notify(self, title, text):
        self.notes.append(title)


@pytest.fixture
def fake_tray(monkeypatch):
    FakeTray.instances = []
    monkeypatch.delenv("PHONYSCREEN_NO_TRAY", raising=False)
    monkeypatch.setattr(tray, "Tray", FakeTray)
    calls = []
    monkeypatch.setattr(winwindow, "hide_window", lambda hwnd: calls.append("hide"))
    monkeypatch.setattr(winwindow, "show_window", lambda hwnd: calls.append("show"))
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: not calls or calls[-1] == "show")
    return calls


def close_button(mirror):
    from phonyscreen import chrome

    bz = viewer.bezel_width(W, H)
    lay = chrome.compute((W, H), bz, 1.0)
    pos = chrome.bar_rects(lay, chrome.BarState())["close"].center
    for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
        time.sleep(0.05)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_close_button_hides_and_the_tray_brings_it_back(monkeypatch, tmp_path, fake_tray):
    got = {}

    def script(mirror):
        close_button(mirror)
        time.sleep(0.4)
        got["after_close"] = list(fake_tray)
        t = FakeTray.instances[0]
        got["state_hidden"] = t.state()
        t.on_event("toggle")  # tray click / Win + Shift + I
        time.sleep(0.4)
        got["after_toggle"] = list(fake_tray)
        got["notes"] = list(t.notes)
        t.on_event("quit")
        time.sleep(0.4)

    saved = []
    run_window(monkeypatch, tmp_path, script, saved=saved)
    assert got["after_close"] == ["hide"]  # still running: the close button hid it
    assert got["state_hidden"][0] is False
    assert got["after_toggle"] == ["hide", "show"]
    assert got["notes"] == ["PhonyScreen is still running"]  # told once where it went
    assert {"tray_hint_shown": True} in saved
    assert FakeTray.instances[0].stopped  # the tray's Quit ended it and the icon went away


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_close_button_quits_with_the_setting_off(monkeypatch, tmp_path, fake_tray):
    def script(mirror):
        close_button(mirror)
        time.sleep(0.4)  # the window loop ends on the click; run_window waits for it

    # (until 2026-12-09 the setting never reached the window here, and the test passed on a QUIT left
    # over from the test before it)
    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"close_to_tray": False}})
    assert fake_tray == []  # nothing hidden: the close button quit
    assert FakeTray.instances[0].stopped


def test_settings_row_and_default():
    row = next(r for r in panel.page_rows("Window", {}) if r.key == "close_to_tray")
    assert row.kind == "toggle"
    assert viewer.load_settings({})["close_to_tray"] is True
    assert tray.HOTKEY_TEXT == "Win + Shift + I"


def test_tray_icon_png():
    png = tray.icon_png(32)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 200


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()


# -- "Pause while hidden in the tray" (owner 2026-12-09): streams stop, the connection stays -----------
PAUSE_ON = {"settings": {"tray_pause": True}}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_hiding_pauses_the_mirror_and_showing_resumes_it(monkeypatch, tmp_path, fake_tray):
    got = {}

    def script(mirror):
        got["start"] = list(mirror.tray_calls)
        close_button(mirror)
        time.sleep(0.4)
        got["hidden"] = list(mirror.tray_calls)
        FakeTray.instances[0].on_event("toggle")
        time.sleep(0.4)
        got["shown"] = list(mirror.tray_calls)

    run_window(monkeypatch, tmp_path, script, cfg=PAUSE_ON)
    assert got == {"start": [], "hidden": [True], "shown": [True, False]}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_no_pause_while_recording(monkeypatch, tmp_path, fake_tray):
    got = {}

    def script(mirror):
        mirror.recorder = Recorder()  # a recording runs: hiding must not cut it
        close_button(mirror)
        time.sleep(0.4)
        got["recording"] = list(mirror.tray_calls)
        mirror.recorder = None  # recording over, still hidden: now it pauses
        time.sleep(0.4)
        got["after_recording"] = list(mirror.tray_calls)

    run_window(monkeypatch, tmp_path, script, cfg=PAUSE_ON)
    assert got == {"recording": [], "after_recording": [True]}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_no_pause_unless_the_setting_is_on(monkeypatch, tmp_path, fake_tray):
    got = {}

    def script(mirror):
        close_button(mirror)
        time.sleep(0.4)
        got["hidden"] = (list(fake_tray), list(mirror.tray_calls))

    run_window(monkeypatch, tmp_path, script)  # the default: off
    assert got["hidden"] == (["hide"], [])  # hidden, still streaming



def test_tray_pause_setting():
    assert viewer.DEFAULT_SETTINGS["tray_pause"] is False  # optional (owner, 2026-12-09)
    assert any(r.key == "tray_pause" for r in panel.page_rows("Window", {}))


def _pausable():
    """A LeanMirror whose stream starts and stops are recorded."""
    import asyncio

    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    log = []

    async def stop_audio():
        log.append("stop")
        await asyncio.sleep(0.01)

    async def stop_video():
        await asyncio.sleep(0.01)

    async def start():
        log.append("start")
        await asyncio.sleep(0.01)

    async def release():
        log.append("release")

    m._stop_lean_audio, m._stop_video, m._start_streams = stop_audio, stop_video, start
    m._release_phone_streams = release
    m._push_input = lambda ev: None
    m.status = "x"
    return m, log


class _StopStart:
    """The log without the "release" entries (compared like a list)."""

    def __init__(self, full):
        self.full = full

    def _items(self):
        return [e for e in self.full if e != "release"]

    def __eq__(self, other):
        return self._items() == list(other)

    def __contains__(self, item):
        return item in self._items()

    def __getitem__(self, i):
        return self._items()[i]

    def __repr__(self):
        return repr(self._items())


def test_pausing_tells_the_phone_first():
    """Owner 2026-12-10: the iPhone's camera stayed black ~10 s after the pause; closing our end of the
    streams doesn't end the phone's session, its stop request does. It goes out before anything else."""
    import asyncio

    m, log = _pausable()

    async def main():
        await m._pause_for_camera()
        assert log == ["release", "stop"]
        await m._resume_after_camera("camera off")
        assert log == ["release", "stop", "start"]  # nothing to release on the way back

    asyncio.run(main())


def test_tray_pause_and_camera_pause_share_one_stop_and_start():
    import asyncio

    m, full = _pausable()
    log = _StopStart(full)

    async def main():
        await m._set_tray_paused(True)
        assert log == ["stop"] and m.streams_paused
        await m._pause_for_camera()  # the camera opens while hidden: already stopped
        assert log == ["stop"]
        await m._set_tray_paused(False)  # shown again, camera still on: stays paused
        assert log == ["stop"] and m.streams_paused
        await m._resume_after_camera("camera off")
        assert log == ["stop", "start"] and not m.streams_paused
        await m._pause_for_camera()
        await m._set_tray_paused(True)
        await m._resume_after_camera("camera off")  # camera closes while hidden: no stream starts
        assert log == ["stop", "start", "stop"]
        await m._set_tray_paused(False)
        assert log == ["stop", "start", "stop", "start"]

    asyncio.run(main())


def test_quick_hide_and_show_ends_running():
    """Hide and show at once (a double press of the hotkey): one after the other, and the streams end up on."""
    import asyncio

    m, full = _pausable()
    log = _StopStart(full)

    async def main():
        await asyncio.gather(m._set_tray_paused(True), m._set_tray_paused(False))
        assert not m.streams_paused and not m._streams_stopped
        assert log._items() in ([], ["stop", "start"])
        await asyncio.gather(m._set_tray_paused(True), m._set_tray_paused(False), m._set_tray_paused(True))
        assert m.streams_paused and m._streams_stopped and log[-1] == "stop"

    asyncio.run(main())


def test_watchdog_and_restarts_wait_while_hidden():
    import asyncio

    m, _ = _pausable()
    m.tray_paused = True
    asyncio.run(m._restart_stream("test"))  # returns at once: would raise on the missing stream otherwise
    m._loop = object()
    m.input_evt = object()
    m.pump = None
    m.post_input("key", True, 97)  # dropped, like while the camera is on
