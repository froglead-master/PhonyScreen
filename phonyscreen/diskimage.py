"""Apple's developer disk image: the copy saved on this PC is used, and downloaded only when it has to be (0.9.2).

Every iPhone restart needs the image added again. pymobiledevice3 11.61.1 keeps a copy in
``~/.pymobiledevice3/Xcode_iOS_DDI_Cryptex``, but used it only if its build was exactly the one it was made for
(27B52), and downloaded from the ``main`` branch of github.com/doronz88/DeveloperDiskImage. That branch has had 27C47
since 2026-12-20: whoever set up after that downloaded ~20 MB again after every iPhone restart, and got no picture
when GitHub couldn't be reached, with a good copy on the disk.

``install`` (in the ``pmd3 mounter`` helper, the only process that adds the image) replaces ``fetch_cryptex_ddi``:

- a complete copy of that build or a newer one is used, with no request to GitHub. Complete = every file has the
  SHA-384 that the copy's own BuildManifest.plist lists for it
- a complete copy of an older build is replaced if the download works within ``REFRESH_SECONDS``, else used
- no copy, or an incomplete one: the download, from the tag of the build pymobiledevice3 was made for (``ddi-27B52``),
  which stays as it is when ``main`` moves on

Apple still signs the image for the iPhone each time it's added (gs.apple.com): that needs the internet with any copy.
pymobiledevice3 is pinned and patched at run time, like lockdowntls.py."""

from __future__ import annotations

import hashlib
import logging
import os
import plistlib
import re
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("pymobiledevice3.phonyscreen.diskimage")  # (pymobiledevice3's CLI prints its loggers)

COMMAND = "mounter"
CONNECT_SECONDS, READ_SECONDS = 8.0, 30.0  # pymobiledevice3's own download waited for ever
REFRESH_SECONDS = 45.0  # for a newer build, while a complete older one is here (setup gives the whole step 150 s)
NOT_DOWNLOADED = "the developer disk image couldn't be downloaded"  # the helper's error line; why, in brackets
_WHY = re.compile(re.escape(NOT_DOWNLOADED) + r" \(([^)\r\n]{1,60})\)")


class ImageNotDownloadedError(RuntimeError):
    """There's no usable copy on this PC and the download failed. ``why`` is a class name or an HTTP number, never an
    error's text."""

    def __init__(self, why: str) -> None:
        super().__init__(f"{NOT_DOWNLOADED} ({why})")
        self.why = why


def not_downloaded(output: str) -> Optional[str]:
    """Why, if a mount helper's output says that the download failed."""
    m = _WHY.search(output)
    return m[1] if m else None


def wants(command: list[str]) -> bool:
    """Whether a helper's command line can add the image."""
    return command[:1] == [COMMAND]


def _train(build: str) -> tuple[int, str]:
    m = re.match(r"(\d+)([A-Z])\d", build)
    return (int(m[1]), m[2]) if m else (0, "")


def recent_enough(build: str, expected: str) -> bool:
    """``expected`` itself or a build of a later train (27C47 after 27B52). Two builds of one train can't be put in
    order: a beta's number is the higher one."""
    return build == expected or _train(build) > _train(expected)


def _payloads(manifest: bytes, folder: Path) -> dict[str, tuple[Path, bytes]]:
    """What the manifest lists: pymobiledevice3's name of each file -> (its place in ``folder``, its SHA-384)."""
    from pymobiledevice3.safe_paths import resolve_device_path
    from pymobiledevice3.services import cryptexd

    listed = cryptexd._cryptex_build_identity(plistlib.loads(manifest), folder)["Manifest"]
    return {field: (resolve_device_path(folder, listed[key]["Info"]["Path"]), listed[key]["Digest"])
            for key, field in cryptexd.CRYPTEX1_PAYLOAD_KEYS.items()}


