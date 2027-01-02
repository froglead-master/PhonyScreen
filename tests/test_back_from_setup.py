"""Setup's x goes back to PhonyScreen when setup was opened from it (0.9.2, owner 2026-12-25): "Open setup" on "Couldn't connect" closes
PhonyScreen, and closing setup left nothing. Afterwards the iPhone is never asked for Trust. The iPhone and Apple's service are made up."""

import os
import subprocess
import sys
import threading
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import connectproblem as cp, launcher, pairing, secondstart, setupwin, style, viewer  # noqa: E402
from tests import fakeiphone, test_setup_errors  # noqa: E402
from tests.fakeiphone import UDID  # noqa: E402
from tests.test_setup_errors import problem, trusted  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402

phone = test_setup_errors.phone  # the fixture

# -- which way of closing goes back -----------------------------------------------------------------------------------------
def press_x(win):
    wait_until(lambda: "close" in win.hits, what="setup's x")
    for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        pygame.event.post(pygame.event.Event(t, pos=win.hits["close"].center, button=1))


def quit_it(win):  # Alt+F4, the taskbar's "Close window", the installer's "close --setup": Windows' close message, all of them
    wait_until(lambda: "close" in win.hits, what="the window")
    post_quit()


def setup_closed(monkeypatch, how, back, cfg):
    """The real setup window, closed by ``how``. What PhonyScreen was opened with, or None."""
    opened, wins = [], []
    real = setupwin.SetupWindow

    def window(*a, **k):
        wins.append(real(*a, **k))
        return wins[-1]

    monkeypatch.setattr(setupwin, "SetupWindow", window)
    monkeypatch.setattr(launcher, "load_config", lambda: dict(cfg))
    monkeypatch.setattr(launcher, "setup_checks", lambda *a, **k: {"apple": lambda: (False, "")})
    monkeypatch.setattr(launcher, "cmd_connect", lambda *a, after_setup=None: opened.append(after_setup) or 0)
    monkeypatch.setattr(secondstart, "show_open_copy", lambda: secondstart.Way(False, "none is open"))
    errors = []

    def body():
        try:
            wait_until(lambda: wins, what="setup")
            how(wins[0])
        except Exception as e:  # pragma: no cover
            errors.append(e)
            post_quit()

    threading.Thread(target=body, daemon=True).start()
    with deadline():
        code = launcher.cmd_setup(back=back) if back else launcher.cmd_setup()
    style.reset()
    assert not errors
    assert code == (0 if opened else 1)
    return opened[0] if opened else None


SAVED = {"udid": UDID}


@pytest.mark.parametrize("how, back, cfg, goes_back", [
    (press_x, True, SAVED, True),
    (quit_it, True, SAVED, False),  # Alt+F4, the installer
    (press_x, False, SAVED, False),  # "PhonyScreen.exe setup" by hand
    (press_x, True, {}, False),  # the very first setup
])
def test_only_the_x_goes_back_and_only_to_an_open_phonyscreen(monkeypatch, how, back, cfg, goes_back):
    assert (setup_closed(monkeypatch, how, back, cfg) is not None) is goes_back


def test_open_setup_says_that_it_comes_from_phonyscreen(monkeypatch):
    called = []
    monkeypatch.setattr(launcher, "cmd_setup", lambda back=False: called.append(back) or 0)
    monkeypatch.setattr(launcher, "is_admin", lambda: True)
    monkeypatch.setattr(launcher, "hide_own_console", lambda: False)
    monkeypatch.setattr(launcher, "start_firewall_rule", lambda: None)
    monkeypatch.setattr(launcher, "load_config", lambda: dict(SAVED))
    from phonyscreen import logsetup

    monkeypatch.setattr(logsetup, "setup", lambda **kw: None)
    launcher.main(viewer.setup_command()[-2:])
    launcher.main(["setup"])
    assert called == [True, False]


def test_started_again_meanwhile_that_window_is_shown(monkeypatch):
    monkeypatch.setattr(secondstart, "show_open_copy", lambda: secondstart.Way(True, "in front"))
    monkeypatch.setattr(launcher, "cmd_connect", lambda *a, **k: pytest.fail("a second window"))
    assert launcher._back_from_setup(setupwin.SetupFlow({})) == 0


def test_a_question_that_fails_still_opens_phonyscreen(monkeypatch):
    def broken():
        raise OSError("x")

    monkeypatch.setattr(secondstart, "show_open_copy", broken)
    monkeypatch.setattr(launcher, "cmd_connect", lambda *a, **k: 7)
    assert launcher._back_from_setup(setupwin.SetupFlow({})) == 7


# -- what's under way ends -------------------------------------------------------------------------------------------------
def test_adding_the_disk_image_ends_at_once(monkeypatch, phone):
    trusted(phone)
    procs, real = [], subprocess.Popen
    monkeypatch.setattr(launcher, "pmd3_cmd", lambda *a: [sys.executable, "-c", "import time; time.sleep(60)"])
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: procs.append(real(*a, **k)) or procs[-1])
    launcher.LEAVING_SETUP.clear()
    flow = setupwin.SetupFlow({})
    flow.checks = launcher.setup_checks({}, status=flow.set_status, stopped=flow.stopped)
    flow.steps = [s for s in flow.steps if s.key == "image"]
    flow.start()
    wait_until(lambda: procs, what="the mount")
    monkeypatch.setattr(launcher, "cmd_connect", lambda *a, **k: 0)
    monkeypatch.setattr(secondstart, "show_open_copy", lambda: secondstart.Way(False, "none is open"))
    flow.stop()
    t = time.monotonic()
    try:
        launcher._back_from_setup(flow)
        assert time.monotonic() - t < 1.5 and procs[0].poll() is not None and not flow._thread.is_alive()
    finally:
        launcher.LEAVING_SETUP.clear()
        procs[0].kill()


