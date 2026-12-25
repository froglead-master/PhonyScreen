"""PhonyScreen's own files missing or damaged (v0.8.1, roadmap 10d): a setup stopped halfway left most of them out,
each tunnel helper died with "No package metadata was found for pyimg4", and the window blamed Wi-Fi after 45 s a try.
Now the helper's error is recognised at once and the build's file list asked: with files missing the window says
they're damaged with a button to the download page, and no try follows. With every file there, or a real Wi-Fi
failure, it's the ordinary message and the tries go on."""
import importlib
import importlib.metadata
import importlib.util
import os
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import config, connectproblem as cp, damaged, launcher, mirror, style, viewer  # noqa: E402
from tests.test_reconnect_stuck import Link, run_backend, watch  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# what the helper of a damaged copy printed (a copy of the installed 0.8.0 with that part removed, 2026-12-19)
NO_METADATA = "PackageNotFoundError: No package metadata was found for pyimg4"
NO_MODULE = "ModuleNotFoundError: No module named '_ssl'"
NO_DLL = "ImportError: DLL load failed while importing _ssl: The specified module could not be found."
NO_PYTHON = "Python path configuration:"  # all that reaches us: the error itself is only in the exe's box
NO_WINTUN = "PyInstallerImportError: Failed to load dynlib/dll"


def raised(fn):
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        return e
    raise AssertionError("nothing raised")


# -- telling -----------------------------------------------------------------------------------------------
def test_errors_of_missing_parts_are_damage():
    no_metadata = raised(lambda: importlib.metadata.version("no-such-package-pyimg4"))
    no_module = raised(lambda: importlib.import_module("no_such_module_pyimg4"))
    assert type(no_metadata).__name__ == "PackageNotFoundError"
    for e in (no_metadata, no_module, ImportError("DLL load failed while importing _ssl")):
        assert damaged.is_damage(e) and cp.explain(e) == cp.UNKNOWN, e  # the hint; alone it says nothing to the user
    assert cp.explain(damaged.FilesDamagedError("x")) == cp.DAMAGED
    assert cp.DAMAGED.text == "PhonyScreen's files are damaged. Run the setup again." and cp.DAMAGED.download
    for e in (OSError("x"), TimeoutError(), RuntimeError("Couldn't reach your iPhone over Wi-Fi. x"), None):
        assert not damaged.is_damage(e) and cp.explain(e) != cp.DAMAGED
    assert [p for p in vars(cp).values() if isinstance(p, cp.Problem) and p.download] == [cp.DAMAGED]


def test_a_helpers_output_is_recognised():
    # (with the module path in front too: the order the helper imports in decides which form it prints, 2026-12-21)
    for line in (NO_METADATA, NO_MODULE, NO_DLL, NO_WINTUN, NO_PYTHON, "importlib.metadata." + NO_METADATA,
                 "builtins." + NO_MODULE):
        assert damaged.in_output(line) and damaged.in_output("Traceback (most recent call last):\n  x\n" + line)
    for line in ("", "fd00::1 54321", "2026-12-19 10:00:00 host phonyscreen[1] ERROR Device is not connected",
                 "INFO no ImportError: here", "TimeoutError", "ConnectionRefusedError: [WinError 1225] refused",
                 "step: 2. lockdown session failed after 3.00 s: TimeoutError"):
        assert not damaged.in_output(line)


def app_folder(tmp_path):
    root = tmp_path / "PhonyScreen"
    for name, text in (("PhonyScreen.exe", "exe"), ("_internal/base_library.zip", "zip"),
                       ("_internal/pyimg4-0.8.9.dist-info/METADATA", "Version: 0.8.9"),
                       ("_internal/av/ç ş.pyd", "pyd"), ("_internal/phonyscreen-version.txt", "0.8.1\n"),
                       ("README.md", "readme")):
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


PART = "_internal/pyimg4-0.8.9.dist-info/METADATA"


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """This is the packaged app in a folder with its file list, every file there."""
    root = app_folder(tmp_path)
    damaged.write_list(root)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(damaged, "app_root", lambda: root)
    return root


