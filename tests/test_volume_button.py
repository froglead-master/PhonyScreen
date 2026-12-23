"""The bar's Volume button and its slider (roadmap 10e, owner 2026-12-23: the slider under the button, with five changes)."""

import asyncio
import sys
import time

import pygame
import pytest

import tests.test_overlays as overlays_test
from phonyscreen import chrome, inputs, mirror as mirrormod, models, pillfade, sizing, style, viewer, volume, winwindow
from tests.test_overlays import run_window
from tests.windowloop import wait_until

SCALES = (1.0, 1.25, 1.5, 1.75, 2.0, 2.5)
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture(autouse=True)
def origin():
    before = inputs.phone_origin_y()
    yield
    inputs.set_phone_origin_y(before)


@pytest.fixture
def fonts():
    pygame.init()
    style.reset()
    yield
    pygame.quit()
    style.reset()


# -- the state, without a window ---------------------------------------------------------------------------------------
def test_holding_and_moving_starts_from_the_volume_as_it_is():
    """Owner's change 1: in the mockup 20 % became the pointer's place on the track."""
    v = volume.Volume(0.2)
    v.press_down((300, 20), 0.0)
    assert not v.tick(0.2) and not v.open
    assert v.tick(volume.HOLD) and v.open and v.level == 0.2
    v.press_move((300, 20), 0.5, 1.0, 100)
    assert v.level == 0.2  # (it opened: nothing changed)
    v.press_move((310, 60), 0.6, 1.0, 100)
    assert v.level == pytest.approx(0.3)
    v.press_move((100, 20), 0.7, 1.0, 100)
    assert v.level == 0.0
    v.press_move((300, 20), 0.8, 1.0, 100)
    assert v.level == pytest.approx(0.2)  # back where it was held: back to where it was


@pytest.mark.parametrize("finger,px", [(None, chrome.DRAG), (7, chrome.DRAG_TOUCH)])
def test_a_shaky_click_is_a_click_and_a_move_opens_it_without_a_jump(finger, px):
    v = volume.Volume(0.2)
    v.press_down((50, 20), 0.0, finger)
    assert not v.press_move((50 + px, 20), 0.05, 1.0, 100) and not v.open
    assert v.press_move((50 + px + 1, 20), 0.06, 1.0, 100) and v.open and v.level == 0.2
    v.press_move((50 + px + 11, 20), 0.07, 1.0, 100)
    assert v.level == pytest.approx(0.3)


def test_mute_and_back():
    v = volume.Volume(0.6)
    v.click(0.0)
    assert v.heard == 0 and v.level == 0.6 and v.muted  # (the saved level stays)
    v.click(0.0)
    assert v.heard == 0.6
    v.set(0.0, 0.0)
    assert v.heard == 0 and not v.muted
    v.click(0.0)
    assert v.heard == 0.6  # dragged to nothing: a click brings back what it was
    assert volume.Volume(0.0).back == volume.BACK
    v = volume.Volume(0.5)
    v.sound = False  # "Sound on this PC" off
    assert v.heard == 0
    v.click(0.0)
    assert v.sound and v.heard == 0.5


def test_a_step_up_while_muted_brings_the_volume_back_and_the_next_goes_higher():
    v = volume.Volume(0.5)
    v.click(0.0)
    v.step(1, 1.0)
    assert v.heard == 0.5 and not v.muted
    v.step(1, 1.1)
    assert v.heard == 9 / 16
    v = volume.Volume(0.0)  # muted at nothing: something to hear comes back
    v.muted = True
    v.step(1, 0.0)
    assert v.heard == volume.BACK


def test_a_step_down_while_muted_leaves_it_muted():
    v = volume.Volume(0.5)
    v.click(0.0)
    for _ in range(3):
        v.step(-1, 1.0)
        v.step(-0.3, 1.0)
    assert v.muted and v.heard == 0 and v.level == 0.5
    v.click(1.1)
    assert v.heard == 0.5


