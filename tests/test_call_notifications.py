"""Calls as Windows' own notifications (0.9.2): the owner's rules of 25 and 28 December 2026. No real notification: Windows is made up
here, with what it did in the two tries by hand."""
import inspect
import logging
import random
import sys
import threading
import time
import types

import pytest

from phonyscreen import ancs, calltoasts, notify, panel, toasts, viewer
from tests.test_notify import note
from tests.test_windows_notifications import Windows

NAME = "Sam Example"


class Phone:
    """PhonyScreen's notification center, a made-up iPhone and a made-up Windows with a clock of its own."""

    def __init__(self, takes_away=None, **settings):
        self.t, self.takes_away = 100.0, takes_away  # s after which Windows takes each one away by itself (None: never)
        self.shown, self.times, self.did = [], [], []  # every notification shown; the running times; what the iPhone was asked
        self.screen, self.listed, self.todo = {}, {}, []  # tag -> kind; events Windows will report: (when, tag, what)
        self.messages, self.started = Windows(), 0
        self.c = notify.NotificationCenter({**viewer.DEFAULT_SETTINGS, "notify_as": "windows", **settings}, {},
                                           perform=lambda uid, yes: self.did.append((uid, yes)), toaster_factory=lambda: self.messages,
                                           calls_factory=lambda: self)
        self.c.start_calls().now = lambda: self.t
        self.c.on_link("status", "connected")

    # Windows' side (calltoasts.CallToaster)
    def start(self):
        self.started += 1

    def show(self, tag, name, line, kind, quiet):
        assert tag not in [s[0] for s in self.shown]  # always under a name of its own
        self.shown.append((tag, name, line, kind, quiet))
        self.listed[tag] = kind
        if not quiet:
            self.screen[tag] = kind
        self.todo.append((self.t, tag, "up"))
        if quiet:
            self.todo.append((self.t + 0.04, tag, "gone:2"))
        elif self.takes_away is not None:
            self.todo.append((self.t + self.takes_away, tag, "gone:2"))

    def time(self, tag, line):
        self.times.append((tag, line))

    def remove(self, tag):
        self.screen.pop(tag, None), self.listed.pop(tag, None)

    def stop(self):
        pass

    # what happens
    def wait(self, seconds):
        end = self.t + seconds
        while self.todo and min(self.todo)[0] <= end:
            e = min(self.todo)
            self.todo.remove(e)
            self.t = max(self.t, e[0])
            if e[2] == "gone:2":
                self.screen.pop(e[1], None)
            self.c.call_event(e[1], e[2], e[0])
            self.check()
        self.t = end
        self.c.windows_calls.tick(self.t, time.time())
        self.check()

    def rings(self, uid=7, name=NAME):
        self.c.on_link("note", note(uid, cat=ancs.INCOMING_CALL, app="com.apple.mobilephone", title=name))
        self.check()

    def talks(self, uid=8, name=NAME):
        self.c.on_link("note", note(uid, cat=ancs.ACTIVE_CALL, app="com.apple.mobilephone", title=name))
        self.check()

    def ends(self, uid):
        self.c.on_link("removed", uid)
        self.check()

    def click(self, action, tag=None, seen=None):
        """``seen``: PhonyScreen gets round to it this much later."""
        tag, at = tag or list(self.listed)[-1], self.t
        self.screen.pop(tag, None), self.listed.pop(tag, None)
        self.t += seen or 0
        self.c.call_event(tag, f"press:{action}", at)
        self.check()

    def x(self, tag=None):
        tag = tag or list(self.screen)[-1]
        self.screen.pop(tag)  # (a call stays in the list: the try, step 3)
        self.c.call_event(tag, "gone:0", self.t)
        self.check()

    def check(self):
        """Never a card and a notification for the same call, never two notifications for one."""
        assert len(self.screen) + len([i for i in self.c.cards() if i.kind != "note"]) <= len(self.c.calls())
        tags = [c.tag for c in self.c.windows_calls.calls.values() if c.tag]
        assert set(self.screen) <= set(tags) and set(self.listed) <= set(tags), "one that belongs to no call"

    @property
    def cards(self):
        return [i.kind for i in self.c.cards()]


