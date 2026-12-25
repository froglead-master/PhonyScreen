"""Logging for every PhonyScreen process: %APPDATA%\\PhonyScreen\\phonyscreen.log.

Set up once per process, as early as possible (the launcher does it before asking for
administrator rights), so each session leaves a trace even when it fails before the window
opens. Every session starts with a banner line saying which process wrote what follows (pid,
elevation, user, and where the log really is): a process started from inside an MSIX-packaged
app (such as a terminal in the Claude desktop app) has its %APPDATA% writes redirected by
Windows to the package's private folder, so its log is not the one an elevated or
double-clicked copy writes.
"""

from __future__ import annotations

import contextlib
import faulthandler
import logging
import os
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Optional

from phonyscreen import TEST_BUILD, __version__, config, logwords

FORMAT = "%(asctime)s [%(process)d] %(levelname)s %(name)s: %(message)s"
MAX_BYTES = 4_000_000

_state: dict[str, Any] = {}  # handler, verbose, crash file


class SharedRotatingFileHandler(RotatingFileHandler):
    """A RotatingFileHandler that keeps logging when the rollover fails. On Windows the rename
    fails while another PhonyScreen process (an earlier instance, the elevated copy) has the file
    open; the stock handler then drops every later record. Here the record goes to the current
    file and the rollover is tried again a minute later."""

    retry_after = 60.0

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self._next_try = 0.0

    def shouldRollover(self, record: logging.LogRecord) -> bool:  # noqa: N802 (logging API)
        if time.monotonic() < self._next_try:
            return False
        return bool(super().shouldRollover(record))

    def doRollover(self) -> None:  # noqa: N802 (logging API)
        try:
            super().doRollover()
        except OSError:
            self._next_try = time.monotonic() + self.retry_after
            if self.stream is None:  # the base class closed it before renaming
                with contextlib.suppress(OSError):
                    self.stream = self._open()


def log_path() -> Path:
    return config.CONFIG_PATH.parent / "phonyscreen.log"


def redirected_to(path: Path) -> Optional[Path]:
    """Where ``path`` (under %APPDATA%) really is, when Windows redirects this process's %APPDATA%
    to an MSIX package's private folder (a process started from a packaged app, such as a terminal
    in the Claude desktop app; the process itself may have no package identity). Resolving the
    path's final name shows the private copy."""
    if sys.platform != "win32":
        return None
    with contextlib.suppress(Exception):
        real = path.resolve()
        if os.path.normcase(str(real)) != os.path.normcase(os.path.abspath(path)) and "\\packages\\" in str(real).lower():
            return real
    return None


def _is_admin() -> bool:
    if sys.platform != "win32":
        return hasattr(os, "geteuid") and os.geteuid() == 0
    with contextlib.suppress(Exception):
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    return False


class FileFormatter(logging.Formatter):
    """The log file's lines, without the folders in them (logwords.py): the file goes into reports for public issues."""

    def format(self, record: logging.LogRecord) -> str:
        return logwords.paths(super().format(record))


def setup(verbose: bool = False, role: str = "") -> Path:
    """Log to the file (and to the console, if there is one). Safe to call again: a second call
    only raises the level for ``-v``."""
    root = logging.getLogger()
    path = log_path()
    if "handler" in _state:
        if verbose and not _state.get("verbose"):
            _state["verbose"] = True
            _apply_levels(True)
        return path
    _state["verbose"] = verbose
    fmt = logging.Formatter(FORMAT)
    handler: Optional[logging.Handler] = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = SharedRotatingFileHandler(path, maxBytes=MAX_BYTES, backupCount=1, encoding="utf-8",
                                            delay=False)
        handler.setFormatter(FileFormatter(FORMAT))
        root.addHandler(handler)
    except Exception as e:  # never stop the app over its log; say so on the console
        print(f"[PhonyScreen] can't write the log file {path}: {e}", file=sys.stderr)
    _state["handler"] = handler
    if sys.stderr is not None:
        console = logging.StreamHandler()
        console.setFormatter(fmt)
        root.addHandler(console)
        _state["console"] = console
    _apply_levels(verbose)
    _install_hooks()
    with contextlib.suppress(Exception):  # Python tracebacks of hard crashes (ctypes, native code)
        _state["crash"] = open(path.with_name("crash.log"), "a", encoding="utf-8")  # noqa: SIM115 - open for the process lifetime
        faulthandler.enable(_state["crash"])
    log = logging.getLogger("phonyscreen")
    log.info(
        "==== PhonyScreen %s [%s] %s(pid %d, parent %d, %s, user %s, %s) argv=%s",
        __version__, TEST_BUILD, f"{role} " if role else "", os.getpid(), os.getppid(),
        "admin" if _is_admin() else "not admin", os.environ.get("USERNAME") or os.environ.get("USER", "?"),
        "frozen" if getattr(sys, "frozen", False) else f"python {sys.version.split()[0]}", sys.argv[1:],
    )
    real = redirected_to(path) if handler is not None else None
    if real is not None:
        log.warning("Windows redirects this process's %%APPDATA%% (it was started from a packaged app): this log "
                    "is really %s. An elevated or double-clicked PhonyScreen logs to %s", real, path)
    else:
        log.info("log: %s", path)
    return path


