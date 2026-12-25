"""PhonyScreen started while it's open shows that window (0.9.2, secondstart.py). The question goes to a real tray window here."""

import logging
import os
import subprocess
import sys
import threading
import time

import pytest

from phonyscreen import instances, launcher, secondstart, tray
from phonyscreen.secondstart import ADMIN, ASK, CLOSE, FINE, SHOW, STUCK, WAIT, Answer, Way
from tests import test_tray
from tests.test_overlays import run_window
from tests.windowloop import wait_until

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
fake_tray = test_tray.fake_tray  # the fixture


class OpenCopy:
    """A tray with its door, and a thread as the window's loop: it says ``state``, and is on screen once shown."""

    def __init__(self, state=FINE, hangs=False, comes=True, door=True):
        self.state, self.hangs, self.comes, self.shown, self.events = state, hangs, comes, False, []
        self.tray = tray.Tray(lambda action: None, lambda: (False, False))
        self.door = secondstart.Door(self.event) if door else None
        self.tray.door = self.door
        assert self.tray.start()

    def event(self, action):  # on the tray's thread, as in the viewer
        self.events.append(action)
        if not self.hangs:
            threading.Timer(0.02, self.loop, [action]).start()

    def loop(self, action):
        if action == "asked":
            self.door.tell(self.state, self.shown)
        elif action == "show":
            self.shown = self.comes


@pytest.fixture
def copy(monkeypatch):
    monkeypatch.setattr(tray.Tray, "_add_icon", lambda self, *a: True)  # no icon next to the clock
    monkeypatch.setattr(tray, "MOD_SHIFT", 0x7)  # nobody's real shortcuts
    monkeypatch.setattr(secondstart, "PATIENCE", 0.6)
    made = []

    def make(**k):
        made.append(OpenCopy(**k))
        return made[-1]

    yield make
    for c in made:
        c.tray.stop()


def ask():
    return secondstart.show_open_copy(0.6)


def test_a_start_from_another_program_shows_the_open_window(copy):
    c = copy()
    out = subprocess.run([sys.executable, "-c", "from phonyscreen import secondstart as s; w = s.show_open_copy(); print(w.shown, w.why)"],
                         capture_output=True, text=True, timeout=30, cwd=os.path.dirname(os.path.dirname(__file__)))
    assert out.stdout.startswith("True"), out
    assert c.events[0] == "asked" and c.events.count("show") == 1 and "close" not in c.events


@pytest.mark.parametrize("how, why", [
    (dict(state=STUCK), "no connection"), (dict(hangs=True), "window doesn't answer"), (dict(comes=False), "didn't come"),
    (dict(door=False), "0.9.1 or earlier")])
def test_anything_else_lets_the_new_one_take_over(copy, how, why):
    c = copy(**how)
    t = time.monotonic()
    way = ask()
    assert not way.shown and why in way.why
    assert time.monotonic() - t < 1.6  # (a hanging window costs its patience once)
    assert ("show" in c.events) == ("comes" in how)  # (only a window that said it's fine is told to come)


def test_one_that_is_closing_says_so_at_once(copy):
    c = copy(hangs=True)
    c.door.leaving = True
    way = ask()
    assert not way.shown and "closing" in way.why and c.events == []


def test_another_version_folder_or_no_admin_rights_is_never_shown(copy, monkeypatch):
    c = copy()
    real = secondstart.version_number(), secondstart.copy_id()
    said = Answer(FINE, False, False, *real)
    for other, why in ((said._replace(version=secondstart.version_number("0.8.3")), "another version (0.8.3)"),
                       (said._replace(copy=real[1] ^ 1), "another folder"), (said._replace(state=9), "isn't clear")):
        monkeypatch.setattr(c.door, "answer", lambda what, other=other: other.pack())
        way = ask()
        assert not way.shown and why in way.why
    monkeypatch.undo()


def test_run_as_administrator_over_an_ordinary_copy_takes_over(copy, monkeypatch):
    c = copy()
    c.door._admin = False
    monkeypatch.setattr(secondstart, "is_admin", lambda: True)
    assert ask() == Way(False, "started as administrator, the open one isn't")
    assert "show" not in c.events
    c.door._admin = True
    assert ask().shown


def test_none_or_two_open_take_over(copy):
    assert ask() == Way(False, "none is open")
    copy(), copy()
    assert ask() == Way(False, "2 copies are open")


def test_only_three_numbers_do_anything(copy):
    c = copy()
    hwnd = secondstart.tray_windows()[0]
    for n in (0, 4, 5, 77, 1 << 40):
        assert secondstart.send(hwnd, n) == 0
    assert c.events == []
    assert Answer.unpack(secondstart.send(hwnd, SHOW)).state == WAIT  # not asked first: nothing is shown
    assert c.events == []
    assert secondstart.ask_to_close(hwnd)
    assert c.events == ["close"]


def test_the_answer_as_a_number():
    a = Answer(STUCK, True, True, secondstart.version_number("0.9.12"), 0xFFFFFFFF)
    assert Answer.unpack(a.pack()) == a and a.version_text == "0.9.12" and a.pack() < 1 << 63
    assert Answer.unpack(0) is None
    assert (ASK, SHOW, CLOSE, ADMIN) == (1, 2, 3, 2)  # (between two versions these must never change)


def test_the_window_itself_answers(monkeypatch, tmp_path, request):
    got, calls = {}, request.getfixturevalue("fake_tray")

    def script(mirror):
        t = test_tray.FakeTray.instances[0]

        def told():
            t.door._told = None
            t.on_event("asked")
            return wait_until(lambda: t.door._told, what="the window's answer")[1:]

        got["fine"] = told()
        t.on_event("hide")
        wait_until(lambda: calls == ["hide"], what="hidden")
        got["hidden"] = told()
        t.on_event("show")
        wait_until(lambda: calls == ["hide", "show"], what="shown")
        got["shown"] = told()
        mirror.box["reconnecting"], mirror.box["reconnect_since"] = "lost", time.perf_counter()
        got["just lost"] = told()
        mirror.box["reconnect_since"] -= secondstart.STUCK_AFTER + 1
        got["lost for long"] = told()
        t.on_event("close")
        wait_until(lambda: t.door.leaving, what="the window's end")

    run_window(monkeypatch, tmp_path, script)
    assert got == {"fine": (FINE, True), "hidden": (FINE, False), "shown": (FINE, True), "just lost": (FINE, True), "lost for long": (STUCK, True)}


def test_only_a_plain_packaged_start_asks(monkeypatch):
    monkeypatch.delenv("PHONYSCREEN_ASK_FROM_SOURCE", raising=False)
    assert not secondstart.asks([])
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert secondstart.asks([])
    assert not any(secondstart.asks(a) for a in (["setup"], ["--usb"], ["-v"], ["--wifi", "10.0.0.2"]))


def test_the_start_ends_once_the_window_is_shown(monkeypatch, caplog):
    from phonyscreen import logsetup

    caplog.set_level(logging.INFO)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(logsetup, "setup", lambda **k: None)
    monkeypatch.setattr(launcher, "is_admin", lambda: pytest.fail("went on after the window was shown"))
    monkeypatch.setattr(instances, "take_over", lambda *a, **k: pytest.fail("closed the open copy"))
    monkeypatch.setattr(secondstart, "show_open_copy", lambda: Way(True, "in front"))
    assert launcher.main([]) == 0
    assert "second start: showed the open PhonyScreen (in front)" in caplog.text
