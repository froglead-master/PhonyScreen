"""Short messages and the recording sign (roadmap 10c, item 6a): one bubble with a mark, up long enough to be read, never
behind a card; and a recording stops with the sign's own button. Until 0.9.0 every line was a capsule of its own."""

import os
import re
import sys
import time
from pathlib import Path

import pygame
import pytest

from phonyscreen import shortmsg, style, viewer
from tests.test_failcard import SCALES, screens
from tests.test_overlays import run_window
from tests.windowloop import wait_until

SOUND = shortmsg.info("Recording without sound: Sound on this PC is off")
BACK = shortmsg.problem("PhonyScreen 0.9.1 didn't start, so 0.9.0 is back. Details in the log.")
SAVED = shortmsg.ok("Screenshot saved and copied")
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture
def pg():
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    pygame.display.set_mode((100, 100))
    style.reset()
    shortmsg._DRAWN.clear()
    yield
    pygame.quit()
    style.reset()
    shortmsg._DRAWN.clear()


# -- how long ----------------------------------------------------------------------------------------------------------
def test_long_enough_to_be_read():
    """3 s, and 1 s for every 20 letters, up to 8; a problem at least 6."""
    assert shortmsg.ok("Copied").seconds == pytest.approx(3.3)
    assert shortmsg.ok("x" * 40).seconds == 5 and shortmsg.info("x" * 500).seconds == 8
    assert shortmsg.problem("Couldn't open it").seconds == 6 and shortmsg.problem("x" * 90).seconds == 7.5
    assert shortmsg.info("Sending…", stay=600.0).seconds == 600


def test_every_message_in_the_window_says_which_kind_it_is():
    """No bare words any more: they'd have no mark and no time of their own."""
    code = Path(viewer.__file__).read_text(encoding="utf-8")
    assert not re.findall(r'box\["toast"\] = f?"', code) and not re.findall(r"\btoast(?:, redraw)? = \(+f?\"", code)
    said = re.findall(r"shortmsg\.(ok|info|problem)\((f?\"[^\"]*\")", code)
    assert len(said) > 25
    for kind, words in said:
        if re.search(r"Couldn't|failed", words):
            assert kind == "problem", words
        if re.search(r"\bsaved\b|Copied|Removed", words):
            assert kind == "ok", words


# -- how it's drawn ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ui", SCALES)
def test_one_bubble_inside_the_picture_at_every_size(pg, ui):
    for w, h in screens(ui):
        screen = pygame.Rect(40, 60, w, h)
        for m in (SOUND, BACK, SAVED):
            for mini in (False, True):
                sign, stop = shortmsg.sign(12, w, ui, mini)
                bubble = shortmsg.bubble(m, w, ui)
                at = shortmsg.places([sign.get_size(), bubble.get_size()], screen, [], ui)
                rects = [pygame.Rect(*p, *s.get_size()) for p, s in zip(at, (sign, bubble))]
                assert screen.contains(rects[0]) and rects[0].bottom <= rects[1].top, (w, h, ui)
                assert screen.contains(rects[1]) or h < w and h < 200 * ui, (w, h, ui, m.text, rects)
                assert sign.get_rect().contains(stop) and stop.w >= round(28 * ui) - 1


def test_no_word_is_broken(pg):
    for w, ui in ((207, 1.5), (138, 1.0), (276, 2.0), (302, 1.5), (402, 1.5)):
        for m in (SOUND, BACK, SAVED):
            drawn = []
            real = style.text
            try:
                style.text = lambda t, *a, **k: drawn.append(t) or real(t, *a, **k)
                shortmsg._DRAWN.clear()
                shortmsg.bubble(m, w, ui)
            finally:
                style.text = real
            assert " ".join(drawn) == m.text, (w, ui, drawn)


def test_done_and_a_problem_dont_look_the_same(pg):
    pictures = {kind: pygame.image.tobytes(shortmsg.bubble(shortmsg.Message("The same words", kind), 402, 1.5), "RGBA")
                for kind in ("ok", "info", "problem")}
    assert len(set(pictures.values())) == 3


def test_the_sign_keeps_its_place_from_second_to_second(pg):
    sizes = {(shortmsg.sign(s, 402, 1.5, False)[0].get_size(), tuple(shortmsg.sign(s, 402, 1.5, False)[1])) for s in range(60)}
    assert len(sizes) == 1


