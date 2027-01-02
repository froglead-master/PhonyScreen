"""Messages as Windows' own notifications (0.9.0, Settings › Notifications › Show messages and calls as). Calls: test_call_notifications.py."""

import sys
import types

import pytest

from phonyscreen import ancs, notify, panel, toasts, viewer
from tests.test_notify import note


class Windows:
    """Stands in for toasts.Toaster."""

    def __init__(self, ok=True, off=False):
        self.ok, self.off = ok, off
        self.there: dict[str, tuple[str, bool, bool]] = {}  # tag -> xml, banner, update

    def turned_off(self):
        return self.off

    def add(self, tag, xml, banner=False, update=False):
        if self.ok:
            self.there[tag] = (xml, banner, update)
        return self.ok

    def remove(self, tag):
        self.there.pop(tag, None)


def center(windows=None, **settings):
    w = windows or Windows()
    did = types.SimpleNamespace(cleared=[], opened=[], apps=[], sounds=[])
    c = notify.NotificationCenter({**viewer.DEFAULT_SETTINGS, "notify_as": "windows", **settings}, {},
                                  perform=lambda u, yes: did.cleared.append((u, yes)), open_window=lambda: did.opened.append(1),
                                  toaster_factory=lambda: w, play_sound=lambda: did.sounds.append(1), open_app=did.apps.append)
    c.on_link("status", "connected")
    return c, w, did


def test_cards_stay_the_default():
    assert viewer.DEFAULT_SETTINGS["notify_as"] == "cards"
    c, w, _ = center(notify_as="cards")
    c.on_link("note", note(1))
    assert "1" in c.items and w.there["1"][1:] == (False, False)  # the card, and the silent copy as before


def test_a_message_is_one_windows_notification_and_no_card():
    c, w, _ = center(notify_list=False)  # (the copies' switch doesn't count here)
    c.on_link("note", note(1))
    assert c.cards() == [] and w.there["1"][1:] == (True, False)
    assert "Sam Example" in w.there["1"][0] and "Running late" in w.there["1"][0]


@pytest.mark.parametrize("category", ancs.CALLS)
def test_calls_are_cards_where_windows_takes_none(category):
    c, w, _ = center()  # (no way to show a call there: ``calls_factory``)
    c.on_link("note", note(7, cat=category, app="com.apple.mobilephone"))
    assert len(c.calls()) == 1 and w.there == {}


def test_without_message_text_only_the_kind_is_said():
    c, w, _ = center(notify_text=False)
    c.on_link("note", note(1))
    assert "Running late" not in w.there["1"][0] and "New message" in w.there["1"][0]
    c.on_link("note", note(1, event=ancs.MODIFIED, message="Now 20 minutes"))
    assert "20 minutes" not in w.there["1"][0]


def test_do_not_disturb_is_windows_own_business_and_no_sound_then():
    c, w, did = center(notify_sound=True)
    c.on_link("note", note(1), quiet="Do Not Disturb, only alarms")
    assert "1" in w.there and c.cards() == [] and did.sounds == []  # Windows puts it into its list without a banner
    c.on_link("note", note(2))
    assert did.sounds == [1]


def test_a_new_text_brings_no_second_banner():
    c, w, _ = center()
    c.on_link("note", note(1))
    c.on_link("note", note(1, event=ancs.MODIFIED, message="Now 20 minutes"))
    xml, banner, update = w.there["1"]
    assert "Now 20 minutes" in xml and banner and update


def test_gone_on_the_iphone_gone_from_windows():
    c, w, _ = center()
    for uid in (1, 2, 3):
        c.on_link("note", note(uid))
    for uid in (2, 1, 3):
        c.on_link("removed", uid)
    assert w.there == {} and c._banners == {} and c._listed == {}


def test_put_away_by_hand_clears_it_on_the_iphone_only_if_wanted():
    c, _, did = center()
    c.on_link("note", note(1))
    c.press("1", "dismissed")
    assert did.cleared == []
    c, _, did = center(notify_clear_phone=True)
    c.on_link("note", note(1))
    c.press("1", "dismissed")
    c.press("1", "dismissed")  # (only once)
    assert did.cleared == [(1, False)] and did.opened == [] and did.apps == []


