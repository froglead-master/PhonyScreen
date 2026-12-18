"""Photos panel fades (roadmap 10b, 2026-12-18): a thumbnail fades in over its grey tile as it arrives instead of
popping in, and switching tab (All / Videos / Screenshots) cross-fades the grid below the tabs; only what fades goes
to the screen; Windows' Animation effects off = at once."""

import gc
import os
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import chrome, minimize, photopanel, photos, segmented, style, uianim, viewer, winwindow  # noqa: E402
from tests.windowloop import wait_until  # noqa: E402

PANEL = pygame.Rect(400, 20, 360, 700)
PINK = (220, 40, 160)  # the thumbnails' colour: far from any of the panel's own


@pytest.fixture(autouse=True)
def _fonts():
    style.init_pygame()
    style.reset()
    style.set_theme("dark")
    yield
    style.reset()


class FakeLib:
    def __init__(self, n_photos=8, n_videos=4):
        t = time.time()
        self.items = ([photos.Item(f"IMG_{i}.HEIC", f"/DCIM/IMG_{i}.HEIC", 1000, t - i, "photo") for i in range(n_photos)]
                      + [photos.Item(f"IMG_V{i}.MOV", f"/DCIM/IMG_V{i}.MOV", 1000, t - 100 - i, "video")
                         for i in range(n_videos)])
        self.state, self.version, self.flags_ok, self.error = "ready", 1, True, ""
        self.scanned_at = time.monotonic()

    def refresh(self):
        pass

    def close(self):
        pass


class FakeThumbs:
    def __init__(self):
        self.done, self.failed, self.version = {}, set(), 0

    def give(self, path, colour=PINK):
        self.done[path] = photos.Thumb(8, 8, bytes(colour) * 64)
        self.version += 1

    def want(self, items):
        pass

    def forget_failures(self):
        pass

    def stop(self):
        pass


def _panel(clock, enabled=True):
    return photopanel.PhotoPanel(clock=clock, anim_enabled=lambda: enabled)


def _draw(pp, lib, thumbs):
    surf = pygame.Surface((800, 760), pygame.SRCALPHA)
    pp.draw(surf, PANEL, 1.0, lib, thumbs, {"connected": True})
    return surf


# -- the panel's own book-keeping ------------------------------------------------------------------------------
def test_a_thumbnail_that_arrives_fades_in_then_is_done():
    t = {"now": 10.0}
    pp, lib, th = _panel(lambda: t["now"]), FakeLib(), FakeThumbs()
    _draw(pp, lib, th)  # all grey: still loading
    assert pp.arrived == {} and len(pp._waiting) == len(lib.items)
    first = lib.items[0].path
    th.give(first)
    _draw(pp, lib, th)
    assert list(pp.arrived) == [first]
    tile = pp._tile_at[first]
    weights = []
    for dt in (0.0, 0.05, 0.1, 0.15, uianim.THUMB_FADE + 0.001):
        t["now"] = 10.0 + dt
        fades = pp.thumb_fades(t["now"])
        assert [r for r, _g, _k in fades] == [tile]  # only its own tile
        weights.append(fades[0][2])
    assert weights[0] == 0.0 and weights == sorted(weights) and weights[-1] == 1.0  # from grey up to the picture
    assert 0.0 < weights[1] < weights[2] < 1.0
    assert pp.thumb_fades(t["now"] + 0.01) == [] and not pp.arrived  # given once at 1, then dropped
    assert not pp.animating(t["now"])


def test_a_thumbnail_already_there_or_off_screen_doesnt_fade():
    t = {"now": 5.0}
    pp, lib, th = _panel(lambda: t["now"]), FakeLib(n_photos=60, n_videos=0), FakeThumbs()
    th.give(lib.items[0].path)
    _draw(pp, lib, th)
    assert pp.arrived == {}  # it was there when its tile was first drawn: no fade
    far = lib.items[-1].path  # (far below: never drawn)
    assert far not in pp._tile_at
    th.give(far)
    _draw(pp, lib, th)
    assert pp.arrived == {}


def test_no_fade_with_animations_off():
    pp, lib, th = _panel(lambda: 1.0, enabled=False), FakeLib(), FakeThumbs()
    _draw(pp, lib, th)
    th.give(lib.items[0].path)
    _draw(pp, lib, th)
    assert pp.arrived == {} and pp.thumb_fades(1.0) == []


def test_scrolled_away_mid_fade_ends_it():
    t = {"now": 0.0}
    pp, lib, th = _panel(lambda: t["now"]), FakeLib(n_photos=80, n_videos=0), FakeThumbs()
    _draw(pp, lib, th)
    th.give(lib.items[0].path)
    _draw(pp, lib, th)
    assert pp.arrived
    pp.wheel(-40, 1.0)  # far down
    _draw(pp, lib, th)
    assert pp.arrived == {} and pp.thumb_fades(0.05) == []


