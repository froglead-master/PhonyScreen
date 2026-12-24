"""The notification cards by keyboard (roadmap 10c, item 1, PR 2): Win + Shift + K goes to them, arrows between cards, Tab to
the buttons, Enter, Delete, Esc back. A card never takes the focus by itself, and a redraw never loses it."""

import os
import sys
import time

import pygame
import pytest

from phonyscreen import cardlook, cardwin, notify, panel, style
from tests.test_new_cards import SCALES, center, note, ring, talk
from tests.windowloop import mouse_goes_through

GUARD = cardwin.CALL_GUARD
UP, DOWN, TAB, ENTER, DELETE, ESC = (cardwin.VK_UP, cardwin.VK_DOWN, cardwin.VK_TAB, cardwin.VK_RETURN, cardwin.VK_DELETE,
                                     cardwin.VK_ESCAPE)
LONG = "See you at six by the entrance, and bring the tickets with you please. " * 4
MAIL = "com.example.mail"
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


def draw(c, **more):
    return notify.render_card_list(c.cards(), 1.0, unfolded=c.unfolded, expanded=c.expanded, focus=c.focus, **more)


class Keys:
    """A stack of cards with the keyboard on it, and the notification center behind it, without a window."""

    def __init__(self, c, area_h=None):
        self.c, self.area_h, self.st, self.now = c, area_h, cardwin.Stack(), 100.0
        self.show(held=False)
        self.st.focus_first()

    def show(self, held=True, later=1.0):
        self.now += later
        self.st.set(draw(self.c), 10, 48, self.now, False, area_h=self.area_h, held=held, room=900)

    def act(self, name):
        action, _, key = name.partition(":")
        self.c.press(key, action)
        self.show()

    @property
    def at(self):
        return self.st.focus_ring()


# -- where it goes ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("area_h", [None, 800])
def test_it_starts_on_a_ringing_call_else_the_top_card_never_on_a_button(pg, area_h):
    c = center()
    c.on_link("note", note(1))
    c.on_link("note", note(2, "Example Post", app=MAIL))
    assert Keys(c, area_h).at == "card:" + c.cards()[1].stack  # the newest
    c.on_link("note", talk(3))
    c.on_link("note", ring(4, "Ilse Varga"))
    k = Keys(c, area_h)
    assert k.at == "card:call2" and k.st.focus_on is None
    assert Keys(center(), area_h).at is None


@pytest.mark.parametrize("area_h", [None, 800])
def test_the_arrows_go_from_card_to_card_and_stop_at_the_ends(pg, area_h):
    c = center()
    for uid, app in enumerate(("com.example.a", "com.example.b", "com.example.c"), 1):
        c.on_link("note", note(uid, app=app))
    k = Keys(c, area_h)
    order = [card.key for card in sorted(k.st.cards, key=lambda card: card.y_to)]
    seen = [k.st.focus]
    for _ in range(4):
        k.st.focus_move(1)
        seen.append(k.st.focus)
    assert seen == [*order, order[-1], order[-1]]
    k.st.focus_tab(1)
    k.st.focus_move(-1)
    assert k.at == f"card:{order[1]}"  # another card: the card, not its button


def tabs(k):
    out = []
    for _ in range(9):
        k.st.focus_tab(1)
        out.append((k.at or "").partition(":")[0])
        if out[-1] == "card":
            return out
    return out


def test_tab_goes_through_the_buttons_the_cross_last_and_back_to_the_card(pg):
    c = center()
    c.on_link("note", ring(1))
    k = Keys(c)
    assert tabs(k) == ["decline", "answer", "fold", "card"]
    k.st.focus_tab(-1)
    assert k.at == "fold:call"
    c.press("call", "fold")
    k.show()
    assert k.at == "card:fold:call" and tabs(k) == ["card"]
    c = center()
    c.on_link("note", talk(1))
    assert tabs(Keys(c)) == ["hangup", "fold", "card"]
    c = center()
    c.on_link("note", note(1))
    assert tabs(Keys(c)) == ["close", "card"]
    c.on_link("note", note(2, text=LONG))
    assert tabs(Keys(c)) == ["more", "all", "close", "card"]
    c.press(c.cards()[0].stack, "open")
    k = Keys(c)
    assert k.at.startswith("card:head:") and tabs(k) == ["collapse", "close", "card"]


