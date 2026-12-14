"""Voluntary support (owner 2026-12-14): a link to the owner's GitHub Sponsors page, never a paywall.

Settings › About has a "Support PhonyScreen" button. Once, after ``WAIT_DAYS`` of use and ``WAIT_RUNS`` starts that
reached the iPhone's picture, a card like the first-session tips asks (overlays.support_card); it shows in one
session only, whatever the user does with it (config ``support_shown``).

The address is fixed here, never read from a server or a file: nobody can point it elsewhere.
"""

from __future__ import annotations

SUPPORT_URL = "https://github.com/sponsors/froglead-master"
WAIT_DAYS = 14
WAIT_RUNS = 10


def count_run(cfg: dict, now: float) -> dict:
    """The config values to save for a start that reached the picture: the first one's time, and the count."""
    return {"support_since": cfg.get("support_since") or now, "support_runs": int(cfg.get("support_runs") or 0) + 1}


def due(cfg: dict, now: float) -> bool:
    """Whether the one-time card should show in this session (``cfg`` as counted by ``count_run``)."""
    if cfg.get("support_shown"):
        return False
    since = cfg.get("support_since")
    return bool(since) and now - float(since) >= WAIT_DAYS * 86400 and int(cfg.get("support_runs") or 0) >= WAIT_RUNS


def open_page() -> None:
    import webbrowser

    webbrowser.open(SUPPORT_URL)