def test_one_from_an_earlier_connection_clears_nothing():
    """The iPhone numbers its notifications anew for each connection: 1 may be another message by now."""
    c, _, did = center(notify_clear_phone=True)
    c.on_link("note", note(1))
    c.on_link("status", "searching")
    c.on_link("status", "connected")
    c.press("1", "dismissed")
    assert did.cleared == []


def test_a_click_opens_its_app():
    c, w, did = center()
    c.on_link("note", note(1))
    c.press("1", "open")
    assert did.opened == [1] and did.apps == ["net.whatsapp.WhatsApp"] and w.there == {}


@pytest.mark.parametrize("why", ["app", "front", "all"])
def test_what_shows_no_card_shows_no_windows_notification(why):
    c, w, _ = center(notify=why != "all", notify_front="hide")
    c.apps["net.whatsapp.WhatsApp"] = {"muted": why == "app"}
    c.on_link("note", note(1), front=why == "front")
    assert w.there == {} and c.cards() == []


def test_turned_off_in_windows_shows_nothing_and_settings_says_so():
    c, w, _ = center(Windows(off=True))
    c.on_link("note", note(1))
    assert w.there == {} and c.cards() == [] and c.windows_off()  # never a card unasked
    w.off = False
    c.on_link("note", note(2))  # turned on again: from the next one on
    assert "2" in w.there and not c.windows_off()
    c.settings["notify_as"] = "cards"
    w.off = True
    assert not c.windows_off()


def test_where_windows_has_none_it_is_a_card():
    c, _, _ = center(Windows(ok=False))
    c.on_link("note", note(1))
    assert "1" in c.items


def test_the_test_message_follows_the_setting_and_opens_nothing_on_the_iphone():
    c, w, did = center(notify_clear_phone=True)
    c.test_note()
    key = next(iter(w.there))
    assert c.cards() == []
    c.press(key, "open")
    c.test_note()
    c.press(next(iter(w.there)), "dismissed")
    assert did.opened == [1] and did.apps == [] and did.cleared == []


def rows(**info):
    return panel.page_rows("Notifications", {"notify_status": "Connected", "notify_state": "connected", "cards_key": "ok", **info})


def test_the_settings_rows():
    cards, windows, off = rows(notify_as="cards"), rows(notify_as="windows"), rows(notify_as="windows", notify_windows_off=True)
    for r in (cards, windows, off):
        assert [o[0] for o in next(x for x in r if x.key == "notify_as").options] == ["cards", "windows"]
        assert any(x.key == "notify_corner" for x in r)  # a call Windows doesn't show is a card
    assert [any(x.key == "notify_list" for x in r) for r in (cards, windows, off)] == [True, False, False]
    assert [any(x.key == "notify_windows" for x in r) for r in (cards, windows, off)] == [False, False, True]
    assert any(x.hint == panel.NOTIFY_WINDOWS_OFF for x in off)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("banner, update, silent", [(False, False, True), (True, False, False), (True, True, True)])
def test_what_windows_is_told(monkeypatch, banner, update, silent):
    import winrt.windows.data.xml.dom as dom
    import winrt.windows.ui.notifications as ui

    made, said = [], []

    class Toast:
        def __init__(self, doc):
            made.append(self)
            self.on = {}

        def __getattr__(self, name):
            if name.startswith("add_"):
                return lambda f: self.on.__setitem__(name[4:], f)
            raise AttributeError(name)

    monkeypatch.setattr(ui, "ToastNotification", Toast)
    monkeypatch.setattr(dom, "XmlDocument", lambda: types.SimpleNamespace(load_xml=lambda x: None))
    t = object.__new__(toasts.Toaster)
    t.on_action, t.ok, t._shown = lambda key, action: said.append((key, action)), True, {}
    t._notifier = types.SimpleNamespace(show=lambda n: None, setting=0)
    monkeypatch.setattr(t, "remove", lambda tag: None)
    assert t.add("5", "<toast/>", banner=banner, update=update) and made[0].suppress_popup is silent
    assert ("dismissed" in made[0].on) is banner
    if banner:
        for reason in (2, 1, 0):  # its time over, taken away by us, by hand
            made[0].on["dismissed"](None, types.SimpleNamespace(reason=reason))
        assert said == [("5", "went"), ("5", "went"), ("5", "dismissed")]
    assert not t.turned_off()
    t._notifier.setting = 1
    assert t.turned_off()
