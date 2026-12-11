"""Moving to a monitor with the same scaling but less room (owner 2026-12-11, phone session: the phone kept its
size on the smaller screen and ran under the taskbar): the size preset is taken again for that monitor's
work area, and the window is moved back inside it."""

import os
import time

os.environ["SDL_VIDEODRIVER"] = "dummy"

from phonyscreen import viewer, winwindow  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402
from tests.windowloop import wait_until  # noqa: E402

BIG, SMALL = (0, 0, 2560, 1400), (2560, 0, 3840, 760)  # the second monitor: same scaling, half the height


def test_another_monitor_with_less_room_refits_and_keeps_the_window_on_it(monkeypatch, tmp_path):
    where = {"work": BIG, "rect": (100, 100, 600, 1200)}
    moves = []
    monkeypatch.setattr(winwindow, "work_area", lambda hwnd, fallback=(1920, 1080): where["work"])
    monkeypatch.setattr(winwindow, "ui_scale", lambda hwnd=None: 1.0)
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    monkeypatch.setattr(winwindow, "window_rect", lambda hwnd: where["rect"])
    monkeypatch.setattr(winwindow, "move_window", lambda hwnd, x, y: moves.append((x, y)))
    got = {}

    def script(mirror):
        wait_until(lambda: mirror.target_height, what="a size")
        time.sleep(0.6)
        got["big"] = mirror.target_height
        where["work"], where["rect"] = SMALL, (2700, 50, 3200, 1150)  # dragged onto the smaller monitor
        wait_until(lambda: mirror.target_height != got["big"], timeout=5, what="the refit")
        got["small"] = mirror.target_height
        time.sleep(0.6)

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"size_mode": "large"}})
    assert got["small"] < got["big"] and got["small"] < SMALL[3] - SMALL[1]  # fits the smaller monitor now
    assert moves and all(SMALL[0] <= x and SMALL[1] <= y for x, y in moves)  # moved back inside its work area


def test_same_monitor_no_refit(monkeypatch, tmp_path):
    monkeypatch.setattr(winwindow, "work_area", lambda hwnd, fallback=(1920, 1080): BIG)
    monkeypatch.setattr(winwindow, "ui_scale", lambda hwnd=None: 1.0)
    calls = []
    real = viewer.logger.info
    monkeypatch.setattr(viewer.logger, "info", lambda msg, *a: (calls.append(msg), real(msg, *a)))

    def script(mirror):
        time.sleep(1.5)

    run_window(monkeypatch, tmp_path, script)
    assert not [c for c in calls if "another monitor" in c]
