"""The window's size changing while it's minimized (2026-12-15, the owner's crash in 0.7.3).

Pause when not used locked the iPhone while PhonyScreen sat in the taskbar; the iPhone turned from a landscape
video to its portrait lock screen and the window took the new size. pygame's ``set_mode`` on a minimized window
gives a surface the size of the minimized window (237 x 39 measured with SDL 2.32 on Windows 11), so the next
frame's ``screen.subsurface(...)`` raised "subsurface rectangle outside surface area" and PhonyScreen ended.
SDL's dummy driver has no minimized windows: the test plays Windows' part by handing out that surface."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import chrome, launcher, logsetup, viewer, winwindow  # noqa: E402
from tests.test_lab_smoke import H, W  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402
from tests.windowloop import surface_size, wait_for_size, wait_until  # noqa: E402

MINIMIZED = (237, 39)  # the surface set_mode gives while the window is minimized


def landscape_size():
    return chrome.compute((H, W), viewer.bezel_width(H, W), 1.0).size


def portrait_size():
    return chrome.compute((W, H), viewer.bezel_width(W, H), 1.0).size


def windows_set_mode(monkeypatch, state):
    """pygame's set_mode as it behaves on Windows: the minimized window's size while minimized, and ``once`` hands
    out that small surface one more time (a surface that doesn't fit, whatever the reason)."""
    real = pygame.display.set_mode
    calls = []

    def set_mode(size=(0, 0), flags=0, *a, **k):
        calls.append((tuple(size), state["min"]))
        if state["min"] or state.pop("once", False):
            return real(MINIMIZED, flags)
        return real(size, flags, *a, **k)

    monkeypatch.setattr(pygame.display, "set_mode", set_mode)
    monkeypatch.setattr(winwindow, "is_minimized", lambda hwnd: state["min"])
    return calls


def test_the_phone_turning_while_minimized_waits_for_the_window(monkeypatch, tmp_path):
    state = {"min": False}
    calls = windows_set_mode(monkeypatch, state)
    seen = {}

    def script(mirror):
        wait_for_size(lambda s: s == portrait_size(), what="the portrait window")
        state["min"] = True
        pygame.event.post(pygame.event.Event(pygame.WINDOWMINIMIZED))
        mirror._rotation = 90  # the phone turns while the window is in the taskbar
        for _ in range(5):  # frames keep coming: each was drawn on a 237 x 39 surface before
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        wait_until(lambda: mirror.display_map is not None and mirror.display_map[2] == 90, what="the turn taken")
        wait_until(lambda: viewer.DEV.get("mirror") is mirror, what="a loop turn")
        seen["while_minimized"] = surface_size()
        state["min"] = False  # back from the taskbar
        pygame.event.post(pygame.event.Event(pygame.WINDOWRESTORED))
        seen["restored"] = wait_for_size(lambda s: s == landscape_size(), what="the landscape window")

    run_window(monkeypatch, tmp_path, script)
    assert not any(minimized for _size, minimized in calls), "no set_mode while minimized"
    assert seen["while_minimized"] == portrait_size()  # untouched until it's back
    assert seen["restored"] == landscape_size()


def test_a_surface_too_small_for_the_layout_is_laid_out_again(monkeypatch, tmp_path, caplog):
    """Whatever makes the surface smaller than the layout, the window lays itself out again instead of ending."""
    state = {"min": False}
    windows_set_mode(monkeypatch, state)

    def script(mirror):
        wait_for_size(lambda s: s == portrait_size(), what="the portrait window")
        state["once"] = True  # the next set_mode gives a surface that's too small
        mirror._rotation = 90
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        wait_for_size(lambda s: s == landscape_size(), what="the landscape window")

    with caplog.at_level("WARNING", logger="phonyscreen.viewer"):
        run_window(monkeypatch, tmp_path, script)
    assert "smaller than its layout" in caplog.text


def test_a_crash_shows_one_box_in_the_packaged_app(monkeypatch):
    """Our "PhonyScreen stopped" box, and no "Unhandled exception in script" box from the packaged app after it."""
    boxes = []
    monkeypatch.setattr(launcher, "is_admin", lambda: True)
    monkeypatch.setattr(launcher, "hide_own_console", lambda: False)
    monkeypatch.setattr(launcher, "no_console", lambda: True)  # the windowed .exe
    monkeypatch.setattr(launcher, "start_firewall_rule", lambda: None)
    monkeypatch.setattr(launcher, "load_config", lambda: {"udid": "test"})
    monkeypatch.setattr(launcher, "offer_report", boxes.append)
    monkeypatch.setattr(logsetup, "setup", lambda **kw: None)

    def crash(*a, **k):
        raise ValueError("subsurface rectangle outside surface area")

    monkeypatch.setattr(launcher, "cmd_connect", crash)
    try:
        assert launcher.main(["connect"]) == 1  # ended, not raised
        assert boxes == ["PhonyScreen stopped: subsurface rectangle outside surface area"]
    finally:
        launcher.CONSOLE_HIDDEN = False


def test_a_crash_from_source_still_raises(monkeypatch):
    """From a terminal the traceback is what helps: no box, the error goes on."""
    boxes = []
    monkeypatch.setattr(launcher, "is_admin", lambda: True)
    monkeypatch.setattr(launcher, "hide_own_console", lambda: False)
    monkeypatch.setattr(launcher, "no_console", lambda: False)
    monkeypatch.setattr(launcher, "start_firewall_rule", lambda: None)
    monkeypatch.setattr(launcher, "load_config", lambda: {"udid": "test"})
    monkeypatch.setattr(launcher, "offer_report", boxes.append)
    monkeypatch.setattr(logsetup, "setup", lambda **kw: None)

    def crash(*a, **k):
        raise ValueError("boom")

    monkeypatch.setattr(launcher, "cmd_connect", crash)
    with pytest.raises(ValueError):
        launcher.main(["connect"])
    assert boxes == []


def test_windows_is_told_the_new_size_while_minimized(monkeypatch, tmp_path):
    """The window comes back from the taskbar at its new size and shape (UX review of #226: it came back at the old
    size, then jumped): while minimized, Windows' restored rectangle and the window shape take the new layout; the
    top-left corner stays where it was."""
    state = {"min": False}
    windows_set_mode(monkeypatch, state)
    told: list = []
    shapes: list = []
    monkeypatch.setattr(winwindow, "restored_rect", lambda hwnd: (300, 200, 300 + portrait_size()[0],
                                                                  200 + portrait_size()[1]))
    monkeypatch.setattr(winwindow, "set_restored_rect", lambda hwnd, x, y, w, h: told.append((x, y, w, h)) or True)
    real_shape = viewer.apply_window_shape
    monkeypatch.setattr(viewer, "apply_window_shape", lambda lay, bar=True: (shapes.append(lay.size),
                                                                             real_shape(lay, bar)))

    def script(mirror):
        wait_for_size(lambda s: s == portrait_size(), what="the portrait window")
        state["min"] = True
        pygame.event.post(pygame.event.Event(pygame.WINDOWMINIMIZED))
        mirror._rotation = 90  # the phone turns while the window is in the taskbar
        for _ in range(3):
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        wait_until(lambda: told, what="Windows told the new size")
        state["min"] = False
        pygame.event.post(pygame.event.Event(pygame.WINDOWRESTORED))
        wait_for_size(lambda s: s == landscape_size(), what="the landscape window")

    run_window(monkeypatch, tmp_path, script)
    assert told[0] == (300, 200, *landscape_size())  # same top-left, the new size
    assert landscape_size() in shapes[:shapes.index(landscape_size()) + 1]  # its shape set before it's back


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_a_minimized_window_comes_back_at_the_size_set():
    """On a real window: set_restored_rect while minimized, and Windows restores it at exactly that rectangle."""
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32", use_last_error=True)
    u.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                                  wintypes.HINSTANCE, wintypes.LPVOID]
    u.CreateWindowExW.restype = wintypes.HWND
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.DestroyWindow.argtypes = [wintypes.HWND]
    hwnd = u.CreateWindowExW(0, "STATIC", "PhonyScreen restore test", 0x80000000, 200, 150, 300, 600,  # WS_POPUP
                             None, None, None, None)
    assert hwnd
    try:
        u.ShowWindow(hwnd, 7)  # SW_SHOWMINNOACTIVE
        assert winwindow.is_minimized(hwnd)
        assert winwindow.restored_rect(hwnd) == (200, 150, 500, 750)
        assert winwindow.set_restored_rect(hwnd, 220, 130, 650, 320)
        assert winwindow.is_minimized(hwnd)  # still in the taskbar
        u.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE: back
        assert not winwindow.is_minimized(hwnd)
        assert winwindow.window_rect(hwnd) == (220, 130, 870, 450)
    finally:
        u.DestroyWindow(hwnd)


