"""Windows Hello before the iPhone's screen shows (v0.7 R13, hello.py)."""

import os
import sys
import threading
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import chrome, hello, launcher, panel, setupwin, tray, viewer, winwindow  # noqa: E402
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
    """Hello removed from the PC or turned off by a policy, and Windows' availability agrees: the phone
    shows, and the window says why."""
    for res in hello.UNAVAILABLE:
        g = hello.Gate(True, 0.0)
        g.begin()
        assert g.result(res, 1.0) == "" and g.covered and g.confirming, res  # not before availability agrees
        assert not g.can_ask()  # (no prompt while it's checked)
        said = g.confirmed("not_set_up", 1.1)
        assert not g.covered and not g.confirming and "shows without it" in said, res


def test_unavailable_not_confirmed_stays_covered():
    """A request said Hello can't ask, but availability says it can (or couldn't be asked): covered,
    and a click asks again (known issue #239: the iPhone never shows because asking failed)."""
    for avail in ("available", "busy", "error"):
        g = hello.Gate(True, 0.0)
        g.begin()
        g.result("not_set_up", 1.0)
        assert g.confirmed(avail, 1.1) == "", avail
        assert g.covered and g.note == hello.TRY_AGAIN and g.can_ask() and not g.should_auto(), avail


def test_an_error_keeps_the_cover():
    """Windows couldn't be asked (e.g. 0x80098044 after a quick tray hide / show, #239): covered, with
    "Click to try again"; a click asks again, the loop doesn't."""
    g = hello.Gate(True, 0.0)
    g.begin()
    assert g.result("error", 1.0) == ""
    assert g.covered and not g.confirming and g.note == hello.TRY_AGAIN
    assert g.can_ask() and not g.should_auto()


def _ask(g, res, now=1.0):
    g.begin()
    return g.result(res, now)


def test_two_errors_keep_the_cover():
    g = hello.Gate(True, 0.0)
    for _ in range(hello.ERRORS_TO_SHOW - 1):
        assert _ask(g, "error") == ""
        assert g.covered and g.note == hello.TRY_AGAIN


def test_three_errors_in_a_row_show_the_phone(caplog):
    """A PC where Windows Hello can never be asked: the phone isn't hidden for good (nor the Privacy switch)."""
    g = hello.Gate(True, 0.0)
    _ask(g, "error")
    _ask(g, "error")
    with caplog.at_level("WARNING", logger="phonyscreen.hello"):
        said = _ask(g, "error")
    assert not g.covered and said == "Couldn't ask Windows Hello, so the iPhone shows without it"
    assert "3 errors in a row" in caplog.text


def test_any_other_answer_starts_the_count_again():
    g = hello.Gate(True, 0.0)
    for res in ("error", "error", "canceled", "error"):  # the user's own Cancel is an answer
        assert _ask(g, res) == "", res
    assert g.covered and g.errors == 1
    for reset in ("verified", "busy", "retries_exhausted"):
        g = hello.Gate(True, 0.0)
        _ask(g, "error")
        _ask(g, "error")
        _ask(g, reset)
        g.covered = True  # (after a yes: back from the tray later)
        assert _ask(g, "error") == "" and g.covered, reset
    g = hello.Gate(True, 0.0)
    _ask(g, "error")
    _ask(g, "error")
    g.set_enabled(True, 2.0)  # the switch starts it again too
    g.covered = True
    assert _ask(g, "error") == "" and g.covered


def test_an_interrupted_answer_never_counts():
    """0x80098044 (the dialog showed, its answer failed: a key pressed during the prompt, #239) means Hello
    works here: never counted toward ERRORS_TO_SHOW, or a few key presses would show the iPhone."""
    g = hello.Gate(True, 0.0)
    for n in range(5):
        assert _ask(g, hello.INTERRUPTED) == ""
        assert g.covered and g.note == (hello.LOST_TWICE if n else hello.TRY_AGAIN) and g.errors == 0
        assert g.can_ask() and not g.should_auto()  # a click asks again