def test_a_touchpads_step_comes_in_parts():
    """One swipe's first step brings the volume back; only what comes after a whole step goes higher."""
    v = volume.Volume(0.5)
    v.click(0.0)
    for i in range(4):
        v.step(0.25, 1.0 + i * 0.01)
        assert v.heard == 0.5
    v.step(0.25, 1.05)
    assert v.heard == pytest.approx(0.5 + 0.25 / 16)
    v.click(2.0)
    v.step(0.25, 3.0)
    v.step(0.25, 4.0)  # another swipe: the next step
    assert v.heard == pytest.approx(0.5 + 0.5 / 16)


def test_the_slider_dragged_while_muted_starts_from_nothing():
    v = volume.Volume(0.5)
    v.click(0.0)
    v.press_down((100, 20), 0.0)
    v.tick(volume.HOLD)
    v.press_move((100, 20), 0.5, 1.0, 100)
    assert v.muted and v.heard == 0  # (only opened)
    v.press_move((110, 20), 0.6, 1.0, 100)
    assert v.heard == pytest.approx(0.1) and not v.muted


def test_the_icon_shows_the_level(fonts):
    names = [chrome.volume_icon(lv, False) for lv in (0.0, 0.1, 0.5, 1.0)] + [chrome.volume_icon(0.5, True)]
    assert names == ["volume_0", "volume_1", "volume_2", "volume_3", "volume_muted"]
    assert len({pygame.image.tobytes(style.icon(n, 17, (255, 255, 255)), "RGBA") for n in names}) == 5


def test_the_tooltip_says_the_hidden_ways():
    tip = lambda **k: chrome.tip_text(chrome.BarState(hover="volume", **k))  # noqa: E731
    assert tip() == "Mute  ·  Hold or scroll for the slider" and tip(muted=True, volume=0.0).startswith("Unmute")
    assert "turn it on" in tip(sound=False) and tip(volume_open=True) is None


# -- where it sits -----------------------------------------------------------------------------------------------------
def _layouts():
    """The smallest phone there is at each scaling, and up from there; upright and sideways."""
    for ui in SCALES:
        for mini in (False, True):
            least = round(sizing.MINI_MIN * ui) if mini else sizing.min_height(ui)
            for h in (least, round(least * 1.2), round(least * 1.6), round(least * 2.4)):
                for w, hh in ((round(h * 0.46), h), (h, round(h * 0.46))):
                    yield chrome.compute((w, hh), max(12, min(20, round(min(w, hh) * 0.035))), ui, mini=mini)


def test_the_pill_stays_in_the_window_under_its_button(fonts):
    for lay in _layouts():
        for locked in (False, True):
            st = chrome.BarState(mini=lay.mini, locked=locked)
            p = volume.place(lay, st)
            assert lay.screen.contains(p.box) and p.box.contains(p.track) and p.box.contains(p.speaker)
            words = style.measure("100%", max(11, round(12 * lay.ui)))
            assert p.speaker.right < p.track.x and p.track.w >= round(volume.TRACK_MIN * lay.ui), (lay.disp, lay.ui, lay.mini)
            assert p.track.right < (p.box.right if p.pct is None else p.pct - words)
            name = "volume" if "volume" in lay.buttons else "more"
            button = chrome.bar_rects(lay, st)[name]
            assert abs(p.tail - button.centerx) <= button.w / 2, (lay.disp, lay.ui, lay.mini)  # its point is under it
            # its round ends don't reach past the window's round corner
            outer = min(lay.disp) * models.corner_fraction() + lay.bz
            r = p.box.h / 2
            for cx in (p.box.x + r, lay.frame.right - (p.box.right - r)):
                dx, dy = outer - cx, outer - (p.box.y - lay.frame.y + r)
                assert dx <= 0 or dy <= 0 or (dx * dx + dy * dy) ** 0.5 + r <= outer + 1


def test_the_menu_row_has_a_slider_where_the_bar_has_no_room(fonts):
    seen = 0
    for lay in _layouts():
        if lay.mini:
            continue  # (no menu there: Volume is always on its bar)
        st = chrome.BarState(menu_on=True)
        plan = chrome.menu_plan(lay, st)
        assert ("volume" in plan.rows) == ("volume" not in lay.buttons) == (plan.track is not None)
        if plan.track is None:
            continue
        seen += 1
        row = plan.rows["volume"]
        assert row.contains(plan.track) and plan.track.w >= 40 and plan.track.x >= row.x + plan.text_x
        surf = pygame.Surface(lay.size)
        chrome.draw_menu(surf, lay, st)
    assert seen > 5


