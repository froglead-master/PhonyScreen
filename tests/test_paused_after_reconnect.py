"""A connection that comes back during a pause has no picture yet, and none comes (#350, owner 2026-12-23): the window said
"Starting video…" until a click. It says that it's paused, or that the iPhone's camera is on; and with Windows Hello on,
its screen comes before all of them, with nothing of the iPhone's until a yes."""

import asyncio
import sys
import threading
import time

import pygame
import pytest

from phonyscreen import chrome, hello, mirror, overlays, viewer, winwindow
from tests.test_lab_smoke import PAD_W, FakeMirror, H, W
from tests.test_overlays import run_window
from tests.windowloop import wait_until

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
RED = (230, 20, 20)  # the iPhone's picture: nothing of ours is this colour
SCREENS = {"draw_connecting": "connecting", "draw_paused": "paused", "draw_camera_on": "camera", "draw_hello": "hello",
           "draw_reconnecting": "reconnecting", "draw_reconnect_failed": "failed", "draw_locked": "locked"}


class Frames:
    """What each frame of the window showed: the screens drawn, whether the iPhone's picture is in it."""

    def __init__(self, monkeypatch):
        self.now, self.all, self.words = [], [], set()
        lay = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0)
        self.spots = [(lay.screen.left + 20, lay.screen.bottom - 40), (lay.screen.right - 20, lay.screen.top + 60)]
        for name, said in SCREENS.items():
            monkeypatch.setattr(viewer, name, self.spy(getattr(viewer, name), said))
        flip = pygame.display.flip

        def shown():
            s = pygame.display.get_surface()
            red = any(s.get_rect().collidepoint(p) and s.get_at(p)[0] > 150 and s.get_at(p)[1] < 90 for p in self.spots)
            self.all.append((tuple(self.now), red))
            self.now.clear()
            flip()

        monkeypatch.setattr(pygame.display, "flip", shown)

    def spy(self, real, said):
        def draw(*a, **k):
            if said != "connecting" or k.get("body", True):
                self.now.append(said)
            return real(*a, **k)

        return draw

    def last(self):
        return self.all[-1] if self.all else ((), False)


def picture(m, seq=2):
    with m.slot_lock:
        m.slot = (bytes(RED) * (PAD_W * H), PAD_W, H, W, H, time.perf_counter(), seq)
    pygame.event.post(pygame.event.Event(viewer.NEWFRAME))


def drop_and_back(m, **state):
    """The connection drops; the next one has no picture yet, as the real one starts (``LeanMirror.__init__``)."""
    box = m.box
    box["mirror"], box["reconnecting"], box["status"] = None, "the iPhone stopped answering", "Reconnecting..."
    time.sleep(0.3)
    new = FakeMirror()
    new.slot, new.status, new.idle_paused, new.audible_t = None, "Starting video...", False, -1e9
    new.set_idle_paused = lambda on: setattr(new, "idle_paused", on)
    for k, v in state.items():
        setattr(new, k, v)
    new.box = box
    box["mirror"] = new
    box.pop("reconnecting")
    pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
    return new


def idle(m):
    m.idle_paused, m.audible_t = False, -1e9
    m.set_idle_paused = lambda on: setattr(m, "idle_paused", on)


def click():
    c = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0).screen.center
    for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        pygame.event.post(pygame.event.Event(t, pos=c, button=1))


def tray(action):
    pygame.event.post(pygame.event.Event(viewer.TRAY_EVENT, action=action))


def test_paused_it_says_so_with_no_picture_and_a_click_brings_it_back(monkeypatch, tmp_path):
    f = Frames(monkeypatch)

    def script(m):
        idle(m)
        picture(m)
        wait_until(lambda: m.idle_paused, what="the pause")
        new = drop_and_back(m)
        n = len(f.all)
        wait_until(lambda: new.idle_paused and f.last()[0] == ("paused",), what="the paused screen")
        time.sleep(0.5)
        after = [x for x in f.all[n + 1:] if x[0] != ("reconnecting",)]
        assert f.last() == (("paused",), False) and all(x == f.last() for x in after)  # (a still one may be drawn only once)
        click()
        wait_until(lambda: not new.idle_paused and f.last()[0] == ("connecting",), what="it starts again")
        assert not [e for _t, e in new.posted if e[0] == "touch"]  # that click only resumes
        new.status = ""
        picture(new)
        wait_until(lambda: f.last() == ((), True), what="the picture")

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "settings": {"idle_pause": "0.05"}})  # 3 s
    assert overlays.PAUSED_TITLE + ". " + overlays.PAUSED_TEXT == "Paused. Not used for a while. Click to resume."


