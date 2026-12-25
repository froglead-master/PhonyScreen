"""In-app updates from GitHub Releases (froglead-master/PhonyScreen).

Nothing is installed without the user's click. The flow:

1. ``check()``: the latest release from the GitHub API; newer than this version?
2. ``download_verified()``: the release zip and its ``.minisig``, both held in memory. The
   signature must verify with ``PUBLIC_KEY`` (embedded here; the secret half signs releases in the
   GitHub workflow) or ``RECOVERY_KEY`` (kept offline; only after the release key is lost or leaked), and its trusted comment must name this file, this release's version and the
   zip's SHA-256. Anything else is refused and logged (``UpdateRefused``): PhonyScreen runs as
   administrator and isn't code-signed, so this signature is what stands between a download and
   admin rights.
3. ``stage()``: the verified bytes are unpacked next to the install folder (same permissions as
   the app itself, never a user-writable temp folder, which the elevated app would then run code
   from).
4. ``start_helper()``: the NEW version, started from that staging folder with ``--apply-update``,
   says it is ready (so a release that can't even start never replaces anything); only then does
   PhonyScreen close. The helper (``apply_update``) waits for it to exit, swaps the folders
   (the old one is kept as ``<folder>.previous``), starts the new version and waits for it to show
   its window (``mark_started``). If it doesn't, it puts the previous version back and starts that.
   An installed copy (``install.py``) is updated the same way: the swap carries the setup's uninstaller
   files over and sets the version Settings > Apps shows.
5. The next PhonyScreen start reads the result (``take_result``) and says what happened.
6. Once the new version has run fine for ``KEEP_PREVIOUS`` seconds, the previous version's folder and
   the update's state file are deleted (``cleanup_after_update``; owner 2026-12-10: they stayed for
   good, ~300 MB). If PhonyScreen closes before that, the next start does it.

A zip copy can install itself (``Updater.move_to_install``): the latest release's signed setup
(``PhonyScreen-Setup.exe``, checked like the zip) is written to an admin-only folder and run with
``/SILENT ... /LAUNCH=1``; PhonyScreen closes, the setup installs and starts the installed copy, which
removes the zip copy's folder (config ``remove_after_install``).

Settings: ``auto_update`` (check about once a day, on by default); config.json keeps
``update_checked`` (time of the last check).
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from phonyscreen import __version__, secondstart, signing
from phonyscreen import install as install_mod

logger = logging.getLogger(__name__)

REPO = "froglead-master/PhonyScreen"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "PhonyScreen-windows.zip"  # the x64 zip; Arm64: zip_asset("arm64")
SIG_ASSET = ASSET + ".minisig"


def zip_asset(machine: str = "x64") -> str:
    """The release's zip for an architecture (``PhonyScreen-windows.zip`` / ``PhonyScreen-windows-arm64.zip``)."""
    return ASSET if machine == "x64" else f"PhonyScreen-windows-{machine}.zip"


def setup_names() -> set[str]:
    """Every setup a release signs: the elevated step installs any of them (each is checked by its name)."""
    return {install_mod.setup_asset(m) for m in install_mod.ARCHES}
EXE = "PhonyScreen.exe"
# The release key's public half. The secret half is the GitHub secret PHONYSCREEN_SIGNING_KEY
# (docs/RELEASING.md). Never read a key from anywhere else: the app runs as administrator, and a
# key from the environment or config.json would let any program on the account install code.
PUBLIC_KEY = "RWSYX68qEkY1MswhB/+1lWtk7H4NgYrEQewEOO7birC/vcX6pa+z8owy"
# The recovery key's public half (security pass, 2026-12-11; docs/RELEASING.md "If the signing key leaks or
# is lost"). Its secret half is kept offline by the owner, never on GitHub, and signs only the release that
# replaces PUBLIC_KEY after it was lost or leaked. Empty until the owner makes it
# (tools/new_signing_key.py --recovery).
RECOVERY_KEY = "RWSg0PiBqECLd0t+ASNHsnOCW06PhfcQLvhPZLXvBK4bSvdZdMKkC+Ba"


def trusted_keys() -> list[str]:
    """The keys a release may be signed with: the release key, then the recovery key if there is one."""
    return [k for k in (PUBLIC_KEY, RECOVERY_KEY) if k]