def test_an_import_error_counts_only_if_the_files_say_so(installed, caplog):
    assert not damaged.confirms(NO_METADATA)
    assert "import error, but PhonyScreen's files are all there" in caplog.text
    assert not damaged.caused(ImportError("x")) and not damaged.caused(OSError("x"))
    assert damaged.caused(damaged.FilesDamagedError("x"))
    (installed / PART).unlink()
    assert damaged.confirms(NO_METADATA) and damaged.caused(ImportError("x")) and damaged.caused(OSError("x"))
    (installed / damaged.LIST_FILE).unlink()
    (installed / damaged.VERSION_FILE).unlink()
    for p in damaged.ESSENTIAL:
        if "." not in Path(p).name:
            (installed / p).mkdir(parents=True, exist_ok=True)
    assert damaged.missing_files() == []  # a build made by hand, no list to ask: the import error alone
    assert damaged.confirms(NO_METADATA) and damaged.caused(ImportError("x")) and not damaged.caused(OSError("x"))


def test_the_builds_file_list(tmp_path):
    root = app_folder(tmp_path)
    done = subprocess.run([sys.executable, str(ROOT / "tools" / "write_file_list.py"), str(root)],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and "5 files" in done.stdout, done
    assert damaged.missing_files(root) == []
    (root / "README.md").unlink()  # beside the app: not a part of it
    (root / "unins000.exe").write_text("the uninstaller")
    (root / "_internal" / "extra.txt").write_text("x")
    assert damaged.missing_files(root) == []
    (root / "_internal/pyimg4-0.8.9.dist-info/METADATA").unlink()
    assert damaged.missing_files(root) == ["_internal/pyimg4-0.8.9.dist-info/METADATA"]
    (root / "_internal/av/ç ş.pyd").write_text("p")  # cut short
    assert len(damaged.missing_files(root)) == 2
    (root / damaged.LIST_FILE).unlink()  # the list itself is gone, the version file isn't
    assert damaged.missing_files(root) == [damaged.LIST_FILE]
    (root / damaged.VERSION_FILE).unlink()  # both: the essential parts
    assert "_internal/pymobiledevice3" in damaged.missing_files(root)
    for p in damaged.ESSENTIAL:
        (root / p).mkdir(parents=True, exist_ok=True) if "." not in Path(p).name else None
    assert damaged.missing_files(root) == []  # a build made by hand
    assert damaged.missing_files(tmp_path / "gone") == list(damaged.ESSENTIAL)
    assert damaged.missing_files() == []  # from source: nothing to compare with


def test_the_workflow_writes_the_list_last_and_both_setups_check_it():
    yml = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    jobs = [part for part in yml.split("- name: Zip\n")[1:]]
    assert len(jobs) == 2  # x64 and Arm64
    for job in jobs:
        assert 0 < job.index("phonyscreen-version.txt") < job.index("write_file_list.py") < job.index("Compress-Archive")
    smoke = (ROOT / "tools" / "ci_setup_smoke.ps1").read_text(encoding="utf-8")
    assert "missing_files" in smoke
    # its damaged helper is judged by the app's own rule, not a pattern of the script's (2026-12-21)
    assert "damaged.in_output" in smoke and "PackageNotFoundError" not in smoke


# -- the tunnel helper -------------------------------------------------------------------------------------
def helper(monkeypatch, code):
    """Tunnel helpers run ``code`` instead; returns the processes started."""
    started = []

    def popen(args, job, split_stderr):
        p = subprocess.Popen([sys.executable, "-u", "-c", code], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, encoding="utf-8", creationflags=launcher.NO_WINDOW)
        started.append(p)
        return p

    monkeypatch.setattr(launcher, "_helper", popen)
    return started


def gone(procs):
    for p in procs:
        p.wait(10)


@pytest.mark.parametrize("line", [NO_METADATA, NO_MODULE, NO_DLL, NO_PYTHON])
@pytest.mark.parametrize("stays", [False, True])  # it ends; or a message box nobody sees holds it (0.8.0)
@pytest.mark.parametrize("start", [launcher.start_wifi_tunnel, launcher.start_usb_tunnel])
def test_a_helper_with_a_missing_part(monkeypatch, installed, line, stays, start):
    (installed / PART).unlink()
    monkeypatch.setattr(launcher, "DAMAGE_GRACE", 0.2)
    procs = helper(monkeypatch, f"import sys, time; print({line!r}, file=sys.stderr); time.sleep({60 if stays else 0})")
    t0 = time.monotonic()
    with pytest.raises(damaged.FilesDamagedError) as e:
        start("192.168.1.20")
    assert time.monotonic() - t0 < 20  # not the 45 / 60 s wait for a tunnel
    assert cp.explain(e.value) == cp.DAMAGED
    gone(procs)


@pytest.mark.parametrize("start, problem", [(launcher.start_wifi_tunnel, None), (launcher.start_usb_tunnel, cp.USB_TUNNEL)])
def test_an_import_error_with_every_file_there_is_an_ordinary_error(monkeypatch, installed, start, problem):
    procs = helper(monkeypatch, f"import sys; print({NO_MODULE!r}, file=sys.stderr)")
    e = raised(lambda: start("192.168.1.20"))
    assert type(e) is RuntimeError and cp.explain(e) == (problem or cp.UNKNOWN)  # (the Wi-Fi search says Wi-Fi)
    gone(procs)


def test_the_mount_helper(monkeypatch, installed):
    monkeypatch.setattr(launcher, "run_pmd3", lambda *a, timeout=0: subprocess.CompletedProcess(a, 1, "", NO_METADATA))
    launcher.mount_developer_image("--rsd", "fd00::1", "1")  # every file there: goes on, as after any mount problem
    (installed / PART).unlink()
    with pytest.raises(damaged.FilesDamagedError):
        launcher.mount_developer_image("--rsd", "fd00::1", "1")


def test_usbmux_import_error(monkeypatch, installed):
    import pymobiledevice3

    monkeypatch.delattr(pymobiledevice3, "usbmux", raising=False)
    monkeypatch.setitem(sys.modules, "pymobiledevice3.usbmux", None)  # importing it raises ModuleNotFoundError
    assert launcher.usb_phones() == []  # no phone on USB as far as we can tell: on to Wi-Fi
    (installed / PART).unlink()
    with pytest.raises(damaged.FilesDamagedError):
        launcher.usb_phones()


def test_a_helper_that_says_nothing_is_checked_against_the_file_list(monkeypatch):
    monkeypatch.setattr(launcher, "QUIET_SECONDS", 0.3)
    checks = []
    monkeypatch.setattr(damaged, "missing_files", lambda: checks.append(1) or ["_internal/python313.dll"])
    procs = helper(monkeypatch, "import time; time.sleep(60)")
    with pytest.raises(damaged.FilesDamagedError):
        launcher.start_wifi_tunnel("192.168.1.20")
    assert len(checks) == 1
    gone(procs)


def test_working_and_failing_helpers_are_as_before(monkeypatch):
    monkeypatch.setattr(launcher, "QUIET_SECONDS", 0.0)
    procs = helper(monkeypatch, "import time; time.sleep(1.2); print('fd00::1 54321')")  # slow, all files there
    assert launcher.start_wifi_tunnel("192.168.1.20")[1:] == ("fd00::1", "54321")
    # an optional part that a helper does without, and goes on
    procs += helper(monkeypatch, f"import sys; print({NO_MODULE!r}, file=sys.stderr); print('fd00::1 54321')")
    assert launcher.start_wifi_tunnel("192.168.1.20")[1:] == ("fd00::1", "54321")
    procs += helper(monkeypatch, "import sys; print('x ERROR Device is not connected', file=sys.stderr)")
    with pytest.raises(RuntimeError) as e:
        launcher.start_usb_tunnel("u")
    assert not isinstance(e.value, damaged.FilesDamagedError) and cp.explain(e.value) == cp.USB_TUNNEL
    gone(procs)


def tunnels(monkeypatch, tunnel=None):
    import phonyscreen.discovery as disc

    monkeypatch.setattr(launcher, "usb_phones", lambda: [])
    monkeypatch.setattr(launcher, "save_config", lambda cfg: None)
    monkeypatch.setattr(launcher, "WIFI_WAIT_SECONDS", 0)
    monkeypatch.setattr(disc, "answers", lambda ip, **_k: True)
    if tunnel is not None:
        monkeypatch.setattr(launcher, "start_wifi_tunnel", tunnel)
    t = launcher.Tunnels({"udid": "u", "wifi_ip": "192.168.1.20"}, False, None)
    t.took_over = True
    return t


def test_the_wifi_search_ends_at_once_but_a_wifi_failure_is_still_wifi(monkeypatch):
    tries = []

    def broken(ip, job=None, on_line=None, **_k):
        tries.append(ip)
        raise damaged.FilesDamagedError("x")

    t = tunnels(monkeypatch, broken)
    monkeypatch.setattr(launcher, "WIFI_WAIT_SECONDS", 600)
    assert cp.explain(raised(lambda: t.open(lambda s: None))) == cp.DAMAGED and len(tries) == 1

    def no_answer(ip, job=None, on_line=None, **_k):
        raise RuntimeError("no tunnel after 45 s")

    t = tunnels(monkeypatch, no_answer)
    assert cp.explain(raised(lambda: t.open(lambda s: None))) == cp.NO_WIFI


def test_setup_says_so_instead_of_asking_for_apple_devices(monkeypatch, installed):
    from phonyscreen.setupwin import SetupError

    from phonyscreen import pairing
    from phonyscreen.setupproblem import StepProblem

    def missing(*a):
        raise ModuleNotFoundError("No module named 'pymobiledevice3.usbmux'")

    monkeypatch.setattr(pairing, "cable", missing)
    e = raised(launcher.setup_checks({})["apple"])  # every file there: an error like any other, by its name
    assert isinstance(e, StepProblem) and e.problem.code == "ModuleNotFoundError"
    (installed / PART).unlink()
    e = raised(launcher.setup_checks({})["apple"])
    assert isinstance(e, SetupError) and damaged.TEXT in str(e) and "www.froglead.com/phonyscreen" in str(e)

    def no_service(*a):
        raise pairing.Failed("apple", "ConnectionFailedToUsbmuxdError")

    monkeypatch.setattr(pairing, "cable", no_service)
    assert launcher.setup_checks({})["apple"]()[0] is False


# -- the packaged exe's last word --------------------------------------------------------------------------
def test_what_the_exe_does_with_an_error(tmp_path, monkeypatch):
    boxes, hooked = [], []
    monkeypatch.setattr(damaged, "offer_setup", lambda: boxes.append(1) or True)
    monkeypatch.setattr(sys, "excepthook", lambda *a: hooked.append(a[0]))

    def ending(argv, error):
        try:
            raise error
        except Exception:  # noqa: BLE001
            return damaged.stopped(argv)

    assert not ending(["pmd3"], ImportError("x")) and not hooked  # from source: Python's own traceback
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    root = app_folder(tmp_path)
    damaged.write_list(root)
    monkeypatch.setattr(damaged, "app_root", lambda: root)
    for argv in (["pmd3", "lockdown"], ["pmd3-wait"], ["tunnel-service"]):  # printed and over: never a box
        hooked.clear()
        assert ending(argv, OSError("x")) and hooked == [OSError] and not boxes
    assert not ending([], ImportError("x")) and not boxes  # every file there: a bug, not damage
    assert not ending([], ValueError("a bug")) and not boxes
    (root / PART).unlink()
    assert ending([], ImportError("x")) and boxes == [1]  # its window can't load: said in a box
    assert ending([], OSError("x")) and boxes == [1, 1]


def test_the_entry_point_hands_errors_over(monkeypatch):
    spec = importlib.util.spec_from_file_location("phonyscreen_entry", ROOT / "phonyscreen.py")
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    monkeypatch.setattr(launcher, "main", lambda: 7)
    assert entry.run() == 7

    def broken():
        raise ImportError("x")

    monkeypatch.setattr(launcher, "main", broken)
    with pytest.raises(ImportError):
        entry.run()
    seen = []
    monkeypatch.setattr(damaged, "stopped", lambda argv: seen.append(argv) or True)
    monkeypatch.setattr(sys, "argv", ["PhonyScreen.exe", "pmd3", "lockdown", "start-tunnel"])

    def passthrough():  # launcher.main hands pymobiledevice3 its own command line, then it fails
        sys.argv = ["pymobiledevice3", "lockdown", "start-tunnel"]
        raise ImportError("x")

    monkeypatch.setattr(launcher, "main", passthrough)
    assert entry.run() == 1 and seen == [["pmd3", "lockdown", "start-tunnel"]]  # still known as a helper


# -- the backend and the window ----------------------------------------------------------------------------
def test_no_more_tries_and_couldnt_reconnect_at_once(monkeypatch):
    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.05,))
    box, link, mirrors, seen = {"status": ""}, Link(), [], []
    real_open = link.open

    def opening(set_status):
        if link.opens:  # after the drop: the helper can't run any more
            link.opens += 1
            raise damaged.FilesDamagedError("x")
        return real_open(set_status)

    link.open = opening
    t = run_backend(monkeypatch, box, link, mirrors)
    try:
        watch(box, lambda: "error" in box, seen)
        assert mirror.reconnect_stuck(box, time.perf_counter())  # not after 30 s: nothing is being tried
        assert mirror.stuck_problem(box) == cp.DAMAGED
        time.sleep(0.5)  # ten times the delay between tries
        assert link.opens == 2 and "retry_at" not in box
    finally:
        box["quit"] = True
        t.join(5)
    assert not t.is_alive()


