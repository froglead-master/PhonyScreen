"""Setup around the iPhone's restart (v0.6, 2026-12-13): a friend of the owner's had to unplug the cable at
"Developer disk image" after Developer Mode restarted the phone. The mount is watched now, the step waits for
the phone to come back and be unlocked, and a first setup opens on "Before you start"."""
import os
import sys
import threading
import time

import pygame
import pytest

from phonyscreen import launcher, pairing, setupwin, style


def _fake_pmd3(monkeypatch, code):
    """`mounter auto-mount` stands in as a small Python program."""
    monkeypatch.setattr(launcher, "pmd3_cmd", lambda *a: [sys.executable, "-c", code])


def test_mount_ok_and_already_mounted(monkeypatch):
    _fake_pmd3(monkeypatch, "print('mounted')")
    assert launcher.mount_watched(lambda: True, poll=0.1) == ("ok", "mounted\n")
    _fake_pmd3(monkeypatch, "import sys; print('DeveloperDiskImage already mounted'); sys.exit(1)")
    assert launcher.mount_watched(lambda: True, poll=0.1)[0] == "ok"
    _fake_pmd3(monkeypatch, "import sys; print('ERROR DeveloperModeIsNotEnabledError'); sys.exit(1)")
    outcome, out = launcher.mount_watched(lambda: True, poll=0.1)
    assert outcome == "failed" and "DeveloperMode" in out


def test_a_restart_under_the_mount_ends_it(monkeypatch):
    _fake_pmd3(monkeypatch, "import time; print('mounting', flush=True); time.sleep(60)")
    there = {"n": 0}

    def still_there():
        there["n"] += 1
        return there["n"] < 3  # the phone leaves the cable

    t0 = time.monotonic()
    outcome, out = launcher.mount_watched(still_there, poll=0.1)
    assert outcome == "gone" and time.monotonic() - t0 < 10 and "mounting" in out


def test_a_hung_mount_times_out(monkeypatch):
    _fake_pmd3(monkeypatch, "import time; time.sleep(60)")
    t0 = time.monotonic()
    assert launcher.mount_watched(lambda: True, timeout=0.5, poll=0.1)[0] == "timeout"
    assert time.monotonic() - t0 < 10


@pytest.fixture
def image_check(monkeypatch):
    state = {"usb": [], "info": None, "mount": ("ok", "")}
    monkeypatch.setattr(launcher, "usb_devices", lambda: state["usb"])

    def ready(udid):
        if state["info"] is not None:
            raise state["info"]

    monkeypatch.setattr(pairing, "cable", lambda: {"U": 1} if state["usb"] else {})
    monkeypatch.setattr(pairing, "ready", ready)
    monkeypatch.setattr(launcher, "mount_watched", lambda still: state["mount"])
    said = []
    check = launcher.setup_checks({}, status=said.append)["image"]
    return state, check, said


def test_the_image_step_waits_for_the_restart(image_check):
    state, check, said = image_check
    ok, detail = check()  # restarting: off the cable
    assert not ok and "Restarting?" in detail and not said
    state["usb"] = [{"ConnectionType": "USB"}]
    state["info"] = pairing.Failed("locked", "PasswordProtected")  # back, not unlocked since the restart
    ok, detail = check()
    assert not ok and "unlock" in detail.lower() and not said
    state["info"] = None
    state["mount"] = ("gone", "")  # restarted while mounting (Developer Mode ticked off before the restart)
    ok, detail = check()
    assert not ok and "restarting" in detail and said
    state["mount"] = ("failed", "DeveloperModeIsNotEnabledError: Developer Mode is not enabled")
    assert check() == (False, "Developer Mode isn't on yet: unlock the iPhone and tap Turn On.")
    state["mount"] = ("timeout", "")
    assert "again" in check()[1]
    state["mount"] = ("ok", "")
    assert check() == (True, "Mounted")


def test_trust_comes_before_developer_mode():
    """The Developer Mode switch only shows after a trusted PC asks for it (amfi reveal): Trust can't move
    below it. iOS keeps the trust across the restart; the image step waits for the first unlock."""
    keys = [s.key for s in setupwin.default_steps()]
    assert keys.index("phone") < keys.index("trust") < keys.index("devmode") < keys.index("image")
    steps = {s.key: s for s in setupwin.default_steps()}
    assert "accept" in " ".join(steps["apple"].body)  # Apple Devices: open it once and accept its terms
    assert "cable in" in " ".join(steps["devmode"].body)
    assert "stay on" in steps["devmode"].note


def test_before_you_start_holds_the_checks(monkeypatch):
    pygame.init()
    style.reset()
    ran = threading.Event()
    flow = setupwin.SetupFlow({k: (lambda: (ran.set(), (True, ""))[1]) for k in ("apple",)}, poll=0.05)
    win = setupwin.SetupWindow(flow, intro=True)
    s = pygame.Surface((setupwin.W, setupwin.H))
    win.draw(s, 0)
    assert "begin" in win.hits and "again" not in win.hits and "guide" in win.hits
    assert not ran.is_set() and flow._thread is None  # nothing checked yet
    flow2 = setupwin.SetupFlow({})
    win2 = setupwin.SetupWindow(flow2)
    flow2.steps[1].state = "now"
    win2.draw(s, 0)
    assert "again" in win2.hits  # a step: "Step 2 of 8" over its heading
    assert setupwin.INTRO and "stay on" in setupwin.INTRO_NOTE


def test_a_first_setup_opens_on_before_you_start(monkeypatch, tmp_path):
    seen = {}

    class Win:
        def __init__(self, flow, intro=False):
            seen["intro"] = intro
            seen["checks"] = set(flow.checks)

        def run(self):
            return False

    monkeypatch.setattr(setupwin, "SetupWindow", Win)
    monkeypatch.setattr(launcher, "load_config", lambda: {})
    assert launcher.cmd_setup() == 1
    assert seen["intro"] is True and "image" in seen["checks"]
    monkeypatch.setattr(launcher, "load_config", lambda: {"udid": "00008150-0001"})
    launcher.cmd_setup()
    assert seen["intro"] is False  # set up before (e.g. "Open setup" from Couldn't connect): straight to the steps


if os.name != "nt":  # pragma: no cover
    pytestmark = pytest.mark.skip("Windows only")
