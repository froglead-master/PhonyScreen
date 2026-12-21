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
    """Largest difference of any pixel's premultiplied channels (a see-through pixel's colour means nothing)."""
    assert a.get_size() == b.get_size()
    import numpy as np

    aa = pygame.surfarray.array_alpha(a).astype(int)
    ab = pygame.surfarray.array_alpha(b).astype(int)
    pa = pygame.surfarray.array3d(a).astype(int) * aa[..., None] // 255
    pb = pygame.surfarray.array3d(b).astype(int) * ab[..., None] // 255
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


def test_cross_fade_keeps_what_both_frames_share(drawing):
    """Review of #206: the old cross-fade dimmed unchanged pixels by a quarter at the midpoint (142 -> 121)."""
    a = pygame.Surface((20, 10), pygame.SRCALPHA)
    a.fill((142, 142, 142, 255))
    a.fill((0, 0, 0, 0), pygame.Rect(10, 0, 10, 10))  # right half: nothing in a
    b = a.copy()
    b.fill((10, 132, 255, 255), pygame.Rect(10, 0, 10, 10))  # right half: blue in b
    for k in (0.0, 0.25, 0.5, 0.75, 1.0):
        m = tileanim.blend(a, b, k)
        assert tuple(m.get_at((2, 5))) == (142, 142, 142, 255)  # shared: as it is, at every step
        c = m.get_at((15, 5))
        assert abs(c.a - 255 * k) <= 1 and (k == 0 or tuple(c)[:3] == (10, 132, 255))  # the new part fades in
    assert diff(tileanim.blend(a, b, 0.0), a) == 0 and diff(tileanim.blend(a, b, 1.0), b) == 0


def test_release_drops_the_frames(drawing):
    p = tileanim.Player()
    key = tileanim.tile_key("Home", "g_phone", "t_home", "dev_touch", (77, 60), 1.0)
    r = pygame.Rect(0, 0, 77, 60)
    p.hover(key, r, r, 0.0)
    wait_until(lambda: key in p._done, what="the frames drawn")
    p.release()
    assert not p.active and not p._done and p._building is None and p.frame(1.0) is None


def test_no_animation_with_windows_animation_effects_off(drawing):
    p = tileanim.Player(enabled=lambda: False)
    key = tileanim.tile_key("Home", "g_phone", "t_home", "dev_touch", (77, 60), 1.0)
    p.hover(key, pygame.Rect(0, 0, 77, 60), pygame.Rect(0, 0, 77, 60), 0.0)
    assert not p.active and not p.due(1.0)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("touch", [False, True])
def test_window_plays_the_hovered_tile_and_only_updates_it(monkeypatch, tmp_path, touch):
    panels, players = [], []

    class InputFirst(panel.SettingsPanel):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.page = "Input"
            panels.append(self)

    class Kept(tileanim.Player):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            players.append(self)

    monkeypatch.setattr(viewer.setpanel, "SettingsPanel", InputFirst)
    monkeypatch.setattr(viewer.tileanim, "Player", Kept)
    monkeypatch.setattr(minimize, "animations_enabled", lambda: True)
    updates, corners = [], []
    real_update = pygame.display.update

    def update(*a):
        updates.append(a)
        r = players[-1].rect if players else None
        # the tile's soft corner, as each of its frames leaves it (only the tile's own updates: a hover fade of
        # the panel can reach the screen before the first frame, with the corner one step lighter; roadmap 10f)
        if a and r is not None and a[0] == players[-1].clip:
            scr = pygame.display.get_surface()  # (the diagonal crosses the rounded corner's soft pixels)
            corners.append(tuple(tuple(scr.get_at((r.x + d, r.y + d))) for d in range(1, 8)))
        real_update(*a)

    monkeypatch.setattr(pygame.display, "update", update)
    got = {}

    def settings_button():
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        pos = chrome.bar_rects(lay, chrome.BarState())["settings"].center
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
            time.sleep(0.05)

    def script(mirror):
        settings_button()
        # (`_tiles` is made by the panel's first drawing)
        wait_until(lambda: panels and getattr(panels[-1], "_tiles", None), what="Settings › Input drawn")
        sp = panels[-1]
        hk, (rect, _info) = next((k, v) for k, v in sp._tiles.items() if k in sp._hits)
        if touch:  # no hover on a touchscreen: a tap picks the tile
            w, h = pygame.display.get_surface().get_size()
            pygame.event.post(pygame.event.Event(pygame.FINGERDOWN, touch_id=1, finger_id=3, x=rect.centerx / w,
                                                 y=rect.centery / h, dx=0, dy=0, pressure=1.0))
            pygame.event.post(pygame.event.Event(pygame.FINGERUP, touch_id=1, finger_id=3, x=rect.centerx / w,
                                                 y=rect.centery / h, dx=0, dy=0, pressure=1.0))
        else:
            pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=rect.center, rel=(0, 0),
                                                 buttons=(0, 0, 0), touch=False))
        time.sleep(1.0)
        got["tile"] = sp._hits[hk]
        got["updates"] = list(updates)
        got["corners"] = list(corners)
        settings_button()  # Settings closes: the frames go
        wait_until(lambda: not players[-1]._done and not players[-1].active, what="the frames released")

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True,
                                                    "bar_note_shown": True})
    tile_updates = [a for a in got["updates"] if a and a[0] == got["tile"]]
    assert len(tile_updates) >= 10  # it played, the tile alone going to the screen (~30 a second)
    # its soft edge stays as the panel drew it
    assert len(got["corners"]) >= 10 and len(set(got["corners"])) == 1, got["corners"][:8]
