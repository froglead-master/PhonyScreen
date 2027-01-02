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
from tests.windowloop import wait_until  # noqa: E402


class FakeTray:
    instances: list = []

    def __init__(self, on_event, state):
        self.on_event, self.state = on_event, state
        self.ok, self.hotkey_ok, self.notes, self.stopped = True, True, [], False
        self.states = []
        FakeTray.instances.append(self)

    def start(self):
        return True

    def stop(self):
        self.stopped = True

    def notify(self, title, text):
        self.notes.append(title)

    def set_state(self, state, tip, update=False):
        self.update = update
        if not self.states or self.states[-1] != (state, tip):
            self.states.append((state, tip))


@pytest.fixture
def fake_tray(monkeypatch):
    FakeTray.instances = []
    monkeypatch.delenv("PHONYSCREEN_NO_TRAY", raising=False)
    monkeypatch.setattr(tray, "Tray", FakeTray)
    calls = []
    monkeypatch.setattr(winwindow, "hide_window", lambda hwnd: calls.append("hide"))
    monkeypatch.setattr(winwindow, "show_window", lambda hwnd: calls.append("show"))
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: not calls or calls[-1] == "show")
    monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: not calls or calls[-1] == "show")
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
        wait_until(lambda: fake_tray, what="hidden in the tray")
        time.sleep(0.4)
        got["after_close"] = list(fake_tray)
        t = FakeTray.instances[0]
        got["state_hidden"] = t.state()
        t.on_event("toggle")  # tray click / Win + Shift + I
        wait_until(lambda: len(fake_tray) >= 2, what="back from the tray")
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
def test_the_log_says_what_a_shortcut_did_and_what_turned_mini_mode(monkeypatch, tmp_path, fake_tray, caplog):
    """0.9.2: a try of Win + Shift + I failed, and "mini" had changed, and the log couldn't tell why."""
    caplog.set_level("INFO")

    def said(line):
        wait_until(lambda: line in caplog.text, what=line)

    def script(mirror):
        t = FakeTray.instances[0]
        t.on_event("toggle")
        said("shortcut Win + Shift + I: hidden")
        t.on_event("toggle")
        said("shortcut Win + Shift + I: shown")
        t.on_event("cards")
        said("shortcut Win + Shift + K: no card is there")
        t.on_event("mini")
        said("mini mode on (the tray menu)")
        t.on_event("settings")
        said("mini mode off (Settings from the tray menu)")
        for e in (pygame.KEYDOWN, pygame.KEYUP):
            pygame.event.post(pygame.event.Event(e, key=pygame.K_F10, mod=0, unicode="", scancode=67))
        said("mini mode on (the keyboard)")

    run_window(monkeypatch, tmp_path, script)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("button", ["settings", "photos"])
