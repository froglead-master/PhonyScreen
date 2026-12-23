"""Faster starts, round 2 (v0.7 R6): a tunnel helper loaded ahead of time (standby.py) in the launcher and in the
Tunnel service, the USB list asked in-process, the disk image read from the listed services, and an earlier
PhonyScreen closing while the iPhone is found."""

import asyncio
import io
import json
import sys
import threading
import time

import pytest

from phonyscreen import launcher, mirror, standby, tunnelsvc
from tests.test_recovery import fake_tunnels

windows = pytest.mark.skipif(sys.platform != "win32", reason="named pipes: Windows")

# a waiting helper like ``pmd3-wait``: loads, reads its command line, then prints it like a tunnel helper would
FAKE_WAIT = ("import sys, json\nfrom phonyscreen.standby import read_command\n"
             "args = read_command(sys.stdin)\n"
             "if args is None: sys.exit(0)\n"
             "print('fd00::1 54321' if '--mobdev2-host' in args else 'ran ' + ' '.join(args), flush=True)\n"
             "print('waited', file=sys.stderr, flush=True)\n")


def fake_wait_cmd():
    return [sys.executable, "-c", FAKE_WAIT]


def test_read_command_takes_one_list_of_strings_only():
    assert standby.read_command(io.StringIO(json.dumps(["lockdown", "start-tunnel"]) + "\n")) == [
        "lockdown", "start-tunnel"]
    for bad in ("", "\n", "not json\n", "{}\n", "[]\n", "[1, 2]\n", '"lockdown"\n'):
        assert standby.read_command(io.StringIO(bad)) is None


def test_a_waiting_helper_runs_the_command_it_is_handed():
    s = standby.Standby(fake_wait_cmd)
    assert s.take(["x"]) is None  # none started: the caller starts its helper as before
    s.warm()
    first = s.proc
    s.warm()
    assert s.proc is first  # one at a time
    proc = s.take(["usbmux", "list"])
    assert proc is first and s.proc is None
    assert proc.stdout.readline().strip() == "ran usbmux list"
    assert proc.stderr.readline().strip() == "waited"
    assert proc.wait(10) == 0
    assert s.take(["again"]) is None  # used up


def test_an_unused_waiting_helper_ends_when_closed():
    s = standby.Standby(fake_wait_cmd)
    s.warm()
    proc = s.proc
    s.close()
    assert proc.poll() is not None and s.proc is None


def test_pmd3_wait_runs_pymobiledevice3_with_the_command_handed_over():
    """The real thing: ``phonyscreen.py pmd3-wait`` loads pymobiledevice3 and runs what it's handed."""
    s = standby.Standby(launcher.pmd3_wait_cmd)
    s.warm()
    proc = s.take(["version"])
    out, err = proc.communicate(timeout=60)
    assert proc.returncode == 0 and out.strip(), (proc.returncode, out, err[-2000:])  # pymobiledevice3's version
    closed = standby.Standby(launcher.pmd3_wait_cmd)
    closed.warm()
    p = closed.proc
    closed.close()  # closed unused: it ends without running anything (still loading: ended after 2 s)
    p.wait(60)
    assert p.poll() is not None


def test_tunnel_helpers_come_from_the_waiting_one(monkeypatch):
    s = standby.Standby(fake_wait_cmd)
    s.warm()
    waiting = s.proc
    monkeypatch.setattr(launcher, "STANDBY", s)
    monkeypatch.setattr(launcher, "USE_SERVICE", False)
    proc, host, port = launcher.start_wifi_tunnel("10.0.0.7")
    assert proc is waiting and (host, port) == ("fd00::1", "54321")
    proc.wait(10)


@windows
def test_the_service_hands_a_request_to_its_waiting_helper():
    name = f"{tunnelsvc.PIPE_NAME}.test{time.monotonic_ns()}"
    started = []

    def command(args):
        started.append(args)
        return [sys.executable, "-c", "print('not the waiting one')"]

    srv = tunnelsvc.PipeServer(command, name=name, idle=2.0, wait_command=fake_wait_cmd)
    t = threading.Thread(target=srv.serve, daemon=True)
    t.start()
    assert srv.ready.wait(5)
    waiting = srv.standby.proc
    assert waiting is not None and waiting.poll() is None  # loading as the service starts
    h = tunnelsvc.ServiceHelper({"op": "wifi", "ip": "192.168.50.115"}, name=name, verify=False)
    assert h.stdout.readline().strip() == "fd00::1 54321"
    assert h.pid == waiting.pid and started == []  # the checked command line went to the waiting helper
    assert h.wait(10) == 0
    h2 = tunnelsvc.ServiceHelper({"op": "usb"}, name=name, verify=False)
    assert h2.stdout.readline().strip() == "not the waiting one"  # none waiting: started as before
    h2.wait(10)
    t.join(8)
    assert not t.is_alive()


def test_usb_phones_asks_usbmuxd_in_process(monkeypatch):
    from pymobiledevice3 import usbmux

    class Dev:
        def __init__(self, serial, kind):
            self.serial, self.connection_type = serial, kind

        @property
        def is_usb(self):
            return self.connection_type == "USB"

    async def listed(usbmux_address=None):
        return [Dev("u1", "USB"), Dev("u2", "Network")]

    monkeypatch.setattr(usbmux, "list_devices", listed)
    assert launcher.usb_phones() == [{"UniqueDeviceID": "u1", "ConnectionType": "USB"}]

    async def no_usbmuxd(usbmux_address=None):
        raise ConnectionRefusedError("no usbmuxd")

    monkeypatch.setattr(usbmux, "list_devices", no_usbmuxd)
    assert launcher.usb_phones() == []


