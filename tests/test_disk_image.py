"""Apple's developer disk image (0.9.2): a good copy on this PC is used without asking GitHub, a failed download never
stops someone who has one, and without one the messages say that the download failed. Made-up images, and GitHub is a
server on this PC."""

import asyncio
import hashlib
import http.server
import plistlib
import subprocess
import sys
import threading
import time
from pathlib import Path

import pygame
import pytest

from phonyscreen import connectproblem, diskimage, launcher, mirror, setupproblem, style, viewer

pytest.importorskip("pymobiledevice3")

from developer_disk_image import repo  # noqa: E402
from pymobiledevice3 import common  # noqa: E402
from pymobiledevice3.exceptions import PyMobileDevice3Exception, TSSError  # noqa: E402
from pymobiledevice3.restore import tss  # noqa: E402
from pymobiledevice3.services import cryptexd  # noqa: E402

EXPECTED = "27B52"
NAMES = {"Cryptex1,GenericDmg": "Image.dmg", "Cryptex1,GenericTrustCache": "Image.dmg.trustcache",
         "Cryptex1,CryptexInfoPlist": "Image.dmg.cryptex_info", "Cryptex1,GenericVolume": "Image.dmg.root_hash"}


def image(build):
    """A made-up image: file name -> bytes, the manifest as Apple's lists its files."""
    files = {name: f"{build} {name} ".encode() * 5000 for name in NAMES.values()}
    listed = {key: {"Digest": hashlib.sha384(files[name]).digest(), "Info": {"Path": name}} for key, name in NAMES.items()}
    manifest = {"ProductBuildVersion": build, "BuildIdentities": [
        {"Info": {"Variant": "Something else"}},
        {"Info": {"Variant": "Made-up Developer Disk Image Cryptex"}, "Manifest": listed, "Cryptex1,UseProductClass": True,
         "Cryptex1,SubType": 1, "Cryptex1,NonceDomain": 2, "Cryptex1,Version": "1", "Cryptex1,PreauthorizationVersion": "1"}]}
    return {**files, "BuildManifest.plist": plistlib.dumps(manifest)}


def save(folder, files):
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)


def saved(folder):
    return {p.name: p.read_bytes() for p in folder.iterdir()} if folder.exists() else {}


class GitHub:
    """What raw.githubusercontent.com would say: ``tags`` = tag -> files."""

    def __init__(self):
        self.tags, self.asked, self.status, self.drip = {f"ddi-{EXPECTED}": image(EXPECTED)}, [], 200, False
        hub = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                tag, _, path = self.path.strip("/").partition("/")
                hub.asked.append((tag, path.rsplit("/", 1)[-1]))
                data = hub.tags.get(tag, {}).get(path.removeprefix(repo.CRYPTEX_IMAGE_ROOT + "/"))
                status = hub.status if hub.status != 200 else 404 if data is None else 200
                self.send_response(status)
                self.send_header("Content-Length", str(len(data or b"") if status == 200 else 0))
                self.end_headers()
                if status != 200:
                    return
                for i in range(0, len(data), 70000):
                    self.wfile.write(data[i:i + 70000])
                    if hub.drip:
                        time.sleep(0.3)

            def do_POST(self):  # Apple's signing server
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Length", str(len(hub.apple)))
                self.end_headers()
                self.wfile.write(hub.apple)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *a: None  # (a download given up half way)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self.apple = b"<html>Sign in to the hotel's Wi-Fi</html>"
        self.apple_url = f"http://127.0.0.1:{self.server.server_port}/TSS/controller?action=2"
        self.url = f"http://127.0.0.1:{self.server.server_port}/{{ref}}/{{path}}"


@pytest.fixture
def github(monkeypatch):
    hub = GitHub()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(repo, "DEVELOPER_DISK_IMAGE_REPO_RAW_URL_FORMAT", hub.url)
    yield hub
    hub.server.shutdown()
    hub.server.server_close()


# -- a copy on this PC -------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("build", ["27B52", "27C47", "28A100"])
def test_a_complete_copy_is_used_with_no_request(github, tmp_path, build):
    save(tmp_path, image(build))
    before = saved(tmp_path)
    assert diskimage.fetch(tmp_path, EXPECTED) == tmp_path
    assert github.asked == [] and saved(tmp_path) == before


def _missing(folder):
    (folder / "Image.dmg.root_hash").unlink()


def _cut_off(folder):
    (folder / "Image.dmg").write_bytes(image("27C47")["Image.dmg"][:-1])


