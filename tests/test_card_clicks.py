"""A click on the notification cards never answers or declines a call by accident (v0.8.3, known issue #322): the press
and the release must be on the same button, and a call's buttons take no clicks for half a second after their place
changed, counted from the change itself (the cards' picture moves later than the click areas)."""

import ctypes
import os
import sys
import time

import pygame
import pytest

from phonyscreen import cardwin, notify
from tests.windowloop import mouse_goes_through

GUARD = cardwin.CALL_GUARD
CALLS = ("answer:call", "decline:call", "hangup:call")
W = round(notify.CARD_W)


@pytest.fixture
def pg():
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    pygame.display.set_mode((100, 100))
    yield
    pygame.quit()
    from phonyscreen import style

    style.reset()


def message(uid=1):
    """Three lines: a card tall enough that a call's buttons come up where it was."""
    return notify.Item(key=str(uid), kind="note", title="Someone", text="Are you there? " * 9,
                       app="Messages", app_id="com.apple.MobileSMS", uid=uid)


def call(kind="ringing"):
    return notify.Item(key=notify.CALL_KEY, kind=kind, title="Someone Else", started=time.time(), uid=9)


def cards(items, ui=1.0):
    return notify.render_card_list(items, ui)


def show(stack, items, now, ui=1.0, animate=True, area_h=None):
    stack.set(cards(items, ui), round(notify.CARD_GAP * ui), W * ui, now, animate, area_h=area_h)


def middle(stack, name):
    (x, y, w, h), _name = next(hit for hit in stack.hits() if hit[1] == name)
    return x + w // 2, y + h // 2


def points(stack, key, step=9):
    """A grid over the card, as it rests."""
    c = stack.card(key)
    return [(x, round(c.y_to) + y) for x in range(2, c.surf.get_width(), step) for y in range(2, c.h, step)]


# -- the half second --------------------------------------------------------------------------------
@pytest.mark.parametrize("animate", [True, False])
@pytest.mark.parametrize("area_h", [None, 900])
def test_call_buttons_wait_half_a_second_after_they_appear(pg, animate, area_h):
    st = cardwin.Stack()
    show(st, [call()], 10.0, animate=animate, area_h=area_h)
    for name in ("answer:call", "decline:call"):
        assert st.click_at(*middle(st, name), 10.4) is None
        assert st.click_at(*middle(st, name), 10.6) == name
    assert st.click_at(20, middle(st, "open:call")[1], 10.0) == "open:call"  # its free part answers nothing: no wait


@pytest.mark.parametrize("animate", [True, False])
def test_and_after_they_move(pg, animate):
    st = cardwin.Stack()  # bottom right: a message that arrives under the call moves it up
    show(st, [call()], 0.0, animate=animate, area_h=900)
    at = middle(st, "answer:call")
    assert st.click_at(*at, 5.0) == "answer:call"
    show(st, [call(), message()], 5.0, animate=animate, area_h=900)
    assert middle(st, "answer:call") != at
    assert st.click_at(*middle(st, "answer:call"), 5.4) is None
    assert st.click_at(*middle(st, "answer:call"), 5.6) == "answer:call"


@pytest.mark.parametrize("animate", [True, False])
def test_hang_up_waits_when_the_call_is_answered(pg, animate):
    st = cardwin.Stack()
    show(st, [call()], 0.0, animate=animate)
    show(st, [call("call")], 5.0, animate=animate)
    assert st.click_at(*middle(st, "hangup:call"), 5.4) is None
    assert st.click_at(*middle(st, "hangup:call"), 5.6) == "hangup:call"


def test_a_redraw_in_place_starts_no_new_wait(pg):
    st = cardwin.Stack()
    for i in range(20):  # the cards are drawn again on hover, and every second during a call
        show(st, [call()], i * 0.1)
    assert st.click_at(*middle(st, "answer:call"), 0.6) == "answer:call"


