"""The dot the bar fades to (roadmap 10g, owner 2026-12-22): the sure way back to a faded bar.

A small window of its own, owned by PhonyScreen's (like the shadow, shadow.py: right above it, moving with it, gone with
it in the tray and the taskbar), so its edge is smooth and the bar's place around it stays the desktop's: a click there
goes to what is behind. It takes clicks and taps ``chrome.DOT_HIT`` wide and as high as the bar; that part is practically
invisible (opacity 1 of 255: Windows still sends it the mouse). It never takes the focus. A click or tap only brings the
bar back (the viewer's ``pill_mouse``, which also decides between the dot and the button under it while the bar fades).
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Optional

import pygame

from phonyscreen import chrome, style
from phonyscreen.pillcatch import _CATCHERS, Catcher
from phonyscreen.shadow import ShadowWindow

logger = logging.getLogger(__name__)
FADE_IN, FADE_OUT = 0.25, 0.12
RING = (150, 150, 158)


def picture(w: int, h: int, ui: float) -> pygame.Surface:
    """The dot in the middle of what it hits (straight alpha)."""
    s = pygame.Surface((w, h), pygame.SRCALPHA)
    s.fill((0, 0, 0, 1))
    d, ring = chrome.px(chrome.DOT_D, ui), 1.5 * ui
    for grow, a in ((5, 18), (3, 30)):  # a hint of a shadow: it stays in sight on a light desktop
        style.blit_center(s, style.circle(round(d + 2 * ring + grow * ui), (0, 0, 0, a)), (w / 2, h / 2 + ui))
    style.blit_center(s, style.circle(round(d + 2 * ring), RING), (w / 2, h / 2))
    style.blit_center(s, style.circle(d, chrome.dark("PILL")), (w / 2, h / 2))
    return s


class DotWindow(ShadowWindow):
    """A layered window that takes the mouse: ``on_mouse(kind, x, y)`` as pillcatch.Catcher's."""

    def __init__(self, owner: int, on_mouse: Callable[[str, int, int], None]) -> None:
        self.mouse = Catcher(owner, on_mouse)
        super().__init__(owner)
        self.wanted = False  # (until the bar fades)

    def _make(self, owner: int) -> Optional[int]:
        return self.mouse.window()

    def close(self) -> None:
        hwnd = self.hwnd
        super().close()  # (destroys the window)
        _CATCHERS.pop(hwnd, None)


class Dot:
    """The viewer's handle; does nothing where there is no window (tests, other systems)."""

    def __init__(self, owner: Optional[int], on_mouse: Callable[[str, int, int], None]) -> None:
        self.win: Optional[DotWindow] = None
        self.on = False
        self._key: Any = None
        self.pic: Optional[pygame.Surface] = None
        self.rect = pygame.Rect(0, 0, 0, 0)  # in the window
        if owner:
            try:
                self.win = DotWindow(owner, on_mouse)
            except Exception as e:
                logger.info("no dot for the faded bar: %s", e)

    @property
    def hwnd(self) -> Optional[int]:
        return self.win.hwnd if self.win is not None else None

    def update(self, lay: chrome.Layout) -> None:
        """Its place and size in this layout."""
        rect = chrome.dot_rect(lay)
        key = (tuple(rect), lay.ui)
        if key == self._key:
            return
        self._key, self.rect, self.pic = key, rect, picture(rect.w, rect.h, lay.ui)
        if self.win is not None:
            self.win.set_picture(self.pic.premul_alpha(), (rect.x, rect.y))

    def show(self, on: bool, animate: bool = True) -> None:
        if on == self.on:
            return
        self.on = on
        if self.win is not None:
            (self.win.show if on else self.win.hide)(fade=(FADE_IN if on else FADE_OUT) if animate else 0.0)

    def close(self) -> None:
        if self.win is not None:
            self.win.close()
            self.win = None