def test_it_fades_from_how_the_tile_looked_grey():
    """A video's grey tile has its play mark, a hovered one its shade: the fade starts from that, not plain grey."""
    t = {"now": 0.0}
    pp, lib, th = _panel(lambda: t["now"]), FakeLib(n_photos=0, n_videos=4), FakeThumbs()
    old = _draw(pp, lib, th)
    path = lib.items[0].path
    th.give(path)
    _draw(pp, lib, th)
    pp.keep_grey(old, (0, 0))
    (r, grey, k), = pp.thumb_fades(0.0)
    assert k == 0.0 and grey is not None and grey.get_size() == r.size
    assert pygame.image.tobytes(grey, "RGBA") == pygame.image.tobytes(old.subsurface(r), "RGBA")


def test_grid_area_is_below_the_tabs():
    pp, lib, th = _panel(lambda: 0.0), FakeLib(), FakeThumbs()
    _draw(pp, lib, th)
    area = pp.grid_area(PANEL)
    bar = pp._tab_bar[4].move(-PANEL.x, -PANEL.y)  # (the tabs' whole drawn area, panel px)
    assert area.top >= bar.bottom and area.bottom == PANEL.h and area.w == PANEL.w
    assert area.collidepoint(pp._grid.move(-PANEL.x, -PANEL.y).center)


# -- CacheFade: what the grid fade needs -----------------------------------------------------------------------
def test_a_hover_with_no_rects_doesnt_cut_a_playing_fade():
    """Only a tile's hover changed (tiles' hover isn't faded): a tab's grid fade playing goes on, its own time."""
    pygame.display.init()
    pygame.display.set_mode((10, 10))
    a, b = pygame.Surface((80, 60)), pygame.Surface((80, 60))
    a.fill((10, 10, 10))
    b.fill((250, 250, 250))
    cf = uianim.CacheFade()
    grid = pygame.Rect(0, 20, 80, 40)
    cf.start(a, b, [grid], 0.0, uianim.GRID_FADE, under=(30, 30, 33))
    shown = b.copy()
    cf.compose(shown, 0.05)
    cf.start(b, b.copy(), [], 0.05, uianim.HOVER_FADE)
    again = b.copy()
    cf.compose(again, 0.05)
    assert again.get_at((40, 40)) == shown.get_at((40, 40))  # no jump
    assert cf.active(uianim.GRID_FADE - 0.01) and not cf.active(uianim.GRID_FADE + 0.001)
    assert cf.rects == [grid] and cf.opaque and not cf.whole


def test_carry_on_keeps_its_rects():
    """The panel redrawn under a fade (a thumbnail came): the fade goes on where it was, the rest changes at once
    (it used to fade the whole panel)."""
    pygame.display.init()
    pygame.display.set_mode((10, 10))
    a, b = pygame.Surface((80, 60)), pygame.Surface((80, 60))
    a.fill((10, 10, 10))
    b.fill((250, 250, 250))
    cf = uianim.CacheFade()
    cf.start(a, b, [pygame.Rect(0, 0, 20, 20)], 0.0, uianim.HOVER_FADE)
    cf.carry_on(b, b.copy(), 0.03)
    assert cf.rects == [pygame.Rect(0, 0, 20, 20)]
    out = b.copy()
    assert cf.compose(out, 0.05) == [pygame.Rect(0, 0, 20, 20)]
    assert out.get_at((50, 50))[:3] == (250, 250, 250)


# -- in the window ---------------------------------------------------------------------------------------------
def _run_photos(monkeypatch, tmp_path, script, enabled=True):
    from tests.test_lab_smoke import H, W
    from tests.test_overlays import run_window

    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    monkeypatch.setattr(minimize, "animations_enabled", lambda: enabled)
    lib, th = FakeLib(), FakeThumbs()
    monkeypatch.setattr(photos, "Library", lambda provider: lib)
    monkeypatch.setattr(photos, "Thumbs", lambda lib_: th)
    starts, updates, flips = [], [], []
    real_start, real_update, real_flip = uianim.CacheFade.start, pygame.display.update, pygame.display.flip

    def start(self, old, new, rects, now, duration, under=None):
        starts.append(([pygame.Rect(r) for r in rects], duration, under))
        return real_start(self, old, new, rects, now, duration, under)

    def update(rects=None):
        if rects is not None:
            got_px = [tuple(pygame.display.get_surface().get_at(p))[:3] for p in spots]
            updates.append((time.perf_counter(), rects, got_px))
        return real_update(rects) if rects is not None else real_update()

    def flip():
        flips.append(time.perf_counter())
        return real_flip()

    spots: list = []
    real_draw = photopanel.PhotoPanel.draw

    def draw(self, surf, rect, *a, **kw):
        self._drawn_in = pygame.Rect(rect)
        return real_draw(self, surf, rect, *a, **kw)

    monkeypatch.setattr(photopanel.PhotoPanel, "draw", draw)
    monkeypatch.setattr(uianim.CacheFade, "start", start)
    monkeypatch.setattr(pygame.display, "update", update)
    monkeypatch.setattr(pygame.display, "flip", flip)

    def wrapped(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        btn = chrome.bar_rects(lay, chrome.BarState())["photos"].center
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=btn, button=1, touch=False))
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=btn, button=1, touch=False))
        time.sleep(0.8)
        pp = next(o for o in gc.get_objects()  # (the window's own: earlier tests' panels may still be around)
                  if isinstance(o, photopanel.PhotoPanel) and o.anim_enabled is minimize.animations_enabled)
        script(pp, lib, th, starts, updates, flips, spots)

    run_window(monkeypatch, tmp_path, wrapped)


