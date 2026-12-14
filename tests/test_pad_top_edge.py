"""A two-finger touchpad swipe down from the top zone starts at the top edge itself (owner 2026-12-14: the swipe down
from the top left opened Notification Center only now and then; a scroll's finger stays 28 pt from the edges). Checked
with the owner's real downward stroke from tests/data/touchpad_owner_20261124.json."""

import pytest

from phonyscreen import inputs
from phonyscreen import touch as tc
from phonyscreen import viewer as v
from tests.test_pad_home_zone import BZ, DISP, TOUCHES, window_pos


def context_at(frac):
    """What the viewer's pad_context() builds with the pointer at this picture fraction (the frame: y < 0)."""
    pos = window_pos(frac)
    y0 = inputs.phone_origin_y()
    inside = BZ <= pos[0] < BZ + DISP[0] and y0 + BZ <= pos[1] < y0 + BZ + DISP[1]
    pointer = v.window_to_picture(pos, DISP, BZ) if inside else None
    top_x = float(v.window_to_picture(pos, DISP, BZ)[0]) if v.in_pad_top_zone(pos, DISP, BZ) else None
    return tc.PadContext(tc.Screen(DISP[0], DISP[1], 0.79), pointer, v.in_pad_home_zone(pos, DISP, BZ), 9.0, top_x)


def replay(reports, frac):
    g, pf, out = tc.PadGesture(), tc.PadFrames(), []
    ctx = context_at(frac)
    for t_ms, n, contacts in reports:
        t = t_ms / 1000
        out += g.tick(t)
        frame = pf.report(contacts, n)
        if frame is not None:
            out += g.frame(t, frame, lambda: ctx)
    out += g.tick(reports[-1][0] / 1000 + 1.0)
    return [e for e in out if e[0] == "touch"]


def test_zone_geometry():
    assert v.in_pad_top_zone(window_pos((0.15, -0.005)), DISP, BZ)  # the frame above the screen
    assert v.in_pad_top_zone(window_pos((0.15, 0.04)), DISP, BZ)  # the screen's top 6 %
    assert v.in_pad_top_zone(window_pos((0.85, 0.01)), DISP, BZ)  # top right too (Control Center)
    assert not v.in_pad_top_zone(window_pos((0.15, 0.08)), DISP, BZ)
    assert not v.in_pad_top_zone(window_pos((0.5, 0.5)), DISP, BZ)
    assert not v.in_pad_home_zone(window_pos((0.15, 0.02)), DISP, BZ)
    assert inputs.PAD_TOP_ZONE == pytest.approx(0.06)


@pytest.mark.parametrize("frac", [(0.15, 0.03), (0.15, -0.005), (0.85, 0.02)])
def test_a_swipe_down_from_the_top_zone_starts_at_the_edge(frac):
    t = TOUCHES["down_lower_screen"]
    out = replay(t["reports"], frac)
    downs = [e for e in out if e[2] == "down"]
    assert len(downs) == 1  # one finger, never gripping again
    _, _, _, x, y, _ = downs[0]
    assert y == 0.0 and x == pytest.approx(frac[0] * DISP[0], abs=2)  # the top edge, under the pointer
    ys = [e[4] for e in out if e[2] in ("down", "move")]
    assert all(b >= a for a, b in zip(ys, ys[1:])) and ys[-1] > DISP[1] * 0.1  # down with the fingers
    assert out[-1][2] == "up"


def test_elsewhere_a_swipe_down_still_scrolls_from_inside():
    t = TOUCHES["down_lower_screen"]
    out = replay(t["reports"], (0.15, 0.3))
    first = next(e for e in out if e[2] == "down")
    assert first[4] >= tc.Screen(DISP[0], DISP[1], 0.79).margin() - 0.5  # a scroll's finger: off the edge


def test_up_from_the_top_zone_still_scrolls():
    t = TOUCHES["up_upper_screen"]
    out = replay(t["reports"], (0.15, 0.03))
    first = next(e for e in out if e[2] == "down")
    assert first[4] > 0.0  # not an edge swipe
