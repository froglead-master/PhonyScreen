"""Setup says which error it was (0.9.1, roadmap 10j, known issue #383): every one brought about with a made-up iPhone and a made-up
Apple service (tests/fakeiphone.py), through pymobiledevice3's real pairing. The owner's own iPhone and Lockdown folder stay out of it."""

import asyncio
import logging
import os
import plistlib
import threading
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pytest  # noqa: E402

from phonyscreen import connectproblem as cp, launcher, pairing, setupproblem as sp, setupwin  # noqa: E402
from tests import fakeiphone  # noqa: E402
from tests.fakeiphone import UDID  # noqa: E402


@pytest.fixture
def phone(monkeypatch, tmp_path):
    monkeypatch.setattr(pairing, "STORED_WAIT", 0.01)
    monkeypatch.setattr(pairing, "CABLE_EVERY", 0.1)
    monkeypatch.setattr(pairing, "PROBE_SECONDS", 0.6)
    monkeypatch.setattr(pairing, "STORED_SECONDS", 0.6)
    monkeypatch.setattr(launcher, "keep_phone", lambda cfg: None)
    monkeypatch.setattr(launcher, "usb_devices", lambda: [{"UniqueDeviceID": UDID}])
    p = fakeiphone.install(monkeypatch, tmp_path)
    yield p
    p.close()


def problem(check):
    with pytest.raises(sp.StepProblem) as e:
        check()
    return e.value.problem


def trusted(phone):
    """A pairing both sides know."""
    pairing_ok = fakeiphone.old_pairing(b"good certificate")
    phone.stored, phone.trusts = pairing_ok, b"good certificate"


# -- Trust ------------------------------------------------------------------------------------------------------------
def test_a_trusted_iphone_is_only_asked_not_changed(phone):
    trusted(phone)
    before = phone.stored
    assert launcher.setup_checks({})["trust"]() == (True, "Trusted")
    assert phone.stored == before and phone.asked == [] and not list(phone.own_folder.iterdir())


def test_a_new_pairing_is_saved(phone):
    phone.trust_answer = ""
    said = []
    assert launcher.setup_checks({}, status=said.append)["trust"]() == (True, "Trusted")
    assert said == ["Waiting for Trust on the iPhone."] and len(phone.asked) == 1
    assert plistlib.loads(phone.stored)["HostCertificate"] == phone.trusts


def test_a_slow_tap_is_waiting_never_an_error(phone, monkeypatch):
    """The owner, 2026-12-25: whoever is slow to tap Trust or type the passcode must keep seeing "Waiting for Trust". Here the
    iPhone's own answers may take 0.5 s, and the tap takes six times that."""
    monkeypatch.setattr(pairing, "ANSWER_SECONDS", 0.5)
    said, got = [], []
    th = threading.Thread(target=lambda: got.append(launcher.setup_checks({}, status=said.append)["trust"]()), daemon=True)
    th.start()
    time.sleep(3.0)
    assert not got and th.is_alive() and said == ["Waiting for Trust on the iPhone."]
    assert len(phone.asked) >= 2 and len(set(phone.asked)) == 1  # the same question all the time, not a new one
    phone.trust_answer = ""
    th.join(5)
    assert got == [(True, "Trusted")]


def test_an_iphone_that_goes_quiet_after_the_question_is_still_waiting_for_the_user(phone, monkeypatch):
    monkeypatch.setattr(pairing, "ANSWER_SECONDS", 0.5)
    phone.silent = {"Pair"}  # (says nothing at all while the passcode is typed)
    got, stop = [], threading.Event()
    check = launcher.setup_checks({}, stopped=stop.is_set)["trust"]
    th = threading.Thread(target=lambda: got.append(check()), daemon=True)
    th.start()
    time.sleep(2.0)
    assert not got and th.is_alive()
    stop.set()  # and the window's end ends the wait
    th.join(3)
    assert got == [(False, "")]


def test_an_iphone_that_never_answers_is_said_so(phone, monkeypatch):
    monkeypatch.setattr(pairing, "ANSWER_SECONDS", 0.4)
    for quiet in ({"QueryType"}, {"DevicePublicKey"}):  # before it was asked for Trust
        phone.silent = quiet
        p = problem(launcher.setup_checks({})["trust"])
        assert p.title == "Your iPhone isn't answering" and not p.hold and p.code.startswith("No answer within") and phone.asked == []


