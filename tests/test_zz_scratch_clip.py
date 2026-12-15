"""SCRATCH (not for the repo): does a phone copy reach Windows' clipboard in the real window loop?"""

import os
import threading
import time

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import config, viewer, winclip  # noqa: E402
from tests.test_lab_smoke import FakeMirror  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402


def test_phone_copy_reaches_windows(tmp_path, monkeypatch):
    mirror = FakeMirror()
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")
    written = []
    monkeypatch.setattr(winclip, "set_text", lambda text, hwnd=None, private=False: written.append(text) or True)
    monkeypatch.setattr(winclip, "sequence_number", lambda: 7)
    monkeypatch.setattr(winclip, "read_text", lambda: ("windows text", False))

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        box["mirror"] = mirror
        ready.set()
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    log = []

    def script():
        try:
            wait_until(lambda: mirror.display_map is not None, what="loop up")
            time.sleep(0.5)
            mirror.phone_clip = (1, "copied on the phone", False)
            time.sleep(1.0)
            log.append(("after 1st", list(written)))
            mirror.phone_clip = (2, "second copy", False)
            time.sleep(1.0)
            log.append(("after 2nd", list(written)))
        finally:
            wait_until(post_quit, what="QUIT")

    threading.Thread(target=script, daemon=True).start()
    with deadline():
        viewer.main([])
    print(log)
    assert written == ["copied on the phone", "second copy"], log
