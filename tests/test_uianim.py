"""The controls' motion (roadmap 10b, 2026-12-18): the spring keeps its position and speed when retargeted, lands
within its time, and is instant with Windows' Animation effects off; a switch stretches while pressed, changes on
release (anywhere, as the iPhone's), follows a sideways drag, and is drawn alone while it moves."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import chrome, panel, style, uianim, viewer  # noqa: E402


def test_spring_moves_to_its_target_and_rests():
    s = uianim.Spring(0.0)
    s.to(1.0, 0.0)
    assert s.value(0.0) == pytest.approx(0.0)
    xs = [s.value(t / 100) for t in range(0, 61)]
    assert xs[5] < xs[10] < xs[15]  # on its way
    assert max(xs) < 1.02  # ~1.5 % overshoot at most
    assert s.settled(0.6) and s.value(0.6) == 1.0
    assert not s.settled(0.1)


def test_spring_rest_time_suits_a_small_control():
    s = uianim.Spring(0.0)
    s.to(1.0, 0.0)
    rest = next(t / 1000 for t in range(1000) if s.settled(t / 1000))
    assert 0.2 < rest < 0.5  # an iOS switch takes about a quarter to a third of a second


def test_retarget_keeps_position_and_speed():
    s = uianim.Spring(0.0)
    s.to(1.0, 0.0)
    x, v = s.value(0.08), s.velocity(0.08)
    assert v > 1.0  # well under way
    s.to(0.0, 0.08)  # clicked again mid-glide
    assert s.value(0.08) == pytest.approx(x)  # never a jump ...
    assert s.velocity(0.08) == pytest.approx(v)  # ... nor a sudden stop: it turns round
    assert s.value(0.1) > x  # still carried on a little before it comes back
    assert s.value(1.0) == 0.0


def test_animations_off_lands_at_once():
    s = uianim.Spring(0.0, enabled=lambda: False)
    s.to(1.0, 5.0)
    assert s.value(5.0) == 1.0 and s.settled(5.0)
    t = uianim.Toggle(False, enabled=lambda: False)
    t.press(0.0)
    t.follow(True, 0.0)
    assert not t.moving(0.0)
    assert t.shape(0.0, 63, 37, 24, 2)[2] == 1.0


def test_pressed_knob_stretches_toward_where_it_goes():
    off = uianim.Toggle(False)
    off.press(0.0)
    left, w, k, press = off.shape(0.5, 63, 37, 24, 2)
    assert press == 1.0
    assert left == 2 and w == pytest.approx(37 + 24 * uianim.STRETCH)  # wider, its left edge still: rightwards
    assert k == 0.0
    on = uianim.Toggle(True)
    on.press(0.0)
    left, w, _, _ = on.shape(0.5, 63, 37, 24, 2)
    assert left + w == pytest.approx(61)  # its right edge stays: it grows leftwards
    on.release(0.5)
    on.follow(False, 0.5)
    assert on.shape(2.0, 63, 37, 24, 2) == (2, 37, 0.0, 0.0)  # its own size again, off, not pressed


def test_knob_dragged_sideways_goes_to_that_side():
    t = uianim.Toggle(False)
    t.press(0.0)
    t.drag(0.3, False, 0.05)  # within the slop: nothing yet
    assert t.pos.target == 0.0 and t.side is None
    t.drag(0.8, True, 0.1)  # past the middle: on
    assert t.pos.target == 1.0 and t.side is True
    t.follow(False, 0.15)  # (a redraw meanwhile doesn't pull it back)
    assert t.pos.target == 1.0
    t.drag(0.2, True, 0.2)  # and back
    assert t.pos.target == 0.0
    assert t.release(0.3) is False and t.side is None


def test_press_on_the_label_only_glides():
    t = uianim.Toggle(False)
    t.press(0.0, on_knob=False)
    t.drag(0.9, True, 0.1)  # (only a press on the knob drags it)
    assert t.shape(0.5, 63, 37, 24, 2)[1] == 37 and t.shape(0.5, 63, 37, 24, 2)[3] == 0.0
    assert t.pos.target == 0.0 and t.release(0.6) is None


def test_track_colour_follows_the_knob():
    t = uianim.Toggle(False)
    t.follow(True, 0.0)
    ks = [t.shape(x / 100, 63, 37, 24, 2)[2] for x in range(0, 60, 5)]
    assert ks[0] == 0.0 and ks[-1] == 1.0 and 0.0 < ks[3] < 1.0
    assert uianim.mix((0, 0, 0), (100, 200, 50), 0.5) == (50, 100, 25)


@pytest.mark.parametrize("ui", [1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5])
def test_switch_keeps_the_iphones_shape_and_its_words_size(ui):
    """At every Windows scale: the iPhone's proportions, 22 px next to 14 px words at 100 % (owner's pick B), and
    the switch never drifts against its words (both from the words' own px size, not rounded apart)."""
    t = panel.switch_rect(0, 0, 0, ui)
    fs = panel.text_px(ui)
    assert t.h / fs == pytest.approx(22 / 14, rel=0.015)
    assert t.w / t.h == pytest.approx(63 / 28, abs=0.04)
    kh, kw, inset = panel._knob(t)
    assert kw / kh == pytest.approx(37 / 24, abs=0.06) and inset == pytest.approx(t.h / 14, abs=1.0)  # (a whole px, even above and below)
    line_mid = max(1, round(6 * ui)) + fs * 0.65  # the row's first line of words
    assert abs(t.centery - line_mid) <= 1


def test_switch_at_100_percent_is_22_px():
    assert panel.switch_rect(0, 0, 0, 1.0).size == (50, 22) and panel.text_px(1.0) == 14


# -- the switch in the settings panel ---------------------------------------------------------------------
@pytest.fixture
def page():
    style.init_pygame()
    style.reset()
    style.set_theme("dark")
    clock = [0.0]
    sp = panel.SettingsPanel(page="Sound", clock=lambda: clock[0])
    settings = dict(viewer.DEFAULT_SETTINGS)
    lay = chrome.compute((420, 912), 15, 1.0, panel_open=True)
    surf = pygame.Surface(lay.size, pygame.SRCALPHA)

    def draw() -> None:
        sp.draw(surf, lay.panel, 1.0, settings, {"connected": True, "status_short": "Connected"})

    draw()
    yield sp, settings, clock, draw, surf
    style.reset()


def test_switch_changes_on_release_over_it(page):
    sp, settings, clock, draw, surf = page
    knob = sp._switches["sound"][0].center
    assert sp.press(knob) == []
    assert sp.pressing == "toggle:sound" and sp.anims["sound"].stretch.target == 1.0
    clock[0] = 0.1
    assert sp.release_press(knob) == [("toggle", "sound")]
    assert sp.pressing is None


def test_switch_dragged_off_and_let_go_still_flips(page):
    sp, settings, clock, draw, surf = page  # as the iPhone's (iOS 27, measured 2026-12-18)
    knob = sp._switches["sound"][0].center
    sp.press(knob)
    sp.motion((knob[0], knob[1] + 200), held=True)  # straight down, far off the row
    assert sp.release_press((knob[0], knob[1] + 200)) == [("toggle", "sound")]


def test_switch_dragged_sideways_takes_that_side(page):
    sp, settings, clock, draw, surf = page
    t = sp._switches["sound"][0]
    assert settings["sound"]  # on: the knob at the right
    sp.press((t.right - 10, t.centery))
    sp.motion((t.x + 5, t.centery), held=True)  # dragged to the left: off
    assert sp.anims["sound"].pos.target == 0.0
    assert sp.release_press((t.x + 5, t.centery)) == [("toggle", "sound")]
    sp.press((t.right - 10, t.centery))
    sp.motion((t.x + 5, t.centery), held=True)
    sp.motion((t.right - 4, t.centery), held=True)  # and back to the right: where it was
    assert sp.release_press((t.right - 4, t.centery)) == []
    assert sp.anims["sound"].pos.target == 1.0


def test_label_click_toggles_without_stretch(page):
    sp, settings, clock, draw, surf = page
    row = sp._hits["toggle:sound"]
    words = (row.x + 10, row.centery)
    sp.press(words)
    assert sp.anims["sound"].stretch.target == 0.0
    assert sp.release_press(words) == [("toggle", "sound")]


def test_switch_glides_alone_then_rests(page):
    sp, settings, clock, draw, surf = page
    knob = sp._switches["sound"][0].center
    sp.press(knob)
    sp.release_press(knob)
    settings["sound"] = not settings["sound"]  # (the viewer's toggle)
    clock[0] = 0.05
    draw()  # the panel drawn with the new state: the knob starts its glide there
    assert sp.animating(0.05)
    rects = sp.draw_live(surf, 0.05, force=False)
    assert len(rects) == 1 and rects[0].contains(sp._switches["sound"][0])
    assert rects[0].w < 70 and rects[0].h < 40  # only the switch goes to the screen
    assert not sp.animating(1.0)
    assert sp.draw_live(surf, 1.0, force=False)  # drawn a last time at rest ...
    assert not sp.anims  # ... and forgotten
    assert sp.draw_live(surf, 1.1, force=False) == []


def test_held_switch_stays_while_held(page):
    sp, settings, clock, draw, surf = page
    sp.press(sp._switches["sound"][0].center)
    assert sp.draw_live(surf, 2.0, force=False) == []  # held still: nothing new to draw
    assert "sound" in sp.anims
    assert len(sp.draw_live(surf, 2.0)) == 1  # a full redraw still shows it stretched


def test_switch_in_motion_follows_a_move_to_another_monitors_scale(page):
    """Dragged to a monitor with other scaling mid-glide (the viewer redraws the panel at the new ``ui``): the
    moving switch is drawn at its new size and place, its motion carrying on (it's kept in 0..1, not in px)."""
    sp, settings, clock, draw, surf = page
    knob = sp._switches["sound"][0].center
    sp.press(knob)
    sp.release_press(knob)
    settings["sound"] = not settings["sound"]
    clock[0] = 0.05
    draw()
    assert sp.animating(0.1)
    lay = chrome.compute((420, 912), 15, 1.5, panel_open=True)
    big = pygame.Surface(lay.size, pygame.SRCALPHA)
    sp.draw(big, lay.panel, 1.5, settings, {"connected": True, "status_short": "Connected"})
    t, _on, _area, ui = sp._switches["sound"]
    assert ui == 1.5 and t.size == panel.switch_rect(0, 0, 0, 1.5).size
    assert sp.animating(0.1)  # still gliding
    rects = sp.draw_live(big, 0.1, force=False)
    assert rects and rects[0].contains(t)


def _knob_rows(surf: pygame.Surface, t: pygame.Rect) -> tuple[int, int]:
    """The rows the white knob covers inside the track (its fully white pixels)."""
    import numpy as np

    px = pygame.surfarray.array3d(surf.subsurface(t)).astype(int)  # (x, y, rgb)
    rows = np.nonzero((px.min(axis=2) > 240).any(axis=0))[0]
    return int(rows.min()), int(rows.max())


@pytest.mark.parametrize("ui", [1.0, 1.25, 1.5, 1.75, 2.0])
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_knob_only_moves_sideways(ui, theme):
    """Owner 2026-12-18 (#256): the knob moved up on the press and down at the end of the glide. Every frame of a
    press, a sideways drag, a release and the glide: the knob's top, bottom and middle stay where they are at rest,
    level with the track's middle."""
    # (checked against the code before the fix: it failed at every scale in both themes)
    style.init_pygame()
    style.set_theme(theme)
    t = panel.switch_rect(20, 20, 200, ui)
    surf = pygame.Surface((260, 120))
    rest = None
    for on in (False, True):
        surf.fill((128, 128, 128))  # (not the panel: the light one would count as white)
        panel.draw_switch(surf, t, ui, on)
        top, bottom = _knob_rows(surf, t)
        assert abs((top + bottom) / 2 - (t.h - 1) / 2) <= 0.5  # level with the track's middle
        rest = rest or (top, bottom)
        assert (top, bottom) == rest
    anim = uianim.Toggle(False)
    frames = [i / 120 for i in range(0, 121)]  # 1 s at 120 fps
    anim.press(0.0)
    for now in frames:
        if now == 0.25:
            anim.drag(0.9, True, now)  # dragged to the other side ...
        if now == 0.4:
            anim.drag(0.1, True, now)  # ... and back
        if now == 0.5:
            anim.release(now)
            anim.follow(True, now)  # (the setting flipped: the glide)
        surf.fill((128, 128, 128))  # (not the panel: the light one would count as white)
        panel.draw_switch(surf, t, ui, now >= 0.5, anim, now)
        assert _knob_rows(surf, t) == rest, (ui, theme, now)
    style.set_theme("dark")
