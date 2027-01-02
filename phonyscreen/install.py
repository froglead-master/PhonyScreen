"""PhonyScreen installed by its setup (v0.4; owner 2026-12-10: an installer is easier to manage).

``installer/PhonyScreen.iss`` (Inno Setup) installs per machine into Program Files, adds the Start-menu
shortcut and an entry in Settings > Apps with an uninstaller. The zip stays as a way to try PhonyScreen
first: a zip copy works as before and offers to install itself (``Updater.move_to_install``).

How a copy knows it is the installed one: the setup's uninstall entry (HKLM, admins only) names this
folder as its ``InstallLocation``. Updates of an installed copy keep swapping folders (``updater``,
with its rollback); they carry the uninstaller files over (``carry_uninstaller``) and set the version
the uninstall entry shows (``set_display_version``).
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
import time
from functools import lru_cache
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# The setup's AppId (installer/PhonyScreen.iss): never change it, or Windows sees a second app.
APP_ID = "{9A76524A-39D4-4303-AE23-5E06A1A3694E}"
UNINSTALL_KEY = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1"
SETUP_ASSET = "PhonyScreen-Setup.exe"  # the x64 setup (also what Arm64 PCs ran before there was an Arm64 build)
ARCHES = ("x64", "arm64")


def arch() -> str:
    """The PC's own architecture: "arm64" or "x64". ``platform.machine()`` names Windows' own (it says
    ARM64 in an x64 Python emulated on Arm too), so an x64 copy on an Arm PC moves to the Arm64 build at
    its next update (Arm64 build, 2026-12-11: decoding a third cheaper than under emulation)."""
    import platform

    return "arm64" if platform.machine().upper() in ("ARM64", "AARCH64") else "x64"


def setup_asset(machine: str = "x64") -> str:
    """The release's setup for an architecture (``PhonyScreen-Setup.exe`` / ``PhonyScreen-Setup-arm64.exe``)."""
    return SETUP_ASSET if machine == "x64" else f"PhonyScreen-Setup-{machine}.exe"
UNINSTALLER_GLOB = "unins*.*"  # unins000.exe / .dat (/ .msg): Inno Setup's uninstaller and its log


def _open_key(write: bool = False):
    import winreg

    access = (winreg.KEY_READ | winreg.KEY_SET_VALUE if write else winreg.KEY_READ) | winreg.KEY_WOW64_64KEY
    return winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, UNINSTALL_KEY, 0, access)


def installed_location() -> Optional[Path]:
    """The folder the setup installed into, or None (not installed, or not Windows)."""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with _open_key() as key:
            value, _kind = winreg.QueryValueEx(key, "InstallLocation")
    except OSError:
        return None
    value = str(value or "").strip().rstrip("\\/")
    return Path(value) if value else None


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve()))
    except OSError:
        return False


def is_installed(folder: Optional[Path], location: Optional[Path] = None) -> bool:
    """True when ``folder`` is the copy the setup installed."""
    if folder is None:
        return False
    location = location if location is not None else installed_location()
    return location is not None and _same(folder, location)


@lru_cache(maxsize=1)  # it can't change while this copy runs; the window asks every frame Settings is open
def this_copy_installed() -> bool:
    """The running PhonyScreen.exe is the installed copy (False for dev runs and zip copies)."""
    if not getattr(sys, "frozen", False):
        return False
    return is_installed(Path(sys.executable).resolve().parent)


def carry_uninstaller(old: Path, new: Path) -> int:
    """Copy the setup's uninstaller files from the folder being replaced into the new one (an update
    swaps folders, and the uninstaller lives in the install folder); returns how many were copied."""
    n = 0
    for f in old.glob(UNINSTALLER_GLOB):
        if f.is_file() and not (new / f.name).exists():
            shutil.copy2(f, new / f.name)
            n += 1
    return n


def set_display_version(version: str, folder: Optional[Path] = None) -> bool:
    """After an update: the version Settings > Apps shows for the installed copy."""
    if sys.platform != "win32":
        return False
    folder = folder if folder is not None else Path(sys.executable).resolve().parent
    if not is_installed(folder):
        return False
    try:
        import winreg

        with _open_key(write=True) as key:
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, version)
        logger.info("install: Settings > Apps now shows version %s", version)
        return True
    except OSError as e:
        logger.warning("install: couldn't set the version in Settings > Apps: %s", e)
        return False


# -- a zip copy installing itself ---------------------------------------------------------------------
def program_files() -> Optional[Path]:
    """Program Files from the registry (HKLM, admins only), not from environment variables, which
    any program running as the user can change for this admin process."""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            value, _kind = winreg.QueryValueEx(key, "ProgramFilesDir")
        return Path(str(value)) if value else None
    except OSError:
        return None


def setup_dir() -> Optional[Path]:
    """Where a zip copy puts the verified setup before running it: an admin-only folder, so nothing
    running as the user can swap the file between the check and the start."""
    root = program_files()
    return root / "PhonyScreen.setup" if root is not None else None


SETUP_KEPT = 120.0  # s: a setup written this recently may be about to run (a running one can't be deleted anyway)


def remove_setup_dir(kept: float = 0.0) -> bool:
    """The setup that installed this copy is no longer needed (~60 MB). True: nothing is there any more. Needs administrator
    rights: since 0.4 the window runs without them, so the Tunnel service does it (0.9.2; until then it stayed for good,
    and the log said "removed" at every start)."""
    d = setup_dir()
    try:
        if d is None or not d.is_dir():
            return True
        if any(time.time() - f.stat().st_mtime < kept for f in d.iterdir()):
            return False
        shutil.rmtree(d, ignore_errors=True)
        if d.is_dir():
            return False
    except OSError:
        return False
    logger.info("install: removed the downloaded setup (%s)", d)
    return True