CHECK_EVERY = 24 * 3600.0  # automatic checks: about once a day
MAX_ZIP = 1024 * 1024 * 1024
START_TIMEOUT = 90.0  # the new version must show its window within this time, or it's rolled back
KEEP_PREVIOUS = 60.0  # after that, the new version runs this long before the previous one is deleted
HELPER_READY_TIMEOUT = 45.0
MARKER_ENV = "PHONYSCREEN_UPDATE_MARKER"
quitting_for_update = False  # set when PhonyScreen closes so the helper can replace it (no "Press Enter")
# Test servers only (tests, the end-to-end run): the address of the "latest release" JSON. The
# signature is still checked against PUBLIC_KEY, so another address can't install anything unsigned.
API_ENV = "PHONYSCREEN_UPDATE_API"


class UpdateError(Exception):
    """Checking or downloading failed (network, GitHub)."""


class UpdateRefused(UpdateError):
    """The download didn't verify: nothing is installed."""


def parse_version(text: str) -> Optional[tuple[int, ...]]:
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", (text or "").strip())
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def is_newer(candidate: str, current: str = __version__) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    if a is None or b is None:
        return False
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


@dataclass
class Release:
    tag: str
    version: str  # without the "v"
    notes: str
    page: str  # the release page on GitHub
    zip_url: str
    sig_url: str
    size: int
    setup_url: str = ""  # the setup and its signature (releases since 0.4.0)
    setup_sig_url: str = ""
    zip_name: str = ASSET  # the files chosen for this PC's architecture: each signature must name them
    setup_name: str = install_mod.SETUP_ASSET


def release_from_json(data: dict, machine: Optional[str] = None) -> Optional[Release]:
    """The release from GitHub's API answer, or None if it has no signed Windows zip. ``machine`` (default:
    this PC's, ``install.arch``): an Arm64 PC takes the Arm64 zip and setup when the release has them
    (signed), else the x64 ones (as before there was an Arm64 build); an x64 PC only ever the x64 ones."""
    tag = str(data.get("tag_name") or "")
    if data.get("draft") or data.get("prerelease") or parse_version(tag) is None:
        return None
    machine = machine or install_mod.arch()
    assets = {a.get("name"): a for a in data.get("assets") or [] if isinstance(a, dict)}
    zip_name = setup_name = ""
    for m in ([machine, "x64"] if machine != "x64" else ["x64"]):
        if assets.get(zip_asset(m)) and assets.get(zip_asset(m) + ".minisig"):
            zip_name = zip_asset(m)
            setup_name = install_mod.setup_asset(m)
            break
    if not zip_name:
        return None
    z, s = assets[zip_name], assets[zip_name + ".minisig"]
    setup, setup_sig = assets.get(setup_name), assets.get(setup_name + ".minisig")
    return Release(tag=tag, version=tag.lstrip("v"), notes=str(data.get("body") or "").strip(),
                   page=str(data.get("html_url") or f"https://github.com/{REPO}/releases"),
                   zip_url=str(z.get("browser_download_url")), sig_url=str(s.get("browser_download_url")),
                   size=int(z.get("size") or 0),
                   setup_url=str(setup.get("browser_download_url") or "") if setup and setup_sig else "",
                   setup_sig_url=str(setup_sig.get("browser_download_url") or "") if setup and setup_sig else "",
                   zip_name=zip_name, setup_name=setup_name)