def _two_builds_mixed(folder):
    (folder / "Image.dmg.trustcache").write_bytes(image(EXPECTED)["Image.dmg.trustcache"])


def _no_manifest(folder):
    (folder / "BuildManifest.plist").unlink()


def _broken_manifest(folder):
    (folder / "BuildManifest.plist").write_bytes(b"<plist><dict>")


@pytest.mark.parametrize("damage", [_missing, _cut_off, _two_builds_mixed, _no_manifest, _broken_manifest])
def test_an_incomplete_copy_is_not_used(github, tmp_path, damage):
    save(tmp_path, image("27C47"))
    damage(tmp_path)
    diskimage.fetch(tmp_path, EXPECTED)
    assert saved(tmp_path) == image(EXPECTED)
    assert {tag for tag, _name in github.asked} == {"ddi-27B52"}  # the build's own tag, not main


def test_an_incomplete_copy_and_no_download_is_an_error(github, tmp_path):
    save(tmp_path, image("27C47"))
    _missing(tmp_path)
    github.status = 503
    with pytest.raises(diskimage.ImageNotDownloadedError):
        diskimage.fetch(tmp_path, EXPECTED)


def test_an_older_copy_is_replaced_when_the_download_works(github, tmp_path):
    save(tmp_path, image("27A300"))
    diskimage.fetch(tmp_path, EXPECTED)
    assert saved(tmp_path) == image(EXPECTED)


@pytest.mark.parametrize("trouble", ["gone", "error", "no network", "too slow", "damaged", "disk full"])
def test_a_failed_download_never_stops_someone_with_a_copy(github, tmp_path, monkeypatch, trouble):
    save(tmp_path, image("27A300"))
    if trouble == "gone":
        github.tags.clear()
    elif trouble == "error":
        github.status = 500
    elif trouble == "no network":
        import requests

        def no_network(*args, **kwargs):
            raise requests.exceptions.ConnectionError("made up")

        monkeypatch.setattr(requests, "get", no_network)
    elif trouble == "too slow":
        github.drip = True
        monkeypatch.setattr(diskimage, "REFRESH_SECONDS", 0.5)
    elif trouble == "damaged":
        github.tags["ddi-27B52"]["Image.dmg"] = b"something else"
    elif trouble == "disk full":
        def full(self, data):
            raise OSError(28, "made up")

        monkeypatch.setattr(Path, "write_bytes", full)
    before = saved(tmp_path)
    t0 = time.monotonic()
    assert diskimage.fetch(tmp_path, EXPECTED) == tmp_path
    assert saved(tmp_path) == before and time.monotonic() - t0 < 10


def test_which_builds_are_recent_enough():
    assert all(diskimage.recent_enough(b, "27B52") for b in ("27B52", "27C47", "27C5194q", "28A100"))
    assert not any(diskimage.recent_enough(b, "27B52") for b in ("27A300", "26C10", "27B51", "27B5194q", "", "None"))


# -- no copy ----------------------------------------------------------------------------------------------------------------
def test_the_first_download_is_kept(github, tmp_path):
    folder = tmp_path / "new"
    diskimage.fetch(folder, EXPECTED)
    assert saved(folder) == image(EXPECTED) and len(github.asked) == 5
    diskimage.fetch(folder, EXPECTED)
    assert len(github.asked) == 5


def test_no_copy_and_no_download(github, tmp_path):
    github.tags.clear()
    with pytest.raises(diskimage.ImageNotDownloadedError) as e:
        diskimage.fetch(tmp_path, EXPECTED)
    assert e.value.why == "HTTP 404" and saved(tmp_path) == {}
    github.tags["ddi-27B52"] = dict.fromkeys(image(EXPECTED), b"<html>Sign in to the hotel's Wi-Fi</html>")
    with pytest.raises(diskimage.ImageNotDownloadedError):
        diskimage.fetch(tmp_path, EXPECTED)
    github.tags["ddi-27B52"] = image(EXPECTED) | {"Image.dmg.root_hash": b"cut"}
    with pytest.raises(diskimage.ImageNotDownloadedError) as e:
        diskimage.fetch(tmp_path, EXPECTED)
    assert e.value.why == "incomplete" and saved(tmp_path) == {}  # nothing half finished stays


# -- pymobiledevice3, in the helper -------------------------------------------------------------------------------------------
@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(common, "get_home_folder", lambda: tmp_path)
    monkeypatch.setattr(cryptexd, "fetch_cryptex_ddi", cryptexd.fetch_cryptex_ddi)  # (put back afterwards)
    monkeypatch.setattr(tss, "requests", tss.requests)
    return tmp_path / "Xcode_iOS_DDI_Cryptex"