# -- what the keys do ---------------------------------------------------------------------------------------------------
def test_enter_does_what_a_click_there_does(pg):
    c = center()
    c.on_link("note", note(1))
    stack = c.cards()[0].stack
    k = Keys(c)
    assert k.st.focus_enter(k.now + 9) == f"open:{stack}"
    k.st.focus_tab(1)
    assert k.st.focus_enter(k.now + 9) == f"close:{stack}"
    c = center()
    c.on_link("note", ring(1))
    k = Keys(c)
    assert k.st.focus_enter(k.now + 9) == "open:call"  # Enter on the card never answers
    k.st.focus_tab(1)
    assert k.st.focus_enter(k.now + 9) == "decline:call"
    k.act("fold:call")
    assert k.st.focus_enter(k.now + 9) == "unfold:call"


def test_a_calls_buttons_wait_half_a_second_for_enter_too(pg):
    c = center()
    c.on_link("note", ring(1))
    k = Keys(c)
    k.st.focus_tab(1)
    assert k.st.focus_enter(k.now + GUARD - 0.1) is None
    assert k.st.focus_enter(k.now + GUARD + 0.1) == "decline:call"


# -- the cards change ---------------------------------------------------------------------------------------------------
def test_a_new_picture_keeps_the_card_and_the_button(pg):
    c = center()
    c.on_link("note", talk(1))
    c.on_link("note", note(2))
    k = Keys(c)
    k.st.focus_tab(1)
    c.cards()[0].started -= 7  # the call's time
    k.show()
    assert k.at == "hangup:call"
    c.on_link("note", ring(3, "Ilse Varga"))  # another call: never the focus by itself
    c.on_link("note", note(4, "Example Post", app=MAIL))
    k.show()
    assert k.at == "hangup:call"


def test_a_call_that_folds_opens_or_is_answered_keeps_it(pg):
    c = center()
    c.on_link("note", note(9))
    c.on_link("note", ring(1))
    k = Keys(c)
    k.st.focus_tab(1)
    k.act("fold:call")
    assert k.at == "card:fold:call"
    k.act("unfold:call")
    assert k.at == "card:call"
    k.st.focus_tab(1)
    k.st.focus_tab(1)
    assert k.at == "answer:call"
    c.on_link("note", talk(2))
    k.show()
    assert k.at == "card:call"  # Answer is gone; Hang Up isn't taken in its place


def test_a_card_that_goes_leaves_it_to_the_next_one(pg):
    c = center()
    for uid, app in enumerate(("com.example.a", "com.example.b", "com.example.c"), 1):
        c.on_link("note", note(uid, app=app))
    k = Keys(c)
    first, second, third = [card.key for card in k.st.cards]
    k.st.focus_move(1)
    k.act(f"close:{second}")
    assert k.at == f"card:{third}"
    k.act(f"close:{third}")
    assert k.at == f"card:{first}"  # the last one: the one before
    k.act(f"close:{first}")
    assert k.at is None


def test_a_stack_unfolds_and_folds_around_it(pg):
    c = center()
    for uid in (1, 2, 3):
        c.on_link("note", note(uid))
    k = Keys(c)
    stack = k.st.focus
    k.act(k.st.focus_enter(k.now + 9))
    assert len(k.st.cards) == 4 and k.at == f"card:{stack}"  # still on the newest note
    k.st.focus_move(1)
    assert k.at == "card:2"
    k.act(k.st.close_target("2"))
    assert k.at == "card:1"  # the next note, not back to the top one
    k.act(f"collapse:{stack}")
    assert k.at == f"card:{stack}"


def test_a_swiped_card_leaves_it_too(pg):
    c = center()
    c.on_link("note", note(1, app="com.example.a"))
    c.on_link("note", note(2, app="com.example.b"))
    k = Keys(c)
    first, second = [card.key for card in k.st.cards]
    k.st.drag(first, 300)
    assert k.st.release(first, k.now, 0.0) and k.at == f"card:{second}"


