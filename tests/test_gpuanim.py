"""Window animations on the GPU (gpuanim.py): the curves handed to the compositor follow the software
path's motion, and the scenes build and play on a real DirectComposition device where there is one."""

import os
import sys

import numpy as np
import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import gpuanim as ga  # noqa: E402
from phonyscreen import minimize as mz  # noqa: E402
from phonyscreen import taskbar  # noqa: E402

WIN = (1020, 140, 1374, 939)
ICON = (1468, 1482, 1504, 1518)


def curve_error(fn, duration, segments):
    coeffs, end = ga.fit(fn, duration, segments)
    ts = np.linspace(0, duration, 401)
    got = np.stack([ga.evaluate(coeffs, end, duration, t) for t in ts], axis=-1)
    return float(np.max(np.abs(got - fn(ts)))), coeffs, end


def test_fit_follows_smooth_curves_and_kinks():
    err, coeffs, end = curve_error(lambda t: ga.np_ease_out(t / 0.26), 0.26, 16)
    assert err < 1e-4 and coeffs.shape == (16, 4) and end == pytest.approx(1.0)
    err, _, _ = curve_error(lambda t: ga.np_smoothstep(0.1, 0.2, t), 0.42, 25)  # starts late, flat ends
    assert err < 2e-3
    err, coeffs, end = curve_error(lambda t: np.stack([t, 2 * t]), 1.0, 6)  # leading axes kept
    assert err < 1e-6 and coeffs.shape == (2, 6, 4) and list(end) == [1.0, 2.0]


def test_morph_motion_is_the_software_morph():
    start, end, d = (100, 100, 400, 700), (60, 80, 560, 1080), 0.26
    m = ga.morph_motion(start, end, d)
    for t in (0.0, 0.05, 0.13, 0.2, 0.26):
        e = mz.ease_out(t / d)
        x0, y0, x1, y1 = mz.lerp_rect(start, end, e)
        x, y, w, h = m["rect"](np.array([t]))[:, 0]
        assert max(abs(x - x0), abs(y - y0), abs(w - (x1 - x0)), abs(h - (y1 - y0))) <= 1
        assert m["new_alpha"](np.array([t]))[0] == pytest.approx(mz.morph_mix(e))
    assert m["old_alpha"](np.array([0.0]))[0] == 1 and m["old_alpha"](np.array([d]))[0] == 0
    # the old picture stays fully there until the new one is opaque (no see-through dip in the middle)
    ts = np.linspace(0, d, 200)
    new, old = m["new_alpha"](ts), m["old_alpha"](ts)
    assert np.all((old == 1) | (new == 1))


def test_scale_motion_is_the_software_scale():
    for p in (0.0, 0.3, 0.7, 1.0):
        x0, y0, x1, y1 = mz.scale_rect(WIN, ICON, p)
        x, y, w, h = ga.scale_motion(WIN, ICON, np.array([p]))[:, 0]
        assert max(abs(x - x0), abs(y - y0), abs(x + w - x1), abs(y + h - y1)) <= 1.5
    assert ga.fade_np(np.array([0.0, 1.0])).tolist() == pytest.approx([mz.fade_at(0.0), mz.fade_at(1.0)])


@pytest.mark.parametrize("p", [0.15, 0.4, 0.7])
def test_genie_strips_match_the_software_genie(p):
    pygame.init()
    side = "bottom"
    w, h = WIN[2] - WIN[0], WIN[3] - WIN[1]
    src = pygame.Surface((w, h), pygame.SRCALPHA)
    src.fill((255, 255, 255, 255))
    img, rect = mz.genie_frame(src, WIN, ICON, side, p)
    starts = np.arange(0, h, ga.GENIE_BAND)
    shift, strips, ty = ga.genie_motion(WIN, ICON, starts + ga.GENIE_BAND / 2)
    left, width = strips(np.array([p]))[:, :, 0]
    y = WIN[1] + shift(np.array([p]))[0] + starts
    shown = y < ty  # what hasn't poured into the icon yet
    assert abs(left[shown].min() - rect[0]) <= 3
    assert abs((left + width)[shown].max() - rect[2]) <= 3
    assert abs(y[shown].min() - rect[1]) <= 2