def test_the_mount_helper_reads_the_saved_copy(github, home, monkeypatch):
    """Through ``PhonyScreen.exe pmd3 mounter auto-mount``'s own way in, up to what's sent to the iPhone."""
    from pymobiledevice3 import __main__ as pmd3

    assert cryptexd.LATEST_DDI_BUILD_ID == EXPECTED  # (another pymobiledevice3: look at diskimage.py again)
    save(home, image("27C47"))
    got = []
    monkeypatch.setattr(pmd3, "main", lambda: got.append(cryptexd.load_cryptex1_assets()) or 0)
    monkeypatch.setattr(sys, "argv", ["phonyscreen"])
    assert launcher.main(["pmd3", "mounter", "auto-mount"]) == 0
    assert got[0].image == image("27C47")["Image.dmg"] and github.asked == []


def test_only_the_mount_helper_is_changed(home, monkeypatch):
    from pymobiledevice3 import __main__ as pmd3

    original = cryptexd.fetch_cryptex_ddi
    monkeypatch.setattr(pmd3, "main", lambda: 0)
    monkeypatch.setattr(sys, "argv", ["phonyscreen"])
    launcher.main(["pmd3", "usbmux", "list"])
    assert cryptexd.fetch_cryptex_ddi is original


def test_its_error_is_one_of_pymobiledevice3s(github, home):
    github.status = 500
    diskimage.install()
    with pytest.raises(PyMobileDevice3Exception) as e:
        cryptexd.load_cryptex1_assets()
    failure = diskimage.failure(str(e.value))
    assert isinstance(failure, diskimage.ImageNotDownloadedError) and failure.why == "HTTP 500"


def test_apples_signature_that_cant_be_fetched(github, home, monkeypatch):
    diskimage.install()
    monkeypatch.setattr(tss, "TSS_CONTROLLER_ACTION_URL", github.apple_url)

    def sign():
        return asyncio.run(tss.TSSRequest().send_receive())

    def why():
        with pytest.raises(PyMobileDevice3Exception) as e:
            sign()
        failure = diskimage.failure(str(e.value))
        assert isinstance(failure, diskimage.ImageNotSignedError)
        return failure.why

    assert why() == "HTTP 200"  # a hotel's sign-in page: Apple wasn't reached
    github.apple = b"STATUS=94&MESSAGE=This device isn't eligible for the requested build."
    with pytest.raises(TSSError) as refused:  # Apple's own no is something else
        sign()
    assert diskimage.failure(str(refused.value)) is None
    github.apple = b"STATUS=0&MESSAGE=SUCCESS&REQUEST_STRING=" + plistlib.dumps({"Cryptex1,Ticket": b"ticket"})
    assert sign()["Cryptex1,Ticket"] == b"ticket"

    import requests

    limits = []

    def blocked(url, timeout=None, **kwargs):
        limits.append(timeout)
        raise requests.exceptions.ConnectTimeout("made up")

    monkeypatch.setattr(requests, "post", blocked)
    assert why() == "ConnectTimeout" and limits == [(diskimage.CONNECT_SECONDS, diskimage.READ_SECONDS)]


HELPER = """
import sys
from pathlib import Path
sys.path.insert(0, {root!r})
from developer_disk_image import repo
import asyncio
from pymobiledevice3 import __main__ as pmd3, common
from pymobiledevice3.restore import tss
from pymobiledevice3.services import cryptexd
from phonyscreen import launcher
repo.DEVELOPER_DISK_IMAGE_REPO_RAW_URL_FORMAT = {url!r}
common.get_home_folder = lambda: Path({home!r})
tss.TSS_CONTROLLER_ACTION_URL = {apple!r}


def app(args=None):  # (no iPhone: only what comes from the internet)
    cryptexd.load_cryptex1_assets()
    asyncio.run(tss.TSSRequest().send_receive())


pmd3.app = app
sys.exit(launcher.main(["pmd3", "mounter", "auto-mount"]))
"""


@pytest.mark.parametrize("copy, title, why, window", [
    (False, "Apple's file couldn't be downloaded", "HTTP 404", connectproblem.IMAGE_DOWNLOAD),
    (True, "Apple couldn't be reached", "HTTP 200", connectproblem.APPLE_SIGNS)])