def saved_build(folder: Path) -> Optional[str]:
    """The build of the copy in ``folder``; None if there's none, or a file of it is missing or isn't as it should be."""
    try:
        manifest = (folder / "BuildManifest.plist").read_bytes()
        for path, digest in _payloads(manifest, folder).values():
            if hashlib.sha384(path.read_bytes()).digest() != digest:
                logger.info("the saved developer disk image isn't complete")
                return None
        return str(plistlib.loads(manifest)["ProductBuildVersion"])
    except Exception as e:  # noqa: BLE001 - a damaged file can fail in many ways: each means "not usable"
        logger.info("no complete developer disk image is saved (%s)", type(e).__name__)
        return None


def _get(url: str, end: Optional[float]) -> bytes:
    import requests

    with requests.get(url, timeout=(CONNECT_SECONDS, READ_SECONDS), stream=True) as r:
        if r.status_code != 200:
            raise ImageNotDownloadedError(f"HTTP {r.status_code}")
        data = bytearray()
        for chunk in r.iter_content(1 << 16):
            data += chunk
            if end is not None and time.monotonic() > end:
                raise ImageNotDownloadedError("too slow")
        return bytes(data)


def download(folder: Path, build: str, seconds: Optional[float] = None) -> None:
    """``build`` into ``folder``: all of it is fetched and checked before a file there changes."""
    from developer_disk_image import repo

    end = time.monotonic() + seconds if seconds is not None else None

    def get(name: str) -> bytes:
        return _get(repo.DEVELOPER_DISK_IMAGE_REPO_RAW_URL_FORMAT.format(
            ref=f"ddi-{build}", path=f"{repo.CRYPTEX_IMAGE_ROOT}/{name}"), end)

    logger.info("downloading the developer disk image (%s)", build)
    try:
        manifest = get("BuildManifest.plist")
        files: list[tuple[Path, bytes]] = []
        for field, (path, digest) in _payloads(manifest, folder).items():
            data = get(repo.CRYPTEX_IMAGE_PAYLOADS[field])
            if hashlib.sha384(data).digest() != digest:
                raise ImageNotDownloadedError("incomplete")
            files.append((path, data))
    except ImageNotDownloadedError:
        raise
    except Exception as e:  # noqa: BLE001 - no network, or a page of a hotel's Wi-Fi in place of the file
        raise ImageNotDownloadedError(type(e).__name__) from e
    for path, data in [*files, (folder / "BuildManifest.plist", manifest)]:  # (the manifest last)
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(path.name + ".part")
        part.write_bytes(data)
        os.replace(part, path)


def fetch(folder: Path, expected: str) -> Path:
    """``folder`` with a complete image in it."""
    build = saved_build(folder)
    if build is not None and recent_enough(build, expected):
        logger.info("using the saved developer disk image (%s)", build)
        return folder
    try:
        download(folder, expected, None if build is None else REFRESH_SECONDS)
    except (ImageNotDownloadedError, OSError) as e:
        if saved_build(folder) is None:  # (asked again: writing the new one may have failed half way)
            raise
        logger.warning("using the saved developer disk image (%s): no newer one (%s)", build,
                       e.why if isinstance(e, ImageNotDownloadedError) else type(e).__name__)
    return folder


def install() -> None:
    from pymobiledevice3.common import get_home_folder
    from pymobiledevice3.exceptions import PyMobileDevice3Exception
    from pymobiledevice3.services import cryptexd

    def fetch_cryptex_ddi() -> Any:
        try:
            return fetch(get_home_folder() / "Xcode_iOS_DDI_Cryptex", cryptexd.LATEST_DDI_BUILD_ID)
        except ImageNotDownloadedError as e:
            raise PyMobileDevice3Exception(str(e)) from e  # (its CLI says these in one line)

    cryptexd.fetch_cryptex_ddi = fetch_cryptex_ddi


def install_quietly() -> None:
    """``install``, unless pymobiledevice3's modules don't load: its own start then says so (tunnelsteps.install_quietly)."""
    try:
        install()
    except Exception:  # noqa: BLE001 - see above
        pass