def test_an_interrupted_answer_doesnt_reset_real_errors():
    g = hello.Gate(True, 0.0)
    assert _ask(g, "error") == "" and g.errors == 1
    assert _ask(g, hello.INTERRUPTED) == "" and g.errors == 1  # neither counted nor a reset
    assert _ask(g, "error") == "" and g.covered and g.errors == 2
    said = _ask(g, "error")  # the 3rd real error
    assert not g.covered and "Couldn't ask" in said


def test_two_interrupted_answers_switch_to_the_windowless_prompt():
    """#239's hand tests (2026-12-16): three face / fingerprint yeses in a row came back 0x80098044 from the window's
    prompt and kept the phone covered. From the 2nd interrupted answer in a row the next request has no owner window
    (RequestVerificationAsync verified with Shift pressed where ours failed)."""
    g = hello.Gate(True, 0.0)
    assert not g.windowless()  # the window's prompt first
    _ask(g, hello.INTERRUPTED)
    assert not g.windowless()
    _ask(g, hello.INTERRUPTED)
    assert g.windowless()  # the 3rd request is windowless
    assert _ask(g, "verified", 2.0) == "" and not g.covered  # its yes shows the phone
    assert not g.windowless()  # and the next request is the window's prompt again
    g.away()
    g.returning(400.0)
    assert g.covered and g.can_ask() and not g.windowless()


def test_interrupted_answers_never_show_the_phone():
    """Five in a row: windowless from the 3rd on, still covered, never counted as errors (no Shift bypass)."""
    g = hello.Gate(True, 0.0)
    for i in range(5):
        assert _ask(g, hello.INTERRUPTED) == ""
        assert g.covered and g.errors == 0 and g.note == (hello.LOST_TWICE if i else hello.TRY_AGAIN)
        assert g.windowless() == (i >= 1)


def test_any_other_answer_goes_back_to_the_window_prompt():
    for other in ("canceled", "busy", "retries_exhausted", "error", "not_set_up"):
        g = hello.Gate(True, 0.0)
        _ask(g, hello.INTERRUPTED)
        _ask(g, hello.INTERRUPTED)
        _ask(g, other)
        assert not g.windowless(), other
        assert g.covered, other  # (not_set_up: covered until availability agrees)
    g = hello.Gate(True, 0.0)
    _ask(g, hello.INTERRUPTED)
    _ask(g, hello.INTERRUPTED)
    g.set_enabled(True, 2.0)  # the switch starts it again too
    assert not g.windowless()


def test_asker_logs_which_prompt(caplog):
    done = threading.Event()
    seen = []
    a = hello.Asker(lambda r: done.set(), verify_fn=lambda hwnd, msg, cancel: seen.append(hwnd) or "verified")
    with caplog.at_level("INFO", logger="phonyscreen.hello"):
        a.ask(1234)
        assert done.wait(2.0)
        done.clear()
        a.ask(1234, windowless=True)
        assert done.wait(2.0)
    assert seen == [1234, None]  # windowless: verify gets no window (RequestVerificationAsync)
    assert "asking (window prompt)" in caplog.text and "asking (windowless prompt)" in caplog.text


def test_the_failing_hresult_reaches_the_gate():
    """verify's HRESULT decides: 0x80098044 -> "interrupted", any other failure -> "error"."""
    with pytest.raises(hello.HelloError) as exc:
        hello._check(0x80098044 - (1 << 32), "the async operation")  # 0x80098044 as IAsyncInfo.get_ErrorCode gives it
    assert exc.value.hr == hello.INTERRUPTED_HR and hello.error_result(exc.value) == hello.INTERRUPTED
    with pytest.raises(hello.HelloError) as exc:
        hello._check(0x80070005 - (1 << 32), "RoGetActivationFactory")  # 0x80070005, access denied
    assert hello.error_result(exc.value) == "error"
    assert hello.error_result(hello.HelloError("no WinRT")) == "error"
    assert hello.error_result(OSError("boom")) == "error"
    got = []
    for hr, want in ((0x80098044 - (1 << 32), hello.INTERRUPTED), (0x80070005 - (1 << 32), "error")):
        def failing(hwnd, msg, cancel, hr=hr):
            hello._check(hr, "the async operation")

        a = hello.Asker(got.append, verify_fn=failing)
        a.ask(None)
        a.thread.join(2.0)
        assert got[-1] == want, hr