@pytest.mark.parametrize("number", [183, 5, 1])
def test_a_pairing_that_cant_be_saved_has_its_number_and_asks_only_once(phone, number):
    phone.stored, phone.trust_answer, phone.save_answer = fakeiphone.old_pairing(), "", number
    pressed = []
    check = launcher.setup_checks({}, asked=lambda: bool(pressed and pressed.pop()))["trust"]
    p = problem(check)
    assert p.title == "The pairing couldn't be saved" and p.code == f"Apple's service: error {number}" and p.detail == f"Couldn't be saved ({number})"
    assert (p.buttons[-1] == ("guide", "Show me how")) == (number == 183) and "couldn't save it" not in p.what
    assert p.status == "Checks again when you plug the iPhone in."
    for _ in range(5):  # setup goes on checking by itself: the iPhone isn't asked again
        assert problem(check) == p
    assert len(phone.asked) == 1
    pressed.append(True)  # Check again
    assert problem(check) == p and len(phone.asked) == 2
    phone.plug(0)
    assert check() == (False, "Plug the iPhone in and unlock it.")
    phone.plug(2)  # plugged in again
    assert problem(check) == p and len(phone.asked) == 3
    phone.save_answer = 0
    phone.plug(3)
    assert check() == (True, "Trusted")


def test_after_the_older_file_is_moved_the_iphone_isnt_asked_again(phone):
    """The guide's steps for 183: with the old file gone, the copy the iPhone already trusts goes to Apple's service."""
    phone.stored, phone.trust_answer, phone.save_answer = fakeiphone.old_pairing(), "", 183
    problem(launcher.setup_checks({})["trust"])
    phone.stored, phone.save_answer = None, 0
    assert launcher.setup_checks({})["trust"]() == (True, "Trusted")
    assert len(phone.asked) == 1 and plistlib.loads(phone.stored)["HostCertificate"] == phone.trusts


def test_a_service_that_says_saved_but_keeps_the_old_one_is_noticed(phone):
    phone.stored, phone.trust_answer, phone.saves = fakeiphone.old_pairing(), "", False
    p = problem(launcher.setup_checks({})["trust"])
    assert p.title == "The pairing couldn't be saved" and p.hold and "still there" in p.code


def test_dont_trust_locked_and_anything_else(phone):
    phone.trust_answer = "UserDeniedPairing"
    p = problem(launcher.setup_checks({})["trust"])
    assert p.title == p.detail == "Don't Trust was tapped" and p.hold and p.code == "iPhone: UserDeniedPairing"
    phone.trust_answer = "PasswordProtected"
    p = problem(launcher.setup_checks({})["trust"])
    assert p.title == "Your iPhone is locked" and not p.hold
    phone.trust_answer = "SomethingNew"
    p = problem(launcher.setup_checks({})["trust"])
    assert p.title == "Couldn't pair with your iPhone" and p.code == "SomethingNew" and p.hold


def test_a_connection_that_breaks_while_waiting_is_tried_again(phone, monkeypatch):
    """GitHub's run, 2026-12-25: three tries without a pause were used up within 0.3 s, and it said "Couldn't pair"."""
    monkeypatch.setattr(pairing, "BREAK_WAIT", 0.05)
    phone.trust_answer, phone.cuts = "", 2 * 4  # (pymobiledevice3 asks each one twice: four connections broken in a row)
    said = []
    assert launcher.setup_checks({}, status=said.append)["trust"]() == (True, "Trusted")
    assert set(said) == {"Waiting for Trust on the iPhone."} and phone.cuts == 0


def test_a_short_break_is_waited_out(phone, monkeypatch):
    """However fast the tries: with the pause between them they last longer than a break of a few seconds."""
    assert (pairing.BREAKS - 1) * pairing.BREAK_WAIT >= 8.0
    monkeypatch.setattr(pairing, "BREAK_WAIT", 0.3)
    phone.hang_up, phone.trust_answer = {"Pair"}, ""
    threading.Timer(0.8, phone.hang_up.clear).start()
    assert launcher.setup_checks({})["trust"]() == (True, "Trusted")


def test_breaks_far_apart_never_add_up(phone, monkeypatch):
    """A long wait: the connection holds for a while each time, breaks, and the user still hasn't tapped."""
    monkeypatch.setattr(pairing, "BREAK_WAIT", 0.02)
    monkeypatch.setattr(pairing, "BREAK_LASTED", 0.2)
    phone.trust_answer, phone.cuts, phone.cut_after = "", 2 * 7, 0.15  # seven, more than BREAKS
    assert pairing.BREAKS < 7 and launcher.setup_checks({})["trust"]() == (True, "Trusted")