# -- the ring -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ui", SCALES)
def test_the_ring_shows_on_every_stop_and_only_on_its_card(pg, ui):
    c = center()
    c.on_link("note", talk(1))
    c.press("call", "fold")
    c.on_link("note", ring(2, "Ilse Varga"))
    c.on_link("note", note(3, text=LONG))
    c.on_link("note", note(4, text=LONG))
    c.on_link("note", note(5, "Example Post", app=MAIL))
    c.on_link("note", note(6, "Example Post", app=MAIL))
    c.press(f"app:{MAIL}", "open")

    def pictures(focus=None):
        return {card[0]: (pygame.image.tobytes(card[1], "RGBA"), card[1].get_size(), card[2])
                for card in notify.render_card_list(c.cards(), ui, unfolded=c.unfolded, now_wall=1000.0, now=1000.0, focus=focus)}

    for it in c.calls():
        it.started = 990.0
    for it in c.cards():
        it.at = 990.0
    plain = pictures()
    st = cardwin.Stack()
    st.set(notify.render_card_list(c.cards(), ui, unfolded=c.unfolded, now_wall=1000.0, now=1000.0), 10, 48, 0.0, False)
    stops = [(key, name) for key in plain for name in (f"card:{key}", *st.buttons(key))]
    assert len({name for _k, name in stops}) == len(stops) > 14
    for key, name in stops:
        ringed = pictures(name)
        assert {k for k in plain if ringed[k][0] != plain[k][0]} == {key}, name
        assert ringed[key][1:] == plain[key][1:]  # nothing moves for it
    assert pictures() == plain


# -- on the real window, with the focus made up (a test must not take the owner's) --------------------------------------
class Desk:
    """Who has the focus: as Windows would have it, with the window that loses it told."""

    def __init__(self, monkeypatch, refuse=False):
        self.front, self.log, self.refuse, self.gone = 77, [], refuse, set()
        real = cardwin._dlls

        def dlls():
            u, g, k = real()
            u.GetForegroundWindow = lambda: self.front
            u.GetShellWindow = lambda: 11
            u.IsWindow = u.IsWindowVisible = lambda h: h not in self.gone
            u.SetFocus = lambda h: None
            u.TrackMouseEvent = lambda tme: 1  # (Windows knows the real mouse is elsewhere and would say it left)
            u.SetForegroundWindow = lambda h: self.choose(h, asked=True)
            return u, g, k

        monkeypatch.setattr(cardwin, "_dlls", dlls)
        self.cards = None

    def choose(self, hwnd, asked=False):
        if asked:
            self.log.append(hwnd)
            if self.refuse:
                return 0
        was, self.front = self.front, hwnd
        if self.cards is not None and was == self.cards.hwnd != hwnd:
            self.cards._send(self.cards.hwnd, cardwin.WM_KILLFOCUS, 0, 0)
        return 1


class Window:
    def __init__(self, c, desk):
        import ctypes

        self.c, self.desk, self.got, self.area_h = c, desk, [], None
        self.win = cardwin.CardWindow(self.event)
        assert self.win.start()
        mouse_goes_through(self.win.hwnd)
        u = ctypes.WinDLL("user32")
        u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
        self.win._send = self.send = u.SendMessageW
        desk.cards = self.win

    def event(self, kind, target):
        self.got.append((kind, target))
        if kind == "focus":
            self.c.set_focus(target)
        elif kind in ("hover", "over", "leave"):
            self.c.set_over(kind != "leave")

    def show(self, x=60):
        self.win.show_cards(draw(self.c), x, 60, 16, 10, animate=False, ui=1.0, room=900, area_h=self.area_h)
        self.settle()

    def settle(self):
        end = time.time() + 5
        while time.time() < end and self.win._cards is not None:
            time.sleep(0.002)
        self.send(self.win.hwnd, 0, 0, 0)  # (answered once the thread is done with what came before)

    def focus(self):
        """As the key: sent, not posted (``CardWindow.focus``), so that it's done when this returns."""
        self.send(self.win.hwnd, cardwin.WM_APP_FOCUS, 0, 0)

    def key(self, vk, repeat=False):
        n = len(self.got)
        self.send(self.win.hwnd, cardwin.WM_KEYDOWN, vk, cardwin.KEY_REPEAT if repeat else 0)
        return [t for k, t in self.got[n:] if k == "click"]

    def click(self, name):
        action, _, key = name.partition(":")
        self.c.press(key, action)
        self.show()


