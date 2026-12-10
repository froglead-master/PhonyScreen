"""Minimize animation: the scale and genie geometry, the taskbar side and icon search."""

import os

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import numpy as np  # noqa: E402
import pygame  # noqa: E402

from phonyscreen import minimize as mz  # noqa: E402
from phonyscreen import taskbar  # noqa: E402

WIN = (1020, 140, 1374, 939)  # phone window
ICONS = {  # a 36 px taskbar icon on each side of a 2304 x 1536 screen
    "bottom": (1468, 1482, 1504, 1518), "top": (1468, 18, 1504, 54),
    "left": (18, 1100, 54, 1136), "right": (2250, 1100, 2286, 1136),
}


def test_scale_starts_at_the_window_and_ends_in_the_icon():
    icon = ICONS["bottom"]
    assert mz.scale_rect(WIN, icon, 0.0) == WIN
    end = mz.scale_rect(WIN, icon, 1.0)
    cx, cy = (end[0] + end[2]) / 2, (end[1] + end[3]) / 2
    assert abs(cx - 1486) <= 1 and abs(cy - 1500) <= 1
    assert max(end[2] - end[0], end[3] - end[1]) <= 36 * 1.4 + 1  # icon-sized
    w0 = WIN[2] - WIN[0]
    sizes = [mz.scale_rect(WIN, icon, p / 10) for p in range(11)]
    widths = [r[2] - r[0] for r in sizes]
    assert widths == sorted(widths, reverse=True) and widths[0] == w0  # shrinks steadily
    aspect = [(r[3] - r[1]) / (r[2] - r[0]) for r in sizes[:8]]
    assert max(aspect) - min(aspect) < 0.03  # keeps the phone's shape


def test_fade_is_slight_and_late():
    assert mz.fade_at(0.0) == 1.0 and mz.fade_at(0.5) == 1.0
    assert 0.15 <= mz.fade_at(1.0) <= 0.25
    vals = [mz.fade_at(p / 20) for p in range(21)]
    assert vals == sorted(vals, reverse=True)


@pytest.mark.parametrize("side", ["bottom", "top", "left", "right"])
def test_canonical_turns_round_trip(side):
    r = (10, 20, 110, 320)
    assert mz._rect_from_canonical(mz._rect_to_canonical(r, side), side) == r
    pygame.init()
    s = pygame.Surface((30, 50), pygame.SRCALPHA)
    s.fill((0, 0, 0, 0))
    s.fill((255, 0, 0, 255), (0, 0, 5, 5))  # a mark in the top-left corner
    back = mz.surface_from_canonical(mz.surface_to_canonical(s, side), side)
    assert back.get_size() == (30, 50) and tuple(back.get_at((2, 2))) == (255, 0, 0, 255)


@pytest.mark.parametrize("side", ["bottom", "top", "left", "right"])
def test_genie_flows_into_the_icon_on_any_side(side):
    pygame.init()
    icon = ICONS[side]
    w, h = WIN[2] - WIN[0], WIN[3] - WIN[1]
    src = pygame.Surface((w, h), pygame.SRCALPHA)
    src.fill((40, 60, 90, 255))
    canon = mz.surface_to_canonical(src, side)
    img0, r0 = mz.genie_frame(canon, WIN, icon, side, 0.0)
    assert r0[0] <= WIN[0] + 1 and r0[2] >= WIN[2] - 1 and abs(r0[1] - WIN[1]) <= 1 and abs(r0[3] - WIN[3]) <= 1
    img1, r1 = mz.genie_frame(canon, WIN, icon, side, 1.0)
    icx, icy = (icon[0] + icon[2]) / 2, (icon[1] + icon[3]) / 2
    assert img1.get_width() * img1.get_height() < 40 * 40  # all gone into the icon
    assert abs((r1[0] + r1[2]) / 2 - icx) < 30 and abs((r1[1] + r1[3]) / 2 - icy) < 30
    img, r = mz.genie_frame(canon, WIN, icon, side, 0.6)
    union = (min(WIN[0], icon[0]) - 2, min(WIN[1], icon[1]) - 2, max(WIN[2], icon[2]) + 2, max(WIN[3], icon[3]) + 2)
    assert union[0] <= r[0] and union[1] <= r[1] and r[2] <= union[2] and r[3] <= union[3]
    assert (img.get_width(), img.get_height()) == (r[2] - r[0], r[3] - r[1])


