"""Windows Hello's dialog is the window in front while the camera looks (0x80098044, "invalid ticket", known issue #341; owner
2026-12-23): PhonyScreen asks only once its own window is in front, brings Windows' dialog there if it opened behind, never
any other window, and stays behind it until the answer. Only a yes shows the iPhone, and at most one retry comes by itself."""

import os
import subprocess
import sys
import threading
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import hello, viewer, winwindow  # noqa: E402
from tests.test_hello_retry import FAILS, Windows  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402
from tests.windowloop import wait_until  # noqa: E402

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
DIALOG = (4242, 99)


class Desktop:
    """Which window is in front, made up: Windows' dialog opens ``behind`` ours, and comes forward after ``tries``."""

    def __init__(self, monkeypatch, behind=True, tries=1):
        self.up, self.front, self.tries, self.brought = True, not behind, tries, 0
        monkeypatch.setattr(hello, "dialog_open", lambda: self.up)
        monkeypatch.setattr(hello, "windows_dialog", lambda: DIALOG if self.up else None)
        monkeypatch.setattr(hello, "dialog_in_front", lambda d: self.front)
        monkeypatch.setattr(hello, "bring_dialog", self.bring)
        monkeypatch.setattr(hello, "DIALOG_LOOK", 0.01)

    def bring(self, dialog):
        assert dialog == DIALOG
        self.brought += 1
        self.front = self.front or self.brought >= self.tries


def watched(seconds, during=lambda w: None):
    w = hello.DialogWatch()
    time.sleep(seconds / 2)
    during(w)
    time.sleep(seconds / 2)
    said = w.said()
    w.over.set()
    return w, said


def test_a_dialog_behind_our_window_is_brought_to_the_front(monkeypatch):
    d = Desktop(monkeypatch, behind=True, tries=3)
    w, said = watched(0.4)
    assert d.brought == 3 and w.front and said.startswith("dialog opened not in front, brought there after 0.")
    assert "in front at the answer" in said


def test_a_dialog_in_front_is_left_alone(monkeypatch):
    d = Desktop(monkeypatch, behind=False)
    _w, said = watched(0.2)
    assert d.brought == 0 and said == "dialog opened in front, in front at the answer"


def test_after_two_seconds_it_is_left_alone(monkeypatch):
    """The user may have gone to another window meanwhile."""
    monkeypatch.setattr(hello, "FRONT_SECONDS", 0.15)
    d = Desktop(monkeypatch, behind=False)

    def leave(_w):
        d.front = False
        d.tries = 10 ** 6

    _w, said = watched(0.6, leave)
    assert d.brought == 0 and "not in front at the answer, behind for 0." in said


def test_one_that_never_comes_forward_is_said_so(monkeypatch):
    monkeypatch.setattr(hello, "FRONT_SECONDS", 0.15)
    d = Desktop(monkeypatch, behind=True, tries=10 ** 6)
    _w, said = watched(0.5)
    n = d.brought
    assert n and "couldn't be brought there, not in front at the answer" in said


def test_the_answers_line_says_it(monkeypatch, caplog):
    caplog.set_level("INFO", logger="phonyscreen")
    Desktop(monkeypatch, behind=False)
    monkeypatch.setattr(hello, "BACK_WAIT", 0.1)
    done = threading.Event()
    hello.Asker(lambda r: done.set(), verify_fn=lambda *a: time.sleep(0.2) or "verified").ask(None, about="start, in front")
    assert done.wait(5)
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("Windows Hello: verified"))
    assert "start, in front, windowless prompt, dialog opened in front, in front at the answer, 0." in line