def test_what_a_real_helper_says_is_told(github, tmp_path, monkeypatch, copy, title, why, window):
    """From a helper process of its own to the words in setup and in the window."""
    github.tags.clear()
    if copy:
        save(tmp_path / "Xcode_iOS_DDI_Cryptex", image("27C47"))
    code = HELPER.format(root=str(Path(__file__).parent.parent), url=github.url, home=str(tmp_path), apple=github.apple_url)
    monkeypatch.setattr(launcher, "pmd3_cmd", lambda *a: [sys.executable, "-c", code])
    outcome, out = launcher.mount_watched(lambda: True, poll=0.2)
    problem = setupproblem.image(out)
    assert outcome == "failed" and (problem.title, problem.code) == (title, why)
    monkeypatch.setattr(launcher, "run_pmd3", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", out))
    with pytest.raises(diskimage.ImageNotAddedError) as e:
        launcher.mount_developer_image("--rsd", "::1", "1")
    assert connectproblem.explain(e.value) == window


@pytest.mark.parametrize("copy, line", [(True, "27C47, the copy on this PC"), (False, f"{EXPECTED}, downloaded")])
def test_the_log_says_which_image_was_added(github, tmp_path, monkeypatch, caplog, copy, line):
    """0.9.2: while trying #401 the log couldn't tell which copy was used. From a real helper's output, in setup and in the window."""
    caplog.set_level("INFO")
    github.apple = b"STATUS=0&MESSAGE=SUCCESS&REQUEST_STRING=" + plistlib.dumps({"Cryptex1,Ticket": b"ticket"})
    if copy:
        save(tmp_path / "Xcode_iOS_DDI_Cryptex", image("27C47"))
    code = HELPER.format(root=str(Path(__file__).parent.parent), url=github.url, home=str(tmp_path), apple=github.apple_url)
    monkeypatch.setattr(launcher, "pmd3_cmd", lambda *a: [sys.executable, "-c", code])
    outcome, out = launcher.mount_watched(lambda: True, poll=0.2)
    assert outcome == "ok" and caplog.text.count(f"developer disk image added: {line}") == 1
    monkeypatch.setattr(launcher, "run_pmd3", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", out))
    launcher.mount_developer_image("--rsd", "::1", "1")
    assert caplog.text.count(f"developer disk image added: {line}") == 2


def test_a_download_that_failed_isnt_the_image_used():
    out = ("INFO downloading the developer disk image (27B52)\nWARNING using the saved developer disk image (26A10): "
           "no newer one (HTTP 404)\n")
    assert diskimage.used(out) == "26A10, the copy on this PC"
    assert diskimage.used("already mounted") == ""


# -- the words --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("output", [
    "2026 pymobiledevice3.__main__[1] ERROR the developer disk image couldn't be downloaded (ConnectionError)",
    "developer_disk_image.exceptions.DeveloperDiskImageException: not published under PersonalizedImages: image",
    "requests.exceptions.ConnectionError: HTTPSConnectionPool(host='raw.githubusercontent.com', port=443): Max retries exceeded"])
def test_setup_says_the_download_failed_and_not_to_restart_the_iphone(output):
    p = setupproblem.image(output)
    assert p.title == "Apple's file couldn't be downloaded" and "internet" in p.todo[0]
    assert "estart" not in " ".join((p.what, *p.todo))


def test_setup_says_when_its_apples_signature_that_is_missing():
    p = setupproblem.image("requests.exceptions.ConnectionError: HTTPConnectionPool(host='gs.apple.com', port=80): Max retries exceeded")
    assert p.title == "Apple couldn't be reached" and "on this PC" in p.what and "estart" not in " ".join(p.todo)


def test_the_window_says_it_too():
    p = connectproblem.explain(diskimage.ImageNotDownloadedError("HTTP 404"))
    assert "couldn't be downloaded" in p.text and "couldn't be downloaded" in p.short
    assert not p.setup and "estart" not in p.text + p.short and "404" not in p.text
    pygame.init()
    style.reset()
    s = pygame.Surface((420, 1000), pygame.SRCALPHA)
    assert list(viewer.draw_connecting(s, 40, 420, 912, "", True, 0.0, problem=p, retry_in=5.0)) == ["retry", "help"]


def test_the_window_says_when_apple_couldnt_be_reached():
    """No advice that can't help: no cable, no setup (nor its button), no restart."""
    p = connectproblem.explain(diskimage.ImageNotSignedError("ConnectTimeout"))
    assert "Apple couldn't be reached" in p.text and "internet connection" in p.text and "Apple couldn't be reached" in p.short
    for word in ("usb", "cable", "plug", "setup", "restart", "timeout"):
        assert word not in (p.text + p.short).lower(), word
    assert not (p.setup or p.hold or p.download)  # it tries again by itself
    pygame.init()
    style.reset()
    s = pygame.Surface((420, 1000), pygame.SRCALPHA)
    assert list(viewer.draw_connecting(s, 40, 420, 912, "", True, 0.0, problem=p, retry_in=5.0)) == ["retry", "help"]
    assert list(viewer.draw_reconnect_failed(s, 40, 420, 912, "", p, retry_in=5.0)) == ["retry", "help", "report"]