def test_listed_display_service_means_the_image_is_mounted(monkeypatch):
    class Rsd:
        peer_info = {"Services": {mirror.DISPLAY_SERVICE: {}, "com.apple.mobile.lockdown.remote.trusted": {}}}

    async def never(rsd):
        raise AssertionError("not asked")

    class Link:
        def mount(self, addr, needed=False):
            raise AssertionError("no mount")

    monkeypatch.setattr(mirror, "disk_image_mounted", never)
    rsd = Rsd()
    assert asyncio.run(mirror.ensure_disk_image(rsd, ("h", 1), Link())) is rsd
    assert mirror.listed_services(object()) == set()


def test_an_earlier_phonyscreen_closes_while_the_iphone_is_found(monkeypatch):
    t, calls = fake_tunnels(monkeypatch, [[{"UniqueDeviceID": "u1", "ConnectionType": "USB"}]])
    t.took_over = False
    order = []
    gone = threading.Event()

    def take_over():
        threading.Event().wait(0.3)  # (fake_tunnels replaces time.sleep)
        order.append("taken over")
        gone.set()
        t.took_over = True

    monkeypatch.setattr(t, "_take_over", take_over)
    real_usb = launcher.usb_phones

    def usb():
        order.append("usb listed" if not gone.is_set() else "usb listed late")
        return real_usb()

    monkeypatch.setattr(launcher, "usb_phones", usb)
    real_tunnel = launcher.start_usb_tunnel

    def tunnel(udid, job=None, on_line=None, **_k):
        order.append("tunnel")
        return real_tunnel(udid, job, on_line)

    monkeypatch.setattr(launcher, "start_usb_tunnel", tunnel)
    assert t.open(lambda s: None)
    assert order == ["usb listed", "taken over", "tunnel"]  # found meanwhile; the tunnel only once it's gone


def test_an_earlier_phonyscreen_that_stays_says_so(monkeypatch):
    t, _calls = fake_tunnels(monkeypatch, [[{"UniqueDeviceID": "u1", "ConnectionType": "USB"}]])
    t.took_over = False

    def stays():
        raise RuntimeError("another PhonyScreen is still running and didn't close")

    monkeypatch.setattr(t, "_take_over", stays)
    with pytest.raises(RuntimeError, match="still running"):
        t.open(lambda s: None)


def test_waiting_helpers_are_tunnel_helpers_to_a_new_launch():
    """``pmd3-wait`` names no tunnel: it must never pass for a PhonyScreen window (the takeover would close the
    service's live tunnel), and one left by a PhonyScreen that's gone or closing ends like any tunnel helper."""
    from phonyscreen import instances

    exe = r"C:\Program Files\PhonyScreen\PhonyScreen.exe"
    procs = [{"pid": 10, "ppid": 1, "name": "PhonyScreen.exe", "cmd": f'"{exe}" tunnel-service'},
             {"pid": 11, "ppid": 10, "name": "PhonyScreen.exe", "cmd": f'"{exe}" pmd3-wait'},  # the service's
             {"pid": 30, "ppid": 1, "name": "PhonyScreen.exe", "cmd": f'"{exe}"'},  # an earlier window
             {"pid": 31, "ppid": 30, "name": "PhonyScreen.exe", "cmd": f'"{exe}" pmd3-wait'},  # its helper
             {"pid": 41, "ppid": 99, "name": "PhonyScreen.exe", "cmd": f'"{exe}" pmd3-wait'},  # starter gone
             {"pid": 20, "ppid": 1, "name": "PhonyScreen.exe", "cmd": f'"{exe}"'},  # the new window
             {"pid": 21, "ppid": 20, "name": "PhonyScreen.exe", "cmd": f'"{exe}" pmd3-wait'}]  # its own
    viewers, helpers = instances.classify(procs, 20, {1, 10, 11, 20, 21, 30, 31, 41}, (exe.lower(),))
    assert [v["pid"] for v in viewers] == [30]
    assert sorted(h["pid"] for h in helpers) == [31, 41]


@pytest.mark.parametrize("out, ok", [("allow=1\n", True), ("allow=0\n", False), ("allow=2", False), ("", False),
                                     ("WARNING: x\r\nallow=1\r\n", True), (None, False)])
def test_rule_in_place(out, ok):
    assert launcher.rule_in_place(out) is ok


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Firewall")
@pytest.mark.parametrize("answer, changed", [("allow=1", False), ("allow=0", True)])
def test_the_firewall_rule_is_left_alone_when_it_is_in_place(monkeypatch, answer, changed):
    """Deleting and adding it again at every start changed the firewall's rules under a live Wi-Fi tunnel."""
    import subprocess

    ran = []

    def run(cmd, **kw):
        ran.append(cmd[0])
        out = answer if cmd[0] == "powershell" else ""
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(launcher.subprocess, "run", run)
    launcher.ensure_firewall_rule()
    assert ran == (["powershell", "netsh", "netsh"] if changed else ["powershell"])