def _get(url: str, limit: int, timeout: float = 30.0, progress: Optional[Callable[[int, int], None]] = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "PhonyScreen-updater", "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - https (or a test server)
            total = int(resp.headers.get("Content-Length") or 0)
            if total > limit:
                raise UpdateRefused(f"{url} is too big ({total} bytes)")
            buf = io.BytesIO()
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                buf.write(chunk)
                if buf.tell() > limit:
                    raise UpdateRefused(f"{url} is too big")
                if progress:
                    progress(buf.tell(), total)
            return buf.getvalue()
    except UpdateError:
        raise
    except Exception as e:  # noqa: BLE001 - network problems of any kind
        raise UpdateError(f"couldn't download {url}: {e}") from None


def latest_release(timeout: float = 15.0) -> Optional[Release]:
    url = os.environ.get(API_ENV) or API_URL
    raw = _get(url, 2 * 1024 * 1024, timeout)
    try:
        return release_from_json(json.loads(raw))
    except ValueError as e:
        raise UpdateError(f"unexpected answer from {url}: {e}") from None


def check(current: str = __version__) -> Optional[Release]:
    """The latest release if it is newer than ``current``, else None. Raises UpdateError."""
    rel = latest_release()
    if rel is None:
        logger.info("update check: no signed release found")
        return None
    if not is_newer(rel.version, current):
        logger.info("update check: %s is the latest (this is %s)", rel.version, current)
        return None
    logger.info("update check: %s is available (this is %s)", rel.version, current)
    return rel


def parse_trusted_comment(text: str) -> dict[str, str]:
    """``PhonyScreen-windows.zip v0.1.1 sha256=<hex>`` -> {"file", "version", "sha256"}."""
    m = re.fullmatch(r"(\S+) v(\d+(?:\.\d+)*) sha256=([0-9a-f]{64})", text.strip())
    if not m:
        raise UpdateRefused(f"unexpected signed comment: {text!r}")
    return {"file": m.group(1), "version": m.group(2), "sha256": m.group(3)}


def trusted_comment(version: str, sha256: str, file: str = ASSET) -> str:
    return f"{file} v{version.lstrip('v')} sha256={sha256}"


def verify_release(data: bytes, signature: str, version: str, public_key: Optional[str] = None,
                   file: str = ASSET) -> None:
    """Raises UpdateRefused unless ``data`` is the signed ``file`` (the zip, or the setup) of exactly
    ``version``."""
    comment, error = None, None
    for i, key in enumerate([public_key] if public_key else trusted_keys()):
        try:
            comment = signing.verify(data, signature, key)
        except signing.SignatureError as e:
            error = error or e  # the release key's reason, if neither verifies
            continue
        if i:
            logger.warning("update %s v%s is signed with the recovery key", file, version.lstrip("v"))
        break
    if comment is None:
        raise UpdateRefused(f"signature: {error}") from None
    fields = parse_trusted_comment(comment)
    if fields["file"] != file:
        raise UpdateRefused(f"signed for another file ({fields['file']})")
    if fields["version"] != version.lstrip("v"):
        raise UpdateRefused(f"signed as version {fields['version']}, offered as {version}")
    digest = hashlib.sha256(data).hexdigest()
    if digest != fields["sha256"]:
        raise UpdateRefused(f"SHA-256 {digest} isn't the signed {fields['sha256']}")


def download_verified(rel: Release, progress: Optional[Callable[[int, int], None]] = None) -> bytes:
    """The release zip, verified (signature with the embedded key, version, SHA-256)."""
    signature = _get(rel.sig_url, 64 * 1024).decode("utf-8", "replace")
    data = _get(rel.zip_url, MAX_ZIP, timeout=60.0, progress=progress)
    try:
        verify_release(data, signature, rel.version, file=rel.zip_name)
    except UpdateRefused as e:
        logger.warning("update %s REFUSED, nothing installed: %s", rel.version, e)
        raise
    logger.info("update %s (%s) downloaded and verified (%d bytes, sha256 %s)", rel.version, rel.zip_name,
                len(data), hashlib.sha256(data).hexdigest())
    return data


def download_setup_verified(rel: Release, progress: Optional[Callable[[int, int], None]] = None) -> bytes:
    """The release's setup, verified like the zip (it runs with admin rights)."""
    return download_setup_and_signature(rel, progress)[0]


def download_setup_and_signature(rel: Release,
                                 progress: Optional[Callable[[int, int], None]] = None) -> tuple[bytes, str]:
    """The setup, verified, and its signature (the elevated step checks it again: ``elevated_setup_main``)."""
    if not rel.setup_url or not rel.setup_sig_url:
        raise UpdateError(f"release {rel.version} has no signed setup")
    signature = _get(rel.setup_sig_url, 64 * 1024).decode("utf-8", "replace")
    data = _get(rel.setup_url, MAX_ZIP, timeout=60.0, progress=progress)
    try:
        verify_release(data, signature, rel.version, file=rel.setup_name)
    except UpdateRefused as e:
        logger.warning("setup %s REFUSED, nothing run: %s", rel.version, e)
        raise
    logger.info("setup %s downloaded and verified (%d bytes, sha256 %s)", rel.version, len(data),
                hashlib.sha256(data).hexdigest())
    return data, signature


# -- an installed copy without admin rights (v0.4, the PhonyScreen Tunnel service) -----------------------
# Its window runs as the user and can't change Program Files, so an update runs the release's signed setup
# through one elevated step (Windows' prompt): ``PhonyScreen.exe --install-setup SETUP SIG VERSION``. That
# step reads both files ONCE, checks the signature with the embedded key, the version and that it's newer,
# then writes those same bytes into the admin-only setup folder and starts the setup there: a file swapped
# in the user's temp folder meanwhile can't get through. The setup stops the service, replaces the files
# and starts PhonyScreen again as the user (``/LAUNCH=1``, ``runasoriginaluser``).
INSTALL_SETUP_ARG = "--install-setup"


def needs_elevated_update() -> bool:
    """An installed copy whose window has no admin rights (it uses the tunnel service)."""
    try:
        from phonyscreen import launcher

        return bool(launcher.USE_SERVICE) and install_mod.this_copy_installed()
    except Exception:  # noqa: BLE001
        return False


def elevated_setup_main(argv: list[str], is_admin: Callable[[], bool]) -> int:
    """``--install-setup SETUP SIG VERSION``, run elevated: verify, stage, start the setup. 0 = started."""
    if len(argv) != 4 or argv[0] != INSTALL_SETUP_ARG:
        logger.warning("install-setup: bad arguments")
        return 2
    if not is_admin():
        logger.warning("install-setup: not elevated")
        return 3
    setup_path, sig_path, version = Path(argv[1]), Path(argv[2]), argv[3]
    try:
        data = setup_path.read_bytes()
        signature = sig_path.read_text(encoding="utf-8", errors="replace")
        if setup_path.name not in setup_names():  # (x64 or Arm64; its signature must name that same file)
            raise UpdateRefused(f"{setup_path.name} isn't one of the release's setups")
        verify_release(data, signature, version, file=setup_path.name)
        if not is_newer(version, __version__):
            raise UpdateRefused(f"{version} isn't newer than {__version__}")
        path = stage_setup(data, name=setup_path.name)  # the bytes just verified, never the file again
        start_setup(path)
    except UpdateRefused as e:
        logger.warning("install-setup %s REFUSED, nothing run: %s", version, e)
        return 4
    except Exception:  # noqa: BLE001
        logger.exception("install-setup %s failed", version)
        return 5
    logger.info("install-setup %s: the setup runs", version)
    return 0


def run_elevated(args: list[str], timeout: float = 600.0) -> Optional[int]:
    """Run this exe with ``args`` elevated (Windows' prompt) and wait: its exit code, None if the user
    said no or it couldn't start."""
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):  # noqa: N801
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetExitCodeProcess.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40 | 0x400  # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    info.lpVerb, info.lpFile = "runas", sys.executable
    info.lpParameters = subprocess.list2cmdline(args)
    info.nShow = 0
    if not shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        logger.info("elevated step not started (error %d: declined?)", ctypes.get_last_error())
        return None
    try:
        k32.WaitForSingleObject(info.hProcess, int(timeout * 1000))
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return int(code.value)
    finally:
        k32.CloseHandle(info.hProcess)


