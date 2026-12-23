"""A click on the pill while it fades in reaches PhonyScreen, never the window behind (owner 2026-12-18). While the
pill fades it isn't part of the window's shape (pillfade.py), so with PhonyScreen inactive the first click on the
pill's Settings button went to the window behind and the second opened Settings. pillcatch.Catcher lies over the
pill's place while it fades; when the pill is fully hidden it isn't there: clicks pass through as before."""

import ctypes
import gc
import os
import sys
import time
from ctypes import wintypes

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pytest  # noqa: E402

import pygame  # noqa: E402

from phonyscreen import chrome, minimize, panel, pillcatch, pillfade, viewer, winwindow  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402
from tests.windowloop import wait_until  # noqa: E402


def test_wanted_only_while_it_fades_out_of_the_shape():
    assert pillcatch.wanted("showing", False) and pillcatch.wanted("hiding", False)
    assert not pillcatch.wanted("hiding", True)  # (its first 30 ms: still ours)
    assert not pillcatch.wanted("hidden", False)  # fully hidden: clicks there pass through, as before
    assert not pillcatch.wanted("shown", True)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_a_catcher_gets_its_own_clicks_after_an_earlier_one_is_gone():
    """One window class, one procedure (Windows keeps the first): with one per catcher, a later one's messages went to
    the first, and crashed the process once that was gone (2026-12-22)."""
    u = pillcatch._user32()
    owner = u.CreateWindowExW(0x80 | 0x08000000, "STATIC", None, 0x80000000, 200, 200, 300, 500, None, None,
                              u._k32.GetModuleHandleW(None), None)
    try:
        for _ in range(3):
            got = []
            first = pillcatch.Catcher(owner, lambda kind, x, y: got.append(("first", kind)))
            second = pillcatch.Catcher(owner, lambda kind, x, y: got.append(("second", kind)))
            first.place((210, 210, 100, 30))
            second.place((210, 250, 100, 30))
            for c in (first, second):
                u.SendMessageW(c.hwnd, pillcatch.WM_LBUTTONDOWN, 1, 0)
                assert (first.captured, second.captured) == (c is first, c is second)
                u.SendMessageW(c.hwnd, pillcatch.WM_LBUTTONUP, 0, 0)
            assert got == [("first", "down"), ("first", "up"), ("second", "down"), ("second", "up")]
            first.close()
            del first, c
            gc.collect()
            u.SendMessageW(second.hwnd, pillcatch.WM_MOUSEMOVE, 0, 0)  # (still there, the first one gone)
            second.close()
            assert not pillcatch._CATCHERS
    finally:
        u.DestroyWindow(owner)


