"""About › Developer opens and closes with a height animation (roadmap 10b, 2026-12-18): the rows below slide on the
spring, the section is uncovered and fades in, the arrow turns from > to v; only the fold's area and its arrow
reach the screen; Windows' Animation effects off = at once (as before)."""

import os
import threading
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import chrome, minimize, panel, style, uianim, viewer, winwindow  # noqa: E402
from tests.windowloop import find_live, wait_until  # noqa: E402

INFO = {"version": "0.7.5", "update_status": "Up to date", "status_short": "", "connected": True,
        "connection": [("iPhone", "iPhone 17"), ("Connection", "Wi-Fi")]}


@pytest.fixture(autouse=True)
def _fonts():
    style.init_pygame()
    pygame.display.set_mode((10, 10))
    style.reset()
    style.set_theme("dark")
    yield
    style.reset()


def _pictures(ui=1.0):
    rect = pygame.Rect(0, 0, round(560 * ui), round(860 * ui))
    sp = panel.SettingsPanel(page="About")
    settings = dict(viewer.DEFAULT_SETTINGS)
    closed = pygame.Surface(rect.size, pygame.SRCALPHA)
    sp.draw(closed, rect, ui, settings, INFO)
    shut = (list(sp.folds["developer"]), sp.content_end)
    sp.open_folds = {"developer"}
    opened = pygame.Surface(rect.size, pygame.SRCALPHA)
    sp.draw(opened, rect, ui, settings, INFO)
    return sp, closed, opened, shut, (list(sp.folds["developer"]), sp.content_end)


def _motion(sp, opened, geom, end, opening, enabled=True):
    top, h, centre, a, width = geom
    box = pygame.Rect(0, 0, round(4 * a) + 2 * width, round(4 * a) + 2 * width)
    box.center = (round(centre[0]), round(centre[1]))
    return uianim.Disclosure(opened, (0, 0), top, h, end, *sp.column, box,
                             lambda dst, turn: panel.draw_fold_arrow(dst, centre, a, width, turn, style.MUTED),
                             opening, 0.0, style.PANEL, lambda: enabled)


def _same(a, b, r):
    return pygame.image.tobytes(a.subsurface(r), "RGBA") == pygame.image.tobytes(b.subsurface(r), "RGBA")


@pytest.mark.parametrize("ui", [1.0, 1.25, 1.5, 2.0])
def test_the_panel_knows_where_the_fold_is(ui):
    sp, _closed, _opened, (shut, shut_end), (geom, end) = _pictures(ui)
    assert shut[1] == 0 and geom[1] > 0  # its height: none folded
    assert shut[0] == geom[0]  # its top doesn't move
    assert end - shut_end == geom[1]  # the rows below move down by exactly its height
    rows = [(r, parts) for r, parts in sp.placed if r.inside == "developer"]
    assert len(rows) == 4


def test_the_arrow_at_rest_is_drawn_as_before():
    """> folded, v open: the turned arrow's ends are the old drawing's (it only gained the turn in between)."""
    for turn, old in ((0.0, lambda ax, cy, a: [(ax - a / 2, cy - a), (ax + a / 2, cy), (ax - a / 2, cy + a)]),
                      (1.0, lambda ax, cy, a: [(ax - a, cy - a / 2), (ax, cy + a / 2), (ax + a, cy - a / 2)])):
        a_, b_ = pygame.Surface((40, 40)), pygame.Surface((40, 40))
        pygame.draw.lines(a_, (255, 255, 255), False, old(20, 20, 3.5), 2)
        panel.draw_fold_arrow(b_, (20, 20), 3.5, 2, turn, (255, 255, 255))
        got = sum(1 for x in range(40) for y in range(40) if a_.get_at((x, y)) != b_.get_at((x, y)))
        assert got <= 2, (turn, got)  # (the same strokes; a float's last bit may move a pixel)


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("ui", [1.0, 1.5, 2.0])
def test_opening_frame_by_frame(theme, ui):
    style.set_theme(theme)
    sp, closed, opened, _shut, (geom, end) = _pictures(ui)
    m = _motion(sp, opened, geom, end, opening=True)
    area = m.area
    # the open and folded pages differ only there: nothing outside it jumps (the rows' column: never the panel's
    # rounded corners)
    outside = closed.copy()
    outside.blit(opened.subsurface(area), area)
    outside.blit(opened.subsurface(m.arrow_box), m.arrow_box)
    assert _same(outside, opened, opened.get_rect())
    first = opened.copy()
    rects = m.frame(first, 0.0)
    assert rects == [area, m.arrow_box]  # only the fold's area and its arrow
    assert _same(first, closed, area) and _same(first, closed, m.arrow_box)  # it starts folded
    # the rows below slide straight down, never back up, and land where the open page has them
    below = pygame.image.tobytes(m.below, "RGBA")
    shifts = []
    t = 0.0
    while m.moving(t):
        f = opened.copy()
        m.frame(f, t)
        shift = next(s for s in range(geom[1] + 1)
                     if pygame.image.tobytes(f.subsurface(pygame.Rect(area.x, area.y + s, area.w, m.below.get_height())),
                                             "RGBA") == below)
        shifts.append(shift)
        t += 1 / 120
    assert shifts == sorted(shifts) and shifts[-1] <= geom[1]
    assert 0.2 < t < 0.6  # (the spring: ~0.3 s)
    last = opened.copy()
    m.frame(last, t)
    assert _same(last, opened, area) and _same(last, opened, m.arrow_box)  # it ends as the open page


