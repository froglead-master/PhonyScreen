"""iPhone notifications and calls over Bluetooth (v0.4): the ANCS wire format, matching our replies on a
Data Source shared with Phone Link, what shows where in each look (owner 2026-12-10: Windows / Cards /
Mixed under About > Developer; the owner picked cards, with a silent copy in Windows' list), calls (Answer / Decline / Hang Up), the cards, Settings > Notifications."""

import struct
import time

import pygame
import pytest

from phonyscreen import ancs, cardlook, cardwin, launcher, notify, panel, style, toasts
from tests.windowloop import mouse_goes_through

TURKISH = "Örnek Kişi Çığ İçş"  # a made-up name with the letters fonts and rules get wrong: ç ş ğ ı İ ö


# -- the wire format -------------------------------------------------------------------------------
def test_notification_source_and_requests():
    assert ancs.parse_source(struct.pack("<BBBBI", 0, 2, 1, 3, 77)) == (0, 2, 1, 3, 77)
    assert ancs.parse_source(b"\x00\x01") is None
    req = ancs.note_request(77)
    assert req[:5] == struct.pack("<BI", 0, 77)
    # app id, then title / subtitle / message with their max lengths, date, action labels
    assert req[5:] == bytes([0, 1]) + struct.pack("<H", 64) + bytes([2]) + struct.pack("<H", 64) + bytes([3]) \
        + struct.pack("<H", 300) + bytes([5, 6, 7])
    assert ancs.app_request("com.x") == b"\x01com.x\x00\x00"
    assert ancs.action_request(77, True) == struct.pack("<BIB", 2, 77, 0)
    assert ancs.action_request(77, False) == struct.pack("<BIB", 2, 77, 1)


def reply(uid: int, values: dict[int, str], ids=None) -> bytes:
    out = bytearray(struct.pack("<BI", 0, uid))
    for aid in ids if ids is not None else [a for a, _ in ancs.NOTE_ATTRS]:
        v = values.get(aid, "").encode()
        out += struct.pack("<BH", aid, len(v)) + v
    return bytes(out)


def test_parser_finds_our_reply_between_phone_links():
    p = ancs.DataParser()
    assert p.feed(b"\x00\x01\x02 someone else's reply") == []  # nothing asked: not ours
    p.expect_note(5)
    theirs = reply(5, {0: "com.apple.MobileSMS", 1: "X"}, ids=[0, 1])  # Phone Link asked the same uid, fewer attributes
    ours = reply(5, {0: "com.apple.MobileSMS", 1: "Sam Example", 3: "Running late"})
    data = theirs + ours
    got = p.feed(data[:7]) + p.feed(data[7:30]) + p.feed(data[30:])  # in pieces, as the Data Source sends them
    assert len(got) == 1
    kind, uid, attrs = got[0]
    assert (kind, uid) == ("note", 5) and attrs[1] == "Sam Example" and attrs[3] == "Running late"
    assert not p.waiting and p.buf == bytearray()


def test_parser_app_names_and_timeouts():
    p = ancs.DataParser()
    p.expect_app("com.x")
    assert p.feed(b"\x01com.x\x00\x00" + struct.pack("<H", 5) + b"X App") == [("app", "com.x", {0: "X App"})]
    p.expect_note(9, now=100.0)
    assert p.expire(now=100.0 + ancs.REPLY_TIMEOUT + 1) == [("note", 9)]
    assert not p.waiting


def test_only_new_notifications_and_live_calls_are_asked_about():
    assert ancs.wanted(ancs.ADDED, 0, ancs.SOCIAL)
    assert not ancs.wanted(ancs.ADDED, ancs.F_PREEXISTING, ancs.SOCIAL)  # was there before we connected
    assert ancs.wanted(ancs.ADDED, ancs.F_PREEXISTING, ancs.INCOMING_CALL)  # ringing as we connect: show it
    assert not ancs.wanted(ancs.REMOVED, 0, ancs.SOCIAL)


# -- what shows where --------------------------------------------------------------------------------
class FakeToaster:
    def __init__(self, ok=True):
        self.ok = ok
        self.shown: dict[str, str] = {}
        self.removed: list[str] = []

    def turned_off(self):
        return False

    def add(self, tag, xml, banner=False, update=False):
        if self.ok:
            self.shown[tag] = xml
        return self.ok

    def remove(self, tag):
        self.removed.append(tag)
        self.shown.pop(tag, None)


def make(toaster_ok=True, **settings):
    s = {"notify": True, "notify_calls": True, "notify_text": True, "notify_sound": False, "notify_front": "show",
         "notify_clear_phone": False, "notify_list": True, **settings}
    performed, opened, saved, asked = [], [], [], []
    toaster = FakeToaster(toaster_ok)
    c = notify.NotificationCenter(s, {}, perform=lambda u, pos: performed.append((u, pos)),
                                  open_window=lambda: opened.append(True), save_apps=lambda a: saved.append(dict(a)),
                                  ask_app_name=asked.append, toaster_factory=lambda: toaster, play_sound=lambda: None)
    return c, toaster, performed, opened, saved, asked


def note(uid=1, cat=ancs.SOCIAL, flags=0, event=ancs.ADDED, app="net.whatsapp.WhatsApp", title="Sam Example",
         message="Running late", **kw):
    return ancs.Note(uid=uid, category=cat, flags=flags, event=event, app_id=app, title=title, message=message, **kw)


def test_notes_are_cards_with_a_copy_in_windows_list_calls_only_cards():
    c, toaster, *_ = make()
    c.on_link("note", note(1))
    c.on_link("note", note(2, cat=ancs.INCOMING_CALL, app="com.apple.mobilephone"))
    assert [it.key for it in c.cards()] == ["1", notify.CALL_KEY] and c.items[notify.CALL_KEY].kind == "ringing"
    assert list(toaster.shown) == ["1"]  # the call isn't copied
    assert "Sam Example" in toaster.shown["1"]


def test_list_copy_off_or_refused_still_shows_the_card():
    c, toaster, *_ = make(notify_list=False)
    c.on_link("note", note(1))
    assert "1" in c.items and toaster.shown == {}
    c, toaster, *_ = make(toaster_ok=False)
    c.on_link("note", note(1))
    assert "1" in c.items and toaster.shown == {}


