"""Settings › General › "Use only the USB cable" (0.9.0, #282): nothing goes to the iPhone over Wi-Fi, whatever happens, and
the window asks for the cable. ``network`` notes every attempt to reach anything but this PC."""

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
import types

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import config, connectproblem, discovery, failcard, launcher, pairing, mirror, panel, setupwin, style, tray, tunnelsteps, viewer  # noqa: E402
from tests.test_failcard import SCALES, screens  # noqa: E402
from tests.test_lab_smoke import FakeMirror, H, PAD_W, W  # noqa: E402
from tests.windowloop import deadline, find_live, post_quit, wait_until  # noqa: E402

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
PHONE = {"UniqueDeviceID": "00008150-0000000000000001", "ConnectionType": "USB"}
SAVED = {"udid": PHONE["UniqueDeviceID"], "wifi_ip": "192.168.77.20", "wifi_enabled_for": PHONE["UniqueDeviceID"]}
LOCAL = ("127.0.0.1", "::1", "localhost")


class Network:
    """Every try to reach the network, noted (and refused); the real search code runs."""

    def __init__(self, monkeypatch):
        self.tried = []

        def note(host, what):
            if str(host) not in LOCAL:
                self.tried.append((what, str(host)))
                raise OSError("no network in this test")

        real_connect, real_ex, real_popen = socket.socket.connect, socket.socket.connect_ex, subprocess.Popen
        monkeypatch.setattr(socket.socket, "connect", lambda s, a: note(a[0] if isinstance(a, tuple) else "local", "socket")
                            if isinstance(a, tuple) and a[0] not in LOCAL else real_connect(s, a))
        monkeypatch.setattr(socket.socket, "connect_ex", lambda s, a: note(a[0], "socket")
                            if isinstance(a, tuple) and a[0] not in LOCAL else real_ex(s, a))

        async def open_connection(host=None, port=None, *a, **k):
            note(host, "connection")
            raise OSError("not even this PC")

        monkeypatch.setattr(asyncio, "open_connection", open_connection)

        def popen(args, *a, **k):
            words = [str(x) for x in args] if isinstance(args, (list, tuple)) else str(args).split()
            if "--mobdev2-host" in words:
                self.tried.append(("helper", words[words.index("--mobdev2-host") + 1]))
                raise OSError("no helper in this test")
            return real_popen(args, *a, **k)

        monkeypatch.setattr(subprocess, "Popen", popen)
        monkeypatch.setattr(launcher, "start_wifi_tunnel", self._called("start_wifi_tunnel", launcher.start_wifi_tunnel))
        for name in ("answers", "find_phone"):
            monkeypatch.setattr(discovery, name, self._called(name, getattr(discovery, name)))

    def _called(self, name, real):
        def f(*a, **k):
            self.tried.append((name, ""))
            return real(*a, **k)

        return f


@pytest.fixture
def network(monkeypatch):
    monkeypatch.setattr(discovery, "local_subnets", lambda: [__import__("ipaddress").ip_network("192.168.77.0/29")])
    monkeypatch.setattr(discovery, "KNOCK_SECONDS", 0.2)
    monkeypatch.setattr(launcher, "WIFI_WAIT_SECONDS", 1.0)
    monkeypatch.setattr(launcher, "USB_RETURN_SECONDS", 1.0)
    monkeypatch.setattr(launcher, "CABLE_BLINK", 0.3)
    return Network(monkeypatch)


class Cable:
    """The iPhone on the cable or not; the tunnel over it, made up."""

    def __init__(self, monkeypatch, plugged=False):
        self.plugged, self.tunnels, self.helpers = plugged, 0, []
        monkeypatch.setattr(launcher, "usb_phones", lambda *a: [dict(PHONE)] if self.plugged else [])
        monkeypatch.setattr(launcher, "firewall_rule_ready", lambda: None)
        monkeypatch.setattr(launcher.Tunnels, "_take_over", lambda s: setattr(s, "took_over", True))
        monkeypatch.setattr(launcher, "start_usb_tunnel", self.tunnel)

    def tunnel(self, udid, job=None, on_line=None, stopped=None):
        self.tunnels += 1
        p = types.SimpleNamespace(pid=1, code=None, returncode=1)
        p.poll, p.terminate, p.wait, p.kill = lambda: p.code, lambda: setattr(p, "code", 0), lambda timeout=0: 0, lambda: None
        self.helpers.append(p)
        return p, "fd00::1", "50000"

    def pull(self):
        self.plugged = False
        for p in self.helpers:
            p.code = 1