def test_a_failed_confirm_check_counts_as_an_error():
    g = hello.Gate(True, 0.0)
    _ask(g, "error")
    _ask(g, "error")
    assert _ask(g, "not_set_up") == "" and g.covered and g.confirming  # (the count waits for the check)
    said = g.confirmed("error", 1.1)
    assert not g.covered and "Couldn't ask" in said
    g = hello.Gate(True, 0.0)
    _ask(g, "not_set_up")
    assert g.confirmed("error", 1.1) == "" and g.covered and g.note == hello.TRY_AGAIN  # (a first one: covered)
    _ask(g, "not_set_up")
    assert g.confirmed("not_set_up", 1.2) and not g.covered and g.errors == 0  # agreed: shown, count cleared


def test_hiding_waits_while_windows_asks():
    g = hello.Gate(True, 0.0)
    assert not g.blocks_hide()  # covered, nothing open: hiding is fine
    g.begin()
    assert g.blocks_hide() and g.note == hello.HIDE_WAIT and g.asking and g.covered
    g.result("verified", 1.0)
    assert not g.blocks_hide() and not g.covered
    g.returning(1.0 + hello.GRACE + 1)
    g.begin()
    g.result("canceled", 2.0 + hello.GRACE)  # cancelled: hiding works again
    assert not g.blocks_hide()


def test_hiding_drops_an_open_request():
    g = hello.Gate(True, 0.0)
    assert not g.hidden()  # nothing open: nothing to cancel
    g.begin()
    assert g.hidden()  # open: the window cancels it
    assert g.covered and not g.asking
    g.returning(0.5)
    assert g.covered and g.should_auto()  # the return asks again by itself


def test_asker_drops_a_cancelled_answer():
    got = []
    started, ended = threading.Event(), threading.Event()

    def slow(hwnd, msg, cancel):
        started.set()
        assert cancel.wait(2.0)
        ended.wait(2.0)
        raise hello.HelloError("the async operation failed (0x80098044)")

    a = hello.Asker(got.append, verify_fn=slow)
    a.ask(None)
    assert started.wait(2.0) and not a.busy()  # open, not cancelled: not busy
    a.cancel_ask()
    assert a.busy()  # cancelled, still ending: a new request waits
    ended.set()
    a.thread.join(2.0)
    assert not a.busy() and got == []  # the error never reached the window
    a.verify_fn = lambda hwnd, msg, cancel: "verified"
    a.ask(None)  # a new request has its own cancel event
    a.thread.join(2.0)
    assert got == ["verified"]


def test_a_cancelled_request_that_never_ends_doesnt_block_for_good(monkeypatch):
    a = hello.Asker(lambda r: None, verify_fn=lambda hwnd, msg, cancel: time.sleep(0.5) or "canceled")
    a.ask(None)
    a.cancel_ask()
    assert a.busy()
    monkeypatch.setattr(hello, "CANCEL_WAIT", 0.0)
    assert not a.busy()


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