def test_list_copy_stays_after_the_card_and_leaves_when_the_phone_clears_it():
    c, toaster, *_ = make()
    c.on_link("note", note(1))
    c.tick(time.monotonic() + notify.NOTE_SECONDS + 1)
    assert "1" not in c.items and "1" in toaster.shown  # the card went, the copy stays
    c.on_link("note", note(1, event=ancs.MODIFIED, message="Now 20 minutes"))
    assert "Now 20 minutes" in toaster.shown["1"]  # the copy follows a change
    c.on_link("removed", 1)
    assert "1" in toaster.removed and "1" not in toaster.shown
    c.on_link("note", note(2))
    c.press("2", "close")
    assert "2" in toaster.shown  # closing the card leaves the copy
    c.press("2", "open")  # a click on the copy in the list (or on a card) opens the window
    assert "2" in toaster.removed


def test_quiet_windows_gets_the_list_copy_but_no_card():
    c, toaster, *_ = make()
    c.on_link("note", note(5), quiet=True)
    assert "5" not in c.items and "5" in toaster.shown


def test_filters_settings_mute_front_quiet():
    c, _t, _p, _o, saved, asked = make()
    c.on_link("note", note(1, app="com.example.Bank"))
    assert "com.example.Bank" in c.apps and saved and asked == ["com.example.Bank"]  # learned, name asked once
    c.apps["com.example.Bank"]["muted"] = True
    c.on_link("note", note(2, app="com.example.Bank"))
    assert "2" not in c.items  # muted app
    c.on_link("note", note(3, flags=ancs.F_PREEXISTING))
    assert "3" not in c.items  # was on the phone before
    c.settings["notify_front"] = "hide"
    c.on_link("note", note(4), front=True)
    assert "4" not in c.items
    c.settings["notify_front"] = "show"
    c.on_link("note", note(5), quiet=True)
    assert "5" not in c.items  # Windows' Do Not Disturb: no card
    assert "2" not in _t.shown and "3" not in _t.shown and "4" not in _t.shown  # filtered: no list copy either
    c.settings["notify"] = False
    c.on_link("note", note(6))
    assert "6" not in c.items


def test_message_text_off_keeps_app_and_sender():
    c, *_ = make(notify_text=False)
    c.on_link("note", note(1))
    assert c.items["1"].title == "Sam Example" and c.items["1"].text == ""


def test_removed_on_the_phone_goes_here_too_and_modified_updates():
    c, toaster, *_ = make()
    c.on_link("note", note(1))
    c.on_link("removed", 1)
    assert "1" not in c.items and "1" in toaster.removed
    c2, *_ = make()
    c2.on_link("note", note(7))
    c2.on_link("note", note(7, event=ancs.MODIFIED, message="Now 20 minutes"))
    assert c2.items["7"].text == "Now 20 minutes"


def test_missed_calls_show_once():
    c, *_ = make()
    c.on_link("note", note(1, cat=ancs.MISSED_CALL, date="20261210T180400", app="com.apple.mobilephone"))
    c.on_link("note", note(2, cat=ancs.MISSED_CALL, date="20261210T180400", app="com.apple.mobilephone"))  # the burst
    assert "1" in c.items and "2" not in c.items
    assert c.items["1"].title == "Missed call" and c.items["1"].text == "Sam Example"


def missed(uid, who="Sam Example", date="20270102T130344", flags=0):
    return note(uid, cat=ancs.MISSED_CALL, title=who, date=date, app="com.apple.mobilephone", flags=flags)


def rings(c, uid, who="Sam Example"):
    c.on_link("note", note(uid, cat=ancs.INCOMING_CALL, title=who, app="com.apple.mobilephone"))


def missed_shown(c, toaster):
    """Everywhere on the PC: cards, and Windows' list or notifications."""
    return {it.key for it in c.items.values() if it.category == ancs.MISSED_CALL} | {k for k in toaster.shown}


def test_an_old_missed_call_is_never_announced_again(monkeypatch):
    """iOS sends its whole list again with each new missed call. Until 0.9.2 one was forgotten after 10 minutes."""
    c, toaster, *_ = make()
    c.on_link("note", missed(1))
    for h in range(1, 5):  # one more every hour, and the old ones with it under new uids
        now = time.time() + 3600 * h
        monkeypatch.setattr(notify.time, "time", lambda now=now: now)
        for k in range(h):
            c.on_link("note", missed(100 * h + k, date="20270102T130344" if k == 0 else f"20270102T{13 + k}0000"))
        c.on_link("note", missed(100 * h + 50, date=f"20270102T{13 + h}0000"))
        assert str(100 * h + 50) in missed_shown(c, toaster)
    assert missed_shown(c, toaster) <= {"1", "150", "250", "350", "450"}


@pytest.mark.parametrize("why", [{"notify": False}, {"notify_front": "hide"}])
def test_a_missed_call_that_didnt_show_isnt_announced_later(why):
    c, toaster, *_ = make(**why)
    c.on_link("note", missed(1), front=True)
    assert not missed_shown(c, toaster)
    c.settings.update(notify=True, notify_front="show")
    c.on_link("note", missed(2))  # with the next one
    c.on_link("note", missed(3, "Robin Example", "20270102T140000"))
    assert missed_shown(c, toaster) == {"3"}


def test_missed_calls_from_before_we_connected_are_known():
    """They come marked as old at the start, and as new ones with the next missed call."""
    assert ancs.wanted(ancs.ADDED, ancs.F_PREEXISTING, ancs.MISSED_CALL)
    c, toaster, *_ = make()
    c.on_link("note", missed(1, flags=ancs.F_PREEXISTING))
    assert not missed_shown(c, toaster)
    c.on_link("note", missed(2))
    c.on_link("note", missed(3, "Robin Example", "20270102T140000"))
    assert missed_shown(c, toaster) == {"3"}


def test_many_missed_calls_dont_pile_up():
    c, *_ = make(notify=False)
    for k in range(notify.MISSED_KEPT + 50):
        c.on_link("note", missed(k, date=f"2027{k:011d}"))
    assert len(c._missed) == notify.MISSED_KEPT


@pytest.mark.parametrize("who", ["Sam Example", ""])
@pytest.mark.parametrize("as_windows", [False, True])
def test_a_call_declined_here_isnt_a_missed_call(who, as_windows):
    """2 January 2027, a real call: 0.3 s after Decline iOS sent a missed call, twice."""
    c, toaster, performed, *_ = make(notify_as="windows" if as_windows else "cards")
    rings(c, 5, who)
    c.press(notify.CALL_KEY, "decline")
    assert performed == [(5, False)]
    c.on_link("removed", 5)
    c.on_link("note", missed(6, who))
    c.on_link("note", missed(7, who))  # the burst
    assert not missed_shown(c, toaster)
    c.on_link("note", missed(8, "Robin Example", "20270102T140000"))  # and not with the next one either
    c.on_link("note", missed(9, who))
    assert missed_shown(c, toaster) == {"8"}


