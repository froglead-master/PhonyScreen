"""Window animations: Windows' own on minimize; Scale / Genie into the tray icon (geometry, target, setting)."""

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


def test_taskbar_side():
    mon = (0, 0, 2304, 1536)
    assert taskbar.side_of((0, 1464, 2304, 1536), mon) == "bottom"
    assert taskbar.side_of((0, 0, 2304, 72), mon) == "top"
    assert taskbar.side_of((0, 0, 72, 1536), mon) == "left"
    assert taskbar.side_of((2232, 0, 2304, 1536), mon) == "right"


BAR, NOTIFY, MON = (0, 1464, 2304, 1536), (1692, 1464, 2304, 1536), (0, 0, 2304, 1536)  # the owner's taskbar


def test_tray_target_is_the_icon_windows_names():
    button = (1788, 1464, 1836, 1536)  # what Windows gave on the owner's PC: the whole 48 x 72 button
    t = taskbar.tray_target(button, [BAR], [NOTIFY], lambda r: MON)
    assert t == taskbar.Target((1800, 1488, 1824, 1512), "bottom", True)  # the 24 px icon in its middle
    assert taskbar.icon_square((0, 0, 24, 24)) == (0, 0, 24, 24)  # already icon-sized
    side = taskbar.tray_target((2250, 1300, 2286, 1336), [(2232, 0, 2304, 1536)], [], lambda r: MON)
    assert side is not None and side.side == "right"


def test_hidden_icon_flies_to_the_arrow():
    """No rect (the icon is behind the ^ arrow): the start of the notification area."""
    t = taskbar.tray_target(None, [BAR], [NOTIFY], lambda r: MON, lambda r: 1.5)
    assert t is not None and not t.found and t.side == "bottom"
    assert t.rect[0] == NOTIFY[0] and t.rect[2] - t.rect[0] == 36 and BAR[1] <= t.rect[1] < t.rect[3] <= BAR[3]
    assert taskbar.tray_target(None, [], [], lambda r: MON) is None
    assert taskbar.arrow_rect((0, 900, 72, 1536), "left", 24) == (24, 900, 48, 924)


def test_effects_and_defaults():
    from phonyscreen import viewer

    assert mz.Minimizer("bogus").effect == "off"
    assert mz.EFFECTS == ("off", "scale", "genie")
    assert viewer.DEFAULT_SETTINGS["tray_effect"] == "off" and "minimize_effect" not in viewer.DEFAULT_SETTINGS
    assert "minimize_effect" not in viewer.load_settings({"minimize_effect": "genie"})  # the old setting: gone
    assert viewer.load_settings({"tray_effect": "windows"})["tray_effect"] == "off"
    row = next(r for r in viewer.setpanel.page_rows("Window", {}) if r.key == "tray_effect")
    assert [k for k, *_ in row.options] == ["off", "scale", "genie"] and all(e for *_, e in row.options)
    row = next(r for r in viewer.setpanel.page_rows("Window", {"close_to_tray": False}) if r.key == "tray_effect")
    assert not any(e for *_, e in row.options)  # greyed out while the close button quits
    assert 0.2 <= mz.DURATION <= 0.3  # ~250 ms


def test_hide_and_show_without_animation_just_hide_and_show():
    calls = []
    target = taskbar.Target((1836, 1482, 1860, 1518), "bottom", True)
    for effect, window, tgt in (("off", WIN, target), ("scale", None, target), ("genie", WIN, None),
                                ("scale", (-32000, -32000, -31800, -31700), target)):  # minimized: no rect to fly from
        m = mz.Minimizer(effect)
        m.hide(window, tgt, lambda: pytest.fail("no snapshot needed"), lambda: calls.append("hide"))
        m.show(window, tgt, lambda: pytest.fail("no snapshot needed"), lambda: calls.append("show"))
    assert calls == ["hide", "show"] * 4