# -- the catcher window itself (real Win32) ---------------------------------------------------------------------
@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_catcher_takes_clicks_only_while_placed_and_hands_them_on():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.CreateWindowExW.restype = wintypes.HWND
    u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                  wintypes.HINSTANCE, wintypes.LPVOID]
    u.DestroyWindow.argtypes = [wintypes.HWND]
    u.WindowFromPoint.restype = wintypes.HWND
    u.WindowFromPoint.argtypes = [wintypes.POINT]
    u.SendMessageW.restype = ctypes.c_ssize_t
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                               wintypes.UINT]
    u.GetWindowLongW.restype, u.GetWindowLongW.argtypes = ctypes.c_long, [wintypes.HWND, ctypes.c_int]
    u.GetLayeredWindowAttributes.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD),
                                             ctypes.POINTER(ctypes.c_ubyte), ctypes.POINTER(wintypes.DWORD)]
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    owner = u.CreateWindowExW(0x8, "STATIC", "pill-catch owner", 0x90000000, 300, 300, 400, 200, None, None, None,
                              None)  # (topmost)
    # a place where our owner window is the one under the point (a CI runner's desktop can have another topmost
    # window over a fixed spot: GitHub's Arm64 runner did)
    spot = None
    for x, y in ((300, 300), (700, 200), (100, 500), (900, 600), (50, 50), (500, 800)):
        u.SetWindowPos(owner, None, x, y, 400, 200, 0x0004 | 0x0010)  # (no z-order change, no activation)
        if u.WindowFromPoint(wintypes.POINT(x + 200, y + 40)) == owner:
            spot = (x, y)
            break
    got = []
    c = pillcatch.Catcher(owner, lambda kind, x, y: got.append((kind, x, y)))
    try:
        ox, oy = spot or (300, 300)
        rect = (ox + 120, oy + 20, 160, 40)
        c.place(rect)
        assert c.hwnd
        # what makes Windows send it the mouse, whatever else is on this desktop: shown, layered at opacity 1 (0
        # would let clicks through), not click-through, where it was asked to be
        ex = u.GetWindowLongW(c.hwnd, -20)  # GWL_EXSTYLE
        assert ex & pillcatch.WS_EX_LAYERED and not ex & 0x20  # (WS_EX_TRANSPARENT)
        alpha, flags = ctypes.c_ubyte(), wintypes.DWORD()
        assert u.GetLayeredWindowAttributes(c.hwnd, None, ctypes.byref(alpha), ctypes.byref(flags))
        assert alpha.value == 1 and flags.value & pillcatch.LWA_ALPHA
        r = wintypes.RECT()
        u.GetWindowRect(c.hwnd, ctypes.byref(r))
        assert (r.left, r.top, r.right - r.left, r.bottom - r.top) == rect
        assert u.IsWindowVisible(c.hwnd)
        mid = wintypes.POINT(rect[0] + 80, rect[1] + 20)
        if spot is not None:
            assert u.WindowFromPoint(mid) == c.hwnd  # a click there is ours
        assert u.SendMessageW(c.hwnd, pillcatch.WM_MOUSEACTIVATE, owner, 0) == pillcatch.MA_NOACTIVATE
        u.SendMessageW(c.hwnd, pillcatch.WM_LBUTTONDOWN, 1, (6 << 16) | 5)
        u.SendMessageW(c.hwnd, pillcatch.WM_MOUSEMOVE, 1, (7 << 16) | 9)
        u.SendMessageW(c.hwnd, pillcatch.WM_LBUTTONUP, 0, (7 << 16) | 9)
        assert got == [("down", 425, 326), ("move", 429, 327), ("up", 429, 327)]  # in screen px
        assert not c.captured
        c.place(None)
        assert not u.IsWindowVisible(c.hwnd)
        assert u.WindowFromPoint(mid) != c.hwnd  # gone: clicks pass through again
    finally:
        c.close()
        u.DestroyWindow(owner)


# -- in the window loop: the click lands at 0.05 / 0.15 / 0.3 s after the pointer arrives ---------------------
class FakeScene:
    def __init__(self, *a, **k):
        self.timing = None

    def close(self):
        pass


class FakeCatcher:
    """Where the window would lay the catcher; the test clicks through it as Windows would."""
    last = None

    def __init__(self, owner, on_mouse):
        self.on_mouse, self.rect, self.hwnd, self.captured = on_mouse, None, None, False
        self.placed = []
        FakeCatcher.last = self

    def place(self, rect):
        if rect is None and self.captured:
            return
        if rect != self.rect:
            self.placed.append((time.perf_counter(), rect))
        self.rect = rect

    def close(self):
        pass


