"""Windows Hello asks again by itself after 0x80098044 (known issue #341; the owner's rules, 2026-12-23): once, with the
prompt that has no window. None after a No or a cancel, none while the window is hidden, no second dialog over one that
may still be open, and nothing it answers shows the iPhone except a yes."""

import os
import threading
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import chrome, hello, viewer, winwindow  # noqa: E402
from tests.test_lab_smoke import H, W  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402
from tests.windowloop import wait_until  # noqa: E402

FAILS = "0x80098044"


class Windows:
    """Windows Hello for a real window loop: ``answers`` one by one, and its dialog on screen while it asks (``dialog``:
    "closes" with the answer, 0.4 s "later", "stays", or was "unseen"). ``asked`` = which prompt each request was."""

    def __init__(self, monkeypatch, answers, dialog="closes"):
        self.answers, self.dialog, self.asked, self.up = list(answers), dialog, [], False
        self.on_screen, self.at_answer, self.availability_asked = True, None, 0
        self.why = []  # what the log says made it ask
        monkeypatch.setenv("PHONYSCREEN_NO_HELLO_CHECK", "1")
        monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: self.on_screen)
        monkeypatch.setattr(hello, "verify", self.verify)
        monkeypatch.setattr(hello, "availability", self.availability)
        monkeypatch.setattr(hello, "dialog_open", lambda: self.up, raising=False)
        monkeypatch.setattr(hello, "DIALOG_CLOSE_WAIT", 0.3, raising=False)
        real, asked = hello.Asker.ask, self.asked

        def ask(asker, hwnd, windowless=False, about=""):
            asked.append("no window" if windowless else "window")
            self.why.append(about.split(", ")[0])
            real(asker, hwnd, windowless, about)

        monkeypatch.setattr(hello.Asker, "ask", ask)

    def availability(self):
        self.availability_asked += 1
        return "not_set_up"

    def verify(self, hwnd, message, cancel):
        assert not self.up, "a second dialog over one that is still open"
        self.up = self.dialog != "unseen"
        time.sleep(0.3)
        res = self.answers.pop(0)
        if self.at_answer is not None:
            self.at_answer()
        if self.dialog == "closes":
            self.up = False
        elif self.dialog == "later":
            threading.Timer(0.4, lambda: setattr(self, "up", False)).start()
        if res == FAILS:
            raise hello.HelloError("the async operation failed (0x80098044)", hello.INTERRUPTED_HR)
        if res == "error":
            raise hello.HelloError("no WinRT")
        return res


def click():
    c = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0).screen.center
    for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        pygame.event.post(pygame.event.Event(t, pos=c, button=1))


def play(monkeypatch, tmp_path, win, script=None, settle=1.2):
    """A window that opens with Windows Hello on: what the cover last said, None once the iPhone shows."""
    from tests.test_hello import _red_frame

    cover = {}
    real_draw = viewer.draw_hello

    def draw_hello(screen, y0, w, h, asking, note="", ui=1.0):
        cover["now"] = note
        real_draw(screen, y0, w, h, asking, note)

    monkeypatch.setattr(viewer, "draw_hello", draw_hello)

    def run(mirror):
        pygame.event.post(pygame.event.Event(getattr(pygame, "WINDOWFOCUSGAINED")))
        _red_frame(mirror)
        if script is None:
            wait_until(lambda: not win.answers, what="Windows Hello's answers")
        else:
            script(mirror)
        time.sleep(settle)  # the last answer arrives; anything asked by itself would be by now
        cover.clear()
        _red_frame(mirror)
        time.sleep(0.3)

    run_window(monkeypatch, tmp_path, run, cfg={"settings": {"hello": True}})
    return cover.get("now")


def test_it_asks_again_by_itself_and_a_yes_shows_the_iphone(monkeypatch, tmp_path):
    win = Windows(monkeypatch, [FAILS, "verified"])
    assert play(monkeypatch, tmp_path, win) is None
    assert win.asked == ["window", "no window"]
    assert win.why == ["start", "automatic retry"]  # (in the log)


