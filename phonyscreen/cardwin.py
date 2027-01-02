"""The corner window for PhonyScreen's own notification cards (v0.4).

An always-on-top layered window that never takes the focus (WS_EX_NOACTIVATE, a tool window: no taskbar
button), on a thread of its own with its message loop, like ``tray.py``. The window thread of the viewer
draws the cards (pygame, the same fonts as the rest of the app) and hands over a premultiplied BGRA
picture with where it goes and its hit rectangles; this thread shows it (UpdateLayeredWindow) and
reports mouse moves and clicks: ``on_event(kind, target)`` with kind "hover" / "click" and target the
hit's name (or None), called on this thread.

Cards slide (owner 2026-12-12: "a slide in and slide out"; 2026-12-22: over ``TRAVEL`` px, no longer the whole
width): each card comes in from the right on the resize morph's spring (``morphplan.spring``) while it fades in,
goes out the same way (faster, fading) when it's closed, clicked or expires, and the cards under it glide to
their new places.
The window thread hands over each card's picture (``show_cards``); ``Stack`` works out where every card
is at a given moment, and this thread draws the frames, paced by DwmFlush, so the phone window's loop
never runs for an animation. Windows' "Animation effects" off -> cards appear and go at once.

Swipe to dismiss (owner 2026-12-12): a note dragged sideways follows the pointer (to the right; leftwards
it resists), and on release goes out if it travelled ``SWIPE_FRACTION`` of its width or was flicked
(``SWIPE_SPEED``), else springs back. Going out = a click on its x (``on_event("click", "close:KEY")``),
so the phone side does what the x does. A call is folded that way (its x: "fold:KEY"), the iPhone rings on; its
capsule ("fold:KEY" as a card) takes its place. A press that starts on a button is never a swipe; one that doesn't
move ``DRAG_START`` px sideways stays a click.

Nothing moves while the pointer or a finger is on the cards (owner 2026-12-22, ``Stack.set(held=True)``): what
arrives waits past the last card, what goes leaves its gap. ``RELEASE_SECONDS`` after the pointer left, everything
glides to its place. Only a call that wouldn't fit on the screen that way moves them at once.

A finger needs ``cardlook.TOUCH`` px to hit: small buttons take its taps that far around them (``finger_hit``).

Clicks (v0.8.3, #322): the press and the release must be on the same button (or the same card's free part),
else nothing happens. Answer, Decline and Hang Up take no clicks for ``CALL_GUARD`` after their place changed
(``Stack.set``: the hit areas move at once, the cards' picture follows): a click meant for a message that a
call has just pushed away would land on them.

Keyboard (0.9.0, roadmap 10c): Win + Shift + K (``tray.py``) calls ``focus``. Only then does this window take the
focus, never by itself: the arrows go from card to card, Tab to a card's buttons, Enter does what a click there does,
Delete what the × does, Esc gives the focus back to the window that had it. ``Stack`` holds which card and button
have it, by their names, so a new picture of the cards doesn't lose it; ``on_event("focus", NAME)`` says where to draw
the ring. While the cards have the focus they hold still, as under the pointer.
"""

from __future__ import annotations

import ctypes
import logging
import math
import threading
import time
from ctypes import wintypes as wt
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import pygame

from phonyscreen import cardlook, morphplan

logger = logging.getLogger(__name__)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
WM_CLOSE, WM_MOUSEMOVE, WM_LBUTTONUP, WM_MOUSELEAVE, WM_MOUSEACTIVATE, WM_SETCURSOR = 0x10, 0x200, 0x202, 0x2A3, 0x21, 0x20
WM_LBUTTONDOWN, WM_CAPTURECHANGED, WM_TIMER = 0x201, 0x215, 0x113
WM_KILLFOCUS, WM_KEYDOWN = 0x8, 0x100
VK_TAB, VK_RETURN, VK_SHIFT, VK_ESCAPE, VK_UP, VK_DOWN, VK_DELETE = 0x9, 0xD, 0x10, 0x1B, 0x26, 0x28, 0x2E
KEY_REPEAT = 1 << 30  # WM_KEYDOWN: the key was down already
AWAY_SECONDS = 1.0  # a card put away goes within this (the viewer's answer), or it isn't the user's doing any more
OPENING_SECONDS = 2.0  # Enter on a message brings PhonyScreen's window forward within this
TOUCH_MASK, TOUCH_SIGN = 0xFFFFFF00, 0xFF515700  # GetMessageExtraInfo: a mouse message made from a finger or a pen
WM_QUIT = 0x12
WM_APP_SHOW, WM_APP_HIDE, WM_APP_FOCUS = 0x8000 + 21, 0x8000 + 22, 0x8000 + 23
PM_REMOVE = 1
MA_NOACTIVATE = 3
WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_NOACTIVATE = 0x80000, 0x80, 0x8, 0x08000000
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
TME_LEAVE = 2
IDC_ARROW, IDC_HAND = 32512, 32649


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("dwFlags", wt.DWORD), ("hwndTrack", wt.HWND), ("dwHoverTime", wt.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG), ("biPlanes", wt.WORD),
                ("biBitCount", wt.WORD), ("biCompression", wt.DWORD), ("biSizeImage", wt.DWORD),
                ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG), ("biClrUsed", wt.DWORD),
                ("biClrImportant", wt.DWORD)]


