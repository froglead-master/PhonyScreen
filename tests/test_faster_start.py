"""Faster starts (v0.7 R6 follow-up): connecting begins while the window loads, the disk image is asked about
in-process, and a known Wi-Fi address goes straight to the tunnel."""

import asyncio
import threading
import time

import pytest

from phonyscreen import discovery, launcher, mirror
from tests.test_recovery import fake_tunnels


def test_early_open_hands_its_result_and_progress_to_the_backend(monkeypatch):
    phone = {"UniqueDeviceID": "x"}
    t, calls = fake_tunnels(monkeypatch, [[phone]])
    gate = threading.Event()
    real = launcher.start_usb_tunnel

    def slow_tunnel(*a, **k):
        gate.wait(5)
        return real(*a, **k)

    monkeypatch.setattr(launcher, "start_usb_tunnel", slow_tunnel)
    t.start_early()
    time.sleep(0.2)  # it's under way, before any window asked
    assert calls["tunnel"] == 0
    seen = []
    threading.Timer(0.2, gate.set).start()
    assert t.open(seen.append) == ("fd5f::1", 56517)  # the early result
    assert seen and seen[0].startswith("Looking for your iPhone")  # its last progress shown at once
    assert calls["tunnel"] == 1 and t.opens == 1
    assert getattr(t, "_early_thread", None) is None  # taken over: later opens (reconnects) open as before


def test_early_open_failure_is_raised_by_the_backends_open(monkeypatch):
    t, _calls = fake_tunnels(monkeypatch, [[]])
    monkeypatch.setattr(launcher.Tunnels, "_open", lambda self: (_ for _ in ()).throw(RuntimeError("no phone")))
    t.start_early()
    with pytest.raises(RuntimeError, match="no phone"):
        t.open(lambda s: None)


class FakeRsd:
    def __init__(self, addr=None):
        self.addr, self.closed, self.connected = addr, False, False

    async def connect(self):
        self.connected = True

    async def close(self):
        self.closed = True


class Link:
    def __init__(self, ran=True):
        self.calls, self.ran = [], ran

    def mount(self, addr, needed=False):
        self.calls.append((addr, needed))
        return self.ran


def run(coro):
    return asyncio.run(coro)


def test_disk_image_asked_first(monkeypatch):
    monkeypatch.setattr(mirror, "RemoteServiceDiscoveryService", FakeRsd)
    rsd, link = FakeRsd(), Link()

    async def mounted(r):
        return True

    monkeypatch.setattr(mirror, "disk_image_mounted", mounted)
    assert run(mirror.ensure_disk_image(rsd, ("h", 1), link)) is rsd and link.calls == []  # mounted: no helper

    async def not_mounted(r):
        return False

    monkeypatch.setattr(mirror, "disk_image_mounted", not_mounted)
    fresh = run(mirror.ensure_disk_image(rsd, ("h", 1), link))
    assert link.calls == [(("h", 1), True)]  # not mounted: the helper mounts it, whatever the last connection
    assert rsd.closed and fresh is not rsd and fresh.connected  # a fresh RSD lists the image's services

    async def broken(r):
        raise OSError("no answer")

    monkeypatch.setattr(mirror, "disk_image_mounted", broken)
    quiet = Link(ran=False)  # the last connection had video: the helper doesn't run
    rsd2 = FakeRsd()
    assert run(mirror.ensure_disk_image(rsd2, ("h", 1), quiet)) is rsd2 and quiet.calls == [(("h", 1), False)]
    assert not rsd2.closed


def test_known_wifi_address_goes_straight_to_the_tunnel(monkeypatch):
    t, calls = fake_tunnels(monkeypatch, [[]])
    t.cfg.update(udid="u1", wifi_ip="10.0.0.7")
    monkeypatch.setattr(discovery, "answers", lambda host, timeout=1.5, stopped=None: host == "10.0.0.7")
    looked = []
    monkeypatch.setattr(discovery, "find_phone", lambda udid, ip, knocked=False: looked.append(ip))
    opened = []

    def wifi_tunnel(ip, job=None, on_line=None, **_k):
        opened.append(ip)

        class P:
            pid = 1

            def poll(self):
                return None

        return P(), "fd00::1", "5000"

    monkeypatch.setattr(launcher, "start_wifi_tunnel", wifi_tunnel)
    assert t.open(lambda s: None) == ("fd00::1", 5000)
    assert opened == ["10.0.0.7"] and looked == []  # no separate session to check the UDID first


def test_firewall_rule_runs_beside_the_connecting(monkeypatch):
    import threading

    gate = threading.Event()
    done = []

    def slow_rule():
        gate.wait(5)
        done.append(True)

    monkeypatch.setattr(launcher, "ensure_firewall_rule", slow_rule)
    monkeypatch.setattr(launcher, "_firewall", None)
    launcher.start_firewall_rule()  # returns at once: connecting starts while the rule is made
    assert done == []
    t, _ = fake_tunnels(monkeypatch, [[{"UniqueDeviceID": "u1"}]])

    class P:
        pid = 1

        def poll(self):
            return None

    def usb_tunnel(udid, job=None, on_line=None, **_k):
        gate.set()  # the tunnel is up; the rule finishes now
        return P(), "fd00::1", "5000"

    monkeypatch.setattr(launcher, "start_usb_tunnel", usb_tunnel)
    monkeypatch.setattr(launcher, "remember_usb_phone", lambda cfg, dev: None)
    assert t.open(lambda s: None) == ("fd00::1", 5000)
    assert done == [True]  # open waited for the rule before the video could come in
    launcher.firewall_rule_ready()  # (nothing left to wait for)
