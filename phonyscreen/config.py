"""PhonyScreen settings, stored in %APPDATA%\\PhonyScreen\\config.json."""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from pathlib import Path

CONFIG_PATH = Path(os.environ.get("APPDATA", Path.home())) / "PhonyScreen" / "config.json"
OLD_CONFIG_PATH = CONFIG_PATH.parent.parent / "PhonePane" / "config.json"  # the app's former name
_lock = threading.Lock()  # the window and the backend thread both write settings


def load_config() -> dict:
    if not CONFIG_PATH.exists() and OLD_CONFIG_PATH.exists():  # keep the paired phone and settings
        with contextlib.suppress(Exception):
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            CONFIG_PATH.write_text(OLD_CONFIG_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    with contextlib.suppress(Exception):
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    return {}


def save_config(cfg: dict) -> None:
    """Write the whole file at once (a temporary file renamed over it): a reader never sees half a
    file, which would read as empty settings and lose the paired phone on the next update."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_name(f"{CONFIG_PATH.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    for attempt in range(20):
        try:
            os.replace(tmp, CONFIG_PATH)
            return
        except PermissionError:  # Windows: another process is reading it this instant
            if attempt == 19:
                with contextlib.suppress(OSError):
                    tmp.unlink()
                raise
            time.sleep(0.02)


def update_config(**values: object) -> None:
    """Merge values into the saved settings (re-reads first, so concurrent writers don't clobber)."""
    with _lock:
        cfg = load_config()
        cfg.update(values)
        save_config(cfg)
