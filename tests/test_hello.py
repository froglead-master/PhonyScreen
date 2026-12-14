"""Windows Hello before the iPhone's screen shows (v0.7 R13, hello.py)."""

import os
import sys
import threading
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import chrome, hello, launcher, panel, setupwin, viewer, winwindow  # noqa: E402
from tests.test_lab_smoke import H, PAD_W, W  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402
from tests.windowloop import wait_until  # noqa: E402


def test_parameterized_interface_ids_follow_the_winrt_rule():
    # IAsyncOperation<Boolean>: a published IID, so the signature rule (UUID v5 in WinRT's namespace) is right
    sig = "pinterface({9fc2b0bb-e446-44e2-aa61-9cab8f636af2};b1)"
    assert str(hello.pinterface_iid(sig)) == "cdb5efb3-5788-509d-9be1-71ccb8a3362a"
    g = hello.GUID.of("39e050c3-4e74-441a-8dc0-b81104df949c")
    assert (g.Data1, g.Data2, g.Data3, bytes(g.Data4)) == (0x39E050C3, 0x4E74, 0x441A, bytes.fromhex("8dc0b81104df949c"))
    assert hello.IID_RESULT_OP != hello.IID_AVAILABILITY_OP


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_answers_whether_it_can_ask():
    """No dialog: only whether Windows Hello is set up here (a CI runner may have none)."""
    assert hello.availability() in hello.AVAILABILITY


def test_opening_asks_and_a_yes_lasts_a_few_minutes():
    g = hello.Gate(True, 0.0)
    assert g.covered and g.should_auto()
    g.begin()
    assert g.asking and not g.can_ask() and not g.should_auto()  # never two dialogs
    assert g.result("verified", 10.0) == "" and not g.covered
    g.returning(10.0 + hello.GRACE - 1)  # back from the tray soon after: no prompt
    assert not g.covered
    g.returning(10.0 + hello.GRACE + 1)  # later: covered, and it asks by itself
    assert g.covered and g.should_auto()


def test_windows_locking_always_asks_again():
    g = hello.Gate(True, 0.0)
    g.begin()
    g.result("verified", 5.0)
    g.away()  # Windows locked, slept or switched user
    g.returning(6.0)
    assert g.covered


def test_a_no_keeps_it_covered_until_a_click():
    g = hello.Gate(True, 0.0)
    g.begin()
    assert g.result("canceled", 1.0) == ""
    assert g.covered and not g.should_auto() and g.can_ask()  # a click asks, not the loop
    g.begin()
    g.result("retries_exhausted", 2.0)
    assert g.covered and "try again" in g.note
    g.begin()
    assert g.note == ""


def test_never_hidden_for_good():
    """Hello removed from the PC, turned off by a policy, or Windows couldn't be asked: the phone shows,
    and the window says why."""
    for res in ("not_set_up", "no_device", "disabled_by_policy", "error"):
        g = hello.Gate(True, 0.0)
        g.begin()
        said = g.result(res, 1.0)
        assert not g.covered and said and "shows without it" in said, res


def test_the_switch():
    g = hello.Gate(False, 0.0)
    assert not g.covered and not g.can_ask()
    g.returning(1.0)
    assert not g.covered  # off: never covered
    g.set_enabled(True, 2.0)  # turned on with the window on screen: counts as a yes
    assert not g.covered
    g.returning(3.0)
    assert not g.covered
    g.returning(3.0 + hello.GRACE + 1)
    assert g.covered
    g.set_enabled(False, 4.0)
    assert not g.covered


def test_asker_reports_from_its_thread():
    got = []
    done = threading.Event()
    a = hello.Asker(lambda r: (got.append(r), done.set()), verify_fn=lambda hwnd, msg, cancel: "verified")
    a.ask(None)
    assert done.wait(2.0) and got == ["verified"]

    def broken(hwnd, msg, cancel):
        raise hello.HelloError("no WinRT")

    got.clear()
    done.clear()
    hello.Asker(lambda r: (got.append(r), done.set()), verify_fn=broken).ask(None)
    assert done.wait(2.0) and got == ["error"]


def test_privacy_page_has_the_switch():
    rows = panel.page_rows("Privacy", {})
    keys = [r.key for r in rows]
    assert keys[-1] == "hello"  # last: when you come back (v0.7.3, by moment)
    assert viewer.DEFAULT_SETTINGS["hello"] is False  # offered, never forced
    assert panel.hello_hint("not_set_up", False).startswith("Set it up")
    assert panel.hello_hint("not_set_up", True) == panel.HELLO_HINT  # on already: what it does
    assert panel.hello_hint("available", False) == panel.HELLO_HINT


