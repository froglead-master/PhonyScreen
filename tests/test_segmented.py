"""Segmented choices (roadmap 10b, 2026-12-18): Settings' choices and the Photos tabs share one drawing in the
iPhone's look, sized from their words at every scale; the thumb glides sideways only (its top and height never
change), a choice changes on release over its track, and the words not selected are softer."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import numpy as np  # noqa: E402
import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import chrome, panel, photopanel, segmented, style, viewer  # noqa: E402

SCALES = (1.0, 1.25, 1.5, 1.75, 2.0)
WORDS = ["Small", "Medium", "Large", "Actual"]


@pytest.fixture(autouse=True)
def _fonts():
    style.init_pygame()
    style.reset()
    style.set_theme("dark")
    yield
    style.set_theme("dark")
    style.reset()


@pytest.mark.parametrize("ui", SCALES + (2.25, 2.5))
def test_bar_keeps_its_size_against_its_words(ui):
    """26 px next to 12 px words at 100 % (owner's pick B), the same proportion at every scale."""
    h, fs = segmented.bar_height(ui), segmented.label_px(ui)
    assert h / fs == pytest.approx(26 / 12, rel=0.04)
    i = segmented.inset(h)
    assert i >= 2 and h - 2 * i > fs  # a whole px, the same above and below the thumb, room for the words


def test_bar_at_100_percent_is_26_px():
    assert segmented.bar_height(1.0) == 26 and segmented.label_px(1.0) == 12


def test_glide_slides_and_changes_width_keeping_its_top():
    bar = pygame.Rect(10, 20, 300, 26)
    rects = segmented.segment_rects(bar, WORDS, 1.0)
    g = segmented.Glide(*segmented.fractions(bar, rects[0]))
    g.to(*segmented.fractions(bar, rects[2]), 0.0)
    tops = set()
    for i in range(0, 80):
        t = g.thumb(bar, i / 120)
        tops.add((t.y, t.h))
    assert tops == {(bar.y + segmented.inset(26), 26 - 2 * segmented.inset(26))}  # sideways only
    end = g.thumb(bar, 2.0)
    assert (end.x, end.w) == (rects[2].x, rects[2].w)  # landed on the new segment, at its width
    g.to(*segmented.fractions(bar, rects[0]), 2.0)
    mid = g.thumb(bar, 2.08)
    assert rects[0].x < mid.x < rects[2].x  # on its way back


def test_glide_retargets_without_a_jump():
    bar = pygame.Rect(0, 0, 300, 26)
    rects = segmented.segment_rects(bar, WORDS, 1.0)
    g = segmented.Glide(*segmented.fractions(bar, rects[0]))
    g.to(*segmented.fractions(bar, rects[3]), 0.0)
    before = g.thumb(bar, 0.07)
    g.to(*segmented.fractions(bar, rects[1]), 0.07)  # another click mid-glide
    assert abs(g.thumb(bar, 0.07).x - before.x) <= 1


def test_animations_off_lands_at_once():
    bar = pygame.Rect(0, 0, 300, 26)
    rects = segmented.segment_rects(bar, WORDS, 1.0)
    g = segmented.Glide(*segmented.fractions(bar, rects[0]), enabled=lambda: False)
    g.to(*segmented.fractions(bar, rects[2]), 0.0)
    assert not g.moving(0.0) and g.thumb(bar, 0.0).x == rects[2].x


def _thumb_rows(surf: pygame.Surface, bar: pygame.Rect) -> tuple[int, int]:
    """The rows the thumb's own colour covers inside the track (between the words: the track's ends)."""
    px = pygame.surfarray.array3d(surf.subsurface(bar)).astype(int)  # (x, y, rgb)
    want = np.array(style.SEG_THUMB[:3])
    rows = np.nonzero((np.abs(px - want).max(axis=2) <= 2).any(axis=0))[0]
    return int(rows.min()), int(rows.max())


@pytest.mark.parametrize("ui", SCALES)
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_thumb_only_moves_sideways(ui, theme):
    """Every frame of a press, the glide to another segment, a second click mid-glide and the settle: the thumb's
    top and bottom stay where they are at rest (owner: the switch's knob once bobbed up and down)."""
    style.set_theme(theme)
    bar = pygame.Rect(20, 20, round(320 * ui), segmented.bar_height(ui))
    rects = segmented.segment_rects(bar, WORDS, ui)
    surf = pygame.Surface((bar.right + 20, bar.bottom + 20))
    surf.fill((128, 128, 128))
    segmented.draw(surf, bar, WORDS, ui, rects[1])
    rest = _thumb_rows(surf, bar)
    assert abs((rest[0] + rest[1]) / 2 - (bar.h - 1) / 2) <= 0.5  # level with the track's middle
    g = segmented.Glide(*segmented.fractions(bar, rects[1]))
    g.pressed = 3
    for i in range(0, 121):  # 1 s at 120 fps
        now = i / 120
        if i == 10:
            g.pressed = None
            g.to(*segmented.fractions(bar, rects[3]), now)
        if i == 25:
            g.to(*segmented.fractions(bar, rects[0]), now)
        surf.fill((128, 128, 128))
        segmented.draw(surf, bar, WORDS, ui, g.thumb(bar, now), pressed=g.pressed)
        assert _thumb_rows(surf, bar) == rest, (ui, theme, now)


def test_words_under_the_thumb_are_text_the_others_softer():
    bar = pygame.Rect(0, 0, 300, 26)
    rects = segmented.segment_rects(bar, WORDS, 1.0)
    seen = []
    real = style.text

    def spy(text, size, color, weight="regular"):
        seen.append((text, tuple(color)))
        return real(text, size, color, weight)

    style.text = spy
    segmented._word.cache_clear()  # (words are kept once drawn)
    try:
        segmented.draw(pygame.Surface((320, 40)), bar, WORDS, 1.0, rects[1])
    finally:
        style.text = real
    colors = dict(seen)
    assert colors["Medium"] == style.TEXT
    assert colors["Small"] == colors["Large"] == colors["Actual"] == style.TEXT_SOFT


# -- in the settings panel and the Photos panel ---------------------------------------------------------------
@pytest.fixture
def general():
    clock = [0.0]
    sp = panel.SettingsPanel(page="General", clock=lambda: clock[0])
    settings = dict(viewer.DEFAULT_SETTINGS)
    lay = chrome.compute((420, 912), 15, 1.0, panel_open=True)
    surf = pygame.Surface(lay.size, pygame.SRCALPHA)

    def draw() -> None:
        sp.draw(surf, lay.panel, 1.0, settings, {"connected": True, "status_short": "Connected"})

    draw()
    return sp, settings, clock, draw, surf


def test_choice_changes_on_release_over_its_track(general):
    sp, settings, clock, draw, surf = general
    dark = sp._hits["seg:theme:dark"]
    assert sp.press(dark.center) == []
    assert sp.glides["theme"].pressed == 1  # its words dim while held
    light = sp._hits["seg:theme:light"]
    sp.motion(light.center, held=True)  # slid to another segment of the same track
    assert sp.glides["theme"].pressed == 2
    assert sp.release_press(light.center) == [("set", "theme", "light")]


def test_choice_dragged_off_and_let_go_changes_nothing(general):
    sp, settings, clock, draw, surf = general
    dark = sp._hits["seg:theme:dark"]
    sp.press(dark.center)
    sp.motion((dark.centerx, dark.centery + 120), held=True)
    assert sp.glides["theme"].pressed is None
    assert sp.release_press((dark.centerx, dark.centery + 120)) == []


def test_choice_glides_alone_then_rests(general):
    sp, settings, clock, draw, surf = general
    light = sp._hits["seg:theme:light"]
    sp.press(light.center)
    sp.release_press(light.center)
    settings["theme"] = "light"  # (the viewer's set)
    clock[0] = 0.02
    draw()
    assert sp.animating(0.05)
    rects = sp.draw_live(surf, 0.05, force=False)
    bar = sp._bars["theme"][0]
    assert len(rects) == 1 and rects[0].contains(bar) and rects[0].h < bar.h + 20  # only the track to the screen
    assert not sp.animating(1.5)
    assert sp.draw_live(surf, 1.5, force=False)  # a last time at rest ...
    assert "theme" not in sp.glides  # ... then forgotten


def test_photos_tab_changes_on_release_and_glides():
    style.set_theme("light")  # (the owner's case: "All" nearly invisible in the light theme)
    clock = [0.0]
    pp = photopanel.PhotoPanel(clock=lambda: clock[0])
    lay = chrome.compute((420, 912), 15, 1.0, panel_open=True)
    surf = pygame.Surface(lay.size, pygame.SRCALPHA)
    info = {"connected": True, "tick": 0}
    pp.draw(surf, lay.panel, 1.0, None, None, info)
    shots = pp._hits["tab:screenshots"]
    assert shots.h == segmented.bar_height(1.0)  # the whole track's height is the target
    assert pp.press(shots.center) == [] and pp.tab == "all"
    assert pp.release_tab((shots.centerx, shots.centery + 200)) is False and pp.tab == "all"  # dragged off
    pp.press(shots.center)
    assert pp.release_tab(shots.center) is True and pp.tab == "screenshots"
    pp.draw(surf, lay.panel, 1.0, None, None, info)
    assert pp.animating(0.05)
    assert pp.draw_live(surf, 0.05, force=False)
    assert not pp.animating(1.5)


@pytest.mark.parametrize("ui", SCALES)
def test_thumb_never_leaves_its_track(ui):
    """The spring overshoots a little at the far end: the thumb stays inside the track's inset all the same."""
    bar = pygame.Rect(0, 0, round(330 * ui), segmented.bar_height(ui))
    rects = segmented.segment_rects(bar, WORDS, ui)
    i = segmented.inset(bar.h)
    for a, b in ((0, 3), (3, 0)):
        g = segmented.Glide(*segmented.fractions(bar, rects[a]))
        g.to(*segmented.fractions(bar, rects[b]), 0.0)
        for k in range(0, 121):
            t = g.thumb(bar, k / 120)
            assert bar.x + i <= t.left and t.right <= bar.right - i, (ui, a, b, k)


@pytest.mark.parametrize("ui", SCALES)
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_dragged_thumb_follows_the_pointer_sideways_and_applies_only_on_release(ui, theme):
    """Owner 2026-12-18 ("drag the pill"): pressed on Theme's track and dragged across every segment and back, the
    thumb glides to the segment under the pointer, segment by segment, its top and bottom the same in every frame;
    nothing is set while dragging. Dragged off the track it glides back to the current choice, and letting go there
    sets nothing. Let go on another segment: that one, once."""
    style.set_theme(theme)
    clock = [0.0]
    sp = panel.SettingsPanel(page="General", clock=lambda: clock[0])
    settings = dict(viewer.DEFAULT_SETTINGS, theme="system")
    lay = chrome.compute((420, 912), 15, ui, panel_open=True)
    surf = pygame.Surface(lay.size)
    surf.fill((128, 128, 128))
    info = {"connected": True, "status_short": "Connected"}
    sp.draw(surf, lay.panel, ui, settings, info)
    bar, texts, _on, _keys, _ui, _area = sp._bars["theme"]
    rects = segmented.segment_rects(bar, texts, ui)
    surf.fill((128, 128, 128))
    sp.draw_live(surf, 0.0)  # (no glide yet: nothing drawn)
    sp.draw(surf, lay.panel, ui, settings, info)
    rest = _thumb_rows(surf, bar)

    def frames(n: int) -> None:
        for _ in range(n):
            clock[0] += 1 / 120
            sp.draw_live(surf, clock[0])
            assert _thumb_rows(surf, bar) == rest, (ui, theme, clock[0])

    def thumb_on(k: int) -> bool:
        t = sp.glides["theme"].thumb(bar, clock[0])
        return abs(t.x - rects[k].x) <= 1 and abs(t.w - rects[k].w) <= 1

    assert sp.press(rects[0].center) == []
    for k in [0, 1, 2, 1, 0, 2]:  # across every segment and back, then a jump
        for step in range(1, 4):  # (a few motion events on the way)
            x = rects[k].centerx + (step - 3) * 2
            assert sp.motion((x, rects[k].centery), held=True) == []  # nothing set while dragging
            frames(4)
        frames(80)
        assert thumb_on(k), (k, ui, theme)
    assert sp.release_press(rects[2].center) == [("set", "theme", "light")]  # applied once, on release

    sp.press(rects[0].center)
    sp.motion(rects[1].center, held=True)
    frames(30)
    sp.motion((rects[1].centerx, bar.bottom + 3 * bar.h), held=True)  # off the track
    frames(80)
    assert thumb_on(0)  # back on the current choice
    assert sp.release_press((rects[1].centerx, bar.bottom + 3 * bar.h)) == []


def test_photos_tab_thumb_follows_a_drag_and_applies_on_release():
    clock = [0.0]
    pp = photopanel.PhotoPanel(clock=lambda: clock[0])
    lay = chrome.compute((420, 912), 15, 1.0, panel_open=True)
    surf = pygame.Surface(lay.size, pygame.SRCALPHA)
    pp.draw(surf, lay.panel, 1.0, None, None, {"connected": True, "tick": 0})
    bar, texts, keys, ui, _area = pp._tab_bar
    rects = segmented.segment_rects(bar, texts, ui)
    pp.press(rects[0].center)
    pp.motion(rects[2].center, held=True, ui=1.0)
    assert pp.tab == "all"  # nothing shown while dragging
    t = pp.tab_glide.thumb(bar, 2.0)
    assert abs(t.x - rects[2].x) <= 1
    assert pp.release_tab((rects[2].centerx + 3, rects[2].centery)) is True and pp.tab == "screenshots"
    pp.draw(surf, lay.panel, 1.0, None, None, {"connected": True, "tick": 0})
    clock[0] = 3.0
    pp.press(rects[2].center)
    pp.motion(rects[0].center, held=True, ui=1.0)
    pp.motion((rects[0].centerx, bar.bottom + 60), held=True, ui=1.0)  # off the tabs: back to Screenshots
    assert abs(pp.tab_glide.thumb(bar, 5.0).x - rects[2].x) <= 1
    assert pp.release_tab((rects[0].centerx, bar.bottom + 60)) is False and pp.tab == "screenshots"


def test_held_still_the_thumb_settles_and_nothing_is_drawn(general):
    """Owner 2026-12-18: with the button held and the pointer still, the thumb comes to rest and no frame is drawn
    (the loop's fast path draws only what moves; ``animating`` lets the window wait)."""
    sp, settings, clock, draw, surf = general
    rects = segmented.segment_rects(sp._bars["theme"][0], sp._bars["theme"][1], 1.0)
    sp.press(rects[0].center)
    sp.motion(rects[2].center, held=True)  # dragged to Light, then held there
    assert sp.animating(0.1)
    for i in range(200):  # 2 s of loop turns at 100 a second, nothing moving
        now = 1.0 + i / 100
        assert not sp.animating(now)
        assert sp.draw_live(surf, now, force=False) == []
    assert sp.pressing is not None and "theme" in sp.glides  # still held: nothing chosen, the thumb kept


def test_held_still_photos_tab_draws_nothing():
    clock = [0.0]
    pp = photopanel.PhotoPanel(clock=lambda: clock[0])
    lay = chrome.compute((420, 912), 15, 1.0, panel_open=True)
    surf = pygame.Surface(lay.size, pygame.SRCALPHA)
    pp.draw(surf, lay.panel, 1.0, None, None, {"connected": True, "tick": 0})
    bar, texts, _keys, ui, _area = pp._tab_bar
    rects = segmented.segment_rects(bar, texts, ui)
    pp.press(rects[0].center)
    pp.motion(rects[1].center, held=True, ui=1.0)
    for i in range(200):
        now = 1.0 + i / 100
        assert not pp.animating(now) and pp.draw_live(surf, now, force=False) == []
