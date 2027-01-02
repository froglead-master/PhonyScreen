"""PhonyScreen's own files are missing or damaged (v0.8.1, roadmap 10d).

A setup stopped halfway left 181 of the installed copy's 2,308 files (2026-12-19). The open window went on from
memory, every new tunnel helper died with "No package metadata was found for pyimg4", and the screen blamed Wi-Fi.
The list of files the build writes decides (``missing_files``; ~25 ms for 2,300 files on the owner's PC). An import
error (``is_damage`` for an exception here, ``in_output`` for a helper's lines) is the hint to ask it: with every
file there it's a bug or a conflict, which the setup wouldn't mend, so it stays an ordinary error (``confirms``).
Only a build without a list (made by hand) goes by the import error alone. Only the standard library here: this has to load when little else does.
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import sys
from pathlib import Path
from typing import Iterator, Optional

logger = logging.getLogger("phonyscreen.damaged")

TEXT = "PhonyScreen's files are damaged. Run the setup again."
DOWNLOAD_URL = "https://www.froglead.com/phonyscreen"  # updates itself within 15 minutes of a release

# a missing module, package metadata (PackageNotFoundError is a ModuleNotFoundError) or DLL, by class name
CLASSES = ("ImportError", "PyInstallerImportError")  # (PyInstaller's: a DLL ctypes loads)
_OUTPUT = re.compile(r"^(?:[\w.]+\.)?(?:PackageNotFoundError|ModuleNotFoundError|ImportError|PyInstallerImportError): "
                     r"|^Python path configuration:$")  # what Python prints when it can't start: its library isn't there

LIST_FILE = "_internal/phonyscreen-files.txt"  # "SIZE PATH" per line (tools/write_file_list.py, run by the build)
VERSION_FILE = "_internal/phonyscreen-version.txt"  # written by the build just before the list
# looked for when neither of the two is there: a build made by hand, or one that lost nearly everything
ESSENTIAL = ("_internal/base_library.zip", "_internal/pymobiledevice3", "_internal/pytun_pmd3",
             "_internal/cryptography", "_internal/av", "_internal/pygame")


class FilesDamagedError(RuntimeError):
    """PhonyScreen can't run its own parts (connectproblem.DAMAGED)."""


def is_damage(e: Optional[BaseException]) -> bool:
    """Was it raised because a module, a package's metadata or a DLL isn't there?"""
    while e is not None:
        if any(cls.__name__ in CLASSES for cls in type(e).__mro__):
            return True
        e = e.__cause__
    return False


def in_output(text: str) -> bool:
    """The same in a helper's output: the last line of its traceback."""
    return any(_OUTPUT.match(line.strip()) for line in text.splitlines())


def _files(folder: str, prefix: str) -> Iterator[tuple[str, int]]:
    with os.scandir(folder) as entries:
        for e in entries:
            if e.is_dir(follow_symlinks=False):
                yield from _files(e.path, f"{prefix}{e.name}/")
            else:  # (the size comes with the folder's listing on Windows: no file is opened)
                yield f"{prefix}{e.name}", e.stat(follow_symlinks=False).st_size


def _app_files(root: Path) -> dict[str, int]:
    """PhonyScreen.exe and everything in _internal. Files beside them (the uninstaller, README) don't matter."""
    found: dict[str, int] = {}
    with contextlib.suppress(OSError):
        found["PhonyScreen.exe"] = (root / "PhonyScreen.exe").stat().st_size
    with contextlib.suppress(OSError):
        found.update(_files(str(root / "_internal"), "_internal/"))
    return found


def write_list(root: Path) -> int:
    """The build's last step before it's packed: its files and their sizes. Returns how many."""
    files = _app_files(root)
    files.pop(LIST_FILE, None)
    (root / LIST_FILE).write_text("".join(f"{size} {name}\n" for name, size in sorted(files.items())),
                                  encoding="utf-8", newline="\n")
    return len(files)


def app_root() -> Path:
    """The packaged app's folder; from source the project's (which has no list)."""
    return Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent


def missing_files(root: Optional[Path] = None) -> list[str]:
    """The packaged app's files that aren't there or have another size than in the build (a copy cut short);
    [] when all is well, and from source."""
    if root is None:
        if not getattr(sys, "frozen", False):
            return []
        root = app_root()
    try:
        lines = (root / LIST_FILE).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        if (root / VERSION_FILE).exists():  # the build writes both
            return [LIST_FILE]
        return [p for p in ESSENTIAL if not (root / p).exists()]
    found = _app_files(root)
    bad = []
    for line in lines:
        size, _, name = line.partition(" ")
        if name and size.isdigit() and found.get(name) != int(size):
            bad.append(name)
    return bad


def check() -> bool:
    """``missing_files`` for this copy, said in the log; True if any are."""
    try:
        bad = missing_files()
    except Exception:  # noqa: BLE001 - a check that breaks says nothing about the files
        logger.exception("couldn't check PhonyScreen's files")
        return False
    if bad:
        logger.error("PhonyScreen's files are damaged: %d missing or changed (%s%s)", len(bad), ", ".join(bad[:8]),
                     ", ..." if len(bad) > 8 else "")
    return bool(bad)


def confirms(error: object) -> bool:
    """An import error, here or in a helper: do the files say so too? Yes when some are missing or changed, or when
    there's no list to ask. No = an ordinary error (the log says so)."""
    if check():
        return True
    if not (app_root() / LIST_FILE).exists():
        return True
    logger.warning("import error, but PhonyScreen's files are all there: %s", error)
    return False


def caused(e: Optional[BaseException]) -> bool:
    """Did damaged files end the app with ``e``? An import error only if they confirm it; any other error when
    some are missing."""
    return isinstance(e, FilesDamagedError) or (confirms(e) if is_damage(e) else check())


def offer_setup() -> bool:
    """For a copy too damaged to open its window: a message box with an offer to open the download page. False if
    it couldn't be shown."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        answer = ctypes.windll.user32.MessageBoxW(None, f"{TEXT}\n\nOpen the download page?", "PhonyScreen",
                                                  0x10 | 0x4)  # MB_ICONERROR | MB_YESNO
    except Exception:  # noqa: BLE001 - ctypes itself may be what's missing
        return False
    if answer == 6:  # IDYES
        with contextlib.suppress(Exception):
            os.startfile(DOWNLOAD_URL)
    return answer != 0


# PhonyScreen.exe's own helper processes, what the setup starts hidden (close), and the checks the build runs: nobody
# sees a message box of theirs
HELPERS = ("pmd3", "pmd3-wait", "tunnel-service", "close", "selftest")


def stopped(argv: list[str]) -> bool:
    """An exception ended the packaged app (phonyscreen.py, inside its ``except``). True = dealt with, exit with 1;
    False = raise it on, to PyInstaller's "Unhandled exception in script" box. That box kept a helper that had
    failed alive, unseen (the Tunnel service starts them where there's no screen), and each try at connecting
    waited 45 s for it."""
    if not getattr(sys, "frozen", False):
        return False
    if argv[:1] and argv[0] in HELPERS:
        sys.excepthook(*sys.exc_info())  # type: ignore[arg-type]  # to its output and the log, as before
        return True
    if not caused(sys.exc_info()[1]):
        return False
    with contextlib.suppress(Exception):
        sys.excepthook(*sys.exc_info())  # type: ignore[arg-type]
    return offer_setup()