def test_calls_not_declined_here_are_still_announced():
    for how in ("rang out", "x", "someone else's", "called again", "much later"):
        c, toaster, *_ = make()
        rings(c, 5)
        if how == "x":
            c.press(notify.CALL_KEY, "close")
        elif how != "rang out":
            c.press(notify.CALL_KEY, "decline")
        c.on_link("removed", 5)
        if how == "someone else's":
            c.on_link("note", missed(20, "Robin Example"))
        elif how == "called again":  # declined once; the next time nobody was there
            c.on_link("note", missed(6))
            assert not missed_shown(c, toaster)
            rings(c, 7)
            c.on_link("removed", 7)
            c.on_link("note", missed(8))
            c.on_link("note", missed(20, date="20270102T130420"))
        elif how == "much later":  # the declined one's own never came
            c._declined = {who: t - notify.DECLINED_WITHIN for who, t in c._declined.items()}
            c.on_link("note", missed(20))
        else:
            c.on_link("note", missed(20))
        assert missed_shown(c, toaster) == {"20"}, how


def test_a_declined_test_call_changes_nothing():
    c, toaster, *_ = make()
    c.test_call()
    c.press(next(it.key for it in c.calls()), "decline")
    assert not c._declined


def test_call_answer_then_hang_up():
    c, _t, performed, *_ = make()
    c.on_link("note", note(10, cat=ancs.INCOMING_CALL, app="com.apple.mobilephone", title="Sam Example"))
    c.press(notify.CALL_KEY, "answer")
    assert performed == [(10, True)] and c.items[notify.CALL_KEY].kind == "ringing"  # until the phone says so
    c.on_link("note", note(11, cat=ancs.ACTIVE_CALL, app="com.apple.mobilephone", title="Sam Example"))
    c.on_link("removed", 10)  # the ringing one goes after the ongoing one came
    call = c.items[notify.CALL_KEY]
    assert call.kind == "call" and call.uid == 11
    c.press(notify.CALL_KEY, "hangup")
    assert performed[-1] == (11, False) and notify.CALL_KEY not in c.items


def test_call_decline_and_calls_off():
    c, _t, performed, *_ = make()
    c.on_link("note", note(10, cat=ancs.INCOMING_CALL))
    c.press(notify.CALL_KEY, "decline")
    assert performed == [(10, False)] and notify.CALL_KEY not in c.items
    c.settings["notify_calls"] = False
    c.on_link("note", note(12, cat=ancs.INCOMING_CALL))
    assert notify.CALL_KEY not in c.items


def test_a_second_call_leaves_the_first_ones_card():
    """In 0.8.3 the second call took the first one's card: when it ended, the first call couldn't be hung up here."""
    c, _t, performed, *_ = make()
    call = lambda uid, cat, who: note(uid, cat=cat, app="com.apple.mobilephone", title=who, message="")  # noqa: E731
    c.on_link("note", call(10, ancs.INCOMING_CALL, "Mira Oslen"))
    c.on_link("note", call(11, ancs.ACTIVE_CALL, "Mira Oslen"))
    c.on_link("removed", 10)
    c.on_link("note", call(12, ancs.INCOMING_CALL, "Tobin Marsh"))
    assert {(i.title, i.kind) for i in c.cards()} == {("Mira Oslen", "call"), ("Tobin Marsh", "ringing")}
    first, second = (next(i.key for i in c.cards() if i.title == who) for who in ("Mira Oslen", "Tobin Marsh"))
    assert first != second
    c.on_link("removed", 12)  # it rang out, or was declined on the iPhone
    c.tick(time.monotonic() + notify.ENDED_SECONDS + 0.1)
    assert [i.title for i in c.cards()] == ["Mira Oslen"]
    c.press(first, "hangup")
    assert performed == [(11, False)] and c.cards() == []


def test_bluetooth_dropping_during_a_call_takes_its_card_away():
    """In 0.8.3 the card stayed for good, its time running on: the iPhone's "removed" never comes then."""
    for status in ("connecting", "not paired", "no bluetooth", "error"):
        c, _t, performed, *_ = make()
        c.on_link("status", "connected")
        c.on_link("note", note(5, message="Running late"))
        c.on_link("note", note(11, cat=ancs.ACTIVE_CALL, app="com.apple.mobilephone", title="Mira Oslen", message=""))
        c.on_link("note", note(12, cat=ancs.INCOMING_CALL, app="com.apple.mobilephone", title="Tobin Marsh", message=""))
        c.on_link("status", status)
        assert [i.kind for i in c.cards()] == ["note"], status  # (a message stays: it's still true)
        # still on when Bluetooth is back: the iPhone sends it again, and it can be hung up
        c.on_link("status", "connected")
        c.on_link("note", note(21, cat=ancs.ACTIVE_CALL, flags=ancs.F_PREEXISTING, app="com.apple.mobilephone",
                               title="Mira Oslen", message=""))
        call = next(i for i in c.cards() if i.kind == "call")
        c.press(call.key, "hangup")
        assert performed == [(21, False)]


def test_the_test_call_stays_when_bluetooth_drops():
    c, *_ = make()
    c.test_call()
    c.on_link("status", "connecting")
    assert [i.kind for i in c.cards()] == ["ringing"]


def test_each_of_two_calls_has_its_own_buttons():
    c, _t, performed, *_ = make()
    call = lambda uid, cat, who: note(uid, cat=cat, app="com.apple.mobilephone", title=who, message="")  # noqa: E731
    c.on_link("note", call(11, ancs.ACTIVE_CALL, "Mira Oslen"))
    c.on_link("note", call(12, ancs.INCOMING_CALL, "Tobin Marsh"))
    ringing = next(i.key for i in c.cards() if i.kind == "ringing")
    c.press(ringing, "answer")
    assert performed == [(12, True)]
    c.on_link("note", call(13, ancs.ACTIVE_CALL, "Tobin Marsh"))  # answered: its own card changes, not the first one
    assert {(i.title, i.kind, i.uid) for i in c.cards()} == {("Mira Oslen", "call", 11), ("Tobin Marsh", "call", 13)}
    c.press(ringing, "hangup")
    assert performed[-1] == (13, False) and [i.title for i in c.cards()] == ["Mira Oslen"]