def _apply_levels(verbose: bool) -> None:
    logging.getLogger().setLevel(logging.DEBUG if verbose else logging.INFO)
    if "console" in _state:  # the console shows the launcher's own lines (print); log lines only with -v
        _state["console"].setLevel(logging.DEBUG if verbose else logging.WARNING)
    logging.getLogger("pymobiledevice3").setLevel(logging.INFO if verbose else logging.WARNING)
    if verbose:  # keyframe requests, decoder rebuilds, RPS gaps, ingress stats
        logging.getLogger("pymobiledevice3.remote.core_device.vnc_server").setLevel(logging.DEBUG)
    for noisy in ("PIL", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.INFO)


def _install_hooks() -> None:
    """Uncaught exceptions on any thread end up in the log, not only on a console nobody sees."""
    log = logging.getLogger("phonyscreen")
    old_hook = sys.excepthook

    def excepthook(tp: Any, value: Any, tb: Any) -> None:
        if not issubclass(tp, KeyboardInterrupt):
            log.critical("uncaught exception", exc_info=(tp, value, tb))
        old_hook(tp, value, tb)

    def thread_hook(args: Any) -> None:
        if args.exc_type is not SystemExit:
            log.critical("uncaught exception in thread %s", getattr(args.thread, "name", "?"),
                         exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = excepthook
    threading.excepthook = thread_hook


def asyncio_exception_handler(loop: Any, context: dict) -> None:
    """For asyncio loops: unhandled task exceptions go to the log with their traceback, and which task or
    future it was (``describe_task``: its name and coroutine; a task destroyed while pending gives no
    traceback, so without it the line couldn't say which one)."""
    exc = context.get("exception")
    what = context.get("task") or context.get("future")
    about = ""
    if what is not None:
        with contextlib.suppress(Exception):
            about = f" ({describe_task(what)})"
    logging.getLogger("phonyscreen").error("asyncio: %s%s", context.get("message", "error"), about,
                                           exc_info=(type(exc), exc, exc.__traceback__) if exc else None)


def describe_task(task: Any) -> str:
    """A task or future for the log: "task 'Task-16': LeanMirror._restart_stream at mirror.py:584, waiting
    in Event.wait at locks.py:213". Names and file names only, never paths (a source run's are in the
    user's home folder), arguments or values. A coroutine the garbage collector already closed has no
    place: its definition's line then ("defined at")."""
    get_coro = getattr(task, "get_coro", None)
    if get_coro is None:  # a plain future
        return type(task).__name__
    name = task.get_name() if hasattr(task, "get_name") else "?"
    coro = get_coro()
    if coro is None:
        return f"task {name!r}"
    parts = [_where(coro)]
    inner, last = getattr(coro, "cr_await", None), None
    for _ in range(50):  # down the chain of awaited coroutines to the innermost one
        if hasattr(inner, "cr_frame"):
            last, inner = inner, inner.cr_await
        elif hasattr(inner, "gi_frame"):
            last, inner = inner, inner.gi_yieldfrom
        else:
            break
    if last is not None:
        parts.append(f"waiting in {_where(last)}")
    elif inner is not None:
        parts.append("waiting on a future")
    return f"task {name!r}: " + ", ".join(parts)


def _where(coro: Any) -> str:
    code = getattr(coro, "cr_code", None) or getattr(coro, "gi_code", None)
    qual = getattr(coro, "__qualname__", None) or getattr(code, "co_qualname", None) or type(coro).__name__
    frame = getattr(coro, "cr_frame", None) or getattr(coro, "gi_frame", None)
    if code is None:
        return str(qual)
    file = Path(code.co_filename).name
    if frame is not None:
        return f"{qual} at {file}:{frame.f_lineno}"
    return f"{qual} (done, defined at {file}:{code.co_firstlineno})"