# -- in the real window loop -------------------------------------------------------------------------------------------
class Small(overlays_test.FakeMirror):
    """A phone too narrow for Volume on the bar."""
    def __init__(self):
        super().__init__()
        self.slot = (bytes(192 * 412 * 3), 192, 412, 190, 412, time.perf_counter(), 1)
        self.target_height = 412


class Window:
    def __init__(self, monkeypatch):
        self.lay = self.st = None
        self.pills, self.levels, self.moved, self.sounds, self.turns = [], [], [], [], {"n": 0}
        draw_bar, draw = chrome.draw_bar, volume.draw

        def bar(surf, lay, st):
            self.lay, self.st = lay, st
            draw_bar(surf, lay, st)

        def pill(surf, p, *a, **k):
            self.pills.append((time.perf_counter(), p.box.copy(), a))
            draw(surf, p, *a, **k)

        turns, tick = self.turns, volume.Volume.tick

        def counted(v, now):  # (once per turn of the window loop, after that turn's events)
            turns["n"] += 1
            return tick(v, now)

        monkeypatch.setattr(volume.Volume, "tick", counted)
        monkeypatch.setattr(chrome, "draw_bar", bar)
        monkeypatch.setattr(volume, "draw", pill)
        monkeypatch.setattr(viewer, "start_window_drag", lambda: self.moved.append("mouse"))
        real_move = winwindow.move_window
        monkeypatch.setattr(winwindow, "move_window", lambda *a: (self.moved.append(a), real_move(*a))[1])

    def ready(self, m):
        m.set_pc_level = self.levels.append
        m.set_sound = self.sounds.append
        wait_until(lambda: self.lay is not None, what="the bar drawn")
        self.m = m
        m.posted.clear()
        self.moved.clear()
        return chrome.bar_rects(self.lay, self.st)

    def settle(self):
        """Until the window has handled what was posted, and drawn it. A fixed 0.04 s was too short on GitHub's machine
        (2026-12-23: the click had worked, the test looked too soon)."""
        for _ in range(2):  # (the turn that is under way, the one with the event; then its drawing is over too)
            n = self.turns["n"]
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
            wait_until(lambda: self.turns["n"] >= n + 2, what="the window's next turns")

    @property
    def place(self):
        return volume.place(self.lay, self.st)

    @property
    def level(self):
        return self.levels[-1]

    def mouse(self, kind, pos, down=False, button=1, settle=True):
        kw = {"rel": (0, 0), "buttons": (int(down), 0, 0)} if kind == pygame.MOUSEMOTION else {"button": button}
        pygame.event.post(pygame.event.Event(kind, pos=pos, touch=False, **kw))
        if settle:
            self.settle()

    def click(self, pos):
        self.mouse(pygame.MOUSEBUTTONDOWN, pos, settle=False)  # (on a slow machine a wait here would make it a hold)
        self.mouse(pygame.MOUSEBUTTONUP, pos)

    def finger(self, kind, pos, fid=5, settle=True):
        w, h = pygame.display.get_surface().get_size()
        pygame.event.post(pygame.event.Event(kind, touch_id=1, finger_id=fid, x=(pos[0] + 0.5) / w, y=(pos[1] + 0.5) / h,
                                             dx=0, dy=0, pressure=1.0))
        if settle:
            self.settle()

    def tap(self, pos):
        self.finger(pygame.FINGERDOWN, pos, settle=False)
        self.finger(pygame.FINGERUP, pos)

    def key(self, key):
        for t in (pygame.KEYDOWN, pygame.KEYUP):
            pygame.event.post(pygame.event.Event(t, key=key, mod=0, unicode="\x1b" if key == pygame.K_ESCAPE else "", scancode=0))
            self.settle()

    def is_open(self):
        self.settle()
        return self.st.volume_open

    def sent(self):
        """What reached the iPhone."""
        return [e for _t, e in self.m.posted if e[0] not in ("focus_lost",)]


