"""The new cards (roadmap 10c, item 1): folded calls in every order the iPhone may report, cards that hold still under the
pointer, calls always in sight on a small screen, what a finger hits, times, hidden texts, people or apps."""

import ctypes
import itertools
import os
import sys
import time

import pygame
import pytest

from phonyscreen import ancs, cardlook, cardwin, notify, style
from tests.windowloop import mouse_goes_through

GUARD = cardwin.CALL_GUARD
SCALES = (1.0, 1.25, 1.5, 2.0)
TURKISH = "Örnek Kişi Çığ İçş"  # made up, with ç ş ğ ı İ ö
CHAT = "net.whatsapp.WhatsApp"
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture
def pg():
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    pygame.display.set_mode((100, 100))
    style.reset()
    cardlook._CACHE.clear()
    yield
    pygame.quit()
    style.reset()
    cardlook._CACHE.clear()


class Toaster:
    ok = True

    def __init__(self):
        self.xml = {}

    def add(self, tag, xml):
        self.xml[tag] = xml
        return True

    def remove(self, tag):
        self.xml.pop(tag, None)


def center(**settings):
    done, toaster = [], Toaster()
    c = notify.NotificationCenter({"notify": True, "notify_calls": True, "notify_text": True, "notify_list": True, **settings},
                                  {}, perform=lambda uid, yes: done.append((uid, yes)), toaster_factory=lambda: toaster,
                                  play_sound=lambda: None)
    c.on_link("status", "connected")
    c.done, c.copies = done, toaster.xml
    return c


def note(uid, title="Mira Oslen", text="See you at six.", app=CHAT, cat=ancs.SOCIAL, **kw):
    return ancs.Note(uid=uid, category=cat, flags=0, app_id=app, title=title, message=text, **kw)


def ring(uid, who="Mira Oslen", **kw):
    return note(uid, who, "", "com.apple.mobilephone", ancs.INCOMING_CALL, **kw)


def talk(uid, who="Mira Oslen", **kw):
    return note(uid, who, "", "com.apple.mobilephone", ancs.ACTIVE_CALL, **kw)


def state(c):
    return [(i.title, i.kind, i.folded) for i in c.cards()]


def later(c, seconds):
    c.tick(time.monotonic() + seconds)


# -- a call while its card is folded ------------------------------------------------------------------------------------
@pytest.mark.parametrize("folded", [False, True])
@pytest.mark.parametrize("order", ["the end first", "in a call first"])
def test_answered_on_the_iphone_it_stays_as_it_was_and_never_blinks(folded, order):
    c = center()
    c.on_link("note", ring(1))
    if folded:
        c.press("call", "fold")
    for step in ((("removed", 1), ("note", talk(2))) if order == "the end first" else (("note", talk(2)), ("removed", 1))):
        c.on_link(*step)
        later(c, 0.4)  # (the iPhone's two reports aren't at the same moment)
        assert len(c.cards()) == 1 and c.cards()[0].folded is folded
    later(c, 5)
    assert state(c) == [("Mira Oslen", "call", folded)] and c.cards()[0].key == "call"
    c.on_link("removed", 2)
    assert c.cards() == []  # it ended


@pytest.mark.parametrize("folded", [False, True])
def test_a_call_that_stops_ringing_goes_and_a_missed_one_shows(folded):
    c = center()
    c.on_link("note", ring(1))
    if folded:
        c.press("call", "fold")
    c.on_link("removed", 1)
    c.on_link("note", note(5, "Mira Oslen", "", "com.apple.mobilephone", ancs.MISSED_CALL, date="20261223T100000"))
    later(c, notify.ENDED_SECONDS + 0.1)
    assert [(i.kind, i.title, i.text) for i in c.cards()] == [("note", "Missed call", "Mira Oslen")]


def test_a_call_that_stopped_ringing_cant_be_answered_any_more(pg):
    c = center()
    c.on_link("note", ring(1))
    c.on_link("removed", 1)
    names = {n.partition(":")[0] for _r, n in notify.render_card_list(c.cards(), 1.0)[0][2]}
    assert not names & {"answer", "decline"}


