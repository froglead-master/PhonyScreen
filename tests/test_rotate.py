"""Rotate in the "⋯" menu toggles portrait and landscape; the picture is never upside down."""

import pytest

from phonyscreen import chrome, viewer


@pytest.mark.parametrize("phone,flipped,shown", [
    (0, False, 0), (0, True, 90),  # portrait phone: Rotate shows it sideways, again: back upright
    (90, False, 90), (90, True, 0),  # a landscape app: Rotate shows it upright
    (270, False, 270), (270, True, 0),
    (180, False, 0), (180, True, 90),  # upside down is shown upright
    (-90, False, 270), (450, True, 0),
])
def test_shown_rotation(phone, flipped, shown):
    assert viewer.shown_rotation(phone, flipped) == shown


def test_rotate_never_goes_upside_down():
    for phone in (0, 90, 180, 270):
        seen = set()
        flipped = False
        for _ in range(6):  # pressing Rotate again and again
            flipped = not flipped
            seen.add(viewer.shown_rotation(phone, flipped))
        assert 180 not in seen and len(seen) == 2


def test_menu_says_where_it_turns():
    st = chrome.BarState()
    assert dict((k, label) for k, label, _ in chrome.menu_items(st))["rotate"] == "Rotate to landscape"
    st.landscape = True
    assert dict((k, label) for k, label, _ in chrome.menu_items(st))["rotate"] == "Rotate to portrait"