OTHER = """
import ctypes, sys, time
from ctypes import wintypes as wt
u = ctypes.WinDLL("user32"); k = ctypes.WinDLL("kernel32"); k.GetModuleHandleW.restype = wt.HMODULE
P = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
u.DefWindowProcW.restype, u.DefWindowProcW.argtypes = ctypes.c_ssize_t, [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
class C(ctypes.Structure):
    _fields_ = [("s", wt.UINT), ("p", P), ("a", ctypes.c_int), ("b", ctypes.c_int), ("i", wt.HANDLE), ("ic", wt.HANDLE),
                ("c", wt.HANDLE), ("br", wt.HANDLE), ("m", wt.LPCWSTR), ("n", wt.LPCWSTR)]
proc = P(lambda h, m, w, l: u.DefWindowProcW(h, m, w, l))
c = C(p=proc, i=k.GetModuleHandleW(None), n="Credential Dialog Xaml Host"); u.RegisterClassW(ctypes.byref(c))
u.CreateWindowExW.restype = wt.HWND
u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD] + [ctypes.c_int] * 4 + [wt.HANDLE] * 4
h = u.CreateWindowExW(0x08000080, c.n, "x", 0x80000000, -900, -900, 40, 40, None, None, c.i, None)
u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]; u.ShowWindow(h, 4); print(h, flush=True)
m = wt.MSG()
while time.time() < T0 + 40:
    while u.PeekMessageW(ctypes.byref(m), None, 0, 0, 1): u.DispatchMessageW(ctypes.byref(m))
    time.sleep(0.02)
""".replace("T0", "START").replace("m = wt.MSG()", "m = wt.MSG(); START = time.time()")


@windows_only
def test_only_windows_own_dialog_is_ever_touched(monkeypatch):
    """Another program's window with the very same class name isn't it; the program's path decides (a real window)."""
    p = subprocess.Popen([sys.executable, "-c", OTHER], stdout=subprocess.PIPE, text=True)
    try:
        hwnd = int(p.stdout.readline())
        wait_until(lambda: hwnd in hello._dialogs(), 5, "the made-up window")
        found = hello.windows_dialog()
        assert found is None or found[0] != hwnd
        pid, path = hello._process_path(hello._front_user32(), hwnd)
        assert path.lower().endswith("python.exe")
        monkeypatch.setattr(hello, "dialog_program", lambda: path)
        assert hello.windows_dialog() == (hwnd, pid)  # (it would be found if it were Windows' own)
        assert hello.dialog_in_front((hwnd, pid)) is False
    finally:
        p.kill()
        p.wait(5)


def test_the_cover_after_two_failed_answers():
    g = hello.Gate(True, 0.0)
    notes = []
    for t in (1.0, 2.0, 3.0):
        g.begin()
        g.result(hello.INTERRUPTED, t)
        notes.append(g.note)
    assert notes == [hello.TRY_AGAIN, hello.LOST_TWICE, hello.LOST_TWICE] and g.covered
    g.begin()
    g.result("canceled", 4.0)
    assert g.note == "" and g.covered


def test_every_time_only_ever_asks_more(monkeypatch):
    """The switch for tries by hand: whatever happens in whatever order, the iPhone is covered with it whenever it would be
    without it, and any other value does nothing."""
    import random

    def play(seed, value):
        monkeypatch.setenv("PHONYSCREEN_HELLO_EVERY_TIME", value) if value is not None else monkeypatch.delenv(
            "PHONYSCREEN_HELLO_EVERY_TIME", raising=False)
        rnd, now, out = random.Random(seed), 0.0, []
        g = hello.Gate(True, now)
        for _ in range(60):
            now += rnd.choice((0.1, 5.0, 120.0, 400.0))
            what, answer = rnd.choice(("return", "return", "ask", "ask", "away", "hidden")), rnd.choice(
                ("verified", "verified", "canceled", "busy", hello.INTERRUPTED, "retries_exhausted"))
            if what == "return":
                g.returning(now)
            elif what == "away":
                g.away()
            elif what == "hidden":
                g.hidden()
            elif g.can_ask():
                g.begin()
                g.result(answer, now)
                g.take_retry(True)
            out.append((g.covered, what == "ask" and answer == "verified"))
        return out

    more = 0
    for seed in range(200):
        usual, every = play(seed, None), play(seed, "1")
        for (covered, _y), (covered_every, yes) in zip(usual, every):
            assert covered_every or not covered, seed  # never shown where it would be covered
        more += sum(e[0] for e in every) - sum(u[0] for u in usual)
        assert play(seed, "0") == play(seed, "") == play(seed, "yes") == usual
        shown = [e for prev, e in zip([(True, False)] + every, every) if prev[0] and not e[0]]
        assert all(yes for _c, yes in shown)  # and only a yes ever shows it
    assert more > 0