@pytest.fixture
def desk(monkeypatch):
    return Desk(monkeypatch)


@pytest.fixture
def window(pg, desk):
    made = []

    def make(c):
        made.append(Window(c, desk))
        return made[-1]

    yield make
    for w in made:
        w.win.stop()


@windows_only
def test_the_cards_never_take_the_focus_by_themselves(window, desk):
    c = center()
    w = window(c)
    w.focus()  # no cards: the key does nothing
    c.on_link("note", note(1))
    w.show()
    c.on_link("note", ring(2))
    w.show()
    assert desk.log == [] and desk.front == 77 and c.focus is None
    assert w.key(ENTER) == [] and w.key(DELETE) == []  # (keys only count while they have it)


@windows_only
def test_there_and_back(window, desk):
    c = center()
    c.on_link("note", note(1, app="com.example.a"))
    c.on_link("note", note(2, app="com.example.b"))
    w = window(c)
    w.show()
    w.focus()
    assert desk.front == w.win.hwnd and c.over and c.focus == "card:app:com.example.b"
    w.show()  # the ring's picture: a redraw
    assert c.focus == "card:app:com.example.b" and w.win._keys
    assert w.key(DOWN) == [] and c.focus == "card:app:com.example.a"
    assert w.key(TAB) == [] and c.focus == "close:app:com.example.a"
    assert w.key(TAB) == [] and w.key(ENTER) == ["open:app:com.example.a"]
    assert w.key(ENTER, repeat=True) == []  # held down: once
    assert w.key(DELETE) == ["close:app:com.example.a"] and w.key(DELETE, repeat=True) == []
    assert w.key(ESC) == []
    assert desk.front == 77 and c.focus is None and not c.over and not w.win._keys
    assert ("leave", None) in w.got
    assert w.key(ENTER) == []


@windows_only
def test_the_last_card_gives_it_back_but_not_when_enter_opened_it(window, desk):
    c = center()
    c.on_link("note", note(1))
    w = window(c)
    w.show()
    w.focus()
    (name,) = w.key(DELETE)
    w.click(name)
    assert c.cards() == [] and desk.front == 77 and c.focus is None
    c.on_link("note", note(2))
    w.show()
    w.focus()
    desk.log.clear()
    (name,) = w.key(ENTER)
    w.click(name)
    assert c.cards() == [] and desk.log == [] and not w.win._keys  # PhonyScreen's window comes forward instead


@windows_only
def test_the_key_from_another_thread(window, desk):
    c = center()
    c.on_link("note", note(1))
    w = window(c)
    w.show()
    w.win.focus()  # (as the viewer calls it)
    end = time.time() + 5
    while c.focus is None and time.time() < end:
        time.sleep(0.005)
    assert c.focus == "card:" + c.cards()[0].stack and desk.front == w.win.hwnd


@windows_only
def test_another_window_chosen_keeps_it(window, desk):
    c = center()
    c.on_link("note", note(1))
    w = window(c)
    w.show()
    w.focus()
    desk.log.clear()
    desk.choose(88)
    assert c.focus is None and not c.over and not w.win._keys
    c.on_link("note", note(2))
    w.show()
    assert desk.log == [] and desk.front == 88


@windows_only
def test_the_window_it_came_from_is_gone(window, desk):
    c = center()
    c.on_link("note", note(1))
    w = window(c)
    w.show()
    w.focus()
    desk.gone.add(77)
    w.key(ESC)
    assert desk.front == 11 and not w.win._keys  # the desktop: never stuck on the cards