def test_a_connection_that_always_breaks_is_an_error_after_a_while(phone, monkeypatch):
    monkeypatch.setattr(pairing, "BREAK_WAIT", 0.1)
    phone.hang_up = {"Pair"}
    t0 = time.monotonic()
    p = problem(launcher.setup_checks({})["trust"])
    assert p.title == "Couldn't pair with your iPhone" and p.code == "ConnectionTerminatedError" and p.hold
    assert time.monotonic() - t0 >= (pairing.BREAKS - 1) * 0.1


def test_the_window_closed_during_the_pause(phone, monkeypatch):
    monkeypatch.setattr(pairing, "BREAK_WAIT", 30.0)
    phone.hang_up, stop, got = {"Pair"}, threading.Event(), []
    th = threading.Thread(target=lambda: got.append(launcher.setup_checks({}, stopped=stop.is_set)["trust"]()), daemon=True)
    th.start()
    time.sleep(1.0)
    assert not got
    stop.set()
    th.join(3)
    assert got == [(False, "")]


def test_the_cable_pulled_while_waiting_is_no_error(phone):
    got = []
    th = threading.Thread(target=lambda: got.append(launcher.setup_checks({})["trust"]()), daemon=True)
    th.start()
    while not phone.asked:
        time.sleep(0.02)
    phone.pull()
    th.join(8)
    assert got == [(False, "Plug the iPhone in and unlock it.")]


def test_a_service_that_gives_no_pairing_or_nonsense_gets_nothing_written(phone, quick):
    phone.trust_answer = ""
    assert launcher.setup_checks({})["trust"]()[0]
    phone.written, phone.read_answer = [], "quiet"
    assert problem(launcher.setup_checks({})["trust"]).title == APPLES  # it lists the iPhone, but keeps quiet about its pairing
    phone.read_answer, phone.stored = None, b"not a plist"
    p = problem(launcher.setup_checks({})["trust"])
    assert p.title == "Couldn't pair with your iPhone" and p.code == "InvalidFileException"
    assert phone.written == [] and len(phone.asked) == 1


def test_what_the_service_says_about_a_pairing(phone, quick):
    says = lambda: asyncio.run(pairing._stored(UDID))[0]  # noqa: E731
    assert says() == "none"
    phone.stored = fakeiphone.old_pairing()
    assert says() == "has"
    for n in (0, 1, 5, 22):
        phone.read_answer = n
        assert says() == f"error {n}"
    phone.read_answer = "quiet"
    assert says() == "TimeoutError"
    phone.read_answer, phone.resets = None, True
    assert says() == "ConnectionResetError"


# -- the other steps -----------------------------------------------------------------------------------------------------
def test_apple_devices_missing_or_not_answering(phone, monkeypatch):
    check = launcher.setup_checks({})["apple"]
    assert check() == (True, "Installed")
    monkeypatch.setattr(pairing.cable, "__defaults__", (0.4,))
    phone.dead = True
    p = problem(check)
    assert p.title == "Apple's service isn't answering" and p.buttons == (sp.AGAIN,)  # (it's installed: no Microsoft Store)
    phone.close()
    monkeypatch.setattr(pairing.cable, "__defaults__", (10.0,))  # (Windows takes 2 s to say that nobody is there)
    assert check() == (False, "Apple Devices isn't installed or running yet.")


def test_the_iphone_step(phone, monkeypatch):
    monkeypatch.setattr(pairing, "ANSWER_SECONDS", 0.4)
    check = launcher.setup_checks({})["phone"]
    assert check() == (True, "Test iPhone · iOS 27.3")
    phone.silent = {"QueryType"}
    assert problem(check).title == "Your iPhone isn't answering"
    phone.silent, phone.values = set(), {**phone.values, "ProductVersion": None}
    phone.values.pop("ProductVersion")
    assert problem(check).code == "no iOS version"  # (said "This iPhone has iOS 0" or an exception's text before)
    phone.values["ProductVersion"] = "26.1"
    with pytest.raises(setupwin.SetupError, match="iOS 26.1"):
        check()
    phone.plug(0)
    assert launcher.setup_checks({})["phone"]() == (False, "No iPhone on the USB cable yet.")


