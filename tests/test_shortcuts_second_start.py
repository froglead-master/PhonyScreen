"""Win + Shift + I and K after PhonyScreen was started while another copy was open (#381): the earlier one still has them when the new
window opens, and closes about 2 s later. Windows' real shortcuts, with Ctrl and Alt added, so that nobody's own are touched."""

import ctypes
import logging
import os
import sys
import threading
import time
from ctypes import wintypes as wt

import pytest

from phonyscreen import secondstart, tray
from tests.windowloop import wait_until

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
MODS = 0x1 | 0x2 | 0x4  # Alt, Ctrl, Shift


def registrar():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    u.RegisterHotKey.restype = wt.BOOL
    u.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
    return u


def is_free(letter):
    u = registrar()
    if u.RegisterHotKey(None, 50, MODS | tray.MOD_WIN, ord(letter)):
        u.UnregisterHotKey(None, 50)
        return True
    return False


class EarlierCopy:
    """Has the shortcuts until ``close``. A thread of its own: Windows gives a shortcut to one thread."""

    def __init__(self, letters="IK"):
        self.letters, self.got, self._up, self._end = letters, [], threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        assert self._up.wait(5) and all(self.got), "the test's own shortcuts are taken on this PC"

    def _run(self):
        u = registrar()
        self.got = [bool(u.RegisterHotKey(None, 60 + n, MODS | tray.MOD_WIN, ord(c))) for n, c in enumerate(self.letters)]
        self._up.set()
        self._end.wait(30)
        for n in range(len(self.letters)):
            u.UnregisterHotKey(None, 60 + n)

    def close(self):
        self._end.set()
        self._thread.join(5)


@pytest.fixture
def start(monkeypatch, caplog):
    caplog.set_level(logging.INFO, "phonyscreen.tray")
    monkeypatch.setattr(tray, "MOD_SHIFT", MODS)
    monkeypatch.setattr(tray, "KEYS_AGAIN", 0.05)
    monkeypatch.setattr(tray.Tray, "_add_icon", lambda self, *a: True)  # no icon next to the clock
    monkeypatch.setattr(secondstart, "TRAY_CLASS", f"PhonyScreenTrayTest{os.getpid()}")
    made = []

    def make():
        t = tray.Tray(events.append, lambda: (True, False))
        t.events = events
        made.append(t)
        assert t.start()
        return t

    events: list = []
    yield make
    for t in made:
        t.stop()


def test_the_new_copy_gets_the_shortcuts_once_the_earlier_one_is_gone(start, caplog):
    earlier = EarlierCopy()
    try:
        t = start()
        time.sleep(0.3)  # several tries
        assert (t.hotkey_ok, t.cards_key_ok) == (None, None)  # not known yet: Settings doesn't blame another program
        assert "another program" not in caplog.text
    finally:
        earlier.close()
    wait_until(lambda: t.hotkey_ok and t.cards_key_ok, what="both shortcuts")
    assert not is_free("I") and not is_free("K")
    u = tray._dlls()[0]
    for kid in (tray.HOTKEY_ID, tray.CARDS_KEY_ID):
        u.PostMessageW(t.hwnd, tray.WM_HOTKEY, kid, 0)
    wait_until(lambda: len(t.events) == 2, what="the shortcuts' events")
    assert t.events == ["toggle", "cards"]
    for key in ("I", "K"):  # in the log as it arrives, whatever the window does with it (0.9.2)
        assert caplog.text.count(f"shortcut Win + Shift + {key} pressed") == 1


def test_another_program_keeps_one(start, monkeypatch, caplog):
    monkeypatch.setattr(tray, "KEYS_CLOSING", 0.4)
    monkeypatch.setattr(tray, "KEYS_LATER", 0.1)
    other = EarlierCopy("K")
    try:
        t = start()
        assert t.hotkey_ok is True  # the free one at once
        wait_until(lambda: t.cards_key_ok is False, what="the other program's shortcut")
        time.sleep(0.4)
        assert caplog.text.count("another program has it") == 1  # said once, however often it tries
    finally:
        other.close()
    wait_until(lambda: t.cards_key_ok, what="the shortcut the other program let go")


def test_an_ordinary_start_asks_once(start, monkeypatch, caplog):
    tries = []
    take = tray.Tray._take_keys
    monkeypatch.setattr(tray.Tray, "_take_keys", lambda self, u: (tries.append(1), take(self, u)))
    t = start()
    time.sleep(0.3)
    assert (t.hotkey_ok, t.cards_key_ok, len(tries)) == (True, True, 1)
    assert "taken" not in caplog.text


def test_a_copy_that_closes_leaves_them(start):
    earlier = EarlierCopy()
    try:
        t = start()  # still waiting for them when it's closed itself
        t.stop()
        assert not t._thread.is_alive()
    finally:
        earlier.close()
    time.sleep(0.2)
    assert is_free("I") and is_free("K")
    t = start()
    assert t.hotkey_ok and t.cards_key_ok
    t.stop()
    assert is_free("I") and is_free("K")
