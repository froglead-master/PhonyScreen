"""The phone's outline (roadmap 10h, the sharp frame; owner 2026-12-23): Apple's continuous corners from one function for the
window's shape, the frame, the screen's opening, the hairline, the shadow and the animations; whole-pixel lines; a smooth
edge over Windows' hard steps."""

import ctypes
import math
import os
import sys

import numpy as np
import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import chrome, inputs, phoneshape, placement, shadow, style, viewer, winwindow  # noqa: E402

SCALES = (1.0, 1.25, 1.5, 1.75, 2.0)
SIZES = ((302, 656), (402, 874), (603, 1311), (265, 576), (207, 450), (656, 302))
LIGHT, DARK = (224, 229, 235), (26, 28, 32)
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture(autouse=True)
def pg():
    pygame.init()
    pygame.display.set_mode((64, 64))
    style.reset()
    viewer._OVERLAYS.clear()
    yield
    viewer._OVERLAYS.clear()
    style.set_theme("dark")
    pygame.quit()
    style.reset()


# -- the curve ----------------------------------------------------------------------------------------------------------
def turning(pts):
    d = np.diff(pts, axis=0)
    step = np.linalg.norm(d, axis=1)
    a = np.unwrap(np.arctan2(d[:, 1], d[:, 0]))
    return np.abs(np.diff(a) / ((step[1:] + step[:-1]) / 2))


