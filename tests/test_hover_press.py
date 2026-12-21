"""Hover and press (roadmap 10b, 2026-12-18): hover fills fade in and out (~0.12 s) instead of snapping, a page,
button or chip held down dims a little, on the settings panel, the Photos panel and the pill bar; only the item's
rect is redrawn while it fades; Windows' Animation effects off = at once."""

import os
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import chrome, panel, style, uianim, viewer, winwindow  # noqa: E402
from tests.windowloop import find_live  # noqa: E402


@pytest.fixture(autouse=True)
def _fonts():
    style.init_pygame()
    style.reset()
    style.set_theme("dark")
    yield
    style.reset()


# -- the timing ------------------------------------------------------------------------------------------------
def test_fade_goes_in_and_out_within_its_time():
    f = uianim.Fade()
    f.to(1.0, 0.0, uianim.HOVER_FADE)
    assert f.value(0.0) == 0.0 and 0.0 < f.value(0.05) < 1.0 and f.value(uianim.HOVER_FADE) == 1.0
    assert f.moving(0.05) and not f.moving(uianim.HOVER_FADE + 0.001)
    f.to(0.0, 1.0, uianim.HOVER_FADE)
    assert f.value(1.0 + uianim.HOVER_FADE) == 0.0


def test_fade_retargets_from_where_it_is():
    f = uianim.Fade()
    f.to(1.0, 0.0, 0.12)
    here = f.value(0.04)
    f.to(0.0, 0.04, 0.12)  # the pointer left mid-fade
    assert f.value(0.04) == pytest.approx(here)  # no jump
    assert f.value(0.04 + 0.12 * here + 0.001) == 0.0  # a part of the way takes that part of the time


def test_fade_is_instant_with_animations_off():
    f = uianim.Fade(enabled=lambda: False)
    f.to(1.0, 0.0, 0.12)
    assert f.value(0.0) == 1.0 and not f.moving(0.0)


def _solid(color, size=(60, 40)):
    s = pygame.Surface(size, pygame.SRCALPHA)
    s.fill(color)
    return s


def test_cache_fade_touches_only_its_rects():
    old, new = _solid((200, 0, 0, 255)), _solid((0, 0, 200, 255))
    cf = uianim.CacheFade()
    cf.start(old, new, [pygame.Rect(10, 10, 20, 10)], 0.0, 0.12)
    dst = new.copy()
    drawn = cf.compose(dst, 0.03)
    assert drawn == [pygame.Rect(10, 10, 20, 10)]
    inside, outside = dst.get_at((15, 15)), dst.get_at((50, 30))
    assert inside[0] > 0 and inside[2] < 200  # part-way between the two
    assert tuple(outside)[:3] == (0, 0, 200)  # the rest: the new picture, untouched
    assert cf.compose(new.copy(), 0.2) == [] and cf.old is None  # over


def test_cache_fade_restarts_from_what_is_shown():
    a, b, c = _solid((255, 0, 0, 255)), _solid((0, 255, 0, 255)), _solid((0, 0, 255, 255))
    r = [pygame.Rect(0, 0, 60, 40)]
    cf = uianim.CacheFade()
    cf.start(a, b, r, 0.0, 0.12)
    shown = b.copy()
    cf.compose(shown, 0.04)
    cf.start(b, c, r, 0.04, 0.12)  # changed again mid-fade
    now = c.copy()
    cf.compose(now, 0.04)
    assert tuple(now.get_at((5, 5)))[:3] == pytest.approx(tuple(shown.get_at((5, 5)))[:3], abs=3)  # no jump


def test_cache_fade_off_does_nothing():
    cf = uianim.CacheFade(enabled=lambda: False)
    cf.start(_solid((1, 2, 3, 255)), _solid((4, 5, 6, 255)), [pygame.Rect(0, 0, 5, 5)], 0.0, 0.12)
    assert not cf.active(0.0) and cf.compose(_solid((0, 0, 0, 255)), 0.0) == []


def test_hover_rects_cover_the_items_not_the_gesture_tiles():
    p = pygame.Rect(100, 50, 400, 600)
    before = {"page:General": pygame.Rect(110, 100, 130, 32), "tile:x": pygame.Rect(300, 300, 80, 80)}
    now = {"page:Sound": pygame.Rect(110, 200, 130, 32), "tile:x": pygame.Rect(300, 300, 80, 80)}
    rects = viewer.hover_rects(["page:General", "page:Sound", "tile:x", None], before, now, (None,), p)
    assert pygame.Rect(10, 50, 130, 32) in rects and pygame.Rect(10, 150, 130, 32) in rects
    assert all(r.w < 200 for r in rects)  # (no tile: its frames fade by themselves)


