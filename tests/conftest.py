"""Test-wide settings."""

import os

# No real tray icon or global hotkey from window tests (tests that need one use a fake: test_tray.py)
os.environ.setdefault("PHONYSCREEN_NO_TRAY", "1")
# Nor the Bluetooth link to a real iPhone's notifications (test_notify.py uses fakes)
os.environ.setdefault("PHONYSCREEN_NO_ANCS", "1")
os.environ.setdefault("PHONYSCREEN_NO_CALL_TOASTS", "1")  # calls never in this PC's real notifications (calltoasts.py)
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

# Apple's service on this PC, and with it an iPhone on the cable: a port nobody listens on instead (0.9.1). Setup's questions have a
# made-up service of their own (tests/fakeiphone.py).
os.environ["USBMUXD_SOCKET_ADDRESS"] = "127.0.0.1:9"

import pytest  # noqa: E402


def pytest_sessionstart(session):
    """No test runs beside a PhonyScreen in use (the owner's rule), however it was started: tests/running.py."""
    from tests import running

    signs = running.running()
    if signs:
        pytest.exit("No tests run beside a PhonyScreen in use. Quit it from its tray icon first. Found:\n  - "
                    + "\n  - ".join(signs), returncode=3)


@pytest.fixture(autouse=True)
def _dark_theme(monkeypatch):
    """The dark palette whatever this PC's Windows mode is (GitHub's runners are in light mode); tests of
    the theme set their own."""
    from phonyscreen import style

    monkeypatch.setattr(style, "windows_is_light", lambda: False)
    style.set_theme("dark")
    yield
    style.set_theme("dark")
    # loaded fonts die with pygame.quit(), which many tests call without style.reset() (the app always resets):
    # a later test drawing with them failed, in some orders only (roadmap 10f)
    style.reset()


class FakeClipboard:
    """Windows' clipboard for tests: empty at the start, holding only what the test itself puts there.
    Window tests used to read this PC's real clipboard (whatever its owner had copied reached the fake
    phone and test output); a test of the real one is marked `real_clipboard` (CI only)."""

    def __init__(self):
        self.seq, self.text, self.private, self.image = 0, None, False, None

    def _put(self, text=None, private=False, image=None):
        self.seq += 1
        self.text, self.private, self.image = text, private, image
        return True

    def install(self, monkeypatch):
        from phonyscreen import winclip

        monkeypatch.setattr(winclip, "sequence_number", lambda: self.seq)
        monkeypatch.setattr(winclip, "read_text", lambda: (self.text, self.private))
        monkeypatch.setattr(winclip, "get_text", lambda: self.text)
        monkeypatch.setattr(winclip, "is_private", lambda: self.private)
        monkeypatch.setattr(winclip, "has_image", lambda: self.image is not None)
        monkeypatch.setattr(winclip, "get_image_png", lambda: self.image)
        monkeypatch.setattr(winclip, "set_text", lambda text, hwnd=None, private=False: self._put(text, private))
        monkeypatch.setattr(winclip, "set_formats", lambda formats, hwnd=None: self._put())
        monkeypatch.setattr(winclip, "set_image", lambda data, hwnd=None: self._put(image=data))


@pytest.fixture(autouse=True)
def fake_clipboard(request, monkeypatch):
    """Every test gets an empty fake clipboard (`FakeClipboard`) unless marked `real_clipboard`."""
    if request.node.get_closest_marker("real_clipboard"):
        yield None
        return
    clip = FakeClipboard()
    clip.install(monkeypatch)
    yield clip
