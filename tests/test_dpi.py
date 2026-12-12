"""Every PhonyScreen window draws at the screen's real pixels (per-monitor DPI aware), and redraws at
the new scaling when it moves to a monitor with another one (2026-12-02: the setup window was blurry
at 150 %: it opened before the viewer made the process DPI aware)."""

import os
import sys
import threading

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import chrome, setupwin, winwindow  # noqa: E402
from tests.test_keys import run_window  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_for_size, wait_until  # noqa: E402


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_make_dpi_aware_once_per_process():
    import subprocess

    code = ("from phonyscreen import winwindow; import ctypes; a = winwindow.make_dpi_aware(); "
            "b = winwindow.make_dpi_aware(); u = ctypes.windll.user32; "
            "u.GetThreadDpiAwarenessContext.restype = ctypes.c_void_p; "
            "u.GetAwarenessFromDpiAwarenessContext.argtypes = [ctypes.c_void_p]; "
            "print(a, b, u.GetAwarenessFromDpiAwarenessContext(u.GetThreadDpiAwarenessContext()))")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=60)
    first, again, awareness = out.stdout.split()
    assert first in ("per-monitor-v2", "per-monitor") and again == first
    assert awareness == "2"  # DPI_AWARENESS_PER_MONITOR_AWARE


def test_launcher_and_setup_window_ask_for_it_first():
    """The setup window opens before the viewer, so the launcher (and the window itself) must ask."""
    import inspect

    from phonyscreen import launcher, viewer

    src = inspect.getsource(launcher.main)
    assert src.index("make_dpi_aware()") < src.index("cmd_setup()")
    assert "make_dpi_aware()" in inspect.getsource(setupwin.SetupWindow.run)
    assert "make_dpi_aware()" in inspect.getsource(viewer.main)


def test_main_window_redraws_at_a_new_scaling(monkeypatch, tmp_path):
    """Moved from a 150 % monitor to a 100 % one: the pill and everything else get their 100 % size."""
    scale = {"ui": 1.5}
    monkeypatch.setattr(winwindow, "ui_scale", lambda hwnd: scale["ui"])
    seen = {}

    def script(mirror):
        seen["before"] = wait_for_size()
        scale["ui"] = 1.0  # the window is now on the other monitor
        seen["after"] = wait_for_size(lambda size: size != seen["before"], what="the window to resize")

    run_window(monkeypatch, tmp_path, script)
    bar_150, bar_100 = chrome.origin_y(1.5), chrome.origin_y(1.0)
    # the window's height is the pill + gap + the phone with its frame; only the pill part depends
    # on the scaling here (the fake phone's picture keeps its size)
    assert seen["before"][1] - seen["after"][1] == bar_150 - bar_100 > 0


def test_setup_window_follows_the_scaling(monkeypatch):
    scale = {"ui": 1.25}
    monkeypatch.setattr(winwindow, "ui_scale", lambda hwnd: scale["ui"])
    flow = setupwin.SetupFlow({"apple": lambda: (False, "")})
    flow.poll = 0.2
    win = setupwin.SetupWindow(flow)
    sizes, errors = [], []

    def script():
        try:
            # it opens at 100 % and then takes its monitor's scaling; pygame.init() can take a while on CI
            sizes.append(wait_for_size(lambda size: size != (setupwin.W, setupwin.H), what="the 125 % size"))
            scale["ui"] = 1.5
            sizes.append(wait_for_size(lambda size: size != sizes[0], what="the 150 % size"))
        except Exception as e:  # pragma: no cover
            errors.append(e)
        finally:
            wait_until(post_quit, what="pygame to take the QUIT")  # always, or run() never returns

    threading.Thread(target=script, daemon=True).start()
    with deadline():
        assert win.run() is False
    assert not errors
    assert sizes == [(round(setupwin.W * 1.25), round(setupwin.H * 1.25)),
                     (round(setupwin.W * 1.5), round(setupwin.H * 1.5))]


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()