# -- the whole call ----------------------------------------------------------------------------------------------------------------------
def test_from_ringing_to_hang_up():
    p = Phone()
    p.rings()
    assert list(p.screen.values()) == ["ringing"] and p.shown[0][1:] == (NAME, calltoasts.RINGS, "ringing", False)
    p.wait(2)
    p.click("answer")
    assert p.did == [(7, True)] and p.screen == {}
    p.ends(7), p.talks()
    assert list(p.screen.values()) == ["call"] and p.shown[1][2] == "0:00"
    p.wait(2)
    p.click("hangup")
    assert p.did == [(7, True), (8, False)] and len(p.shown) == 2
    assert p.listed == {} and p.cards == [] and p.c.calls() == []


@pytest.mark.parametrize("order", ["the end first", "in a call first"])
def test_answered_on_the_iphone(order):
    p = Phone()
    p.rings()
    p.wait(3)
    if order == "the end first":
        p.ends(7)
        assert p.listed == {}  # at once, not a second later
        p.talks()
    else:
        p.talks(), p.ends(7)
    assert list(p.listed.values()) == ["call"] and p.cards == [] and len(p.shown) == 2


def test_declined():
    p = Phone()
    p.rings()
    p.wait(2)
    p.click("decline")
    assert p.did == [(7, False)] and p.listed == {} and p.c.calls() == []


def test_the_name_comes_later():
    p = Phone()
    p.rings(name="+90 555 000 00 00")
    p.rings(name=NAME)
    p.rings(name=NAME)  # (the same again: nothing new)
    assert [s[1] for s in p.shown] == ["+90 555 000 00 00", NAME] and len(p.listed) == 1


# -- the first second ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("after, seen, acts", [(0.05, 0, False), (0.95, 0, False), (0.95, 3.0, False), (1.05, 0, True)])
def test_a_click_in_the_first_second_does_nothing(after, seen, acts):
    """The time of the click counts, not when PhonyScreen gets round to it."""
    p = Phone()
    p.rings()
    p.wait(after)
    p.click("answer", seen=seen)
    assert (p.did == [(7, True)]) is acts
    assert list(p.screen.values()) == ([] if acts else ["ringing"]) and len(p.shown) == (1 if acts else 2)


def test_a_double_click_on_answer_never_hangs_up():
    p = Phone()
    p.rings()
    p.wait(2)
    p.click("answer")
    p.ends(7), p.talks()
    p.wait(0.2)
    p.click("hangup")  # the second click, where Answer was
    assert p.did == [(7, True)] and list(p.screen.values()) == ["call"]
    p.wait(1.1)
    p.click("hangup")
    assert p.did == [(7, True), (8, False)]


def test_a_second_call_and_the_first_one_ends():
    """Robin's moves down under the pointer: its buttons wait a second again (step 8 of the try)."""
    p = Phone()
    p.talks(8)
    p.wait(20)
    p.rings(9, "Robin Example")
    robin = list(p.screen)[-1]
    p.wait(5)
    p.ends(8)
    p.wait(0.5)
    p.click("answer", robin)
    assert p.did == [] and list(p.screen.values()) == ["ringing"]
    p.wait(1.1)
    p.click("answer")
    assert p.did == [(9, True)]


@pytest.mark.parametrize("how", ["went", "dismissed"])
def test_a_message_below_it_goes(how):
    p = Phone()
    p.c.on_link("note", note(1))
    p.rings()
    p.wait(5)
    p.c.press("1", how)
    p.wait(0.5)
    p.click("decline")
    assert p.did == [] and list(p.screen.values()) == ["ringing"]


# -- Windows takes it away by itself: counted ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("takes_away, most", [(0.04, 1), (0.99, 1), (1.2, 2), (30, 2)])
def test_how_often_a_call_is_shown_when_windows_takes_it_away(takes_away, most):
    """28 December, step 10: 298 times in 11 s."""
    p = Phone(takes_away)
    p.rings()
    p.wait(300)
    assert len(p.shown) == most and p.cards == ["ringing"] and p.listed == {}
    p.ends(7), p.talks()
    p.wait(300)
    assert len(p.shown) == most and p.cards == ["call"]  # the card stays for the whole call
    p.ends(8)
    p.rings(9)  # the next call is Windows' again
    assert len(p.shown) == most + 1 and p.cards == []


def test_taken_away_later_and_then_at_once():
    p = Phone(30)
    p.rings()
    p.wait(20)
    p.takes_away = 0.04
    p.wait(300)
    assert len(p.shown) == 2 and p.cards == ["ringing"]


def test_once_more_counts_for_the_whole_call():
    p = Phone(5)
    p.rings()
    p.wait(6)  # shown once more
    p.ends(7), p.talks()  # (a change: a new one)
    p.wait(300)
    assert len(p.shown) == 3 and p.cards == ["call"]