# -- our window comes back ----------------------------------------------------------------------------------------------
class After:
    """Windows after an answer, made up: which window is in front once the dialog is gone."""

    def __init__(self, monkeypatch, front, on_screen=True):
        self.front, self.taken = front, 0
        monkeypatch.setattr(winwindow, "is_foreground", lambda hwnd: self.front)
        monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: on_screen)
        monkeypatch.setattr(winwindow, "take_front", self.take)
        monkeypatch.setattr(hello, "BACK_WAIT", 0.2)
        monkeypatch.setattr(hello, "_pressed_elsewhere", lambda pid: False)

    def take(self, hwnd):
        self.taken += 1
        self.front = True
        return True


def seen(monkeypatch, up=False, left=False):
    monkeypatch.setattr(hello, "dialog_open", lambda: up)
    monkeypatch.setattr(hello, "windows_dialog", lambda: None)
    w = hello.DialogWatch()
    w.seen, w.left = True, left
    w.over.set()
    return w


def test_another_window_in_front_after_the_dialog_we_take_the_front_back(monkeypatch):
    a = After(monkeypatch, front=False)
    assert "brought back" in hello.come_back(1, seen(monkeypatch)) and a.taken == 1


def test_windows_gave_it_back_by_itself_nothing_is_taken(monkeypatch):
    a = After(monkeypatch, front=True)
    assert hello.come_back(1, seen(monkeypatch)) == "PhonyScreen is in front" and a.taken == 0


def test_a_window_the_user_chose_keeps_the_front(monkeypatch):
    a = After(monkeypatch, front=False)
    assert "stays behind: the user went" in hello.come_back(1, seen(monkeypatch, left=True))
    monkeypatch.setattr(hello, "_pressed_elsewhere", lambda pid: True)  # right after the answer
    assert "stays behind: the user went" in hello.come_back(1, seen(monkeypatch))
    assert a.taken == 0


def test_never_over_a_dialog_still_there_nor_out_of_the_tray(monkeypatch):
    a = After(monkeypatch, front=False)
    assert "still there" in hello.come_back(1, seen(monkeypatch, up=True)) and a.taken == 0
    a = After(monkeypatch, front=False, on_screen=False)
    assert "hidden or minimized" in hello.come_back(1, seen(monkeypatch)) and a.taken == 0


def test_the_click_that_asked_isnt_leaving(monkeypatch):
    """The tray icon's click comes before Windows' dialog is in front; a click elsewhere after that is leaving."""
    clicks = [True]
    monkeypatch.setattr(hello, "_pressed_elsewhere", lambda pid: bool(clicks and clicks.pop()))
    Desktop(monkeypatch, behind=True)
    w, _said = watched(0.2)
    assert not w.left and not clicks
    Desktop(monkeypatch, behind=False)
    w, _said = watched(0.3, lambda _w: clicks.append(True))
    assert w.left


def test_another_program_in_front_during_the_dialog_is_leaving_but_not_after_the_answer(monkeypatch):
    monkeypatch.setattr(hello, "FRONT_SECONDS", 0.05)
    monkeypatch.setattr(hello, "_pressed_elsewhere", lambda pid: False)
    monkeypatch.setattr(hello, "_front_owner", lambda: 777)
    for answered in (False, True):
        d = Desktop(monkeypatch, behind=False)

        def other(w):
            w.answered = answered  # (the dialog closing hands the front on by itself)
            d.front, d.tries = False, 10 ** 6

        w, _said = watched(0.4, other)
        assert w.left is not answered