@pytest.mark.parametrize("ui", [1.0, 1.25, 1.5, 2.0])
@pytest.mark.parametrize("animate", [True, False])
@pytest.mark.parametrize("area_h", [None, 1800])
@pytest.mark.parametrize("notes", [1, 2])
def test_a_click_meant_for_a_message_through_the_whole_move(pg, ui, animate, area_h, notes):
    """A call arrives over messages: whatever is clicked where they were, at any moment of the move (a step every
    20 ms), never touches the call."""
    items = [message(1), notify.Item(key="2", kind="note", title="B", text="Hi", app="Mail", app_id="com.apple.mobilemail",
                                     uid=2)][:notes]
    st = cardwin.Stack()
    show(st, items, 0.0, ui, animate, area_h)
    places = [p for c in list(st.cards) for p in points(st, c.key, step=round(9 * ui))]
    t0 = 5.0
    show(st, [call(), *items], t0, ui, animate, area_h)
    under = {cardwin.hit_at(st.hits(), x, y) for x, y in places}
    if area_h is None:
        assert under & set(CALLS)  # without the wait, some of these clicks were a call's
    steps = 0
    t = t0
    while t < t0 + GUARD - 0.001:
        assert not {st.click_at(x, y, t) for x, y in places} & set(CALLS), f"{t - t0:.2f} s into the move"
        t += 0.02
        steps += 1
    assert steps == 25
    assert not st.busy(t0 + GUARD) or animate  # (a long glide may still be settling: the call itself is in place)
    y_call = [y for s, _x, y, _a in st.frame(t0 + GUARD) if s is st.card("call").surf]
    assert y_call and abs(y_call[0] - st.card("call").y_to) < 1  # the buttons are seen where they are clicked


# -- press and release, on the real window -------------------------------------------------------------
class Cards:
    """The real card window (off the cards' usual corner), its clicks sent as mouse messages."""

    def __init__(self):
        self.got = []
        # ("press" and "over" are the new cards' (0.9.0): what's held down, the pointer on them)
        self.win = cardwin.CardWindow(lambda kind, target: kind in ("press", "over") or self.got.append((kind, target)))
        assert self.win.start()
        mouse_goes_through(self.win.hwnd)
        self.win._tracking = True  # (else Windows says at once that the real pointer isn't on the cards)
        self.u = ctypes.WinDLL("user32")
        self.u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]

    def show(self, items, animate=False, area_h=None):
        """The cards, handed over and taken; the time just before."""
        t = time.perf_counter()
        self.win.show_cards(cards(items), 40, 40, 16, 10, animate=animate, area_h=area_h)
        end = time.time() + 5
        while time.time() < end and (self.win._cards is not None or self.win._frame is None):
            time.sleep(0.005)
        self.send(0, (0, 0))  # (a message is answered once the cards before it were)
        return t

    def send(self, msg, at):
        x, y = at
        y -= self.win._frame_top
        self.u.SendMessageW(self.win.hwnd, msg, 0, ((y & 0xFFFF) << 16) | (x & 0xFFFF))

    def at(self, name):
        return middle(self.win._stack, name)

    def click(self, down, up=None, move=True):
        """Press at ``down``, let go at ``up``: what was clicked."""
        n = len(self.got)
        self.send(cardwin.WM_LBUTTONDOWN, down)
        if move and up is not None:
            self.send(cardwin.WM_MOUSEMOVE, up)
        self.send(cardwin.WM_LBUTTONUP, up or down)
        return [t for kind, t in self.got[n:] if kind == "click"]


@pytest.fixture
def win(pg, monkeypatch):
    # the rules without the cards holding still under the pointer (0.9.0: tests/test_new_cards.py), which would keep
    # a call from ever coming up where the pointer is
    monkeypatch.setattr(cardwin.CardWindow, "_held", False)
    if sys.platform != "win32":
        pytest.skip("Windows only")
    w = Cards()
    yield w
    w.win.stop()


def settle():
    time.sleep(GUARD + 0.05)