def tunnels(on=True, **kw):
    return launcher.Tunnels({**SAVED, "settings": {"usb_only": on}}, False, None, **kw)


def opening(t):
    got = {}

    def run():
        try:
            got["addr"] = t.open(lambda s: got.setdefault("said", []).append(s))
        except BaseException as e:  # noqa: BLE001 - looked at by the test
            got["error"] = e

    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th, got


# -- the search ----------------------------------------------------------------------------------------------------------
def test_the_guard_sees_the_usual_search(monkeypatch, network):
    """With the switch off the same start does go to the network: the guard isn't blind."""
    Cable(monkeypatch)
    with pytest.raises(RuntimeError):
        tunnels(on=False).open(lambda s: None)
    kinds = {k for k, _h in network.tried}
    assert {"answers", "find_phone", "connection"} <= kinds
    assert ("connection", SAVED["wifi_ip"]) in network.tried  # the saved address
    assert len({h for k, h in network.tried if k == "connection"}) > 1  # and the scan


@pytest.mark.parametrize("early", [False, True], ids=["open", "early start"])
def test_a_start_without_the_cable_only_waits_for_it(monkeypatch, network, early):
    c, t = Cable(monkeypatch), tunnels()
    monkeypatch.setenv("PHONYSCREEN_NO_STANDBY", "1")
    if early:
        t.start_early()
    th, got = opening(t)
    wait_until(lambda: t.waiting_cable, 5, "the wait for the cable")
    for _ in range(3):
        t.wake()  # "Try again"
        time.sleep(0.2)
    assert t.waiting_cable and not got.get("addr") and network.tried == []
    c.plugged = True
    th.join(5)
    assert got["addr"] == ("fd00::1", 50000) and t.mode == "usb" and not t.waiting_cable and network.tried == []


def test_a_lost_connection_waits_for_the_cable_again(monkeypatch, network):
    c, t = Cable(monkeypatch, plugged=True), tunnels()
    assert t.open(lambda s: None) and t.check() is None
    c.pull()
    assert t.check()
    t.close()
    t0 = time.time()
    th, got = opening(t)
    time.sleep(0.15)
    assert not t.waiting_cable  # often gone for a second only: no card yet
    wait_until(lambda: t.waiting_cable, 5, "the card")
    assert time.time() - t0 >= launcher.CABLE_BLINK
    c.plugged = True
    th.join(5)
    assert got["addr"] and c.tunnels == 2 and network.tried == []


def test_closing_the_window_ends_the_wait(monkeypatch, network):
    Cable(monkeypatch)
    t = tunnels()
    th, got = opening(t)
    wait_until(lambda: t.waiting_cable, 5, "the wait")
    t.stop()
    th.join(2)
    assert isinstance(got["error"], launcher.SearchStopped) and network.tried == []


def test_turned_on_during_a_wifi_search_it_ends_and_waits(monkeypatch, network):
    Cable(monkeypatch)
    monkeypatch.setattr(launcher, "WIFI_WAIT_SECONDS", 60.0)
    t = tunnels(on=False)
    th, got = opening(t)
    wait_until(lambda: network.tried, 5, "the Wi-Fi search")
    t.set_cable_only(True)
    wait_until(lambda: t.waiting_cable, 5, "the wait for the cable")
    time.sleep(0.3)
    n = len(network.tried)
    time.sleep(1.5)
    assert len(network.tried) == n and not got.get("addr") and not got.get("error")
    t.stop()
    th.join(3)


def test_turned_on_while_the_tunnel_is_made(monkeypatch, network):
    """Its helper is told to stop; no connection comes out of it."""
    Cable(monkeypatch)
    t = tunnels(on=False)
    monkeypatch.setattr(discovery, "answers", lambda *a, **k: True)

    def tunnel(ip, job=None, on_line=None, stopped=None):
        t.set_cable_only(True)
        assert stopped()
        raise launcher.SearchStopped("stopped")

    monkeypatch.setattr(launcher, "start_wifi_tunnel", tunnel)
    th, got = opening(t)
    wait_until(lambda: t.waiting_cable, 5, "the wait")
    assert not got.get("addr")
    t.stop()
    th.join(3)