def test_whatever_happens_never_a_loop():
    """300 made-up calls with everything in any order: each notification has a reason."""
    for seed in range(300):
        r = random.Random(seed)
        p = Phone(r.choice([None, 0.04, 0.5, 2.0, 7.0]))
        p.rings()
        reasons, uid, talking = 1, 7, False
        for _ in range(40):
            what = r.choice(["wait", "wait", "click", "x", "answered", "name"])
            if what == "wait":
                p.wait(r.choice([0.01, 0.3, 1.0, 5.0]))
            elif what == "click" and p.listed:
                p.click(r.choice(["body", "answer", "hide"]))
                reasons += 1
            elif what == "x" and p.screen:
                p.x()
                reasons += 1
            elif what == "answered" and not talking:
                p.ends(7), p.talks()
                uid, talking, reasons = 8, True, reasons + 1
            elif what == "name":
                (p.talks if talking else p.rings)(uid, r.choice([NAME, "Robin Example"]))
                reasons += 1
            p.takes_away = r.choice([p.takes_away, None, 0.04, 3.0])
        assert len(p.shown) <= 2 * reasons + 1, seed  # (twice: 4 s after an Answer the iPhone didn't take)
        p.ends(uid)
        p.wait(2)
        assert p.listed == {} and p.screen == {}, seed


def test_the_safety_net():
    p = Phone()
    w = p.c.windows_calls
    p.rings()
    for _ in range(50):
        c = w.calls.get("call")
        if c is not None and not c.card:
            w._show(c)
    assert len(p.shown) == calltoasts.MAX_SHOWS and p.cards == ["ringing"]


# -- x and Hide ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("how", ["x", "hide"])
def test_quietly_into_the_list_during_the_call(how):
    p = Phone()
    p.talks()
    p.wait(5)
    p.x() if how == "x" else p.click("hide")
    p.c.windows_calls.calls["call"].started -= 60
    p.wait(60)  # Windows says "by itself" at once: normal, no card
    assert p.screen == {} and list(p.listed.values()) == ["call"] and p.cards == [] and p.shown[-1][4] and len(p.shown) == 2
    assert p.times and p.times[-1][0] == p.shown[-1][0]  # its time runs on there
    p.click("body")  # opens nothing, stays there
    assert list(p.listed.values()) == ["call"] and p.screen == {}
    p.click("hangup")  # (no waiting in the list: nothing moves there)
    assert p.did == [(8, False)] and p.listed == {}


@pytest.mark.parametrize("end", ["ends", "answered", "answered, in a call first", "bluetooth", "quit"])
def test_x_while_it_rings_stays_in_the_list_only_that_long(end):
    p = Phone()
    p.rings()
    p.wait(2)
    p.x()
    p.wait(10)
    assert p.screen == {} and list(p.listed.values()) == ["ringing"] and p.cards == [] and len(p.shown) == 1
    if end == "ends":
        p.ends(7)
    elif end == "answered":
        p.ends(7), p.talks()
    elif end == "answered, in a call first":
        p.talks()
    elif end == "bluetooth":
        p.c.on_link("status", "connecting")
    else:
        p.c.end_calls()
    assert p.listed == {} and p.screen == {}
    p.wait(5)
    assert p.listed == {} and p.cards == [] and len(p.shown) == 1


def test_answered_from_the_list_after_x():
    p = Phone()
    p.rings()
    p.wait(2)
    p.x()
    p.wait(0.2)
    p.click("answer")
    p.ends(7), p.talks()
    assert p.did == [(7, True)] and list(p.screen.values()) == ["call"]


def test_the_iphone_did_not_take_answer():
    p = Phone()
    p.rings()
    p.wait(2)
    p.click("answer")
    p.wait(calltoasts.ANSWER_WAIT + 0.1)
    assert list(p.screen.values()) == ["ringing"] and len(p.shown) == 2
    p.wait(60)
    assert len(p.shown) == 2


# -- when a card shows ------------------------------------------------------------------------------------------------------------------------
def test_do_not_disturb_is_windows_business():
    p = Phone()
    p.c.on_link("note", note(7, cat=ancs.INCOMING_CALL, title=NAME), quiet="Do Not Disturb, only priority notifications")
    p.wait(30)
    assert list(p.screen.values()) == ["ringing"] and p.cards == []  # its switch for calls is on
    p = Phone(0.04)  # off
    p.c.on_link("note", note(7, cat=ancs.INCOMING_CALL, title=NAME), quiet="Do Not Disturb, only priority notifications")
    p.wait(0.1)
    assert p.cards == ["ringing"] and len(p.shown) == 1