def test_close_clears_on_the_phone_only_when_asked():
    c, _t, performed, opened, *_ = make()
    c.on_link("note", note(1))
    c.press("1", "close")
    assert performed == [] and "1" not in c.items
    c.settings["notify_clear_phone"] = True
    c.on_link("note", note(2))
    c.press("2", "close")
    assert performed == [(2, False)]
    c.on_link("note", note(3))
    c.press("3", "open")
    assert opened == [True] and "3" not in c.items


def test_cards_expire_but_not_under_the_pointer():
    c, *_ = make()
    c.on_link("note", note(1))
    t = time.monotonic() + notify.NOTE_SECONDS + 1
    c.set_hover("open:1")
    c.tick(t)
    assert "1" in c.items  # the pointer is on the cards
    c.set_hover(None)
    c.tick(t + 3)
    assert "1" not in c.items


def test_at_most_three_note_cards():
    c, *_ = make()
    for uid in range(1, 6):  # five apps: the three newest stay
        c.on_link("note", note(uid, app=f"com.app{uid}"))
    assert [it.key for it in c.cards()] == ["3", "4", "5"]


def test_notes_from_one_app_stack_on_one_card(pg):
    c, *_ = make()
    for uid in range(1, 6):
        c.on_link("note", note(uid))  # all WhatsApp
    c.on_link("note", note(9, app="com.apple.MobileSMS"))
    assert [k for k, _n in notify.stacks(c.cards())] == ["app:com.apple.MobileSMS", "app:net.whatsapp.WhatsApp"]
    assert [n.key for n in c.members("app:net.whatsapp.WhatsApp")] == ["5", "4", "3", "2", "1"]
    assert len({n.expires for n in c.members("app:net.whatsapp.WhatsApp")}) == 1  # up as long as its newest
    cards = notify.render_card_list(c.cards(), 1.0)
    assert [(k, top) for k, _s, _h, top, _o in cards] == [("app:com.apple.MobileSMS", "9"), ("app:net.whatsapp.WhatsApp", "5")]
    single, stacked = cards[0][1], cards[1][1]
    assert stacked.get_height() > single.get_height()  # the edges of the ones under it
    names = [n for _r, n in cards[1][2]]
    assert names == ["open:app:net.whatsapp.WhatsApp", "close:app:net.whatsapp.WhatsApp", "more:app:net.whatsapp.WhatsApp"]
    c.press("app:net.whatsapp.WhatsApp", "close")  # x (or a swipe): the whole stack
    assert [it.key for it in c.cards()] == ["9"]


def test_the_first_click_on_a_stack_unfolds_it(pg):
    """Owner 2026-12-12: "first press should unstack them, making all messages visible"."""
    opened = []
    c, *_ = make()
    c.open_app = opened.append
    for uid in range(1, 4):
        c.on_link("note", note(uid))
    stack = "app:net.whatsapp.WhatsApp"
    c.press(stack, "open")
    assert opened == [] and len(c.cards()) == 3 and stack in c.unfolded  # nothing opened: unfolded
    cards = notify.render_card_list(c.cards(), 1.0, unfolded=c.unfolded)
    assert [(k, o) for k, _s, _h, _t, o in cards] == [("head:" + stack, stack), (stack, ""), ("2", stack), ("1", stack)]
    assert {n for _r, n in cards[0][2]} == {"collapse:" + stack, "close:" + stack}  # Show less, Clear
    assert {n for _r, n in cards[1][2]} == {"open:3", "close:3"}  # each note on its own now
    c.press("2", "close")  # one note closed: the others stay unfolded
    assert [it.key for it in c.cards()] == ["1", "3"] and stack in c.unfolded
    c.press(stack, "collapse")  # Show less
    assert stack not in c.unfolded and len(notify.render_card_list(c.cards(), 1.0, unfolded=c.unfolded)) == 1
    c.press(stack, "open")
    c.press("3", "open")  # a note of an unfolded stack opens its app
    assert opened == ["net.whatsapp.WhatsApp"] and [it.key for it in c.cards()] == ["1"]
    c.tick()
    assert c.unfolded == set()  # one note left: nothing to unfold


def test_clear_on_an_unfolded_stack_clears_it_all():
    c, *_ = make()
    for uid in range(1, 4):
        c.on_link("note", note(uid))
    c.press("app:net.whatsapp.WhatsApp", "open")
    c.press("app:net.whatsapp.WhatsApp", "close")
    assert c.cards() == []


def test_an_unfolding_stack_comes_out_from_behind_and_folds_back():
    st = cardwin.Stack()
    head, top, n2, n1 = _Card(30), _Card(100), _Card(100), _Card(100)
    st.set([("app:x", top, [((0, 0, 300, 100), "open:app:x"), ((270, 0, 30, 30), "close:app:x")], "3")], 10, 316,
           now=0.0, animate=False)
    unfolded = [("head:app:x", head, [((200, 0, 30, 30), "close:app:x")], "3", "app:x"),
                ("app:x", top, [((270, 0, 30, 30), "close:3")], "3", ""),
                ("2", n2, [((270, 0, 30, 30), "close:2")], "2", "app:x"),
                ("1", n1, [((270, 0, 30, 30), "close:1")], "1", "app:x")]
    st.set(unfolded, 10, 316, now=1.0)
    first = {id(p): (x, y, a) for p, x, y, a in st.frame(1.0)}
    assert id(n1) not in first or (first[id(n1)][0] == 0 and first[id(n1)][2] < 0.2)  # behind its stack, clear
    mid = {id(p): (x, y) for p, x, y, _a in st.frame(1.1)}
    assert mid[id(n1)][0] == 0 and 40 < mid[id(n1)][1] < 40 + 220  # moving down, not sliding in from the edge
    rest = [(p, y) for p, _x, y, _a in st.frame(2.0)]
    assert sorted(y for _p, y in rest) == [0.0, 40.0, 150.0, 260.0]
    assert [p for p, *_ in st.frame(2.0)][-1] is head  # upper cards drawn over lower ones
    assert st.close_target("app:x") == "close:3" and st.swipeable_at(10, 50) == "app:x"
    st.set([("app:x", top, [((270, 0, 30, 30), "close:app:x")], "3", "")], 10, 316, now=3.0)  # Show less
    folding = {id(p): (x, y) for p, x, y, _a in st.frame(3.05)}
    assert folding[id(n1)][0] == 0 and folding[id(n1)][1] < 260  # back behind the stack, not out to the edge
    assert [p for p, *_ in st.frame(4.0)] == [top] and not st.busy(4.0)