def play(monkeypatch, tmp_path, script, level=0.2, settings=None, saved=None, **cfg):
    w = Window(monkeypatch)
    run_window(monkeypatch, tmp_path, lambda m: script(w, w.ready(m)), saved=saved, cfg={
        "tips_shown": True, "keys_note_shown": True, "bar_note_shown": True, **cfg,
        "settings": {"pc_volume": level, "hide_bar": "off", "qr_codes": False, "mini_snap": False, **(settings or {})}})
    return w


@windows_only
@pytest.mark.parametrize("mini", [False, True], ids=["full", "mini"])
def test_held_at_a_low_volume_then_moved(monkeypatch, tmp_path, mini):
    def script(w, rects):
        x, y = rects["volume"].center
        w.mouse(pygame.MOUSEBUTTONDOWN, (x, y))
        time.sleep(volume.HOLD + 0.15)
        assert w.is_open() and all(lv == 0.2 for lv in w.levels)  # held: open, nothing changed
        step = round(w.place.track.w * 0.1)
        w.mouse(pygame.MOUSEMOTION, (x + step, y), down=True)
        assert w.level == pytest.approx(0.3, abs=0.02)  # not the pointer's place on the track
        w.mouse(pygame.MOUSEMOTION, (x + step, y + 200), down=True)
        assert w.level == pytest.approx(0.3, abs=0.02)
        w.mouse(pygame.MOUSEBUTTONUP, (x + step, y + 200))
        assert w.is_open() and w.level == pytest.approx(0.3, abs=0.02)  # let go: it stays, and no click
        assert w.sent() == [] and w.moved == []

    play(monkeypatch, tmp_path, script, mini=mini)


@windows_only
@pytest.mark.parametrize("mini", [False, True], ids=["full", "mini"])
@pytest.mark.parametrize("touch", [False, True], ids=["mouse", "finger"])
def test_moved_straight_away_the_slider_follows_and_the_window_stays(monkeypatch, tmp_path, mini, touch):
    """Owner's change 2: every other button moves the window then."""
    monkeypatch.setattr(volume, "HOLD", 60.0)  # (only moving can open it here, however slow the machine)

    def script(w, rects):
        x, y = rects["volume"].center
        move = ((lambda p: w.finger(pygame.FINGERMOTION, p)) if touch
                else (lambda p: w.mouse(pygame.MOUSEMOTION, p, down=True)))
        (w.finger if touch else w.mouse)(pygame.FINGERDOWN if touch else pygame.MOUSEBUTTONDOWN, (x, y))
        move((x + 20, y))
        assert w.is_open()
        move((x + 20 + round(w.place.track.w * 0.2), y))
        assert w.level == pytest.approx(0.4, abs=0.02)
        (w.finger if touch else w.mouse)(pygame.FINGERUP if touch else pygame.MOUSEBUTTONUP, (x + 60, y))
        assert w.is_open() and not w.st.muted
        assert w.moved == [] and w.sent() == []

    play(monkeypatch, tmp_path, script, mini=mini)


@windows_only
@pytest.mark.parametrize("mini", [False, True], ids=["full", "mini"])
def test_the_bar_stays_while_its_open_and_esc_closes_only_it(monkeypatch, tmp_path, mini):
    """Owner's change 3."""
    monkeypatch.setattr(pillfade, "HIDE_AFTER", 0.3)
    monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: True)
    monkeypatch.setattr(winwindow, "pointer_client", lambda hwnd, also=(): near["at"])
    near, shapes = {"at": None}, []
    monkeypatch.setattr(viewer, "apply_window_shape", lambda lay, bar=True: shapes.append(bar))

    def script(w, rects):
        near["at"] = (*rects["volume"].center, True)
        wait_until(lambda: shapes and shapes[-1] is True, what="the bar there")
        w.tap(rects["volume"].center)
        assert w.is_open()
        near["at"] = (w.lay.screen.centerx, w.lay.screen.bottom - 20, True)  # away from the bar
        time.sleep(1.0)
        assert shapes[-1] is True and w.st.volume_open
        w.key(pygame.K_ESCAPE)
        assert not w.is_open() and w.sent() == []
        wait_until(lambda: shapes[-1] is False, what="the bar fading once the slider is closed")
        w.key(pygame.K_ESCAPE)  # the next one is the iPhone's again
        assert [e[0] for e in w.sent()] == ["key", "key"]

    play(monkeypatch, tmp_path, script, settings={"hide_bar": "always"}, mini=mini)


