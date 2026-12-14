"""Settings › Input's gesture tiles play their gesture while hovered (v0.7.3; tileanim.py)."""
import os
import sys
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import chrome, minimize, panel, style, tileanim, viewer  # noqa: E402
from tests.test_lab_smoke import H, W  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402
from tests.windowloop import wait_until  # noqa: E402


@pytest.fixture
def drawing():
    pygame.init()
    style.reset()
    pygame.display.set_mode((10, 10))
    yield
    pygame.quit()
    style.reset()


def diff(a, b):
    """Largest difference of any pixel's channels."""
    assert a.get_size() == b.get_size()
    import numpy as np

    pa = pygame.surfarray.pixels3d(a).astype(int)
    pb = pygame.surfarray.pixels3d(b).astype(int)
    aa = pygame.surfarray.pixels_alpha(a).astype(int)
    ab = pygame.surfarray.pixels_alpha(b).astype(int)
    return max(int(np.abs(pa - pb).max()), int(np.abs(aa - ab).max()))


def test_every_tile_has_a_clip(drawing):
    tiles = tileanim.all_tiles()
    assert len(tiles) == sum(len(hows) for *_x, hows in panel.ACTIONS) == 26
    for action, badge, frame, motion in tiles:
        sc = tileanim.scene(action, frame, motion)
        assert sc.back0 < sc.back1 < sc.length <= 4.0
        assert sc.length - sc.back1 >= 0.35  # a clear rest between two loops
        fr = list(tileanim.frames(sc, 52))
        assert len(fr) == round(sc.length * tileanim.FPS)
        assert fr[0].get_size() == (round(52 * sc.gw / 24), 52)
        rest = sc.draw(0.0, 52).render()
        assert diff(fr[-1], rest) <= 2, (action, motion)  # the loop ends where it starts: no jump
        assert max(diff(f, rest) for f in fr) > 40, (action, motion)  # and something moves


def test_the_rest_frame_is_the_still(drawing):
    """Hovering only adds the phone's content: the still's motion is all there at rest (phone tiles), and the
    mouse and touchpad tiles' stills are their rest frame (the phone beside the device)."""
    for action, badge, frame, motion in tileanim.all_tiles():
        still = tileanim.still(action, frame, motion, 52)
        if frame == "g_phone":
            assert still.get_size() == (52, 52)
            icon = style.icon(motion, 52, style.ACCENT)
            rest = tileanim.scene(action, frame, motion).draw(0.0, 52).render()
            # the still's accent pixels are in the rest frame, as strong
            ia = pygame.surfarray.pixels_alpha(icon).astype(int)
            rb = pygame.surfarray.pixels3d(rest)[:, :, 2].astype(int)
            mask = ia > 200
            assert mask.any() and float((rb[mask] > 180).mean()) > 0.9, (action, motion)
        else:
            assert still.get_width() >= still.get_height()  # the phone beside the mouse / touchpad
            assert diff(still, tileanim.scene(action, frame, motion).draw(0.0, 52).render()) == 0


def test_player_draws_on_a_worker_and_loops(drawing):
    p = tileanim.Player()
    key = tileanim.tile_key("Scroll", "g_pad", "p_scroll", "dev_touchpad", (77, 60), 1.0)
    r = pygame.Rect(10, 10, 77, 60)
    t0 = time.perf_counter()
    p.hover(key, r, r, t0)
    assert p.active
    wait_until(lambda: key in p._done, what="the frames drawn")
    n = len(p._done[key])
    assert p.frame(t0 + 0.05).get_size() == (77, 60)  # hovering in: a cross-fade from the still
    assert p.due(t0 + tileanim.HOVER_IN + 1 / tileanim.FPS)
    f1 = p.frame(t0 + tileanim.HOVER_IN + 0.51)
    assert f1 is p._done[key][int(0.5 * tileanim.FPS)]
    assert p.frame(t0 + tileanim.HOVER_IN + n / tileanim.FPS + 0.51) is f1  # it loops
    p.hover(None, None, None, t0 + 1)
    assert not p.active and not p.due(t0 + 2) and p.frame(t0 + 2) is None
    p.hover(key, r, r, t0 + 3)  # again: from memory, no new drawing
    assert p._building is None or p._building[0] != key


def test_no_animation_with_windows_animation_effects_off(drawing):
    p = tileanim.Player(enabled=lambda: False)
    key = tileanim.tile_key("Home", "g_phone", "t_home", "dev_touch", (77, 60), 1.0)
    p.hover(key, pygame.Rect(0, 0, 77, 60), pygame.Rect(0, 0, 77, 60), 0.0)
    assert not p.active and not p.due(1.0)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_window_plays_the_hovered_tile_and_only_updates_it(monkeypatch, tmp_path):
    panels = []

    class InputFirst(panel.SettingsPanel):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.page = "Input"
            panels.append(self)

    monkeypatch.setattr(viewer.setpanel, "SettingsPanel", InputFirst)
    monkeypatch.setattr(minimize, "animations_enabled", lambda: True)
    updates = []
    real_update = pygame.display.update
    monkeypatch.setattr(pygame.display, "update", lambda *a: (updates.append(a), real_update(*a)))
    got = {}

    def script(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        pos = chrome.bar_rects(lay, chrome.BarState())["settings"].center
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
            time.sleep(0.05)
        wait_until(lambda: panels and panels[-1]._tiles, what="Settings › Input drawn")
        sp = panels[-1]
        hk, (rect, _info) = next((k, v) for k, v in sp._tiles.items() if k in sp._hits)
        pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=rect.center, rel=(0, 0), buttons=(0, 0, 0),
                                             touch=False))
        time.sleep(1.0)
        got["tile"] = sp._hits[hk]
        got["updates"] = list(updates)

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True,
                                                    "bar_note_shown": True})
    tile_updates = [a for a in got["updates"] if a and a[0] == got["tile"]]
    assert len(tile_updates) >= 10  # it played, the tile alone going to the screen (~30 a second)