def test_turned_off_while_waiting_the_wifi_search_starts(monkeypatch, network):
    Cable(monkeypatch)
    t = tunnels()
    th, got = opening(t)
    wait_until(lambda: t.waiting_cable, 5, "the wait")
    assert network.tried == []
    t.set_cable_only(False)
    wait_until(lambda: network.tried, 3, "the Wi-Fi search")
    t.stop()
    th.join(5)
    assert not t.waiting_cable


def test_a_wifi_connection_doesnt_outlive_the_switch(monkeypatch, network):
    Cable(monkeypatch)
    t = tunnels(on=False)
    t.mode = "wifi"
    assert t.check() is None
    t.set_cable_only(True)
    assert t.check() == "only the USB cable from now on"
    t.mode = "usb"
    assert t.check() is None


def test_an_address_on_the_command_line_isnt_used(monkeypatch, network):
    Cable(monkeypatch)
    seen = {}
    monkeypatch.setattr(launcher, "load_config", lambda: {**SAVED, "settings": {"usb_only": True}})
    monkeypatch.setattr(launcher, "save_config", lambda cfg: seen.setdefault("saved", cfg))
    monkeypatch.setattr(launcher.Tunnels, "start_early", lambda self: None)
    monkeypatch.setattr(viewer, "main", lambda args, prepare: seen.setdefault("t", prepare) and 0)
    launcher.cmd_connect(False, "192.168.77.99", [])
    assert seen["t"].wifi_ip is None and "saved" not in seen


def test_the_iphones_address_never_brings_old_settings_back(monkeypatch, tmp_path):
    """The launcher's copy of the settings is from the start: only what it learned about the iPhone is saved."""
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    config.save_config({**SAVED, "settings": {"usb_only": True, "theme": "dark"}})
    cfg = config.load_config()
    config.update_config(settings={"usb_only": False, "theme": "light"})  # "Use Wi-Fi too", in the window
    cfg.update(wifi_ip="192.168.77.21")
    launcher.keep_phone(cfg)
    now = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert now["settings"] == {"usb_only": False, "theme": "light"} and now["wifi_ip"] == "192.168.77.21"


def test_a_cable_tunnel_never_takes_the_iphone_over_wifi(monkeypatch):
    """Apple's driver lists the same iPhone over Wi-Fi too when Wi-Fi sync is on."""
    from pymobiledevice3 import service_connection, usbmux

    real = usbmux.select_device
    monkeypatch.setattr(usbmux, "select_device", real)
    monkeypatch.setattr(service_connection, "select_device", real)
    over_wifi = types.SimpleNamespace(connection_type="Network", is_usb=False, matches_udid=lambda u: True)
    cable = types.SimpleNamespace(connection_type="USB", is_usb=True, matches_udid=lambda u: True)
    listed = [over_wifi]

    async def list_devices(usbmux_address=None):
        return list(listed)

    monkeypatch.setattr(usbmux, "list_devices", list_devices)
    assert asyncio.run(service_connection.select_device("u")) is over_wifi  # what it did
    tunnelsteps.install_quietly(["lockdown", "start-tunnel", "--udid", "u", "--script-mode"])
    assert asyncio.run(service_connection.select_device("u", connection_type=None)) is None
    listed.append(cable)
    assert asyncio.run(service_connection.select_device("u")) is cable