@pytest.mark.parametrize("what", ["off", "failed"])
def test_windows_does_not_take_it(what):
    p = Phone()
    p.rings()
    p.c.call_event(p.shown[0][0], what, p.t)
    assert p.cards == ["ringing"] and p.screen == {}
    p.c.press("call", "answer")  # the card's own button
    p.ends(7), p.talks()
    assert p.did == [(7, True)] and p.cards == ["call"] and len(p.shown) == 1


def test_the_setting_changes_during_a_call():
    p = Phone()
    p.talks()
    p.c.settings["notify_as"] = "cards"
    p.c.tick()
    assert p.cards == ["call"] and p.listed == {}
    p.c.settings["notify_as"] = "windows"
    p.c.tick()
    assert p.cards == ["call"]  # (this call keeps its card)


def test_cards_stay_the_default():
    assert viewer.DEFAULT_SETTINGS["notify_as"] == "cards"
    p = Phone(notify_as="cards")
    p.rings()
    p.wait(2)
    p.c.press("call", "fold")
    p.ends(7), p.talks()
    assert p.shown == [] and p.cards == ["call"] and p.c.cards()[0].folded and p.started == 1  # (started: clears a crash's)


def test_calls_switched_off():
    p = Phone(notify_calls=False)
    p.rings()
    assert p.shown == [] and p.cards == []


def test_the_test_call():
    p = Phone()
    p.c.test_call()
    p.wait(2)
    p.x()
    p.c.test_call()  # the first one is put away: a new one shows
    assert list(p.screen.values()) == ["ringing"] and len(p.listed) == 1
    p.wait(2)
    p.click("answer")
    assert list(p.screen.values()) == ["call"] and p.did == []
    p.wait(2)
    p.click("hangup")
    assert p.listed == {} and p.did == []


def test_the_time_runs_once_a_second():
    p = Phone()
    p.talks()
    w, c = p.c.windows_calls, p.c.windows_calls.calls["call"]
    p.times.clear()
    for tenth in range(35):
        w.tick(p.t, c.started + 60.05 + tenth / 10)
    assert [t[1] for t in p.times] == ["1:00", "1:01", "1:02", "1:03"]
    assert calltoasts.clock(3725) == "1:02:05"


def test_no_caller_in_the_log(caplog):
    with caplog.at_level(logging.DEBUG):
        p = Phone(5)
        p.rings()
        p.wait(2)
        p.click("answer")
        p.ends(7), p.talks()
        p.wait(100)
    assert "a call" in caplog.text and "Sam" not in caplog.text and "Example" not in caplog.text


# -- what Windows is told ----------------------------------------------------------------------------------------------------------------------
def test_the_notification():
    import xml.etree.ElementTree as ET

    for kind, words in (("ringing", ["Decline", "Answer"]), ("call", ["Hang Up", "Hide"])):
        t = ET.fromstring(calltoasts.call_xml('Ann "<{line}>" & Co', kind))
        assert [a.get("content") for a in t.iter("action")] == words
        assert t.get("scenario") == "incomingCall" and t.get("useButtonStyle") == "true" and t.find("audio").get("silent") == "true"
        assert [x.text for x in t.iter("text")] == ['Ann "<(line)>" & Co', "{line}"]
        assert not any("Style" in k for a in t.iter("action") for k in a.keys())  # plain buttons


def test_its_pictures(tmp_path):
    import pygame

    from phonyscreen import style

    pygame.display.init(), pygame.font.init(), pygame.display.set_mode((8, 8))
    style.reset()
    for mode in ("dark", "light"):
        face, icons = calltoasts.draw_pictures(tmp_path, f"t-{mode}", NAME, mode)
        assert face.name == f"face-t-{mode}.png" and set(icons) == {"answer", "decline", "hide"}
        green = pygame.image.load(str(icons["answer"]))
        assert max((green.get_at((x, y)) for x in range(64) for y in range(64)), key=lambda c: c.a)[:3] == calltoasts.COLORS[mode][0]
    number, _ = calltoasts.draw_pictures(tmp_path, "n", "+90 555 000 00 00", "dark")
    assert number.read_bytes() != face.read_bytes() and "Sam" not in " ".join(p.name for p in tmp_path.iterdir())


