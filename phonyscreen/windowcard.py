"""What the cards over the phone's picture share (roadmap 10c, round 2): a button that acts when it's let go, for the mouse
and for a finger, and a short fade with a small slide as a card comes in and goes."""

from __future__ import annotations

from typing import Any, Callable, Mapping, Optional

import pygame

from phonyscreen import uianim

TOUCH = 44  # px at 100 % a finger needs to hit
SLIDE = 8  # px it comes in and goes over, fading
FADE = 0.16  # s


def hit(hits: Mapping[str, pygame.Rect], pos: tuple[int, int], touch: int = 0) -> Optional[str]:
    """The button at ``pos``; for a finger (``touch`` px it needs) the nearest one within that."""
    for k, r in hits.items():
        if r.collidepoint(pos):
            return k
    near = [(abs(pos[0] - r.centerx) - r.w / 2 + abs(pos[1] - r.centery) - r.h / 2, k) for k, r in hits.items()
            if touch and r.inflate(max(0, touch - r.w), max(0, touch - r.h)).collidepoint(pos)]
    return min(near)[1] if near else None


def draw_at(screen: pygame.Surface, surf: pygame.Surface, at: tuple[int, int], level: float, ui: float) -> None:
    """A card on its way in or out: ``level`` 0..1."""
    if level < 1:
        surf = surf.copy()
        surf.fill((255, 255, 255, round(255 * max(0.0, level))), special_flags=pygame.BLEND_RGBA_MULT)
    screen.blit(surf, (at[0], at[1] + round(SLIDE * ui * (1 - level))))


class Held:
    """A card's button held down: by which finger (None: the mouse), and what it was about when pressed."""

    def __init__(self) -> None:
        self.key: Optional[str] = None
        self.finger: Any = None
        self.at = (-1, -1)
        self.about: Any = None

    def press(self, key: Optional[str], at: tuple[int, int], finger: Any = None, about: Any = None) -> None:
        self.key, self.at, self.finger, self.about = key, at, finger, about

    def _under(self, hits: Mapping[str, pygame.Rect], pos: tuple[int, int], ui: float) -> Optional[str]:
        return hit(hits, pos, round(TOUCH * ui) if self.finger is not None else 0)

    def shown(self, hits: Mapping[str, pygame.Rect], mouse: tuple[int, int], ui: float) -> Optional[str]:
        """The button to draw as held down: not once the pointer or the finger has left it."""
        at = self.at if self.finger is not None else mouse
        return self.key if self.key is not None and self._under(hits, at, ui) == self.key else None

    def release(self, hits: Mapping[str, pygame.Rect], pos: tuple[int, int], ui: float, about: Any = None) -> Optional[str]:
        """Let go: the button, if it's still the same one about the same thing; else nothing happens."""
        key = self.key if self.key is not None and self.about == about and self._under(hits, pos, ui) == self.key else None
        self.key = self.finger = self.about = None
        return key


class Motion:
    """One card coming in and going. Animation effects off: at once."""

    def __init__(self, enabled: Callable[[], bool] = lambda: True) -> None:
        self.fade = uianim.Fade(enabled=enabled)
        self.last: Optional[tuple[pygame.Surface, tuple[int, int]]] = None

    def draw(self, screen: pygame.Surface, surf: pygame.Surface, at: tuple[int, int], now: float, ui: float) -> None:
        self.fade.to(1.0, now, FADE)
        self.last = surf, at
        draw_at(screen, surf, at, self.fade.value(now), ui)

    def leave(self, screen: pygame.Surface, now: float, ui: float) -> None:
        """Not there any more: its last picture fades out over what's there now."""
        self.fade.to(0.0, now, FADE)
        level = self.fade.value(now)
        if self.last is None or level <= 0:
            self.last = None
            return
        draw_at(screen, *self.last, level, ui)

    def moving(self, now: float) -> bool:
        return self.fade.moving(now)