@windows_only
def test_f11_f12_show_the_same_pill_there_and_move_an_open_slider(monkeypatch, tmp_path):
    """Owner's change 4."""
    def script(w, rects):
        w.m.sound_here = True
        w.key(pygame.K_F12)
        assert w.level == pytest.approx(9 / 16) and w.is_open()
        by_key = w.pills[-1][1]
        wait_until(lambda: not w.st.volume_open, 4, "the pill gone by itself")
        w.tap(rects["volume"].center)
        assert w.is_open() and w.pills[-1][1] == by_key  # the same place
        w.m.sound_here = False  # nothing plays right now: with the slider open the keys are still its own
        w.key(pygame.K_F11)
        assert w.level == pytest.approx(8 / 16)
        time.sleep(volume.SHOWN + 0.3)
        assert w.st.volume_open and w.sent() == []  # opened by hand: it doesn't go by itself
        w.key(pygame.K_ESCAPE)
        w.key(pygame.K_F11)
        assert w.level == pytest.approx(8 / 16) and w.sent() != []  # closed: the iPhone's own volume, as before

    play(monkeypatch, tmp_path, script, level=0.5)


@windows_only
@pytest.mark.parametrize("mini", [False, True], ids=["full", "mini"])
def test_a_click_mutes_and_brings_it_back(monkeypatch, tmp_path, mini):
    saved = []

    def script(w, rects):
        at = rects["volume"].center
        w.click(at)
        assert w.level == 0.0 and w.st.muted and not w.st.volume_open
        w.click((at[0] + 4, at[1]))
        assert w.level == 0.2 and not w.st.muted
        w.click(at)
        time.sleep(0.6)
        assert w.sent() == [] and w.moved == []

    play(monkeypatch, tmp_path, script, saved=saved, mini=mini)
    assert all(kw["settings"]["pc_volume"] == 0.2 for kw in saved if "settings" in kw)  # muting never loses the level


