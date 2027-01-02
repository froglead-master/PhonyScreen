"""A VPN, proxy or firewall blocks the tunnel (#393, 0.9.2): the card names it only when Windows refuses the connection to the
tunnel's own address. The same numbers from a file, the Tunnel service's pipe or the Wi-Fi search never show it. The errors are made
up: which of the two numbers a really blocked connection gives isn't confirmed yet, so any other one must be in the log too."""
import asyncio
import ctypes
import ipaddress
import logging
import os
import re
import sys
import threading
import time

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pytest  # noqa: E402
from pymobiledevice3.remote.remote_service_discovery import RemoteServiceDiscoveryService  # noqa: E402

from phonyscreen import config, connectproblem as cp, discovery, launcher, mirror, tunnelblock, tunnelsvc  # noqa: E402
from tests.test_recovery import fake_tunnels  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows' error numbers")
TUNNEL = "fd12:3456:789a::1"


def refuse(monkeypatch, number, asked=None):
    """Every new connection fails with this number, as asyncio raises it."""
    async def open_connection(host, *a, **k):
        if asked is not None:
            asked.append(host)
        raise ctypes.WinError(number)

    monkeypatch.setattr(asyncio, "open_connection", open_connection)


def connect_error():
    with pytest.raises(Exception) as e:
        asyncio.run(tunnelblock.connect(RemoteServiceDiscoveryService((TUNNEL, 1)), 5.0))
    return e.value


# -- the tunnel's own address ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("number", [10013, 5])
@pytest.mark.parametrize("kind, said", [(53, "yes (type 53)"), (71, "no (type 71)"), (None, "unknown")])
def test_refused_at_the_tunnels_address(monkeypatch, caplog, number, kind, said):
    asked: list = []
    refuse(monkeypatch, number, asked)
    monkeypatch.setattr(tunnelblock, "_internet_adapter_type", lambda: kind)
    with caplog.at_level(logging.INFO):
        e = connect_error()
    assert asked == [TUNNEL]
    assert cp.explain(e) is cp.BLOCKED and not cp.BLOCKED.hold and not cp.BLOCKED.setup  # (a VPN or not: the same words)
    lines = [r.getMessage() for r in caplog.records]
    assert lines == [f"Windows blocked the connection to the tunnel ({number}); internet traffic goes through a VPN or proxy adapter: {said}"]
    assert mirror.describe(e) == f"TunnelBlockedError: Windows blocked the connection to the tunnel ({number})"
    assert mirror.is_link_error(e)  # (one line in the log, no traceback)


def test_the_card_and_get_help():
    assert cp.BLOCKED.text == ("Windows blocked the connection to your iPhone. A VPN, proxy or firewall on this PC can cause this. "
                               "Get help shows what to change.")
    assert cp.BLOCKED.short == "Blocked by a VPN, proxy or firewall?"
    assert cp.guide_url(cp.BLOCKED).endswith("/docs/SETUP.md#a-vpn-or-proxy-blocks-the-connection")
    guide = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "docs", "SETUP.md"), encoding="utf-8").read()
    assert "\n## A VPN or proxy blocks the connection\n" in guide


@pytest.mark.parametrize("number", [1231, 10051, 10049, 87])
def test_another_number_is_in_the_log_with_its_connection(monkeypatch, caplog, number):
    refuse(monkeypatch, number)
    with caplog.at_level(logging.INFO):
        e = connect_error()
    assert cp.explain(e) is not cp.BLOCKED
    (line,) = [r.getMessage() for r in caplog.records]
    assert re.fullmatch(rf"connecting to the tunnel: its address didn't answer after \d+\.\d s: OSError {number}", line), line


def test_no_answer_is_in_the_log(monkeypatch, caplog):
    async def never(*a, **k):
        await asyncio.sleep(60)

    monkeypatch.setattr(asyncio, "open_connection", never)
    with caplog.at_level(logging.INFO), pytest.raises(asyncio.TimeoutError):
        asyncio.run(tunnelblock.connect(RemoteServiceDiscoveryService((TUNNEL, 1)), 0.2))
    assert "its address didn't answer" in caplog.text and "TimeoutError" in caplog.text


# -- the same numbers from somewhere else -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("number", [10013, 5])
def test_a_file_read_while_connecting(monkeypatch, caplog, number):
    """The tunnel's address answers; then a file (a pairing record, say) may not be opened."""
    class Stream:
        def close(self):
            pass

        async def wait_closed(self):
            pass

    async def open_connection(*a, **k):
        return Stream(), Stream()

    async def handshake(self):
        raise OSError(13, "Access is denied", r"C:\made\up.plist", number)

    monkeypatch.setattr(asyncio, "open_connection", open_connection)
    monkeypatch.setattr("pymobiledevice3.remote.remotexpc.RemoteXPCConnection._do_handshake", handshake)
    with caplog.at_level(logging.INFO):
        e = connect_error()
    assert isinstance(e, PermissionError) and e.winerror == number and cp.explain(e) is cp.UNKNOWN
    assert "its address answered, but it failed" in caplog.text and f"PermissionError {number}" in caplog.text
    assert "blocked" not in caplog.text and "made" not in caplog.text  # (never the file's name)


@pytest.mark.parametrize("number", [10013, 5])
def test_the_number_alone_never_shows_it(number):
    e = ctypes.WinError(number)
    assert cp.explain(e) is cp.UNKNOWN
    outer = RuntimeError("something around it")
    outer.__cause__ = e
    assert cp.explain(outer) is cp.UNKNOWN