def test_it_comes_back_from_the_tray_without_settings_or_photos(monkeypatch, tmp_path, fake_tray, button):
    """Owner 2026-12-14: the panel open before the window went to the tray shouldn't be open when it comes back."""
    from phonyscreen import chrome

    got = {}
    modes = []  # (hidden in the tray?, set_mode's HIDDEN flag): pygame's set_mode shows a hidden window
    real_set_mode = pygame.display.set_mode

    def set_mode(size, flags=0, *a, **kw):
        modes.append((bool(fake_tray) and fake_tray[-1] == "hide", bool(flags & pygame.HIDDEN)))
        return real_set_mode(size, flags, *a, **kw)

    monkeypatch.setattr(pygame.display, "set_mode", set_mode)

    def script(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        start = pygame.display.get_surface().get_size()
        pos = chrome.bar_rects(lay, chrome.BarState())[button].center
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
            time.sleep(0.05)
        wait_until(lambda: pygame.display.get_surface().get_size()[0] > start[0], what="the panel open")
        time.sleep(0.4)
        got["open"] = pygame.display.get_surface().get_size()
        close_button(mirror)  # into the tray
        wait_until(lambda: fake_tray and pygame.display.get_surface().get_size() == start, what="hidden, the panel shut")
        time.sleep(0.4)
        got["hidden"] = pygame.display.get_surface().get_size()
        FakeTray.instances[0].on_event("toggle")  # back
        wait_until(lambda: len(fake_tray) >= 2, what="back from the tray")
        time.sleep(0.4)
        got["back"] = (pygame.display.get_surface().get_size(), list(fake_tray))
        got["start"] = start

    run_window(monkeypatch, tmp_path, script)
    assert got["open"][0] > got["start"][0]  # the panel was open
    assert got["hidden"] == got["start"]  # closed while hidden (the window changed size unseen)
    assert got["back"] == (got["start"], ["hide", "show"])
    assert (True, True) in modes and (True, False) not in modes  # resized in the tray: kept hidden (owner 2026-12-14:
    # the window came straight back)
    assert (False, True) not in modes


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


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_tray_click_hides_only_a_window_in_front_and_never_replays_the_animation(monkeypatch, tmp_path, fake_tray):
    """Owner 2026-12-10: every click on the tray icon played the "out of the tray" animation while the window
    was on screen. The click gives the taskbar the foreground first, so "in front" comes from the focus the
    window had just before; a window on screen is never animated out of the tray."""
    from phonyscreen import minimize

    animated = []
    monkeypatch.setattr(minimize.Minimizer, "show", lambda self, *a: (animated.append("show"), a[-1]()))
    got = {}

    from phonyscreen import viewer

    monkeypatch.setattr(viewer, "TRAY_CLICK_FOCUS", 0.5)

    def script(mirror):
        t = FakeTray.instances[0]
        # (SDL 2.32's dummy driver, in pygame-ce, focuses a new window: it lost the focus a while ago)
        pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSLOST))
        time.sleep(0.7)
        t.on_event("click")  # on screen, never had the focus (behind other windows): to the front, no animation
        time.sleep(0.3)
        got["behind"] = (list(fake_tray), list(animated))
        pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSGAINED))
        pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSLOST))  # the taskbar takes it on the click
        time.sleep(0.2)
        t.on_event("click")  # it was in front: hides
        time.sleep(0.3)
        got["front"] = list(fake_tray)
        got["menu_hidden"] = t.state()[0]
        t.on_event("click")  # hidden: back, with the tray animation
        time.sleep(0.3)
        got["back"] = (list(fake_tray), list(animated))
        got["menu_shown"] = t.state()[0]
        t.on_event("show")  # the menu's Show on a window already on screen: no animation again
        time.sleep(0.3)
        got["show_again"] = list(animated)
        t.on_event("hide")
        time.sleep(0.3)
        got["hide"] = list(fake_tray)

    run_window(monkeypatch, tmp_path, script)
    assert got["behind"] == (["show"], [])
    assert got["front"] == ["show", "hide"] and got["menu_hidden"] is False
    assert got["back"] == (["show", "hide", "show"], ["show"]) and got["menu_shown"] is True
    assert got["show_again"] == ["show"]
    assert got["hide"][-1] == "hide"


def test_settings_row_and_default():
    row = next(r for r in panel.page_rows("Tray and mini mode", {}) if r.key == "close_to_tray")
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
PAUSE_ON = {"settings": {"when_hidden": "pause"}}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_hiding_pauses_the_mirror_and_showing_resumes_it(monkeypatch, tmp_path, fake_tray):
    got = {}

    def script(mirror):
        got["start"] = list(mirror.tray_calls)
        close_button(mirror)
        time.sleep(0.4)
        got["hidden"] = list(mirror.tray_calls)
        t0 = time.perf_counter()
        FakeTray.instances[0].on_event("toggle")
        time.sleep(0.2)
        got["landed"] = list(mirror.tray_calls)  # the window is back; the phone's picture and sound wait a moment
        while len(mirror.tray_calls) < 2 and time.perf_counter() - t0 < 3:
            time.sleep(0.02)
        got["after"] = time.perf_counter() - t0
        got["shown"] = list(mirror.tray_calls)

    run_window(monkeypatch, tmp_path, script, cfg=PAUSE_ON)
    after = got.pop("after")
    assert got == {"start": [], "hidden": [True], "landed": [True], "shown": [True, False]}
    assert viewer.TRAY_RESUME_AFTER - 0.05 <= after < viewer.TRAY_RESUME_AFTER + 1.0  # owner 2026-12-14: the window
    # settles before the iPhone wakes


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("when, paused, locked", [
    ("mirror", [], []), ("pause", [True], []), ("lock", [True], ["hidden in the tray"])])
