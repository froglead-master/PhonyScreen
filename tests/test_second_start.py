"""PhonyScreen started while it's open shows that window (0.9.2, secondstart.py). The question goes to a real tray window here."""

import logging
import os
import subprocess
import sys
import threading
import time
import types

import pytest

from phonyscreen import instances, launcher, secondstart, tray, updater
from phonyscreen.mirror import LeanMirror
from phonyscreen.secondstart import ADMIN, ASK, CLOSE, FINE, SHOW, STUCK, WAIT, Answer, Way
from tests import test_lab_smoke, test_tray, test_updater
from tests.test_overlays import run_window
from tests.windowloop import wait_until

secondstart.TRAY_CLASS = CLASS = f"PhonyScreenTrayTest{os.getpid()}"  # (the suite's parts run side by side; real ones too)
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
fake_tray = test_tray.fake_tray  # the fixture
RealTray = tray.Tray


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
    monkeypatch.setattr(tray.Tray, "_take_keys", lambda self, u: None)  # nor shortcuts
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
    out = subprocess.run([sys.executable, "-c", f"from phonyscreen import secondstart as s; s.TRAY_CLASS = {CLASS!r}; w = s.show_open_copy(); print(w.shown, w.why)"],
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


def test_a_window_on_its_way_out_of_the_tray_is_waited_for(copy):
    c = copy()
    real = c.loop
    c.loop = lambda action: threading.Timer(0.3, real, [action]).start() if action == "show" else real(action)  # the animation
    way = ask()
    assert way.shown and c.events.count("asked") > 2  # ("not yet" was asked again, not believed for a second)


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


class Paused(test_lab_smoke.FakeMirror):
    """Connected while it was paused in the tray: no picture of this connection yet, and the video starts once the window shows
    (``LeanMirror._apply_pause``), but none comes in this test."""

    status = LeanMirror.status  # the real one: it notes since when

    def __init__(self):
        super().__init__()
        self.slot, self.status, self.tray_paused, self.audible_t = None, "", True, -1e9

    def set_tray_paused(self, on):
        self.tray_paused = on
        if not on and self.slot is None:
            self.status = "Starting video..."


def test_two_quick_starts_after_a_long_pause_in_the_tray(monkeypatch, tmp_path, request):
    """Owner 2026-12-25: hours in the tray, connected while paused, never a picture. The first start shows the window and the video
    starts; the second one, a moment later, counted its "Starting video..." from when the window had opened, and took over."""
    import pygame

    from phonyscreen import viewer

    calls, ways, got = request.getfixturevalue("fake_tray"), [], {}
    monkeypatch.setattr(secondstart, "STUCK_AFTER", 1.5)  # (30 s in the app)

    def script(m):
        t = test_tray.FakeTray.instances[0]
        new = Paused()
        new.box = m.box
        t.on_event("hide")
        wait_until(lambda: calls == ["hide"], what="hidden")
        m.box["mirror"] = new
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        real = RealTray(lambda action: None, lambda: (False, False))  # a real tray window, so that the starts are real too
        real.door = t.door
        assert real.start()
        try:
            time.sleep(secondstart.STUCK_AFTER + 0.7)  # longer in the tray than what counts as stuck
            assert new.tray_paused and new.status == ""
            for _ in range(2):
                ways.append(secondstart.show_open_copy())
            got["status"] = new.status
            time.sleep(secondstart.STUCK_AFTER + 0.3)  # still no picture: now it is stuck
            ways.append(secondstart.show_open_copy())
        finally:
            real.stop()

    monkeypatch.setattr(RealTray, "_add_icon", lambda self, *a: True)
    monkeypatch.setattr(RealTray, "_take_keys", lambda self, u: None)
    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "tray_hint_shown": True, "settings": {"when_hidden": "pause"}})
    assert got["status"] == "Starting video..." and calls[:2] == ["hide", "show"]
    assert [w.shown for w in ways] == [True, True, False], ways
    assert ways[2].why == "the open one has no connection"