def test_a_cleared_note_leaves_its_stack():
    c, *_ = make()
    for uid in range(1, 4):
        c.on_link("note", note(uid))
    c.on_link("removed", 3)  # cleared on the phone: the next one is on top
    assert [n.key for n in c.members("app:net.whatsapp.WhatsApp")] == ["2", "1"]


def test_test_buttons_never_reach_the_phone():
    c, _t, performed, *_ = make()
    c.test_note()
    c.test_call()
    c.press(notify.CALL_KEY, "answer")
    assert c.items[notify.CALL_KEY].kind == "call"
    c.press(notify.CALL_KEY, "hangup")
    assert notify.CALL_KEY not in c.items and performed == []


def test_app_names_from_the_phone_are_kept():
    c, _t, _p, _o, saved, _a = make()
    c.on_link("app", ("com.example.Bank", "My Bank"))
    assert c.apps["com.example.Bank"]["name"] == "My Bank" and saved
    assert notify.app_label("com.example.Bank", c.apps) == "My Bank"
    assert notify.app_label("com.apple.MobileSMS", {}) == "Messages"
    assert notify.app_label("com.unknown.SomeApp", {}) == "SomeApp"


# -- the pictures ----------------------------------------------------------------------------------
@pytest.fixture
def pg():
    from phonyscreen import style

    style.reset()  # fonts die with pygame.quit(): a second test that draws would crash on the old ones
    pygame.init()
    yield
    pygame.quit()
    style.reset()  # and don't leave dead fonts to the next test file


def test_cards_draw_with_their_buttons(pg):
    items = [notify.Item(key="call", kind="ringing", title="Sam Example"),
             notify.Item(key="1", kind="note", title="Sam Example", text="Running late " * 20, app="Messages")]
    surf, hits = notify.render_cards(items, 1.5)
    names = [n for _r, n in hits]
    assert {"decline:call", "answer:call", "open:app:Messages", "close:app:Messages"} <= set(names)
    assert surf.get_width() == round(344 * 1.5)
    for (x, y, w, h), _n in hits:
        assert 0 <= x and 0 <= y and x + w <= surf.get_width() and y + h <= surf.get_height()
    _s, hits = notify.render_cards([notify.Item(key="call", kind="call", title="Sam Example", started=time.time() - 75)], 1.0)
    assert "hangup:call" in [n for _r, n in hits]
    assert notify.render_cards([], 1.0) == (None, [])
    data = notify.premultiplied_bgra(surf)
    assert len(data) == surf.get_width() * surf.get_height() * 4


def test_card_window_hit_test():
    hits = [((0, 0, 100, 50), "open:1"), ((80, 0, 20, 20), "close:1")]
    assert cardwin.hit_at(hits, 90, 10) == "close:1"  # the later one is on top
    assert cardwin.hit_at(hits, 10, 10) == "open:1"
    assert cardwin.hit_at(hits, 10, 60) is None


# -- 2026-12-12 (owner's screenshots): emoji, a long link, the slide --------------------------------------
HEART = "\u2764\ufe0f"  # a WhatsApp reaction: heart + emoji presentation


def test_emoji_come_from_the_emoji_font(pg):
    if style.emoji_font(14) is None:
        pytest.skip("no Segoe UI Emoji here")
    assert style.runs(f"Reacted {HEART} to it") == (("Reacted ", False), (HEART, True), (" to it", False))
    assert style.runs(TURKISH + " \u2014 \u2026") == ((TURKISH + " \u2014 \u2026", False),)
    assert all(letter in TURKISH for letter in "çşğıİ")
    thumbs = "\U0001F44D\U0001F3FD"  # with its skin tone: one run
    assert style.runs("ok " + thumbs) == (("ok ", False), (thumbs, True))
    family = "\U0001F468\u200d\U0001F469\u200d\U0001F467"
    assert style.runs(family) == ((family, True),)
    img = style.text(f"a {HEART} b", 20, (255, 255, 255))
    colours = {tuple(img.get_at((x, y)))[:3] for x in range(img.get_width()) for y in range(img.get_height())
               if img.get_at((x, y)).a > 200}
    assert any(r > 150 and g < 90 and b < 90 for r, g, b in colours)  # the heart is red, not a white box
    assert img.get_width() == style.measure(f"a {HEART} b", 20)
    assert style.text("\ufe0f", 20, (255, 255, 255)).get_width() >= 1  # a stray selector alone draws as nothing


def test_long_words_wrap_inside_the_width(pg):
    link = "https://www.linkedin.com/jobs/view/4450375471234/?refId=abc&trackingId=xyz123"
    lines = style.wrap(link, 14, 200)
    assert len(lines) > 1 and "".join(lines) == link
    assert all(style.measure(line, 14) <= 200 for line in lines)
    assert lines[0].endswith("/")  # broken after a slash where there is one
    assert style.wrap("a " + "x" * 300, 14, 100)[0] == "a"
    assert style.ellipsize("x" * 300, 14, 100).endswith("\u2026") and style.measure(style.ellipsize("x" * 300, 14, 100), 14) <= 100


def test_card_text_stays_inside_the_card(pg):
    link = "https://www.linkedin.com/jobs/view/" + "4450375471234" * 6
    cards = notify.render_card_list([notify.Item(key="1", kind="note", title=(TURKISH + " ") * 5, text=link,
                                                 app="LinkedIn")], 1.5)
    (_key, surf, _hits, _top, _origin), = cards
    w = surf.get_width()
    # nothing drawn in the card's right padding (the text ran out of the bubble before)
    pad = round(14 * 1.5)
    for x in range(w - pad + 2, w - 3):
        for y in range(round(46 * 1.5), surf.get_height() - round(24 * 1.5)):  # (between the round corners)
            assert surf.get_at((x, y))[:3] == style.THEMES["dark"]["PILL"], (x, y)


class _Pic:
    def __init__(self, h):
        self.h = h

    def get_height(self):
        return self.h

    def get_width(self):
        return 344


