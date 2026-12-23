"""Connection recovery: noticing a dead tunnel (LeanMirror._health_loop), reconnecting
(run_backend), clearing stale media sessions, the window while reconnecting, taking over an
earlier instance, the tunnel helpers' output, and the log file."""

import asyncio
import logging
import os
import pathlib
import subprocess
import sys
import threading
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import mirror
from phonyscreen import config, connectproblem, instances, launcher, logsetup, viewer  # noqa: E402
from pymobiledevice3.exceptions import ConnectionTerminatedError, CoreDeviceError  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402


# -- noticing a dead connection ------------------------------------------------------------------
def bare_mirror(**attrs):
    """A LeanMirror with only what the health loop uses (no phone, no pymobiledevice3 setup)."""
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m.lost = None
    m.link_check = None
    m.backlight = "activeOn"
    m._suspect_t = 0.0
    m._link_errors_logged = 0.0
    m.last_feed_t = time.perf_counter()
    m.status = ""
    m.stop_event = None
    m.__dict__.update(attrs)
    return m


@pytest.fixture
def fast_probes(monkeypatch):
    monkeypatch.setattr(mirror, "STALL_SECONDS", 0.3)
    monkeypatch.setattr(mirror, "PROBE_SUSPECT", 0.2)
    monkeypatch.setattr(mirror, "PROBE_QUIET", 0.5)
    monkeypatch.setattr(mirror, "LINK_CHECK_INTERVAL", 0.1)


async def run_health(m, seconds):
    m.stop_event = asyncio.Event()
    try:
        await asyncio.wait_for(m._health_loop(), seconds)
    except asyncio.TimeoutError:
        pass


def test_dead_tunnel_reported_by_the_tunnel(fast_probes):
    m = bare_mirror(link_check=lambda: "the tunnel helper exited (code 1)", last_feed_t=time.perf_counter() + 60)

    async def probe():
        raise AssertionError("no probe needed")

    m._probe = probe
    asyncio.run(run_health(m, 5))
    assert m.lost == "the tunnel helper exited (code 1)"
    assert m.stop_event.is_set()


def test_no_video_and_no_answer_means_lost(fast_probes):
    calls = []

    async def probe():
        calls.append(time.perf_counter())
        return "no answer within 5 s"

    m = bare_mirror(last_feed_t=time.perf_counter() - 1.0)  # video stalled
    m._probe = probe
    asyncio.run(run_health(m, 5))
    assert len(calls) == mirror.PROBE_FAILS
    assert m.lost and "stopped answering" in m.lost


def test_a_phone_that_answers_is_not_lost(fast_probes):
    calls = []

    async def probe():
        calls.append(1)
        return None

    m = bare_mirror(last_feed_t=time.perf_counter() - 1.0)
    m._probe = probe
    asyncio.run(run_health(m, 1.5))
    assert calls and m.lost is None


def test_video_flowing_means_no_probes(fast_probes):
    async def probe():
        raise AssertionError("no probe while video flows")

    m = bare_mirror()
    m._probe = probe

    async def main():
        async def feed():
            while True:
                m.last_feed_t = time.perf_counter()
                await asyncio.sleep(0.05)

        t = asyncio.create_task(feed())
        await run_health(m, 1.2)
        t.cancel()

    asyncio.run(main())
    assert m.lost is None


def test_connection_errors_trigger_a_probe(fast_probes):
    calls = []

    async def probe():
        calls.append(1)
        return "OSError: [WinError 121] The semaphore timeout period has expired"

    m = bare_mirror()  # video flowing: only the error makes it look
    m._probe = probe

    async def main():
        async def feed():
            while True:
                m.last_feed_t = time.perf_counter()
                await asyncio.sleep(0.05)

        t = asyncio.create_task(feed())
        m.note_link_error("touch", OSError(121, "The semaphore timeout period has expired"))
        await run_health(m, 3)
        t.cancel()

    asyncio.run(main())
    assert m.lost and len(calls) == mirror.PROBE_FAILS


def test_closed_dial_plane_is_lost_at_once(fast_probes):
    async def probe():
        return "ConnectionError: userspace dial plane is closed"

    m = bare_mirror(last_feed_t=time.perf_counter() - 1.0)
    m._probe = probe
    asyncio.run(run_health(m, 3))
    assert m.lost and "dial plane" in m.lost


