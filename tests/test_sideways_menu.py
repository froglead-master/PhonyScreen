"""The "⋯" menu fits the phone's picture at every size (v0.8.3, known issue #318): on a sideways phone it was cut off,
with the row that turns the picture back."""

import time

import pygame
import pytest

from phonyscreen import chrome, minimize, sizing, style, viewer, winwindow
from phonyscreen.placement import screen_radius
from tests.test_overlays import FakeMirror, run_window

PHONE = (1216, 2656, 1206, 2622)  # decoded, visible (iPhone 17)
SCALES = {1.0: 1040, 1.25: 1300, 1.5: 1464, 1.75: 1540, 2.0: 2080}  # Windows' scaling -> a monitor's room at it
SIZES = ("smallest", "small", "medium", "large")


def states():
    """Every state the menu can be drawn in. (Made for each test, never kept: test_pill_catch.py finds the window's own
    BarState by looking through memory for the only one.)"""
    return [chrome.BarState(menu_on=True, turn=turn, recording=rec, keys=keys)
            for turn in (0, 90, 270) for rec in (False, True) for keys in ("both", "fkeys")]


@pytest.fixture(autouse=True)
def pg():
    pygame.init()
    style.reset()
    yield
    pygame.quit()
    style.reset()


def layout(ui, size, sideways):
    avail = sizing.available(SCALES[ui], chrome.sizing_room(ui), 15)
    h = sizing.min_height(ui) if size == "smallest" else sizing.preset_heights(PHONE[3], avail)[size][0]
    _w, _h, vw, vh, _area = sizing.plan(*PHONE, h)
    disp = (vh, vw) if sideways else (vw, vh)
    return chrome.compute(disp, viewer.bezel_width(*disp), ui)


def _every():
    for ui in SCALES:
        for size in SIZES:
            for sideways in (True, False):
                yield pytest.param(ui, size, sideways, id=f"{ui}-{size}-{'sideways' if sideways else 'upright'}")


EVERY = list(_every())


def ends(plan, keys):
    """Where the words of these rows end, in window px."""
    return {k: plan.rows[k].x + plan.text_x + style.text(plan.labels[k], plan.font, (255, 255, 255)).get_width() for k in keys}


@pytest.mark.parametrize("ui,size,sideways", EVERY)
def test_every_row_is_in_reach(ui, size, sideways):
    lay = layout(ui, size, sideways)
    for st in states():
        plan = chrome.menu_plan(lay, st)
        where = (ui, size, sideways, st.turn, st.recording, st.keys)
        assert lay.screen.contains(plan.box), where
        assert list(plan.rows) == [k for k, _l, _i in chrome.menu_items(st, chrome.missing(lay))], where  # none left out
        rows = list(plan.rows.items())
        for i, (key, r) in enumerate(rows):
            assert plan.box.contains(r) and r.h >= round(chrome.MENU_ROW_MIN * ui), (key, where)
            assert not any(r.colliderect(o) for _k, o in rows[i + 1:]), (key, where)
            for at in (r.center, r.topleft, (r.right - 1, r.bottom - 1)):
                assert chrome.menu_hit(lay, st, at) == key, (key, where)
        # nothing cut off by the window's rounded corners (the box's own corners are round too)
        rad, own, s = screen_radius(*lay.disp), chrome.px(12, ui), lay.screen
        cx, cy = s.right - rad, s.top + rad
        bx, by = plan.box.right - own, plan.box.top + own
        if bx > cx and by < cy:
            assert ((bx - cx) ** 2 + (by - cy) ** 2) ** 0.5 + own <= rad + lay.bz, where
            if sideways and size != "smallest" and plan.rows["screenshot"].x != plan.rows["apps"].x:
                assert ((bx - cx) ** 2 + (by - cy) ** 2) ** 0.5 + own <= rad + 1.5, where  # nor over the phone's frame


@pytest.mark.parametrize("ui,size,sideways", EVERY)
def test_the_words_stay_in_their_row(ui, size, sideways):
    lay = layout(ui, size, sideways)
    for st in states():
        plan = chrome.menu_plan(lay, st)
        full = {k: label for k, label, _i in chrome.menu_items(st, chrome.missing(lay))}
        side = chrome.px(chrome.MENU_SIDE, ui)
        for key, end in ends(plan, plan.rows).items():
            assert end <= plan.rows[key].right and end <= plan.box.right - side, (key, ui, size, sideways, st.turn, st.keys)
            # at most its key is left out; Volume's row is its slider, on the narrowest phone without the word
            assert plan.labels[key] in (full[key], full[key].split("  ·  ")[0]) or (key == "volume" and plan.track is not None)
        if sideways or size in ("medium", "large"):
            assert plan.labels == full, (ui, size, sideways)