def test_developer_mode(phone, monkeypatch):
    trusted(phone)
    revealed = []

    class Amfi:
        def __init__(self, phone):
            pass

        async def reveal_developer_mode_option_in_ui(self):
            revealed.append(1)
            if len(revealed) < 3:
                raise RuntimeError(f"the device {UDID} said no")

    from pymobiledevice3.services import amfi

    monkeypatch.setattr(amfi, "AmfiService", Amfi)
    check = launcher.setup_checks({})["devmode"]
    for n in (1, 2):  # not shown yet: asked again each time (one failure was forgotten for good before)
        p = problem(check)
        assert p.title == "Developer Mode isn't showing yet" and p.code == "RuntimeError" and len(revealed) == n
    waiting = (False, "Waiting for Developer Mode (the iPhone restarts once).")
    assert check() == waiting and check() == waiting and len(revealed) == 3
    phone.plug(0)
    assert check() == waiting  # it restarts
    phone.plug(2)
    phone.locked = True
    assert "Unlock the iPhone" in check()[1]
    phone.locked, phone.developer_mode = False, True
    assert check() == (True, "On")


def test_the_disk_image(phone, monkeypatch):
    trusted(phone)
    out = {"v": ("failed", "")}
    monkeypatch.setattr(launcher, "mount_watched", lambda still: out["v"])
    check = launcher.setup_checks({})["image"]
    for text, title, code in (
            ("requests.exceptions.ConnectionError: HTTPSConnectionPool(host='raw.githubusercontent.com', port=443): Max retries exceeded",
             "Apple's file couldn't be downloaded", "ConnectionError"),
            ("requests.exceptions.ConnectionError: HTTPConnectionPool(host='gs.apple.com', port=80): Max retries exceeded",
             "Apple couldn't be reached", "ConnectionError"),
            ("... ERROR The device failed to mount the Personalized image: {'Error': 'InternalError'}",
             "The iPhone didn't take the image", "MountImage: InternalError"),
            (f"... ERROR something about {UDID} at 192.168.1.20", "The image couldn't be added", "Unknown error")):
        out["v"] = ("failed", text)
        p = problem(check)
        assert (p.title, p.code) == (title, code)
    out["v"] = ("ok", "")
    assert check() == (True, "Mounted")


def test_wifi_access_is_ticked_only_when_its_on(phone, monkeypatch):
    trusted(phone)
    cfg = {}
    check = launcher.setup_checks(cfg)["wifi"]
    phone.errors = {"SetValue": "SetProhibited"}
    p = problem(check)
    assert p.title == "Wi-Fi access couldn't be turned on" and p.code == "SetProhibited" and p.buttons[0] == ("skip", "Go on with the cable")
    assert cfg == {"udid": UDID}  # which iPhone it is, but not that its Wi-Fi access is on
    phone.errors = {}
    monkeypatch.setattr(pairing, "WIFI_SECONDS", 0.4)
    phone.silent = {"SetValue"}  # no answer in time counts as not turned on
    p = problem(check)
    assert "didn't answer" in p.what and p.code.startswith("No answer within") and "wifi_enabled_for" not in cfg
    phone.silent = set()
    assert check() == (True, "On") and phone.wifi is True and cfg == {"udid": UDID, "wifi_enabled_for": UDID}


def test_a_trust_that_is_gone_later_is_asked_for_again_by_words_of_its_own(phone):
    phone.trust_answer = "UserDeniedPairing"
    for key in ("devmode", "image", "wifi"):
        assert problem(launcher.setup_checks({})[key]).title == "Don't Trust was tapped", key


# -- Apple's service fails, not the iPhone (the owner's review of #384) ------------------------------------------------------------
APPLES = "Apple's service isn't answering"
STEPS = ("phone", "trust", "devmode", "image", "wifi")


@pytest.fixture
def quick(monkeypatch):
    """Apple's service has 0.6 s, the iPhone 1.5 s: a silent service shows first as an iPhone that doesn't answer."""
    monkeypatch.setattr(pairing.cable, "__defaults__", (0.6,))
    monkeypatch.setattr(pairing, "ANSWER_SECONDS", 1.5)
    monkeypatch.setattr(pairing, "CABLE_SECONDS", 0.3)