# -- the panels and the pill -----------------------------------------------------------------------------------
def _panel(page="About"):
    sp = panel.SettingsPanel(page=page)
    lay = chrome.compute((420, 912), 15, 1.0, panel_open=True)
    surf = pygame.Surface(lay.size, pygame.SRCALPHA)
    info = {"connected": True, "status_short": "Connected", "version": "0.7.5", "update_status": ""}
    sp.draw(surf, lay.panel, 1.0, dict(viewer.DEFAULT_SETTINGS), info)
    return sp, surf, lay, info


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_held_button_dims_and_comes_back(theme):
    style.set_theme(theme)
    sp, surf, lay, info = _panel("Help")
    key = next(k for k in sp._hits if k.startswith("button:"))
    r = sp._hits[key]
    spot = (r.x + 6, r.centery)  # (beside its words)
    before = surf.get_at(spot)
    sp.press(r.center)
    assert sp.pressed_key == key
    surf2 = pygame.Surface(lay.size, pygame.SRCALPHA)
    sp.draw(surf2, lay.panel, 1.0, dict(viewer.DEFAULT_SETTINGS), info)
    held = surf2.get_at(spot)
    assert sum(held[:3]) < sum(before[:3])  # a little darker while held
    assert sp.release_any() and sp.pressed_key is None and not sp.release_any()


def test_page_acts_on_release_over_it():
    sp, surf, lay, info = _panel("General")
    sound = sp._hits["page:Sound"]
    sp.press(sound.center)
    assert sp.pressed_key == "page:Sound" and sp.page == "General"  # held: dimmed, nothing yet
    assert sp.release_button(sound.center) == [] and sp.page == "Sound"


def test_dragged_off_a_button_does_nothing():
    sp, surf, lay, info = _panel("Help")
    key = next(k for k in sp._hits if k.startswith("button:"))
    r = sp._hits[key]
    sp.press(r.center)
    sp.motion((r.centerx, r.bottom + 200), held=True)
    assert sp.pressed_shown is None  # off it: the dim goes
    sp.motion(r.center, held=True)
    assert sp.pressed_shown == key  # back on it: it comes back
    sp.motion((r.right + 300, r.centery), held=True)
    assert sp.release_button((r.right + 300, r.centery)) == []  # let go off it: nothing
    sp.press(r.center)
    assert sp.release_button(r.center) == [("button", key.partition(":")[2])]  # a click: it acts


def test_fold_opens_on_release():
    sp, surf, lay, info = _panel("About")
    fold = sp._hits["fold:developer"]
    sp.press(fold.center)
    assert "developer" not in sp.open_folds
    sp.release_button(fold.center)
    assert "developer" in sp.open_folds


@pytest.mark.parametrize("level", [0.0, 0.5, 1.0])
def test_pill_hover_fill_fades(level):
    lay = chrome.compute((420, 912), 15, 1.0)
    st = chrome.BarState(hover="home", levels={"home": level})
    surf = pygame.Surface(lay.size)
    surf.fill((0, 0, 0))
    chrome.draw_bar(surf, lay, st)
    r = chrome.bar_rects(lay, st)["home"]
    c = surf.get_at((r.x + 3, r.centery))[:3]  # (inside its fill, beside the icon)
    base = chrome.dark("PILL")
    fill = chrome.dark("PILL_HOVER")
    want = tuple(round(b + (f - b) * level) for b, f in zip(base, fill))
    assert tuple(c) == pytest.approx(want, abs=6)


def test_pill_press_dims():
    lay = chrome.compute((420, 912), 15, 1.0)
    st = chrome.BarState(levels={}, press_level=("home", 1.0))
    surf = pygame.Surface(lay.size)
    chrome.draw_bar(surf, lay, st)
    r = chrome.bar_rects(lay, st)["home"]
    held = surf.get_at((r.x + 3, r.centery))
    st2 = chrome.BarState(levels={})
    chrome.draw_bar(surf, lay, st2)
    assert sum(held[:3]) <= sum(surf.get_at((r.x + 3, r.centery))[:3])