def test_when_hidden_choices(monkeypatch, tmp_path, fake_tray, when, paused, locked):
    got = {"locks": []}

    def script(mirror):
        mirror.request_lock = lambda why: got["locks"].append(why)
        close_button(mirror)
        # (a fixed 0.4 s wasn't always enough on an Arm64 runner, 2026-12-21: the pause came later. Waited for when
        # one is due; then 0.4 s more, in which nothing else may come)
        if paused or locked:
            wait_until(lambda: len(mirror.tray_calls) >= len(paused) and len(got["locks"]) >= len(locked),
                       what="the pause (and the lock)")
        time.sleep(0.4)
        got["paused"] = list(mirror.tray_calls)

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"when_hidden": when}})
    assert got == {"locks": locked, "paused": paused}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_no_lock_while_recording(monkeypatch, tmp_path, fake_tray):  # "Lock" = pause and lock together
    got = {"locks": []}

    def script(mirror):
        mirror.request_lock = lambda why: got["locks"].append(why)
        mirror.recorder = Recorder()  # a recording runs: no pause, and no lock under it
        close_button(mirror)
        time.sleep(0.4)
        got["recording"] = (list(mirror.tray_calls), list(got["locks"]))
        mirror.recorder = None  # recording over, still hidden: now it pauses and locks
        wait_until(lambda: got["locks"], what="the lock once the recording is over")

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"when_hidden": "lock"}})
    assert got["recording"] == ([], [])
    assert got["locks"] == ["hidden in the tray"]


def _idle_calls(mirror, got):
    mirror.idle_paused = False
    mirror.audible_t = -1e9

    def set_idle_paused(on):
        got.append(on)
        mirror.idle_paused = on
    mirror.set_idle_paused = set_idle_paused


def _until(cond, seconds):
    end = time.perf_counter() + seconds
    while not cond() and time.perf_counter() < end:
        time.sleep(0.05)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_mini_mode_hidden_in_the_tray_still_pauses_when_idle(monkeypatch, tmp_path, fake_tray):
    """Mini mode is exempt from the idle pause only while it shows (review of #198): hidden with "Keep on", the
    idle pause is what lets the iPhone lock."""
    got: list = []

    def script(mirror):
        _idle_calls(mirror, got)
        FakeTray.instances[0].on_event("hide")
        _until(lambda: True in got, 8.0)

    run_window(monkeypatch, tmp_path, script, cfg={"mini": True, "settings": {"idle_pause": "0.05"}})  # 3 s
    assert got == [True]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_mini_mode_from_the_tray_menu_resumes_an_idle_pause(monkeypatch, tmp_path, fake_tray):
    """Paused by the idle time in the full window, then Mini mode from the tray menu (no input in the window):
    mini mode is to be watched, so the picture comes back."""
    got: list = []

    def script(mirror):
        _idle_calls(mirror, got)
        _until(lambda: True in got, 8.0)
        FakeTray.instances[0].on_event("mini")
        _until(lambda: got[-1:] == [False], 3.0)

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"idle_pause": "0.05"}})  # 3 s
    assert got == [True, False]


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
    assert viewer.DEFAULT_SETTINGS["when_hidden"] == "mirror"  # pausing is optional (owner, 2026-12-09)
    assert any(r.key == "when_hidden" for r in panel.page_rows("Privacy", {}))  # (Window until v0.7)
    assert viewer.pauses_when_hidden({"when_hidden": "pause"}) and viewer.pauses_when_hidden({"when_hidden": "lock"})
    assert not viewer.pauses_when_hidden({"when_hidden": "mirror"})


