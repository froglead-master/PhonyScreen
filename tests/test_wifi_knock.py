"""An asleep iPhone answers a second knock (discovery.knock, 2026-12-14): its Wi-Fi misses the first connection
attempt, and Windows sends that attempt's SYN again only after 3 s."""

import asyncio
import socket
import time

from phonyscreen import discovery, launcher
from tests.test_recovery import fake_tunnels


def test_a_later_knock_gets_in_when_the_first_is_lost(monkeypatch):
    tries = []

    async def port_open(host, port=discovery.LOCKDOWN_PORT, timeout=discovery.PROBE_TIMEOUT):
        tries.append(time.monotonic())
        if len(tries) == 1:  # the SYN the asleep phone missed: nothing comes back before the timeout
            await asyncio.sleep(timeout)
            return False
        await asyncio.sleep(0.03)
        return True

    monkeypatch.setattr(discovery, "port_open", port_open)
    t0 = time.monotonic()
    assert discovery.answers("10.0.0.7")
    took = time.monotonic() - t0
    assert len(tries) == 2 and took < 0.8  # the second knock, ~0.4 s in (a single try waited 1.5 s, then failed)


def test_nobody_there_means_no_after_the_timeout(monkeypatch):
    starts = []
    t0 = time.monotonic()

    async def port_open(host, port=discovery.LOCKDOWN_PORT, timeout=discovery.PROBE_TIMEOUT):
        starts.append(round(time.monotonic() - t0, 3))
        await asyncio.sleep(timeout)
        return False

    monkeypatch.setattr(discovery, "port_open", port_open)
    assert not asyncio.run(discovery.knock("10.0.0.7", timeout=1.0, every=0.3))
    took = time.monotonic() - t0
    # tries at about 0, 0.3, 0.6 (and 0.9 s when the timer is on time: Windows' waits end up to ~16 ms late,
    # and a try with 0.05 s or less left isn't started; 15 of 100 quiet runs made 3 tries, roadmap 10f), all
    # ending by the timeout
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert starts[0] < 0.1 and len(starts) in (3, 4), f"tries at {starts}"
    assert all(0.25 < g < 0.4 for g in gaps), f"tries at {starts}"
    assert 0.9 < took < 1.5, f"the knock took {took:.3f} s (tries at {starts})"


def test_knock_on_real_sockets():
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen()
        port = srv.getsockname()[1]
        assert asyncio.run(discovery.knock("127.0.0.1", port, timeout=1.0))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        closed = s.getsockname()[1]  # bound, not listening: refused
    t0 = time.monotonic()
    assert not asyncio.run(discovery.knock("127.0.0.1", closed, timeout=0.6, every=0.2))
    assert time.monotonic() - t0 < 2.0


def test_an_address_that_did_not_answer_is_scanned_not_knocked_again(monkeypatch):
    t, _calls = fake_tunnels(monkeypatch, [[]])
    t.cfg.update(udid="u1", wifi_ip="10.0.0.7")
    monkeypatch.setattr(discovery, "answers", lambda host, timeout=2.0, stopped=None: False)
    asked = []

    def find_phone(udid, ip, knocked=False, stopped=None):
        asked.append((ip, knocked))
        return ip, udid

    monkeypatch.setattr(discovery, "find_phone", find_phone)

    class P:
        pid = 1

        def poll(self):
            return None

    monkeypatch.setattr(launcher, "start_wifi_tunnel", lambda ip, job=None, on_line=None, stopped=None: (P(), "fd00::1", "5000"))
    assert t.open(lambda s: None) == ("fd00::1", 5000)
    assert asked == [("10.0.0.7", True)]

    knocks = []

    async def no_knock(host, *a, **kw):
        knocks.append(host)
        return False

    async def responders(hosts):
        return ["10.0.0.7"] if "10.0.0.7" in hosts else []

    async def mine(host, udid):
        return "u1"

    monkeypatch.setattr(discovery, "knock", no_knock)
    monkeypatch.setattr(discovery, "responders", responders)
    monkeypatch.setattr(discovery, "is_my_phone", mine)
    monkeypatch.setattr(discovery, "local_subnets", lambda: [__import__("ipaddress").IPv4Network("10.0.0.0/24")])
    assert asyncio.run(discovery.find_phone_async("u1", "10.0.0.7", knocked=True)) == ("10.0.0.7", "u1")
    assert knocks == []  # scanned with the rest, no second knock


def test_knocking_lasts_long_enough_for_an_asleep_iphone():
    """2 s missed the installed 0.7.1's first start (the scan found the iPhone 5 s later)."""
    import inspect

    assert discovery.KNOCK_SECONDS == 4.5
    assert inspect.signature(discovery.knock).parameters["timeout"].default == discovery.KNOCK_SECONDS
    assert inspect.signature(discovery.answers).parameters["timeout"].default == discovery.KNOCK_SECONDS