def test_setup_step_is_optional_and_last(monkeypatch):
    steps = setupwin.default_steps()
    assert steps[-1].key == "hello" and steps[-1].optional and steps[-1].action == ("hello", "Use Windows Hello")
    cfg = {"settings": {}}
    import phonyscreen.config as config

    monkeypatch.setattr(config, "load_config", lambda: cfg)
    check = launcher.setup_checks({})["hello"]
    assert check() == (False, hello.SETUP_WAITING)
    opened = []
    monkeypatch.setattr(hello, "_open", opened.append)
    monkeypatch.setattr(hello, "availability", lambda: "not_set_up")
    saved = []
    assert not hello.setup_turn_on(None, lambda: saved.append(1))
    assert opened == [hello.SETUP_SETTINGS_URL] and not saved and "sign-in options" in check()[1]
    monkeypatch.setattr(hello, "availability", lambda: "available")
    monkeypatch.setattr(hello, "verify", lambda hwnd, *a: "verified")
    assert hello.setup_turn_on(None, lambda: saved.append(1)) and saved == [1]
    cfg["settings"]["hello"] = True
    assert check() == (True, "On")
    hello.setup_note["text"] = ""


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_window_covers_the_phone_until_windows_hello_says_yes(monkeypatch, tmp_path):
    """The real window loop: covered at start and Windows asked by itself; after a No nothing reaches the
    phone and a click asks again; after a yes the picture and the touches come back. Back from the tray
    within the grace period: no prompt; after Windows slept: covered and asked again."""
    monkeypatch.setenv("PHONYSCREEN_NO_HELLO_CHECK", "1")
    monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: True)
    answers = ["canceled", "verified", "verified"]
    asked = []

    def fake_verify(hwnd, message, cancel):
        asked.append(message)
        time.sleep(0.05)
        return answers.pop(0)

    monkeypatch.setattr(hello, "verify", fake_verify)
    got = {}

    def script(mirror):
        pygame.event.post(pygame.event.Event(getattr(pygame, "WINDOWFOCUSGAINED")))
        red = bytes([230, 20, 20]) * (PAD_W * H)
        with mirror.slot_lock:
            mirror.slot = (red, PAD_W, H, W, H, time.perf_counter(), 2)
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        wait_until(lambda: len(asked) == 1, what="Windows Hello asked at start")
        time.sleep(0.3)  # the No arrives
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        spot = (lay.screen.left + 20, lay.screen.bottom - 40)  # the picture's red, unless covered
        got["covered_pixel"] = tuple(pygame.display.get_surface().get_at(spot))[:3]
        n = len(mirror.posted)
        c = lay.screen.center
        for t in (pygame.KEYDOWN, pygame.KEYUP):
            pygame.event.post(pygame.event.Event(t, key=pygame.K_a, mod=0, unicode="a", scancode=4))
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=c, button=1))
        wait_until(lambda: len(asked) == 2, what="a click asks again")
        got["while_covered"] = mirror.posted[n:]
        time.sleep(0.3)  # the yes arrives
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        time.sleep(0.2)
        got["shown_pixel"] = tuple(pygame.display.get_surface().get_at(spot))[:3]
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=c, button=1))
        time.sleep(0.3)
        got["after"] = [e for _t, e in mirror.posted[n:] if e[0] == "touch"]
        for action in ("hide", "show"):  # within the grace period
            pygame.event.post(pygame.event.Event(viewer.TRAY_EVENT, action=action))
            time.sleep(0.3)
        got["asked_after_tray"] = len(asked)
        pygame.event.post(pygame.event.Event(viewer.SESSION_EVENT, change="suspend"))
        for action in ("hide", "show"):
            pygame.event.post(pygame.event.Event(viewer.TRAY_EVENT, action=action))
            time.sleep(0.3)
        pygame.event.post(pygame.event.Event(getattr(pygame, "WINDOWFOCUSGAINED")))
        wait_until(lambda: len(asked) == 3, what="asked again after sleep")

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"hello": True}})
    assert got["covered_pixel"][0] < 100  # no red picture under the cover
    assert got["while_covered"] == []  # neither the key nor the click reached the phone
    assert got["shown_pixel"][0] > 150
    assert [e[2] for e in got["after"]] == ["down", "up"]
    assert got["asked_after_tray"] == 2
    assert asked == [hello.MESSAGE] * 3
