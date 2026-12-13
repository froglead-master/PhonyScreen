"""A tunnel helper started ahead of time (v0.7 R6, time to picture).

A tunnel helper is a new process each time: Python's start and pymobiledevice3's imports took ~2 s of the ~3 s
from "Opening a tunnel" to "Tunnel up" (measured on the owner's PC, 2026-12-14). ``Standby`` starts one as soon
as PhonyScreen starts (the window's launcher on an admin run, the Tunnel service when it starts): it loads
everything, then waits for its command line on stdin (``launcher``'s ``pmd3-wait``). ``take`` hands it the
command line of the tunnel that's needed and returns it as the helper; without a ready one the caller starts a
helper as before.

Only the process that started it holds its stdin, and what it's handed is a command line the caller would have
started anyway (the service checks it with ``helper_args`` first).
"""

from __future__ import annotations

import contextlib
import json
import logging
import subprocess
import sys
import threading
from typing import Any, Callable, Optional

logger = logging.getLogger("phonyscreen.standby")

NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def read_command(stream: Any) -> Optional[list[str]]:
    """The waiting helper's side: its command line, one JSON list of strings on a line; None at the end (the
    starter closed it unused) or for anything else."""
    line = stream.readline()
    if not line.strip():
        return None
    try:
        args = json.loads(line)
    except ValueError:
        return None
    if not isinstance(args, list) or not args or not all(isinstance(a, str) for a in args):
        return None
    return args


class Standby:
    """One waiting helper. ``command`` = its command line (it loads, then reads stdin); ``job`` gets it (it ends
    with us). Thread-safe: ``warm`` from one thread, ``take`` from another."""

    def __init__(self, command: Callable[[], list[str]], job: Optional[Any] = None) -> None:
        self.command, self.job = command, job
        self.proc: Optional[subprocess.Popen] = None
        self.lock = threading.Lock()

    def warm(self) -> None:
        """Start one unless one waits already."""
        with self.lock:
            if self.proc is not None and self.proc.poll() is None:
                return
            try:
                proc = subprocess.Popen(
                    self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
            except OSError as e:
                logger.info("standby helper: couldn't start it (%s)", e)
                self.proc = None
                return
            if self.job is not None:
                with contextlib.suppress(Exception):
                    self.job.add(proc)
            self.proc = proc
            logger.info("standby helper %d started", proc.pid)

    def take(self, args: list[str]) -> Optional[subprocess.Popen]:
        """The waiting helper, now running ``args``; None if none waits (or it couldn't be handed them)."""
        with self.lock:
            proc, self.proc = self.proc, None
        if proc is None or proc.poll() is not None:
            return None
        try:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(list(args)) + "\n")
            proc.stdin.close()
        except (OSError, ValueError) as e:
            logger.info("standby helper %d: couldn't hand it the command (%s)", proc.pid, e)
            _end(proc)
            return None
        logger.info("standby helper %d: %s", proc.pid, " ".join(args[:2]))
        return proc

    def close(self) -> None:
        """End a helper still waiting (closing its stdin is enough: it ends there)."""
        with self.lock:
            proc, self.proc = self.proc, None
        if proc is not None:
            _end(proc)


def _end(proc: subprocess.Popen) -> None:
    with contextlib.suppress(Exception):
        if proc.stdin is not None:
            proc.stdin.close()
    with contextlib.suppress(Exception):
        proc.wait(timeout=2)
    if proc.poll() is None:
        with contextlib.suppress(Exception):
            proc.kill()