def test_import_errors_keep_retrying_until_a_file_is_missing(monkeypatch, installed):
    """The launcher's and the backend's own code, the helper printing the same import error on every try."""
    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.05,))
    procs = helper(monkeypatch, f"import sys; print({NO_METADATA!r}, file=sys.stderr)")
    link = tunnels(monkeypatch)
    box: dict = {"status": ""}
    t = threading.Thread(target=mirror.run_backend, args=(box, 900, threading.Event(), None, link), daemon=True)
    t.start()
    try:
        watch(box, lambda: link.opens >= 3, [])  # it goes on trying
        assert cp.explain(box["error"]) == cp.NO_WIFI
        (installed / PART).unlink()
        watch(box, lambda: cp.explain(box["error"]) == cp.DAMAGED, [])
        tries = link.opens
        time.sleep(0.5)
        assert link.opens == tries and "retry_at" not in box
        assert box["status"] == "Couldn't connect: " + damaged.TEXT
    finally:
        box["quit"] = True
        t.join(5)
    assert not t.is_alive()
    gone(procs)


def test_an_import_error_in_the_window_itself(monkeypatch, installed):
    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.05,))

    class Broken:
        opens = 0

        def open(self, set_status):
            self.opens += 1
            raise ImportError("DLL load failed while importing _x")

        def close(self):
            pass

    link, box = Broken(), {"status": ""}
    t = threading.Thread(target=mirror.run_backend, args=(box, 900, threading.Event(), None, link), daemon=True)
    t.start()
    try:
        watch(box, lambda: link.opens >= 3, [])
        assert cp.explain(box["error"]) == cp.UNKNOWN
        (installed / PART).unlink()
        watch(box, lambda: cp.explain(box["error"]) == cp.DAMAGED, [])
    finally:
        box["quit"] = True
        t.join(5)
    assert not t.is_alive()