def _run(monkeypatch, tmp_path, mini, delay, going=False):
    """A click ``delay`` seconds after the pointer came to the hidden bar, or (``going``) as the bar fades away."""
    monkeypatch.setattr(pillfade, "HIDE_AFTER", 0.2)
    monkeypatch.setattr(minimize, "animations_enabled", lambda: True)
    monkeypatch.setattr(minimize, "use_gpu", lambda: True)  # (the fade plays in an overlay, faked)
    monkeypatch.setattr(minimize.gpuanim, "PillScene", FakeScene)
    monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: True)
    monkeypatch.setattr(winwindow, "window_rect", lambda hwnd: (100, 100, 100 + 900, 100 + 1400))
    monkeypatch.setattr(winwindow, "screen_to_client", lambda hwnd, x, y: (x, y))
    monkeypatch.setattr(winwindow, "client_to_screen", lambda hwnd, x, y: (x, y))
    monkeypatch.setattr(winwindow, "bring_forward", lambda hwnd: None)
    monkeypatch.setattr(viewer, "apply_window_shape", lambda lay, bar=True: None)
    monkeypatch.setattr(pillcatch, "Catcher", FakeCatcher)
    pointer = {"at": None}
    monkeypatch.setattr(winwindow, "pointer_client", lambda hwnd, also=(): pointer["at"])
    got = {}

    def script(mirror):
        # an earlier test's window can still be uncollected garbage: its Fader came first and never hid (CI, both
        # machines, 2026-12-21, once the test order's allocations changed). Collect, then expect this window's alone
        gc.collect()
        lay = next(o for o in gc.get_objects() if isinstance(o, chrome.Layout) and o.bar.w > 0 and o.mini == mini
                   and o.panel is None)
        states = [o for o in gc.get_objects() if isinstance(o, chrome.BarState)]
        faders = [o for o in gc.get_objects() if isinstance(o, pillfade.Fader)]
        assert len(states) == 1 and len(faders) == 1, (len(states), len(faders))
        bs, fader = states[0], faders[0]
        name = "expand" if mini else "settings"
        target = chrome.bar_rects(lay, bs)[name].center
        pointer["at"] = (lay.screen.centerx, lay.screen.bottom - 20, True)  # away: it fades
        if going:
            wait_until(lambda: fader.state == "hiding" and FakeCatcher.last.rect is not None, what="the pill fading away")
        else:
            wait_until(lambda: fader.state == "hidden", what="the pill hidden")
        catcher = FakeCatcher.last
        got["hidden_rect"] = catcher.rect  # fully hidden: nothing over its place
        pointer["at"] = (target[0], target[1], True)  # the pointer arrives on the button
        t0 = time.perf_counter()
        time.sleep(delay)
        got["state"], got["rect"], got["in_shape"] = fader.state, catcher.rect, fader.in_shape
        x, y = target
        if catcher.rect is not None:  # Windows sends the click to the catcher while it's there ...
            catcher.captured = True
            catcher.on_mouse("down", x, y)
            time.sleep(0.05)
            catcher.captured = False
            catcher.on_mouse("up", x, y)
        elif fader.in_shape:  # ... or to the window, once the pill is back in its shape
            for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
                pygame.event.post(pygame.event.Event(t, pos=(x, y), button=1, touch=False))
                time.sleep(0.05)
        got["clicked_at"] = time.perf_counter() - t0
        time.sleep(0.6)
        sp = next((o for o in gc.get_objects() if isinstance(o, panel.SettingsPanel) and o._hits), None)
        got["settings"] = sp is not None and "page:General" in sp._hits
        got["mini_after"] = any(o.mini for o in gc.get_objects() if isinstance(o, chrome.BarState))

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"hide_bar": "always"}, "mini": mini,
                                                   "tips_shown": True, "bar_note_shown": True})
    return got


@pytest.mark.parametrize("delay", [0.05, 0.15, 0.3])
@pytest.mark.parametrize("mini", [False, True], ids=["always", "mini"])
def test_a_click_while_it_comes_back_reaches_phonyscreen(monkeypatch, tmp_path, mini, delay):
    got = _run(monkeypatch, tmp_path, mini, delay)
    assert got["hidden_rect"] is None  # fully hidden: clicks there pass through, as before
    _acted(got, mini)


@pytest.mark.parametrize("mini", [False, True], ids=["always", "mini"])
def test_a_click_while_it_fades_away_reaches_phonyscreen(monkeypatch, tmp_path, mini):
    _acted(_run(monkeypatch, tmp_path, mini, 0.0, going=True), mini)


def _acted(got, mini):
    assert got["rect"] is not None or got["in_shape"], got  # the pill's place is ours: the catcher, or the shape
    if mini:
        assert not got["mini_after"]  # "expand": out of mini mode
    else:
        assert got["settings"]  # the first click opened Settings