@pytest.mark.parametrize("side", ["bottom", "top", "left", "right"])
def test_side_matrix_turns_canonical_back_to_the_screen(side):
    r = (10, 20, 110, 320)
    c = mz._rect_to_canonical(r, side)
    m11, m12, m21, m22 = ga.SIDE_MATRIX[side]
    pts = [(x * m11 + y * m21, x * m12 + y * m22) for x in (c[0], c[2]) for y in (c[1], c[3])]
    xs, ys = sorted({p[0] for p in pts}), sorted({p[1] for p in pts})
    assert (xs[0], ys[0], xs[-1], ys[-1]) == r


# -- on a real device (Windows with Direct3D 11 or WARP) --------------------------------------------
def compositor_or_skip():
    if sys.platform != "win32":
        pytest.skip("Windows only")
    try:
        return ga.compositor()
    except ga.GpuError as e:
        pytest.skip(f"no DirectComposition device: {e}")


def picture(w, h):
    s = pygame.Surface((w, h), pygame.SRCALPHA)
    s.fill((255, 0, 0, 255))
    return mz.Minimizer()._source(s)


def test_scenes_build_and_play_on_a_real_device():
    pygame.init()
    compositor_or_skip()
    ms = ga.MorphScene(picture(60, 120), (10, 10, 70, 130))
    try:
        frames, secs = ms.play(picture(90, 180), (10, 10, 100, 190), 0.05)
    finally:
        ms.close()
    assert frames >= 1
    steps = []
    for effect in ("scale", "genie"):
        src = picture(60, 120)
        turned = mz.surface_to_canonical(src, "right") if effect == "genie" else None
        ga.tray_scene(effect, src, (10, 10, 70, 130), (300, 60, 324, 84), "right", True, 0.05,
                      lambda: steps.append(effect), turned)
    assert steps == ["scale", "genie"]


def test_minimizer_uses_the_gpu_and_runs_each_window_step_once(monkeypatch):
    pygame.init()
    compositor_or_skip()
    monkeypatch.setenv("PHONYSCREEN_NO_GPU_ANIM", "0")
    monkeypatch.setattr(mz, "animations_enabled", lambda: True)
    monkeypatch.setattr(mz, "DURATION", 0.04)
    monkeypatch.setattr(mz, "Overlay", lambda: pytest.fail("software overlay used"))
    calls = []
    m = mz.Minimizer("scale")
    target = taskbar.Target((300, 60, 324, 84), "right", True)
    snap = lambda: pygame.Surface((60, 120), pygame.SRCALPHA)  # noqa: E731
    m.hide((10, 10, 70, 130), target, snap, lambda: calls.append("hide"))
    m.show((10, 10, 70, 130), target, snap, lambda: calls.append("show"))
    assert calls == ["hide", "show"] and m.last_fps is not None


def test_gpu_failure_falls_back_to_software(monkeypatch):
    monkeypatch.setenv("PHONYSCREEN_NO_GPU_ANIM", "0")
    monkeypatch.setattr(ga, "available", lambda: True)

    def broken(*a, **k):
        raise ga.GpuError("test")

    monkeypatch.setattr(ga, "tray_scene", broken)
    monkeypatch.setattr(mz, "_W", object())
    monkeypatch.setattr(mz, "animations_enabled", lambda: True)
    m = mz.Minimizer("scale")
    played = []
    monkeypatch.setattr(m, "_frame", lambda *a: played.append("frame"))
    monkeypatch.setattr(m, "_play", lambda *a, **k: played.append("play"))
    monkeypatch.setattr(mz, "Overlay", lambda: type("O", (), {"close": lambda self: None})())
    monkeypatch.setattr(mz, "vsync", lambda: None)
    pygame.init()
    m.hide(WIN, taskbar.Target(ICON, "bottom", True), lambda: pygame.Surface((10, 20), pygame.SRCALPHA),
           lambda: played.append("hide"))
    assert played == ["frame", "hide", "play"]


def test_morph_by_parts_plays_on_a_real_device(monkeypatch):
    """Phone, pill bar and panel as their own parts (morphplan), Rotate included."""
    pygame.init()
    compositor_or_skip()
    from phonyscreen import morphplan

    monkeypatch.setattr(morphplan, "MIN_DURATION", 0.03)
    monkeypatch.setattr(morphplan, "MAX_DURATION", 0.05)
    port = {"frame": (0, 20, 60, 120), "bar": (10, 0, 40, 14), "panel": (66, 0, 50, 140), "rot": 0, "panel_radius": 6}
    land = {"frame": (0, 20, 120, 60), "bar": (30, 0, 60, 14), "panel": None, "rot": 90}
    ms = ga.MorphScene(picture(116, 140), (10, 10, 126, 150), port)
    try:
        frames, secs = ms.play(picture(120, 80), (10, 10, 130, 90), 0.26, land)
    finally:
        ms.close()
    assert frames >= 1 and secs == pytest.approx(0.05, abs=0.01)