def test_the_curvature_never_jumps_and_the_middle_keeps_the_radius():
    r = 1000.0
    k = turning(phoneshape.corner(r)) * r
    assert k[0] < 0.1 and k[-1] < 0.1  # as straight as the side where it starts
    assert abs(k[len(k) // 2] - 1) < 0.01  # 62 pt in the middle
    assert np.abs(np.diff(k)).max() < 0.1 and k.max() < 1.35  # a quarter circle jumps from 0 to 1
    p = phoneshape.corner(r)
    at45 = p[np.argmin(np.abs(p[:, 0] - p[:, 1]))]
    assert at45[0] / r == pytest.approx(1 - 1 / math.sqrt(2), abs=0.002)  # as measured on the iPhone (FINDINGS #12)


def test_it_lies_on_apples_published_points():
    """PaintCode's reading of UIBezierPath(roundedRect:cornerRadius:), 2013, in radii. Close to them only: the iPhone's own
    corners, measured twice in 2026 (docs/FINDINGS.md #12), ease in a little longer, and since 0.9.2 so do ours."""
    def cubic(p, n=200):
        t = np.linspace(0, 1, n)[:, None]
        a, b, c, d = (np.array(q, float) for q in p)
        return (1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d

    apple = np.vstack([cubic([(1.52866483, 0), (1.08849296, 0), (0.86840694, 0), (0.66993427, 0.065496)]),
                       cubic([(0.63149399, 0.074911), (0.37282392, 0.16905899), (0.16905899, 0.37282392), (0.074911, 0.63149399)])])
    ours = phoneshape.corner(1.0)
    fine = np.vstack([ours[:-1] + (ours[1:] - ours[:-1]) * f for f in np.linspace(0, 1, 12)])
    away = np.sqrt(((fine[None] - apple[:, None]) ** 2).sum(2)).min(1)
    assert away.max() < 0.006  # 0.55 px at Large and 150 %
    assert (phoneshape.REACH, phoneshape.ARC_FROM) == (1.8, 37.0)  # as measured


@pytest.mark.parametrize("radius, out", [(31.0, 12), (46.6, 12), (93.0, 20), (27.3, 12)])
def test_the_frame_is_equally_wide_all_the_way_round(radius, out):
    inner, outer = phoneshape.corner(radius), phoneshape.corner(radius, float(out))
    away = np.sqrt(((inner[None] - outer[:, None]) ** 2).sum(2)).min(1)
    assert np.abs(away - out).max() < 0.05
    assert outer[0][1] == pytest.approx(-out, abs=0.05) and outer[-1][0] == pytest.approx(-out, abs=0.05)  # outwards


@pytest.mark.parametrize("w, h", SIZES)
def test_the_cover_is_the_same_in_all_corners_and_whole_in_the_middle(w, h):
    r, b = placement.screen_radius(w, h), inputs.bezel_width(w, h)
    c = phoneshape.cover(w, h, r, b)
    assert c.shape == (w + 2 * b, h + 2 * b) and c[c.shape[0] // 2].min() == 1 and c[:, c.shape[1] // 2].min() == 1
    assert (c == c[::-1]).all() and (c == c[:, ::-1]).all() and c[0, 0] == 0


# -- on screen ----------------------------------------------------------------------------------------------------------
class Screen:
    """The window as it's on screen: cut by Windows' own region (made for real, asked pixel by pixel), the shadow window
    over it, on a desktop of one colour."""

    def __init__(self, monkeypatch, disp, ui, back, panel=False, theme="dark"):
        regions = []
        user32 = winwindow._user32

        class User32:
            def __getattr__(self, name):
                return getattr(user32, name)

            def SetWindowRgn(self, hwnd, region, redraw):
                regions.append(region)
                return 1

        monkeypatch.setattr(winwindow, "_user32", User32())
        monkeypatch.setattr(pygame.display, "get_wm_info", lambda: {"window": 1})
        style.set_theme(theme)
        self.b = inputs.bezel_width(*disp)
        self.lay = lay = chrome.compute(disp, self.b, ui, panel_open=panel)
        self.win = pygame.Surface(lay.size)
        self.win.fill((255, 0, 255))  # what nobody draws: seen on screen it's a mistake
        self.win.fill((58, 92, 140), lay.screen)
        viewer.draw_bezel(self.win, lay.y0, disp[0], disp[1], self.b, ui)
        if panel:
            self.win.fill(style.PANEL, lay.panel)
        placement.apply_window_shape(lay)
        self.gdi = ctypes.WinDLL("gdi32")
        self.gdi.PtInRegion.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
        self.region = regions[-1]
        self.m = shadow.margin(ui)
        self.over = shadow.render(shadow.parts(lay, placement.screen_radius(*disp)), lay.size, ui, theme, premultiplied=False)
        self.back = back

    def inside(self, x, y):
        return bool(self.gdi.PtInRegion(self.region, int(x), int(y)))

    def at(self, x, y):
        c = self.win.get_at((x, y))[:3] if self.inside(x, y) else self.back
        o = self.over.get_at((x + self.m, y + self.m))
        return tuple(c[i] * (1 - o[3] / 255) + o[i] * o[3] / 255 for i in range(3))


@windows_only
@pytest.mark.parametrize("back", [LIGHT, DARK], ids=["light desktop", "dark desktop"])
@pytest.mark.parametrize("ui", SCALES)
def test_nothing_shows_outside_the_curve_and_the_edge_is_smooth(monkeypatch, ui, back):
    disp = (302, 656) if ui < 1.5 else (402, 874)
    s = Screen(monkeypatch, disp, ui, back)
    f, r = s.lay.frame, placement.screen_radius(*disp)
    want = phoneshape.cover(*disp, r, s.b)
    n = int(r * phoneshape.REACH) + s.b
    for left in (True, False):
        for top in (True, False):
            for y in range(0, n, 1 if ui == 1.0 else 3):
                seen = []
                for x in range(n):
                    px, py = (x if left else f.w - 1 - x), (y if top else f.h - 1 - y)
                    c = s.at(f.x + px, f.y + py)
                    assert not (c[0] > 200 and c[1] < 60 and c[2] > 200), (x, y)  # never what nobody drew
                    cover = want[px, py]
                    if cover == 0:  # outside: the desktop, its shadow, the faint line; nothing of the window
                        assert not s.inside(f.x + px, f.y + py), (x, y)
                        assert max(c[i] - back[i] for i in range(3)) <= 48, (x, y, c)
                    seen.append(sum(c) / 3)
                # one step from the desktop into the frame: no light dots between dark ones (today's fringe)
                edge = next((x for x in range(n) if want[x if left else f.w - 1 - x, y if top else f.h - 1 - y] >= 0.998), n)
                if back == LIGHT and 3 < edge < n - 3:
                    run = seen[max(0, edge - 4):edge + 1]
                    ups = [b - a for a, b in zip(run, run[1:]) if b - a > 40]
                    assert not ups, (x, y, run)


@windows_only
@pytest.mark.parametrize("ui", SCALES)
def test_the_lines_are_whole_pixels_and_the_same_on_every_side(monkeypatch, ui):
    s = Screen(monkeypatch, (402, 874), ui, DARK)
    f, k, li = s.lay.frame, shadow.band(ui), shadow.line(ui)
    cx, cy = f.centerx, f.centery
    for side in ([(f.x + i, cy) for i in range(-li - 1, k + 2)], [(f.right - 1 - i, cy) for i in range(-li - 1, k + 2)],
                 [(cx, f.bottom - 1 - i) for i in range(-li - 1, k + 2)]):
        got = [tuple(round(v) for v in s.at(*p)) for p in side]
        assert got[li + 1:li + 1 + k] == [viewer.BEZEL_BAND] * k  # the band: its own colour, nothing half
        assert got[li + 1 + k] == viewer.BEZEL_COLOR
        assert all(sum(c) > sum(got[0]) for c in got[1:1 + li])  # the faint line around it
    assert shadow.BAND == viewer.BEZEL_BAND


@windows_only
@pytest.mark.parametrize("disp", [(302, 656), (603, 1311), (265, 576), (656, 302)])
def test_clicks_in_the_corners_land_as_before(monkeypatch, disp):
    """Ours is every pixel the circle's shape had, but for the edge's own: never more than a pixel or two along the curve."""
    s = Screen(monkeypatch, disp, 1.5, LIGHT)
    f, d = s.lay.frame, max(8, int(2 * (placement.screen_radius(*disp) + s.b)))
    s.gdi.CreateRoundRectRgn.restype = ctypes.c_void_p
    before = s.gdi.CreateRoundRectRgn(f.x, f.y, f.right + 1, f.bottom + 1, d, d)
    lost = [(x, y) for y in range(f.y, f.y + d) for x in range(f.x, f.x + d)
            if s.gdi.PtInRegion(before, x, y) and not s.inside(x, y)]
    radius = placement.screen_radius(*disp)
    edge = phoneshape.corner(radius, float(s.b)) + s.b
    for x, y in lost:
        away = np.sqrt(((edge - np.array([x - f.x + 0.5, y - f.y + 0.5])) ** 2).sum(1)).min()
        assert away <= 2.5, (x, y, away)  # (2.0 until 0.9.2: the longer easing lies further from a circle)
    for x, y in ((f.x + s.b + int(radius * 0.32), f.y + s.b + int(radius * 0.32)), (f.centerx, f.y), (f.x, f.centery)):
        assert s.inside(x, y)  # the screen's corner, the frame's top and side


@windows_only
@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("ui", SCALES)
def test_settings_edge_is_smooth_too(monkeypatch, ui, theme):
    s = Screen(monkeypatch, (402, 874), ui, LIGHT if theme == "light" else DARK, panel=True, theme=theme)
    p, n = s.lay.panel, chrome.px(22, ui) + 3
    whole = phoneshape.round_cover(chrome.px(44, ui) / 2)
    for y in range(n):
        for x in range(n):
            if whole[min(x, whole.shape[0] - 1), min(y, whole.shape[1] - 1)] == 0:
                assert not s.inside(p.right - 1 - x, p.y + y)
            c = s.at(p.right - 1 - x, p.y + y)
            assert not (c[0] > 200 and c[1] < 60 and c[2] > 200), (x, y)


# -- one shape everywhere -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("w, h", SIZES)
def test_the_windows_pixels_and_its_picture_come_from_the_same_curve(w, h):
    r, b = placement.screen_radius(w, h), inputs.bezel_width(w, h)
    c = phoneshape.cover(w, h, r, b)
    got = np.zeros(c.shape, bool)
    for x, y, rw, rh in phoneshape.spans(w, h, r, b):
        assert not got[x:x + rw, y:y + rh].any()  # each pixel once
        got[x:x + rw, y:y + rh] = True
    assert (got == (c >= phoneshape.WHOLE)).all()
    alpha = pygame.surfarray.array_alpha(phoneshape.mask(w, h, r, b))  # the picture the animations fly
    assert np.abs(alpha / 255 - c).max() < 0.004


def test_the_frame_opens_where_the_screen_is():
    disp, ui = (402, 874), 1.5
    b, r = inputs.bezel_width(*disp), placement.screen_radius(*disp)
    s = pygame.Surface((disp[0] + 2 * b, disp[1] + 2 * b))
    s.fill((200, 0, 0))
    viewer.draw_bezel(s, 0, *disp, b, ui)
    want = phoneshape.cover(*disp, r)
    red = pygame.surfarray.array_red(s)[b:-b, b:-b].astype(float)
    frame = viewer.BEZEL_COLOR[0]
    inside = phoneshape.cover(*disp, r, b - shadow.band(ui))  # (the band, at the very corners, has its own colour)
    k = shadow.band(ui)
    inside = inside[b - k:-(b - k), b - k:-(b - k)]
    assert np.abs(red - (frame + (200 - frame) * want))[inside == 1].max() < 3


def test_no_other_file_makes_its_own_corner_for_the_phone():
    """A second formula would drift from this one."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ("viewer.py", "shadow.py", "placement.py", "minimize.py", "gpuanim.py", "chrome.py"):
        with open(os.path.join(root, "phonyscreen", name), encoding="utf-8") as fh:
            text = fh.read()
        assert "screen_radius(*disp) + b" not in text and "screen_radius + lay.bz" not in text and "r + b, BEZEL" not in text, name


def test_the_tray_animations_picture_is_what_the_screen_shows(monkeypatch, tmp_path):
    """The window's picture for the tray gets the shadow window's over it: only the window's own pixels, or the smooth edge
    would be there twice. The resize morph's has the smooth edge itself."""
    from tests.test_dpi import run_window
    from tests.windowloop import wait_for_size

    seen = {}

    def script(mirror):
        wait_for_size()
        seen["whole"], seen["smooth"] = (pygame.surfarray.array_alpha(viewer.DEV["snapshot"](whole=w)) for w in (True, False))

    run_window(monkeypatch, tmp_path, script)
    whole, smooth = seen["whole"], seen["smooth"]
    f = slice(chrome.origin_y(1.0) + 40, None)  # (below the bar, which has its own smooth ends)
    phone_whole, phone_smooth = whole[:, f], smooth[:, f]
    assert set(np.unique(phone_whole)) == {0, 255}
    assert (phone_smooth[phone_whole == 255] >= 254).all() and (phone_whole[phone_smooth == 255] == 255).all()
    assert ((phone_smooth > 0) & (phone_smooth < 254)).any()