def stage_setup(data: bytes, folder: Optional[Path] = None, name: str = install_mod.SETUP_ASSET) -> Path:
    """Write the verified setup into a fresh admin-only folder (``install.setup_dir``)."""
    folder = folder if folder is not None else install_mod.setup_dir()
    if folder is None:
        raise UpdateError("couldn't find Program Files")
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    path = folder / name
    path.write_bytes(data)
    return path


# (its messages stay on: a file in use asks "Try again" instead of ending the update without a word)
SETUP_ARGS = ["/SILENT", "/NORESTART", "/LAUNCH=1"]


def start_setup(path: Path) -> subprocess.Popen:
    logger.info("starting the setup: %s %s", path, " ".join(SETUP_ARGS))
    return subprocess.Popen([str(path), *SETUP_ARGS], cwd=str(path.parent), close_fds=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


# -- install -----------------------------------------------------------------------------------------
def install_dir() -> Optional[Path]:
    """The folder of the running PhonyScreen.exe; None when running from source (no install)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return None


def staging_dir(install: Path, version: str) -> Path:
    return install.with_name(f"{install.name}.update-{version}")


def state_file(install: Path) -> Path:
    return install.with_name(f"{install.name}.update.json")


def stage(data: bytes, install: Path, version: str) -> Path:
    """Unpack the verified zip next to the install folder; returns the new app's folder (with its exe)."""
    dest = staging_dir(install, version)
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    root = dest.resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            target = (dest / info.filename).resolve()
            if root != target and root not in target.parents:
                raise UpdateRefused(f"zip entry outside the folder: {info.filename}")
        zf.extractall(dest)
    app = next((p.parent for p in [dest / EXE, *dest.glob(f"*/{EXE}")] if p.is_file()), None)
    if app is None:
        raise UpdateRefused(f"no {EXE} in the release zip")
    return app


def write_state(path: Path, **values: Any) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(values), encoding="utf-8")
    os.replace(tmp, path)