def test_link_errors():
    assert mirror.is_link_error(OSError(121, "The semaphore timeout period has expired"))
    assert mirror.is_link_error(ConnectionAbortedError(1236, "aborted by the local system"))
    assert mirror.is_link_error(ConnectionError("userspace dial plane is closed"))
    assert mirror.is_link_error(ConnectionTerminatedError())
    assert mirror.is_link_error(asyncio.TimeoutError())
    assert not mirror.is_link_error(ValueError("bad report"))
    assert not mirror.is_link_error(CoreDeviceError("refused"))


# -- stale media sessions ---------------------------------------------------------------------------
def test_refused_stream_clears_old_sessions_and_retries(monkeypatch):
    m = bare_mirror(clear_stale=False, _rsd=object())
    starts, stops = [], []

    async def base_start(self):
        starts.append(1)
        if len(starts) == 1:
            raise CoreDeviceError("camera or microphone in use", code=9022)

    async def stop_all(rsd):
        stops.append(rsd)
        return {"stopped": True}

    monkeypatch.setattr(viewer.vs.VncStreamServer, "_start_video", base_start)
    monkeypatch.setattr(viewer.vs.DisplayService, "stop_all_streams", stop_all)
    asyncio.run(m._start_video())
    assert len(starts) == 2 and len(stops) == 1


def test_reconnect_clears_old_sessions_first(monkeypatch):
    m = bare_mirror(clear_stale=True, _rsd=object())
    order = []

    async def base_start(self):
        order.append("start")

    async def stop_all(rsd):
        order.append("stop_all")

    monkeypatch.setattr(viewer.vs.VncStreamServer, "_start_video", base_start)
    monkeypatch.setattr(viewer.vs.DisplayService, "stop_all_streams", stop_all)
    asyncio.run(m._start_video())
    assert order == ["stop_all", "start"] and m.clear_stale is False


# -- reconnecting ---------------------------------------------------------------------------------
class FakeRsd:
    def __init__(self, n):
        self.n = n
        self.closed = False

    async def close(self):
        self.closed = True


class FakeLink:
    """The launcher's Tunnels, without a phone: the first open fails, then they work."""

    def __init__(self, fail_first=True):
        self.opens = 0
        self.closes = 0
        self.fail_first = fail_first

    def open(self, set_status):
        self.opens += 1
        set_status(f"opening {self.opens}")
        if self.fail_first and self.opens == 1:
            raise RuntimeError("no tunnel after 60 s")
        return ("fd00::1", 1000 + self.opens)

    def close(self):
        self.closes += 1

    def check(self):
        return None