def test_waiting_for_the_cable_isnt_time_without_a_connection(monkeypatch, tmp_path, request):
    """"Plug in your iPhone" may show for hours; connecting begins once it's plugged in."""
    from phonyscreen import viewer

    request.getfixturevalue("fake_tray")
    monkeypatch.setattr(secondstart, "STUCK_AFTER", 1.0)
    prepare, got = types.SimpleNamespace(waiting_cable=True, waited_until=0.0), {}
    real_main = viewer.main
    monkeypatch.setattr(viewer, "main", lambda argv: real_main(argv, prepare=prepare))

    def script(m):
        door = test_tray.FakeTray.instances[0].door

        def state():
            door._told = None
            test_tray.FakeTray.instances[0].on_event("asked")
            return wait_until(lambda: door._told, what="the window's answer")[1]

        m.box["mirror"] = None
        time.sleep(1.3)
        got["waiting"] = state()
        prepare.waiting_cable, prepare.waited_until = False, time.perf_counter()  # (launcher.Tunnels._wait_for_cable)
        got["plugged in"] = state()
        prepare.waited_until -= 1.5
        got["still nothing"] = state()

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True})
    assert got == {"waiting": FINE, "plugged in": FINE, "still nothing": STUCK}


def test_the_question_never_gets_past_windows_hello(monkeypatch, tmp_path, request):
    """Shown by a second start: the iPhone stays covered after a No, and Windows is asked again after it slept."""
    import pygame

    from phonyscreen import hello, viewer
    from tests.test_hello import _pixel, _red_frame

    calls, asked, got = request.getfixturevalue("fake_tray"), [], {}
    monkeypatch.setenv("PHONYSCREEN_NO_HELLO_CHECK", "1")
    answers = ["canceled", "verified", "canceled"]
    monkeypatch.setattr(hello, "verify", lambda hwnd, message, cancel: (asked.append(1), answers.pop(0))[1])

    def script(mirror):
        door = test_tray.FakeTray.instances[0].door

        def second_start():
            door._told, door._asked_t, n = None, 0.0, len(calls)
            door.answer(ASK)
            wait_until(lambda: door._told, what="the window's answer")
            assert Answer.unpack(door.answer(SHOW)).state == FINE
            return n

        def look():
            time.sleep(0.4)
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
            time.sleep(0.2)
            return _pixel()[0] > 150  # the picture's red

        pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSGAINED))
        _red_frame(mirror)
        wait_until(lambda: len(asked) == 1, what="Windows Hello at the start")
        got["after a No"] = look()
        second_start()
        got["shown again after a No"] = look()
        test_tray.FakeTray.instances[0].on_event("hide")
        wait_until(lambda: calls and calls[-1] == "hide", what="hidden")
        pygame.event.post(pygame.event.Event(viewer.SESSION_EVENT, change="suspend"))
        n = second_start()
        wait_until(lambda: len(calls) > n and calls[-1] == "show", what="shown")
        pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSGAINED))
        wait_until(lambda: len(asked) == 2, what="Windows Hello again")
        got["after a yes"] = look()

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"hello": True}})
    assert got == {"after a No": False, "shown again after a No": False, "after a yes": True}


@pytest.fixture
def packaged(monkeypatch):
    """launcher.main as the packaged exe runs it, up to where it would go on with a window of its own (``Opens``)."""
    from phonyscreen import logsetup

    def opens():
        raise Opens

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "argv", ["PhonyScreen.exe"])
    monkeypatch.setattr(logsetup, "setup", lambda **k: None)
    monkeypatch.setattr(launcher, "is_admin", opens)
    monkeypatch.setattr(secondstart, "hung", False)
    for var in (secondstart.BY_UPDATER, updater.MARKER_ENV, "PHONYSCREEN_ASK_FROM_SOURCE"):
        monkeypatch.delenv(var, raising=False)


class Opens(Exception):
    """This start goes on: a window of its own."""


