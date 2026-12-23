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
    """The switch for tries by hand: it asks at each return, and never shows the iPhone."""
    monkeypatch.setenv("PHONYSCREEN_HELLO_EVERY_TIME", "1")
    g = hello.Gate(True, 0.0)
    assert g.covered
    g.begin()
    g.result("verified", 1.0)
    assert not g.covered
    g.returning(2.0)
    assert g.covered and g.should_auto()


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