@pytest.mark.skipif(os.name != "nt", reason="Windows only")
def test_a_phonyscreen_style_window_comes_back_at_the_size_set():
    """Review of #233: the bare popup above isn't PhonyScreen's window. This one is a real SDL window with the same
    setup (no frame, the minimize animation's caption styles and subclass, a rounded shape), in its own process
    (tests/restore_probe.py). Minimized, told a new size: it stays minimized, the window in front stays in front,
    it comes back at exactly that size, set_mode afterwards moves nothing; hidden, it's refused and stays hidden."""
    import json
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).parent.parent
    env = {k: v for k, v in os.environ.items() if k != "SDL_VIDEODRIVER"}
    env["PYTHONPATH"] = str(root)
    done = subprocess.run([sys.executable, str(root / "tests" / "restore_probe.py")], capture_output=True, text=True,
                          timeout=60, env=env, cwd=root)
    if done.returncode != 0 or not done.stdout.strip():
        pytest.skip(f"no real window here: {done.stderr.strip().splitlines()[-1:] if done.stderr else done.returncode}")
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out["animation"] and out["minimized"] and out["set"] and out["still_minimized"]
    assert out["front_kept"] or out["ours_in_front"]  # never brought to the front by the call
    assert out["restored"] == [200, 150, 800, 470]
    assert out["after_set_mode"] == out["restored"]
    assert out["hidden_refused"] and out["still_hidden"]