def test_backend_reconnects_after_a_lost_connection(monkeypatch):
    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.05,))
    monkeypatch.setattr(config, "load_config", lambda: {"settings": {"sound": True, "mute_phone": True}})
    rsds = []

    class Rsd(FakeRsd):
        def __init__(self, addr):
            super().__init__(addr)
            rsds.append(self)

        async def connect(self):
            pass

    monkeypatch.setattr(mirror, "RemoteServiceDiscoveryService", Rsd)
    mirrors = []
    box = {"status": "", "target_h": 900}

    class FakeMirror:
        def __init__(self, rsd, target_h):
            self.rsd, self.target_h = rsd, target_h
            self.lost = None
            self._phone_muted = False
            self.link_check = None
            self.clear_stale = None
            mirrors.append(self)

        async def run(self):
            if len(mirrors) == 1:  # the first connection: muted the phone, then the tunnel died
                assert box["mirror"] is self and "error" not in box
                self._phone_muted = True
                await asyncio.sleep(0.05)
                self.lost = "the phone stopped answering (no answer within 5 s)"
                return
            assert self._phone_muted is True  # carried over: Mute is a toggle on the phone
            assert self.clear_stale is True
            box["quit"] = True  # the user closes the window
            await asyncio.sleep(0.05)

    monkeypatch.setattr(mirror, "LeanMirror", FakeMirror)
    link = FakeLink()
    seen = []
    orig_set = box.__setitem__

    class Box(dict):
        def __setitem__(self, k, v):
            if k in ("status", "reconnecting", "error"):
                seen.append((k, str(v)))
            orig_set(k, v)
            super().__setitem__(k, v)

    box = Box(box)
    t = threading.Thread(target=viewer.run_backend, args=(box, 900, threading.Event(), None, link), daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive()
    assert link.opens == 3  # failed, worked, worked again after the loss
    assert link.closes >= 2  # after the failed open and after the loss: a fresh tunnel each time
    assert len(mirrors) == 2 and mirrors[1].clear_stale is True
    assert all(r.closed for r in rsds)
    assert ("reconnecting", "the phone stopped answering (no answer within 5 s)") in seen
    assert any(k == "error" for k, _ in seen)
    assert ("status", "Couldn't connect: " + connectproblem.NO_ANSWER.text) in seen  # never the exception's text
    assert "reconnecting" not in box and "error" not in box


def test_backend_stops_when_the_window_closes(monkeypatch):
    class Rsd(FakeRsd):
        async def connect(self):
            pass

    monkeypatch.setattr(mirror, "RemoteServiceDiscoveryService", Rsd)
    monkeypatch.setattr(config, "load_config", lambda: {})
    runs = []

    class FakeMirror:
        def __init__(self, rsd, target_h):
            self.lost = None
            self._phone_muted = False

        async def run(self):
            runs.append(1)  # stopped by the window: not lost

    monkeypatch.setattr(mirror, "LeanMirror", FakeMirror)
    box = {}
    link = FakeLink(fail_first=False)
    viewer.run_backend(box, 900, threading.Event(), None, link)
    assert runs == [1] and link.opens == 1


# -- the window while reconnecting -------------------------------------------------------------------
class WindowMirror:
    W, H, PAD_W = 420, 912, 448
    camera_paused = False

    def __init__(self, shade):
        self.posted = []
        self.phone_clip = self.phone_image = None
        self.status = ""
        self.backlight = "activeOn"
        self.stats = viewer.Stats()
        self.slot_lock = threading.Lock()
        self.newframe_pending = threading.Event()
        self.display_map = None
        self._rotation = 0
        self._display_size = (1206, 2622)
        self.target_height = self.H
        self.recorder = self.battery = self.frame_geometry = self.last_av_frame = None
        self.slot = (bytes([shade]) * (self.PAD_W * self.H * 3), self.PAD_W, self.H, self.W, self.H,
                     time.perf_counter(), 1)

    @property
    def last_feed_t(self):
        return time.perf_counter()

    def post_input(self, *event):
        self.posted.append(event)

    def request_stop(self):
        pass

    def request_restart(self, *a, **k):
        pass


def test_window_shows_reconnecting_and_maps_the_new_connection(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")
    first, second = WindowMirror(90), WindowMirror(120)
    drawn = []
    real_draw = viewer.draw_reconnecting

    def spy(*a, **k):
        drawn.append(a[4])
        return real_draw(*a, **k)

    monkeypatch.setattr(viewer, "draw_reconnecting", spy)
    errors = []

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        def nudge():
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))

        try:
            box["mirror"] = first
            ready.set()
            nudge()
            for _ in range(200):
                if first.display_map is not None:
                    break
                time.sleep(0.02)
            assert first.display_map is not None
            box["reconnecting"] = "the phone stopped answering"
            box["mirror"] = None
            box["status"] = "Opening a Wi-Fi tunnel to 192.168.50.115..."
            nudge()
            time.sleep(0.4)
            box.pop("reconnecting")
            box["mirror"] = second  # same picture size: the window must still map touches for it
            nudge()
            for _ in range(200):
                if second.display_map is not None:
                    break
                time.sleep(0.02)
            assert second.display_map == (WindowMirror.W, WindowMirror.H, 0)
        except Exception as e:  # pragma: no cover
            errors.append(e)
        finally:
            wait_until(post_quit, what="pygame to take the QUIT")

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    with deadline():
        assert viewer.main([]) == 0
    assert not errors
    assert drawn and drawn[0] == "Opening a Wi-Fi tunnel to 192.168.50.115..."


# -- an earlier instance, leftover tunnels ------------------------------------------------------------
ROOT = r"C:\FrogleadApps\PhonyScreen"
PY = ROOT + r"\.venv\Scripts\python.exe"
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # this checkout


def proc(pid, ppid, cmd, name="python.exe"):
    return {"pid": pid, "ppid": ppid, "name": name, "cmd": cmd}