def goes_on(argv):
    try:
        assert launcher.main(argv) == 0
        return False
    except Opens:
        return True


def test_only_a_plain_packaged_start_asks(packaged, monkeypatch, tmp_path):
    assert secondstart.why_not([]) == secondstart.why_not(["--login"]) == ""
    for argv in (["setup"], ["--usb"], ["-v"], ["--wifi", "10.0.0.2"], ["--login", "--usb"]):
        assert secondstart.why_not(argv)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "PhonyScreen.exe"))
    secondstart.mark_installed()  # what the setup does just before it starts PhonyScreen
    assert "just installed" in secondstart.why_not([])
    os.utime(tmp_path / secondstart.JUST_INSTALLED, (time.time() - secondstart.JUST - 1,) * 2)
    assert secondstart.why_not([]) == ""
    monkeypatch.setattr(sys, "frozen", False)
    assert secondstart.why_not([]) == "started from source"


def test_the_start_ends_once_the_window_is_shown(copy, packaged, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(instances, "take_over", lambda *a, **k: pytest.fail("closed the open copy"))
    c = copy()
    assert not goes_on([])
    assert c.shown and "second start: no new window (" in caplog.text
    c.state = STUCK
    c.door._told = None
    assert goes_on([])
    assert "second start: a new window (the open one has no connection)" in caplog.text


def test_a_question_that_fails_never_leaves_you_without_a_window(packaged, monkeypatch):
    monkeypatch.setattr(secondstart, "tray_windows", lambda: 1 / 0)
    assert goes_on([])


@pytest.mark.parametrize("state", [FINE, STUCK])
def test_a_start_with_windows_leaves_an_open_window_alone(copy, packaged, state):
    c = copy(state=state)
    assert not goes_on(["--login"])
    assert not c.shown and "show" not in c.events and "close" not in c.events


def test_a_start_with_windows_opens_one_when_none_is_open_or_it_hangs(copy, packaged, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["PhonyScreen.exe", "--login"])
    assert goes_on(["--login"])
    assert sys.argv == ["PhonyScreen.exe"]  # (an update's restart mustn't be a start with Windows)
    copy(hangs=True)
    assert goes_on(["--login"])


# -- updates: the helper waits for the new version's own window, or puts the old one back ----------------
def update(tmp_path, monkeypatch):
    """A zip copy's update while a window of the same version is open. Each start decides as the real exe does."""
    install, app = test_updater.fake_install(tmp_path)
    started = []

    def start(exe, args, env):
        with monkeypatch.context() as m:
            for var in (secondstart.BY_UPDATER, updater.MARKER_ENV):
                m.delenv(var, raising=False)
                if var in env:
                    m.setenv(var, env[var])
            opened = goes_on(list(args))
        started.append((exe.read_text(), opened))
        if opened and updater.MARKER_ENV in env:
            open(env[updater.MARKER_ENV], "w").close()
        return test_updater.FakeProc(None if opened else 0)

    return updater.apply_update(install, app, "0.2.0", "0.1.0", 0, [], start=start, start_timeout=1.0), started


def test_an_update_is_not_rolled_back_by_an_open_window(copy, packaged, monkeypatch, tmp_path):
    c = copy()
    assert update(tmp_path, monkeypatch) == ("done", [("new", True)])
    assert c.events == []  # the open one wasn't even asked


def test_it_would_be_if_the_updaters_start_asked(copy, packaged, monkeypatch, tmp_path):
    copy()  # (the danger is real: this is what the test above guards against)
    monkeypatch.setattr(secondstart, "why_not", lambda argv: "")
    assert update(tmp_path, monkeypatch)[0] == "rolled_back"


def test_the_old_version_put_back_opens_its_window_too(copy, packaged, monkeypatch, tmp_path):
    install, app = test_updater.fake_install(tmp_path)
    seen = []

    def start(exe, args, env):
        seen.append((exe.read_text(), env.get(secondstart.BY_UPDATER)))
        return test_updater.FakeProc(3 if exe.read_text() == "new" else None)

    assert updater.apply_update(install, app, "0.2.0", "0.1.0", 0, [], start=start, start_timeout=1.0) == "rolled_back"
    assert seen == [("new", "1"), ("old", "1")]


# -- closing the open copy ---------------------------------------------------------------------------------
PROGRAM = """
import sys, threading, time
sys.path.insert(0, sys.argv[1])
from phonyscreen import secondstart, tray
tray.Tray._add_icon = lambda self, *a: True
tray.Tray._take_keys = lambda self, u: None
secondstart.TRAY_CLASS = sys.argv[4]
end = threading.Event()
t = tray.Tray(lambda a: None, lambda: (True, False))
t.door = secondstart.Door(lambda a: end.set() if a == "close" and sys.argv[2] == "fine" else None)
t.start()
print("up", flush=True)
end.wait(40)
t.door.leaving = True
time.sleep(float(sys.argv[3]))
t.stop()
"""


def program(how, letting_go=0.0):
    p = subprocess.Popen([sys.executable, "-c", PROGRAM, os.path.dirname(os.path.dirname(os.path.abspath(__file__))), how, str(letting_go), CLASS],
                         stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "up"
    return p


def pid_of_tray():
    import ctypes

    pid = secondstart.wt.DWORD()
    secondstart._user32().GetWindowThreadProcessId(secondstart.tray_windows()[0], ctypes.byref(pid))
    return pid.value  # (the venv's python.exe starts another one)


@pytest.mark.parametrize("letting_go, graceful", [(0.0, 10.0), (2.0, 1.0)])  # (slower than its time, but on its way: waited for)
def test_a_copy_is_asked_to_close(monkeypatch, letting_go, graceful):
    monkeypatch.setattr(instances, "_windows_of", lambda pid: [])  # WM_CLOSE reaches nothing, as with an administrator's window
    p = program("fine", letting_go)
    try:
        assert instances.end_process(pid_of_tray(), graceful=graceful) == "closed"
        assert p.wait(10) == 0  # by itself, not ended
    finally:
        p.kill()


def test_a_hanging_copy_is_ended_after_its_shorter_time():
    p = program("hangs")
    try:
        t = time.monotonic()
        assert instances.end_process(pid_of_tray(), graceful=1.0) == "ended"
        assert time.monotonic() - t < 3
    finally:
        p.kill()


@pytest.mark.parametrize("hung, seconds", [(True, 3.0), (False, 10.0)])
def test_the_new_start_waits_less_for_one_that_hangs(monkeypatch, hung, seconds):
    waits = []
    monkeypatch.setattr(secondstart, "hung", hung)
    monkeypatch.setattr(instances, "list_processes", lambda: [{"pid": 4242, "ppid": 1, "name": "PhonyScreen.exe", "cmd": "phonyscreen.py"}])
    monkeypatch.setattr(instances, "viewer_window_pids", lambda: frozenset({4242}))
    monkeypatch.setattr(instances, "end_process", lambda pid, graceful=0.0: waits.append(graceful) or "ended")
    assert instances.take_over() == 1 and waits == [seconds]


def test_asking_notes_whether_it_hangs(copy, monkeypatch):
    monkeypatch.setattr(secondstart, "hung", False)
    c = copy(hangs=True)
    assert not ask().shown and secondstart.hung
    c.hangs = False
    assert ask().shown and not secondstart.hung


def test_no_new_text_is_logged_about_anybody(copy, packaged, caplog):
    """Which way and why, and nothing else: no folder, name or number of a program."""
    caplog.set_level(logging.INFO)
    copy()
    goes_on([])
    lines = [r.getMessage() for r in caplog.records if "second start" in r.getMessage()]
    assert lines and all("\\" not in ln and str(os.getpid()) not in ln and (os.environ.get("USERNAME") or "?") not in ln for ln in lines)