# -- the backend and the window ------------------------------------------------------------------------------------------
def run(monkeypatch, tmp_path, script, settings, cable, link=None, ancs=None, saved=None):
    """The real window loop, the real backend and the real search; only the cable's tunnel and the mirror are made up."""
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    config.save_config({**SAVED, "tips_shown": True, "keys_note_shown": True, "bar_note_shown": True, "settings": settings})
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")
    mirrors = []

    class Rsd:
        def __init__(self, addr):
            self.addr, self.product_type, self.udid = addr, "iPhone18,3", PHONE["UniqueDeviceID"]

        async def connect(self):
            pass

        async def close(self):
            pass

    class Mirror(FakeMirror):
        def __init__(self, rsd, target_h):
            super().__init__()
            self._rsd, self.lost, self.frame_seq, self.link_check, self.stopped = rsd, None, 1, None, False
            self.status, self._phone_muted = "", False
            mirrors.append(self)

        def request_stop(self):
            self.stopped = True

        async def run(self):
            red = bytes([230, 20, 20]) * (PAD_W * H)
            with self.slot_lock:
                self.slot = (red, PAD_W, H, W, H, time.perf_counter(), 2 + len(mirrors))
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
            while not self.stopped and self.lost is None:
                self.lost = self.link_check() if self.link_check else None
                await asyncio.sleep(0.02)

    monkeypatch.setattr(mirror, "RemoteServiceDiscoveryService", Rsd)
    monkeypatch.setattr(mirror, "LeanMirror", Mirror)
    monkeypatch.setattr(mirror, "connected_phone", lambda rsd: "iPhone")

    async def mounted(rsd, addr, link):
        return rsd

    monkeypatch.setattr(mirror, "ensure_disk_image", mounted)
    t = launcher.Tunnels(config.load_config(), False, None)
    errors, ended = [], threading.Event()

    def runner():
        try:
            script(t, mirrors)
        except Exception as e:  # noqa: BLE001
            errors.append(e)
        finally:
            wait_until(lambda: ended.is_set() or post_quit(), what="pygame to take the QUIT")

    threading.Thread(target=runner, daemon=True).start()
    try:
        with deadline():
            assert viewer.main([], prepare=t) == 0
    finally:
        ended.set()
    if errors:
        raise errors[0]


@pytest.fixture
def card(monkeypatch):
    """The card as drawn, its buttons in the window's pixels, and whether it's over the picture."""
    seen = {"n": 0}
    real = viewer.draw_plug_in

    def draw(screen, *a, over_picture=False, **k):
        hits = real(screen, *a, over_picture=over_picture, **k)
        off = screen.get_abs_offset()
        seen.update(hits={key: r.move(off) for key, r in hits.items()}, over=over_picture, t=time.perf_counter(), n=seen["n"] + 1)
        return hits

    monkeypatch.setattr(viewer, "draw_plug_in", draw)
    return seen


def open_settings():
    """The tray menu's Settings (the bar's gear is in "⋯" on a small window)."""
    pygame.event.post(pygame.event.Event(viewer.TRAY_EVENT, action="settings"))
    find_live(panel.SettingsPanel, lambda o: o._hits, "Settings")
    sp = find_live(panel.SettingsPanel, lambda o: "page:General" in o._hits, "its pages")
    if "toggle:usb_only" not in sp._hits:
        click(sp._hits["page:General"].center)
    return find_live(panel.SettingsPanel, lambda o: "toggle:usb_only" in o._hits, "the switch")


def click(pos):
    for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
        time.sleep(0.05)


@windows_only
def test_from_the_card_to_the_picture_and_back(monkeypatch, tmp_path, network, card):
    """Start without the cable, plugged in, pulled out, plugged in again: the card each time, nothing over Wi-Fi."""
    c = Cable(monkeypatch)
    failed = []
    for name in ("draw_reconnect_failed", "draw_reconnecting"):
        real = getattr(viewer, name)
        monkeypatch.setattr(viewer, name, lambda *a, _r=real, _n=name, **k: failed.append(_n) or _r(*a, **k))

    def script(t, mirrors):
        wait_until(lambda: card["n"], what="the card")
        assert list(card["hits"]) == ["wifi", "help"] and not card["over"]
        time.sleep(0.3)
        n = card["n"]
        time.sleep(1.0)
        assert card["n"] - n < 20  # it may stay for hours: it isn't drawn all the time
        c.plugged = True
        wait_until(lambda: mirrors, what="the connection over the cable")
        time.sleep(0.5)
        n = card["n"]
        time.sleep(0.3)
        assert card["n"] == n  # gone
        c.pull()
        wait_until(lambda: card["n"] > n and card["over"], what="the card over the last picture")
        assert "draw_reconnect_failed" not in failed
        c.plugged = True
        wait_until(lambda: len(mirrors) == 2, what="connected again")

    run(monkeypatch, tmp_path, script, {"usb_only": True}, c)
    assert network.tried == []


