"""Test-wide settings."""

import os

# No real tray icon or global hotkey from window tests (tests that need one use a fake: test_tray.py)
os.environ.setdefault("PHONYSCREEN_NO_TRAY", "1")
