"""Right-click = touch and hold at the pointer (R10, v0.6), or Home (the setting); middle-click Lock is opt-in."""
import time

import pygame

from phonyscreen import config, viewer
from tests import test_system_gestures as sg

window = sg.window  # the fixture


def click(post, pos, button, hold=0.05):
    post(pygame.MOUSEBUTTONDOWN, pos=pos, button=button, touch=False)
    time.sleep(hold)
    post(pygame.MOUSEBUTTONUP, pos=pos, button=button, touch=False)
    time.sleep(0.25)


def post(type_, **kw):
    pygame.event.post(pygame.event.Event(type_, **kw))


def test_right_click_is_touch_and_hold(window):
    w = window
    pos = (w["inside"][0], w["inside"][1] - 200)

    def script():
        w["mark"]("r0")
        click(post, pos, 3)  # a quick click: the finger still stays LONG_PRESS
        w["mark"]("r1")
        click(post, pos, 2)  # middle-click: off by default
        w["mark"]("m1")
        post(pygame.MOUSEBUTTONDOWN, pos=pos, button=3, touch=False)  # held and moved: a drag (move an icon)
        time.sleep(0.8)
        post(pygame.MOUSEMOTION, pos=(pos[0] + 30, pos[1]), rel=(30, 0), buttons=(0, 0, 1), touch=False)
        time.sleep(0.05)
        post(pygame.MOUSEBUTTONUP, pos=(pos[0] + 30, pos[1]), button=3, touch=False)
        time.sleep(0.25)
        w["mark"]("d1")

    w["run"](script)
    quick = w["between"]("r0", "r1")
    assert [e[2] for e in quick] == ["down", "up"] and all(e[0] == "touch" for e in quick)
    assert quick[1][5] - quick[0][5] >= viewer.LONG_PRESS - 1e-6  # lifted no sooner than a long press
    assert w["between"]("r1", "m1") == []  # middle-click sends nothing
    drag = w["between"]("m1", "d1")
    assert [e[2] for e in drag] == ["down", "move", "up"]
    assert drag[2][3] > drag[0][3]  # it moved right
    assert not any(e[0] in ("button", "app_switcher") for e in quick + drag)  # never Home


def test_right_click_home_and_middle_click_lock_as_settings(window, monkeypatch):
    monkeypatch.setattr(config, "load_config",
                        lambda: {"settings": {"right_click": "home", "middle_click_lock": True}})
    w = window
    pos = (w["inside"][0], w["inside"][1] - 200)

    def script():
        w["mark"]("a")
        click(post, pos, 3)
        w["mark"]("b")
        click(post, pos, 2)
        w["mark"]("c")

    w["run"](script)
    assert w["between"]("a", "b") == [("button", viewer.HOME_BUTTON)]
    assert w["between"]("b", "c") == [("button", viewer.vs._BTN_LOCK)]
