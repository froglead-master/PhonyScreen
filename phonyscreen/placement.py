"""Where the window is and what shape it has (moved out of viewer.py, 2026-12-13): the pointer over our
window, the rounded window shape, keep on top, dragging, the saved position, mini mode's corners."""
from __future__ import annotations

import contextlib
import sys
from typing import Any, Optional

import pygame

from phonyscreen import chrome, models, phoneshape, winwindow


def screen_radius(w: int, h: int) -> float:
    """The phone screen's corner radius at this picture size (the connected model's own; models.py)."""
    return max(4.0, min(w, h) * models.corner_fraction())


def pointer_in_window(hwnd: Optional[int]) -> Optional[tuple[int, int]]:
    """Where the pointer is in our window's client area, or None if another window is under it."""
    if sys.platform != "win32" or not hwnd:
        return None
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = ctypes.WinDLL("user32")
        user32.WindowFromPoint.argtypes = [wt.POINT]
        user32.WindowFromPoint.restype = wt.HWND
        user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
        user32.GetAncestor.restype = wt.HWND
        user32.ScreenToClient.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
        pt = wt.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return None
        under = user32.WindowFromPoint(pt)
        if not under or (user32.GetAncestor(under, 2) or under) != hwnd:  # GA_ROOT
            return None
        user32.ScreenToClient(hwnd, ctypes.byref(pt))
        return pt.x, pt.y
    except Exception:
        return None


def whole_pixels(lay: chrome.Layout) -> list[tuple[int, int, int, int]]:
    """The phone's and the panel's pixels in the window, as rectangles: only those wholly inside their curves. The shadow
    window draws the ones the curves cut through (shadow._edge)."""
    f, p = lay.frame, lay.panel
    out = [(x + f.x, y + f.y, w, h) for x, y, w, h in phoneshape.spans(*lay.disp, screen_radius(*lay.disp), lay.bz)]
    if p is not None:
        out += [(x + p.x, y + p.y, w, h) for x, y, w, h in phoneshape.round_spans(p.w, p.h, chrome.px(44, lay.ui) / 2)]
    return out


def apply_window_shape(lay: "chrome.Layout", bar: bool = True) -> None:
    """Window shape: the rounded phone (screen plus frame), the pill bar (unless it has faded away) and the open
    settings panel."""
    with contextlib.suppress(Exception):
        hwnd = pygame.display.get_wm_info()["window"]
        winwindow.set_shape(hwnd, chrome.shape_rects(lay, bar), whole_pixels(lay))


def set_always_on_top(on: bool) -> None:
    """HWND_TOPMOST on or off. pygame's set_mode drops it on every resize (SDL repositions with
    HWND_NOTOPMOST), so it is set again after each one, and the window loop checks it twice a second."""
    with contextlib.suppress(Exception):
        winwindow.set_topmost(pygame.display.get_wm_info()["window"], on)


def left_button_down() -> bool:
    """The mouse's main button is down right now (not as of the last event read); swapped buttons count."""
    if sys.platform != "win32":
        return False
    with contextlib.suppress(Exception):
        import ctypes

        u = ctypes.windll.user32
        u.GetAsyncKeyState.restype = ctypes.c_short
        return bool(u.GetAsyncKeyState(2 if u.GetSystemMetrics(23) else 1) & 0x8000)  # SM_SWAPBUTTON
    return False


def start_window_drag() -> None:
    """Windows' own move loop until the button is let go. Not if it is up already (a flick, handled late): the loop
    would hold the window on the pointer until the next click."""
    if sys.platform != "win32" or not left_button_down():
        return
    with contextlib.suppress(Exception):
        import ctypes

        hwnd = pygame.display.get_wm_info()["window"]
        ctypes.windll.user32.ReleaseCapture()
        ctypes.windll.user32.SendMessageW(hwnd, 0xA1, 2, 0)  # WM_NCLBUTTONDOWN, HTCAPTION


def window_position() -> Optional[tuple[int, int]]:
    if sys.platform != "win32":
        return None
    with contextlib.suppress(Exception):
        import ctypes
        import ctypes.wintypes

        rect = ctypes.wintypes.RECT()
        ctypes.windll.user32.GetWindowRect(pygame.display.get_wm_info()["window"], ctypes.byref(rect))
        return rect.left, rect.top
    return None


def position_on_screen(x: int, y: int) -> bool:
    if sys.platform != "win32":
        return True
    with contextlib.suppress(Exception):
        import ctypes

        gsm = ctypes.windll.user32.GetSystemMetrics
        vx, vy, vw, vh = gsm(76), gsm(77), gsm(78), gsm(79)  # virtual screen (all monitors)
        return vx <= x <= vx + vw - 100 and vy <= y <= vy + vh - 100
    return False


CORNERS = ("tl", "tr", "bl", "br")


def nearest_corner(rect: tuple[int, int, int, int], area: tuple[int, int, int, int]) -> str:
    """The corner of ``area`` (left, top, right, bottom) nearest to the middle of ``rect``."""
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    return ("t" if cy < (area[1] + area[3]) / 2 else "b") + ("l" if cx < (area[0] + area[2]) / 2 else "r")


def corner_position(corner: str, size: tuple[int, int], area: tuple[int, int, int, int], margin: int) -> tuple[int, int]:
    """Top-left of a window of ``size`` in ``corner`` of ``area``, ``margin`` from its edges."""
    x = area[0] + margin if corner.endswith("l") else area[2] - size[0] - margin
    y = area[1] + margin if corner.startswith("t") else area[3] - size[1] - margin
    return x, y


def saved_position(pos: Any) -> Optional[tuple[int, int]]:
    """A window position from config.json, if it is still on a monitor."""
    if isinstance(pos, (list, tuple)) and len(pos) == 2:
        with contextlib.suppress(TypeError, ValueError):
            x, y = int(pos[0]), int(pos[1])
            if position_on_screen(x, y):
                return x, y
    return None