def test_cards_slide_in_glide_and_slide_out():
    st = cardwin.Stack()
    a, b = _Pic(100), _Pic(60)
    st.set([("a", a, [((0, 0, 10, 10), "open:a")])], 10, 400, now=0.0)
    assert st.frame(0.0) == []  # still clear
    (pic, x, y, alpha), = st.frame(0.02)
    assert pic is a and x > 300 and y == 0 and alpha < 0.5  # at the edge, coming in
    assert st.busy(0.1)
    x_mid = st.frame(0.1)[0][1]
    assert 0 < x_mid < 400
    assert st.frame(1.0) == [(a, 0.0, 0.0, 1.0)] and not st.busy(1.0)
    st.set([("b", b, []), ("a", a, [((0, 0, 10, 10), "open:a")])], 10, 400, now=1.0)  # b on top: a glides down
    assert st.hits() == [((0, 70, 10, 10), "open:a")]  # where it will rest
    ya = [y for p, _x, y, _a in st.frame(1.1) if p is a][0]
    assert 0 < ya < 70
    assert sorted(((y, id(p)) for p, _x, y, _a in st.frame(2.0))) == sorted([(0.0, id(b)), (70.0, id(a))])
    st.set([("a", a, [])], 10, 400, now=2.0)  # b closed: slides out, a glides back up
    leaving = st.frame(2.1)[0]
    assert leaving[0] is b and 0 < leaving[1] < 400 and leaving[3] < 1.0
    assert [p for p, *_ in st.frame(3.0)] == [a] and not st.busy(3.0)
    st.set([], 10, 400, now=3.0)
    assert st.busy(3.1) and st.frame(5.0) == []


def test_cards_without_animation_jump():
    st = cardwin.Stack()
    a = _Pic(100)
    st.set([("a", a, [])], 10, 400, now=0.0, animate=False)
    assert st.frame(0.0) == [(a, 0.0, 0.0, 1.0)] and not st.busy(0.0)
    st.set([], 10, 400, now=0.0, animate=False)
    assert st.frame(0.0) == [] and not st.busy(0.0)


class _Card(_Pic):
    def get_width(self):
        return 300


def _swipe_stack():
    st = cardwin.Stack()
    note, call = _Card(100), _Card(80)
    st.set([("call", call, [((0, 0, 300, 80), "open:call"), ((10, 40, 100, 30), "hangup:call")]),
            ("n1", note, [((0, 0, 300, 100), "open:n1"), ((270, 0, 30, 30), "close:n1")])], 10, 316, now=0.0,
           animate=False)
    return st, note


def test_only_notes_can_be_swiped():
    st, _note = _swipe_stack()
    assert st.swipeable_at(50, 20) is None  # the call keeps its buttons
    assert st.swipeable_at(50, 120) == "n1"
    assert st.swipeable_at(50, 300) is None and st.swipeable_at(400, 120) is None


def test_a_swipe_past_a_third_goes_and_a_short_one_springs_back():
    st, note = _swipe_stack()
    st.drag("n1", 60)
    assert st.busy(0.0)  # frames follow the pointer
    x, _y, a = [(x, y, a) for p, x, y, a in st.frame(0.0) if p is note][0]
    assert x == 60 and 0.5 < a < 1.0  # under the pointer, fading a little
    assert not st.release("n1", 0.0, speed=100.0)  # 60 of 300 px, slow: back it goes
    xs = [[x for p, x, _y, _a in st.frame(t) if p is note][0] for t in (0.05, 0.1, 1.0)]
    assert 0 < xs[1] < xs[0] < 60 and xs[2] == 0
    st.drag("n1", 120)
    assert st.release("n1", 1.0, speed=0.0)  # 120 of 300 px: gone
    assert st.card("n1") is None and st.hits() == [((0, 0, 300, 80), "open:call"), ((10, 40, 100, 30), "hangup:call")]
    x_out = [x for p, x, _y, _a in st.frame(1.1) if p is note][0]
    assert 120 < x_out < 316  # slides on from where it was let go
    assert st.frame(2.0) == [(st.cards[0].surf, 0.0, 0.0, 1.0)]


def test_a_flick_goes_and_a_leftward_drag_resists():
    st, note = _swipe_stack()
    st.drag("n1", 30)
    assert st.release("n1", 0.0, speed=1200.0)  # short but quick
    st, note = _swipe_stack()
    st.drag("n1", -100)
    assert -100 < st.card("n1").drag < -10
    assert not st.release("n1", 0.0, speed=-900.0)


def test_a_swiped_card_isnt_brought_back_by_a_late_redraw():
    st, note = _swipe_stack()
    st.drag("n1", 200)
    assert st.release("n1", 0.0, speed=0.0)
    cards = [("call", st.cards[0].surf, []), ("n1", note, [((270, 0, 30, 30), "close:n1")])]
    st.set(cards, 10, 316, now=0.01)  # the window hadn't heard of the swipe yet
    assert st.card("n1") is None
    st.set(cards[:1], 10, 316, now=0.02)  # now it has
    st.set(cards, 10, 316, now=0.03)  # the same key later is a new notification again
    assert st.card("n1") is not None


def test_a_cut_off_swipe_springs_back():
    st, note = _swipe_stack()
    st.drag("n1", 200)
    st.cancel("n1", 0.0)
    assert st.card("n1") is not None and [x for p, x, _y, _a in st.frame(1.0) if p is note] == [0.0]


def test_a_note_joining_a_stack_nudges_its_card():
    st = cardwin.Stack()
    card = _Card(100)
    st.set([("app:x", card, [], "1")], 10, 400, now=0.0)
    st.set([("app:x", card, [], "1")], 10, 400, now=1.0)  # the same on top (hover, a redraw): still
    assert not st.busy(1.0)
    st.set([("app:x", card, [], "2")], 10, 400, now=2.0)  # a new note on the stack
    xs = [st.frame(2.0 + t)[0][1] for t in (0.0, 0.17, 0.5)]
    assert xs[0] == 0 and 0 < xs[1] <= cardwin.NUDGE * 400 + 0.01 and xs[2] == 0
    assert not st.busy(2.5)


def test_compose_cuts_what_slides_past_the_edge(pg):
    card = pygame.Surface((50, 20), pygame.SRCALPHA)
    card.fill((200, 0, 0, 255))
    out = cardwin.compose([(cardwin.premultiply(card), 30, 5, 0.5)], 60)
    assert out.get_size() == (60, 25)
    assert out.get_at((40, 10)) == pygame.Color(100, 0, 0, 128) or abs(out.get_at((40, 10)).a - 128) <= 1
    assert out.get_at((10, 10)).a == 0


def test_list_copy_xml_is_silent():
    xml = toasts.note_xml("7", "A & B <x>", "msg", "Messages")
    assert "A &amp; B &lt;x&gt;" in xml and '<audio silent="true"/>' in xml and 'launch="open:7"' in xml