def test_window_thumbnail_fades_in_and_only_its_tile_reaches_the_screen(monkeypatch, tmp_path):
    got = {}

    def script(pp, lib, th, starts, updates, flips, spots):
        path = lib.items[0].path
        tile = pp._tile_at[path]
        spots.append(tile.center)
        updates.clear()
        th.give(path)  # (no phone frame comes: a still iPhone; the arrival alone redraws)
        time.sleep(0.6)
        got["updates"], got["tile"] = list(updates), tile
        got["end"] = tuple(pygame.display.get_surface().get_at(tile.center))[:3]

    _run_photos(monkeypatch, tmp_path, script)
    assert got["end"] == PINK  # it arrived (without a phone frame to redraw with)
    rect_updates = [(t, u, px) for t, u, px in got["updates"]]
    assert len(rect_updates) >= 3, "the fade drew nothing on its own"
    for _t, u, _px in rect_updates:
        for r in (u if isinstance(u, list) else [u]):
            assert r.w <= got["tile"].w and r.h <= got["tile"].h  # only the tile, never the panel
    grey = style.CONTROL
    part_way = [px[0] for _t, _u, px in rect_updates
                if px[0] != PINK and all(min(g, p) <= c <= max(g, p) for c, g, p in zip(px[0], grey, PINK))
                and px[0] != grey]
    assert part_way, [px for _t, _u, px in rect_updates]  # seen between grey and the picture


def test_window_thumbnail_pops_in_with_animations_off(monkeypatch, tmp_path):
    got = {}

    def script(pp, lib, th, starts, updates, flips, spots):
        path = lib.items[0].path
        th.give(path)
        spot = pp._tile_at[path].center
        wait_until(lambda: tuple(pygame.display.get_surface().get_at(spot))[:3] == PINK, what="the thumbnail")
        got["arrived"] = dict(pp.arrived)
        got["px"] = tuple(pygame.display.get_surface().get_at(spot))[:3]

    _run_photos(monkeypatch, tmp_path, script, enabled=False)
    assert got["arrived"] == {} and got["px"] == PINK


def test_window_tab_change_cross_fades_only_the_grid(monkeypatch, tmp_path):
    got = {}
    blue = (40, 90, 230)

    def script(pp, lib, th, starts, updates, flips, spots):
        for it in lib.items:  # (all loaded: only the tab's fade plays; photos pink, videos blue)
            th.give(it.path, blue if it.kind == "video" else PINK)
        time.sleep(0.5)
        bar, texts, keys, ui, area = pp._tab_bar
        videos = segmented.segment_rects(bar, texts, ui)[keys.index("videos")]
        spots.append(pp._tile_at[lib.items[0].path].center)  # the first tile: a photo in All, a video in Videos
        starts.clear()
        updates.clear()
        got["tabs_area"], got["panel"] = area, pp._drawn_in
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=videos.center, button=1, touch=False))
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=videos.center, button=1, touch=False))
        time.sleep(0.6)
        got["starts"], got["updates"], got["tab"] = list(starts), list(updates), pp.tab
        got["grid"] = pp._grid.copy()

    _run_photos(monkeypatch, tmp_path, script)
    assert got["tab"] == "videos"
    grid_fades = [s for s in got["starts"] if s[1] == uianim.GRID_FADE]
    assert len(grid_fades) == 1, got["starts"]
    rects, _dur, under = grid_fades[0]
    assert len(rects) == 1 and under == style.PANEL
    faded = rects[0].move(got["panel"].topleft)  # (window px)
    assert faded.top == got["grid"].top >= got["tabs_area"].bottom  # the grid down, never the tabs
    assert faded.bottom == got["panel"].bottom
    # only rects reach the screen while it plays (the grid's, paced; the tabs' thumb): nothing above the tabs
    assert len(got["updates"]) >= 3
    for _t, u, _px in got["updates"]:
        for r in (u if isinstance(u, list) else [u]):
            assert pygame.Rect(r).top >= got["tabs_area"].top
    mixed = [px[0] for _t, _u, px in got["updates"]
             if px[0] not in (PINK, blue) and all(min(a, b) <= c <= max(a, b) for c, a, b in zip(px[0], PINK, blue))]
    assert mixed, [px for _t, _u, px in got["updates"]]  # the old grid seen part-way over the new one