@pytest.mark.parametrize("old, new", [
    ({}, "mirror"),
    ({"tray_pause": False, "lock_on_hide": False}, "mirror"),
    ({"tray_pause": True}, "pause"),
    ({"tray_pause": True, "lock_on_hide": True}, "lock"),
    ({"lock_on_hide": True}, "lock"),  # locking without pausing is gone: a locked iPhone needs no picture
    ({"when_hidden": "pause", "tray_pause": False}, "pause"),  # the new setting wins
    ({"when_hidden": "nonsense"}, "mirror"),
])
def test_two_old_switches_become_one_setting(old, new):  # v0.7.3: Privacy by moment (review 2, N3)
    s = viewer.load_settings(old)
    assert s["when_hidden"] == new and "tray_pause" not in s and "lock_on_hide" not in s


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


def _first_start(m, full, video_s=0.01):
    """The connection's own start of the streams, recorded ("video", "audio")."""
    import asyncio

    async def video():
        full.append("video")
        await asyncio.sleep(video_s)

    async def audio():
        full.append("audio")

    m._start_video, m._start_lean_audio, m.sound_wanted = video, audio, True


def test_a_connection_made_while_hidden_starts_no_stream():
    """Owner's log 2026-12-14: reconnected while hidden with "Pause", the tray's pause came first, then the
    connection started video and sound anyway; they ran hidden, and the camera's pause found nothing to stop (the
    Camera app stayed black). Now the first start waits for the resume."""
    import asyncio

    m, full = _pausable()
    _first_start(m, full)
    log = _StopStart(full)

    async def main():
        await m._set_tray_paused(True)  # the window is hidden: the new connection is paused at once
        await m._first_streams()
        assert "video" not in log and "audio" not in log and m._streams_stopped
        await m._pause_for_camera()  # the Camera app opens: nothing runs, nothing to stop
        await m._resume_after_camera("camera off")
        assert "video" not in log and "start" not in log
        await m._set_tray_paused(False)  # shown again: now they start
        assert log[-1] == "start" and not m._streams_stopped

    asyncio.run(main())


def test_hidden_during_the_first_start_stops_them():
    """The tray's pause arriving while the connection is starting its streams: it waits for the start, then
    stops them (one at a time, under one lock)."""
    import asyncio

    m, full = _pausable()
    _first_start(m, full, video_s=0.05)
    log = _StopStart(full)

    async def main():
        await asyncio.gather(m._first_streams(), m._set_tray_paused(True))
        assert log._items() in (["video", "audio", "stop"], [])  # started then stopped, or never started
        assert m._streams_stopped and m.streams_paused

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


def test_tray_pause_task_is_kept_until_it_ends():
    """Owner 2026-12-10: "1 restart" after showing the window again. The resume task started from the window's
    thread had no reference: Python collected it while it started the video ("Task was destroyed but it is
    pending!"), and the watchdog restarted the stream 6 s later. Spawned tasks are kept until they end."""
    import asyncio
    import gc

    m = object.__new__(viewer.LeanMirror)

    async def waits_on_nothing_else():
        await asyncio.get_running_loop().create_future()  # referenced only by this coroutine

    async def main():
        m._spawn(waits_on_nothing_else())
        await asyncio.sleep(0)
        gc.collect()
        (task,) = m._spawned
        assert not task.done()
        task.cancel()
        for _ in range(3):  # the done callback runs a loop turn after the task ends
            await asyncio.sleep(0)
        assert m._spawned == set()

    asyncio.run(main())


