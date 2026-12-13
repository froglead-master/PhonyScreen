"""Test-wide settings."""

import os

# No real tray icon or global hotkey from window tests (tests that need one use a fake: test_tray.py)
os.environ.setdefault("PHONYSCREEN_NO_TRAY", "1")
# Nor the Bluetooth link to a real iPhone's notifications (test_notify.py uses fakes)
os.environ.setdefault("PHONYSCREEN_NO_ANCS", "1")
# Nor a watch on Windows locking (test_lock_session.py drives it)
os.environ.setdefault("PHONYSCREEN_NO_SESSION", "1")
# SDL's dummy sound driver (plays nothing, runs at the real pace). GitHub's runners have no sound device:
# there each pygame.init() spent ~8 s looking for one, two thirds of the whole run (2026-12-13).
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
# Window animations in software (test_gpuanim.py turns the GPU path on where it needs it)
os.environ.setdefault("PHONYSCREEN_NO_GPU_ANIM", "1")
# Nor the window's shadow window (test_shadow.py makes one where it needs it)
os.environ.setdefault("PHONYSCREEN_NO_SHADOW", "1")
os.environ.setdefault("PHONYSCREEN_NO_DROP_TARGET", "1")
os.environ.setdefault("PHONYSCREEN_NO_STANDBY", "1")  # (no tunnel helper started ahead of time; test_standby.py)
os.environ.setdefault("PHONYSCREEN_NO_HELLO_CHECK", "1")  # (no WinRT call per window; test_hello.py asks once)  # (tests post DROP_EVENT; dropin.py has its own tests)

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _dark_theme(monkeypatch):
    """The dark palette whatever this PC's Windows mode is (GitHub's runners are in light mode); tests of
    the theme set their own."""
    from phonyscreen import style

    monkeypatch.setattr(style, "windows_is_light", lambda: False)
    style.set_theme("dark")
    yield
    style.set_theme("dark")
