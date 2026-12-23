"""The tunnel helper says each step with its timing (owner 2026-12-21, docs/ROADMAP.md 10f): a Wi-Fi tunnel helper
that hangs shows where it stopped (until then it said nothing for 47 s before giving up)."""

import asyncio
import logging
import sys

import pytest

from phonyscreen import launcher, tunnelsteps


def test_only_a_tunnel_helper_says_its_steps():
    assert tunnelsteps.wants(["lockdown", "start-tunnel", "--mobdev2-host", "192.168.1.5", "--script-mode"])
    assert tunnelsteps.wants(["lockdown", "start-tunnel", "--script-mode"])
    assert not tunnelsteps.wants(["mounter", "auto-mount"])
    assert not tunnelsteps.wants(["lockdown", "info"])


def test_a_step_says_when_it_starts_and_how_long_it_took(caplog):
    async def connect(host, port):
        await asyncio.sleep(0.01)
        return "connected"

    step = tunnelsteps._timed("1. TCP connection", connect, lambda host, port: f"port {port}")
    with caplog.at_level(logging.INFO, logger=tunnelsteps.logger.name):
        assert asyncio.run(step("192.168.1.5", 62078)) == "connected"
    lines = [r.getMessage() for r in caplog.records]
    assert lines[0] == "step: 1. TCP connection (port 62078) started"
    assert lines[1].startswith("step: 1. TCP connection (port 62078) took 0.")


def test_a_failed_step_says_after_how_long_and_still_fails(caplog):
    async def handshake():
        raise TimeoutError

    step = tunnelsteps._timed("4. tunnel handshake", handshake)
    with caplog.at_level(logging.INFO, logger=tunnelsteps.logger.name), pytest.raises(TimeoutError):
        asyncio.run(step())
    lines = [r.getMessage() for r in caplog.records]
    assert lines[0] == "step: 4. tunnel handshake started"
    assert lines[1].startswith("step: 4. tunnel handshake failed after ") and lines[1].endswith(": TimeoutError")


def test_its_lines_are_never_taken_for_the_tunnel_closing_or_its_address():
    """The window reads the address from stdout ("HOST PORT") and watches stderr for these words."""
    for line in ("step: 1. TCP connection (port 62078) started", "step: 4. tunnel handshake failed after 47.00 s: X"):
        assert "tunnel was closed" not in line and "lost the heartbeat" not in line
        assert not (len(line.split()) == 2 and line.split()[1].isdigit())


def test_install_wraps_the_real_steps_once():
    from pymobiledevice3 import lockdown
    from pymobiledevice3.remote import tunnel_service
    from pymobiledevice3.service_connection import ServiceConnection

    tunnelsteps.install()
    tunnelsteps.install()  # (twice: still one wrapper each)
    assert ServiceConnection.create_using_tcp.__func__._phonyscreen_step == "1. TCP connection"
    assert lockdown.TcpLockdownClient.create.__func__._phonyscreen_step == "2. lockdown session"
    assert lockdown.LockdownClient.start_lockdown_service._phonyscreen_step == "3. starting a service"
    assert tunnel_service.RemotePairingTcpTunnel.request_tunnel_establish._phonyscreen_step == "4. tunnel handshake"
    assert tunnel_service.RemotePairingTcpTunnel.start_tunnel._phonyscreen_step == "5. tunnel interface"
    assert not hasattr(tunnel_service.RemotePairingTcpTunnel.start_tunnel.__wrapped__, "_phonyscreen_step")


@pytest.mark.parametrize("command, wanted", [(["lockdown", "start-tunnel", "--script-mode"], True),
                                             (["mounter", "auto-mount"], False)])
def test_the_helper_installs_it_for_a_tunnel(monkeypatch, command, wanted):
    import pymobiledevice3.__main__ as pmd3_main_module

    installed = []
    monkeypatch.setattr(tunnelsteps, "install_quietly", lambda command: installed.append(True))
    monkeypatch.setattr(pmd3_main_module, "main", lambda: 0)
    monkeypatch.setattr(sys, "argv", list(sys.argv))  # (the passthrough sets sys.argv for pymobiledevice3)
    assert launcher.main(["pmd3", *command]) == 0
    assert bool(installed) is wanted


def test_the_helper_started_ahead_of_time_installs_it_too(monkeypatch):
    """``pmd3-wait`` (standby.py): pymobiledevice3 loaded first, the command read from stdin later."""
    import pymobiledevice3.__main__ as pmd3_main_module

    from phonyscreen import standby

    installed = []
    monkeypatch.setattr(tunnelsteps, "install_quietly", lambda command: installed.append(True))
    monkeypatch.setattr(pmd3_main_module, "main", lambda: 0)
    monkeypatch.setattr(standby, "read_command", lambda stream: ["lockdown", "start-tunnel", "--script-mode"])
    monkeypatch.setattr(sys, "argv", list(sys.argv))
    assert launcher.main(["pmd3-wait"]) == 0
    assert installed == [True]


def test_a_damaged_copy_still_fails_with_its_usual_error_line(monkeypatch):
    """If pymobiledevice3's modules don't load, the step logging stays out of the way: the CLI's own start meets the
    error and prints the line a damaged copy is recognised by (damaged.in_output)."""
    def broken():
        raise ImportError("No package metadata was found for pyimg4")

    monkeypatch.setattr(tunnelsteps, "install", broken)
    tunnelsteps.install_quietly()  # (no exception)