def test_classify_finds_earlier_viewers_and_orphaned_helpers():
    procs = [
        proc(10, 1, f'"{PY}" phonyscreen.py -v'),  # the earlier instance's venv launcher...
        proc(11, 10, f'"{PY}" phonyscreen.py -v'),  # ...and the instance itself
        proc(12, 11, f'"{PY}" -m pymobiledevice3 remote tunneld --no-wifi --no-mobdev2'),  # its tunnel
        proc(20, 999, f'"{PY}" -m pymobiledevice3 lockdown start-tunnel --mobdev2-host 192.168.50.115'),  # orphan
        proc(30, 31, f'"{PY}" -m pymobiledevice3 remote tunneld'),  # started by hand from a shell that runs
        proc(31, 1, "powershell.exe", name="powershell.exe"),
        proc(40, 1, f'"{PY}" phonyscreen.py setup'),  # setup: not a viewer
        proc(41, 1, f'"{PY}" phonyscreen.py devdrive x.py --userspace'),
        proc(50, 1, r'"C:\other\python.exe" -m pymobiledevice3 lockdown start-tunnel'),  # not ours
        proc(51, 1, f'"{PY}" -m pytest -q -p no:cacheprovider'),  # a test run from the folder: not a viewer
        proc(52, 1, f'"{PY}" -m pyflakes phonyscreen tests'),
        proc(60, 61, f'"{PY}" phonyscreen.py'),  # this process (60), its launcher (61) and the non-elevated copy
        proc(61, 62, f'"{PY}" phonyscreen.py'),
        proc(62, 1, f'"{PY}" phonyscreen.py'),
        proc(63, 60, f'"{PY}" -m pymobiledevice3 remote tunneld'),  # our own helper
    ]
    live = {p["pid"] for p in procs} | {1}
    viewers, helpers = instances.classify(procs, 60, live, (ROOT,))
    assert sorted(p["pid"] for p in viewers) == [10, 11]
    assert sorted(p["pid"] for p in helpers) == [12, 20]


def test_classify_source_helpers_through_the_passthrough():
    """From source the helpers run as ``phonyscreen.py pmd3 ...`` (so they get lockdowntls): still helpers,
    never taken for viewers."""
    script = ROOT + r"\phonyscreen.py"
    procs = [
        proc(10, 1, f'"{PY}" phonyscreen.py -v'),
        proc(12, 10, f'"{PY}" {script} pmd3 lockdown start-tunnel --udid 00008150-001A2B3C4D5E6F70 --script-mode'),
        proc(13, 12, f'"{PY}" {script} pmd3 lockdown start-tunnel --udid 00008150-001A2B3C4D5E6F70 --script-mode'),
        proc(20, 999, f'"{PY}" {script} pmd3 lockdown start-tunnel --mobdev2-host 192.168.50.115 --script-mode'),
        proc(30, 1, f'"{PY}" {script} pmd3 usbmux list'),  # not a tunnel helper, not a viewer
    ]
    live = {p["pid"] for p in procs} | {1}
    viewers, helpers = instances.classify(procs, 60, live, (ROOT,))
    assert [p["pid"] for p in viewers] == [10]
    assert sorted(p["pid"] for p in helpers) == [12, 13, 20]