def test_closing_ends_as_the_folded_page():
    sp, closed, opened, _shut, (geom, end) = _pictures()
    m = _motion(sp, opened, geom, end, opening=False)
    f = closed.copy()
    m.frame(f, 0.0)
    assert _same(f, opened, m.area)  # it starts open
    m.frame(f, 1.0)
    assert not m.moving(1.0) and _same(f, closed, m.area) and _same(f, closed, m.arrow_box)


def test_at_once_with_animations_off():
    sp, closed, opened, _shut, (geom, end) = _pictures()
    m = _motion(sp, opened, geom, end, opening=True, enabled=False)
    f = closed.copy()
    m.frame(f, 0.0)
    assert not m.moving(0.0) and _same(f, opened, m.area)


# -- in the window -------------------------------------------------------------------------------------------------
def _run(monkeypatch, tmp_path, enabled, busy=False):
    from tests.test_lab_smoke import H, W
    from tests.test_overlays import run_window

    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    monkeypatch.setattr(minimize, "animations_enabled", lambda: enabled)
    updates = []
    real_update = pygame.display.update

    def update(rects=None):
        if rects is not None:
            updates.append((time.perf_counter(), rects))
        return real_update(rects) if rects is not None else real_update()

    monkeypatch.setattr(pygame.display, "update", update)
    frames = []
    real_frame = uianim.Disclosure.frame

    def frame(self, dst, now):
        frames.append(now)
        return real_frame(self, dst, now)

    monkeypatch.setattr(uianim.Disclosure, "frame", frame)
    got = {}

    def click(pos):
        pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(0, 0, 0), touch=False))
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=1, touch=False))
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=pos, button=1, touch=False))

    def script(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        click(chrome.bar_rects(lay, chrome.BarState())["settings"].center)
        time.sleep(0.8)
        sp = find_live(panel.SettingsPanel, lambda o: "page:About" in o._hits, "Settings drawn")
        click(sp._hits["page:About"].center)
        time.sleep(0.8)
        wait_until(lambda: "developer" in getattr(sp, "folds", {}) and "fold:developer" in sp._hits, what="About drawn")
        got["overflows"], got["content"] = sp.overflows, sp._content.copy()
        mirror.battery = (50, False)  # (its row first: the page settles with it before the fold is read)
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        time.sleep(0.5)
        got["overflows"] = sp.overflows
        top = sp.folds["developer"][0]
        fold = sp._hits["fold:developer"].center
        pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=fold, rel=(0, 0), buttons=(0, 0, 0),
                                             touch=False))
        time.sleep(0.5)  # (the hover fades settled: only the fold's motion counts below)
        live = {"on": True}

        def connection_details():  # (a real connection's details change all the time: the page redraws for them)
            n = 0
            while live["on"]:
                n += 1
                mirror.battery = (50 + n % 2, False)
                pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
                time.sleep(0.015)

        if busy:
            seen = {"n": 0}

            def model_name(_product):  # (a detail that differs at every drawing, as the frame rate does on a phone)
                seen["n"] += 1
                return f"iPhone {seen['n']}"

            monkeypatch.setattr(viewer.models, "model_name", model_name)
            threading.Thread(target=connection_details, daemon=True).start()
            time.sleep(0.2)
        updates.clear()
        frames.clear()
        click(fold)
        time.sleep(0.8)
        live["on"] = False
        got["opened"], got["updates"], got["top"] = set(sp.open_folds), list(updates), top
        got["frames"] = list(frames)
        got["height"] = sp.folds["developer"][1]

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "bar_note_shown": True})
    return got


def test_window_fold_opens_and_only_its_area_reaches_the_screen(monkeypatch, tmp_path):
    got = _run(monkeypatch, tmp_path, enabled=True)
    assert not got["overflows"], "the About page scrolls in the test window: the motion would be at once"
    assert got["opened"] == {"developer"} and got["height"] > 0
    rects = [pygame.Rect(r) for _t, u in got["updates"] for r in (u if isinstance(u, list) else [u])]
    assert len(got["updates"]) >= 8  # it played (~60 a second for ~0.3 s), drawn on its own
    content = got["content"]
    arrow_row_top = got["top"] - round(40)  # (the fold's own row: its arrow's box)
    for r in rects:  # nothing outside the content column, nothing above the fold's row
        assert content.contains(r) or r.w < 30, r
        assert r.top >= arrow_row_top, r


def test_window_fold_moves_while_the_connection_details_change(monkeypatch, tmp_path):
    """The phone check found it never moved: the About page's connection details (frame rate, battery) change all
    the time, so the panel was never redrawn for the fold alone."""
    got = _run(monkeypatch, tmp_path, enabled=True, busy=True)
    assert got["opened"] == {"developer"}
    assert len(got["frames"]) >= 8 and got["frames"][-1] - got["frames"][0] > 0.15, got["frames"]


def test_window_fold_opens_at_once_with_animations_off(monkeypatch, tmp_path):
    got = _run(monkeypatch, tmp_path, enabled=False)
    assert got["opened"] == {"developer"}
    assert got["frames"] == [] and len(got["updates"]) <= 2  # no motion (a hover fade off too)