@pytest.mark.parametrize("output", [
    "ERROR the developer disk image couldn't be downloaded (HTTP 404)",
    "ERROR Apple's signature for the developer disk image couldn't be fetched (ConnectionError)",
    "requests.exceptions.ConnectionError: HTTPSConnectionPool(host='raw.githubusercontent.com', port=443): Max retries exceeded",
    "requests.exceptions.ConnectionError: HTTPConnectionPool(host='gs.apple.com', port=80): Max retries exceeded",
    "ERROR Apple's signing server (TSS) refused the request: not eligible",
    "ERROR The device failed to mount the Personalized image: {'Error': 'InternalError'}", ""])
def test_setup_and_the_window_agree(output, monkeypatch):
    monkeypatch.setattr(launcher, "run_pmd3", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", output))
    window = None
    try:
        launcher.mount_developer_image("--rsd", "::1", "1")
    except diskimage.ImageNotAddedError as e:
        window = connectproblem.explain(e)
    same = {"Apple's file couldn't be downloaded": connectproblem.IMAGE_DOWNLOAD, "Apple couldn't be reached": connectproblem.APPLE_SIGNS}
    assert window == same.get(setupproblem.image(output).title)


# -- mounted already, and trying again -----------------------------------------------------------------------------------------
class Rsd:
    def __init__(self, addr=None):
        self.closed = False

    async def connect(self):
        pass

    async def close(self):
        self.closed = True


def asked(monkeypatch, *answers):
    """What the iPhone says each time it's asked whether the image is mounted (the last one from then on)."""
    left = list(answers)

    async def mounted(rsd):
        answer = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(mirror, "disk_image_mounted", mounted)
    monkeypatch.setattr(mirror, "RemoteServiceDiscoveryService", Rsd)


class NoInternet:
    def mount(self, addr, needed):
        raise diskimage.ImageNotSignedError("ConnectionError")


@pytest.mark.parametrize("first", [False, OSError("no answer")])
def test_mounted_after_all_connects_as_usual(monkeypatch, first):
    asked(monkeypatch, first, True)
    rsd = Rsd()
    fresh = asyncio.run(mirror.ensure_disk_image(rsd, ("h", 1), NoInternet()))
    assert rsd.closed and isinstance(fresh, Rsd) and fresh is not rsd


@pytest.mark.parametrize("second", [False, OSError("no answer")])
def test_not_mounted_says_why(monkeypatch, second):
    asked(monkeypatch, False, second)
    with pytest.raises(diskimage.ImageNotSignedError):
        asyncio.run(mirror.ensure_disk_image(Rsd(), ("h", 1), NoInternet()))


def test_already_mounted_is_no_failure(monkeypatch):
    out = "requests.exceptions.ConnectionError: made up\nERROR DeveloperDiskImage already mounted"
    monkeypatch.setattr(launcher, "run_pmd3", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", out))
    launcher.mount_developer_image("--rsd", "::1", "1")


def test_it_keeps_trying_until_apple_answers(monkeypatch):
    """The real backend: the internet is back at the third try, and nobody clicked."""
    from tests import test_reconnect_stuck as stuck

    class Link(stuck.Link):
        mounts = 0

        def __init__(self):
            super().__init__()
            self.back.set()

        def mount(self, addr, needed):
            self.mounts += 1
            if self.mounts < 3:
                raise diskimage.ImageNotSignedError("ConnectionError")
            return True

        def mark_ok(self):
            pass

    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.3,))
    box, link, mirrors = {}, Link(), [None]  # (its stand-in for the first mirror drops at once: skip that one)
    asked(monkeypatch, False)
    t = stuck.run_backend(monkeypatch, box, link, mirrors)
    end = time.monotonic() + 15
    seen = set()
    while len(mirrors) < 2 and time.monotonic() < end:
        if "error" in box:
            seen.add(connectproblem.explain(box["error"]))
        time.sleep(0.01)
    box["quit"] = True
    t.join(10)
    assert len(mirrors) == 2 and link.mounts == 3 and seen == {connectproblem.APPLE_SIGNS}