@windows_only
def test_windows_refuses(window, desk):
    desk.refuse = True
    c = center()
    c.on_link("note", note(1))
    w = window(c)
    w.show()
    w.focus()
    assert desk.front == 77 and c.focus is None and not c.over and not w.win._keys


@windows_only
def test_nothing_moves_under_the_keyboard_and_the_pointer_leaving_doesnt_end_it(window, desk):
    c = center()
    c.on_link("note", note(1, app="com.example.a"))
    w = window(c)
    w.show()
    w.focus()
    c.on_link("note", note(2, app="com.example.b"))
    w.show()
    st = w.win._stack
    assert st.card("app:com.example.a").y_to == 0 < st.card("app:com.example.b").y_to  # it waits below
    w.send(w.win.hwnd, cardwin.WM_MOUSELEAVE, 0, 0)
    assert c.over and ("leave", None) not in w.got
    c.items["1"].expires = c.items["2"].expires = time.monotonic() - 1
    c.tick()
    assert len(c.cards()) == 2  # no card goes while the keyboard is on them
    w.key(ESC)
    left = [it.expires - time.monotonic() for it in c.cards()]
    assert all(notify.AFTER_SECONDS - 1 < s <= notify.AFTER_SECONDS for s in left)
    time.sleep(cardwin.RELEASE_SECONDS + 0.15)
    w.settle()
    assert w.win._stack.card("app:com.example.b").y_to == 0  # then the newest is on top again


@windows_only
def test_another_monitor_keeps_the_card(window, desk):
    c = center()
    c.on_link("note", note(1, app="com.example.a"))
    c.on_link("note", note(2, app="com.example.b"))
    w = window(c)
    w.show()
    w.focus()
    w.key(DOWN)
    w.key(TAB)
    w.show(x=400)
    assert c.focus == "close:app:com.example.a" and w.win._keys


# -- a card put away by hand: the others move up at once (owner 2026-12-23) -----------------------------------------------
APPS = ["com.example.a", "com.example.b", "com.example.c"]


def resting(w):
    return {card.key.rpartition(".")[2]: card.y_to for card in w.win._stack.cards}


def hit(w, name):
    (x, y, width, h), _n = next(r for r in w.win._stack.hits() if r[1] == name)
    return x + width // 2, y + h // 2


def mouse(w, msg, at):
    y = at[1] - w.win._frame_top
    w.send(w.win.hwnd, msg, 0, ((y & 0xFFFF) << 16) | (at[0] & 0xFFFF))


def put_away(w, key, how):
    """As a person does it; the viewer's answer (the card is gone from the next picture) included."""
    n = len(w.got)
    if how == "delete":
        w.focus()
        w.win._stack.focus = key
        w.key(DELETE)
    elif how == "cross":
        at = hit(w, f"close:{key}")
        for m in (cardwin.WM_MOUSEMOVE, cardwin.WM_LBUTTONDOWN, cardwin.WM_LBUTTONUP):
            mouse(w, m, at)
    else:
        x, y = 90, round(w.win._stack.card(key).y_to) + 12
        for m, dx in ((cardwin.WM_MOUSEMOVE, 0), (cardwin.WM_LBUTTONDOWN, 0), (cardwin.WM_MOUSEMOVE, 40),
                      (cardwin.WM_MOUSEMOVE, 200), (cardwin.WM_LBUTTONUP, 200)):
            mouse(w, m, (x + dx, y))
    (name,) = [t for k, t in w.got[n:] if k == "click"]
    assert name == f"close:{key}"
    w.click(name)


