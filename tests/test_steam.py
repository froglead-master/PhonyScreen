"""Steam on hover (roadmap 10b, owner 2026-12-18, version A "rising wisps"): the coffee icon of Settings › About's
"Support PhonyScreen" and of the support card's Support button. It eases in from the still icon while hovered, eases
back into it when the pointer leaves (the wisps keep rising: no snap, no freeze), a touch tap plays one loop; only
the icon's box is drawn, nothing once it has settled; Windows' Animation effects off = the still icon."""

import os
import sys
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import chrome, minimize, panel, steam, style, viewer, winwindow  # noqa: E402
from tests.windowloop import find_live, wait_until  # noqa: E402

WHITE = (235, 235, 240)


@pytest.fixture(autouse=True)
def _fonts():
    style.init_pygame()
    pygame.display.set_mode((10, 10))
    style.reset()
    style.set_theme("dark")
    yield
    style.reset()


# -- the timing ------------------------------------------------------------------------------------------------
def test_the_wisps_start_where_the_still_lines_are():
    for (pts, alpha), x in zip(steam.wisps(0.0)[:1], steam.XS):
        mid = pts[len(pts) // 2]
        assert abs(mid[1] - 5) < 0.01 and abs(mid[0] - x) < 1.0 and alpha > 0.9  # (the first: the still line's)


def test_it_eases_in_and_back_out_without_freezing():
    s = steam.Steam()
    s.hover(True, 0.0)
    assert 0.0 < s.level.value(steam.SETTLE / 2) < 1.0 and s.level.value(steam.SETTLE) == 1.0
    s.hover(False, 1.0)
    out = [(s.level.value(t), int((t - s.t0) * steam.FPS)) for t in (1.05, 1.1, 1.15, 1.2, 1.25)]
    levels, idx = zip(*out)
    assert list(levels) == sorted(levels, reverse=True) and levels[0] < 1.0  # back to the still icon ...
    assert len(set(idx)) == len(idx)  # ... while the wisps keep rising (no freeze mid-rise)
    assert not s.active(1.0 + steam.SETTLE + 0.001)


def test_a_tap_plays_one_loop_then_settles():
    s = steam.Steam()
    s.tap(0.0)
    assert s.active(steam.LOOP - 0.01) and s.level.value(steam.LOOP - 0.01) == 1.0
    assert s.active(steam.LOOP + steam.SETTLE / 2)
    assert not s.active(steam.LOOP + steam.SETTLE + 0.01)


def test_nothing_plays_with_animations_off():
    s = steam.Steam(enabled=lambda: False)
    s.hover(True, 0.0)
    s.tap(0.0)
    dst = pygame.Surface((40, 40))
    assert not s.active(0.1) and s.draw(dst, (20, 20), 16, WHITE, 0.1) == []


def test_the_still_picture_is_todays_icon():
    """Eased all the way out it's the icon as it was (cup and still lines), so restoring it changes nothing visible."""
    for size in (16, 24, 32):
        s = steam.Steam()
        s.hover(True, 0.0)
        s.hover(False, 0.0)  # (level 0 from the start: the still icon while it's still "active" for its last frame)
        f = steam.frames(size, WHITE)
        pic = pygame.Surface((size, size), pygame.SRCALPHA)
        pic.blit(f.cup, (0, 0))
        pic.blit(f.still, (0, 0))
        ref = style.icon("coffee", size, WHITE)
        worst = max(abs(pic.get_at((x, y))[3] - ref.get_at((x, y))[3]) for x in range(size) for y in range(size))
        assert worst <= 40, (size, worst)  # (two masks instead of one: anti-aliasing only)


# -- what's drawn --------------------------------------------------------------------------------------------------
def test_only_the_box_and_nothing_once_settled():
    s = steam.Steam()
    dst = pygame.Surface((80, 60))
    dst.fill((60, 60, 66))
    restored = []
    s.hover(True, 0.0)
    rects = s.draw(dst, (40, 30), 16, WHITE, 0.0)
    assert rects == [pygame.Rect(32, 22, 16, 16)]
    assert dst.get_at((32, 22))[:3] == (60, 60, 66)  # its box filled with the button's colour beside it
    assert s.draw(dst, (40, 30), 16, WHITE, 0.001) == []  # the same picture again: nothing
    t, frames = 0.0, 0
    while t < 0.6:
        t += 1 / 60
        frames += bool(s.draw(dst, (40, 30), 16, WHITE, t))
    assert 0.6 * steam.FPS * 0.7 < frames <= 0.6 * 60  # its own pace (~30 a second), not every turn
    s.hover(False, t)
    end = t + steam.SETTLE + 0.01
    assert s.draw(dst, (40, 30), 16, WHITE, end, restore=restored.append) == [pygame.Rect(32, 22, 16, 16)]
    assert restored == [pygame.Rect(32, 22, 16, 16)]  # the cached still icon put back, once
    for k in range(30):  # then nothing, ever
        assert s.draw(dst, (40, 30), 16, WHITE, end + k * 0.05, restore=restored.append) == []
    assert len(restored) == 1


def test_frames_drawn_ahead_match_those_drawn_on_demand():
    steam.warm(20, WHITE)
    deadline = time.time() + 5
    f = steam.frames(20, WHITE)
    while not all(f._done) and time.time() < deadline:
        time.sleep(0.02)
    assert all(f._done)
    fresh = steam.Frames(20, WHITE)
    for i in (0, 7, steam.frame_count() - 1):
        a, b = f.wisps_at(i), fresh.wisps_at(i)
        assert (a is None) == (b is None)
        if a is not None:
            assert pygame.image.tobytes(a, "RGBA") == pygame.image.tobytes(b, "RGBA")


# -- in the window ---------------------------------------------------------------------------------------------
def _lit(s):
    """Which pixels are lit (the icon's shape, whatever the button's colour under it is doing)."""
    bg = s.get_at((0, 0))
    return tuple(sum(abs(a - b) for a, b in zip(s.get_at((x, y))[:3], bg[:3])) > 90
                 for y in range(s.get_height()) for x in range(s.get_width()))


def _about(monkeypatch, tmp_path, enabled):
    from tests.test_lab_smoke import H, W
    from tests.test_overlays import run_window

    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    monkeypatch.setattr(minimize, "animations_enabled", lambda: enabled)
    updates = []
    real_update = pygame.display.update
    pictures = []  # the icon's box on screen at each update while hovered (bytes)
    watch = {}

    def update(rects=None):
        if "box" in watch:
            pictures.append(_lit(pygame.display.get_surface().subsurface(watch["box"])))
        if rects is not None:
            updates.append((time.perf_counter(), [pygame.Rect(r) for r in (rects if isinstance(rects, list)
                                                                           else [rects])]))
        return real_update(rects) if rects is not None else real_update()

    monkeypatch.setattr(pygame.display, "update", update)
    got = {}

    def move(pos):
        pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(0, 0, 0), touch=False))

    def script(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        btn = chrome.bar_rects(lay, chrome.BarState())["settings"].center
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=btn, button=1, touch=False))
        time.sleep(0.8)
        sp = find_live(panel.SettingsPanel, lambda o: "page:About" in o._hits, "Settings drawn")
        page = sp._hits["page:About"].center
        move(page)
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=page, button=1, touch=False))
        time.sleep(0.8)
        wait_until(lambda: "support" in sp.icon_at and "button:support" in sp._hits, what="About drawn")
        centre, size, _color = sp.icon_at["support"]
        got["box"] = pygame.Rect(0, 0, size, size)
        got["box"].center = centre
        got["button"] = sp._hits["button:support"]
        still = got["box"].copy()
        still.h = round(still.h * 0.42)  # (the steam's rows, above the cup)
        got["still"] = _lit(pygame.display.get_surface().subsurface(still))
        updates.clear()
        watch["box"] = still
        move(got["button"].center)  # over the button
        time.sleep(1.0)
        del watch["box"]
        got["hovered"], got["pictures"] = list(updates), list(pictures)
        move(page)  # away
        time.sleep(steam.SETTLE + 0.3)
        got["leaving"] = list(updates)
        updates.clear()
        time.sleep(0.6)
        got["after"] = list(updates)

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "bar_note_shown": True})
    return got