@windows_only
def test_use_wifi_too_turns_the_switch_off_and_settings_shows_it_at_once(monkeypatch, tmp_path, network, card):
    c = Cable(monkeypatch)
    drawn = []  # (when, the switch as Settings drew it)
    real = panel.SettingsPanel.draw
    monkeypatch.setattr(panel.SettingsPanel, "draw", lambda self, surf, rect, ui, settings, info: drawn.append(
        (time.perf_counter(), settings["usb_only"])) or real(self, surf, rect, ui, settings, info))

    def script(t, mirrors):
        wait_until(lambda: card["n"], what="the card")
        sp = open_settings()
        time.sleep(0.5)
        assert network.tried == [] and drawn[-1][1] is True
        t0 = time.perf_counter()
        click(card["hits"]["wifi"].center)
        wait_until(lambda: drawn[-1][1] is False, 2, "Settings showing it off")
        assert drawn[-1][0] - t0 < 1.0
        wait_until(lambda: not config.load_config()["settings"]["usb_only"], what="the switch saved as off")
        wait_until(lambda: network.tried, what="the Wi-Fi search")
        time.sleep(0.5)
        assert not t.waiting_cable
        n = card["n"]
        time.sleep(0.3)
        assert card["n"] == n
        # and on again, with Settings' own switch
        click(sp._hits["toggle:usb_only"].center)
        wait_until(lambda: config.load_config()["settings"]["usb_only"], what="the switch saved as on")
        wait_until(lambda: t.waiting_cable, what="the cable waited for")

    run(monkeypatch, tmp_path, script, {"usb_only": True}, c)


@windows_only
def test_turned_on_over_wifi_the_connection_ends_properly(monkeypatch, tmp_path, network, card):
    """Closed, not dropped: the iPhone's speaker is switched on again as the connection ends."""
    c = Cable(monkeypatch)
    monkeypatch.setattr(discovery, "answers", lambda *a, **k: True)
    monkeypatch.setattr(launcher, "start_wifi_tunnel", lambda ip, job=None, on_line=None, stopped=None: c.tunnel(ip))

    def script(t, mirrors):
        wait_until(lambda: mirrors and t.mode == "wifi", what="the connection over Wi-Fi")
        time.sleep(0.4)
        sp = open_settings()
        time.sleep(0.4)
        mirrors[0].link_check = None  # (only the window's own stop ends it here)
        click(sp._hits["toggle:usb_only"].center)
        wait_until(lambda: mirrors[0].stopped, what="the connection closed")
        wait_until(lambda: card["n"] and card["over"], what="the card over the last picture")
        n = len(network.tried)
        time.sleep(1.0)
        assert len(network.tried) == n and len(mirrors) == 1
        c.plugged = True
        wait_until(lambda: len(mirrors) == 2 and t.mode == "usb", what="connected over the cable")

    run(monkeypatch, tmp_path, script, {"usb_only": False}, c)


@windows_only
def test_notifications_over_bluetooth_run_without_any_connection(monkeypatch, tmp_path, network, card):
    """They come over Bluetooth, not over the cable or Wi-Fi: started and kept while the window waits for the cable."""
    from phonyscreen import ancs

    c, links = Cable(monkeypatch), []

    class Link:
        def __init__(self, post):
            self.stopped, self.t = False, time.perf_counter()
            links.append(self)

        def start(self):
            pass

        def stop(self, *a, **k):
            self.stopped = True

        def __getattr__(self, name):
            return lambda *a, **k: None

    monkeypatch.delenv("PHONYSCREEN_NO_ANCS", raising=False)
    monkeypatch.setattr(ancs, "AncsLink", Link)

    def script(t, mirrors):
        wait_until(lambda: card["n"], what="the card")
        time.sleep(0.5)
        assert len(links) == 1 and not links[0].stopped

    run(monkeypatch, tmp_path, script, {"usb_only": True}, c)
    assert network.tried == []


# -- what it looks like and says -------------------------------------------------------------------------------------------
@pytest.fixture
def pg():
    pygame.init()
    pygame.display.set_mode((100, 100))
    style.reset()
    yield
    pygame.quit()
    style.reset()


