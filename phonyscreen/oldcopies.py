"""Older PhonyScreen copies left behind (v0.3; owner's pick 2026-12-10: ask, then remove).

A new download unzipped in another folder leaves the earlier copy (~300 MB) and the shortcuts that start
it. On each start of the packaged app: the Start-menu and desktop shortcuts are pointed at this copy
(the start-at-login task already is, ``autostart.sync``), and an earlier copy still on disk is offered
for removal in the window: "An older PhonyScreen is in <folder>. Remove it?" Settings and logs in
%APPDATA%\\PhonyScreen stay. "Keep" is remembered (config ``kept_copies``).

Earlier copies are found from the folders this app has run from (config ``install_dirs``, written by each
packaged start) and from where the existing shortcuts point (copies older than this version). PhonyScreen
runs as admin and config.json is the user's, so a folder is removed only if it looks like a PhonyScreen
build (``looks_like_app``), isn't this copy or one of its parents, and the user said so.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterable, Optional

log = logging.getLogger("phonyscreen.oldcopies")

EXE = "PhonyScreen.exe"
REMEMBER = 10  # install folders kept in config
NO_WINDOW = 0x08000000


def current_dir() -> Optional[Path]:
    """This copy's folder (the packaged app only)."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).resolve().parent


def looks_like_app(folder: Path) -> bool:
    """A PhonyScreen build folder: its exe and the libraries the build collects next to it."""
    try:
        internal = folder / "_internal"
        return ((folder / EXE).is_file() and (internal / "pymobiledevice3").is_dir()
                and (internal / "pygame").is_dir())
    except OSError:
        return False


def _norm(p: Path) -> str:
    return os.path.normcase(str(p.resolve()))


def _is_inside(child: Path, parent: Path) -> bool:
    c, p = _norm(child), _norm(parent)
    return c == p or c.startswith(p.rstrip("\\/") + os.sep)


def candidates(here: Path, remembered: Iterable[str], shortcut_targets: Iterable[str],
               kept: Iterable[str]) -> list[Path]:
    """Earlier copies to offer for removal, the most recently used first. Pure apart from looking at disk."""
    kept_n = {os.path.normcase(k) for k in kept}
    seen: set[str] = set()
    out: list[Path] = []
    folders = [Path(d) for d in remembered] + [Path(t).parent for t in shortcut_targets if t]
    for f in folders:
        try:
            key = _norm(f)
        except OSError:
            continue
        if key in seen or key in kept_n:
            continue
        seen.add(key)
        if f.name.endswith((".previous", ".update")):
            continue  # the updater's own folders: it cleans them up itself
        if _is_inside(here, f) or _is_inside(f, here):
            continue  # this copy, or a folder holding it
        if looks_like_app(f):
            out.append(f)
    return out


def remember(cfg: dict, here: Path) -> list[str]:
    """``install_dirs`` with this copy first."""
    dirs = [str(here)] + [d for d in (cfg.get("install_dirs") or []) if os.path.normcase(d) != os.path.normcase(str(here))]
    return dirs[:REMEMBER]


def shortcut_targets() -> list[str]:
    """Where the Start-menu and desktop shortcuts named PhonyScreen point."""
    if sys.platform != "win32":
        return []
    script = (
        "$s = New-Object -ComObject WScript.Shell; "
        "foreach ($d in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) { "
        "$p = Join-Path $d 'PhonyScreen.lnk'; if (Test-Path $p) { $s.CreateShortcut($p).TargetPath } }"
    )
    try:
        res = subprocess.run([_powershell(), "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=20, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        log.debug("old copies: couldn't read the shortcuts: %s", e)
        return []
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def _powershell() -> str:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    return os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def remove(folder: Path, here: Optional[Path]) -> Optional[str]:
    """Delete an earlier copy; None when done, else why not (in words for the user)."""
    if not looks_like_app(folder):
        return "it doesn't look like a PhonyScreen folder any more"
    if here is not None and (_is_inside(here, folder) or _is_inside(folder, here)):
        return "that is this copy"
    failed: list[str] = []

    def onexc(func, path, exc) -> None:  # read-only files: clear the flag once, then give up on that file
        try:
            os.chmod(path, 0o666)
            func(path)
        except OSError:
            failed.append(path)

    if sys.version_info >= (3, 12):
        shutil.rmtree(folder, onexc=onexc)
    else:  # pragma: no cover - the app ships Python 3.13
        shutil.rmtree(folder, onerror=lambda f, p, e: onexc(f, p, e[1]))
    if failed or folder.exists():
        log.warning("old copies: %d file(s) in %s couldn't be removed", len(failed), folder)
        return "some files are in use (is that copy still running?)"
    log.info("old copies: removed %s", folder)
    return None


def folder_size(folder: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(folder):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total