# -- in the window: only the item goes to the screen -----------------------------------------------------------
def test_hover_fade_redraws_only_the_item(monkeypatch, tmp_path):
    from tests.test_lab_smoke import H, W
    from tests.test_overlays import run_window

    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    from phonyscreen import minimize

    monkeypatch.setattr(minimize, "animations_enabled", lambda: True)
    updates = []
    real_update = pygame.display.update

    def update(rects=None):
        updates.append(rects)
        return real_update(rects) if rects is not None else real_update()

    monkeypatch.setattr(pygame.display, "update", update)
    got = {}

    def script(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        btn = chrome.bar_rects(lay, chrome.BarState())["settings"].center
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=btn, button=1, touch=False))
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=btn, button=1, touch=False))
        time.sleep(0.8)
        sp = find_live(panel.SettingsPanel, lambda o: "page:Sound" in o._hits, "Settings drawn")
        page = sp._hits["page:Sound"]
        updates.clear()
        pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=page.center, rel=(0, 0), buttons=(0, 0, 0),
                                             touch=False))
        time.sleep(0.5)
        got["updates"] = list(updates)
        got["page"] = page

    run_window(monkeypatch, tmp_path, script)
    rect_updates = [u for u in got["updates"] if u]
    assert rect_updates, "the fade drew nothing on its own"
    for u in rect_updates:
        for r in (u if isinstance(u, list) else [u]):
            assert r.w <= got["page"].w + 4 and r.h <= got["page"].h + 4  # only the item, never the whole panel


# -- in the window: buttons act on release (owner 2026-12-18: like macOS and iOS) -----------------------------
def test_pill_and_page_act_on_release_click_drag_off_and_touch(monkeypatch, tmp_path):
    import gc

    from tests.test_lab_smoke import H, W
    from tests.test_overlays import run_window

    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    got = {}

    def size():
        return pygame.display.get_surface().get_size()

    def mouse(kind, pos, held=False):
        if kind == "move":
            ev = pygame.event.Event(pygame.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(1 if held else 0, 0, 0),
                                    touch=False)
        else:
            ev = pygame.event.Event(kind, pos=pos, button=1, touch=False)
        pygame.event.post(ev)

    def finger(kind, pos):
        w, h = size()
        t = {"down": pygame.FINGERDOWN, "move": pygame.FINGERMOTION, "up": pygame.FINGERUP}[kind]
        pygame.event.post(pygame.event.Event(t, touch_id=1, finger_id=7, x=pos[0] / w, y=pos[1] / h, dx=0.0, dy=0.0,
                                             pressure=0.0 if kind == "up" else 1.0))

    def script(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        btn = chrome.bar_rects(lay, chrome.BarState())["settings"].center
        start = size()
        # a click: nothing on the press, Settings opens on the release
        mouse("move", btn)
        mouse(pygame.MOUSEBUTTONDOWN, btn)
        time.sleep(0.4)
        got["held"] = size()
        mouse(pygame.MOUSEBUTTONUP, btn)
        time.sleep(0.6)
        got["clicked"] = size()
        # pressed, dragged off, let go: Settings stays open
        mouse(pygame.MOUSEBUTTONDOWN, btn)
        mouse("move", (btn[0], btn[1] + 300), held=True)
        mouse(pygame.MOUSEBUTTONUP, (btn[0], btn[1] + 300))
        time.sleep(0.6)
        got["dragged_off"] = size()
        # a page by finger: on the lift
        sp = next(o for o in gc.get_objects() if isinstance(o, panel.SettingsPanel))
        page = sp._hits["page:Privacy"].center
        finger("down", page)
        time.sleep(0.3)
        got["page_held"] = sp.page
        finger("up", page)
        time.sleep(0.3)
        got["page_lifted"] = sp.page
        # a page by finger, dragged off: nothing
        other = sp._hits["page:Sound"].center
        finger("down", other)
        finger("move", (other[0] + 400, other[1]))
        finger("up", (other[0] + 400, other[1]))
        time.sleep(0.3)
        got["page_dragged_off"] = sp.page
        # the pill's settings button by finger: closes Settings on the lift
        finger("down", btn)
        time.sleep(0.3)
        got["pill_held"] = size()
        finger("up", btn)
        time.sleep(0.6)
        got["pill_lifted"] = size()
        got["start"] = start

    run_window(monkeypatch, tmp_path, script)
    start = got["start"]
    assert got["held"] == start  # held: nothing yet
    assert got["clicked"][0] > start[0]  # let go over it: Settings opened (the window grew)
    assert got["dragged_off"] == got["clicked"]  # dragged off: nothing
    assert got["page_held"] != "Privacy" and got["page_lifted"] == "Privacy"
    assert got["page_dragged_off"] == "Privacy"
    assert got["pill_held"] == got["clicked"] and got["pill_lifted"] == start  # a tap on the pill: on the lift


def test_photos_save_acts_on_release():
    from phonyscreen import photopanel

    pp = photopanel.PhotoPanel()
    pp._hits = {"save": pygame.Rect(10, 10, 100, 30)}
    pp.selection = lambda: ["one"]  # (a picked photo)
    assert pp.press((20, 20)) == [] and pp.pressed_shown == "save"
    pp.motion((20, 200), held=True, ui=1.0)
    assert pp.pressed_shown is None
    assert pp.release_button((20, 200)) == []  # dragged off: nothing
    pp.press((20, 20))
    assert pp.release_button((20, 20)) == [("save", ["one"])]