@pytest.mark.parametrize("over", [False, True], ids=["start", "over the picture"])
@pytest.mark.parametrize("ui", SCALES)
def test_the_card_fits_every_size_and_isnt_a_warning(pg, monkeypatch, ui, over):
    icons = []
    real = style.icon
    monkeypatch.setattr(style, "icon", lambda name, *a, **k: icons.append(name) or real(name, *a, **k))
    failcard._DRAWN.clear()
    for w, h in screens(ui):
        s = pygame.Surface((w, h + 30))
        hits = viewer.draw_plug_in(s, 30, w, h, ui, over_picture=over)
        assert list(hits) == ["wifi", "help"], (w, h, ui)
        assert all(pygame.Rect(0, 30, w, h).contains(r) for r in hits.values()) and not hits["wifi"].colliderect(hits["help"])
        r = hits["wifi"]
        assert tuple(s.get_at((r.x + r.h // 2, r.y + 3)))[:3] != style.BLUE[:3]  # (nothing went wrong, no button to press)
    assert "warning" not in icons
    failcard._DRAWN.clear()


def test_its_words_and_place_in_settings():
    rows = panel.page_rows("General", {"actual_ok": True})
    keys = [r.key for r in rows]
    row = rows[keys.index("usb_only")]
    assert keys[keys.index("usb_only") - 1] == "autostart"
    assert (row.kind, row.label, row.hint) == ("toggle", "Use only the USB cable", "PhonyScreen doesn't connect over Wi-Fi.")
    assert viewer.DEFAULT_SETTINGS["usb_only"] is False
    p = connectproblem.CABLE
    assert (connectproblem.CABLE_TITLE, p.text, failcard.note(p, None)) == (
        "Plug in your iPhone", "PhonyScreen uses only the USB cable. Plug the iPhone in and unlock it.", "It connects by itself.")
    assert tray.state_and_tip(connected=False, reconnecting=True, cable=True) == ("off", "PhonyScreen · Plug in your iPhone")


def test_the_setup_says_that_the_switch_is_on(monkeypatch, network):
    """It never searches over Wi-Fi, switch or not; with the switch on its steps don't promise Wi-Fi."""
    on, off = setupwin.SetupFlow({}, cable_only=True), setupwin.SetupFlow({})
    text = lambda f, k: " ".join(next(s for s in f.steps if s.key == k).body)  # noqa: E731
    for k in ("phone", "wifi"):
        assert setupwin.CABLE_NOTE in text(on, k) and setupwin.CABLE_NOTE not in text(off, k)
    assert "optional" not in text(on, "wifi") and "also connects over Wi-Fi" not in text(on, "phone")
    monkeypatch.setattr(launcher, "usb_devices", lambda *a: [dict(PHONE, ProductVersion="27.3", DeviceName="Test")])
    ran = []
    monkeypatch.setattr(launcher, "run_pmd3", lambda *a, **k: ran.append(a) or subprocess.CompletedProcess(a, 0, "true", ""))
    monkeypatch.setattr(pairing, "cable", lambda: {PHONE["UniqueDeviceID"]: 1})
    monkeypatch.setattr(pairing, "details", lambda udid: dict(PHONE, ProductVersion="27.3", DeviceName="Test"))
    monkeypatch.setattr(pairing, "trust", lambda udid, waiting, stopped: None)
    monkeypatch.setattr(pairing, "developer_mode", lambda udid, reveal: True)
    monkeypatch.setattr(pairing, "ready", lambda udid: None)

    def not_taken(udid):  # with the switch on it's no error here
        raise pairing.Failed("other", "SetProhibited")

    monkeypatch.setattr(pairing, "wifi_on", not_taken)
    monkeypatch.setattr(launcher, "mount_watched", lambda gone: ("ok", ""))
    monkeypatch.setattr(launcher, "keep_phone", lambda cfg: None)
    checks = launcher.setup_checks({**SAVED, "settings": {"usb_only": True}})
    for key in ("apple", "phone", "trust", "devmode", "image", "wifi"):
        assert checks[key]()[0], key
    assert checks["wifi"]()[1] == "PhonyScreen uses only the cable"
    assert network.tried == [] and not any("--mobdev2-host" in a for a in ran)


def test_use_wifi_too_searches_at_once_also_after_the_cable_was_pulled(monkeypatch, network):
    """The owner's try, 2026-12-23: it first waited 12 s for the cable to come back, as after a dropped cable connection."""
    monkeypatch.setattr(launcher, "USB_RETURN_SECONDS", 30.0)
    c, t = Cable(monkeypatch, plugged=True), tunnels()
    assert t.open(lambda s: None) and t.mode == "usb"
    c.pull()
    t.close()
    th, _got = opening(t)
    wait_until(lambda: t.waiting_cable, 5, "the card")
    t0 = time.time()
    t.set_cable_only(False)
    wait_until(lambda: network.tried, 5, "the Wi-Fi search")
    assert time.time() - t0 < 1.0
    t.stop()
    th.join(5)