def test_genie_narrows_towards_the_icon():
    pygame.init()
    w, h = WIN[2] - WIN[0], WIN[3] - WIN[1]
    src = pygame.Surface((w, h), pygame.SRCALPHA)
    src.fill((40, 60, 90, 255))
    img, r = mz.genie_frame(src, WIN, ICONS["bottom"], "bottom", 0.5)
    arr = pygame.surfarray.array_alpha(img).T  # rows, cols
    rows = [np.nonzero(arr[y])[0] for y in (5, arr.shape[0] - 5)]
    top_w, bottom_w = (rows[0][-1] - rows[0][0]), (rows[1][-1] - rows[1][0])
    assert bottom_w < top_w * 0.6  # the end near the taskbar is the narrow one


def test_taskbar_side_and_guess():
    mon = (0, 0, 2304, 1536)
    assert taskbar.side_of((0, 1464, 2304, 1536), mon) == "bottom"
    assert taskbar.side_of((0, 0, 2304, 72), mon) == "top"
    assert taskbar.side_of((0, 0, 72, 1536), mon) == "left"
    assert taskbar.side_of((2232, 0, 2304, 1536), mon) == "right"
    bar = (0, 1464, 2304, 1536)
    g = taskbar.guess(bar, "bottom", WIN, centered=True, icon=36)
    assert abs((g[0] + g[2]) / 2 - 1152) <= 1 and bar[1] <= g[1] and g[3] <= bar[3]  # Windows 11: the middle
    g = taskbar.guess(bar, "bottom", WIN, centered=False, icon=36)
    assert abs((g[0] + g[2]) / 2 - (WIN[0] + WIN[2]) / 2) <= 1  # else below the window
    g = taskbar.guess((0, 0, 72, 1536), "left", WIN, centered=True, icon=36)
    assert g[0] >= 0 and g[2] <= 72 and abs((g[1] + g[3]) / 2 - (WIN[1] + WIN[3]) / 2) <= 1


def test_icon_found_on_a_taskbar_strip():
    tpl = taskbar.icon_templates([36])
    strip = np.full((72, 900, 3), 32, np.uint8)  # a dark taskbar
    icon = tpl[0]
    x, y = 610, 18
    alpha = icon[..., 3:4].astype(np.float32) / 255
    region = strip[y:y + 36, x:x + 36].astype(np.float32)
    strip[y:y + 36, x:x + 36] = (icon[..., :3] * alpha + region * (1 - alpha)).astype(np.uint8)
    strip[20:56, 200:236] = (255, 120, 40)  # another app's icon
    best = taskbar.match(strip, tpl)
    assert best is not None and abs(best[0] - x) <= 1 and abs(best[1] - y) <= 1 and best[3] < taskbar.MATCH_RMS


def test_effects_and_defaults():
    assert mz.Minimizer("bogus").effect == "scale"
    assert set(mz.EFFECTS) == {"scale", "genie"}  # Windows' own and Off went (owner, 2026-12-10)
    from phonyscreen import viewer
    for old in ("windows", "off"):
        assert viewer.load_settings({"minimize_effect": old})["minimize_effect"] == "scale"
    assert viewer.load_settings({"minimize_effect": "genie"})["minimize_effect"] == "genie"
    assert [k for k, *_ in viewer.setpanel.page_rows("Window", {})[0].options] == ["scale", "genie"]
    assert 0.2 <= mz.DURATION <= 0.3  # ~250 ms


def _put_icon(strip, size, x, y):
    icon = taskbar.icon_templates([size])[0]
    alpha = icon[..., 3:4].astype(np.float32) / 255
    region = strip[y:y + size, x:x + size].astype(np.float32)
    strip[y:y + size, x:x + size] = (icon[..., :3] * alpha + region * (1 - alpha)).astype(np.uint8)


def test_the_tray_icon_is_not_the_taskbar_button():
    """Owner 2026-12-10: the animation flew into PhonyScreen's own tray icon next to the clock (same
    picture, 24 px at 150 %, and it matched a little better than the 36 px taskbar button)."""
    strip = np.full((72, 2304, 3), 32, np.uint8)
    _put_icon(strip, 36, 1435, 18)  # the taskbar button
    _put_icon(strip, 24, 1848, 24)  # the tray icon, in the notification area 1692..2304
    sizes = [24, 36, 48]
    best = taskbar.find_icon(strip, sizes, hide=[(1692, 0, 2304, 72)])
    assert best is not None and abs(best[0] - 1435) <= 1 and best[2] == 36
    best = taskbar.find_icon(strip, sizes)  # without knowing the notification area: the bigger one wins
    assert best is not None and abs(best[0] - 1435) <= 1 and best[2] == 36
    only_tray = np.full((72, 2304, 3), 32, np.uint8)
    _put_icon(only_tray, 24, 1848, 24)
    best = taskbar.find_icon(only_tray, sizes, hide=[(1692, 0, 2304, 72)])
    assert best is None or best[3] > taskbar.MATCH_RMS  # not found: the caller guesses instead
