"""Apple's developer disk image (0.9.2): a good copy on this PC is used without asking GitHub, a failed download never
stops someone who has one, and without one the messages say that the download failed. Made-up images, and GitHub is a
server on this PC."""

import hashlib
import http.server
import plistlib
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from phonyscreen import connectproblem, diskimage, launcher, setupproblem

pytest.importorskip("pymobiledevice3")

from developer_disk_image import repo  # noqa: E402
from pymobiledevice3 import common  # noqa: E402
from pymobiledevice3.exceptions import PyMobileDevice3Exception  # noqa: E402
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

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.handle_error = lambda *a: None  # (a download given up half way)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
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
    assert diskimage.not_downloaded(str(e.value)) == "HTTP 500"


HELPER = """
import sys
from pathlib import Path
sys.path.insert(0, {root!r})
from developer_disk_image import repo
from pymobiledevice3 import __main__ as pmd3, common
from pymobiledevice3.services import cryptexd
from phonyscreen import launcher
repo.DEVELOPER_DISK_IMAGE_REPO_RAW_URL_FORMAT = {url!r}
common.get_home_folder = lambda: Path({home!r})
pmd3.app = lambda args=None: cryptexd.load_cryptex1_assets()  # (no iPhone: only the part that gets the image)
sys.exit(launcher.main(["pmd3", "mounter", "auto-mount"]))
"""


def test_a_real_helpers_failed_download_is_told(github, tmp_path, monkeypatch):
    """From a helper process of its own to the words in setup and in the window."""
    github.tags.clear()
    code = HELPER.format(root=str(Path(__file__).parent.parent), url=github.url, home=str(tmp_path))
    monkeypatch.setattr(launcher, "pmd3_cmd", lambda *a: [sys.executable, "-c", code])
    outcome, out = launcher.mount_watched(lambda: True, poll=0.2)
    problem = setupproblem.image(out)
    assert outcome == "failed" and (problem.title, problem.code) == ("Apple's file couldn't be downloaded", "HTTP 404")
    monkeypatch.setattr(launcher, "run_pmd3", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", out))
    with pytest.raises(diskimage.ImageNotDownloadedError) as e:
        launcher.mount_developer_image("--rsd", "::1", "1")
    assert connectproblem.explain(e.value) == connectproblem.IMAGE_DOWNLOAD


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