def test_icon_pulse_gulps_and_comes_back():
    from phonyscreen import tray

    k = tray.pulse_scales()
    assert k[-1] == 1.0 and max(k) <= 1.0
    assert min(k) == pytest.approx(0.8, abs=0.02) and k.index(min(k)) < len(k) // 2  # down quickly, back slowly
    assert 0.25 <= len(k) * tray.PULSE_STEP <= 0.4
    from io import BytesIO

    from PIL import Image

    img = Image.open(BytesIO(tray.icon_frame_png(24, 0.8)))
    assert img.size == (24, 24) and img.getpixel((0, 0))[3] == 0  # smaller, in the middle of its square


# -- the icon shows the connection (v0.6 R5) ----------------------------------------------------------
def test_tray_state_and_tooltip():
    st = tray.state_and_tip
    assert st(True, model="iPhone 17", mode="Wi-Fi", battery=(80, False)) == (
        "connected", "PhonyScreen · iPhone 17 · Wi-Fi · 80%")
    assert st(True, model="iPhone 17", mode="USB", battery=(54, True))[1] == "PhonyScreen · iPhone 17 · USB · 54% charging"
    assert st(True, asleep=True, model="iPhone 17", mode="Wi-Fi") == ("asleep", "PhonyScreen · iPhone 17 asleep · Wi-Fi")
    assert st(True, paused="paused", model="iPhone 17") == ("asleep", "PhonyScreen · iPhone 17 · paused")
    assert st(True, paused="camera in use") [0] == "asleep"
    assert st(False) == ("off", "PhonyScreen · Connecting…")
    assert st(False, failed=True) == ("off", "PhonyScreen · Couldn't connect")
    assert st(False, reconnecting=True, failed=True) == ("off", "PhonyScreen · Reconnecting…")
    assert len(st(True, model="x" * 300)[1]) <= 127  # Windows' tooltip holds 128 characters


def test_tray_state_icons():
    from io import BytesIO

    from PIL import Image

    def px(state):
        img = Image.open(BytesIO(tray.state_icon_png(32, state))).convert("RGBA")
        return img.getpixel((16, 16)), img.getchannel("A").getextrema()[1]

    (r, g, b, a), top = px("connected")
    (r2, g2, b2, a2), top2 = px("asleep")
    (r3, g3, b3, a3), top3 = px("off")
    assert top == 255 and top2 < 160 and top3 < 130  # faded, more so when not connected
    assert (r2, g2, b2) == (r, g, b)  # asleep keeps its colours
    assert r3 == g3 == b3  # not connected: grey