def test_window_asks_without_its_window_after_two_interrupted_answers(monkeypatch, tmp_path, caplog):
    """The real window loop: two 0x80098044 answers from the window's prompt, the 3rd request (a click) has no
    owner window and its yes shows the phone; covered again later, the window's prompt is back."""
    caplog.set_level("INFO", logger="phonyscreen")
    monkeypatch.setenv("PHONYSCREEN_NO_HELLO_CHECK", "1")
    monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: True)
    answers = [hello.INTERRUPTED, hello.INTERRUPTED, "verified", "canceled"]
    hwnds = []

    def fake_verify(hwnd, message, cancel):
        hwnds.append(hwnd)
        time.sleep(0.05)
        res = answers.pop(0)
        if res == hello.INTERRUPTED:
            raise hello.HelloError("the async operation failed (0x80098044)", hello.INTERRUPTED_HR)
        return res

    monkeypatch.setattr(hello, "verify", fake_verify)
    kinds = []  # the viewer's choice per request (the dummy driver's window has no handle to tell them apart)

    class Asker(hello.Asker):
        def ask(self, hwnd, windowless=False, about=""):
            kinds.append("windowless" if windowless else "window")
            super().ask(hwnd, windowless, about)

    monkeypatch.setattr(hello, "Asker", Asker)
    got = {}

    def script(mirror):
        pygame.event.post(pygame.event.Event(getattr(pygame, "WINDOWFOCUSGAINED")))
        red = bytes([230, 20, 20]) * (PAD_W * H)
        with mirror.slot_lock:
            mirror.slot = (red, PAD_W, H, W, H, time.perf_counter(), 2)
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        spot, c = (lay.screen.left + 20, lay.screen.bottom - 40), lay.screen.center
        for n in (1, 2, 3):  # asked by itself, then a click after each failed answer
            if n > 1:
                time.sleep(0.3)  # the answer arrives
                for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
                    pygame.event.post(pygame.event.Event(t, pos=c, button=1))
            wait_until(lambda: len(hwnds) == n, what=f"request {n}")
        time.sleep(0.3)  # the yes arrives
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        time.sleep(0.2)
        got["shown_pixel"] = tuple(pygame.display.get_surface().get_at(spot))[:3]
        pygame.event.post(pygame.event.Event(viewer.SESSION_EVENT, change="suspend"))  # covered again
        for action in ("hide", "show"):
            pygame.event.post(pygame.event.Event(viewer.TRAY_EVENT, action=action))
            time.sleep(0.3)
        pygame.event.post(pygame.event.Event(getattr(pygame, "WINDOWFOCUSGAINED")))
        wait_until(lambda: len(hwnds) == 4, what="asked again after sleep")

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"hello": True}})
    assert kinds == ["window", "window", "windowless", "window"]  # the 3rd windowless; after its yes, the window's
    assert hwnds[2] is None  # (windowless: no window reaches verify)
    assert got["shown_pixel"][0] > 150  # its yes showed the picture
    # the log says why each was asked, and what came back (owner 2026-12-23), never a name or a title
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("Windows Hello: ")]
    asked = [m.split("asking (")[1].split(", ") for m in lines if "asking (" in m]
    assert [a[0] for a in asked] == ["start", "click on the iPhone", "click on the iPhone", "back from the tray"]
    assert all(a[1] in ("in front", "not in front", "in front unknown") and "administrator" in a[2] for a in asked)
    answers = [m for m in lines if "prompt, " in m and "asking" not in m]
    assert [m.split(": ")[1].split(" (")[0] for m in answers] == [hello.INTERRUPTED] * 2 + ["verified", "canceled"]


def _red_frame(mirror):
    red = bytes([230, 20, 20]) * (PAD_W * H)
    with mirror.slot_lock:
        mirror.slot = (red, PAD_W, H, W, H, time.perf_counter(), 2)
    pygame.event.post(pygame.event.Event(viewer.NEWFRAME))


def _screen_spot():
    lay = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0)
    return (lay.screen.left + 20, lay.screen.bottom - 40)  # the picture's red, unless covered


