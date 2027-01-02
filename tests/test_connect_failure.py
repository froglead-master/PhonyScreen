"""The "Couldn't connect" screen (R4, v0.6): one sentence with the next step for every known failure,
never an exception's name; Try again / Open setup / Get help."""
import asyncio
import os
import threading
import time
import types

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402
import pytest  # noqa: E402
from pymobiledevice3 import exceptions as pmx  # noqa: E402

from phonyscreen import mirror
from phonyscreen import config, connectproblem as cp, launcher, style, viewer  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402


def _winerror(code):
    e = OSError(0, "The semaphore timeout period has expired")
    e.winerror = code
    return e


def _launcher_error(start):
    """The texts launcher.py raises (checked against its source, so a reworded one is noticed)."""
    src = open(launcher.__file__, encoding="utf-8").read()
    assert start in src
    return RuntimeError(start + " and more")


@pytest.mark.parametrize("error, problem", [
    (pmx.NoDeviceConnectedError(), cp.NOT_ON_USB),
    (pmx.DeviceNotFoundError("x"), cp.NOT_ON_USB),
    (pmx.NoDeviceConnectedError("No device is answering at 192.168.1.20: TimeoutError"), cp.NO_WIFI),  # seen
    (pmx.PasswordRequiredError(), cp.LOCKED),
    (pmx.PairingDialogResponsePendingError(), cp.TRUST_PENDING),
    (pmx.UserDeniedPairingError(), cp.NOT_TRUSTED),
    (pmx.InvalidHostIDError(), cp.NOT_TRUSTED),
    (pmx.NotPairedError(), cp.NOT_TRUSTED),
    (pmx.DeveloperModeIsNotEnabledError(), cp.DEV_MODE),
    (pmx.DeveloperDiskImageNotFoundError(), cp.DISK_IMAGE),
    (asyncio.TimeoutError(), cp.NO_ANSWER),
    (ConnectionRefusedError(), cp.NO_ANSWER),
    (_winerror(121), cp.NO_ANSWER),
    (pmx.ConnectionTerminatedError(), cp.NO_ANSWER),
    (_launcher_error("No iPhone found on USB"), cp.NOT_ON_USB),
    (_launcher_error("Couldn't reach your iPhone over Wi-Fi"), cp.NO_WIFI),
    (_launcher_error("another PhonyScreen is still running"), cp.OTHER_COPY),
    (_launcher_error("the USB tunnel failed"), cp.USB_TUNNEL),
    (_launcher_error("no tunnel after"), cp.NO_ANSWER),
    (ValueError("weird internals"), cp.UNKNOWN),
])
def test_every_known_failure_has_words(error, problem):
    got = cp.explain(error)
    assert got == problem
    assert type(error).__name__ not in got.text and "weird" not in got.text  # never the exception
    assert got.text.endswith(".") and got.guide


def test_wrapped_errors_and_the_service():
    from phonyscreen.tunnelsvc import TunnelServiceError

    try:
        try:
            raise pmx.DeveloperModeIsNotEnabledError()
        except Exception as inner:
            raise RuntimeError("mount failed") from inner
    except RuntimeError as e:
        assert cp.explain(e) == cp.DEV_MODE  # found under what wraps it
    assert cp.explain(TunnelServiceError("couldn't reach the PhonyScreen Tunnel service (5)")) == cp.SERVICE
    assert cp.explain(None) == cp.UNKNOWN
    assert cp.guide_url(cp.DEV_MODE).endswith("SETUP.md#developer-mode")


def test_guide_anchors_exist():
    text = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "docs", "SETUP.md"), encoding="utf-8").read()
    heads = {line[3:].strip().lower().replace(" ", "-").replace("?", "") for line in text.splitlines()
             if line.startswith("## ")}
    for p in vars(cp).values():
        if isinstance(p, cp.Problem):
            assert p.guide in heads, p.guide


def test_buttons_follow_the_problem():
    pygame.init()
    style.reset()  # fonts of an earlier test's window died with its pygame.quit()
    s = pygame.Surface((420, 1000), pygame.SRCALPHA)
    hits = viewer.draw_connecting(s, 40, 420, 912, "Couldn't connect: x", True, 0.0, problem=cp.NOT_ON_USB,
                                  retry_in=12.0)
    assert list(hits) == ["retry", "setup", "help"]  # Try again is the way out
    hits = viewer.draw_connecting(s, 40, 420, 912, "", True, 0.0, problem=cp.DEV_MODE, retry_in=3.0)
    assert list(hits) == ["setup", "retry", "help"]  # setup is
    hits = viewer.draw_connecting(s, 40, 420, 912, "Looking for your iPhone again...", True, 0.0,
                                  problem=cp.NO_WIFI, retry_in=None)
    assert list(hits) == ["retry", "setup", "help"]  # a try is under way: the same buttons, so none moves (0.9.0)
    assert all(s.get_rect().contains(r) for r in hits.values())
    small = viewer.draw_connecting(s, 40, 260, 560, "", True, 0.0, problem=cp.NO_WIFI, retry_in=5.0)
    assert len({r.y for r in small.values()}) >= 2 and all(r.right <= 260 for r in small.values())
    assert viewer.draw_connecting(s, 40, 420, 912, "Starting video...", False, 0.0) == {}  # progress: no buttons


def test_window_buttons(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")
    box_seen: dict = {}
    retried = threading.Event()

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        box_seen["box"] = box
        box["error"] = RuntimeError("No iPhone found on USB. Plug it in, unlock it and tap Trust.")
        box["status"] = "Couldn't connect: " + mirror.connect_problem(box["error"])
        box["retry_at"] = time.perf_counter() + 600
        ready.set()
        while not box.get("quit"):
            if box.pop("retry_now", False):
                retried.set()
            time.sleep(0.02)

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    drawn: dict = {}
    real_draw = viewer.draw_connecting

    def draw(*a, **k):
        hits = real_draw(*a, **k)
        drawn.update(hits=hits, surf=a[0])
        return hits

    monkeypatch.setattr(viewer, "draw_connecting", draw)
    opened, started = [], []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    monkeypatch.setattr(viewer, "subprocess", types.SimpleNamespace(Popen=lambda cmd, **k: started.append(cmd)))
    errors = []

    def click(key):
        r = drawn["hits"][key].move(*drawn["surf"].get_abs_offset())
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=r.center, button=1, touch=False))

    def body():
        try:
            wait_until(lambda: "retry" in drawn.get("hits", {}), what="the failure screen")
            click("retry")
            assert retried.wait(5)
            click("help")
            wait_until(lambda: opened, what="the guide")
            click("setup")  # starts setup and closes this window
            wait_until(lambda: started, what="setup")
        except Exception as e:  # pragma: no cover
            errors.append(e)
            post_quit()

    threading.Thread(target=body, daemon=True).start()
    with deadline():
        assert viewer.main([]) == 0
    assert not errors
    assert opened == [cp.guide_url(cp.NOT_ON_USB)]
    assert started == [viewer.setup_command()] and started[0][-2:] == ["setup", "--back"]
    pygame.quit()
