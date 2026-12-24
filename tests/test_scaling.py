"""The phone's picture is scaled with the area filter at every size (0.9.0): at in-between sizes such as Actual and mini mode text
came out jagged, because the quicker filter skips pixels."""

import types

import av
import numpy as np
import pytest

from phonyscreen import mirror, sizing

FRAME = (1206, 2624, 1206, 2622)  # stream frame w, h, visible w, h (iPhone 17)
SIZES = {"Large": 1311, "Actual on the owner's laptop": 1146, "in between": 912, "Medium": 874, "Small": 656, "mini mode": 576}


def planned(target_h):
    d = object.__new__(mirror.LeanDecoder)  # (no codec, no thread: only the plan)
    d.width, d.height = FRAME[:2]
    d._server = types.SimpleNamespace(target_height=target_h, _display_size=None, frame_geometry=None,
                                      plan_scale=lambda w, h: sizing.plan(*FRAME, target_h))
    d._replan()
    return d


def stripes():
    """Upright strokes like small letters': 4 px wide, every 9 px, on white."""
    a = np.full((FRAME[1], FRAME[0], 3), 255, np.uint8)
    a[:, (np.arange(FRAME[0]) % 9) < 4] = 0
    return a


@pytest.mark.parametrize("name", SIZES)
def test_every_size_uses_the_area_filter(name):
    d = planned(SIZES[name])
    assert d._interp == "AREA"
    assert abs(d.view_h - SIZES[name]) <= 2  # the size itself is the same as before


def test_nothing_is_scaled_at_the_iphones_own_size():
    d = planned(2622)
    assert (d.out_w, d.out_h) == FRAME[:2] and d._interp == "FAST_BILINEAR"


@pytest.mark.parametrize("name", SIZES)
def test_no_stroke_gets_lost(name):
    """Each pixel of the window shows the average of the iPhone's pixels under it."""
    d, a = planned(SIZES[name]), stripes()
    got = av.VideoFrame.from_ndarray(a, format="rgb24").reformat(format="yuv420p").reformat(
        width=d.out_w, height=d.out_h, format="rgb24", interpolation=d._interp).to_ndarray()[d.out_h // 2].mean(axis=1)
    edges = np.linspace(0, d.width, d.out_w + 1)
    total = np.concatenate([[0], np.cumsum(a[0, :, 0].astype(np.float64))])
    want = np.diff(np.interp(edges, np.arange(d.width + 1), total)) / np.diff(edges)
    assert np.sqrt(((got - want)[8:-8] ** 2).mean()) < 12  # grey levels of 255