def test_only_the_time_in_mini_mode_and_on_a_narrow_phone(pg, monkeypatch):
    drawn = []
    real = style.text
    monkeypatch.setattr(style, "text", lambda t, *a, **k: drawn.append(t) or real(t, *a, **k))
    for w, mini, words in ((402, False, "Recording 1:15"), (402, True, "1:15"), (207, False, "1:15")):
        shortmsg._DRAWN.clear()
        drawn.clear()
        shortmsg.sign(75, w, 1.5, mini)
        assert drawn == [words]
    shortmsg._DRAWN.clear()
    drawn.clear()
    shortmsg.sign(3725, 402, 1.5, True)
    assert drawn == ["1:02:05"]


def test_never_behind_a_card(pg):
    screen = pygame.Rect(0, 0, 402, 874)
    size = [(300, 46)]
    top = shortmsg.places(size, screen, [], 1.5)[0][1]
    assert top < 100
    tips = pygame.Rect(18, 78, 366, 306)
    bottom = shortmsg.places(size, screen, [tips], 1.5)[0][1]
    assert bottom > tips.bottom and bottom + 46 <= 874 - 40
    drop = pygame.Rect(18, 600, 366, 230)
    assert shortmsg.places(size, screen, [drop], 1.5)[0][1] == top  # a card at the bottom: it stays at the top
    assert shortmsg.places(size, screen, [tips, drop], 1.5)[0][1] == top  # no free place: over the upper card


# -- in the real window ------------------------------------------------------------------------------------------------
class Recorder:
    seconds = 12.0

    def __init__(self, stopped):
        self.stopped = stopped

    def stop(self):
        self.stopped.append(True)
        return Path("Videos/x.mp4")


@windows_only
@pytest.mark.parametrize("touch", [False, True], ids=["mouse", "finger"])
@pytest.mark.parametrize("mini", [False, True], ids=["full size", "mini mode"])
def test_the_signs_button_stops_the_recording(monkeypatch, tmp_path, touch, mini):
    drawn, at, stopped = {}, {"pos": (0, 0)}, []
    real_sign, real_bubble, real_places = shortmsg.sign, shortmsg.bubble, shortmsg.places

    def sign(*a, **k):
        out = real_sign(*a, **k)
        drawn["stop"] = out[1]
        return out

    def bubble(m, *a):
        drawn["message"] = m
        return real_bubble(m, *a)

    def places(sizes, *a):
        out = real_places(sizes, *a)
        if out:
            drawn["at"] = out[0]
        return out

    monkeypatch.setattr(shortmsg, "sign", sign)
    monkeypatch.setattr(shortmsg, "bubble", bubble)
    monkeypatch.setattr(shortmsg, "places", places)
    monkeypatch.setattr(pygame.mouse, "get_pos", lambda: at["pos"])

    def send(kind, pos):
        if touch:
            size = pygame.display.get_surface().get_size()
            pygame.event.post(pygame.event.Event({"down": pygame.FINGERDOWN, "up": pygame.FINGERUP}[kind], touch_id=1, finger_id=4,
                                                 x=pos[0] / size[0], y=pos[1] / size[1], dx=0.0, dy=0.0))
        else:
            at["pos"] = pos
            pygame.event.post(pygame.event.Event({"down": pygame.MOUSEBUTTONDOWN, "up": pygame.MOUSEBUTTONUP}[kind], pos=pos,
                                                 button=1, touch=False))
        time.sleep(0.15)

    def script(m):
        m.recorder = Recorder(stopped)
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        wait_until(lambda: "stop" in drawn and "at" in drawn, what="the recording sign")
        time.sleep(0.3)
        n = len(m.posted)
        stop = drawn["stop"].move(drawn["at"]).center
        words = (drawn["at"][0] + 30, stop[1])
        send("down", words)  # its words do nothing
        send("up", words)
        send("down", stop)
        assert not stopped  # not before it's let go
        send("up", (stop[0], stop[1] + 150))  # slid off: nothing
        assert not stopped
        send("down", stop)
        send("up", stop)
        wait_until(lambda: stopped and m.recorder is None, what="the recording to stop")
        wait_until(lambda: drawn.get("message") == shortmsg.ok("Recording saved in Videos › PhonyScreen"), what="the message")
        assert not [e for _t, e in m.posted[n:] if e[0] == "touch"]  # nothing of it reached the iPhone

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True, "bar_note_shown": True, "mini": mini})
