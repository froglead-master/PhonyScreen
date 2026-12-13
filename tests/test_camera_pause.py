"""The mirror pauses while the phone's camera is on (any stream blanks it: docs/FINDINGS.md #22)."""

import asyncio
import os
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import mirror
from phonyscreen import inputs
from phonyscreen import viewer  # noqa: E402
from tests.test_lab_smoke import H, W  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402

# what the iPhone 17's camera driver (AppleH16CamIn) reported on 2026-12-09; serial numbers left out
CLOSED = {"BackCameraActive": False, "BackCameraStreaming": False, "BackSuperWideCameraStreaming": False,
          "FrontCameraStreaming": False, "FrontIRCameraStreaming": False, "FrontIRCameraMode": "None"}
OPEN = dict(CLOSED, BackCameraActive=True, BackCameraStreaming=True, BackSuperWideCameraStreaming=True)


def test_camera_streaming_flags():
    assert mirror.camera_streaming(CLOSED) is False
    assert mirror.camera_streaming(OPEN) is True
    assert mirror.camera_streaming(dict(CLOSED, FrontCameraStreaming=True)) is True  # selfie / video call
    assert mirror.camera_streaming(dict(CLOSED, FrontIRCameraStreaming=True)) is False  # Face ID unlocking
    assert mirror.camera_streaming({"IOPowerManagement": {}}) is None
    assert mirror.camera_streaming(None) is None


def test_find_camera_driver_in_the_plane():
    plane = {"className": "IORegistryEntry", "children": [
        {"className": "AppleARMIODevice", "name": "isp", "children": [
            {"className": "RTBuddy", "children": [{"className": "AppleH16CamIn", "children": [
                {"className": "AppleH16CamInUserClient"}]}]}]}]}
    assert mirror.find_camera_driver(plane) == "AppleH16CamIn"
    assert mirror.find_camera_driver({"className": "x", "children": []}) is None


class FakeDiag:
    """DiagnosticsService stand-in: the camera driver's entry from a script of reads."""

    reads: list = []

    def __init__(self, rsd):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def ioregistry(self, plane=None, name=None, ioclass=None):
        if plane:
            return {"className": "root", "children": [{"className": "AppleH16CamIn"}]}
        assert ioclass == "AppleH16CamIn"
        if not FakeDiag.reads:
            raise asyncio.CancelledError
        return FakeDiag.reads.pop(0)


def test_camera_loop_pauses_at_once_and_resumes_after_two_off_reads(monkeypatch):
    import pymobiledevice3.services.diagnostics as diagnostics

    monkeypatch.setattr(diagnostics, "DiagnosticsService", FakeDiag)
    monkeypatch.setattr(mirror, "CAMERA_POLL", 0.0)
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m._rsd, m.lost, m.camera_paused = None, None, False
    calls = []

    async def pause():
        m.camera_paused = True
        calls.append("pause")

    async def resume(why):
        m.camera_paused = False
        calls.append("resume")

    m._pause_for_camera, m._resume_after_camera = pause, resume
    FakeDiag.reads = [CLOSED, OPEN, OPEN, CLOSED, OPEN, CLOSED, CLOSED, CLOSED]
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(m._camera_loop())
    # one off read between two on reads (switching cameras) doesn't resume
    assert calls == ["pause", "resume"]


def test_no_touches_or_keys_while_paused():
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m.camera_paused = True
    m._loop = object()  # would raise if anything tried to queue
    m.input_evt = object()
    m.pump = None
    for ev in (("touch", "mouse", "down", 1, 2, 0.0), ("key", True, 97), ("type_text", "ş"), ("swipe_up", 0.0)):
        m.post_input(*ev)


def test_camera_view_and_no_taps(monkeypatch, tmp_path):
    """The window shows the camera view (not the locked view) and a click sends nothing to the phone."""
    got = {}

    def script(mirror):
        mirror.camera_paused = True
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        time.sleep(0.6)
        bz = viewer.bezel_width(W, H)
        pos = (bz + W // 2, inputs.phone_origin_y() + bz + H // 2)
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
            time.sleep(0.05)
        time.sleep(0.4)
        got["posted"] = [e for _, e in mirror.posted if e[0] in ("button", "swipe_up")]

    run_window(monkeypatch, tmp_path, script)
    assert got["posted"] == []  # no wake (Home + swipe up) as on the locked view


def test_resume_when_the_camera_cant_be_read(monkeypatch):
    """Paused, then every read fails: after CAMERA_BLIND the mirror comes back rather than stay paused."""
    import pymobiledevice3.services.diagnostics as diagnostics

    class Broken(FakeDiag):
        async def ioregistry(self, plane=None, name=None, ioclass=None):
            if plane:
                return {"className": "AppleH16CamIn"}
            raise ConnectionError("gone")

    monkeypatch.setattr(diagnostics, "DiagnosticsService", Broken)
    now = [0.0]
    monkeypatch.setattr(viewer.time, "perf_counter", lambda: now[0])
    real_sleep = asyncio.sleep

    async def fast_sleep(s):
        now[0] += s
        await real_sleep(0)

    monkeypatch.setattr(viewer.asyncio, "sleep", fast_sleep)
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m._rsd, m.lost, m.camera_paused = None, None, True
    calls = []

    async def resume(why):
        m.camera_paused = False
        calls.append(now[0])
        m.lost = "stop the test"

    m._resume_after_camera = resume
    asyncio.run(m._camera_loop())
    assert len(calls) == 1 and calls[0] >= mirror.CAMERA_BLIND


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()