# -- settings ----------------------------------------------------------------------------------------
def test_settings_page_and_developer_tests():
    from phonyscreen import viewer

    for key in ("notify", "notify_calls", "notify_text", "notify_sound", "notify_front", "notify_clear_phone",
                "notify_list"):
        assert key in viewer.DEFAULT_SETTINGS
    assert "Notifications" in panel.PAGES
    rows = panel.page_rows("Notifications", {"notify_status": "Connected",
                                             "notify_apps": (("a.b", "Bank", True), ("c.d", "Chat", False))})
    apps = {r.key: r.value for r in rows if r.key.startswith("notify_app:")}
    assert apps == {"notify_app:a.b": "off", "notify_app:c.d": "on"}
    assert not any(r.kind == "note" for r in rows)  # connected: no pairing hint
    rows = panel.page_rows("Notifications", {"notify_status": "Not paired", "notify_state": "not paired"})
    assert rows[1].kind == "note" and "Add device" in rows[1].hint  # what to do, right under the status
    assert "notify_bluetooth" in [r.key for r in rows]  # not paired: a way to pair
    assert not any("Phone Link" in r.hint for r in rows)
    rows = panel.page_rows("Notifications", {"notify_status": "Not reachable", "notify_state": "no notifications shared"})
    assert "Share System Notifications" in rows[1].hint and "Bluetooth on" in rows[1].hint
    for state, text in notify.STATUS_TEXT.items():
        assert len(text) <= 20, state  # fits beside "iPhone" in the narrowest panel
    rows = panel.page_rows("Notifications", {"notify_status": "Connected", "notify_phone_link": True})
    assert any("Phone Link" in r.hint for r in rows) and "notify_bluetooth" not in [r.key for r in rows]
    for status in ("not paired", "no notifications shared", "no bluetooth"):  # every NotReady status is said
        assert status in ancs.SETUP_STATUS and status in notify.STATUS_TEXT
    assert "notify" in launcher.setup_checks({}) and "notify" in launcher.setup_warnings()
    assert "notify_list" in [r.key for r in rows]
    about = panel.page_rows("About", {"version": "0.4.0", "open_folds": {"developer"}})  # (Developer is folded)
    keys = [r.key for r in about]
    assert "notify_style" not in keys and "notify_test" in keys and "notify_test_call" in keys
    assert "notify_text" in [r.key for r in panel.page_rows("Privacy", {})]  # message text: on Privacy (v0.7)


def test_cards_sit_top_right_newest_note_first(pg):
    assert notify.card_position((300, 200), (0, 0, 2304, 1440), 1.5) == (2304 - 300 - 24, 96)
    assert notify.card_position((300, 200), (0, 48, 1920, 1080), 1.0) == (1920 - 300 - 16, 48 + 64)  # taskbar on top
    assert notify.CARD_TOP >= 48  # a maximized window's close button (and tab rows) stay clear
    old = notify.Item(key="1", kind="note", title="Old", app="Messages")
    new = notify.Item(key="2", kind="note", title="New", app="Mail")
    _s, hits = notify.render_cards([old, new, notify.Item(key="call", kind="ringing", title="Sam Example")], 1.0)
    tops = {n: r[1] for r, n in hits if n.startswith("open:")}
    assert tops["open:call"] < tops["open:app:Mail"] < tops["open:app:Messages"]


def test_invisible_characters_dont_break_a_card(pg):
    """2026-12-11, phone test: WhatsApp's name on the iPhone starts with a left-to-right mark (U+200E); its
    cards never showed ("Text has zero width" while drawing the app's letter)."""
    assert ancs.clean("‎WhatsApp") == "WhatsApp"
    assert ancs.clean("Sam \U0001F468‍\U0001F469") == "Sam \U0001F468‍\U0001F469"  # emoji joiner kept
    note = ancs.note_from({ancs.A_APP: "net.whatsapp.WhatsApp", ancs.A_TITLE: "‎Sam", ancs.A_MESSAGE: "⁨hi⁩"},
                          5, ancs.SOCIAL, 0, ancs.ADDED)
    assert (note.title, note.message) == ("Sam", "hi")
    assert notify.app_label("net.whatsapp.WhatsApp", {"net.whatsapp.WhatsApp": {"name": "‎WhatsApp"}}) == "WhatsApp"
    surf, hits = notify.render_cards([notify.Item(key="1", kind="note", title="‎", text="‏", app="‎")], 1.5)
    assert surf is not None and hits
    from phonyscreen import style
    assert style.text("‎", 12, (255, 255, 255)).get_width() == 1


# -- the apps' icons and a click that opens the app (polish pass, 2026-12-11) -------------------------
class FakeIcons:
    def __init__(self, tmp_path):
        self.folder, self.wanted = tmp_path, []

    def want(self, app_id):
        self.wanted.append(app_id)

    def path(self, app_id):
        p = self.folder / f"{app_id}.png"
        return p if p.exists() else None

    def surface(self, app_id, px):
        return None


def make_with_icons(tmp_path, **settings):
    c, toaster, performed, opened, saved, asked = make(**settings)
    icons, launched = FakeIcons(tmp_path), []
    c.icons, c.open_app = icons, launched.append
    return c, toaster, icons, opened, launched


def test_icons_are_asked_for_and_shown_on_the_list_copy(tmp_path):
    c, toaster, icons, *_ = make_with_icons(tmp_path)
    c.on_link("note", note(1))
    c.on_link("note", note(2, cat=ancs.INCOMING_CALL, app="com.apple.mobilephone"))
    assert icons.wanted == ["net.whatsapp.WhatsApp"]  # (calls: no icon)
    assert "appLogoOverride" not in toaster.shown["1"]  # not there yet
    (tmp_path / "net.whatsapp.WhatsApp.png").write_bytes(b"png")
    c.changed = False
    c.icon_ready("net.whatsapp.WhatsApp")  # it arrived: the card redraws, the copy gets it
    assert c.changed and 'placement="appLogoOverride"' in toaster.shown["1"]
    assert (tmp_path / "net.whatsapp.WhatsApp.png").resolve().as_uri() in toaster.shown["1"]


def test_a_click_opens_the_app_on_the_phone(tmp_path):
    c, toaster, icons, opened, launched = make_with_icons(tmp_path)
    c.on_link("note", note(1))
    c.press("1", "open")  # the card
    assert opened and launched == ["net.whatsapp.WhatsApp"] and "1" not in c.items and "1" in toaster.removed
    c.on_link("note", note(2, app="com.apple.MobileSMS"))
    c.tick(time.monotonic() + notify.NOTE_SECONDS + 1)  # the card is gone, the copy stays in Windows' list
    c.press("2", "open")  # a click on the copy
    assert launched[-1] == "com.apple.MobileSMS"