@windows_only
@pytest.mark.parametrize("bottom", [False, True], ids=["top right", "bottom right"])
@pytest.mark.parametrize("which", [0, 1, 2], ids=["first", "middle", "last"])
@pytest.mark.parametrize("how", ["delete", "cross", "swipe"])
def test_the_others_take_the_place_of_one_put_away(window, desk, how, which, bottom):
    c = center()
    for uid, app in enumerate(reversed(APPS), 1):
        c.on_link("note", note(uid, app=app))
    w = window(c)
    w.area_h = 900 if bottom else None
    w.show()
    y = resting(w)
    order = [k for _y, k in sorted((v, k) for k, v in y.items())]
    assert order == ["a", "b", "c"]
    put_away(w, "app:" + APPS[which], how)
    assert w.win._held  # the pointer or the keyboard is still on them
    left = [k for k in order if k != order[which]]
    places = [y[k] for k in (order[1:] if bottom else order[:-1])]  # (bottom right the stack stands on the taskbar)
    assert [resting(w)[k] for k in left] == places
    if how == "delete":
        assert c.focus == "card:app:com.example." + left[min(which, 1)]


@windows_only
@pytest.mark.parametrize("how", ["delete", "cross"])
def test_what_goes_or_comes_by_itself_still_holds_still(window, desk, how):
    c = center()
    for uid, app in enumerate(reversed(APPS), 1):
        c.on_link("note", note(uid, app=app))
    w = window(c)
    w.show()
    y = resting(w)
    if how == "delete":
        w.focus()
    else:
        mouse(w, cardwin.WM_MOUSEMOVE, (90, 20))
    c.on_link("removed", 2)  # cleared on the iPhone: its gap stays
    w.show()
    assert resting(w) == {"a": y["a"], "c": y["c"]}
    c.on_link("note", note(9, app="com.example.d"))  # a new one waits past the last
    w.show()
    assert resting(w)["d"] > y["c"] and resting(w)["a"] == y["a"]
    put_away(w, "app:com.example.a", how)  # only this one's place closes: the other gap stays
    step = y["b"] - y["a"]
    assert resting(w)["c"] == y["c"] - step


@windows_only
@pytest.mark.parametrize("kind", [ring, talk], ids=["ringing", "in a call"])
def test_a_double_click_on_a_cross_with_a_call_below(window, desk, kind):
    """The call moves up under the pointer: the second click does nothing to it for half a second."""
    c = center()
    c.on_link("note", note(1))
    w = window(c)
    w.show()
    mouse(w, cardwin.WM_MOUSEMOVE, (90, 20))
    c.on_link("note", kind(2))  # it waits below
    w.show()
    key, st = c.cards()[0].stack, w.win._stack
    call = next(card for card in st.cards if card.key == "call")
    assert call.y_to > 0
    at = hit(w, f"close:{key}")
    put_away(w, key, "cross")
    assert st.card("call").y_to == 0
    under = cardwin.hit_at(st.hits(), *at)
    assert under == "fold:call"  # its × is right there
    n = len(w.got)
    for m in (cardwin.WM_LBUTTONDOWN, cardwin.WM_LBUTTONUP):
        mouse(w, m, at)
    for name in (("answer:call", "decline:call") if kind is ring else ("hangup:call",)):
        for m in (cardwin.WM_LBUTTONDOWN, cardwin.WM_LBUTTONUP):
            mouse(w, m, hit(w, name))
    assert [t for k, t in w.got[n:] if k == "click"] == []
    time.sleep(GUARD + 0.05)
    for m in (cardwin.WM_LBUTTONDOWN, cardwin.WM_LBUTTONUP):
        mouse(w, m, at)
    assert [t for k, t in w.got[n:] if k == "click"] == ["fold:call"]