def test_update_dot_on_any_state():  # v0.7.3 (review 2, N5): distinct from the connection's three looks
    from io import BytesIO

    from PIL import Image

    def img(state, dot):
        return Image.open(BytesIO(tray.state_icon_png(32, state, dot))).convert("RGBA")

    for state in tray.STATES:
        plain, dotted = img(state, False), img(state, True)
        assert dotted.getpixel((16, 16)) == plain.getpixel((16, 16))  # the state's look is untouched
        r, g, b, a = dotted.getpixel((29, 3))  # the dot, top right: the accent blue, opaque on any state
        assert a >= 240 and b > 200 and r < 60  # (smoothed edges)
        assert plain.getpixel((29, 3)) != dotted.getpixel((29, 3))
    assert tray.icon_key("asleep", True) == "asleep+update" and tray.icon_key("asleep", False) == "asleep"
    assert tray.tip_with_update("PhonyScreen · iPhone", True) == "PhonyScreen · iPhone\nUpdate available"
    assert tray.tip_with_update("PhonyScreen · iPhone", False) == "PhonyScreen · iPhone"
    assert len(tray.tip_with_update("x" * 200, True)) <= 127


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_tray_update_item_opens_settings(monkeypatch, tmp_path, fake_tray):
    """The tray menu's "Update available" opens Settings (on About, where it installs), also from mini mode."""
    got = {}

    def script(mirror):
        t = FakeTray.instances[0]
        _until(lambda: t.states, 5.0)
        got["update"] = t.update  # no update known: no dot
        before = pygame.display.get_surface().get_width()
        t.on_event("update")
        _until(lambda: pygame.display.get_surface().get_width() > before, 3.0)
        got["wider"] = pygame.display.get_surface().get_width() > before  # the panel opened beside the phone

    run_window(monkeypatch, tmp_path, script)
    assert got == {"update": False, "wider": True}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_window_tells_the_tray_its_state(monkeypatch, tmp_path, fake_tray):
    got = {}

    def script(mirror):
        t = FakeTray.instances[0]
        deadline = time.time() + 5
        while time.time() < deadline and not t.states:
            time.sleep(0.05)
        got["first"] = list(t.states)
        mirror.backlight = "off"  # the iPhone went to sleep
        deadline = time.time() + 5
        while time.time() < deadline and t.states[-1][0] != "asleep":
            time.sleep(0.05)
        got["asleep"] = t.states[-1]

    run_window(monkeypatch, tmp_path, script)
    assert got["first"][-1][0] == "connected" and got["first"][-1][1].startswith("PhonyScreen · ")
    assert got["asleep"][0] == "asleep" and "asleep" in got["asleep"][1]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_back_from_the_tray_the_old_picture_is_blurred_until_a_new_one(monkeypatch, tmp_path, fake_tray):
    """Owner 2026-12-14: coming back from the tray (Pause while hidden on), the iPhone's picture from before it went
    there showed. It's blurred from the hide on, so the animation out of the tray shows it so too, until the phone
    sends a new picture."""
    from phonyscreen import inputs

    marker = (255, 0, 255)

    def fake_blur(picture):
        s = pygame.Surface(picture.get_size())
        s.fill(marker)
        return s

    monkeypatch.setattr(viewer, "privacy_blur", fake_blur)
    got = {}

    def phone_pixel():
        bz = viewer.bezel_width(W, H)
        return tuple(pygame.display.get_surface().get_at((bz + W // 2, inputs.phone_origin_y() + bz + H // 2)))[:3]

    def script(mirror):
        got["before"] = phone_pixel()
        close_button(mirror)  # into the tray: the streams pause
        time.sleep(0.1)
        with mirror.slot_lock:  # the phone's last frames arrive as it stops (owner 2026-12-14: these lifted the blur)
            mirror.slot = mirror.slot[:5] + (time.perf_counter(), mirror.slot[6] + 1)
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        time.sleep(0.3)
        got["hidden"] = phone_pixel()
        FakeTray.instances[0].on_event("toggle")  # back
        time.sleep(0.2)
        got["back"] = phone_pixel()
        for _ in range(100):  # the streams start again (TRAY_RESUME_AFTER)
            if mirror.tray_calls[-1:] == [False]:
                break
            time.sleep(0.02)
        time.sleep(0.1)
        got["resumed"] = phone_pixel()  # still the old picture: blurred
        with mirror.slot_lock:  # the phone's first new picture
            mirror.slot = mirror.slot[:5] + (time.perf_counter(), mirror.slot[6] + 1)
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        time.sleep(0.3)
        got["new"] = phone_pixel()

    run_window(monkeypatch, tmp_path, script, cfg=PAUSE_ON)
    assert got["before"] != marker  # sharp
    assert got["hidden"] == marker and got["back"] == marker  # blurred in the tray and as it comes back
    assert got["resumed"] == marker  # until a picture comes after the streams start again
    assert got["new"] != marker  # the new picture, sharp


def test_no_blur_without_the_pause(monkeypatch, tmp_path, fake_tray):
    """Without Pause while hidden, the picture keeps coming while hidden: nothing old to hide."""
    monkeypatch.setattr(viewer, "privacy_blur", lambda p: (_ for _ in ()).throw(AssertionError("blurred")))

    def script(mirror):
        close_button(mirror)
        time.sleep(0.3)
        FakeTray.instances[0].on_event("toggle")
        time.sleep(0.3)

    run_window(monkeypatch, tmp_path, script)