@pytest.mark.parametrize("how", ["resets", "dead"])
def test_a_failing_service_is_never_the_iphones_fault(phone, quick, how):
    """trust() used ``udid`` before it had one (an UnboundLocalError on the page), and the other steps blamed the iPhone."""
    trusted(phone)
    setattr(phone, how, True)
    for key in ("apple", *STEPS):
        p = problem(launcher.setup_checks({})[key])
        assert p.title == APPLES and "iPhone" not in p.what and not p.hold, key
        assert p.code == ("ConnectionResetError" if how == "resets" else "No answer within 1 seconds"), key


@pytest.mark.parametrize("how", ["resets", "dead"])
def test_the_service_fails_only_after_the_iphone_was_found(phone, quick, monkeypatch, how):
    """The list of iPhones still came, then nothing: the same words, although the question was for the iPhone."""
    trusted(phone)
    real = pairing._open

    async def opened(udid):
        setattr(phone, how, True)
        return await real(udid)

    monkeypatch.setattr(pairing, "_open", opened)
    for key in STEPS:
        setattr(phone, how, False)
        assert problem(launcher.setup_checks({})[key]).title == APPLES, key


def test_a_failing_service_while_183_shows(phone, quick):
    phone.stored, phone.trust_answer, phone.save_answer = fakeiphone.old_pairing(), "", 183
    check = launcher.setup_checks({})["trust"]
    held = problem(check)
    phone.resets = True
    assert problem(check).title == APPLES and problem(check).code == "ConnectionResetError"
    phone.resets = False
    assert problem(check) == held and len(phone.asked) == 1  # back: 183 again, and the iPhone wasn't asked for it


def test_a_service_that_goes_quiet_while_the_iphone_asks(phone, quick):
    got = []

    def run():
        with pytest.raises(sp.StepProblem) as e:
            launcher.setup_checks({})["trust"]()
        got.append(e.value.problem.title)

    th = threading.Thread(target=run, daemon=True)
    th.start()
    while not phone.asked:
        time.sleep(0.02)
    phone.silent, phone.dead = {"Pair"}, True
    th.join(10)
    assert got == [APPLES]


def test_a_mount_that_fails_with_the_service(phone, quick, monkeypatch):
    trusted(phone)

    def mount(still):
        phone.resets = True
        return outcome, ""

    monkeypatch.setattr(launcher, "mount_watched", mount)
    for outcome in ("gone", "failed", "timeout"):
        phone.resets = False
        assert problem(launcher.setup_checks({})["image"]).title == APPLES, outcome


@pytest.mark.parametrize("answer", [5, 22, "a file"])
def test_our_copy_is_written_only_when_the_service_has_none(phone, quick, caplog, tmp_path, answer):
    """The iPhone takes our own copy, and Apple's service refuses (or has a file after all): nothing is written, the log says so."""
    phone.trust_answer = ""
    assert launcher.setup_checks({})["trust"]()[0]  # a pairing of our own ...
    phone.stored, phone.written = None, []  # ... that Apple's service doesn't give back
    if answer == "a file":
        (tmp_path / "apples" / f"{UDID}.plist").write_bytes(b"there after all")
    else:
        phone.read_answer = answer
    with caplog.at_level(logging.INFO, logger="phonyscreen.pairing"):
        done = launcher.setup_checks({})["trust"]()
    assert done == (True, "Trusted") and phone.written == [] and len(phone.asked) == 1
    said = [r.getMessage() for r in caplog.records]
    assert any("nothing written" in m for m in said) and not any(UDID in m for m in said)
    if isinstance(answer, int):
        assert any(f"error {answer}" in m for m in said)