def test_a_click_needs_press_and_release_on_the_same_button(win):
    win.show([call(), message()])
    settle()
    answer, decline = win.at("answer:call"), win.at("decline:call")
    name = (decline[0], 16)  # right above Decline, for the same reason
    note = (answer[0], win.at("open:app:com.apple.MobileSMS")[1])  # right below Answer (sideways it's a swipe)
    assert win.click(answer) == ["answer:call"]
    assert win.click(decline) == ["decline:call"]
    assert win.click(decline, (decline[0] + 9, decline[1] + 5)) == ["decline:call"]  # a hand that isn't still
    assert win.click(name) == ["open:call"]
    assert win.click(name, (name[0] + 5, 40)) == ["open:call"]  # both on the card's free part (further sideways: it folds)
    assert win.click(note) == ["open:app:com.apple.MobileSMS"]
    for down, up in ((decline, answer), (answer, decline), (name, decline), (decline, name),  # another button
                     (note, answer), (decline, note), (note, name),  # another card
                     (answer, (answer[0], 2000)), (answer, (-50, answer[1]))):  # off the cards
        assert win.click(down, up) == [], (down, up)
        assert win.click(down, up, move=False) == [], (down, up)


def test_a_release_without_a_press_does_nothing(win):
    win.show([call()])
    settle()
    win.send(cardwin.WM_LBUTTONUP, win.at("answer:call"))
    assert not [t for kind, t in win.got if kind == "click"]


def test_the_other_button_doesnt_light_up_while_one_is_held(win):
    win.show([call()])
    settle()
    answer, decline = win.at("answer:call"), win.at("decline:call")
    win.send(cardwin.WM_MOUSEMOVE, decline)
    win.send(cardwin.WM_LBUTTONDOWN, decline)
    win.got.clear()
    win.send(cardwin.WM_MOUSEMOVE, answer)
    assert win.got == [("hover", None)]
    win.send(cardwin.WM_MOUSEMOVE, decline)
    assert win.got[-1] == ("hover", "decline:call")  # back on it: it would act again
    win.send(cardwin.WM_MOUSEMOVE, answer)
    win.send(cardwin.WM_LBUTTONUP, answer)
    assert win.got[-1] == ("hover", "answer:call")  # let go: under the pointer again


def test_a_swipe_still_closes_a_message(win):
    win.show([call(), message()])
    settle()
    y = win.at("open:app:com.apple.MobileSMS")[1]
    win.send(cardwin.WM_LBUTTONDOWN, (60, y))
    for x in (90, 160, 260):
        win.send(cardwin.WM_MOUSEMOVE, (x, y))
    win.send(cardwin.WM_LBUTTONUP, (260, y))
    assert [t for kind, t in win.got if kind == "click"] == ["close:app:com.apple.MobileSMS"]


@pytest.mark.parametrize("animate", [True, False])
@pytest.mark.parametrize("area_h", [None, 700])
def test_a_call_that_arrives_between_press_and_release(win, animate, area_h):
    win.show([message()], area_h=area_h)
    c = win.win._stack.cards[0]
    spots = [(x, round(c.y_to) + y) for x in (60, 120, 200, 260) for y in range(3, c.h - 2, 6)]
    for at in spots[:: max(1, len(spots) // 6)]:
        win.show([message()], area_h=area_h)
        win.got.clear()
        win.send(cardwin.WM_LBUTTONDOWN, at)
        win.show([call(), message()], animate=animate, area_h=area_h)
        win.send(cardwin.WM_LBUTTONUP, at)
        assert not {t for kind, t in win.got if kind == "click"} & set(CALLS), at


@pytest.mark.parametrize("animate", [True, False])
def test_clicks_through_the_whole_move_on_the_real_window(win, animate):
    """The same as the grid above, in real time: a click every 20 ms where the message was."""
    win.show([message()])
    at = None
    win.show([call(), message()])
    for name in ("decline:call", "answer:call"):
        win.show([call(), message()])
        spot = win.at(name)
        win.show([message()])
        c = win.win._stack.cards[0]
        at = (spot[0], min(spot[1], c.h - 2))  # on the message, over where the button comes
        assert cardwin.hit_at(win.win._stack.hits(), *at).endswith(":app:com.apple.MobileSMS")  # (its Show all is there)
        t0 = win.show([call(), message()], animate=animate)
        assert cardwin.hit_at(win.win._stack.hits(), *at) == name
        clicks = 0
        while True:
            got = win.click(at)
            if time.perf_counter() - t0 >= GUARD:  # (this one may have been late enough to count)
                break
            assert got == [], f"{time.perf_counter() - t0:.2f} s"
            clicks += 1
            time.sleep(0.02)
        assert clicks >= 3
        settle()
        assert win.click(at) == [name]