def test_both_screens_offer_the_download_page():
    pygame.init()
    style.reset()
    s = pygame.Surface((420, 1000), pygame.SRCALPHA)
    words = []
    real = style.text
    try:
        style.text = lambda t, *a, **k: words.append(t) or real(t, *a, **k)
        hits = viewer.draw_connecting(s, 40, 420, 912, "Couldn't connect: x", True, 0.0, problem=cp.DAMAGED)
        assert list(hits) == ["download", "help"]
        again = viewer.draw_reconnect_failed(s, 40, 420, 912, "Couldn't connect: x", cp.DAMAGED)
        assert list(again) == ["download", "help", "report"]
    finally:
        style.text = real
    assert not any("rying again" in w for w in words) and "Open download page" in words
    small = viewer.draw_reconnect_failed(s, 40, 260, 560, "", cp.DAMAGED)
    assert all(r.left >= 0 and r.right <= 260 and r.bottom <= 600 for r in small.values())


def test_the_button_opens_the_download_page(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")
    drawn: dict = {}
    real_draw = viewer.draw_connecting

    def draw(*a, **k):
        hits = real_draw(*a, **k)
        drawn.update(hits=hits, surf=a[0])
        return hits

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        box["error"] = damaged.FilesDamagedError("x")
        box["status"] = "Couldn't connect: " + mirror.connect_problem(box["error"])
        ready.set()
        while not box.get("quit"):
            time.sleep(0.02)

    monkeypatch.setattr(viewer, "draw_connecting", draw)
    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    opened, errors = [], []
    monkeypatch.setitem(sys.modules, "webbrowser", types.SimpleNamespace(open=opened.append))

    def body():
        try:
            wait_until(lambda: "download" in drawn.get("hits", {}), what="the screen")
            r = drawn["hits"]["download"].move(*drawn["surf"].get_abs_offset())
            for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
                pygame.event.post(pygame.event.Event(t, pos=r.center, button=1, touch=False))
            wait_until(lambda: opened, what="the download page")
        except Exception as e:  # pragma: no cover
            errors.append(e)
        finally:
            post_quit()

    threading.Thread(target=body, daemon=True).start()
    with deadline():
        assert viewer.main([]) == 0
    assert not errors and opened == [damaged.DOWNLOAD_URL]
    pygame.quit()