def test_trying_another_iphone_up_to_trust_changes_nothing_of_the_first(phone, monkeypatch, tmp_path):
    """The hand pass's optional step (owner, 2026-12-25): setup with an iPhone that has never trusted this PC, Don't Trust, Trust, then
    closed. PhonyScreen's settings and the first iPhone's pairing files stay as they are, byte for byte."""
    from phonyscreen import config

    first = "00000000-THEFIRSTIPHONE01"
    monkeypatch.undo()
    monkeypatch.setattr(pairing, "STORED_WAIT", 0.01)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "PhonyScreen" / "config.json")
    (tmp_path / "two").mkdir()
    phone = fakeiphone.install(monkeypatch, tmp_path / "two")
    config.save_config({"udid": first, "wifi_ip": "192.168.1.20", "wifi_enabled_for": first, "settings": {"hello": True, "theme": "dark"}})
    (phone.own_folder / f"{first}.plist").write_bytes(b"the first iPhone's own copy")
    (tmp_path / "two" / "apples" / f"{first}.plist").write_bytes(b"the first iPhone's pairing")

    def files():
        return {str(f.relative_to(tmp_path)): f.read_bytes() for f in tmp_path.rglob("*") if f.is_file()}

    before = files()
    cfg = config.load_config()
    checks = launcher.setup_checks(cfg)
    assert checks["apple"]()[0] and checks["phone"]() == (True, "Test iPhone · iOS 27.3")
    phone.trust_answer = "UserDeniedPairing"
    assert problem(checks["trust"]).title == "Don't Trust was tapped"
    phone.trust_answer = ""
    phone.plug(2)
    assert checks["trust"]() == (True, "Trusted")
    with pytest.raises(sp.StepProblem):  # (setup goes on to Developer Mode at once: that saves nothing either)
        checks["devmode"]()
    after = files()
    assert {k: v for k, v in after.items() if k in before} == before
    assert [k for k in after if k not in before] == [os.path.join("two", "own", f"{UDID}.plist")]
    assert phone.written == [("SavePairRecord", UDID)]  # and Apple's service was only told about the new one
    assert cfg["udid"] == first
    phone.close()


