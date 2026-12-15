"""Background work kept referenced until it ends.

asyncio holds tasks only weakly. A task waiting on something only it can reach (its own connection, a future
nobody else holds) is garbage once its caller drops it, and the garbage collector ends it mid-way: the log
then says "Task was destroyed but it is pending!" and the work is lost (a stream restart vanished that way,
owner 2026-11-23). A ``concurrent.futures.Future`` from ``asyncio.run_coroutine_threadsafe`` holds its task
(cancelling the one cancels the other), so keeping that future keeps the task too.
"""

from __future__ import annotations

import threading
from typing import Any, TypeVar

F = TypeVar("F")

_kept: set[Any] = set()
_lock = threading.Lock()  # futures end on the loop's thread, ``keep`` runs on any


def keep(fut: F) -> F:
    """Hold ``fut`` (an asyncio task / future or a concurrent future) until it is done; returns it."""
    with _lock:
        _kept.add(fut)
    fut.add_done_callback(_release)  # type: ignore[attr-defined]
    return fut


def _release(fut: Any) -> None:
    with _lock:
        _kept.discard(fut)


def held() -> int:
    """How many are held now (tests)."""
    with _lock:
        return len(_kept)