def test_window_about_button_steams_and_only_its_icon_reaches_the_screen(monkeypatch, tmp_path):
    got = _about(monkeypatch, tmp_path, enabled=True)
    box, button = got["box"], got["button"]
    icon_updates = [u for _t, u in got["hovered"] if u == [box]]
    assert len(icon_updates) >= 0.8 * steam.FPS * 0.6, len(icon_updates)  # it played, the icon alone (~30 a second)
    for _t, u in got["hovered"]:
        for r in u:  # the icon's box, or a hover fade (the button's, the page item's): one item, never wider
            assert r == box or (r.w <= button.w and r.h <= button.h), r
    assert got["after"] == []  # settled: nothing drawn at all
    # never the still icon again once it has started (the button's hover fade used to reach the screen with the
    # cached still icon in it, the steam a moment later: a flicker as the pointer arrived)
    started = [i for i, pic in enumerate(got["pictures"]) if pic != got["still"]]
    assert started, "it never steamed"
    assert all(pic != got["still"] for pic in got["pictures"][started[0]:]), "the still icon came back mid-motion"


def test_window_about_button_still_with_animations_off(monkeypatch, tmp_path):
    got = _about(monkeypatch, tmp_path, enabled=False)
    assert not any(u == [got["box"]] for _t, u in got["hovered"] + got["leaving"])
    assert got["after"] == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_window_card_support_button_steams_while_hovered(monkeypatch, tmp_path):
    from tests.test_lab_smoke import H, W
    from tests.test_overlays import run_window
    from tests.test_support import DUE

    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    monkeypatch.setattr(minimize, "animations_enabled", lambda: True)
    seen = {}
    real = viewer.support_card

    def card(width, ui, hover=None, icon=None):
        s, hits = real(width, ui, hover, icon)
        seen.update(hits=hits, icon=dict(icon or {}))
        return s, hits

    monkeypatch.setattr(viewer, "support_card", card)
    drawn = []
    real_draw = steam.Steam.draw

    def draw(self, dst, centre, size, color, now, restore=None, force=False):
        out = real_draw(self, dst, centre, size, color, now, restore, force)
        if out:
            drawn.append((now, out, self.level.value(now)))
        return out

    monkeypatch.setattr(steam.Steam, "draw", draw)

    def script(mirror):
        deadline = time.time() + 5
        while time.time() < deadline and "hits" not in seen:
            time.sleep(0.05)
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        x, y = lay.screen.x + 12, lay.screen.y + max(52, int(lay.screen.h * 0.07))
        pos = seen["hits"]["support"].move(x, y).center
        pygame.mouse.get_pos = lambda: pos  # (the dummy driver doesn't move the pointer for a posted motion)
        drawn.clear()
        pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(0, 0, 0), touch=False))
        time.sleep(0.8)
        seen["drawn"] = list(drawn)

    real_get_pos = pygame.mouse.get_pos
    try:
        run_window(monkeypatch, tmp_path, script, cfg=DUE)
    finally:
        pygame.mouse.get_pos = real_get_pos
    levels = [lv for _t, _r, lv in seen["drawn"]]
    assert len(seen["drawn"]) >= 10 and max(levels) == 1.0  # it eased in and played over the card's button
    size = seen["icon"]["size"]
    assert all(r.size == (size, size) for _t, rects, _lv in seen["drawn"] for r in rects)  # the icon's box only