# -- the window -------------------------------------------------------------------------------------------------------------
def flow_until(flow, cond, secs=5.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def at(flow, key):
    """Between two steps there's none for a moment (seen on a busy PC, 2026-12-25)."""
    cur = flow.current
    return cur is not None and cur.key == key


def flow_for(checks, step):
    keys = [s.key for s in setupwin.default_steps()]
    return setupwin.SetupFlow({**{k: (lambda: (True, "ok")) for k in keys[:keys.index(step)]}, **checks}, poll=0.02)


def test_the_flow_shows_the_problem_keeps_checking_and_logs_it_once(caplog):
    p = sp.pairing(pairing.Failed("save", "error 183", 183))
    state = {"p": p, "n": 0}

    def trust():
        state["n"] += 1
        if state["p"]:
            raise sp.StepProblem(state["p"])
        return True, "Trusted"

    flow = flow_for({"trust": trust, "devmode": lambda: (False, "")}, "trust")
    with caplog.at_level(logging.INFO, logger="phonyscreen.setupwin"):
        flow.start()
        assert flow_until(flow, lambda: state["n"] > 5)
        step = flow.current
        assert step.key == "trust" and step.problem == p and step.state == "now" and flow.status == p.status and not flow.error
        assert setupwin.guide_url(step).endswith("#the-pairing-couldnt-be-saved")
        state["p"] = None
        assert flow_until(flow, lambda: at(flow, "devmode"))
        assert step.state == "done" and step.problem is None
    flow.stop()
    assert sum("error 183" in r.getMessage() for r in caplog.records) == 1


def test_go_on_with_the_cable_gets_no_tick():
    def wifi():
        raise sp.StepProblem(sp.wifi(pairing.Failed("other", "SetProhibited")))

    flow = flow_for({"wifi": wifi, "notify": lambda: (False, "")}, "wifi")
    flow.start()
    assert flow_until(flow, lambda: (cur := flow.current) is not None and cur.problem is not None)
    step = flow.current
    flow.skip()
    assert flow_until(flow, lambda: at(flow, "notify"))
    assert (step.state, step.detail) == ("skipped", "Cable only for now")
    flow.stop()


def test_a_problem_without_that_button_cant_be_skipped():
    def trust():
        raise sp.StepProblem(sp.pairing(pairing.Failed("denied", "x")))

    flow = flow_for({"trust": trust}, "trust")
    flow.start()
    assert flow_until(flow, lambda: (cur := flow.current) is not None and cur.problem is not None)
    flow.skip()
    time.sleep(0.15)
    assert flow.current.key == "trust" and flow.current.state == "now"
    flow.stop()


F = pairing.Failed
EVERY = {
    "183": ("trust", sp.pairing(F("save", "error 183", 183))), "5": ("trust", sp.pairing(F("save", "error 5", 5))),
    "kept": ("trust", sp.pairing(F("kept", "the older pairing is still there"))), "denied": ("trust", sp.pairing(F("denied", "UserDeniedPairing"))),
    "locked": ("trust", sp.pairing(F("locked", "PasswordProtected"))), "silent": ("trust", sp.pairing(F("silent", "No answer within 40 seconds"))),
    "other": ("trust", sp.pairing(F("other", "FatalPairingError"))), "apple": ("apple", sp.apple(F("silent", "No answer within 30 seconds"))),
    "phone": ("phone", sp.phone(F("other", "ConnectionTerminatedError"))), "devmode": ("devmode", sp.developer_mode(F("other", "AmfiError"))),
    "download": ("image", sp.image("the developer disk image couldn't be downloaded (ConnectionError)")),
    "signature": ("image", sp.image("requests.exceptions.ConnectionError: HTTPSConnectionPool")),
    "refused": ("image", sp.image("The device failed to mount: {'Error': 'InternalError'}")), "image": ("image", sp.image("")),
    "wifi": ("wifi", sp.wifi(F("other", "SetProhibited"))), "wifi-silent": ("wifi", sp.wifi(F("silent", "No answer within 30 seconds"))),
}


@pytest.fixture
def pg():
    import pygame

    from phonyscreen import style

    pygame.init()
    pygame.display.set_mode((100, 100))
    style.reset()
    yield pygame
    pygame.quit()
    style.reset()


@pytest.mark.parametrize("ui", [1.0, 1.25, 1.5, 2.0])
def test_every_message_fits_and_its_buttons_work(pg, ui):
    from phonyscreen import style

    for name, (key, p) in EVERY.items():
        flow = setupwin.SetupFlow({})
        for st in flow.steps:
            if st.key == key:
                st.state, st.problem, st.detail = "now", p, p.detail
                break
            st.state = "done"
        flow.status = p.status
        win = setupwin.SetupWindow(flow)
        win.ui = ui
        ends = []
        draw_problem = win._problem
        win._problem = lambda *a: ends.append(draw_problem(*a)) or ends[-1]
        s = pg.Surface((round(setupwin.W * ui), round(setupwin.H * ui)))
        win.draw(s, 0)
        assert ends[0] <= s.get_height() - win.p(setupwin.FOOTER_H), (name, ui)
        assert [k for k in win.order if k != "guide" or p.buttons[-1][0] == "guide"] == [k for k, _l in p.buttons], name
        assert win.order.count("guide") == 1 and win.primary == p.buttons[-1][0], name
        r = win.hits[win.primary]
        assert tuple(s.get_at((r.x + round(6 * ui), r.centery)))[:3] == style.BLUE, name
        fs = max(12, round(13 * ui))  # the line above the buttons is never cut
        assert style.ellipsize(p.status, fs, s.get_width() - win.p(setupwin.LEFT_W + 64)) == p.status, name
        assert style.ellipsize(p.detail, max(10, round(11 * ui)), win.p(setupwin.LEFT_W) - win.p(24) - win.p(48)) == p.detail, name


def test_all_set_says_when_its_the_cable_only(pg):
    flow = setupwin.SetupFlow({})
    for st in flow.steps:
        st.state = "skipped" if st.key == "wifi" else "done"
    flow.finished = True
    said = []
    win = setupwin.SetupWindow(flow)
    win._text_block = lambda s, heading, body, *a: said.extend(body)
    win.draw(pg.Surface((setupwin.W, setupwin.H)), 0)
    assert setupwin.CABLE_READY_FOR_NOW in said and not any("Wi-Fi by itself" in t for t in said)


# -- nothing private in the log or on the page -------------------------------------------------------------------------------
def test_a_code_never_holds_the_errors_text():
    for e in (RuntimeError(f"Device not found: {UDID} at 192.168.1.20"), OSError(5, "C:\\Users\\someone"), ValueError("secret")):
        f = pairing.failed(e)
        assert f.code == type(e).__name__ and UDID not in str(f) and "192" not in str(f)
    assert pairing.failed(asyncio.TimeoutError(), 30).kind == "silent"


def test_nothing_private_reaches_the_log(phone, caplog):
    phone.stored, phone.trust_answer, phone.save_answer = fakeiphone.old_pairing(), "", 183
    with caplog.at_level(logging.DEBUG, logger="phonyscreen"):
        check = launcher.setup_checks({})["trust"]
        flow = flow_for({"trust": check}, "trust")
        flow.start()
        assert flow_until(flow, lambda: (cur := flow.current) is not None and cur.problem is not None)
        flow.stop()
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "error 183" in text and UDID not in text and "BEGIN" not in text



def test_the_iphones_name_shows_in_the_window_and_never_in_the_log(phone, caplog, monkeypatch):
    """The log goes into reports for public issues (0.9.1). Made-up names; the one over Bluetooth can be another."""
    from phonyscreen import ancs

    phone.values["DeviceName"] = "Jane's iPhone (2) \u00b7 iOS 5"
    asked = []
    monkeypatch.setattr(ancs, "probe", lambda name="", *a: (asked.append(name), ("ready", "Bluetooth Jane"))[1])
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    real = launcher.setup_checks({})
    trusted(phone)
    keys = [s.key for s in setupwin.default_steps()]
    checks = {k: (lambda: (True, "ok")) for k in keys} | {k: real[k] for k in ("phone", "trust", "notify")}
    with caplog.at_level(logging.DEBUG, logger="phonyscreen"):
        flow = setupwin.SetupFlow(checks, poll=0.02)
        flow.start()
        assert flow_until(flow, lambda: all(s.state == "done" for s in flow.steps))
        flow.stop()
    shown = {s.key: s.detail for s in flow.steps}
    assert shown["phone"] == "Jane's iPhone (2) \u00b7 iOS 5 \u00b7 iOS 27.3" and shown["notify"] == "Bluetooth Jane" and asked == [phone.values["DeviceName"]]
    said = [r.getMessage() for r in caplog.records]
    assert "setup: the iPhone has iOS 27.3" in said and "setup: phone done" in said and "setup: notify done" in said and "setup: trust done (Trusted)" in said
    assert not any("Jane" in line for line in said)


def test_a_step_is_logged_in_words_only_when_they_hold_no_name():
    """A new step has to be looked at before its words go into the log."""
    assert {s.key for s in setupwin.default_steps()} - setupwin.LOGS_DETAIL == {"phone", "notify"}


# -- the "Couldn't connect" card ------------------------------------------------------------------------------------------------
REFUSED = "the USB tunnel failed (usbmuxd rejected the SavePairRecord request: {'MessageType': 'Result', 'Number': %d}); is the phone unlocked and trusted?"


@pytest.mark.parametrize("number", [183, 5])
def test_the_card_names_the_number_and_offers_setup(number):
    p = cp.explain(RuntimeError(REFUSED % number))
    assert f"(error {number})" in p.text and p.setup and p.hold and p.guide == "the-pairing-couldnt-be-saved"
    from phonyscreen import failcard

    assert failcard.note(p, 8.0) == failcard.note(p, None) == ""  # no "Trying again in 8 s"
    assert cp.explain(RuntimeError(REFUSED.replace("SavePairRecord", "Connect") % number)) is cp.USB_TUNNEL


def test_a_pairing_that_cant_be_saved_isnt_tried_again_by_itself(monkeypatch):
    from phonyscreen import mirror

    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.05,))
    tries, box = [], {}

    class Link:
        def open(self, set_status):
            tries.append(1)
            raise RuntimeError(REFUSED % 183)

        def close(self):
            pass

    th = threading.Thread(target=lambda: mirror.run_backend(box, 800, threading.Event(), None, prepare=Link()), daemon=True)
    th.start()
    assert flow_until(None, lambda: "error" in box)
    time.sleep(0.6)
    assert len(tries) == 1 and "retry_at" not in box
    assert mirror.reconnect_stuck({"reconnecting": True, "error": box["error"]}, 0.0)  # and the card shows at once
    box["retry_now"] = True  # Try again
    assert flow_until(None, lambda: len(tries) == 2)
    time.sleep(0.3)
    assert len(tries) == 2
    box["quit"] = True
    th.join(5)
    assert not th.is_alive()


def test_a_start_doesnt_ask_twice_when_the_pairing_cant_be_saved(monkeypatch):
    """Turning on Wi-Fi access is the first question at a new iPhone's first cable connection: refused there, no tunnel follows."""
    import subprocess

    monkeypatch.setattr(launcher, "run_pmd3", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", REFUSED % 183))
    monkeypatch.setattr(launcher, "keep_phone", lambda cfg: None)
    monkeypatch.setattr(launcher, "start_usb_tunnel", lambda *a, **k: pytest.fail("a tunnel after a refused pairing"))
    t = launcher.Tunnels({}, True, None)
    with pytest.raises(RuntimeError) as e:
        t._open_usb({"UniqueDeviceID": UDID})
    assert cp.explain(e.value).hold

    def slow(*a, **k):
        raise subprocess.TimeoutExpired("x", 30)

    monkeypatch.setattr(launcher, "run_pmd3", slow)
    cfg = {}
    assert launcher.remember_usb_phone(cfg, {"UniqueDeviceID": UDID}) is None and "wifi_enabled_for" not in cfg
