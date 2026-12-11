"""The resize morph by parts on a spring (morphplan.py): each part starts exactly where the old window
had it and ends exactly where the new one has it; the spring overshoots a little and settles."""

import math

import numpy as np
import pytest

from phonyscreen import morphplan as mp

# the owner's window at 150 %: phone frame 870 x 1830 under a 66 px pill, settings panel beside it
FULL = {"frame": (0, 87, 870, 1830), "bar": (165, 0, 540, 66), "panel": (888, 0, 540, 1917), "rot": 0,
        "panel_radius": 33.0}
MEDIUM = {"frame": (0, 87, 620, 1300), "bar": (107, 0, 406, 66), "panel": (638, 0, 540, 1387), "rot": 0,
          "panel_radius": 33.0}
MINI = {"frame": (0, 57, 380, 800), "bar": (70, 0, 240, 45), "panel": None, "rot": 0}
LAND = {"frame": (0, 87, 1830, 870), "bar": (348, 0, 1134, 66), "panel": None, "rot": 90}
PORT = dict(MINI, frame=(0, 87, 870, 1830), bar=(165, 0, 540, 66), rot=0)


def corners(part, t, w, h):
    m = part.matrix(np.array([t]))[:, 0]
    return [tuple(round(float(v), 3) for v in mp.apply(m, x, y)) for x, y in ((0, 0), (w, 0), (0, h), (w, h))]


def rect_corners(box, origin):
    x, y, w, h = box
    x += origin[0]
    y += origin[1]
    return [(x, y), (x + w, y), (x, y + h), (x + w, y + h)]


def same(a, b, tol=0.01):
    return all(abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol for p, q in zip(sorted(a), sorted(b)))


def test_spring_overshoots_a_little_and_lands_exactly():
    T = 0.4
    t = np.linspace(0, T, 400)
    e = mp.spring(t, T)
    assert e[0] == 0 and e[-1] == pytest.approx(1.0, abs=1e-12)
    assert 1.005 < e.max() < 1.03  # a slight overshoot, not a wobble
    assert np.all(np.diff(mp.settle(t)) >= 0)  # the fades never go back


def test_bigger_changes_take_a_little_longer():
    assert mp.duration_for(5) == mp.MIN_DURATION
    assert mp.duration_for(100) < mp.duration_for(600) <= mp.MAX_DURATION


@pytest.mark.parametrize("old,new", [(FULL, MEDIUM), (MEDIUM, FULL), (PORT, MINI), (MINI, PORT)])
def test_every_part_starts_and_ends_on_the_windows(old, new):
    o_org, n_org = (300, 100), (420, 160)
    parts, T = mp.plan(o_org, old, n_org, new)
    for p in parts:
        w, h = p.src[2], p.src[3]
        layout, org = (old, o_org) if p.which == "old" else (new, n_org)
        own = rect_corners(p.src, org)
        if p.name == "phone":
            assert same(corners(p, 0, w, h), rect_corners(old["frame"], o_org))  # both on the old phone at first
            assert same(corners(p, T, w, h), rect_corners(new["frame"], n_org))  # and on the new one at the end
        elif p.name == "bar":  # each bar keeps its own size; the capsule clip goes from the old size to the new
            clip0, clip1 = p.clip(np.array([0.0]))[:, 0], p.clip(np.array([T]))[:, 0]
            assert clip0[2] - clip0[0] == pytest.approx(old["bar"][2]) and clip1[2] - clip1[0] == pytest.approx(new["bar"][2])
            assert clip0[4] == pytest.approx(old["bar"][3] / 2)  # a capsule all along
            if p.which == "old":
                assert same(corners(p, 0, w, h), own)
            else:
                assert same(corners(p, T, w, h), own)
        elif p.which == "new" and old.get("panel") and new.get("panel"):  # moves; its bottom slides
            assert same(corners(p, T, w, h), own)
            assert p.clip(np.array([0.0]))[3, 0] == pytest.approx(old["panel"][3])
            assert p.clip(np.array([T]))[3, 0] == pytest.approx(new["panel"][3])
    names = [(p.name, p.which) for p in parts]
    assert names[:2] == [("phone", "old"), ("phone", "new")] and names[-2:] == [("bar", "old"), ("bar", "new")]


def test_the_new_phone_is_opaque_before_the_old_one_goes():
    parts, T = mp.plan((0, 0), FULL, (0, 0), MEDIUM)
    old, new = parts[0], parts[1]
    t = np.linspace(0, T, 300)
    a_old, a_new = old.alpha(t), new.alpha(t)
    assert a_old[0] == 1 and a_new[0] == 0 and a_new[-1] == pytest.approx(1, abs=1e-3)
    assert np.all((a_old > 0.999) | (a_new > 0.999))  # no see-through moment


def test_a_panel_only_one_side_has_fades():
    parts, T = mp.plan((0, 0), FULL, (0, 0), MINI)
    panel = [p for p in parts if p.name == "panel"]
    assert len(panel) == 1 and panel[0].which == "old"
    assert panel[0].alpha(np.array([0.0]))[0] == 1 and panel[0].alpha(np.array([T]))[0] < 0.01


@pytest.mark.parametrize("old,new,deg", [(PORT, LAND, 90), (LAND, PORT, -90)])
def test_rotate_turns_the_phone(old, new, deg):
    assert mp.turn(old["rot"], new["rot"]) == deg
    parts, T = mp.plan((0, 0), old, (0, 0), new)
    o, n = parts[0], parts[1]
    m = o.matrix(np.array([T]))[:, 0]
    angle = math.degrees(math.atan2(m[1], m[0]))
    assert angle == pytest.approx(deg, abs=0.01)  # the old picture ends turned by the rotation
    assert same(corners(o, T, *o.src[2:]), rect_corners(new["frame"], (0, 0)))  # onto the new phone
    m = n.matrix(np.array([0.0]))[:, 0]
    assert math.degrees(math.atan2(m[1], m[0])) == pytest.approx(-deg, abs=0.01)
    assert same(corners(n, 0, *n.src[2:]), rect_corners(old["frame"], (0, 0)))
    mid = o.matrix(np.array([T * 0.3]))[:, 0]
    assert 10 < abs(math.degrees(math.atan2(mid[1], mid[0]))) < 89  # really turning on the way


def test_turn_never_flips():
    assert mp.turn(0, 0) == 0 and mp.turn(0, 90) == 90 and mp.turn(90, 0) == -90
    assert mp.turn(270, 0) == 90 and mp.turn(0, 270) == -90 and mp.turn(0, 180) == 0