def test_a_new_call_gets_a_whole_card_also_beside_a_folded_one():
    c = center()
    c.on_link("note", talk(1))
    c.press("call", "fold")
    c.on_link("note", ring(2, "Tobin Marsh"))
    assert set(state(c)) == {("Mira Oslen", "call", True), ("Tobin Marsh", "ringing", False)}
    c.on_link("removed", 2)
    later(c, 2)
    assert state(c) == [("Mira Oslen", "call", True)]


def test_bluetooth_drops_with_a_folded_call():
    c = center()
    c.on_link("note", ring(1))
    c.press("call", "fold")
    c.on_link("status", "connecting")
    assert c.cards() == []
    c.on_link("status", "connected")
    c.on_link("note", ring(7))
    assert state(c) == [("Mira Oslen", "ringing", False)]


def test_folding_never_reaches_the_iphone_and_opens_again():
    c = center()
    c.on_link("note", ring(1))
    c.press("call", "fold")
    c.press("call", "fold")
    c.press("call", "unfold")
    assert state(c) == [("Mira Oslen", "ringing", False)] and c.done == []


def test_every_order_of_two_calls_leaves_the_right_cards():
    """Two calls, their reports in any order each on its own: what's left is what's still on."""
    a = [("note", ring(1)), ("note", talk(2)), ("removed", 1)]
    b = [("note", ring(3, "Tobin Marsh")), ("removed", 3)]
    for places in itertools.combinations(range(5), 2):
        c, ia, ib = center(), iter(a), iter(b)
        for i in range(5):
            c.on_link(*next(ib if i in places else ia))
        later(c, 2)
        assert state(c) == [("Mira Oslen", "call", False)], places


# -- the two call rules -------------------------------------------------------------------------------------------------
class Shown:
    """A ``Stack`` following a centre, as the window does."""

    def __init__(self, c, ui=1.0, area_h=None, animate=True):
        self.c, self.ui, self.area_h, self.animate, self.st = c, ui, area_h, animate, cardwin.Stack()

    def set(self, now, held=False, room=None):
        cards = notify.render_card_list(self.c.cards(), self.ui, unfolded=self.c.unfolded, expanded=self.c.expanded)
        self.st.set(cards, round(10 * self.ui), 48 * self.ui, now, self.animate, area_h=self.area_h, held=held, room=room)

    def middle(self, name):
        (x, y, w, h), _n = next(hit for hit in self.st.hits() if hit[1] == name)
        return x + w // 2, y + h // 2

    def y(self, key):
        return self.st.card(key).y_to