@windows_only
@pytest.mark.parametrize("mini", [False, True], ids=["full", "mini"])
def test_a_fingers_tap_opens_it_and_its_speaker_mutes(monkeypatch, tmp_path, mini):
    def script(w, rects):
        w.tap(rects["volume"].center)
        assert w.is_open() and not w.st.muted
        w.tap(w.place.speaker.center)
        assert w.level == 0.0 and w.st.muted and w.is_open()
        r = w.place.track
        w.finger(pygame.FINGERDOWN, (r.x + r.w // 2, r.centery))  # its own track: straight there
        assert w.level == pytest.approx(0.5, abs=0.02) and not w.st.muted
        w.finger(pygame.FINGERMOTION, (r.right + 200, r.centery))
        assert w.level == 1.0
        w.finger(pygame.FINGERUP, (r.right + 200, r.centery))
        w.tap(rects["volume"].center)
        assert not w.is_open() and w.sent() == [] and w.moved == []

    play(monkeypatch, tmp_path, script, mini=mini)


@windows_only
def test_the_wheel_over_the_button_or_the_pill(monkeypatch, tmp_path):
    at = {"pos": (0, 0)}
    monkeypatch.setattr(pygame.mouse, "get_pos", lambda: at["pos"])

    def wheel(y):
        pygame.event.post(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=y, precise_x=0.0, precise_y=float(y), flipped=False,
                                             which=0, touch=False))
        window[0].settle()

    window = []

    def script(w, rects):
        window.append(w)
        at["pos"] = rects["volume"].center
        wheel(1)
        assert w.level == pytest.approx(9 / 16) and w.is_open()
        at["pos"] = w.place.track.center
        wheel(-1)
        wheel(-1)
        assert w.level == pytest.approx(7 / 16)
        time.sleep(volume.SHOWN + 0.4)
        assert w.st.volume_open  # not from under the pointer
        at["pos"] = (w.lay.screen.centerx, w.lay.screen.centery)
        wait_until(lambda: not w.st.volume_open, 4, "the pill gone by itself")
        assert w.sent() == []
        wheel(1)  # over the iPhone's picture it's a scroll again
        wait_until(lambda: any(e[0] == "touch" for e in w.sent()), what="the scroll")
        assert w.level == pytest.approx(7 / 16)

    play(monkeypatch, tmp_path, script, level=0.5)


@windows_only
@pytest.mark.parametrize("how", ["keys", "wheel"])
def test_up_and_down_while_muted(monkeypatch, tmp_path, how):
    at = {"pos": (0, 0)}
    monkeypatch.setattr(pygame.mouse, "get_pos", lambda: at["pos"])

    def script(w, rects):
        w.m.sound_here = True

        def turn(up):
            if how == "keys":
                w.key(pygame.K_F12 if up else pygame.K_F11)
                return
            pygame.event.post(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=1 if up else -1, precise_x=0.0,
                                                 precise_y=1.0 if up else -1.0, flipped=False, which=0, touch=False))
            w.settle()

        if how == "wheel":
            at["pos"] = rects["volume"].center
        w.click(rects["volume"].center)
        assert w.level == 0.0 and w.st.muted
        turn(False)
        assert w.level == 0.0 and w.st.muted and w.is_open()  # down: still muted, and the pill says so
        turn(True)
        assert w.level == 0.5 and not w.st.muted
        turn(True)
        assert w.level == pytest.approx(9 / 16)
        assert w.sent() == []

    play(monkeypatch, tmp_path, script, level=0.5)


@windows_only
def test_a_click_elsewhere_closes_it(monkeypatch, tmp_path):
    def script(w, rects):
        w.tap(rects["volume"].center)
        assert w.is_open()
        w.click(w.lay.screen.center)
        assert not w.is_open() and w.sent() == []  # on the iPhone's picture: only closed
        w.tap(rects["volume"].center)
        w.tap(w.lay.screen.center)
        assert not w.is_open() and w.sent() == []
        w.tap(rects["volume"].center)
        w.mouse(pygame.MOUSEBUTTONDOWN, w.place.track.center, button=3)
        w.mouse(pygame.MOUSEBUTTONUP, w.place.track.center, button=3)
        assert w.is_open() and w.sent() == []  # (another button on it: nothing)
        w.click(rects["home"].center)
        assert not w.is_open() and [e[0] for e in w.sent()] == ["button"]  # another button of the bar acts at once

    play(monkeypatch, tmp_path, script)