def read_state(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def start_helper(app: Path, install: Path, version: str, restart_args: list[str]) -> subprocess.Popen:
    """Start the new version as the update helper (it replaces the files once PhonyScreen exits)."""
    state = state_file(install)
    write_state(state, phase="starting", version=version, previous=__version__)
    cmd = [str(app / EXE), "--apply-update", "--install", str(install), "--pid", str(os.getpid()),
           "--version", version, "--previous", __version__, "--args", json.dumps(restart_args)]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    logger.info("starting the update helper: %s", app / EXE)
    return subprocess.Popen(cmd, cwd=str(app), creationflags=flags, close_fds=True)


def wait_helper_ready(proc: subprocess.Popen, install: Path, timeout: float = HELPER_READY_TIMEOUT) -> bool:
    """True once the helper (the new version) says it runs; False if it exited or never did."""
    state = state_file(install)
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if read_state(state).get("phase") == "ready":
            return True
        if proc.poll() is not None:
            logger.warning("the update helper exited with %s before it was ready", proc.returncode)
            return False
        time.sleep(0.2)
    logger.warning("the update helper didn't get ready within %.0f s", timeout)
    with _suppress():
        proc.kill()
    return False


class _suppress:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: Any) -> bool:
        return True


def _pid_alive(pid: int) -> bool:
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes

    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = ctypes.c_void_p
    h = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not h:
        return False
    try:
        return k.WaitForSingleObject(ctypes.c_void_p(h), 0) == 0x102  # WAIT_TIMEOUT: still running
    finally:
        k.CloseHandle(ctypes.c_void_p(h))


def _rename(src: Path, dst: Path, timeout: float = 30.0) -> None:
    """Rename, retrying while files are still in use (PhonyScreen and its helpers closing, a virus scan)."""
    end = time.monotonic() + timeout
    while True:
        try:
            os.replace(src, dst)
            return
        except OSError:
            if time.monotonic() > end:
                raise
            time.sleep(0.5)