@pytest.fixture
def made_up_windows(monkeypatch, tmp_path):
    import winrt.windows.data.xml.dom as dom
    import winrt.windows.ui.notifications as un

    from phonyscreen import config

    w = types.SimpleNamespace(shown=[], hidden=[], removed=[], groups=[], updates=[], setting=0, broken=False)

    class Toast:
        def __init__(self, doc):
            self.on = {}

        def __getattr__(self, name):
            if name.startswith("add_"):
                return lambda f: self.on.__setitem__(name[4:], f)
            raise AttributeError(name)

    class Notifier:
        setting = property(lambda self: w.setting)

        def show(self, t):
            if w.broken:
                raise OSError("no")
            w.shown.append(t)

        def hide(self, t):
            w.hidden.append(t.tag)

        def update(self, data, tag, group):
            w.updates.append((tag, group, data.values["line"], data.sequence_number))

    history = types.SimpleNamespace(remove_group_with_id=lambda *a: w.groups.append(a), remove_grouped_tag_with_id=lambda *a: w.removed.append(a))
    monkeypatch.setattr(un, "ToastNotification", Toast)
    monkeypatch.setattr(un, "NotificationData", lambda: types.SimpleNamespace(values={}))
    monkeypatch.setattr(un, "ToastNotificationManager", types.SimpleNamespace(history=history, create_toast_notifier=lambda a: Notifier()))
    monkeypatch.setattr(dom, "XmlDocument", lambda: types.SimpleNamespace(load_xml=lambda x: None))
    monkeypatch.setattr(toasts, "_register", lambda icon: None)
    monkeypatch.setattr(toasts, "_icon_file", lambda: None)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.delenv("PHONYSCREEN_NO_CALL_TOASTS")
    return w


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_thread_that_talks_to_windows(made_up_windows, monkeypatch, tmp_path):
    w, said = made_up_windows, []
    folder = tmp_path / "call-pictures"
    folder.mkdir()
    (folder / "face-old.png").write_bytes(b"x")  # a crash left it
    t = calltoasts.CallToaster(lambda tag, what, at: said.append((tag, what)))
    monkeypatch.setattr(t, "_pictures", lambda tag, name: ((folder / f"face-{tag}.png").write_bytes(b"x"), (None, None))[1])
    t.start()
    t.show("a", NAME, "0:00", "call", True)
    t.time("a", "0:01")
    t.time("a", "0:02")
    t.show("b", NAME, "x", "ringing", False)
    t.remove("a")
    t.stop()
    assert w.groups == [(toasts.CALLS, toasts.AUMID)]  # what a crash left goes first, only calls
    assert [(s.tag, s.group, s.suppress_popup) for s in w.shown] == [("a", toasts.CALLS, True), ("b", toasts.CALLS, False)]
    assert [u[2] for u in w.updates] == ["0:01", "0:02"] and w.updates[0][3] < w.updates[1][3]
    assert w.hidden == ["a"] and w.removed == [("a", toasts.CALLS, toasts.AUMID)]
    assert sorted(p.name for p in folder.iterdir()) == ["face-b.png"]
    w.shown[1].on["dismissed"](None, types.SimpleNamespace(reason=2))
    assert said == [("a", "up"), ("b", "up"), ("b", "gone:2")]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("setting, broken, says", [(1, False, "off"), (0, True, "failed")])
def test_the_thread_says_when_windows_takes_none(made_up_windows, monkeypatch, setting, broken, says):
    made_up_windows.setting, made_up_windows.broken, said = setting, broken, []
    t = calltoasts.CallToaster(lambda tag, what, at: said.append((tag, what)))
    monkeypatch.setattr(t, "_pictures", lambda tag, name: (None, None))
    t.show("a", NAME, "x", "ringing", False)
    t.stop()
    assert said == [("a", says)]


def test_tests_never_reach_the_real_list():
    said = []
    t = calltoasts.CallToaster(lambda tag, what, at: said.append(what))
    t.start()
    t.show("a", NAME, "x", "ringing", False)
    assert said == ["failed"] and not any(x.name == "call-notifications" for x in threading.enumerate())


def test_quitting_takes_calls_away_before_the_connection_closes():
    s = inspect.getsource(viewer.main)
    assert 0 < s.index("center.end_calls()") < s.index("backend.join(") < s.index("center.stop_calls()")


def test_settings_say_it():
    info = {"notify_status": "Connected", "notify_state": "connected", "notify_as": "windows"}
    rows = panel.page_rows("Notifications", info)
    assert next(r for r in rows if r.key == "notify_as").label == "Show messages and calls as"
    assert any("A call it doesn't show is a card" in r.hint for r in rows)
    assert panel.NOTIFY_WINDOWS_OFF.endswith("Calls are cards.")