@windows_only
@pytest.mark.parametrize("how", ["delete", "cross", "swipe"])
def test_an_open_stacks_newest_note_put_away(window, desk, how):
    """The next note takes over the stack's own card: it shows, and the places below close up."""
    c = center()
    c.on_link("note", note(9, app="com.example.z"))
    for uid in (1, 2, 3):
        c.on_link("note", note(uid))
    stack = c.cards()[-1].stack
    c.press(stack, "open")
    w = window(c)
    w.show()
    st, n = w.win._stack, len(w.got)
    y = {card.key: card.y_to for card in st.cards}
    assert list(y) == [f"head:{stack}", stack, "2", "1", "app:com.example.z"]
    if how == "delete":
        w.focus()
        st.focus = stack
        w.key(DELETE)
    elif how == "cross":
        for m in (cardwin.WM_MOUSEMOVE, cardwin.WM_LBUTTONDOWN, cardwin.WM_LBUTTONUP):
            mouse(w, m, hit(w, "close:3"))
    else:
        for m, x in ((cardwin.WM_LBUTTONDOWN, 90), (cardwin.WM_MOUSEMOVE, 130), (cardwin.WM_MOUSEMOVE, 290),
                     (cardwin.WM_LBUTTONUP, 290)):
            mouse(w, m, (x, round(y[stack]) + 12))
        mouse(w, cardwin.WM_MOUSEMOVE, (90, round(y[stack]) + 12))
    assert [t for k, t in w.got[n:] if k == "click"] == ["close:3"]
    w.click("close:3")
    now = {card.key: card.y_to for card in st.cards}
    assert now == {f"head:{stack}": y[f"head:{stack}"], stack: y[stack], "1": y["2"], "app:com.example.z": y["1"]}
    assert any(name == "close:2" for _r, name in st.card(stack).hits)  # the next note, on its card


@windows_only
def test_a_call_folded_by_hand_lets_the_others_up(window, desk):
    c = center()
    c.on_link("note", note(1))
    c.on_link("note", ring(2))
    w = window(c)
    w.show()
    time.sleep(GUARD + 0.05)
    n = len(w.got)
    for m in (cardwin.WM_MOUSEMOVE, cardwin.WM_LBUTTONDOWN, cardwin.WM_LBUTTONUP):
        mouse(w, m, hit(w, "fold:call"))
    assert [t for k, t in w.got[n:] if k == "click"] == ["fold:call"]
    w.click("fold:call")
    st = w.win._stack
    small = st.card("fold:call")
    assert small.y_to == 0 and st.card(c.cards()[0].stack).y_to == small.h + 10


# -- the key and the settings -------------------------------------------------------------------------------------------
def test_settings_say_the_key_or_that_its_taken():
    def notes(state):
        return [r.hint for r in panel.page_rows("Notifications", {"cards_key": state}) if r.kind == "note"]

    assert "Win + Shift + K goes to the cards." in notes("ok")
    assert "Another program uses Win + Shift + K." in notes("taken")
    assert not any("Shift + K" in h for h in notes(""))


@windows_only
def test_the_key_reaches_the_cards_in_the_real_window_loop(monkeypatch, tmp_path):
    import gc

    from phonyscreen import viewer
    from tests.test_overlays import run_window
    from tests.windowloop import wait_until

    asked, drawn, windows = [], [], []

    class Cards:
        def __init__(self, on_event):
            self.on_event = on_event
            windows.append(self)

        def start(self):
            return True

        def stop(self):
            pass

        def hide(self):
            pass

        def focus(self):
            asked.append(True)

        def show_cards(self, cards, *_a, **_k):
            drawn.append([pygame.image.tobytes(card[1], "RGBA") for card in cards])

    monkeypatch.setattr(cardwin, "CardWindow", Cards)

    def script(_m):
        c = next(o for o in gc.get_objects() if isinstance(o, notify.NotificationCenter) and "size_mode" in (o.settings or {}))
        pygame.event.post(pygame.event.Event(viewer.TRAY_EVENT, action="cards"))  # no cards yet: nothing
        c.test_note()
        wait_until(lambda: drawn and drawn[-1], what="the card")
        assert asked == []
        plain = drawn[-1]
        pygame.event.post(pygame.event.Event(viewer.TRAY_EVENT, action="cards"))
        wait_until(lambda: asked, what="the key")
        windows[0].on_event("focus", f"card:app:{notify.TEST_APP}")
        wait_until(lambda: drawn[-1] and drawn[-1] != plain, what="the ring")
        assert c.focus is not None
        c.clear()

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True})
    assert asked == [True]


def test_the_cache_knows_the_focus(pg):
    c = center()
    c.on_link("note", note(1))
    a = draw(c)[0][1]
    assert draw(c)[0][1] is a  # the same picture, not drawn again
    c.set_focus("card:" + c.cards()[0].stack)
    assert c.changed and draw(c)[0][1] is not a
    assert cardlook._CACHE
