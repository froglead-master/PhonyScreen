"""The window closed while PhonyScreen looks for the iPhone: the search ends with it (owner's log 2026-12-23: after "Open
setup" the old PhonyScreen searched on for 52 s with no window, wrote its "Waiting" lines into the Command Prompt and then
opened a connection to the iPhone, which has room for only one)."""

import asyncio
import os
import subprocess
import sys
import threading
import time

import pytest

from phonyscreen import discovery, launcher, mirror
from tests.test_recovery import fake_tunnels

FIND_PHONE = discovery.find_phone  # the real one (fake_tunnels puts another in its place)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def in_background(t):
    got = {}

    def run():
        try:
            got["open"] = t.open(lambda s: None)
        except BaseException as e:  # noqa: BLE001 - looked at below
            got["error"] = e
        got["t"] = time.perf_counter()

    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th, got


def stopped_within(t, th, got, seconds):
    t0 = time.perf_counter()
    t.stop()
    th.join(seconds + 3)
    assert isinstance(got.get("error"), launcher.SearchStopped), got
    assert got["t"] - t0 < seconds


@pytest.fixture
def opened(monkeypatch):
    made = []
    monkeypatch.setattr(launcher, "start_wifi_tunnel", lambda ip, *a, **k: made.append(ip) or (None, "fd00::1", "1"))
    monkeypatch.setattr(launcher, "start_usb_tunnel", lambda udid, *a, **k: made.append(udid) or (None, "fd00::1", "1"))
    return made


def test_during_a_scan(monkeypatch, opened):
    t, _calls = fake_tunnels(monkeypatch, [[]])
    scanning = threading.Event()

    async def responders(hosts):
        scanning.set()
        await asyncio.sleep(30)
        return ["10.0.0.7"]

    monkeypatch.setattr(discovery, "find_phone", FIND_PHONE)
    monkeypatch.setattr(discovery, "responders", responders)
    monkeypatch.setattr(discovery, "local_subnets", lambda: [])
    th, got = in_background(t)
    assert scanning.wait(10)
    stopped_within(t, th, got, 1.0)
    assert opened == []


def test_between_two_scans(monkeypatch, opened):
    t, _calls = fake_tunnels(monkeypatch, [[]])
    scans = []
    monkeypatch.setattr(discovery, "find_phone", lambda *a, **k: scans.append(1))
    th, got = in_background(t)
    while not scans:
        time.sleep(0.01)
    time.sleep(0.2)
    stopped_within(t, th, got, 0.5)
    assert len(scans) == 1 and opened == []


def test_found_just_as_the_window_closed(monkeypatch, opened):
    """The iPhone answered, but nobody wants the connection any more: none is opened."""
    t, _calls = fake_tunnels(monkeypatch, [[]])

    def find_phone(*_a, **_k):
        t.stop()
        return "10.0.0.7", "00008150-000A"

    monkeypatch.setattr(discovery, "find_phone", find_phone)
    with pytest.raises(launcher.SearchStopped):
        t.open(lambda s: None)
    assert opened == []


def test_waiting_for_the_cable_and_a_later_open(monkeypatch, opened):
    t, _calls = fake_tunnels(monkeypatch, [[]])
    t.last_mode = "usb"  # a dropped cable: 12 s for it to come back
    th, got = in_background(t)
    time.sleep(0.3)
    stopped_within(t, th, got, 0.5)
    with pytest.raises(launcher.SearchStopped):  # and it stays stopped
        t.open(lambda s: None)
    assert opened == []


def test_a_tunnel_being_made_is_given_up(monkeypatch):
    class Helper:
        returncode, stdout, stderr, ended = None, None, None, False

        def poll(self):
            return None

        def terminate(self):
            self.ended = True

    helper, stop = Helper(), threading.Event()
    monkeypatch.setattr(launcher, "_helper", lambda *a, **k: helper)
    monkeypatch.setattr(launcher, "_pump_output", lambda *a, **k: None)
    threading.Timer(0.3, stop.set).start()
    t0 = time.perf_counter()
    with pytest.raises(launcher.SearchStopped):
        launcher.start_wifi_tunnel("10.0.0.7", stopped=stop.is_set)
    assert helper.ended and time.perf_counter() - t0 < 1.5


def test_the_backend_ends_with_the_window(monkeypatch, opened):
    """As the window does it: "quit", then ``stop``; the backend's thread is over at once, nothing is tried again."""
    t, _calls = fake_tunnels(monkeypatch, [[]])
    scans = []
    monkeypatch.setattr(discovery, "find_phone", lambda *a, **k: scans.append(1))
    box = {}
    b = threading.Thread(target=mirror.run_backend, args=(box, 900, threading.Event(), None, t), daemon=True)
    b.start()
    while not scans:
        time.sleep(0.01)
    time.sleep(0.2)
    box["quit"] = True
    t.stop()
    b.join(3)
    assert not b.is_alive() and "error" not in box and len(scans) == 1


def test_the_window_stops_it(monkeypatch, tmp_path):
    from phonyscreen import viewer
    from tests.test_overlays import run_window

    class Link:
        stopped = 0

        def stop(self):
            self.stopped += 1

    link, real = Link(), viewer.main
    monkeypatch.setattr(viewer, "main", lambda argv: real(argv, prepare=link))
    run_window(monkeypatch, tmp_path, lambda m: None, cfg={"tips_shown": True})
    assert link.stopped == 1


def test_the_process_ends_whatever_a_thread_still_waits_for():
    """The safety net: Python waits for its worker threads at the end, here for one that would take a minute."""
    code = ("import asyncio, sys, time, threading\n"
            "from concurrent.futures import ThreadPoolExecutor\n"
            "from phonyscreen import launcher\n"
            "ThreadPoolExecutor(1).submit(time.sleep, 60)\n"
            "launcher.leave(3, after=0.5)\n"
            "sys.exit(3)\n")
    t0 = time.perf_counter()
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, timeout=50, capture_output=True, text=True)
    assert done.returncode == 3 and time.perf_counter() - t0 < 30
