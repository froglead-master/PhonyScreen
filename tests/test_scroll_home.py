"""Two-finger scrolling and Home.

A two-finger swipe UP with the pointer on the bottom frame (below the screen) presses Home; any
other scroll is a scroll. From the owner's first gesture lab run (2026-11-24), where the old rule
(bottom 6 % of the screen, either direction) pressed Home while they were scrolling a list. The
wheel traces below are copied from that recording: (ms since the first event, precise_y);
precise_x was 0 throughout, fingers moved UP in both (raw touchpad contacts: 18 mm and 13 mm).
Phone picture 508 x 1104 px, default scroll speed (step 14.573 px), Windows' default scroll
direction (fingers up -> negative precise_y).
"""

import pytest

from phonyscreen import viewer as v

W, H, STEP = 508, 1104, 14.573

TRACE_ABOVE_EDGE = [
    (0.0, -1.4917), (2.9, -0.6333), (7.7, -0.8333), (15.3, -1.0083), (24.3, -1.2), (32.4, -1.3917), (46.3, -3.0417),
    (54.9, -1.5417), (65.0, -1.6417), (71.1, -1.6667), (77.4, -1.6417), (88.4, -1.6917), (95.8, -1.6167),
    (102.2, -1.6667), (110.4, -1.6417), (118.7, -1.6417), (135.7, 1.05), (142.0, -1.5167), (167.3, -2.9083),
    (184.3, -3.2083), (198.9, -2.7), (216.4, -2.9167), (232.3, -2.6417), (247.0, -2.5), (263.2, -2.2333),
    (278.6, -2.175), (307.6, -3.4583), (321.5, -1.3917), (350.4, -1.9667), (355.6, -0.925), (370.0, -1.0333),
    (387.5, -0.9), (401.8, -0.7917), (419.3, -0.7583), (464.8, -0.3917), (512.9, -0.15),
]
TRACE_ON_FRAME = [
    (0.0, -3.2333), (9.8, -1.2667), (16.3, -1.4), (27.7, -1.4417), (40.9, -3.2833), (48.3, -1.7667), (57.2, -1.8583),
    (65.2, -1.8167), (71.1, -1.8583), (80.5, -1.8167), (92.7, -1.7917), (115.0, -1.525), (139.6, -3.35),
    (152.8, -2.65), (165.0, -2.7417), (183.6, -3.2083), (196.5, -2.55), (218.3, -2.9667), (229.7, -2.5),
    (245.5, -2.5417), (260.7, -2.45), (279.8, -2.475), (292.0, -1.6167), (307.0, -1.7167), (324.0, -1.5417),
    (337.8, -1.4), (353.7, -1.15), (368.1, -1.25), (386.4, -1.0083), (401.5, -0.875), (415.6, -0.7167),
    (432.5, -0.5833), (467.9, -0.4417),
]


def replay(start, trace, flip=1, home_bar=False, up_sign=-1):
    g, out = v.ScrollGesture(up_sign), []
    for ms, py in trace:
        now = 100.0 + ms / 1000
        out += g.tick(now)
        out += g.feed(start, 0.0, flip * py * STEP, W, H, now, home_bar=home_bar)
    out += g.tick(100.0 + trace[-1][0] / 1000 + 1.0)
    return out


def is_scroll(events):
    return (not [e for e in events if e[0] == "button"] and events[0][:3] == ("touch", "scroll", "down")
            and events[-1][:3] == ("touch", "scroll", "up"))


@pytest.mark.parametrize("flip", [1, -1])
def test_scroll_inside_screen_near_bottom_is_a_scroll(flip):
    """Accident #1: pointer 58 px above the screen's bottom edge, fingers up. Now a scroll."""
    assert is_scroll(replay((252, 1046), TRACE_ABOVE_EDGE, flip))


def test_swipe_up_on_bottom_frame_is_home_once():
    """Accident #2's trace, pointer on the bottom frame: by the owner's choice this IS Home, once,
    with no touches, and the rest of the swipe (Windows' coasting) is swallowed."""
    events = replay((240, 1103), TRACE_ON_FRAME, home_bar=True)
    assert events == [("button", v.HOME_BUTTON)]


def test_swipe_down_on_bottom_frame_is_a_scroll():
    assert is_scroll(replay((240, 1103), TRACE_ON_FRAME, flip=-1, home_bar=True))


def test_reversed_windows_scroll_direction():
    """"Down motion scrolls down": negative precise_y now means fingers DOWN -> a scroll."""
    assert is_scroll(replay((240, 1103), TRACE_ON_FRAME, home_bar=True, up_sign=1))
    assert replay((240, 1103), TRACE_ON_FRAME, flip=-1, home_bar=True, up_sign=1) == [("button", v.HOME_BUTTON)]


def test_short_swipe_up_on_frame_does_nothing():
    """Less than 8 % of the screen height: neither Home nor a scroll."""
    assert replay((240, 1103), TRACE_ON_FRAME[:2], home_bar=True) == []


def test_scroll_right_after_home_coasting_is_swallowed():
    g = v.ScrollGesture(-1)
    assert g.feed((240, 1103), 0, -100.0, W, H, 1.0, home_bar=True) == [("button", v.HOME_BUTTON)]
    assert g.tick(1.2) == []
    assert g.feed((240, 600), 0, -5.0, W, H, 1.3) == []  # Windows still coasting: swallowed
    assert g.feed((240, 600), 0, -5.0, W, H, 3.0)[0][:3] == ("touch", "scroll", "down")  # later: a normal scroll