# -- the iPhone isn't asked -------------------------------------------------------------------------------------------------
@pytest.fixture
def tunnel(monkeypatch):
    """The two helpers that pair by themselves over the cable: they'd ask the iPhone."""
    started = []
    monkeypatch.setattr(launcher, "run_pmd3", lambda *a, **k: started.append("wifi-connections") or subprocess.CompletedProcess(a, 0, "", ""))
    monkeypatch.setattr(launcher, "start_usb_tunnel", lambda *a, **k: started.append("tunnel") or (None, "::1", "5"))
    return started


def after_setup(not_saved=None):
    t = launcher.Tunnels(dict(SAVED), True, None)
    t.after_setup, t.not_saved = True, not_saved
    return t


def said(t):
    with pytest.raises(cp.Said) as e:
        t._open_usb({"UniqueDeviceID": UDID})
    return cp.explain(e.value)


def test_a_trusted_iphone_connects(phone, tunnel):
    trusted(phone)
    assert after_setup()._open_usb({"UniqueDeviceID": UDID}) == ("::1", 5)
    assert tunnel[-1] == "tunnel" and phone.asked == []


def test_without_trust_it_says_so_and_nothing_asks(phone, tunnel):
    for stored in (None, fakeiphone.old_pairing()):  # never paired; a pairing the iPhone doesn't know any more
        phone.stored = stored
        t = after_setup()
        for _ in range(3):  # it goes on trying by itself, and Try again is one more
            p = said(t)
        assert p is cp.NOT_TRUSTED and p.setup
    assert phone.asked == [] and tunnel == []


def test_a_pairing_only_we_have_counts_as_none(phone, tunnel):
    """The Tunnel service's helper sees only Apple's: it would ask."""
    trusted(phone)
    (phone.own_folder / f"{UDID}.plist").write_bytes(phone.stored)
    phone.stored = None
    assert said(after_setup()) is cp.NOT_TRUSTED and phone.asked == [] and tunnel == []


@pytest.mark.parametrize("number, words", [(183, "(error 183)"), (5, "(error 5)"), (None, "couldn't save the pairing. Setup")])
def test_a_pairing_that_couldnt_be_saved_keeps_its_reason(phone, tunnel, number, words):
    phone.stored, phone.trust_answer = fakeiphone.old_pairing(), ""
    phone.save_answer, phone.saves = number or 0, False
    flow = setupwin.SetupFlow({})
    problem(launcher.setup_checks({}, not_saved=lambda f: setattr(flow, "not_saved", f))["trust"])
    assert len(phone.asked) == 1  # setup's own question
    p = said(after_setup(flow.not_saved))
    assert words in p.text and p.setup and p.hold  # (hold: no tries by themselves)
    assert len(phone.asked) == 1 and tunnel == []


def test_locked_gone_and_apples_service(phone, tunnel, monkeypatch):
    trusted(phone)
    phone.locked = True
    assert said(after_setup()) is cp.LOCKED
    phone.locked, phone.plugged = False, 0
    assert said(after_setup()) is cp.NOT_ON_USB
    phone.plugged, phone.read_answer = 1, 5  # it doesn't say whether it has a pairing
    assert said(after_setup()).setup
    phone.read_answer, phone.resets = None, True
    assert said(after_setup()) is cp.APPLES
    assert phone.asked == [] and tunnel == []


def test_an_ordinary_start_is_as_before(phone, tunnel):
    launcher.Tunnels(dict(SAVED), True, None)._open_usb({"UniqueDeviceID": UDID})
    assert tunnel == ["wifi-connections", "tunnel"] and phone.requests == []


def test_only_the_cable_can_ask():
    """Over Wi-Fi the iPhone is found and the tunnel made with ``create_using_mobdev2``, which never pairs."""
    import inspect

    from pymobiledevice3 import lockdown

    from phonyscreen import discovery

    assert "autopair=False" in inspect.getsource(lockdown._create_mobdev2_lockdown)
    assert "_create_mobdev2_lockdown(" in inspect.getsource(lockdown.create_using_mobdev2)
    source = inspect.getsource(discovery)
    assert "create_using_mobdev2(" in source and "create_using_tcp" not in source and "create_using_usbmux" not in source


def test_what_setup_saw_reaches_the_connection(monkeypatch):
    seen = {}

    class Fake(launcher.Tunnels):
        def start_early(self):
            seen.update(after=self.after_setup, why=self.not_saved)

    monkeypatch.setattr(launcher, "Tunnels", Fake)
    monkeypatch.setattr(launcher, "load_config", lambda: dict(SAVED))
    monkeypatch.setattr(viewer, "main", lambda *a, **k: 0)
    flow = setupwin.SetupFlow({})
    flow.not_saved = pairing.Failed("save", "error 183", 183)
    launcher.cmd_connect(False, None, [], after_setup=flow)
    assert seen == {"after": True, "why": flow.not_saved}
    launcher.cmd_connect(False, None, [])
    assert seen == {"after": False, "why": None}