@pytest.mark.parametrize("answer", ["verified", "canceled", FAILS])
@pytest.mark.parametrize("windowless", [False, True])
def test_our_window_is_on_again_before_anyone_hears_the_answer(monkeypatch, answer, windowless):
    """Switched off while Windows' dialog closes, ours loses the front to the next window (measured with real windows)."""
    order, back = [], threading.Event()
    monkeypatch.setattr(winwindow, "enable", lambda hwnd: order.append(("on", hwnd)))
    monkeypatch.setattr(hello, "come_back", lambda hwnd, watch: order.append(("back", hwnd)) or "x")

    def verify(hwnd, message, cancel):
        order.append(("answered", hwnd))
        if answer == FAILS:
            raise hello.HelloError("the async operation failed (0x80098044)", hello.INTERRUPTED_HR)
        return answer

    hello.Asker(lambda r: order.append(("told", r)), verify_fn=verify, back=back.set).ask(5, windowless=windowless)
    assert back.wait(5)
    assert [k for k, _v in order] == ["answered", "on", "told", "back"]
    assert order[1][1] == order[3][1] == 5  # ours, also for the prompt without a window


# -- in the real window loop --------------------------------------------------------------------------------------------
def focus():
    pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSGAINED))


@windows_only
def test_it_asks_only_once_our_window_is_in_front(monkeypatch, tmp_path):
    win = Windows(monkeypatch, ["canceled"])
    at = {"front": False}
    monkeypatch.setattr(winwindow, "is_foreground", lambda hwnd: at["front"])

    def script(mirror):
        focus()
        time.sleep(1.0)
        assert win.asked == []  # focused as pygame says, but another window is in front
        at["front"], t = True, time.perf_counter()
        wait_until(lambda: win.asked, what="the prompt")
        assert time.perf_counter() - t >= hello.STEADY - 0.05
        time.sleep(0.6)

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"hello": True}})
    assert win.asked == ["window"]


@windows_only
@pytest.mark.parametrize("back", [True, False], ids=["in front again", "another window in front"])
def test_the_retry_waits_for_the_front(monkeypatch, tmp_path, back):
    win = Windows(monkeypatch, [FAILS, "canceled"])
    monkeypatch.setattr(hello, "RETRY_WAIT", 1.0)
    at = {"front": True}
    monkeypatch.setattr(winwindow, "is_foreground", lambda hwnd: at["front"])
    win.at_answer = lambda: at.update(front=False)

    def script(mirror):
        focus()
        wait_until(lambda: len(win.answers) == 1, what="the first answer")
        time.sleep(0.5)
        assert win.asked == ["window"]
        if back:
            at["front"] = True
        time.sleep(1.5)
        assert win.asked == (["window", "no window"] if back else ["window"])
        at["front"] = True  # too late: only a click asks now
        time.sleep(0.8)
        assert len(win.asked) == (2 if back else 1)

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"hello": True}})


@windows_only
def test_our_window_stays_behind_the_dialog(monkeypatch, tmp_path):
    """Kept on top, its re-check and the tray's click never put our window over Windows' dialog."""
    win = Windows(monkeypatch, ["canceled"])
    tops, shows, brought = [], [], []
    monkeypatch.setattr(viewer, "set_always_on_top", lambda on: tops.append((win.up, on)))
    monkeypatch.setattr(winwindow, "is_topmost", lambda hwnd: False)
    monkeypatch.setattr(winwindow, "show_window", lambda hwnd: shows.append(win.up))
    monkeypatch.setattr(hello.Asker, "bring", lambda self: brought.append(1))
    ask = win.verify

    def slow(hwnd, message, cancel):
        time.sleep(1.2)
        return ask(hwnd, message, cancel)

    monkeypatch.setattr(hello, "verify", slow)

    def script(mirror):
        focus()
        wait_until(lambda: win.asked, what="the prompt")
        n = len(tops)
        assert tops[-1][1] is False  # let go of the top as it asks
        pygame.event.post(pygame.event.Event(viewer.TRAY_EVENT, action="settings"))  # brings our window forward otherwise
        time.sleep(0.9)
        assert all(on is False for _up, on in tops[n:]) and brought and not shows
        wait_until(lambda: not win.answers, what="the answer")
        time.sleep(0.8)
        assert tops[-1][1] is True  # and back on top

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"hello": True, "on_top": True}})