@pytest.mark.parametrize("ui,size", [(ui, size) for ui in SCALES for size in SIZES])
def test_two_columns_have_the_same_margin_on_both_sides(ui, size):
    """Owner 2026-12-22: the longest words on the right end as far from the edge as the icons start on the left."""
    lay = layout(ui, size, True)
    two = 0
    for st in states():
        plan = chrome.menu_plan(lay, st)
        right = [k for k in plan.rows if k not in chrome.MENU_LEFT]
        if plan.rows["screenshot"].x == plan.rows["apps"].x:
            continue  # one column fits
        two += 1
        assert plan.dividers == [] and not set(plan.rows) & {"photos", "settings", "rotate"}  # sideways all are on the bar
        icon = max(12, round(chrome.MENU_ICON * ui))
        left_margin = plan.rows["apps"].x + plan.icon_x - icon / 2 - plan.box.x
        right_margin = plan.box.right - max(ends(plan, right).values())
        assert abs(left_margin - right_margin) <= 1 and abs(left_margin - chrome.MENU_SIDE * ui) <= 1, (ui, size, st.keys)
        assert plan.rows["screenshot"].y == plan.rows["apps"].y  # both start at the top
    if size in ("smallest", "small"):
        assert two == len(states())


@pytest.mark.parametrize("ui", [1.1, 1.35, 1.6, 2.25, 2.5, 3.0])
def test_any_scaling_keeps_every_row_in_reach(ui):
    """Windows also takes a scaling of one's own; and an iPhone model's shape or a font can make the words wider."""
    h = sizing.min_height(ui)
    _w, _h, vw, vh, _area = sizing.plan(*PHONE, h)
    for disp in ((vh, vw), (vw, vh), (round(vh * 0.8), vw)):
        lay = chrome.compute(disp, viewer.bezel_width(*disp), ui)
        for st in states():
            plan = chrome.menu_plan(lay, st)
            assert lay.screen.contains(plan.box) and all(plan.box.contains(r) for r in plan.rows.values()), (ui, disp)
            assert min(r.h for r in plan.rows.values()) >= round(chrome.MENU_ROW_MIN * ui) - 1, (ui, disp)
            assert all(end <= plan.box.right for end in ends(plan, plan.rows).values()), (ui, disp)


def test_where_it_fits_it_stays_as_it_was():
    lay = layout(1.0, "large", False)
    plan = chrome.menu_plan(lay, chrome.BarState())
    assert plan.box.w == 220 and {r.h for r in plan.rows.values()} == {36} and plan.font == 13
    assert len({r.x for r in plan.rows.values()}) == 1 and plan.dividers == ["screenshot"]


def test_turned_and_turned_back_through_the_menu(monkeypatch, tmp_path):
    """The real window on the smallest phone: "⋯" > Rotate (no room for it on the bar), then twice Rotate on the
    sideways bar (right, left, upright), each clicked where it's drawn."""
    class Small(FakeMirror):
        def __init__(self):
            super().__init__()
            w, h, pad = 166, 360, 192
            self.slot = (bytes(pad * h * 3), pad, h, w, h, time.perf_counter(), 1)
            self.target_height = h

    monkeypatch.setattr("tests.test_overlays.FakeMirror", Small)
    monkeypatch.setattr(minimize.Minimizer, "begin_morph", lambda self, *a, **k: False)
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    seen = {"turn": 0}
    real_plan, real_rects = chrome.menu_plan, chrome.bar_rects

    def plan(lay, st):
        out = real_plan(lay, st)
        seen.update(plan=out, screen=lay.screen, plan_turn=st.turn)
        return out

    def rects(lay, st):
        out = real_rects(lay, st)
        seen.update(more=out["more"].center, turn=st.turn, sideways=lay.disp[0] > lay.disp[1],
                    rotate=out["rotate"].center if "rotate" in out else None)
        return out

    monkeypatch.setattr(chrome, "menu_plan", plan)
    monkeypatch.setattr(chrome, "bar_rects", rects)

    def until(cond):
        end = time.time() + 5
        while time.time() < end and not cond():
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
            time.sleep(0.05)
        assert cond(), seen

    def click(pos):
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))

    def choose(key, turn):
        seen.pop("plan", None)
        click(seen["more"])
        until(lambda: "plan" in seen and seen["plan_turn"] == seen["turn"])
        time.sleep(0.2)
        assert seen["screen"].contains(seen["plan"].rows[key]), (key, seen)
        click(seen["plan"].rows[key].center)
        until(lambda: seen["turn"] == turn)
        time.sleep(0.2)

    def script(_mirror):
        until(lambda: "more" in seen)
        assert seen["rotate"] is None
        choose("rotate", 90)
        assert seen["sideways"]
        for turn in (270, 0):
            click(seen["rotate"])
            until(lambda: seen["turn"] == turn)
            time.sleep(0.2)
        assert not seen["sideways"] and seen["rotate"] is None

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True, "bar_note_shown": True})