def test_the_iphones_camera_is_on(monkeypatch, tmp_path):
    f = Frames(monkeypatch)

    def script(m):
        picture(m)
        new = drop_and_back(m, camera_paused=True)
        wait_until(lambda: f.last() == (("camera",), False), what="the camera's screen, alone")
        new.camera_paused = False
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        wait_until(lambda: f.last()[0] == ("connecting",), what="the video starting")

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True})


def test_paused_in_the_tray_it_goes_on_once_it_is_opened(monkeypatch, tmp_path):
    f = Frames(monkeypatch)

    def script(m):
        picture(m)
        tray("hide")
        wait_until(lambda: m.tray_paused, what="the tray's pause")
        new = drop_and_back(m)
        wait_until(lambda: new.tray_paused, what="the pause on the new connection")
        tray("show")
        wait_until(lambda: new.tray_calls[-1] is False, what="it resumes by itself")
        time.sleep(0.3)
        assert f.last()[0] == ("connecting",)  # until the first picture
        new.status = ""
        picture(new, seq=7)  # (never the number of the picture it was hidden with)
        wait_until(lambda: f.last() == ((), True), what="the picture")

    run_window(monkeypatch, tmp_path, script,
               cfg={"tips_shown": True, "tray_hint_shown": True, "settings": {"when_hidden": "pause"}})


def test_not_paused_it_says_what_it_does_as_before(monkeypatch, tmp_path):
    f = Frames(monkeypatch)

    def script(m):
        picture(m)
        drop_and_back(m)
        wait_until(lambda: f.last() == (("connecting",), False), what="Starting video")

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True})


# -- with Windows Hello ------------------------------------------------------------------------------------------------
class Asked:
    """Windows' prompt, open until the test answers it."""

    def __init__(self, monkeypatch):
        self.n, self.answer, self.go = 0, "verified", threading.Event()
        monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: True)
        monkeypatch.setattr(hello, "verify", self.verify)

    def verify(self, *_a):
        self.n += 1
        self.go.wait(20)
        self.go.clear()
        return self.answer


@pytest.mark.parametrize("state", ["starting", "idle", "camera", "tray"])
def test_windows_hello_comes_first_and_nothing_of_the_iphones_shows(monkeypatch, tmp_path, state):
    f, ask = Frames(monkeypatch), Asked(monkeypatch)

    def script(m):
        try:
            idle(m)
            m.slot = None  # (the first connection's picture hasn't come either)
            pygame.event.post(pygame.event.Event(getattr(pygame, "WINDOWFOCUSGAINED")))
            wait_until(lambda: ask.n == 1 and f.last()[0] == ("hello",), what="Windows Hello before the first picture")
            picture(m)
            if state == "idle":
                wait_until(lambda: m.idle_paused, what="the pause")
            n = len(f.all)
            new = drop_and_back(m, camera_paused=state == "camera", tray_paused=state == "tray")
            wait_until(lambda: len(f.all) > n + 2, what="some frames")
            time.sleep(0.4)
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
            time.sleep(0.2)
            assert {x for x in f.all[n:]} == {(("hello",), False)}
            picture(new)  # a picture comes before the yes: still nothing of it
            time.sleep(0.3)
            assert {x for x in f.all[n:]} == {(("hello",), False)}
            ask.go.set()
            wait_until(lambda: f.last()[0] != ("hello",), what="the yes")
        finally:
            ask.go.set()

    run_window(monkeypatch, tmp_path, script,
               cfg={"tips_shown": True, "settings": {"hello": True, "idle_pause": "0.05" if state == "idle" else "off"}})


def test_couldnt_connect_keeps_its_buttons_under_windows_hello(monkeypatch, tmp_path):
    f, ask = Frames(monkeypatch), Asked(monkeypatch)

    def script(m):
        try:
            m.box["mirror"] = None
            m.box["status"], m.box["error"] = "Couldn't connect: x", RuntimeError("No iPhone found on USB")
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
            wait_until(lambda: f.last() == (("connecting",), False), what="why it couldn't connect")
        finally:
            ask.answer = "canceled"
            ask.go.set()

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "settings": {"hello": True}})


# -- the connection's side ----------------------------------------------------------------------------------------------
def test_a_connection_that_starts_paused_isnt_starting_a_video(monkeypatch):
    m = mirror.LeanMirror.__new__(mirror.LeanMirror)
    m.camera_paused = m.tray_paused = False
    m.idle_paused, m.status, m.slot, m.sound_wanted, m._streams_stopped = True, "Starting video...", None, False, False
    started = []

    async def start():
        started.append(m.status)

    monkeypatch.setattr(m, "_start_streams", start, raising=False)

    async def go():
        await m._first_streams()
        assert m.status == "" and started == []  # (the tray icon: connected and paused, not "Connecting…")
        m.idle_paused = False
        await m._apply_pause("used again")
        assert started == ["Starting video..."]

    asyncio.run(go())