@pytest.mark.parametrize("ui", SCALES)
@pytest.mark.parametrize("area_h", [None, 1400])
@pytest.mark.parametrize("held", [False, True])
@pytest.mark.parametrize("kind", [ring, talk])
def test_a_double_click_folds_or_opens_and_nothing_else(pg, ui, area_h, held, kind):
    """On × the second click must not open the capsule that comes up there, on the capsule not answer or decline."""
    c = center()
    c.on_link("note", kind(1))
    s = Shown(c, ui, area_h)
    s.set(0.0)
    for first, second in (("fold:call", "fold:call"), ("unfold:call", "unfold:call")):
        t = 10.0 if first == "fold:call" else 20.0
        x, y, w, h = next(r for r, n in s.st.hits() if n == first)
        for at in ((x + 1, y + 1), (x + w // 2, y + h // 2), (x + w - 2, y + h - 2)):
            assert s.st.click_at(*at, t) == first
        c.press("call", first.partition(":")[0])
        s.set(t + 0.01, held)
        for px in range(x, x + w, 4):
            for py in range(y, y + h, 4):
                for dt in (0.05, 0.2, 0.45):
                    got = s.st.click_at(px, py, t + dt)
                    assert got in (None, "open:call"), (got, px, py, dt)


def test_a_press_on_a_button_is_never_a_swipe_and_a_swipe_folds_a_call(pg):
    c = center()
    c.on_link("note", ring(1))
    c.on_link("note", note(2))
    s = Shown(c, animate=False)
    s.set(0.0)
    for name in ("decline:call", "answer:call", "fold:call", f"close:app:{CHAT}"):
        assert s.st.swipeable_at(*s.middle(name)) is None, name
    x, y = s.middle("decline:call")
    assert s.st.swipeable_at(x, 16) == "call" and s.st.close_target("call") == "fold:call"
    assert s.st.close_target(f"app:{CHAT}") == f"close:app:{CHAT}"


# -- nothing moves under the pointer ------------------------------------------------------------------------------------
@pytest.mark.parametrize("area_h", [None, 900])
def test_what_arrives_waits_past_the_last_card(pg, area_h):
    c = center()
    c.on_link("note", note(1))
    s = Shown(c, area_h=area_h)
    s.set(0.0, room=900)
    message = f"app:{CHAT}"
    y = s.y(message)
    c.on_link("note", ring(2))
    s.set(1.0, held=True, room=900)
    assert s.y(message) == y and (s.y("call") > y if area_h is None else s.y("call") < y)
    s.set(2.0, room=900)  # let go: the call goes to its place, on top
    assert s.y("call") < s.y(message)
    x, at = s.middle("answer:call")
    if area_h is None:  # (it moved: its buttons wait again)
        assert s.st.click_at(x, at, 2.4) is None and s.st.click_at(x, at, 2.6) == "answer:call"


@pytest.mark.parametrize("area_h", [None, 900])
def test_what_goes_leaves_its_gap(pg, area_h):
    c = center()
    for uid, app in ((1, "com.a.one"), (2, "com.a.two"), (3, "com.a.three")):
        c.on_link("note", note(uid, app=app))
    s = Shown(c, area_h=area_h)
    s.set(0.0, room=900)
    places = {k: s.y(f"app:com.a.{k}") for k in ("one", "two", "three")}
    c.on_link("removed", 2)
    s.set(1.0, held=True, room=900)
    assert (s.y("app:com.a.one"), s.y("app:com.a.three")) == (places["one"], places["three"])
    s.set(2.0, room=900)
    assert abs(s.y("app:com.a.one") - s.y("app:com.a.three")) < abs(places["one"] - places["three"])


def test_show_all_pushes_what_is_below_and_the_rest_stays(pg):
    c = center()
    c.on_link("note", note(1, app="com.a.one"))
    c.on_link("note", note(2, app="com.a.two", text="words and more words " * 12))
    s = Shown(c)
    s.set(0.0, room=900)
    top, below = s.y("app:com.a.two"), s.y("app:com.a.one")
    c.press("app:com.a.two", "all")
    s.set(1.0, held=True, room=900)
    assert s.y("app:com.a.two") == top and s.y("app:com.a.one") > below
    c.press("app:com.a.two", "all")
    s.set(2.0, held=True, room=900)
    assert s.y("app:com.a.one") > below  # (nothing slides back under the pointer)


def test_an_unfolding_stack_opens_downwards_while_held(pg):
    c = center()
    c.on_link("note", note(9, app="com.a.last"))
    for uid in (1, 2, 3):
        c.on_link("note", note(uid))
    s = Shown(c)
    s.set(0.0, room=2000)
    top = s.y(f"app:{CHAT}")
    c.press(f"app:{CHAT}", "more")
    s.set(1.0, held=True, room=2000)
    order = sorted((x.y_to, x.key) for x in s.st.cards)
    assert [k for _y, k in order] == [f"head:app:{CHAT}", f"app:{CHAT}", "2", "1", "app:com.a.last"] and order[0][0] == top
    for a, b in zip(order, order[1:]):
        assert b[0] >= a[0] + s.st.card(a[1]).h + 10


@pytest.mark.parametrize("area_h", [None, 900])
@pytest.mark.parametrize("swiped", [False, True])
def test_a_folded_call_takes_the_place_of_its_card(pg, area_h, swiped):
    c = center()
    c.on_link("note", note(1))
    c.on_link("note", ring(2))
    s = Shown(c, area_h=area_h)
    s.set(0.0, room=900)
    whole, message = s.st.card("call"), s.y(f"app:{CHAT}")
    top, bottom = whole.y_to, whole.y_to + whole.h
    if swiped:  # (the pointer lets it go to the right: it's out of the stack before the window hears of it)
        s.st.drag("call", 200)
        assert s.st.release("call", 1.0, 0.0)
    c.press("call", "fold")
    s.set(1.01, held=True, room=900)
    capsule = s.st.card("fold:call")
    assert (capsule.y_to == top if area_h is None else capsule.y_to + capsule.h == bottom)
    assert s.y(f"app:{CHAT}") == message
    s.set(3.0, room=900)
    c.press("call", "unfold")
    s.set(4.0, held=True, room=900)
    assert s.st.card("call") is not None


@pytest.mark.parametrize("area_h", [None, 420])
def test_a_call_that_wouldnt_fit_past_the_last_card_comes_at_once(pg, area_h):
    c = center()
    for uid, app in ((1, "com.a.one"), (2, "com.a.two"), (3, "com.a.three")):
        c.on_link("note", note(uid, app=app))
    s = Shown(c, area_h=area_h)
    s.set(0.0, room=420)
    c.on_link("note", ring(4))
    s.set(1.0, held=True, room=420)
    call = s.st.card("call")
    assert 0 <= call.y_to and call.y_to + call.h <= 420


# -- a small screen: calls always in sight ------------------------------------------------------------------------------
@pytest.mark.parametrize("corner", notify.CORNERS)
@pytest.mark.parametrize("screen", [(1366, 768), (1280, 720)])
@pytest.mark.parametrize("ui", [1.0, 1.5, 2.0])
@pytest.mark.parametrize("both_ring", [False, True], ids=["a call and one ringing", "two ringing"])
def test_two_calls_and_three_messages(pg, corner, screen, ui, both_ring):
    c = center()
    long = "Constantina Papadimitriou-Wellington"
    c.on_link("note", (ring if both_ring else talk)(1, long))
    c.on_link("note", ring(2, TURKISH + " " + long))
    for uid, app in ((3, "com.a.one"), (4, "com.a.two"), (5, "com.a.three")):
        c.on_link("note", note(uid, app=app, text="words and more words " * 12))
    work = (0, 0, screen[0], screen[1] - round(48 * ui))
    cards = notify.render_card_list(c.cards(), ui)
    gap = round(10 * ui)
    x, y, area_h, room = notify.card_area(cards, work, ui, corner)
    shown, waiting = cardlook.fit(cards, gap, room)
    st = cardwin.Stack()
    st.set(shown, gap, 48 * ui, 0.0, False, area_h=area_h, room=room)
    assert {"call", "call2"} <= {k.key for k in st.cards}
    for card in st.cards:  # every card shown is whole on the screen, the calls first of all
        assert work[1] <= y + card.y_to and y + card.y_to + card.h <= work[3], (card.key, corner, screen, ui)
    boxes = sorted((k.y_to, k.y_to + k.h) for k in st.cards)
    assert all(b[0] >= a[1] for a, b in zip(boxes, boxes[1:]))
    if ui == 2.0:
        assert waiting  # there isn't room for all the messages
    # the waiting ones' time runs only once they show
    c.shown((), {w[3] for w in waiting})
    later(c, 60)
    assert {i.key for i in c.cards() if i.kind == "note"} == {w[3] for w in waiting}
    c.shown((), ())
    later(c, notify.NOTE_SECONDS - 1)
    assert len([i for i in c.cards() if i.kind == "note"]) == len(waiting)
    later(c, notify.NOTE_SECONDS + 1)
    assert not [i for i in c.cards() if i.kind == "note"]


# -- fingers ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ui", SCALES)
def test_a_finger_gets_44_px_and_never_a_call_button_by_that(pg, ui):
    c = center()
    c.on_link("note", ring(1))
    for uid in (2, 3):
        c.on_link("note", note(uid, text="words and more words " * 12))
    s = Shown(c, ui, animate=False)
    s.set(0.0)
    touch = round(44 * ui)
    for name in ("fold:call", f"close:app:{CHAT}", f"all:app:{CHAT}"):
        x, y = s.middle(name)
        for dx, dy in ((0, 0), (0, touch // 2 - 2), (0, 2 - touch // 2), (touch // 2 - 2, 0)):
            assert cardwin.finger_hit(s.st.hits(), x + dx, y + dy, touch) == name, (name, dx, dy)
    (x, y, w, _h), _n = next(h for h in s.st.hits() if h[1] == "answer:call")
    assert cardwin.finger_hit(s.st.hits(), x + w // 2, y - 1, touch) == "open:call"  # just above Answer: not Answer
    (_x, fy, _w, fh), _n = next(h for h in s.st.hits() if h[1] == "fold:call")
    assert fy + fh / 2 + touch / 2 < y - 10 * ui  # × and Answer stay well apart


# -- text and pictures --------------------------------------------------------------------------------------------------
NAMES = ("Mira Oslen", TURKISH, "Constantina Papadimitriou-Wellington", "W" * 60, "\U0001F468‍\U0001F469 " + TURKISH,
         "+44 7700 900 123", "İ" * 30, "")


@pytest.mark.parametrize("ui", SCALES)
def test_words_stay_clear_of_the_buttons_and_the_edges(pg, ui):
    """Whatever the name and the text: nothing is drawn between the words and the button beside them, nor at the edge."""
    bg = style.THEMES["dark"]["PILL"]
    now = time.time()
    for who in NAMES:
        for item in (notify.Item("1", "note", who, "ğüşiöç " * 40, "Örnek Uygulama " * 4, CHAT, ancs.SOCIAL),
                     notify.Item("1", "note", who, "", "Örnek Uygulama " * 4, "com.a", ancs.EMAIL, hidden=True),
                     notify.Item("call", "ringing", who), notify.Item("call", "call", who, started=now - 36125)):
            two = [item] if item.kind != "note" else [notify.Item("0", "note", who, "x", item.app, item.app_id), item]
            (_k, s, hits, *_r), = notify.render_card_list(two, ui, now_wall=now)
            boxes = {n.partition(":")[0]: pygame.Rect(r) for r, n in hits}
            for name in ("fold", "close", "more", "hangup"):
                if name in boxes and not (name in ("fold", "close") and {"more", "hangup"} & set(boxes)):
                    b, x = boxes[name], boxes[name].x - round(3 * ui)
                    assert all(s.get_at((x, y))[:3] == bg for y in range(b.y, b.bottom)), (who, item.kind, name, ui)
            low = s.get_height() - round(30 * ui)
            edge = s.get_width() - round(5 * ui)
            assert all(s.get_at((edge, y))[:3] == bg for y in range(round(40 * ui), low)), (who, item.kind, ui)


@pytest.mark.parametrize("ui", SCALES)
def test_the_lines_that_say_what_is_going_on_are_never_cut(pg, ui, monkeypatch):
    """Measured in the font used: "Incoming call …" and the time in a call, also after ten hours."""
    drawn, real = [], style.text
    monkeypatch.setattr(style, "text", lambda s, *a, **k: (drawn.append(s), real(s, *a, **k))[1])
    now = time.time()
    for secs in (5, 3754, 36125):
        for who in NAMES:
            notify.render_card_list([notify.Item("call", "ringing", who), notify.Item("call2", "call", who, started=now - secs)],
                                    ui, now_wall=now)
        assert f"{cardlook.duration(secs)} · on iPhone" in drawn
    assert "Incoming call · sound on the iPhone" in drawn and "Hang Up" in drawn


def test_people_or_apps():
    yes = ("Mira Oslen", TURKISH, "Ada", "O’Example-Smith Jr.", "Weekend Hikers")  # (a group's name can look like one)
    no = ("EXAMPLEBANK", "ÖRNEKBANK", "+44 7700 900 123", "Chirp", "Chirp 24", "Mira: photo", "One two three four five", "", "...")
    assert all(cardlook.looks_like_a_name(t, "Chirp") for t in yes)
    assert not any(cardlook.looks_like_a_name(t, "Chirp") for t in no)
    assert cardlook.initials(TURKISH) == "Öİ" and cardlook.initials("+44 7700") == ""


def test_only_messaging_apps_get_initials(pg):
    asked = []

    def icon(app_id, px):
        asked.append((app_id, px))
        return None

    for app, who, size in ((CHAT, "Mira Oslen", cardlook.BADGE), ("com.a.shop", "Mira Oslen", cardlook.FACE),
                           (CHAT, "EXAMPLEBANK", cardlook.FACE)):
        asked.clear()
        notify.render_card_list([notify.Item("1", "note", who, "hi", "Chirp", app, ancs.SOCIAL)], 1.0, icon=icon)
        assert asked == [(app, size)]


@pytest.mark.parametrize("ui", SCALES)
@pytest.mark.parametrize("hidden", [False, True], ids=["with text", "text off"])
def test_the_badge_leaves_both_initials_whole(pg, ui, hidden, monkeypatch):
    """Owner 2026-12-23: the app's icon covered the second letter's foot, "MO" read as "MQ"."""
    real = cardlook._badge
    names = ("Mira Oslen", "Mina Wells", "Wim Woods", "Örnek Şahsiyet", "Çiçek Ğ", "İnci Işık", "Quinn Quill", "Gil Jay", "Ada")
    for who in names:
        item = notify.Item("1", "note", who, "" if hidden else "hi", "Chirp", CHAT, ancs.SOCIAL, hidden=hidden)
        pics = []
        for badge in (lambda *a: None, real):
            monkeypatch.setattr(cardlook, "_badge", badge)
            cardlook._CACHE.clear()
            pics.append(notify.render_card_list([item], ui)[0][1])
        plain, badged = pics
        face = pygame.Rect(round(10 * ui), round(8 * ui), round(36 * ui), round(36 * ui))
        ink = [(x, y) for x in range(face.x, face.right) for y in range(face.y, face.bottom)
               if plain.get_at((x, y)).g > cardlook.AVATAR[1] + 12]  # (the letters, their soft edges too)
        assert len(ink) > 20 * ui, who
        assert all(badged.get_at(at) == plain.get_at(at) for at in ink), (who, cardlook.initials(who), ui)
        r = face.w / 2 - ui
        assert all((x + 0.5 - face.centerx) ** 2 + (y + 0.5 - face.centery) ** 2 <= r * r for x, y in ink), (who, ui)
        h = badged.get_height()
        assert all(badged.get_at((x, h - 1)) == plain.get_at((x, h - 1)) for x in range(badged.get_width()))  # the edge stays


@pytest.mark.parametrize("ui", SCALES)
def test_a_folded_call_says_who_while_there_is_another(pg, ui, monkeypatch):
    drawn, real, now = [], style.text, time.time()
    monkeypatch.setattr(style, "text", lambda s, *a, **k: (drawn.append(s), real(s, *a, **k))[1])

    def capsule(who, secs, *others):
        drawn.clear()
        cardlook._CACHE.clear()
        call = notify.Item("call", "call", who, started=now - secs, folded=True)
        cards = {k: h for k, _s, h, *_r in notify.render_card_list([call, *others], ui, now_wall=now)}
        (x, _y, w, _h), _n = cards["fold:call"][0]
        return next(s for s in drawn if ":" in s), x, w

    ringing = notify.Item("call2", "ringing", "Tobin Marsh")
    assert capsule("Mira Oslen", 154)[0] == "02:34"  # alone: as it was
    words, _x, w = capsule("Mira Oslen", 154, ringing)
    assert words == "Mira Oslen · 02:34"
    assert capsule("Mira Oslen", 111, ringing)[2] == w  # (the same size from second to second)
    for who in NAMES[1:4]:
        words, x, w = capsule(who * 2, 36125, ringing)
        assert words.endswith(" · 10:02:05") and "…" in words and x >= 0 and w <= round(344 * ui), who
    message = notify.Item("1", "note", "Tobin Marsh", "hi", "Chirp", CHAT)
    assert capsule("Mira Oslen", 154, message)[0] == "02:34"  # a message isn't another call
    both = notify.Item("call2", "call", "Tobin Marsh", started=now - 5, folded=True)
    assert capsule("Mira Oslen", 154, both)[0] == "Mira Oslen · 02:34"


def test_a_calls_timer_redraws_its_card_alone(pg):
    c = center()
    c.on_link("note", talk(1))
    c.on_link("note", note(2))
    now = time.time()
    first = {k: s for k, s, *_r in notify.render_card_list(c.cards(), 1.0, now_wall=now + 5)}
    then = {k: s for k, s, *_r in notify.render_card_list(c.cards(), 1.0, now_wall=now + 6)}
    assert then["call"] is not first["call"] and then[f"app:{CHAT}"] is first[f"app:{CHAT}"]


# -- times, hidden texts, Do Not Disturb --------------------------------------------------------------------------------
def test_how_long_a_card_stays(pg):
    c = center()
    c.on_link("note", note(1, app="com.a.one"))
    c.on_link("note", note(2, app="com.a.two", text="words and more words " * 12))
    cut = set()
    notify.render_card_list(c.cards(), 1.0, cut=cut)
    assert cut == {"2"}
    c.shown(cut)
    later(c, 7.5)
    assert [i.key for i in c.cards()] == ["2"]  # its text is cut: longer
    c.set_over(True)
    later(c, 60)
    assert [i.key for i in c.cards()] == ["2"]  # under the pointer it stays
    c.set_over(False)
    for it in c.cards():
        it.expires = time.monotonic() + 0.1  # (it would have gone)
    c.set_over(True)
    c.set_over(False)
    later(c, notify.AFTER_SECONDS - 0.5)
    assert [i.key for i in c.cards()] == ["2"]  # and a little after
    later(c, notify.AFTER_SECONDS + 0.5)
    assert c.cards() == []


def test_the_time_moves_on(pg):
    assert [cardlook.ago(s) for s in (0, 59, 60, 125, 3599, 3600, 7300)] == ["now", "now", "1 min", "2 min", "59 min", "1 h", "2 h"]
    c = center()
    c.on_link("note", note(1))
    c.set_over(True)
    c.tick()
    assert not c.tick(time.monotonic() + 30) and c.tick(time.monotonic() + 61)  # drawn again as "1 min"


def test_text_off_shows_the_kind_also_on_the_silent_copy():
    c = center(notify_text=False)
    for uid, cat, words in ((1, ancs.SOCIAL, "New message"), (2, ancs.EMAIL, "New email"), (3, ancs.NEWS, "New notification")):
        c.on_link("note", note(uid, text="a secret", cat=cat, app=f"com.a.{uid}"))
        it = c.items[str(uid)]
        assert it.hidden and it.text == "" and cardlook.kind_words(cat) == words
        assert words in c.copies[str(uid)] and "secret" not in c.copies[str(uid)]
    c.on_link("note", note(1, text="another secret", app="com.a.1", event=ancs.MODIFIED))
    assert c.items["1"].text == "" and "secret" not in c.copies["1"]


def test_turning_text_off_clears_what_is_on_the_screen(pg):
    c = center()
    c.on_link("note", note(1, text="a secret"))
    c.on_link("note", ring(2))
    c.tick()
    c.settings["notify_text"] = False
    assert c.tick()
    assert c.items["1"].text == "" and c.items["1"].hidden and c.items["call"].title == "Mira Oslen"
    c.settings["notify_text"] = True
    c.tick()
    assert c.items["1"].text == ""  # (it isn't kept anywhere to bring back)


def test_do_not_disturb_calls_show_messages_dont():
    c = center()
    c.on_link("note", note(1), quiet=True)
    c.on_link("note", ring(2), quiet=True)
    assert [i.kind for i in c.cards()] == ["ringing"] and "1" in c.copies


# -- on the real window -------------------------------------------------------------------------------------------------
class Real:
    def __init__(self, c, ui=1.0):
        self.c, self.ui, self.got, self.took = c, ui, [], False
        self.win = cardwin.CardWindow(self.event)
        assert self.win.start()
        mouse_goes_through(self.win.hwnd)
        self.u = ctypes.WinDLL("user32")
        self.u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        self.u.GetForegroundWindow.restype = ctypes.c_void_p
        self.u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]

    def event(self, kind, target):
        self.got.append((kind, target))

    def show(self):
        cards = notify.render_card_list(self.c.cards(), self.ui, pressed=self.c.pressed)
        self.win.show_cards(cards, 60, 60, 16, 10, animate=False, ui=self.ui, room=900)
        end = time.time() + 5
        while time.time() < end and self.win._cards is not None:
            time.sleep(0.005)
        self.send(0, (0, 0))

    def send(self, msg, at):
        x, y = at
        y -= self.win._frame_top
        self.u.SendMessageW(self.win.hwnd, msg, 0, ((y & 0xFFFF) << 16) | (x & 0xFFFF))
        self.took = self.took or self.u.GetForegroundWindow() == self.win.hwnd

    def middle(self, name):
        (x, y, w, h), _n = next(hit for hit in self.win._stack.hits() if hit[1] == name)
        return x + w // 2, y + h // 2

    def click(self, at, *path):
        n = len(self.got)
        self.send(cardwin.WM_LBUTTONDOWN, at)
        for p in path:
            self.send(cardwin.WM_MOUSEMOVE, p)
        self.send(cardwin.WM_LBUTTONUP, path[-1] if path else at)
        return [t for k, t in self.got[n:] if k == "click"]


@windows_only
def test_folding_on_the_real_window_never_takes_the_focus(pg):
    c = center()
    c.on_link("note", ring(1))
    c.on_link("note", note(2))
    r = Real(c)
    try:
        r.show()
        assert r.u.GetWindowLongW(r.win.hwnd, -20) & 0x08000000  # WS_EX_NOACTIVATE
        assert r.u.SendMessageW(r.win.hwnd, cardwin.WM_MOUSEACTIVATE, 0, 0) == cardwin.MA_NOACTIVATE
        time.sleep(GUARD + 0.05)
        x, y = r.middle("decline:call")
        assert r.click((x, y), (x + 60, y), (x + 200, y)) == []  # sliding off Decline: no swipe, no click
        assert c.cards()[0].kind == "ringing" and r.win._stack.card("call").drag is None
        assert r.click((x, 16), (x + 60, 16), (x + 170, 16)) == ["fold:call"]  # a swipe from the free part folds
        c.press("call", "fold")
        r.show()
        assert r.win._stack.card("fold:call") is not None and r.win._stack.card("call") is None
        assert r.click(r.middle("unfold:call")) == []  # (its half second)
        time.sleep(GUARD + 0.05)
        assert r.click(r.middle("unfold:call")) == ["unfold:call"]
        c.press("call", "unfold")
        r.show()
        assert r.win._stack.card("call") is not None  # back, although it was swiped away before
        assert not r.took  # (someone at the PC may well choose another window meanwhile)
    finally:
        r.win.stop()


@windows_only
def test_a_pressed_button_says_so_and_lets_go(pg):
    c = center()
    c.on_link("note", ring(1))
    r = Real(c)
    try:
        r.show()
        time.sleep(GUARD + 0.05)
        at = r.middle("decline:call")
        r.click(at, (at[0], at[1] - 60))
        assert [t for k, t in r.got if k == "press"] == ["decline:call", None]
        assert not [t for k, t in r.got if k == "click"]
    finally:
        r.win.stop()
    was = pygame.image.tobytes(notify.render_card_list(c.cards(), 1.0)[0][1], "RGBA")
    c.set_pressed("decline:call")
    assert pygame.image.tobytes(notify.render_card_list(c.cards(), 1.0, pressed=c.pressed)[0][1], "RGBA") != was


# -- in the real window loop --------------------------------------------------------------------------------------------
@windows_only
def test_the_window_shows_folds_and_opens_a_call(monkeypatch, tmp_path):
    """The viewer's own wiring: a made-up call and message, their clicks coming back from the card window."""
    import gc

    from tests.test_overlays import run_window
    from tests.windowloop import wait_until

    sent, windows = [], []

    class Window:
        def __init__(self, on_event):
            self.on_event = on_event
            windows.append(self)

        def start(self):
            return True

        def stop(self):
            pass

        def hide(self):
            pass

        def show_cards(self, cards, x, y, slide_room, gap, animate=True, area_h=None, ui=1.0, room=None):
            sent.append(([k for k, *_r in cards], room))

    monkeypatch.setattr(cardwin, "CardWindow", Window)

    def script(_m):
        c = next(o for o in gc.get_objects() if isinstance(o, notify.NotificationCenter) and o.settings is not None
                 and "size_mode" in o.settings)
        c.test_call()
        c.test_note()
        wait_until(lambda: sent and len(sent[-1][0]) == 2, what="both cards")
        assert sent[-1][0][0] == "call" and sent[-1][1] > 200
        on = windows[0].on_event
        on("over", None)
        on("click", "fold:call")
        wait_until(lambda: "fold:call" in sent[-1][0], what="the folded call")
        assert c.over
        on("leave", None)
        on("click", "unfold:call")
        wait_until(lambda: "call" in sent[-1][0] and not c.over, what="the call's card")
        c.clear()

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True})
    assert windows and sent[-1][0] == []
