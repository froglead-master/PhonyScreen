"""Mini mode (v0.2, owner's pick 2026-12-09): a small phone, always on top, slim pill, its own position."""

import os
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import chrome, sizing, viewer  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402


def test_slim_pill_and_no_panel():
    lay = chrome.compute((270, 588), 12, 1.5, panel_open=True, mini=True)
    assert lay.panel is None and lay.mini
    # the connection's sign, then the buttons; "~": Volume's place (10e). Locked: the keypad in Rotate's place
    assert chrome.bar_items(lay, chrome.BarState(mini=True)) == ["title", "home", "rotate", "~", "expand", "close"]
    assert chrome.bar_items(lay, chrome.BarState(mini=True, locked=True)) == ["title", "home", "keypad", "~", "expand",
                                                                              "close"]
    rects = chrome.bar_rects(lay, chrome.BarState(mini=True))
    assert {r.w for k, r in rects.items() if k != "title"} == {42}  # 28 px buttons, at the smallest size 26
    small = chrome.compute((207, 450), 12, 1.5, mini=True)
    assert {r.w for k, r in chrome.bar_rects(small, chrome.BarState(mini=True)).items() if k != "title"} == {39}
    # slim (owner, 2026-12-09: the full-width bar looked too big on the small phone)
    assert lay.bar.h == 45 and small.bar.h == 42 and lay.bar.w < lay.frame.w and small.bar.w < small.frame.w
    assert lay.bar.centerx == lay.frame.centerx and lay.y0 == chrome.origin_y(1.5, mini=True)
    assert ("mini", "Mini mode  ·  Ctrl+0", "mini") in chrome.menu_items(chrome.BarState())
    assert ("mini", "Mini mode  ·  F10", "mini") in chrome.menu_items(chrome.BarState(keys="fkeys"))


def test_mini_height():
    assert sizing.mini_height(1488, 1400, 1.5) == 595  # owner's 2304 x 1536 at 150 %: 40 % of the work area
    assert sizing.mini_height(1040, 1000, 1.0) == 416
    assert sizing.mini_height(700, 650, 1.0) == 300  # small screens: the floor
    assert sizing.mini_height(600, 650, 1.0) == 300
    assert sizing.mini_height(700, 280, 1.0) == 280  # never more than fits
    assert sizing.mini_height(1488, 1400, 1.5, 0.5) == 744  # the setting
    assert sizing.mini_height(1488, 1400, 1.5, 0.9) == 893  # clamped to MINI_SHARES (60 %)


def test_mini_size_setting_on_its_page():
    from phonyscreen import panel

    row = next(r for r in panel.page_rows("Tray and mini mode", {}) if r.key == "mini_size")
    assert (row.kind, row.lo, row.hi, row.step) == ("slider", 0.25, 0.60, 0.05)
    assert viewer.load_settings({})["mini_size"] == sizing.MINI_SHARE


def test_f10_toggles_mini_mode(monkeypatch, tmp_path):
    got = {"on_top": [], "saved": []}

    def script(mirror):
        monkeypatch.setattr(viewer, "set_always_on_top", lambda on: got["on_top"].append(on))
        got["full"] = mirror.target_height
        for want in ("mini", "full"):
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F10, mod=0, unicode="", scancode=0))
            time.sleep(0.5)
            got[want + "_after"] = mirror.target_height
            got[want + "_on_top"] = got["on_top"][-1] if got["on_top"] else None

    run_window(monkeypatch, tmp_path, script, saved=got["saved"])
    assert got["mini_after"] < got["full"]
    assert got["mini_on_top"] is True  # always on top while mini
    assert got["full_after"] == got["full"]
    assert got["full_on_top"] is False  # the setting (off) again
    flags = [kw.get("mini") for kw in got["saved"] if "mini" in kw]
    assert flags[:2] == [True, False]


def test_set_topmost_really_sets_it():
    """2026-12-09: "on top" did nothing (SetWindowPos without prototypes) and a resize drops it."""
    import sys

    from phonyscreen import winwindow

    if sys.platform != "win32" or winwindow._user32 is None:
        pytest.skip("Windows only")
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.WinDLL("user32", use_last_error=True)  # own prototypes: a truncated HWND made this test flaky
    u32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD] +         [ctypes.c_int] * 4 + [wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    u32.CreateWindowExW.restype = wintypes.HWND
    u32.DestroyWindow.argtypes = [wintypes.HWND]
    # visible popup off-screen: Windows may ignore TOPMOST for a hidden window of a background process
    hwnd = u32.CreateWindowExW(0x80, "STATIC", "t", 0x80000000 | 0x10000000, -32000, -32000, 10, 10, None, None, None, None)
    if not hwnd:
        pytest.skip("no window")
    try:
        assert winwindow.is_topmost(hwnd) is False
        assert winwindow.set_topmost(hwnd, True)
        if not winwindow.is_topmost(hwnd) and os.environ.get("CI"):
            # GitHub's runners have no interactive desktop: SetWindowPos succeeds but the z-order stays
            pytest.skip("this desktop doesn't allow topmost windows (CI)")
        assert winwindow.is_topmost(hwnd) is True
        assert winwindow.set_topmost(hwnd, False) and winwindow.is_topmost(hwnd) is False
    finally:
        u32.DestroyWindow(hwnd)


def test_positions_are_kept_per_mode():
    assert viewer.saved_position(None) is None
    assert viewer.saved_position(["x", 1]) is None
    assert viewer.saved_position([10, 20]) in ((10, 20), None)  # None only if no monitor shows (10, 20)


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()


def test_corners():
    area = (0, 0, 2304, 1488)  # the owner's work area at 150 %
    assert viewer.nearest_corner((1900, 900, 2160, 1500), area) == "br"
    assert viewer.nearest_corner((10, 10, 270, 600), area) == "tl"
    assert viewer.nearest_corner((1500, 100, 1760, 700), area) == "tr"
    assert viewer.nearest_corner((300, 800, 560, 1400), area) == "bl"
    assert viewer.corner_position("br", (260, 700), area, 24) == (2304 - 260 - 24, 1488 - 700 - 24)
    assert viewer.corner_position("tl", (260, 700), area, 24) == (24, 24)
    second = (2304, 0, 4224, 1040)  # a monitor to the right
    assert viewer.corner_position("tr", (200, 500), second, 16) == (4224 - 216, 16)
    assert viewer.nearest_corner((2400, 600, 2600, 1000), second) == "bl"


def test_snap_setting():
    from phonyscreen import panel

    row = next(r for r in panel.page_rows("Tray and mini mode", {}) if r.key == "mini_snap")
    assert row.kind == "toggle"
    assert viewer.load_settings({})["mini_snap"] is True