@pytest.mark.parametrize("number", [10013, 5])
def test_the_services_pipe(monkeypatch, number):
    def no_pipe(*a, **k):
        raise ctypes.WinError(number)

    monkeypatch.setattr(tunnelsvc, "open", no_pipe, raising=False)
    monkeypatch.setattr(tunnelsvc, "start_service", lambda: None)
    with pytest.raises(tunnelsvc.TunnelServiceError) as e:
        tunnelsvc._connect(r"\\.\pipe\PhonyScreen.Test.None", True, 0.0)
    assert e.value.__cause__.winerror == number and cp.explain(e.value) is cp.SERVICE


@pytest.mark.parametrize("number", [10013, 5])
def test_the_search_on_wifi(monkeypatch, caplog, number):
    asked: list = []
    refuse(monkeypatch, number, asked)
    monkeypatch.setattr(discovery, "local_subnets", lambda: [ipaddress.IPv4Network("10.0.0.0/24")])
    with caplog.at_level(logging.INFO):
        assert asyncio.run(discovery.find_phone_async("u1", None)) is None
    assert len(asked) == 254 and "scanning for the iPhone: 254 addresses, 254 blocked by Windows" in caplog.text
    # the whole search, as the launcher does it: the card says what it always said when the iPhone isn't found
    find_phone = discovery.find_phone
    t, _calls = fake_tunnels(monkeypatch, [[]])
    monkeypatch.setattr(discovery, "find_phone", find_phone)  # (the real one, not the fake launcher's)
    t.cfg.update(udid="u1", wifi_ip="10.0.0.7")
    monkeypatch.setattr(discovery, "answers", lambda host, timeout=0.1, stopped=None: False)
    monkeypatch.setattr(launcher, "WIFI_WAIT_SECONDS", -1.0)
    with pytest.raises(RuntimeError) as e:
        t.open(lambda s: None)
    assert cp.explain(e.value) is cp.NO_WIFI


def test_a_usual_search_says_nothing_new(monkeypatch, caplog):
    refuse(monkeypatch, 121)
    monkeypatch.setattr(discovery, "local_subnets", lambda: [ipaddress.IPv4Network("10.0.0.0/28")])
    with caplog.at_level(logging.INFO):
        assert asyncio.run(discovery.find_phone_async("u1", None)) is None
    assert "blocked" not in caplog.text


# -- the six numbers ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("number", [64, 1231, 1232, 1236, 10052, 10064])
def test_network_errors_that_said_something_went_wrong(number):
    assert cp.explain(ctypes.WinError(number)) is cp.NO_ANSWER


# -- it goes on by itself ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("first", [True, False], ids=["at the start", "cut while running"])
def test_connects_by_itself_once_the_vpn_is_off(monkeypatch, first):
    """No click: the tries go on while the card shows, and the first one after the block is gone connects."""
    blocked = threading.Event()
    box, runs, tries = {"status": ""}, [], []
    if first:
        blocked.set()

    class Service:
        async def _open_connection(self, *a, **k):
            tries.append(time.perf_counter())
            if blocked.is_set():
                raise ctypes.WinError(10013)

    class Rsd:
        def __init__(self, addr):
            self.service = Service()

        async def connect(self):
            await self.service._open_connection(TUNNEL, 1)

        async def close(self):
            pass

    class FakeMirror:
        def __init__(self, rsd, target_h):
            self.lost, self._phone_muted, self.frame_seq = None, False, 5
            runs.append(self)

        async def run(self):
            while not box.get("quit"):
                await asyncio.sleep(0.02)
                if blocked.is_set():  # the VPN goes on: the picture stops
                    self.lost = "the phone stopped answering (no answer within 5 s)"
                    return

    class Link:
        def open(self, set_status):
            return ("fd00::1", 1)

        def close(self):
            pass

        def check(self):
            return None

    monkeypatch.setattr(mirror, "RemoteServiceDiscoveryService", Rsd)
    monkeypatch.setattr(mirror, "LeanMirror", FakeMirror)
    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.05,))
    monkeypatch.setattr(mirror, "RECONNECT_STUCK_AFTER", 0.1)
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(tunnelblock, "_internet_adapter_type", lambda: 53)

    def until(what):
        end = time.monotonic() + 15
        while not what() and time.monotonic() < end:
            time.sleep(0.01)
        assert what()

    t = threading.Thread(target=mirror.run_backend, args=(box, 900, threading.Event(), None, Link()), daemon=True)
    t.start()
    try:
        if not first:
            until(lambda: box.get("mirror") is not None)
            blocked.set()
            until(lambda: "error" in box and mirror.reconnect_stuck(box, time.perf_counter()))
            assert mirror.stuck_problem(box) is cp.BLOCKED
        until(lambda: "error" in box and cp.explain(box["error"]) is cp.BLOCKED)
        n = len(tries)
        until(lambda: len(tries) >= n + 3)  # it keeps trying
        until(lambda: box["status"] == "Couldn't connect: " + cp.BLOCKED.text)  # (between two tries; during one: "Starting video...")
        assert "retry_now" not in box and mirror.stuck_problem(box) is cp.BLOCKED  # (the card stays through a try)
        blocked.clear()  # the VPN is off, or lets IPv6 through
        until(lambda: box.get("mirror") is not None)
        assert "error" not in box and "reconnecting" not in box and len(runs) == (1 if first else 2)
    finally:
        box["quit"] = True
        t.join(5)
    assert not t.is_alive()


# -- what the log may say ---------------------------------------------------------------------------------------------------------------
def test_the_adapter_on_this_pc():
    said = tunnelblock.internet_over_vpn()  # (asks Windows for real, sends nothing)
    assert re.fullmatch(r"unknown|(yes|no) \(type \d+\)", said)


def test_trouble_with_the_adapter_never_hides_the_block(monkeypatch):
    def broken():
        raise OSError("no")

    monkeypatch.setattr(tunnelblock, "_internet_adapter_type", broken)
    assert tunnelblock.internet_over_vpn() == "unknown"