@windows_only
@pytest.mark.parametrize("touch", [False, True], ids=["mouse", "finger"])
def test_the_row_in_the_menu(monkeypatch, tmp_path, touch):
    monkeypatch.setattr(overlays_test, "FakeMirror", Small)

    def script(w, rects):
        wait_until(lambda: "volume" not in w.lay.buttons, what="the narrow bar")
        rects = chrome.bar_rects(w.lay, w.st)
        press = w.tap if touch else w.click
        press(rects["more"].center)
        wait_until(lambda: w.st.menu_on, what="the menu")
        plan = chrome.menu_plan(w.lay, w.st)
        r, row = plan.track, plan.rows["volume"]
        press((r.x + r.w // 2, r.centery))
        assert w.level == pytest.approx(0.5, abs=0.03) and w.st.menu_on
        press((row.x + 10, row.centery))
        assert w.level == 0.0 and w.st.muted and w.st.menu_on
        press((row.x + 10, row.centery))
        assert w.level == pytest.approx(0.5, abs=0.03)
        down, move, up = ((pygame.FINGERDOWN, pygame.FINGERMOTION, pygame.FINGERUP) if touch else
                          (pygame.MOUSEBUTTONDOWN, pygame.MOUSEMOTION, pygame.MOUSEBUTTONUP))
        send = w.finger if touch else w.mouse
        send(down, r.center)
        send(move, (r.x + round(r.w * 0.8), r.centery + 60), **({} if touch else {"down": True}))
        assert w.level == pytest.approx(0.8, abs=0.03)
        send(up, (r.x + round(r.w * 0.8), r.centery + 60))
        assert w.st.menu_on and w.sent() == [] and w.pills == []

    play(monkeypatch, tmp_path, script)


@windows_only
def test_with_the_sound_off_a_click_turns_it_on(monkeypatch, tmp_path):
    saved = []

    def script(w, rects):
        assert w.st.muted and not w.st.sound
        w.click(rects["volume"].center)
        assert w.sounds == [True] and w.level == 0.2 and w.st.sound and not w.st.muted
        time.sleep(0.6)

    play(monkeypatch, tmp_path, script, settings={"sound": False}, saved=saved)
    assert any((kw.get("settings") or {}).get("sound") is True for kw in saved)


@windows_only
def test_the_switch_in_settings_follows_while_settings_is_open(monkeypatch, tmp_path):
    """Owner 2026-12-23: a click on the button turned "Sound on this PC" on; its switch must show it at once."""
    from phonyscreen import panel

    drawn, real = [], panel.SettingsPanel.draw

    def draw(self, surf, rect, ui, settings, info):
        real(self, surf, rect, ui, settings, info)
        drawn.append((self, settings["sound"], settings["pc_volume"],
                      pygame.image.tobytes(surf.subsurface(rect), "RGBA") if self.page == "Sound" else None))

    monkeypatch.setattr(panel.SettingsPanel, "draw", draw)

    def script(w, rects):
        w.click(rects["settings"].center)
        wait_until(lambda: drawn, what="Settings")
        sp = drawn[-1][0]
        sp.page = "Sound"
        wait_until(lambda: drawn[-1][3] is not None, what="its Sound page")
        off = drawn[-1]
        assert sp._switches["sound"][1] is False and off[1] is False
        w.click(chrome.bar_rects(w.lay, w.st)["volume"].center)
        wait_until(lambda: drawn[-1][1] is True, what="Settings drawn again")
        assert sp._switches["sound"][1] is True and drawn[-1][3] != off[3] and w.st.settings_on
        # and the other way: turned off in Settings, the button is struck through at once
        switch = sp._switches["sound"][0].center
        w.click((switch[0], switch[1]))
        assert drawn[-1][1] is False and w.st.muted and not w.st.sound
        # the volume's slider in Settings follows the bar's too
        w.click(chrome.bar_rects(w.lay, w.st)["volume"].center)
        w.m.sound_here = True
        w.key(pygame.K_F12)
        assert drawn[-1][2] == pytest.approx(4 / 16)

    play(monkeypatch, tmp_path, script, settings={"sound": False})


@windows_only
def test_muted_stays_muted_on_a_new_connection(monkeypatch, tmp_path):
    def script(w, rects):
        w.click(rects["volume"].center)
        new = overlays_test.FakeMirror()
        new.pc_level, got = 1.0, []
        new.set_pc_level = lambda lv: (got.append(lv), setattr(new, "pc_level", lv))
        w.m.box["mirror"] = new
        wait_until(lambda: got, what="the new connection's level")
        assert got[0] == 0.0
        w.m.box["mirror"] = w.m

    play(monkeypatch, tmp_path, script)


# -- "Mute iPhone speaker" isn't input to the iPhone (owner's change 5) ------------------------------------------------
def test_mute_iphone_speaker_isnt_input():
    """On a still screen, input the iPhone never answers with a picture makes the watchdog restart it (iOS's banner)."""
    async def run():
        m = mirrormod.LeanMirror.__new__(mirrormod.LeanMirror)
        m._loop, m.input_evt, m.input_buf = asyncio.get_running_loop(), asyncio.Event(), []
        m.last_input_t, m.mute_phone_wanted = 12.5, True
        m.set_mute_phone(False)
        await asyncio.wait_for(m.input_evt.wait(), 2)
        assert m.mute_phone_wanted is False and list(m.input_buf) == [("phone_mute_sync",)]  # still done at once
        assert m.last_input_t == 12.5

    asyncio.run(run())