# -- the tray effects' GPU timing (polish pass: poured / swallowed in, the same motion out) ----------
def test_genie_pours_in_at_speed():
    p = np.linspace(0, 1, 201)
    slide, bend = ga.genie_slide(p), ga.genie_bend(p)
    assert slide[0] == 0 and slide[-1] == pytest.approx(1) and np.all(np.diff(slide) >= 0)
    assert bend[0] == 0 and bend[100] == pytest.approx(1) and np.all(np.diff(bend) >= 0)
    assert bend[10] > 0.15  # the sides start curving at once
    start_speed, end_speed = slide[40] - slide[39], slide[-1] - slide[-2]
    assert end_speed > 4 * start_speed  # gentle start, arriving at speed
    assert ga.genie_alpha(np.array([0.0]))[0] == 1 and ga.genie_alpha(np.array([1.0]))[0] == pytest.approx(0.25)


def test_scale_fades_as_it_shrinks():
    e = np.linspace(0, 1, 101)
    a = ga.scale_alpha(e)
    assert a[0] == 1 and a[-1] == pytest.approx(0.15) and np.all(np.diff(a) <= 0)
    assert a[30] == 1  # nothing fades while it is still big
    r = ga.scale_at(WIN, ICON, np.array([-0.02]))[:, 0]  # the spring's overshoot: a little bigger
    assert r[2] > WIN[2] - WIN[0]


def test_first_time():
    assert ga.first_time(lambda t: t, 1.0, 0.5) == pytest.approx(0.5, abs=0.01)
    assert ga.first_time(lambda t: t * 0, 1.0, 0.5) == 1.0


def test_into_the_tray_calls_arrived_once_on_a_real_device():
    pygame.init()
    compositor_or_skip()
    for effect in ("scale", "genie"):
        calls = []
        src = picture(60, 120)
        turned = mz.surface_to_canonical(src, "bottom") if effect == "genie" else None
        frames, secs = ga.tray_scene(effect, src, (10, 10, 70, 130), (200, 300, 224, 324), "bottom", True, 0.12,
                                     lambda: calls.append("hide"), turned, lambda: calls.append("arrived"))
        assert calls == ["hide", "arrived"]
    frames, secs = ga.tray_scene("scale", picture(60, 120), (10, 10, 70, 130), (200, 300, 224, 324), "bottom",
                                 False, 0.12, lambda: None)
    assert 0.2 <= secs <= 0.45  # out of the tray: the spring's own length


# -- the overlay window: never over a whole monitor (Windows' automatic Do Not Disturb, 2026-12-12) ---------------
def test_overlay_covers_only_the_motion(monkeypatch):
    monkeypatch.setattr(ga, "virtual_screen", lambda: (0, 0, 2304, 1536))
    mon = [(0, 0, 2304, 1536)]
    window, icon = (900, 200, 1500, 1300), (2100, 1490, 2136, 1526)  # the phone, the tray icon on the taskbar
    b = ga.overlay_rect([window, icon], 10, mon)
    assert b == (890, 190, 2146, 1536)  # around both, cut at the screen's edge
    assert b[0] > 0 and b[1] > 0  # not the whole monitor


def test_overlay_never_covers_a_whole_monitor(monkeypatch):
    monkeypatch.setattr(ga, "virtual_screen", lambda: (0, 0, 3840, 1080))
    mons = [(0, 0, 1920, 1080), (1920, 0, 3840, 1080)]
    b = ga.overlay_rect([(0, 0, 3840, 1080)], 0, mons)  # all of it: each monitor loses a row
    for m in mons:
        assert not (b[0] <= m[0] and b[1] <= m[1] and b[2] >= m[2] and b[3] >= m[3])
    assert ga.overlay_rect([(100, 100, 400, 400)], 0, mons) == (100, 100, 400, 400)


def test_not_full_monitor_trims_one_pixel():
    m = (0, 0, 1920, 1080)
    assert ga.not_full_monitor((0, 0, 1920, 1080), [m]) == (0, 1, 1920, 1080)
    assert ga.not_full_monitor((0, -50, 1920, 1080), [m]) == (0, -50, 1920, 1079)
    assert ga.not_full_monitor((0, 5, 1920, 1080), [m]) == (0, 5, 1920, 1080)  # doesn't cover it: as it is