def test_pmd3_helpers_go_through_the_passthrough():
    cmd = launcher.pmd3_cmd("lockdown", "start-tunnel", "--script-mode")
    assert cmd[1].endswith("phonyscreen.py") and cmd[2:] == ["pmd3", "lockdown", "start-tunnel", "--script-mode"]
    out = subprocess.run(launcher.pmd3_cmd("version"), capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr[-500:]
    # the passthrough checks the phone's certificate (lockdowntls) before pymobiledevice3 runs
    code = ("from phonyscreen import launcher\ntry:\n    launcher.main(['pmd3', 'version'])\nexcept SystemExit:\n    pass\n"
            "import pymobiledevice3.lockdown as ld\nprint(ld.create_ssl_context.__module__, ld.LockdownClient.validate_pairing.__module__)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120, cwd=ROOT_DIR)
    assert out.stdout.split()[-2:] == ["phonyscreen.lockdowntls"] * 2, out.stderr[-500:]


def test_classify_frozen_exe():
    exe = r"C:\Users\x\Downloads\PhonyScreen\PhonyScreen.exe"
    procs = [
        proc(10, 1, f'"{exe}"', name="PhonyScreen.exe"),
        proc(11, 10, f'"{exe}" pmd3 lockdown start-tunnel --mobdev2-host 1.2.3.4 --script-mode', name="PhonyScreen.exe"),
        proc(20, 1, f'"{exe}" selftest', name="PhonyScreen.exe"),
        proc(30, 1, f'"{exe}"', name="PhonyScreen.exe"),
    ]
    viewers, helpers = instances.classify(procs, 30, {1, 10, 11, 20, 30}, (exe,))
    assert [p["pid"] for p in viewers] == [10] and [p["pid"] for p in helpers] == [11]



def test_classify_relative_launch_and_live_helpers():
    r"""2026-12-01: the owner started PhonyScreen as `.venv\Scripts\python phonyscreen.py -v` (no folder in
    the command line). The second launch didn't see it and ended its live Wi-Fi tunnel (the helper's
    parent was the helper's own venv launcher, which counted as "a helper", not as a live starter)."""
    base = r"C:\Users\me\AppData\Local\Programs\Python\Python313\python.exe"
    procs = [
        proc(70, 1, r".venv\Scripts\python  phonyscreen.py -v"),  # venv launcher of the viewer
        proc(71, 70, f'"{base}" phonyscreen.py -v'),  # the viewer
        proc(72, 71, f'"{PY}" -m pymobiledevice3 lockdown start-tunnel --mobdev2-host 192.168.50.115'),
        proc(73, 72, f'"{base}" -m pymobiledevice3 lockdown start-tunnel --mobdev2-host 192.168.50.115 ' + ROOT),
        proc(90, 1, f'"{PY}" phonyscreen.py -v'),  # this process
    ]
    live = {p["pid"] for p in procs} | {1}
    viewers, helpers = instances.classify(procs, 90, live, (ROOT,))
    assert sorted(p["pid"] for p in viewers) == [70, 71]  # found by "phonyscreen.py"
    assert sorted(p["pid"] for p in helpers) == [72, 73]  # its tunnel goes with it (it's being closed)


def test_classify_never_ends_a_helper_whose_starter_runs():
    procs = [
        proc(80, 1, "something.exe that we don't recognise", name="python.exe"),  # a live viewer we can't tell
        proc(81, 80, f'"{PY}" -m pymobiledevice3 lockdown start-tunnel --mobdev2-host 192.168.50.115'),
        proc(82, 81, f'"{PY}" -m pymobiledevice3 lockdown start-tunnel --mobdev2-host 192.168.50.115'),
        proc(90, 1, f'"{PY}" phonyscreen.py'),
    ]
    live = {p["pid"] for p in procs} | {1}
    viewers, helpers = instances.classify(procs, 90, live, (ROOT,))
    assert viewers == [] and helpers == []
    # ...but a process owning a PhonyScreen window is a viewer, whatever its command line
    viewers, helpers = instances.classify(procs, 90, live, (ROOT,), frozenset({80}))
    assert [p["pid"] for p in viewers] == [80] and sorted(p["pid"] for p in helpers) == [81, 82]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows named objects")
def test_instance_marker(monkeypatch):
    monkeypatch.setattr(instances, "MARKER_NAME", f"Local\\PhonyScreen.Test.{os.getpid()}")
    code = ("import sys, time; sys.path.insert(0, r'%s'); from phonyscreen import instances; "
            "instances.MARKER_NAME = r'%s'; m = instances.InstanceMarker(); m.claim(); print('up', flush=True); "
            "time.sleep(1.5)") % (str(pathlib.Path(instances.__file__).parent.parent), instances.MARKER_NAME)
    other = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline().strip() == "up"
        mine = instances.InstanceMarker()
        assert mine.other_running()
        assert not mine.wait_gone(0.3)
        assert mine.wait_gone(10)  # the other one ended
        mine.claim()
        assert not mine.other_running()  # our own marker doesn't count
    finally:
        other.kill()


def test_take_over_gives_up_if_the_earlier_one_stays(monkeypatch):
    calls = []

    class Marker:
        def wait_gone(self, seconds):
            return False

        def claim(self):
            raise AssertionError("must not claim")

    monkeypatch.setattr("phonyscreen.instances.take_over", lambda say=None: calls.append(1) or 0)
    monkeypatch.setattr("phonyscreen.instances.InstanceMarker", Marker)
    t = launcher.Tunnels.__new__(launcher.Tunnels)
    t.took_over = False
    with pytest.raises(RuntimeError, match="another PhonyScreen is still running"):
        t._take_over()
    assert len(calls) == 2 and not t.took_over


def test_wifi_heartbeat_loss_is_noticed_at_once():
    t = launcher.Tunnels.__new__(launcher.Tunnels)
    t.procs, t.mode, t._dead, t._cable = [], "wifi", None, threading.Event()
    assert t.check() is None
    t._on_wifi_line("2026-12-01 14:25:20 Black pymobiledevice3.lockdown[36204] WARNING lost the heartbeat with "
                    "192.168.50.115, the device will drop the services started so far: ConnectionTerminatedError()")
    assert t.check() == "the iPhone stopped answering on Wi-Fi"


def test_refusal_on_a_later_restart_doesnt_stop_our_audio(monkeypatch):
    m = bare_mirror(clear_stale=False, _rsd=object(), _video_started=True)
    stops = []

    async def base_start(self):
        raise CoreDeviceError("camera or microphone in use", code=9022)

    async def stop_all(rsd):
        stops.append(rsd)

    monkeypatch.setattr(viewer.vs.VncStreamServer, "_start_video", base_start)
    monkeypatch.setattr(viewer.vs.DisplayService, "stop_all_streams", stop_all)
    with pytest.raises(CoreDeviceError):
        asyncio.run(m._start_video())
    assert stops == []  # stop_all_streams would end our audio session too

@pytest.mark.skipif(sys.platform != "win32", reason="Windows processes")
def test_end_process_and_job_object():
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert instances.end_process(sleeper.pid) == "ended"
        assert sleeper.wait(5) is not None
    finally:
        sleeper.kill()
    job = instances.KillOnCloseJob()
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        assert job.add(child)
    finally:
        child.kill()


# -- tunnel helpers -----------------------------------------------------------------------------------
def test_helper_output_is_read_so_it_cannot_block(caplog):
    """The Wi-Fi tunnel's stderr used to be piped and never read: once the pipe filled (a few KB of
    log lines), the helper blocked and the tunnel froze."""
    code = "import sys\nfor i in range(4000): print('line %d ' % i + 'x' * 100, file=sys.stderr)\nprint('fd00::1 58783')"
    p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    import collections
    import queue

    lines: queue.Queue = queue.Queue()
    tail = collections.deque(maxlen=5)
    with caplog.at_level(logging.INFO, logger="phonyscreen.tunnel"):
        launcher._pump_output(p, p.stdout, "wifi-tunnel", lines=lines)
        t = launcher._pump_output(p, p.stderr, "wifi-tunnel", tail=tail)
        assert p.wait(20) == 0  # 400 KB of stderr: would hang without the reader
        assert lines.get(timeout=5) == "fd00::1 58783"
        t.join(5)
    assert tail[-1].startswith("line 3999")
    assert sum("wifi-tunnel" in r.message for r in caplog.records) >= 4000


def test_tunnels_check():
    t = launcher.Tunnels.__new__(launcher.Tunnels)
    t.procs, t.mode, t._dead = [], "usb", None

    class P:
        returncode = None

        def poll(self):
            return self.returncode

    p = P()
    t.procs = [p]
    assert t.check() is None
    p.returncode = 3
    assert t.check() == "the tunnel helper exited (code 3)"



def fake_tunnels(monkeypatch, usb_answers):
    """Tunnels with the phone, the USB tunnel helper, the mount and Wi-Fi faked. ``usb_answers``: what
    successive usbmux lists return (the last one repeats)."""
    calls = {"mount": 0, "usb": 0, "wifi": 0, "tunnel": 0}
    answers = list(usb_answers)

    def usb():
        calls["usb"] += 1
        return answers.pop(0) if len(answers) > 1 else answers[0]

    class Helper:
        returncode = None
        pid = 4242

        def poll(self):
            return self.returncode

        def terminate(self):
            self.returncode = 1

        def wait(self, timeout=None):
            return self.returncode

    def usb_tunnel(udid, job=None, on_line=None, **_k):
        calls["tunnel"] += 1
        calls["udid"], calls["on_line"] = udid, on_line
        return Helper(), "fd5f::1", "56517"

    def wifi_find(udid, ip, knocked=False):
        calls["wifi"] += 1
        raise RuntimeError("wifi not expected")

    monkeypatch.setattr(launcher, "usb_devices", usb)
    monkeypatch.setattr(launcher, "usb_phones", usb)
    monkeypatch.setattr(launcher, "remember_usb_phone", lambda cfg, d: None)
    monkeypatch.setattr(launcher, "mount_developer_image", lambda *a: calls.__setitem__("mount", calls["mount"] + 1))
    monkeypatch.setattr(launcher, "start_usb_tunnel", usb_tunnel)
    monkeypatch.setattr(launcher.time, "sleep", lambda s: None)
    import phonyscreen.discovery as disc
    monkeypatch.setattr(disc, "find_phone", wifi_find)
    monkeypatch.setattr("phonyscreen.instances.take_over", lambda say=None: 0)

    class Marker:  # the real one would stay claimed in this test process
        def wait_gone(self, seconds):
            return True

        def claim(self):
            pass

    monkeypatch.setattr("phonyscreen.instances.InstanceMarker", Marker)
    t = launcher.Tunnels({}, False, None)
    return t, calls


def test_usb_tunnel_closed_line_is_noticed_at_once(monkeypatch):
    phone = {"UniqueDeviceID": "x"}
    t, calls = fake_tunnels(monkeypatch, [[phone]])
    assert t.open(lambda s: None) == ("fd5f::1", 56517)  # the viewer connects to the tunnel's own address
    assert calls["udid"] == "x" and t.mode == "usb"
    assert t.check() is None
    calls["on_line"]("2026-12-12 12:56:16 Black pymobiledevice3.cli.remote[1] INFO tunnel was closed")
    assert t.check() == "the USB tunnel lost the iPhone"


def test_reconnect_waits_for_usb_and_skips_the_mount(monkeypatch):
    """Owner's run 2026-12-01: after the USB drop the phone wasn't on usbmux yet, so PhonyScreen went
    to Wi-Fi (10 s tunnel + 4 s mount). Now it waits for USB a moment and doesn't mount again."""
    phone = {"UniqueDeviceID": "x"}
    t, calls = fake_tunnels(monkeypatch, [[phone], [], [], [phone]])
    addr = t.open(lambda s: None)
    assert calls["mount"] == 0  # (since v0.7 R6 the backend asks the phone first, then calls mount)
    assert t.mount(addr) and calls["mount"] == 1  # the phone couldn't be asked: mounted
    t.mark_ok()  # video came
    t.close()
    t.open(lambda s: None)  # usbmux: not there, not there, back
    assert calls["wifi"] == 0 and calls["tunnel"] == 2 and t.mode == "usb"
    assert not t.mount(addr) and calls["mount"] == 1  # still mounted from the working connection
    assert t.mount(addr, needed=True) and calls["mount"] == 2  # the phone says it isn't: always
    t.close()  # this one never got video: mount next time
    t.open(lambda s: None)
    assert t.mount(addr) and calls["mount"] == 3


# -- the log -----------------------------------------------------------------------------------------
def test_log_keeps_writing_when_rollover_fails(tmp_path, monkeypatch):
    path = tmp_path / "phonyscreen.log"
    h = logsetup.SharedRotatingFileHandler(path, maxBytes=200, backupCount=1, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(message)s"))

    def busy(*a, **k):
        raise PermissionError(32, "The process cannot access the file because it is being used by another process")

    monkeypatch.setattr(os, "rename", busy)
    monkeypatch.setattr(os, "replace", busy, raising=False)
    log = logging.getLogger("test.rollover")
    log.propagate = False
    log.addHandler(h)
    try:
        for i in range(20):
            log.warning("record %02d %s", i, "x" * 40)
    finally:
        log.removeHandler(h)
        h.close()
    text = path.read_text(encoding="utf-8")
    assert "record 00" in text and "record 19" in text  # nothing lost


def test_redirected_log_path(monkeypatch, tmp_path):
    p = tmp_path / "Roaming" / "PhonyScreen" / "phonyscreen.log"
    real = tmp_path / "Local" / "Packages" / "Claude_x" / "LocalCache" / "Roaming" / "PhonyScreen" / "phonyscreen.log"
    monkeypatch.setattr(type(p), "resolve", lambda self, strict=False: real if self == p else self)
    if sys.platform == "win32":
        assert logsetup.redirected_to(p) == real
    q = tmp_path / "plain.log"
    assert logsetup.redirected_to(q) is None


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()


# -- a CancelledError from a library's cleanup (2026-12-08) --------------------------------------------
def test_backend_survives_a_cancelled_error_from_closing_the_tunnel(monkeypatch):
    """pymobiledevice3's in-process tunnel close raised CancelledError after the phone stopped
    answering over Wi-Fi; contextlib.suppress(Exception) let it through and the backend thread
    ended: the window stayed open but never reconnected."""
    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.05,))
    monkeypatch.setattr(config, "load_config", lambda: {})
    rsds = []

    class Rsd(FakeRsd):
        def __init__(self, addr):
            super().__init__(addr)
            rsds.append(self)

        async def connect(self):
            pass

        async def close(self):
            self.closed = True
            if len(rsds) == 1:
                raise asyncio.CancelledError()  # like close_stream_writer's cancelled close waiter

    monkeypatch.setattr(mirror, "RemoteServiceDiscoveryService", Rsd)
    mirrors = []
    box = {}

    class FakeMirror:
        def __init__(self, rsd, target_h):
            self.lost = None
            self._phone_muted = False
            mirrors.append(self)

        async def run(self):
            if len(mirrors) == 1:
                self._phone_muted = True
                self.lost = "the phone stopped answering (no answer within 5 s)"
                return
            assert self._phone_muted is True and self.clear_stale is True
            box["quit"] = True

    monkeypatch.setattr(mirror, "LeanMirror", FakeMirror)
    link = FakeLink(fail_first=False)
    t = threading.Thread(target=viewer.run_backend, args=(box, 900, threading.Event(), None, link), daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive()
    assert len(mirrors) == 2 and link.opens == 2  # reconnected


def test_backend_starts_again_when_its_event_loop_dies(monkeypatch):
    """Whatever ends the event loop, the backend connects again instead of leaving a dead window."""
    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.05,))
    monkeypatch.setattr(config, "load_config", lambda: {})

    class Rsd(FakeRsd):
        async def connect(self):
            pass

    monkeypatch.setattr(mirror, "RemoteServiceDiscoveryService", Rsd)
    mirrors = []
    box = {}

    class FakeMirror:
        def __init__(self, rsd, target_h):
            self.lost = None
            self._phone_muted = False
            mirrors.append(self)

        async def run(self):
            if len(mirrors) == 1:
                self._phone_muted = True
                asyncio.current_task().cancel()  # a real cancel of the backend's task: not swallowed
                await asyncio.sleep(1)
            assert self._phone_muted is True and self.clear_stale is True  # carried into the new loop
            box["quit"] = True

    monkeypatch.setattr(mirror, "LeanMirror", FakeMirror)
    link = FakeLink(fail_first=False)
    t = threading.Thread(target=viewer.run_backend, args=(box, 900, threading.Event(), None, link), daemon=True)
    t.start()
    t.join(10)
    assert not t.is_alive()
    assert len(mirrors) == 2 and link.opens == 2 and link.closes >= 1


def test_settle_swallows_errors_but_not_a_real_cancel():
    async def boom(exc):
        raise exc

    async def main():
        await mirror.settle(boom(RuntimeError("x")), 1.0)
        await mirror.settle(boom(asyncio.CancelledError()), 1.0)  # stray: swallowed
        await mirror.settle(asyncio.sleep(5), 0.05)  # timeout: swallowed

        async def cancelled():
            asyncio.current_task().cancel()
            await mirror.settle(asyncio.sleep(1), 2.0)

        with pytest.raises(asyncio.CancelledError):
            await asyncio.create_task(cancelled())

    asyncio.run(main())


def test_request_stop_after_the_loop_closed():
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    loop = asyncio.new_event_loop()
    m._loop, m.stop_event = loop, asyncio.Event()
    loop.close()
    m.request_stop()  # no "Event loop is closed" when the window closes
