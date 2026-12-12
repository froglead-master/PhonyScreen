"""The USB tunnel helper listens on no TCP port (security report 2026-12-11, GHSA-5f6h-vhx8-crr5).

Until 0.5 PhonyScreen ran pymobiledevice3's ``remote tunneld`` for USB: a web server on 127.0.0.1:49151
with no authentication and no Host or Origin check, so any local program, and a web page through a
WebSocket or DNS rebinding, could reach the phone's developer services or shut the tunnel down. Now
USB uses ``lockdown start-tunnel --script-mode`` like Wi-Fi. This runs the real pymobiledevice3 command
line with the launcher's arguments, only the phone side faked (no phone, no admin rights), and checks
the helper's process listens on nothing while its tunnel is up."""

import subprocess
import sys

import pytest

from phonyscreen import instances, launcher, tunnelsvc

windows = pytest.mark.skipif(sys.platform != "win32", reason="netstat -ano: Windows")

UDID = "00008150-001A2B3C4D5E6F70"

# Runs pymobiledevice3's CLI as the helper does, with the phone (usbmux, CoreDeviceProxy, the tunnel)
# replaced by stand-ins; everything else (typer, the dependencies, tunnel_task) is the real code
FAKE_PHONE = r"""
import asyncio, contextlib, sys, types
import pymobiledevice3.cli.cli_common as cc
import pymobiledevice3.cli.lockdown as cl
import pymobiledevice3.cli.remote as cr

type(cc.OSUTILS).is_admin = property(lambda self: True)

class Lockdown:
    udid = sys.argv[1]
    identifier = udid
    async def close(self):
        pass
    async def aclose(self):
        pass

async def create_using_usbmux(*a, **k):
    return Lockdown()

class Proxy:
    remote_identifier = sys.argv[1]
    @classmethod
    async def create(cls, provider):
        return cls()

@contextlib.asynccontextmanager
async def start_tunnel(service, **k):
    async def wait_closed():
        await asyncio.sleep(3600)
    yield types.SimpleNamespace(address="fd00::1", port=50123, client=types.SimpleNamespace(wait_closed=wait_closed))

cc.create_using_usbmux = create_using_usbmux
cl.CoreDeviceTunnelProxy = Proxy
cr.start_tunnel = start_tunnel
from pymobiledevice3.__main__ import main
sys.argv = ["pymobiledevice3", *sys.argv[2:]]
sys.exit(main())
"""


def tree(pid: int) -> set[int]:
    """``pid`` and its descendants (a venv's python.exe is a launcher that starts the real one)."""
    procs = instances.list_processes()
    pids = {pid}
    while True:
        more = {p["pid"] for p in procs if p["ppid"] in pids} - pids
        if not more:
            return pids
        pids |= more


def listening_ports(pid: int) -> list[str]:
    pids = {str(p) for p in tree(pid)}
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True).stdout
    out += subprocess.run(["netstat", "-ano", "-p", "TCPv6"], capture_output=True, text=True).stdout
    found = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 5 and parts[3] == "LISTENING" and parts[4] in pids:
            found.append(parts[1])
    return found


def test_usb_helper_is_start_tunnel_not_tunneld():
    for udid in (UDID, None):
        args = launcher.usb_tunnel_args(udid)
        assert args[:2] == ["lockdown", "start-tunnel"] and "--script-mode" in args
        assert "tunneld" not in " ".join(args)
        assert tunnelsvc.helper_args(tunnelsvc.op_for(args)) == args  # the service runs the same


@windows
def test_the_listening_check_sees_a_listener():
    code = "import socket, time\ns = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(); print('up', flush=True); time.sleep(60)"
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "up"
        assert listening_ports(p.pid)
    finally:
        p.kill()
        p.wait(5)


@windows
def test_usb_tunnel_helper_listens_on_no_port():
    args = launcher.usb_tunnel_args(UDID)
    p = subprocess.Popen([sys.executable, "-c", FAKE_PHONE, UDID, *args], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True)
    try:
        line = p.stdout.readline().strip()
        assert line == "fd00::1 50123", (line, p.poll(), p.stderr.read() if p.poll() is not None else "")
        assert p.poll() is None  # the tunnel is up and the helper holds it
        assert listening_ports(p.pid) == []
    finally:
        p.kill()
        p.wait(5)


@windows
def test_the_old_tunneld_helper_would_fail_this_check():
    """The same check on what 0.5 and older ran for USB (monitors off: no phone needed)."""
    import socket
    import time

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    args = ["remote", "tunneld", "--port", str(port), "--no-usb", "--no-wifi", "--no-usbmux", "--no-mobdev2"]
    p = subprocess.Popen([sys.executable, "-c", FAKE_PHONE, UDID, *args], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    try:
        deadline = time.time() + 30
        found = []
        while not found and time.time() < deadline and p.poll() is None:
            time.sleep(0.5)
            found = listening_ports(p.pid)
        assert any(a.endswith(f":{port}") for a in found)
    finally:
        p.kill()
        p.wait(5)