def test_test_cards_and_calls_open_no_app(tmp_path):
    c, toaster, icons, opened, launched = make_with_icons(tmp_path)
    c.test_note()
    key = c.cards()[-1].key
    assert c.cards()[-1].app_id == notify.TEST_APP and icons.wanted == [notify.TEST_APP]  # its icon shows
    c.press(key, "open")
    c.on_link("note", note(3, cat=ancs.INCOMING_CALL, app="com.apple.mobilephone"))
    c.press(notify.CALL_KEY, "open")
    assert len(opened) == 2 and launched == []


def test_cards_draw_the_apps_icon(pg):
    import pygame as pg_

    red = pg_.Surface((57, 57), pg_.SRCALPHA)
    red.fill((255, 0, 0, 255))
    asked = []

    def icon(app_id, px):
        asked.append((app_id, px))
        return red if app_id == "com.x" else None

    pad = round(10 * 1.5)
    surf, _hits = notify.render_cards([notify.Item(key="1", kind="note", title="A", app="X", app_id="com.x")], 1.5, icon=icon)
    assert ("com.x", 54) in asked and tuple(surf.get_at((pad + 20, pad + 20)))[:3] == (255, 0, 0)  # the app's icon
    surf, _hits = notify.render_cards([notify.Item(key="2", kind="note", title="B", app="Y", app_id="com.y",
                                                   category=ancs.SOCIAL)], 1.5, icon=icon)
    tile = cardlook.CATEGORY_COLORS[ancs.SOCIAL]
    assert tuple(surf.get_at((pad + 4, pad + 28)))[:3] == tuple(tile[:3])  # no icon yet: the letter tile


# -- cards in the bottom-right corner (v0.6 R16) --------------------------------------------------------
def test_card_area_top_or_bottom_right():
    work = (0, 0, 1920, 1040)  # a 40 px taskbar below
    one = [("a", pygame.Surface((300, 200)), [], "a", "")]
    x, y, area, room = notify.card_area(one, work, 1.0)
    assert (x, y, area) == (1920 - 300 - 16, 64, None) and y + room == 1040 - 16  # top right, as before
    x, y, area, room = notify.card_area(one, work, 1.0, "bottom")
    assert (x, y) == (1920 - 300 - 16, 64) and y + area == 1040 - 16 and area == room  # its bottom above the taskbar
    assert notify.CORNERS == ("top", "bottom")


def test_a_bottom_stack_grows_upwards():
    st = cardwin.Stack()
    a, b = _Pic(100), _Pic(60)
    st.set([("a", a, [((0, 0, 10, 10), "open:a")])], 10, 400, now=0.0, area_h=500)
    assert st.frame(1.0) == [(a, 0.0, 400.0, 1.0)]  # at the bottom of the area
    st.set([("b", b, []), ("a", a, [((0, 0, 10, 10), "open:a")])], 10, 400, now=1.0, area_h=500)
    assert st.hits() == [((0, 400, 10, 10), "open:a")]  # a stays at the bottom, b comes in above it
    assert sorted((y, id(p)) for p, _x, y, _a in st.frame(2.0)) == sorted([(330.0, id(b)), (400.0, id(a))])
    st.set([("b", b, [])], 10, 400, now=2.0, area_h=500)  # a closed: b glides down into the corner
    yb = [y for p, _x, y, _a in st.frame(2.1) if p is b][0]
    assert 330 < yb < 440
    assert [(p, y) for p, _x, y, _a in st.frame(4.0)] == [(b, 440.0)]


def test_frames_are_cut_to_the_cards(pg):
    card = pygame.Surface((40, 30), pygame.SRCALPHA)
    card.fill((255, 255, 255, 255))
    surf, top = cardwin.compose_cropped([(cardwin.premultiply(card), 0, 400, 1.0)], 60)
    assert top == 400 and surf.get_size() == (60, 30)  # not a 430 px tall, mostly clear picture
    assert cardwin.compose_cropped([], 60) == (None, 0)


def test_card_window_clicks_in_the_bottom_corner(pg):
    """The real card window: cards at the bottom of a tall area, a click on one still finds it."""
    import ctypes
    import sys

    if sys.platform != "win32":
        pytest.skip("Windows only")
    got = []
    win = cardwin.CardWindow(lambda kind, target: got.append((kind, target)))
    assert win.start()
    mouse_goes_through(win.hwnd)
    try:
        card = pygame.Surface((200, 80), pygame.SRCALPHA)
        card.fill((40, 40, 44, 255))
        win.show_cards([("a", card, [((0, 0, 200, 80), "open:a")])], 100, 100, 16, 8, animate=False, area_h=600)
        deadline = time.time() + 3
        while time.time() < deadline and win._frame is None:
            time.sleep(0.02)
        _data, w, h, x, y = win._frame
        assert (x, y, h) == (100, 100 + 600 - 80, 80)  # the window is just the card, in the corner
        user32 = ctypes.WinDLL("user32")
        user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        lparam = (10 << 16) | 20  # (20, 10) in the window's own pixels
        user32.SendMessageW(win.hwnd, cardwin.WM_LBUTTONDOWN, 1, lparam)
        user32.SendMessageW(win.hwnd, cardwin.WM_LBUTTONUP, 0, lparam)
        assert ("click", "open:a") in got
    finally:
        win.stop()


def test_corner_setting_and_mobile_devices_button():
    rows = panel.page_rows("Notifications", {"notify_phone_link": True})
    seg = next(r for r in rows if r.key == "notify_corner")
    assert [k for k, *_ in seg.options] == ["top", "bottom"]
    assert any(r.kind == "button" and r.key == "notify_mobile_devices" for r in rows)
    assert not any(r.key == "notify_mobile_devices" for r in panel.page_rows("Notifications", {}))


def test_the_ringing_card_says_the_sound_stays_on_the_iphone(pg, monkeypatch):
    seen = []
    real = style.text
    monkeypatch.setattr(style, "text", lambda t, *a, **k: seen.append(t) or real(t, *a, **k))
    notify.render_card_list([notify.Item(key="call", kind="ringing", title="Sam Example")], 1.0)
    assert any(t.startswith("Incoming call") and "iPhone" in t for t in seen)