def _dlls() -> tuple[Any, Any, Any]:
    u = ctypes.WinDLL("user32", use_last_error=True)
    g = ctypes.WinDLL("gdi32")
    k = ctypes.WinDLL("kernel32")
    k.GetModuleHandleW.restype, k.GetModuleHandleW.argtypes = wt.HMODULE, [wt.LPCWSTR]
    u.DefWindowProcW.restype = LRESULT
    u.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.RegisterClassW.restype, u.RegisterClassW.argtypes = wt.ATOM, [ctypes.POINTER(WNDCLASSW)]
    u.CreateWindowExW.restype = wt.HWND
    u.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    u.DestroyWindow.argtypes = [wt.HWND]
    u.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
    u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    u.PostQuitMessage.argtypes = [ctypes.c_int]
    u.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    u.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT, wt.UINT]
    u.PeekMessageW.restype = wt.BOOL
    u.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    u.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    u.DispatchMessageW.restype = LRESULT
    u.GetDC.argtypes, u.GetDC.restype = [wt.HWND], wt.HDC
    u.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    u.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT), ctypes.POINTER(wt.SIZE), wt.HDC,
                                      ctypes.POINTER(wt.POINT), wt.COLORREF, ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
    u.UpdateLayeredWindow.restype = wt.BOOL
    u.TrackMouseEvent.argtypes = [ctypes.POINTER(TRACKMOUSEEVENT)]
    u.LoadCursorW.argtypes, u.LoadCursorW.restype = [wt.HINSTANCE, ctypes.c_void_p], wt.HANDLE
    u.SetCursor.argtypes = [wt.HANDLE]
    u.SetWindowPos.argtypes = [wt.HWND, wt.HWND] + [ctypes.c_int] * 4 + [wt.UINT]
    u.SetCapture.argtypes, u.SetCapture.restype = [wt.HWND], wt.HWND
    u.ReleaseCapture.restype = wt.BOOL
    u.GetMessageExtraInfo.restype = ctypes.c_ssize_t
    u.GetForegroundWindow.restype = u.GetShellWindow.restype = wt.HWND
    u.SetForegroundWindow.argtypes = u.IsWindow.argtypes = u.IsWindowVisible.argtypes = [wt.HWND]
    u.SetFocus.argtypes, u.SetFocus.restype = [wt.HWND], wt.HWND
    u.GetKeyState.argtypes, u.GetKeyState.restype = [ctypes.c_int], ctypes.c_short
    u.SetTimer.argtypes, u.SetTimer.restype = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p], ctypes.c_size_t
    u.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
    g.CreateCompatibleDC.argtypes, g.CreateCompatibleDC.restype = [wt.HDC], wt.HDC
    g.DeleteDC.argtypes = [wt.HDC]
    g.CreateDIBSection.argtypes = [wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
    g.CreateDIBSection.restype = wt.HBITMAP
    g.SelectObject.argtypes, g.SelectObject.restype = [wt.HDC, wt.HGDIOBJ], wt.HGDIOBJ
    g.DeleteObject.argtypes = [wt.HGDIOBJ]
    return u, g, k


def hit_at(hits: list[tuple[tuple[int, int, int, int], str]], x: int, y: int) -> Optional[str]:
    """The name of the last (topmost) hit rectangle (x, y, w, h) under the point, in window pixels."""
    for (rx, ry, rw, rh), name in reversed(hits):
        if rx <= x < rx + rw and ry <= y < ry + rh:
            return name
    return None


def finger_hit(hits: list[tuple[tuple[int, int, int, int], str]], x: int, y: int, touch: int) -> Optional[str]:
    """As ``hit_at``, for a finger: beside the card's free part, a small button (×, a count, Show all, a folded call) also
    takes a tap up to where it would be ``touch`` px wide and high. The nearest one counts."""
    name = hit_at(hits, x, y)
    if name is not None and not name.startswith("open:"):
        return name
    best = None
    for (rx, ry, rw, rh), n in hits:
        if n.startswith(("open:", "answer:", "decline:", "hangup:")):
            continue
        gx, gy = max(0, (touch - rw) / 2), max(0, (touch - rh) / 2)
        if rx - gx <= x < rx + rw + gx and ry - gy <= y < ry + rh + gy:
            d = max(rx - x, x - rx - rw, 0) + max(ry - y, y - ry - rh, 0)
            if best is None or d < best[0]:
                best = (d, n)
    return best[1] if best is not None else name


LEAVE_SECONDS = 0.24  # out: quicker than coming in, speeding up as it goes
TRAVEL = 48  # px at 100 %: how far a card comes in and goes out, fading
RELEASE_SECONDS = 0.35  # after the pointer left the cards they go to their places (crossing a gap isn't leaving)
DRAG_START = 8  # px sideways (and more sideways than down) before a press becomes a swipe
SWIPE_FRACTION = 0.35  # of the card's width: let go past this and it goes
SWIPE_SPEED = 700.0  # px/s to the right at the release: a flick goes too (once it moved SWIPE_MIN_PX)
SWIPE_MIN_PX = 16
SPEED_WINDOW = 0.08  # s of pointer samples the release speed is taken over
DRAG_FADE = 0.45  # how much a card fades on its way to the edge while dragged
NUDGE = 0.5  # of the slide: a stack's card steps out this far and back when a note joins it
NUDGE_SECONDS = 0.34
FOLD_FADE = 0.16  # s: an unfolding card appears / a folding one goes within this, moving from / to its stack
CALL_GUARD = 0.5  # s the call buttons take no clicks after their hit areas appeared or moved
# (folding too: a double click on × must not open the capsule that comes up there, one on the capsule not answer)
CALL_ACTIONS = ("answer:", "decline:", "hangup:", "fold:", "unfold:")
Hits = list[tuple[tuple[int, int, int, int], str]]


def _ease_in(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x


@dataclass
class _Card:
    key: str
    surf: Any  # premultiplied picture
    hits: Hits
    y_to: float
    y_from: float
    y_t0: float
    y_dur: float = 0.0
    in_t0: Optional[float] = None  # sliding in since
    out_t0: Optional[float] = None  # sliding out since
    slide: float = 0.0
    drag: Optional[float] = None  # where the pointer holds it (x), while swiped
    out_x0: float = 0.0  # where it started sliding out from (a swipe lets go mid-way)
    back_t0: Optional[float] = None  # springing back since (a swipe that didn't go)
    back_from: float = 0.0
    top: str = ""  # what's on top of it (a stack's newest note)
    nudge_t0: Optional[float] = None  # a note joined its stack: out a little and back, smooth at both ends
    origin: str = ""  # the stack's card it unfolded from (and folds back into)
    fade_t0: Optional[float] = None  # unfolding since (fades in while it moves out from behind its stack)
    fold_t0: Optional[float] = None  # folding back since (fades out while it moves behind its stack)

    def _drag_alpha(self, x: float) -> float:
        return 1.0 - DRAG_FADE * min(1.0, max(0.0, x / max(1.0, self.surf.get_width())))

    @property
    def h(self) -> int:
        return self.surf.get_height()

    def y(self, now: float) -> float:
        if self.y_dur <= 0 or now - self.y_t0 >= self.y_dur:
            return self.y_to
        return self.y_from + (self.y_to - self.y_from) * float(morphplan.spring(now - self.y_t0, self.y_dur))

    def x_alpha(self, now: float) -> tuple[float, float]:
        if self.fold_t0 is not None:
            return 0.0, max(0.0, 1.0 - (now - self.fold_t0) / FOLD_FADE)
        if self.fade_t0 is not None and now - self.fade_t0 < FOLD_FADE * 2:
            return 0.0, min(1.0, (now - self.fade_t0) / FOLD_FADE)
        if self.out_t0 is not None:
            k = _ease_in((now - self.out_t0) / LEAVE_SECONDS)
            return self.out_x0 + self.slide * k, (1.0 - k) * self._drag_alpha(self.out_x0)
        if self.drag is not None:
            return self.drag, self._drag_alpha(self.drag)
        if self.nudge_t0 is not None and now - self.nudge_t0 < NUDGE_SECONDS:
            return NUDGE * self.slide * math.sin(math.pi * (now - self.nudge_t0) / NUDGE_SECONDS) ** 2, 1.0
        if self.back_t0 is not None:
            dt, dur = now - self.back_t0, morphplan.duration_for(abs(self.back_from))
            if dt < dur:
                x = self.back_from * (1.0 - float(morphplan.spring(dt, dur)))
                return x, self._drag_alpha(x)
        if self.in_t0 is not None:
            dt = now - self.in_t0
            dur = morphplan.duration_for(self.slide)
            if dt < dur:
                return self.slide * (1.0 - float(morphplan.spring(dt, dur))), min(1.0, float(morphplan.settle(dt)) * 1.15)
        return 0.0, 1.0

    def busy(self, now: float) -> bool:
        if self.fold_t0 is not None:
            return now - self.fold_t0 < max(FOLD_FADE, self.y_dur)
        if self.out_t0 is not None:
            return now - self.out_t0 < LEAVE_SECONDS
        if self.fade_t0 is not None and now - self.fade_t0 < FOLD_FADE:
            return True
        if self.drag is not None:  # frames follow the pointer at the screen's pace
            return True
        if self.nudge_t0 is not None and now - self.nudge_t0 < NUDGE_SECONDS:
            return True
        if self.back_t0 is not None and now - self.back_t0 < morphplan.duration_for(abs(self.back_from)):
            return True
        if self.in_t0 is not None and now - self.in_t0 < morphplan.duration_for(self.slide):
            return True
        return self.y_dur > 0 and now - self.y_t0 < self.y_dur


@dataclass
class Stack:
    """Where each card is at a moment: cards that rest, slide in, glide to a new place or slide out.
    Pure arithmetic (tested without a window); ``CardWindow`` draws what ``frame`` says."""

    cards: list = field(default_factory=list)  # _Card, top down
    leaving: list = field(default_factory=list)
    swiped: dict = field(default_factory=dict)  # swiped away, but the window may still send it once: key -> what was on top
    placed: dict = field(default_factory=dict)  # a call button's hit name -> (its hit area, there since)
    vacated: dict = field(default_factory=dict)  # a swiped card's key -> (its place, its height): its capsule's, if a call
    away: list = field(default_factory=list)  # what the user has just put away (``put_away``): its gap closes at once
    focus: Optional[str] = None  # the card the keyboard is on (its key)
    focus_on: Optional[str] = None  # ... and the button on it (its hit's name; None: the card itself)

    def put_away(self, name: str, now: float) -> None:
        """The user puts a card away: Delete, its × or a swipe ("close:...", a call's "fold:..."). The others move into its
        place at once, also under the pointer or the keyboard (owner 2026-12-23); what goes by itself leaves its gap."""
        c = next((c for c in self.cards if any(n == name for _r, n in c.hits)), None)
        if c is not None and name.startswith(("close:", "fold:")):
            self.away.append((c.key, c.origin or c.key, name.startswith("fold:"), now))

    def _closing(self, cards: list[tuple], gap: int, now: float) -> list[tuple[float, float, float]]:
        """The gaps that close with these ``cards``: (where a card was, its height, by how much its place shrinks). A stack
        counts as one: with its newest note put away, the next one takes its card and leaves a place further down."""
        new = {card[0]: card[1].get_height() for card in cards}
        was = {c.key: (c.y_to, c.h, c.origin or c.key) for c in self.cards}
        gaps, waiting = [], []
        for entry in self.away:
            key, group, fold, t0 = entry
            if key in self.vacated:  # (a swiped card is out of the stack already)
                was[key] = (*self.vacated[key], group)
            if fold:
                small = new.get(f"fold:{key}")
                found = [(*was[key][:2], was[key][1] - small)] if small is not None and key in was and key not in new else []
            else:
                mine = {k: at for k, at in was.items() if at[2] == group}
                gone = [(y, h, h + gap) for k, (y, h, _g) in mine.items() if k not in new]
                found = gone + [(y, h, h - new[k]) for k, (y, h, _g) in mine.items() if k in new and new[k] < h] if gone else []
            gaps += found
            if not found and now - t0 < AWAY_SECONDS:  # the window hasn't heard yet
                waiting.append(entry)
        self.away = waiting
        return gaps

    def _held_places(self, cards: list[tuple], gap: int, area_h: Optional[int], room: Optional[int],
                     gaps: Any = ()) -> Optional[list]:
        """(card, y) while the pointer or a finger is on the cards: those there keep their places (pushed on only by one
        above that grew, as Show all does), new ones wait past the last; what was past one of ``gaps`` (``_closing``)
        moves up by it. None: a call wouldn't fit that way."""
        up = area_h is not None  # (the stack stands at the bottom: past the last = above it)
        height = area_h if area_h is not None else room

        def closed(at: float) -> float:
            """How far what stands there moves up: the gaps before it."""
            return sum(by for y, h, by in gaps if (area_h - y - h if up else y) < at - 0.5)  # type: ignore[operator]

        def place(key: str, origin: str) -> Optional[float]:
            for k in (key, key[5:] if key.startswith("fold:") else f"fold:{key}", origin):
                c = self.card(k) if k else None
                at = (c.y_to, c.h) if c is not None else self.vacated.get(k)
                if at is not None:  # (a call folded or opened takes its other card's place, an unfolded note its stack's)
                    d = area_h - at[0] - at[1] if up else at[0]  # type: ignore[operator]
                    return d - closed(d)
            return None

        known, late = [], []
        for n, card in enumerate(cards):
            at = place(card[0], card[4] if len(card) > 4 else "")
            (known if at is not None else late).append((at, n, card))
        known.sort(key=lambda e: (e[0], -e[1] if up else e[1]))  # (from the bottom: a stack's header is above its notes)
        out, end = [], 0.0
        for at, _n, card in known + late:
            y = end if at is None else max(at, end)
            h = card[1].get_height()
            if height is not None and y + h > height and cardlook.is_call(card):
                return None
            out.append((card, area_h - y - h if up else y))  # type: ignore[operator]
            end = y + h + gap
        if height is not None:  # (a message with no room below waits: it shows when they're let go)
            out = [(card, y) for card, y in out if 0 <= y and y + card[1].get_height() <= height + 1
                   or any(c.key == card[0] for c in self.cards)]
        return sorted(out, key=lambda e: e[1])

    def set(self, cards: list[tuple], gap: int, slide: float, now: float, animate: bool = True,
            area_h: Optional[int] = None, held: bool = False, room: Optional[int] = None) -> None:
        """``cards``: (key, picture, hits[, what's on top[, the card it unfolds from]]) top down. ``area_h``: the
        stack sits at the bottom of an area this tall (the bottom-right corner, v0.6 R16): the cards above
        glide up as one arrives, down as one goes. ``held``: nothing under the pointer moves (``_held_places``);
        ``room``: the height there is."""
        old = {c.key: c for c in self.cards}
        before, order = dict(old), self.cards
        tops = {card[0]: card[3] if len(card) > 3 else card[0] for card in cards}
        # (the same card still: the window hasn't heard yet. With another note on it, it's an open stack's next one)
        self.swiped = {key: top for key, top in self.swiped.items() if tops.get(key) == top}
        cards = [card for card in cards if card[0] not in self.swiped]
        new: list[_Card] = []
        y = 0.0
        if area_h is not None and cards:
            total = sum(card[1].get_height() for card in cards) + gap * (len(cards) - 1)
            y = float(max(0, area_h - total))
        gaps = self._closing(cards, gap, now) if self.away else ()
        places = self._held_places(cards, gap, area_h, room, gaps) if held and before and cards else None
        if places is None:
            places = []
            for card in cards:
                places.append((card, y))
                y += card[1].get_height() + gap
        gone = []
        for (key, surf, hits, *rest), y in places:
            top = rest[0] if rest else key
            origin = rest[1] if len(rest) > 1 else ""
            c = old.pop(key, None)
            if top in old and top not in tops:  # an open stack's newest note went: the next one's card takes its place
                if c is not None:
                    gone.append(c)
                c = old.pop(top)
                c.key, c.origin = key, origin
            if c is None and animate and origin in before:  # unfolds from behind its stack's card
                self.leaving = [d for d in self.leaving if d.key != key]
                y0 = before[origin].y(now)
                c = _Card(key, surf, hits, y, y0, now, y_dur=morphplan.duration_for(abs(y - y0)), slide=slide,
                          top=top, origin=origin, fade_t0=now)
            elif c is None:  # new (or back while it was leaving): comes in from the edge
                self.leaving = [d for d in self.leaving if d.key != key]
                c = _Card(key, surf, hits, y, y, now, in_t0=now if animate else None, slide=slide, top=top,
                          origin=origin)
            else:
                if top != c.top and animate and c.drag is None and not c.busy(now):  # a new note on the stack
                    c.nudge_t0 = now
                c.surf, c.hits, c.slide, c.top = surf, hits, slide, top
                if abs(c.y_to - y) > 0.5:
                    if animate:
                        c.y_from, c.y_t0 = c.y(now), now
                        c.y_dur = morphplan.duration_for(abs(c.y_from - y))
                    else:
                        c.y_dur = 0.0
                    c.y_to = y
            new.append(c)
        stay = {c.key: c for c in new}
        for c in [*old.values(), *gone]:  # gone: slides out from where it is (folds back if its whole stack folded)
            target = stay.get(c.origin) if c.origin else None
            if animate and target is not None and not any(n.origin == c.origin for n in new):
                c.y_from, c.y_t0, c.y_to = c.y(now), now, target.y_to
                c.y_dur = morphplan.duration_for(abs(c.y_to - c.y_from))
                c.fold_t0, c.drag = now, None
                self.leaving.append(c)
                continue
            if animate:
                c.out_x0 = c.x_alpha(now)[0]
                c.y_to, c.y_dur = c.y(now), 0.0
                c.out_t0, c.slide, c.drag = now, slide, None
                self.leaving.append(c)
        self.cards = new
        self._refocus(order)
        self.vacated = {k: at for k, at in self.vacated.items() if k in self.swiped}
        self.leaving = [c for c in self.leaving if c.busy(now)]
        was = self.placed
        self.placed = {name: was[name] if name in was and was[name][0] == rect else (rect, now)
                       for rect, name in self.hits() if name.startswith(CALL_ACTIONS)}

    def busy(self, now: float) -> bool:
        return any(c.busy(now) for c in self.cards + self.leaving)

    def frame(self, now: float) -> list[tuple[Any, float, float, float]]:
        """(picture, x, y, opacity) to draw in this order (leaving cards under the others)."""
        self.leaving = [c for c in self.leaving if c.busy(now)]
        out = []
        for c in self.leaving + self.cards[::-1]:  # upper cards over lower ones (an unfolding card is behind)
            x, a = c.x_alpha(now)
            if a > 0.004:
                out.append((c.surf, x, c.y(now), a))
        return out

    def swipeable_at(self, x: int, y: int) -> Optional[str]:
        """The key of the card resting under (x, y), if it can be swiped: it has an x, and (x, y) is on its free part
        (a press that starts on a button is never a swipe)."""
        name = hit_at(self.hits(), x, y)
        if name is not None and not name.startswith("open:"):
            return None
        for c in self.cards:
            if c.y_to <= y < c.y_to + c.h and 0 <= x < c.surf.get_width():
                return c.key if self.close_target(c.key) else None
        return None

    def close_target(self, key: str) -> Optional[str]:
        """What a swipe of this card does: its x's action ("close:...", a call's "fold:..."), None without one."""
        c = self.card(key)
        return next((name for _r, name in c.hits if name.startswith(("close:", "fold:"))), None) if c is not None else None

    def card(self, key: str) -> Optional[_Card]:
        return next((c for c in self.cards if c.key == key), None)

    def drag(self, key: str, dx: float) -> None:
        """The pointer holds the card ``dx`` px from where it rests (left of it, it resists)."""
        c = self.card(key)
        if c is not None:
            c.drag = dx if dx >= 0 else -((-dx) ** 0.7)
            c.back_t0 = c.nudge_t0 = None

    def release(self, key: str, now: float, speed: float) -> bool:
        """The swipe let go at ``speed`` px/s (rightwards positive): True if the card goes (it's out of
        the stack then, sliding on from where it is); else it springs back."""
        c = self.card(key)
        if c is None or c.drag is None:
            return False
        x, c.drag = c.drag, None
        if x >= SWIPE_FRACTION * c.surf.get_width() or (speed >= SWIPE_SPEED and x >= SWIPE_MIN_PX):
            order = list(self.cards)
            self.cards.remove(c)
            self._refocus(order)
            self.vacated[key] = (c.y_to, c.h)
            c.out_x0, c.out_t0, c.y_to, c.y_dur = x, now, c.y(now), 0.0
            self.leaving.append(c)
            self.swiped[key] = c.top
            return True
        c.back_from, c.back_t0 = x, now
        return False

    def cancel(self, key: str, now: float) -> None:
        """The swipe was cut off (the pointer taken away): the card springs back."""
        c = self.card(key)
        if c is not None and c.drag is not None:
            c.back_from, c.back_t0, c.drag = c.drag, now, None

    def click_at(self, x: int, y: int, now: float, touch: int = 0) -> Optional[str]:
        """What a click at (x, y) does at ``now``: the hit there (a finger's: ``finger_hit``), but not a call button that
        has only just appeared or moved there (``CALL_GUARD``)."""
        name = finger_hit(self.hits(), x, y, touch) if touch else hit_at(self.hits(), x, y)
        since = self.placed.get(name)
        return None if since is not None and now - since[1] < CALL_GUARD else name

    # -- the keyboard's focus ------------------------------------------------------------------------------------------
    def buttons(self, key: str) -> list[str]:
        """What Tab goes through on a card, in reading order, its × last (Decline before Fold)."""
        c = self.card(key)
        found = [(rect[1], rect[0], name) for rect, name in c.hits
                 if not name.startswith(("open:", "unfold:"))] if c is not None else []
        return [name for _y, _x, name in sorted(found, key=lambda f: (f[2].startswith(("close:", "fold:")), f[0], f[1]))]

    def focus_first(self) -> None:
        """The keyboard comes to the cards: to a ringing call, else the top card. Never to a button by itself."""
        ringing = [c for c in self.cards if any(n.startswith("answer:") for _r, n in c.hits)]
        first = (ringing or self.cards or [None])[0]
        self.focus, self.focus_on = first.key if first is not None else None, None

    def focus_move(self, step: int) -> None:
        """Up or down a card; past the last one it stays."""
        keys = [c.key for c in self.cards]
        if self.focus in keys:
            to = keys[max(0, min(len(keys) - 1, keys.index(self.focus) + step))]
            if to != self.focus:
                self.focus, self.focus_on = to, None

    def focus_tab(self, step: int) -> None:
        """The card's next button, after the last one the card itself again."""
        if self.focus is not None:
            stops = [None, *self.buttons(self.focus)]
            self.focus_on = stops[(stops.index(self.focus_on) + step) % len(stops)]

    def focus_ring(self) -> Optional[str]:
        """What the ring goes around: a button's name, "card:KEY" for a whole card."""
        return self.focus_on or (f"card:{self.focus}" if self.focus is not None else None)

    def focus_enter(self, now: float) -> Optional[str]:
        """What Enter does: the button's action, else what a click on the card does (its capsule opens, a heading folds
        its stack). A call's buttons wait as they do for a click (``CALL_GUARD``)."""
        c = self.card(self.focus) if self.focus is not None else None
        if c is None:
            return None
        name = self.focus_on or next((n for start in ("open:", "unfold:", "collapse:") for _r, n in c.hits
                                      if n.startswith(start)), None)
        since = self.placed.get(name)
        return None if since is not None and now - since[1] < CALL_GUARD else name

    def _refocus(self, before: list) -> None:
        """The cards changed: the focus stays on its card, also when that folds or opens; when it's gone, the card it
        folded into has it, else the one that took its place in the row. A button that's gone gives it to its card."""
        if self.focus is None:
            return
        keys = [c.key for c in self.cards]
        if self.focus not in keys:
            was = next((n for n, c in enumerate(before) if c.key == self.focus), 0)
            origin = before[was].origin if before else ""
            same = next((c.key for c in self.cards if c.top == self.focus), None)  # (the stack's own card shows it now)
            whole = origin in keys and not any(c.origin == origin for c in self.cards)  # (not just this one note of it)
            other = self.focus[5:] if self.focus.startswith("fold:") else f"fold:{self.focus}"
            near = keys[min(was, len(keys) - 1)] if keys else None
            self.focus = same if same is not None else other if other in keys else origin if whole else near
            self.focus_on = None
        if self.focus_on is not None and self.focus_on not in self.buttons(self.focus or ""):
            self.focus_on = None

    def hits(self) -> Hits:
        """Hit rectangles of the cards as they rest (a card that's leaving takes no clicks)."""
        out: Hits = []
        for c in self.cards:
            out += [((hx, hy + round(c.y_to), hw, hh), name) for (hx, hy, hw, hh), name in c.hits]
        return out


def compose(items: list[tuple[Any, float, float, float]], width: int) -> Optional[pygame.Surface]:
    """The frame: premultiplied cards over a clear picture ``width`` wide (what slides past it is cut off)."""
    if not items:
        return None
    height = max(1, max(round(y) + s.get_height() for s, _x, y, _a in items))
    out = pygame.Surface((width, height), pygame.SRCALPHA, 32)
    for surf, x, y, a in items:
        if a < 0.996:
            surf = surf.copy()
            v = max(0, min(255, round(a * 255)))
            surf.fill((v, v, v, v), special_flags=pygame.BLEND_RGBA_MULT)
        out.blit(surf, (round(x), round(y)), special_flags=pygame.BLEND_PREMULTIPLIED)
    return out


def compose_cropped(items: list[tuple[Any, float, float, float]], width: int) -> tuple[Optional[pygame.Surface], int]:
    """``compose`` cut to the cards: (frame, how far down the window's origin it starts). A stack at the
    bottom of a tall area would otherwise be a tall, mostly clear picture every frame."""
    if not items:
        return None, 0
    top = max(0, min(round(y) for _s, _x, y, _a in items))
    return compose([(s, x, y - top, a) for s, x, y, a in items], width), top


def premultiply(surf: pygame.Surface) -> pygame.Surface:
    s = surf if surf.get_bitsize() == 32 and surf.get_flags() & pygame.SRCALPHA else surf.convert_alpha()
    return s.premul_alpha()


class CardWindow:
    def __init__(self, on_event: Callable[[str, Optional[str]], None]) -> None:
        self.on_event = on_event
        self.hwnd: Optional[int] = None
        self.ok = False
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._frame: Optional[tuple[bytes, int, int, int, int]] = None  # bgra, w, h, x, y
        self._hits: list[tuple[tuple[int, int, int, int], str]] = []
        self._stack = Stack()
        self._place: tuple[int, int, int] = (0, 0, 1)  # x, y, width of the window (card + the slide room)
        self._area_h: Optional[int] = None  # the stack sits at the bottom of this tall an area (bottom right)
        self._frame_top = 0  # the shown frame starts this far below the stack's origin (frames are cut to the cards)
        self._cards: Optional[tuple] = None  # the newest show_cards, for this thread to take
        self._last: Optional[tuple] = None  # ... as it was taken (shown again when the pointer leaves the cards)
        self._touch = 0  # px a finger needs (at this screen's scaling)
        self._told: dict[str, Any] = {"press": None, "on": False}  # what ``on_event`` heard last
        self._letting_go = False  # the pointer has just left: ``RELEASE_SECONDS`` until the cards move
        self._pictures: dict[int, tuple[Any, Any]] = {}  # id of a card's picture -> (it, premultiplied)
        self.frames = 0  # drawn animation frames (tests, measuring)
        self._hover: Optional[str] = None
        self._at: tuple[int, int] = (-1, -1)  # where the pointer was last, in the stack's pixels
        self._tracking = False
        self._press: Optional[dict] = None  # a press: where, when, on what, whether it became a swipe
        self._keys = False  # the keyboard is on the cards (this window has the focus)
        self._back: Optional[int] = None  # the window that had it before: Esc gives it back
        self._opening = -1e9  # when Enter last opened something: PhonyScreen's window comes forward then, not that one
        self._thread = threading.Thread(target=self._run, daemon=True, name="cards")

    def start(self, timeout: float = 3.0) -> bool:
        self._thread.start()
        self._ready.wait(timeout)
        return self.ok

    def stop(self) -> None:
        if self.hwnd:
            u = ctypes.WinDLL("user32")
            u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        self._thread.join(timeout=2.0)

    def show_cards(self, cards: list[tuple], x: int, y: int, slide_room: int,
                   gap: int, animate: bool = True, area_h: Optional[int] = None, ui: float = 1.0,
                   room: Optional[int] = None) -> None:
        """The cards top down (key, picture, hits in the card's pixels[, what's on top]) with the top-left corner of the
        top one at (x, y) on screen; ``slide_room`` px right of the cards stay in the window for sliding
        (up to the work area's edge). ``area_h``: instead, the stack's bottom is ``area_h`` below y (the
        bottom-right corner). ``room``: the height there is. An empty list slides the last ones out, then hides the
        window."""
        was, self._pictures = self._pictures, {}
        for _key, s, *_rest in cards:  # (a picture that is shown again isn't prepared again: a call's timer is one card)
            got = was.get(id(s))
            self._pictures[id(s)] = got if got is not None and got[0] is s else (s, premultiply(s))
        prepared = [(key, self._pictures[id(s)][1], hits, *rest) for key, s, hits, *rest in cards]
        width = (prepared[0][1].get_width() if prepared else 0) + slide_room
        with self._lock:
            self._cards = (prepared, x, y, width, slide_room, gap, animate, area_h, ui, room)
        self._post(WM_APP_SHOW)

    def _take_cards(self, now: float) -> None:
        with self._lock:
            pending, self._cards = self._cards, None
        if pending is not None:
            self._last = pending
        self._arrange(now)

    def focus(self) -> None:
        """Win + Shift + K: the keyboard goes to the cards, if any are up (any thread)."""
        self._post(WM_APP_FOCUS)

    @property
    def _held(self) -> bool:
        """The pointer, a finger or the keyboard is on the cards (or has only just left them)."""
        return self._tracking or self._press is not None or self._letting_go or self._keys

    def _arrange(self, now: float) -> None:
        if self._last is None:
            return
        cards, x, y, width, _slide_room, gap, animate, area_h, ui, room = self._last
        self._touch = round(cardlook.TOUCH * ui)
        if cards:
            if self._stack.cards and ((x, y, width) != self._place or area_h != self._area_h):
                # another monitor, scaling or corner: the cards just show there (the keyboard stays on its card)
                self._stack = Stack(focus=self._stack.focus, focus_on=self._stack.focus_on)
            self._place, self._area_h = (x, y, width), area_h
        self._stack.set(cards, gap, TRAVEL * ui, now, animate, area_h=self._area_h, held=self._held, room=room)
        with self._lock:
            self._hits = self._stack.hits()

    def _render(self, now: float) -> None:
        """The stack at ``now`` as the frame to show (None: nothing left)."""
        x, y, width = self._place
        surf, top = compose_cropped(self._stack.frame(now), width)
        frame = None
        if surf is not None:
            frame = (pygame.image.tobytes(surf, "BGRA"), surf.get_width(), surf.get_height(), x, y + top)
        with self._lock:
            self._frame = frame
            self._frame_top = top  # the window starts this far below the stack's origin: clicks are moved back

    def hide(self) -> None:
        with self._lock:
            self._frame = None
            self._hits = []
            self._cards = self._last = None
            self._stack = Stack()
        self._post(WM_APP_HIDE)

    def _post(self, msg: int) -> None:
        if self.hwnd:
            u = ctypes.WinDLL("user32")
            u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            u.PostMessageW(self.hwnd, msg, 0, 0)

    # -- the thread ----------------------------------------------------------------------------------
    def _run(self) -> None:
        try:
            u, g, k = _dlls()
        except Exception as e:  # noqa: BLE001 - not Windows
            logger.info("cards off: %s", e)
            self._ready.set()
            return
        arrow, hand = u.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW)), u.LoadCursorW(None, ctypes.c_void_p(IDC_HAND))
        screen_dc = u.GetDC(None)
        mem_dc = g.CreateCompatibleDC(screen_dc)
        shown = False

        def paint(hwnd: int) -> None:
            nonlocal shown
            with self._lock:
                frame = self._frame
            if frame is None:
                u.ShowWindow(hwnd, SW_HIDE)
                shown = False
                return
            data, w, h, x, y = frame
            bmi = BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.biWidth, bmi.biHeight, bmi.biPlanes, bmi.biBitCount = w, -h, 1, 32
            bits = ctypes.c_void_p()
            bmp = g.CreateDIBSection(mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
            if not bmp:
                return
            ctypes.memmove(bits, data, w * h * 4)
            old = g.SelectObject(mem_dc, bmp)
            blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, per-pixel alpha
            u.UpdateLayeredWindow(hwnd, screen_dc, ctypes.byref(wt.POINT(x, y)), ctypes.byref(wt.SIZE(w, h)),
                                  mem_dc, ctypes.byref(wt.POINT(0, 0)), 0, ctypes.byref(blend), 2)  # ULW_ALPHA
            g.SelectObject(mem_dc, old)
            g.DeleteObject(bmp)
            if not shown:
                u.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                u.SetWindowPos(hwnd, wt.HWND(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)  # topmost, no size/move/activate
                shown = True

        def point(lparam: int) -> tuple[int, int]:  # in the stack's own pixels (the window may start lower)
            return (ctypes.c_short(lparam & 0xFFFF).value,
                    ctypes.c_short((lparam >> 16) & 0xFFFF).value + self._frame_top)

        def target(lparam: int) -> Optional[str]:
            x, y = point(lparam)
            with self._lock:
                return hit_at(self._hits, x, y)

        def press(t: Optional[str]) -> None:
            if t != self._told["press"]:
                self._told["press"] = t
                self.on_event("press", t)

        def finger() -> bool:
            return u.GetMessageExtraInfo() & TOUCH_MASK == TOUCH_SIGN

        def left(hwnd: int) -> None:
            """The pointer, finger or keyboard is off the cards: they go to their places in a moment."""
            if self._keys:  # (the keyboard is still on them)
                self.on_event("hover", None)
                return
            self._letting_go = True
            u.SetTimer(hwnd, 1, round(RELEASE_SECONDS * 1000), None)
            self._told["on"] = False
            self.on_event("leave", None)

        def ring() -> None:
            """Where the keyboard is, if that changed: the viewer draws the ring there."""
            at = self._stack.focus_ring() if self._keys else None
            if at != self._told.get("focus"):
                self._told["focus"] = at
                self.on_event("focus", at)

        def take_keys(hwnd: int) -> None:
            """The keyboard comes here (allowed: our hotkey was the last key pressed)."""
            if self._keys or not self._stack.cards:
                logger.info("cards: %s", "they have the keyboard already" if self._keys else "no card is there for the keyboard")
                return
            back = u.GetForegroundWindow()
            u.SetForegroundWindow(hwnd)
            if u.GetForegroundWindow() != hwnd:
                logger.info("cards: Windows didn't give them the keyboard")
                return
            u.SetFocus(hwnd)
            logger.info("cards: the keyboard is here")
            self._back, self._keys, self._opening = back, True, -1e9
            self._stack.focus_first()
            if not self._told["on"]:
                self._told["on"] = True
                self.on_event("over", None)
            ring()

        def keys_gone(hwnd: int) -> None:
            self._keys, self._back = False, None
            self._stack.focus = self._stack.focus_on = None
            ring()
            if not self._tracking and self._press is None:  # (else the pointer still holds them)
                left(hwnd)

        def give_back(hwnd: int) -> None:
            """The keyboard goes back to the window it came from (WM_KILLFOCUS does the rest)."""
            back = self._back
            if back and u.IsWindow(back) and u.IsWindowVisible(back):
                u.SetForegroundWindow(back)
            if self._keys and u.GetForegroundWindow() == hwnd:  # (it's gone, or refused)
                u.SetForegroundWindow(u.GetShellWindow())
            if self._keys:
                keys_gone(hwnd)

        def key(hwnd: int, vk: int, repeat: bool) -> bool:
            """A key pressed while the cards have the focus. True: used."""
            st = self._stack
            if vk == VK_ESCAPE:
                give_back(hwnd)
            elif vk in (VK_UP, VK_DOWN):
                st.focus_move(1 if vk == VK_DOWN else -1)
            elif vk == VK_TAB:
                st.focus_tab(-1 if u.GetKeyState(VK_SHIFT) < 0 else 1)
            elif vk in (VK_RETURN, VK_DELETE):
                if repeat:  # (held down: one card, not all of them)
                    return True
                t = st.close_target(st.focus or "") if vk == VK_DELETE else st.focus_enter(time.perf_counter())
                if t is not None:
                    st.put_away(t, time.perf_counter())
                    self._opening = time.perf_counter() if t.startswith("open:") else -1e9
                    self.on_event("click", t)
            else:
                return False
            ring()
            return True

        def hover(t: Optional[str]) -> None:
            if t != self._hover:
                self._hover = t
                self.on_event("hover", t)

        def proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            try:
                if msg == WM_MOUSEACTIVATE:
                    return MA_NOACTIVATE  # a click never takes the focus from what the user is doing
                if msg == WM_LBUTTONDOWN:
                    x, y = point(lparam)
                    touch = self._touch if finger() else 0
                    t = self._stack.click_at(x, y, time.perf_counter(), touch)
                    on_button = t is not None and not t.startswith("open:")
                    self._press = {"key": None if on_button else self._stack.swipeable_at(x, y), "x": x, "y": y,
                                   "swiping": False, "target": t, "touch": touch,
                                   "samples": [(time.perf_counter(), x)]}
                    u.SetCapture(hwnd)  # the swipe goes on outside the window
                    press(t)
                    if not self._told["on"]:
                        self._told["on"] = True
                        self.on_event("over", None)
                    return 0
                if msg == WM_MOUSEMOVE and self._press is not None:
                    x, y = point(lparam)
                    pr = self._press
                    now = time.perf_counter()
                    pr["samples"] = [(t, sx) for t, sx in pr["samples"] if now - t <= SPEED_WINDOW] + [(now, x)]
                    dx, dy = x - pr["x"], y - pr["y"]
                    if not pr["swiping"] and pr["key"] and abs(dx) >= DRAG_START and abs(dx) > abs(dy):
                        pr["swiping"] = True
                        press(None)
                    if pr["swiping"]:
                        self._stack.drag(pr["key"], dx)
                        return 0
                if msg == WM_MOUSEMOVE and finger():
                    return 0  # (a finger has no hover, and Windows wouldn't say when it's gone)
                if msg == WM_MOUSEMOVE:
                    if self._letting_go:
                        self._letting_go = False
                        u.KillTimer(hwnd, 1)
                    if not self._tracking:
                        tme = TRACKMOUSEEVENT(ctypes.sizeof(TRACKMOUSEEVENT), TME_LEAVE, hwnd, 0)
                        u.TrackMouseEvent(ctypes.byref(tme))
                        self._tracking = True
                    t, self._at = target(lparam), point(lparam)
                    if self._press is not None:
                        if t != self._press["target"]:
                            t = None  # letting go here does nothing: don't light it up
                        press(t)
                    if not self._told["on"]:
                        self._told["on"] = True
                        self.on_event("over", None)
                    hover(t)
                    return 0
                if msg == WM_APP_FOCUS:
                    take_keys(hwnd)
                    return 0
                if msg == WM_KEYDOWN and self._keys and key(hwnd, wparam, bool(lparam & KEY_REPEAT)):
                    return 0
                if msg == WM_KILLFOCUS and self._keys:  # another window was chosen, or came forward
                    keys_gone(hwnd)
                    return 0
                if msg == WM_MOUSELEAVE:
                    self._tracking = False
                    self._hover = None
                    left(hwnd)
                    return 0
                if msg == WM_TIMER:
                    u.KillTimer(hwnd, 1)
                    self._letting_go = False
                    now = time.perf_counter()
                    self._arrange(now)
                    self._render(now)
                    paint(hwnd)
                    return 0
                if msg == WM_SETCURSOR:
                    u.SetCursor(hand if self._hover and ":" in self._hover else arrow)
                    return 1
                if msg == WM_LBUTTONUP:
                    pr, self._press = self._press, None
                    u.ReleaseCapture()
                    press(None)
                    if pr is not None and pr["touch"]:
                        left(hwnd)
                    if pr is not None and pr["swiping"]:
                        x, _y = point(lparam)
                        t0, x0 = pr["samples"][0]
                        dt = time.perf_counter() - t0
                        speed = (x - x0) / dt if dt > 0.005 else 0.0
                        self._stack.drag(pr["key"], x - pr["x"])
                        close, others = self._stack.close_target(pr["key"]), list(self._stack.away)
                        self._stack.put_away(close or "", time.perf_counter())
                        if self._stack.release(pr["key"], time.perf_counter(), speed) and close:
                            self.on_event("click", close)  # as its x
                        else:
                            self._stack.away = others  # (it springs back)
                        with self._lock:
                            self._hits = self._stack.hits()
                        return 0
                    t = self._stack.click_at(*point(lparam), time.perf_counter(), pr["touch"] if pr is not None else 0)
                    if pr is not None and t is not None and t == pr["target"]:
                        self._stack.put_away(t, time.perf_counter())
                        self.on_event("click", t)
                    elif self._tracking:  # nothing: what's under the pointer lights up again
                        hover(target(lparam))
                    return 0
                if msg == WM_CAPTURECHANGED and self._press is not None:  # taken away mid-swipe: back it goes
                    pr, self._press = self._press, None
                    press(None)
                    if pr["touch"]:
                        left(hwnd)
                    if pr["swiping"]:
                        self._stack.cancel(pr["key"], time.perf_counter())
                    return 0
                if msg == WM_APP_SHOW:
                    now = time.perf_counter()
                    self._take_cards(now)
                    if self._keys:
                        if not self._stack.cards:  # the last one went: back to where the keyboard was
                            if now - self._opening < OPENING_SECONDS:
                                keys_gone(hwnd)  # (PhonyScreen's window is on its way to the front)
                            else:
                                give_back(hwnd)
                        elif self._stack.focus is None:
                            self._stack.focus_first()
                        ring()
                    if self._tracking and self._press is None:  # another card may have moved under the pointer
                        hover(hit_at(self._hits, *self._at))
                    self._render(now)
                    paint(hwnd)
                    return 0
                if msg == WM_APP_HIDE:
                    if self._keys:
                        give_back(hwnd)
                    paint(hwnd)
                    return 0
                if msg == WM_CLOSE:
                    u.DestroyWindow(hwnd)
                    u.PostQuitMessage(0)
                    return 0
            except Exception:  # noqa: BLE001
                logger.exception("cards: window message failed")
            return u.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._proc = WNDPROC(proc)  # kept referenced
        hinst = k.GetModuleHandleW(None)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = "PhonyScreenCards"
        u.RegisterClassW(ctypes.byref(wc))
        ex = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE
        self.hwnd = u.CreateWindowExW(ex, "PhonyScreenCards", "PhonyScreen notifications", WS_POPUP,
                                      0, 0, 1, 1, None, None, hinst, None)
        self.ok = bool(self.hwnd)
        self._ready.set()
        if not self.ok:
            logger.warning("cards: couldn't create the window (%d)", ctypes.get_last_error())
            return
        try:
            dwm = ctypes.WinDLL("dwmapi")
            dwm.DwmFlush.restype = ctypes.c_long
        except OSError:
            dwm = None
        msg = wt.MSG()
        running = True
        animating = False
        while running:
            if not self._stack.busy(time.perf_counter()):
                if animating:  # the last frame: where everything rests (or nothing, and the window hides)
                    animating = False
                    self._render(time.perf_counter())
                    if self.hwnd:
                        paint(self.hwnd)
                    continue
                if u.GetMessageW(ctypes.byref(msg), None, 0, 0) <= 0:
                    break
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
                continue
            while u.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):  # an animation: a frame a refresh
                if msg.message == WM_QUIT:
                    running = False
                    break
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
            if not running or not self.hwnd:
                break
            animating = True
            try:
                self._render(time.perf_counter())
                paint(self.hwnd)
                self.frames += 1
            except Exception:  # noqa: BLE001
                logger.exception("cards: animation frame failed")
                self._stack = Stack()
            if dwm is None or dwm.DwmFlush() != 0:
                time.sleep(1 / 60)
        g.DeleteDC(mem_dc)
        u.ReleaseDC(None, screen_dc)
        u.UnregisterClassW(wc.lpszClassName, hinst)  # it holds this window's proc: a later one needs its own
        self.hwnd = None
