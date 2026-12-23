"""Windows' Do Not Disturb holds the message cards back (known issue #344: until 0.9.0 PhonyScreen asked Windows in a way that
doesn't include it, and every message showed). Messages go only into Windows' list then; calls always show."""

import logging
import sys

import pytest

from phonyscreen import ancs, notify
from tests.test_new_cards import center, note, ring

ACCEPTS = notify.QUNS_ACCEPTS_NOTIFICATIONS


@pytest.fixture
def windows(monkeypatch):
    """What Windows answers: ``mode`` to the newer question (an exception: it doesn't), ``state`` to the older one."""
    says = {"mode": 0, "state": ACCEPTS, "asked": 0}

    def mode():
        says["asked"] += 1
        if isinstance(says["mode"], Exception):
            raise says["mode"]
        return says["mode"]

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(notify, "_notification_mode", mode)
    monkeypatch.setattr(notify, "quiet_state", lambda: says["state"])
    monkeypatch.setattr(notify, "_dnd_told", False)
    return says


def arrive(c, n):
    c.on_link("note", n, quiet=notify.windows_busy())  # (as the window does)


@pytest.mark.parametrize("mode,shows", [(0, True), (1, False), (2, False)], ids=["off", "only priority", "only alarms"])
def test_each_answer(windows, mode, shows):
    windows["mode"] = mode
    assert notify.windows_accepts_notifications() is shows
    c = center()
    arrive(c, note(1))
    arrive(c, ring(2))
    assert [i.kind for i in c.cards()] == (["note"] if shows else []) + ["ringing"]  # calls always
    assert "1" in c.copies  # the silent copy in Windows' list, either way


def test_turning_it_on_or_off_counts_at_once(windows):
    c = center()
    seen = []
    for uid, mode in enumerate((0, 1, 0, 2, 0), 1):
        windows["mode"] = mode
        arrive(c, note(uid, app=f"com.a.{uid}"))
        seen.append(str(uid) in c.items)
    assert seen == [True, False, True, False, True] and windows["asked"] == 5


@pytest.mark.parametrize("error", [AttributeError("no such property"), OSError(-2147221164, "not registered"), ImportError()])
def test_where_windows_doesnt_say_its_as_before_and_the_log_says_so_once(windows, error, caplog):
    windows["mode"] = error
    with caplog.at_level(logging.INFO):
        assert [notify.windows_accepts_notifications() for _ in range(3)] == [True] * 3
        windows["state"] = 3  # a presentation: the older question still counts
        assert not notify.windows_accepts_notifications()
    said = [r.getMessage() for r in caplog.records if "Do Not Disturb" in r.getMessage()]
    assert len(said) == 1 and type(error).__name__ in said[0]


@pytest.mark.parametrize("state,shows", [(None, True), (ACCEPTS, True), (2, False), (3, False), (7, False)])
def test_full_screen_and_presentations_as_before(windows, state, shows):
    windows["state"] = state
    assert notify.windows_accepts_notifications() is shows


def test_an_answer_we_dont_know_holds_nothing_back(windows):
    windows["mode"] = 9
    assert notify.windows_accepts_notifications()


def test_the_log_says_why_and_never_what(windows, caplog):
    windows["mode"] = 1
    with caplog.at_level(logging.INFO):
        arrive(center(), note(1, title="Mira Oslen", text="a secret"))
    said = next(r.getMessage() for r in caplog.records if "held back" in r.getMessage())
    assert "Do Not Disturb, only priority notifications" in said and "Mira" not in said and "secret" not in said


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_real_question_never_raises():
    assert notify.do_not_disturb() in (None, 0, 1, 2)


def test_the_window_asks_for_messages(monkeypatch, windows, tmp_path):
    """The viewer's own wiring: a message comes in over Bluetooth while Do Not Disturb is on, then a call."""
    import gc

    from phonyscreen import viewer
    from tests.test_overlays import run_window
    from tests.windowloop import wait_until

    links = []

    class Link:
        def __init__(self, on_event):
            self.on_event = on_event
            links.append(self)

        def start(self):
            pass

        def __getattr__(self, name):
            return lambda *a, **k: None

    monkeypatch.delenv("PHONYSCREEN_NO_ANCS", raising=False)
    monkeypatch.setattr(ancs, "AncsLink", Link)
    monkeypatch.setattr(viewer.minimize, "animations_enabled", lambda: False)
    got = {}

    def script(_m):
        c = next(o for o in gc.get_objects() if isinstance(o, notify.NotificationCenter) and "size_mode" in (o.settings or {}))
        c.settings["notify_list"] = False  # (nothing into the real list of this PC)
        windows["mode"] = 1
        links[0].on_event("note", note(1))
        links[0].on_event("note", ring(2))
        wait_until(lambda: c.cards(), what="the call")
        got["on"] = [i.kind for i in c.cards()]
        windows["mode"] = 0
        links[0].on_event("note", note(3))
        wait_until(lambda: len(c.cards()) == 2, what="the message, once it's off")
        c.clear()

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True, "settings": {"notify_list": False}})
    assert got["on"] == ["ringing"]