def test_it_fails_twice_covered_until_a_click(monkeypatch, tmp_path):
    win = Windows(monkeypatch, [FAILS, FAILS, FAILS, "canceled"])

    def script(mirror):
        wait_until(lambda: len(win.asked) == 2, what="asked again by itself")
        time.sleep(1.5)
        assert len(win.asked) == 2  # never a second time by itself
        click()
        wait_until(lambda: len(win.asked) == 3, what="a click asks")

    assert play(monkeypatch, tmp_path, win, script) == hello.LOST_TWICE
    assert win.asked == ["window", "no window", "no window"]  # the click's own failure brings no other one either


@pytest.mark.parametrize("answer", ["canceled", "retries_exhausted", "busy", "error"])
def test_no_other_answer_asks_again(monkeypatch, tmp_path, answer):
    win = Windows(monkeypatch, [answer])
    assert play(monkeypatch, tmp_path, win) is not None
    assert win.asked == ["window"]


def test_a_no_to_the_second_prompt_ends_it(monkeypatch, tmp_path):
    win = Windows(monkeypatch, [FAILS, "canceled"])
    assert play(monkeypatch, tmp_path, win) == ""  # covered: "Click to show it with Windows Hello"
    assert win.asked == ["window", "no window"]


@pytest.mark.parametrize("answer", ["error", "not_set_up", "disabled_by_policy", "no_device", "busy", FAILS])
def test_only_a_yes_to_the_second_prompt_shows_the_iphone(monkeypatch, tmp_path, answer):
    """Also not by the older rules (Hello not set up; three errors in a row): those need an ask by the user."""
    win = Windows(monkeypatch, [FAILS, answer])
    assert play(monkeypatch, tmp_path, win) is not None
    assert win.asked == ["window", "no window"] and win.availability_asked == 0


def test_none_while_the_window_is_hidden(monkeypatch, tmp_path):
    win = Windows(monkeypatch, [FAILS, "verified"])
    win.at_answer = lambda: setattr(win, "on_screen", False)
    assert play(monkeypatch, tmp_path, win, lambda m: wait_until(lambda: len(win.answers) == 1, what="the answer")) \
        == hello.TRY_AGAIN
    assert win.asked == ["window"]


def test_none_after_windows_slept_or_locked_meanwhile(monkeypatch, tmp_path):
    win = Windows(monkeypatch, [FAILS, "verified"])
    win.at_answer = lambda: pygame.event.post(pygame.event.Event(viewer.SESSION_EVENT, change="suspend"))
    assert play(monkeypatch, tmp_path, win, lambda m: wait_until(lambda: len(win.answers) == 1, what="the answer")) \
        == hello.TRY_AGAIN
    assert win.asked == ["window"]


@pytest.mark.parametrize("dialog", ["stays", "unseen"])
def test_no_second_dialog_while_the_first_may_be_open(monkeypatch, tmp_path, dialog):
    """Still there, or never seen (so PhonyScreen can't tell whether it has closed)."""
    win = Windows(monkeypatch, [FAILS, "verified"], dialog)
    assert play(monkeypatch, tmp_path, win, lambda m: wait_until(lambda: len(win.answers) == 1, what="the answer")) \
        == hello.TRY_AGAIN
    assert win.asked == ["window"]


def test_a_dialog_that_closes_a_little_later_is_waited_for(monkeypatch, tmp_path):
    win = Windows(monkeypatch, [FAILS, "verified"], "later")
    monkeypatch.setattr(hello, "DIALOG_CLOSE_WAIT", 3.0, raising=False)
    assert play(monkeypatch, tmp_path, win) is None
    assert win.asked == ["window", "no window"]


def test_the_real_question_finds_no_dialog_now():
    """Windows is really asked; None only where it can't be."""
    assert hello.dialog_open() in ((True, False) if os.name == "nt" else (None,))