def _default_start(exe: Path, args: list[str], env: dict) -> subprocess.Popen:
    # Nothing inherited from the helper's console: with a terminal as stdin the frozen app would wait
    # for Enter after closing (seen in the end-to-end run), holding its files.
    return subprocess.Popen([str(exe), *args], cwd=str(exe.parent), env=env, close_fds=True,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def _end_others(install: Path, keep: int) -> None:
    """Close any other PhonyScreen still running from the install folder (a second window, a stuck
    copy): the user asked to replace it. Gracefully first (its own close), then for good."""
    if sys.platform != "win32":
        return
    try:
        from phonyscreen import instances

        exe = str(install / EXE).lower()
        for p in instances.list_processes():
            if p["pid"] not in (os.getpid(), keep) and exe in (p.get("cmd") or "").lower():
                logger.info("update helper: closing PhonyScreen pid %d (still running from the install folder): %s",
                            p["pid"], instances.end_process(p["pid"], graceful=10.0))
    except Exception:  # noqa: BLE001 - the rename below retries and reports
        logger.exception("update helper: couldn't look for other PhonyScreen processes")


def apply_update(install: Path, app: Path, version: str, previous: str, wait_pid: int, restart_args: list[str],
                 start: Callable[[Path, list[str], dict], Any] = _default_start,
                 start_timeout: float = START_TIMEOUT) -> str:
    """The helper's work (runs from the staging folder, as the new version): "done" or "rolled_back"."""
    state = state_file(install)
    own = dict(os.environ, **{secondstart.BY_UPDATER: "1"})  # these starts open a window, whatever is open: we wait for it below
    write_state(state, phase="ready", version=version, previous=previous)
    logger.info("update helper %s: waiting for PhonyScreen %s (pid %d) to close", version, previous, wait_pid)
    end = time.monotonic() + 120
    while wait_pid and _pid_alive(wait_pid) and time.monotonic() < end:
        time.sleep(0.2)
    _end_others(install, wait_pid)
    new = install.with_name(install.name + ".new")
    old = install.with_name(install.name + ".previous")
    failed = install.with_name(install.name + ".failed")
    try:
        for p in (new, failed):
            if p.exists():
                shutil.rmtree(p)
        shutil.copytree(app, new)
        carried = install_mod.carry_uninstaller(install, new)  # an installed copy's uninstaller stays
        if carried:
            logger.info("update helper: kept the setup's uninstaller (%d files)", carried)
        if old.exists():
            shutil.rmtree(old)
        if sys.platform == "win32":  # v0.4: the tunnel service runs this folder's exe; its path stays the same
            from phonyscreen import tunnelsvc

            with _suppress():
                tunnelsvc.stop()
        _rename(install, old)
        _rename(new, install)
    except Exception as e:  # noqa: BLE001 - nothing changed for the user: start the old version again
        logger.exception("update helper: couldn't swap the folders")
        if not install.exists() and old.exists():
            with _suppress():
                _rename(old, install)
        write_state(state, phase="failed", version=version, previous=previous, reason=f"couldn't replace the files: {e}")
        start(install / EXE, restart_args, own)
        return "failed"
    marker = install.with_name(f"{install.name}.update-started")
    with _suppress():
        marker.unlink()
    env = dict(own, **{MARKER_ENV: str(marker)})
    logger.info("update helper: files replaced; starting PhonyScreen %s", version)
    proc = start(install / EXE, restart_args, env)
    end = time.monotonic() + start_timeout
    reason = f"it didn't open its window within {start_timeout:.0f} s"
    while time.monotonic() < end:
        if marker.exists():
            write_state(state, phase="done", version=version, previous=previous)
            with _suppress():
                install_mod.set_display_version(version, install)
            logger.info("update helper: PhonyScreen %s started; done (previous version kept in %s)", version, old)
            return "done"
        code = proc.poll() if proc is not None else None
        if code is not None:
            reason = f"it exited with code {code} before opening its window"
            break
        time.sleep(0.25)
    logger.warning("update helper: PhonyScreen %s failed to start (%s): rolling back to %s", version, reason, previous)
    if proc is not None and proc.poll() is None:
        with _suppress():
            proc.kill()
            proc.wait(10)
    try:
        _rename(install, failed)
        _rename(old, install)
    except Exception:  # noqa: BLE001
        logger.exception("update helper: rollback failed")
        write_state(state, phase="rollback_failed", version=version, previous=previous, reason=reason)
        return "rollback_failed"
    write_state(state, phase="rolled_back", version=version, previous=previous, reason=reason)
    start(install / EXE, restart_args, {k: v for k, v in own.items() if k != MARKER_ENV})
    return "rolled_back"


def helper_main(argv: list[str]) -> int:
    """``PhonyScreen.exe --apply-update --install DIR --pid N --version V --previous P --args JSON``."""
    import argparse

    ap = argparse.ArgumentParser(prog="PhonyScreen --apply-update")
    ap.add_argument("--apply-update", action="store_true")
    ap.add_argument("--install", required=True)
    ap.add_argument("--pid", type=int, default=0)
    ap.add_argument("--version", required=True)
    ap.add_argument("--previous", default="")
    ap.add_argument("--args", default="[]")
    a = ap.parse_args(argv)
    app = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path.cwd()
    result = apply_update(Path(a.install), app, a.version, a.previous, a.pid, list(json.loads(a.args)))
    return 0 if result == "done" else 1


def mark_started() -> None:
    """Called once the window is up: tells the update helper this version starts fine."""
    marker = os.environ.pop(MARKER_ENV, "")
    if marker:
        try:
            Path(marker).write_text(__version__, encoding="utf-8")
            logger.info("update: started fine (told the update helper)")
        except OSError as e:
            logger.warning("update: couldn't write the start marker: %s", e)


def previous_dir(install: Path) -> Path:
    return install.with_name(install.name + ".previous")


def cleanup_after_update(install: Path) -> None:
    """The new version proved itself: delete the previous version's folder and the update's state file
    (the state file last, so a cleanup cut short is done again on the next start)."""
    old = previous_dir(install)
    if old.exists():
        shutil.rmtree(old, ignore_errors=True)
        if old.exists():
            logger.warning("update: couldn't delete all of %s (files in use?); trying again on the next start", old)
            return
        logger.info("update: deleted the previous version (%s)", old)
    with _suppress():
        state_file(install).unlink()


def _later(delay: float, fn: Callable[[], None]) -> None:
    """Run ``fn`` after ``delay`` s on a background thread (it never holds up PhonyScreen closing)."""
    def run() -> None:
        time.sleep(delay)
        try:
            fn()
        except Exception:  # noqa: BLE001
            logger.exception("update: cleanup failed")

    threading.Thread(target=run, daemon=True, name="update-cleanup").start()


def take_result(install: Optional[Path] = None) -> Optional[dict]:
    """After an update (or a rollback): what happened, once; also tidies the leftover folders, and after
    a good update the previous version and the state file (``cleanup_after_update``)."""
    install = install or install_dir()
    if install is None:
        return None
    for leftover in install.parent.glob(f"{install.name}.update-*"):
        if leftover.is_dir():
            shutil.rmtree(leftover, ignore_errors=True)  # the helper may still be running from one: next time
    failed = install.with_name(install.name + ".failed")
    if failed.exists():
        shutil.rmtree(failed, ignore_errors=True)
    path = state_file(install)
    if read_state(path).get("phase") not in ("starting", "ready"):  # the helper is done with its marker
        with _suppress():
            install.with_name(f"{install.name}.update-started").unlink()
    st = read_state(path)
    phase = st.get("phase")
    if phase in ("done", "rolled_back", "failed", "rollback_failed") and not st.get("shown"):
        write_state(path, **dict(st, shown=True))
        if phase == "done":  # running fine for a minute: the previous version can go
            _later(KEEP_PREVIOUS, lambda: cleanup_after_update(install))
        return st
    if st.get("shown"):  # a later start: the minute passed (or PhonyScreen closed before it)
        if phase == "done":
            _later(0.0, lambda: cleanup_after_update(install))
        else:  # a rollback's message was shown: its state is of no more use
            with _suppress():
                path.unlink()
    return None


# -- for the window ----------------------------------------------------------------------------------
@dataclass
class Updater:
    """What the window shows; the work runs on threads. ``phase``: idle, checking, uptodate,
    available, downloading, installing, error, refused."""
    phase: str = "idle"
    release: Optional[Release] = None
    message: str = ""
    progress: float = 0.0
    checked_at: float = 0.0
    dismissed: str = ""  # the version the user said Later to (this session)
    on_quit: Optional[Callable[[], None]] = None  # closes the window once the helper is ready
    move_phase: str = ""  # a zip copy installing itself: "", downloading, starting, error
    move_message: str = ""
    move_progress: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def can_move(self) -> bool:
        """A zip copy (the packaged app, not the setup's install) can install itself."""
        return install_dir() is not None and not install_mod.this_copy_installed()

    def move_to_install(self, before_start: Optional[Callable[[], None]] = None) -> None:
        """Download the latest signed setup, run it and close; ``before_start`` runs just before
        (the window remembers this folder for the installed copy to remove)."""
        with self._lock:
            if self.move_phase in ("downloading", "starting") or not self.can_move:
                return
            self.move_phase, self.move_message, self.move_progress = "downloading", "", 0.0
        threading.Thread(target=self._move, args=(before_start,), daemon=True, name="install-app").start()

    def _move(self, before_start: Optional[Callable[[], None]]) -> None:
        def prog(done: int, total: int) -> None:
            self.move_progress = done / total if total else 0.0

        try:
            rel = latest_release()
            if rel is None or not rel.setup_url:
                raise UpdateError("the latest release has no installer yet")
            data = download_setup_verified(rel, prog)
            self.move_phase = "starting"
            path = stage_setup(data, name=rel.setup_name)
            if before_start is not None:
                before_start()
            start_setup(path)
        except UpdateRefused:
            self.move_phase = "error"
            self.move_message = "The download didn't pass the security check, so nothing was installed."
            return
        except Exception as e:  # noqa: BLE001
            logger.exception("installing PhonyScreen failed")
            self.move_phase, self.move_message = "error", f"Couldn't install: {e}"
            return
        logger.info("the setup runs; closing this copy so it can install")
        global quitting_for_update
        quitting_for_update = True
        if self.on_quit is not None:
            self.on_quit()

    def _install_with_setup(self, rel: Release, prog: Callable[[int, int], None]) -> None:
        """An installed copy without admin rights: the signed setup, through one elevated step."""
        import tempfile

        data, signature = download_setup_and_signature(rel, prog)
        self.phase = "installing"
        folder = Path(tempfile.mkdtemp(prefix="PhonyScreen-update-"))
        try:
            setup, sig = folder / rel.setup_name, folder / (rel.setup_name + ".minisig")
            setup.write_bytes(data)
            sig.write_text(signature, encoding="utf-8")
            logger.info("update %s: asking Windows for the rights to run the setup", rel.version)
            code = run_elevated([INSTALL_SETUP_ARG, str(setup), str(sig), rel.version])
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        if code is None:
            self.phase, self.message = "error", "Installing needs Windows' permission. Click Install to try again."
            return
        if code == 4:
            raise UpdateRefused("the elevated step refused the setup")
        if code != 0:
            raise UpdateError(f"the setup didn't start (code {code}); nothing was changed")
        logger.info("update %s: the setup runs; closing PhonyScreen so it can replace the files", rel.version)
        global quitting_for_update
        quitting_for_update = True
        if self.on_quit is not None:
            self.on_quit()

    @property
    def can_install(self) -> bool:
        return install_dir() is not None

    @property
    def notice(self) -> Optional[Release]:
        """The release to show in the notice, if any."""
        if self.phase in ("available", "downloading", "installing", "refused", "error") and self.release is not None:
            if self.phase == "available" and self.dismissed == self.release.version:
                return None
            return self.release
        return None

    def check(self, manual: bool = False) -> None:
        with self._lock:
            if self.phase in ("checking", "downloading", "installing"):
                return
            self.phase, self.message = "checking", ""
        threading.Thread(target=self._check, args=(manual,), daemon=True, name="update-check").start()

    def _check(self, manual: bool) -> None:
        try:
            rel = check()
        except UpdateError as e:
            logger.info("update check failed: %s", e)
            self.phase, self.message = "error", "Couldn't check for updates. Try again later."
            if not manual:
                self.phase = "idle"
            return
        finally:
            self.checked_at = time.time()
        if rel is None:
            self.phase, self.release = "uptodate", None
        else:
            self.release, self.phase = rel, "available"
            if manual:
                self.dismissed = ""

    def later(self) -> None:
        if self.release is not None:
            self.dismissed = self.release.version
        if self.phase in ("refused", "error"):
            self.phase = "available" if self.release is not None else "idle"

    def install(self, restart_args: list[str]) -> None:
        rel = self.release
        if rel is None or self.phase in ("downloading", "installing"):
            return
        if not self.can_install:
            self.message = "Updates install in PhonyScreen.exe. This copy runs from source: use git pull."
            return
        self.phase, self.progress, self.message = "downloading", 0.0, ""
        threading.Thread(target=self._install, args=(rel, restart_args), daemon=True, name="update-install").start()

    def _install(self, rel: Release, restart_args: list[str]) -> None:
        install = install_dir()
        assert install is not None

        def prog(done: int, total: int) -> None:
            self.progress = done / total if total else 0.0

        try:
            if needs_elevated_update():
                self._install_with_setup(rel, prog)
                return
            data = download_verified(rel, prog)
            self.phase = "installing"
            app = stage(data, install, rel.version)
            proc = start_helper(app, install, rel.version, restart_args)
            if not wait_helper_ready(proc, install):
                raise UpdateError("the new version didn't start; nothing was changed")
        except UpdateRefused as e:
            logger.warning("update %s refused: %s", rel.version, e)
            self.phase, self.message = "refused", "The download didn't pass the security check, so nothing was installed."
            return
        except Exception as e:  # noqa: BLE001
            logger.exception("update %s failed", rel.version)
            self.phase, self.message = "error", f"The update didn't work: {e}"
            return
        logger.info("update %s: the helper is ready; closing PhonyScreen so it can replace the files", rel.version)
        global quitting_for_update
        quitting_for_update = True
        if self.on_quit is not None:
            self.on_quit()