def _pixel():
    return tuple(pygame.display.get_surface().get_at(_screen_spot()))[:3]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_window_waits_to_hide_while_windows_hello_asks(monkeypatch, tmp_path, caplog):
    """Known issue #239: hidden mid-prompt, Windows leaves its dialog on screen and the next request fails.
    While the dialog is up, Win + Shift + I, the tray icon, the tray menu's Hide and the close button leave
    the window where it is, the cover says "Answer Windows Hello first", and the request stays open. Once
    it's answered, hiding works as usual."""
    from tests import test_tray

    test_tray.FakeTray.instances = []
    monkeypatch.delenv("PHONYSCREEN_NO_TRAY", raising=False)
    monkeypatch.setattr(tray, "Tray", test_tray.FakeTray)
    calls = []
    monkeypatch.setattr(winwindow, "hide_window", lambda hwnd: calls.append("hide"))
    monkeypatch.setattr(winwindow, "show_window", lambda hwnd: calls.append("show"))
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: "hide" not in calls)
    monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: "hide" not in calls)
    monkeypatch.setenv("PHONYSCREEN_NO_HELLO_CHECK", "1")
    cancels = []
    answer = threading.Event()

    def fake_verify(hwnd, message, cancel):
        cancels.append(cancel)
        answer.wait(10.0)
        return "verified"

    monkeypatch.setattr(hello, "verify", fake_verify)
    notes = []
    real_draw = viewer.draw_hello

    def draw_hello(screen, y0, w, h, asking, note="", ui=1.0):
        notes.append(note)
        real_draw(screen, y0, w, h, asking, note)

    monkeypatch.setattr(viewer, "draw_hello", draw_hello)
    got = {}

    def script(mirror):
        pygame.event.post(pygame.event.Event(getattr(pygame, "WINDOWFOCUSGAINED")))
        _red_frame(mirror)
        wait_until(lambda: len(cancels) == 1, what="Windows Hello asked at start")
        t = test_tray.FakeTray.instances[0]
        for action in ("toggle", "click", "hide"):  # Win + Shift + I, the tray icon, the tray menu's Hide
            t.on_event(action)
            time.sleep(0.15)
        test_tray.close_button(mirror)  # (close button hides it in the tray: on by default)
        _red_frame(mirror)
        time.sleep(0.4)
        got["during"] = list(calls)
        got["cancelled"] = cancels[0].is_set()
        got["covered_pixel"] = _pixel()
        answer.set()  # the yes
        time.sleep(0.4)
        t.on_event("toggle")  # now it hides
        time.sleep(0.4)
        got["after"] = list(calls)

    with caplog.at_level("INFO", logger="phonyscreen.viewer"):
        run_window(monkeypatch, tmp_path, script, cfg={"settings": {"hello": True}})
    assert "hide" not in got["during"], got["during"]
    assert not got["cancelled"] and len(cancels) == 1  # the request stayed open: no second dialog
    assert got["covered_pixel"][0] < 100
    assert hello.HIDE_WAIT in notes  # on the cover (and a toast: the dialog covers the cover's middle)
    assert caplog.text.count("not hidden: Windows Hello is asking") == 4
    assert got["after"][-1] == "hide"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("avail, shown", [("not_set_up", True), ("available", False)])
def test_window_shows_without_hello_only_when_availability_agrees(monkeypatch, tmp_path, avail, shown):
    monkeypatch.setenv("PHONYSCREEN_NO_HELLO_CHECK", "1")
    monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: True)
    asked, checked = [], []
    monkeypatch.setattr(hello, "verify", lambda hwnd, message, cancel: asked.append(1) or "not_set_up")
    monkeypatch.setattr(hello, "availability", lambda: checked.append(1) or avail)
    got = {}

    def script(mirror):
        pygame.event.post(pygame.event.Event(getattr(pygame, "WINDOWFOCUSGAINED")))
        _red_frame(mirror)
        wait_until(lambda: checked, what="availability asked after the request")
        time.sleep(0.3)
        _red_frame(mirror)
        time.sleep(0.2)
        got["pixel"] = _pixel()

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"hello": True}})
    assert asked == [1] and checked == [1]  # (no second prompt by itself: a click asks again)
    assert (got["pixel"][0] > 150) == shown, got["pixel"]


def test_the_logs_reason_line(monkeypatch):
    for front, said in ((True, "in front"), (False, "not in front"), (None, "in front unknown")):
        monkeypatch.setattr(winwindow, "is_foreground", lambda hwnd, f=front: f)
        assert hello.about_request("start", 1).startswith(f"start, {said}, ")
