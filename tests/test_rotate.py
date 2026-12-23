"""Rotate (#224, UX review 2026-12-15): the user's turn adds to the iPhone's own rotation, upright / right / left,
never upside down. The mini bar's button cycles; the "⋯" menu turns left or right; the turn ends when the iPhone
turns by itself, locks, or a new connection comes."""

import time

import pygame
import pytest

from phonyscreen import chrome, inputs, minimize, viewer, winwindow


@pytest.mark.parametrize("phone,turn,shown", [
    (0, 0, 0), (0, 90, 90), (0, 270, 270),  # an upright app (a camera feed): right, left
    (90, 0, 90), (270, 0, 270), (-90, 0, 270),  # the iPhone's own rotation as before
    (180, 0, 0), (180, 90, 90),  # upside down is shown upright
    (90, 90, 0), (270, 270, 0), (90, 270, 0),  # a turn on a sideways app: never upside down, upright instead
    (450, 0, 90),
])
def test_shown_rotation(phone, turn, shown):
    assert viewer.shown_rotation(phone, turn) == shown


def test_the_mini_button_cycles_upright_right_left():
    seen, turn = [], 0
    for _ in range(6):
        turn = inputs.next_turn(turn)
        seen.append(turn)
    assert seen == [90, 270, 0, 90, 270, 0]  # every position within two clicks, never 180
    assert inputs.next_turn(180) == 0


def test_rotate_is_on_the_bar_or_in_the_menu_never_both():
    for w in range(166, 460, 3):  # (10g: one Rotate row, only while the bar has no room for the button)
        lay = chrome.compute((w, round(w * 2.174)), 12, 1.0)
        on_bar = "rotate" in chrome.bar_rects(lay, chrome.BarState())
        for turn in (0, 90, 270):
            rows = {k: (label, icon) for k, label, icon in chrome.menu_items(chrome.BarState(turn=turn), chrome.missing(lay))}
            assert ("rotate" in rows) is not on_bar, w
            if rows.get("rotate"):
                assert rows["rotate"] == ("Rotate", "rotate")


def test_mini_bar_has_the_button_lit_while_turned():
    lay = chrome.compute((240, 520), 12, 1.0, mini=True)
    rects = chrome.bar_rects(lay, chrome.BarState(mini=True))
    assert "rotate" in rects and lay.bar.contains(rects["rotate"])
    assert rects["rotate"].right <= rects["expand"].left  # before back-to-full-size and close
    pygame.init()
    from phonyscreen import style

    style.reset()
    plain = pygame.Surface(lay.size, pygame.SRCALPHA)
    chrome.draw_bar(plain, lay, chrome.BarState(mini=True))
    lit = pygame.Surface(lay.size, pygame.SRCALPHA)
    chrome.draw_bar(lit, lay, chrome.BarState(mini=True, turn=90))
    r = rects["rotate"]

    def blue(s):
        return sum(1 for x in range(r.left, r.right) for y in range(r.top, r.bottom)
                   if (c := s.get_at((x, y)))[2] > 200 and c[0] < 80)

    assert blue(plain) == 0 and blue(lit) > 10  # the accent colour (style.ACCENT, blue) only while a turn is on
    assert pygame.Rect(r).collidepoint(r.center)


def test_full_size_more_button_shows_the_turn():
    """UX review of #231: back at full size a turned picture had no visible cause: Rotate, or the "⋯" while it's in
    there, shows in the accent colour while a turn is on, unless a recording's red dot is there."""
    from phonyscreen import style

    pygame.init()
    style.reset()
    lay = chrome.compute((166, 360), 12, 1.0)
    r = chrome.bar_rects(lay, chrome.BarState())["more"]
    wide = chrome.compute((420, 912), 15, 1.0)  # Rotate is on this bar: it's the one in blue
    wr = chrome.bar_rects(wide, chrome.BarState())

    def blue_on(name, st):
        s = pygame.Surface(wide.size, pygame.SRCALPHA)
        chrome.draw_bar(s, wide, st)
        return sum(1 for x in range(wr[name].left, wr[name].right) for y in range(wr[name].top, wr[name].bottom)
                   if (c := s.get_at((x, y)))[2] > 200 and c[0] < 80)

    assert blue_on("rotate", chrome.BarState(turn=90)) > 10 and blue_on("more", chrome.BarState(turn=90)) == 0
    assert blue_on("rotate", chrome.BarState()) == 0

    def blue(st):
        s = pygame.Surface(lay.size, pygame.SRCALPHA)
        chrome.draw_bar(s, lay, st)
        return sum(1 for x in range(r.left, r.right) for y in range(r.top, r.bottom)
                   if (c := s.get_at((x, y)))[2] > 200 and c[0] < 80)

    assert blue(chrome.BarState()) == 0
    assert blue(chrome.BarState(turn=90)) > 0 and blue(chrome.BarState(turn=270)) > 0  # (three small dots)
    assert blue(chrome.BarState(turn=90, recording=True)) == 0  # recording comes first
    assert blue(chrome.BarState(turn=90, hover="more")) > 0  # hovered (grey under it): still blue
    assert blue(chrome.BarState(turn=90, menu_on=True)) == 0  # its menu open (blue under it): white


def test_the_more_tooltip_says_the_picture_is_turned():
    """UX review of #231: the blue dots' words, as "Settings · Update available" says the settings button's dot."""
    plain = chrome.tip_text(chrome.BarState(hover="more"))
    assert plain == chrome.TIPS["more"]
    assert chrome.tip_text(chrome.BarState(hover="more", turn=270)) == plain + "  ·  Picture turned"
    assert chrome.tip_text(chrome.BarState(hover="more", turn=90, menu_on=True)) is None  # no tip over the menu
    wide, narrow = chrome.compute((420, 912), 15, 1.0), chrome.compute((280, 608), 12, 1.0)
    assert chrome.tip_text(chrome.BarState(hover="settings", update=True), wide) == "Settings  ·  Update available"
    assert chrome.tip_text(chrome.BarState(hover="more", update=True), wide) == plain  # (the dot is on Settings)
    assert chrome.tip_text(chrome.BarState(hover="more", update=True), narrow) == plain + "  ·  Update available"
    assert chrome.tip_text(chrome.BarState(hover="more", turn=90), wide) == plain  # (Rotate itself is blue)
    assert chrome.tip_text(chrome.BarState(hover="home")).startswith("Home")


@pytest.mark.parametrize("disp,ui,mini", [((402, 874), 1.5, False), ((302, 656), 1.5, False), ((280, 608), 1.0, False),
                                          ((180, 392), 1.5, True), ((138, 300), 1.0, True)])
def test_tooltips_stay_on_the_phone(disp, ui, mini):
    """A tooltip never runs off the phone's picture: the long "⋯" one (and its "Picture turned") goes onto more lines
    on a narrow phone; in mini mode (the narrowest picture) the slim bar's tooltips too. Names never split."""
    from phonyscreen import style

    pygame.init()
    style.reset()
    lay = chrome.compute(disp, 12, ui, mini=mini)
    states = ([chrome.BarState(mini=True, hover=h) for h in ("home", "rotate", "expand", "close")]
              + [chrome.BarState(mini=True, hover="keypad", locked=True)] if mini else
              [chrome.BarState(hover="more"), chrome.BarState(hover="more", turn=90),
               chrome.BarState(hover="more", update=True), chrome.BarState(hover="home")])
    size = max(12, round(12.5 * ui))
    for st in states:
        rect = chrome.bar_rects(lay, st)[st.hover]
        img = chrome.tip_image(chrome.tip_text(st, lay), size, lay.screen.w - 2 * chrome.px(8, ui))
        x, y = chrome.tip_pos(lay, rect, img)
        assert lay.screen.contains(pygame.Rect(x, y, *img.get_size())), (disp, ui, st.hover, st.turn)
    if not mini:  # "Control Center" and "mini mode" stay whole on a line (the lines as the tooltip draws them)
        inner = lay.screen.w - 2 * chrome.px(8, ui) - 2 * int(size * 0.9)
        lines = chrome.tip_lines(chrome.tip_text(chrome.BarState(hover="more", turn=90)), size, inner)
        assert len(lines) >= 2 and all(not ln.endswith(("Control", "mini")) for ln in lines), lines


def test_turn_in_the_window(monkeypatch, tmp_path):
    """The real window in mini mode: the button turns the picture right, then left; the iPhone's own rotation puts
    it upright; turned again, the iPhone locking puts it upright. (A new connection is a new mirror object: the same
    check, not played here.)"""
    from tests.test_overlays import run_window

    monkeypatch.setattr(minimize.Minimizer, "begin_morph", lambda self, *a, **k: False)
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    turns: list = []
    real = viewer.shown_rotation

    def shown(phone, turn=0):
        if not turns or turns[-1] != (phone, turn):
            turns.append((phone, turn))
        return real(phone, turn)

    monkeypatch.setattr(viewer, "shown_rotation", shown)
    got: dict = {}

    def click_rotate():
        pos = got["rotate_at"]  # where the window last drew the mini bar's rotate button
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
        time.sleep(0.4)

    real_rects = chrome.bar_rects

    def rects(lay, st):
        out = real_rects(lay, st)
        if st.mini and "rotate" in out:
            got["rotate_at"] = out["rotate"].center
        return out

    monkeypatch.setattr(chrome, "bar_rects", rects)

    def settled(want: int, timeout: float = 5.0) -> int:
        """The turn the window shows once it gets there (GitHub's runners can take longer than a fixed wait)."""
        deadline = time.time() + timeout
        while time.time() < deadline and not (turns and turns[-1][1] == want):
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))  # a loop turn
            time.sleep(0.05)
        return turns[-1][1] if turns else -1

    def script(mirror):
        deadline = time.time() + 5
        while time.time() < deadline and "rotate_at" not in got:
            time.sleep(0.05)
        click_rotate()
        got["after_one"] = settled(90)
        click_rotate()
        got["after_two"] = settled(270)
        mirror._rotation = 90  # the iPhone turns by itself
        got["after_phone"] = settled(0)
        mirror._rotation = 0
        deadline = time.time() + 5  # the window has seen the iPhone upright again before the next turn
        while time.time() < deadline and not (turns and turns[-1][0] == 0):
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
            time.sleep(0.05)
        time.sleep(0.2)
        click_rotate()
        got["turned_again"] = settled(90)
        mirror.backlight = "off"  # locks
        got["after_lock"] = settled(0)

    run_window(monkeypatch, tmp_path, script, cfg={"mini": True, "tips_shown": True, "keys_note_shown": True,
                                                    "bar_note_shown": True})
    assert got["after_one"] == 90 and got["after_two"] == 270
    assert got["after_phone"] == 0
    assert got["turned_again"] == 90 and got["after_lock"] == 0


def test_the_more_button_closes_its_menu(monkeypatch, tmp_path):
    """A click on "⋯" while its menu is open closes it (the hand test of #231: the same click went on to the bar and
    opened the menu again, since 0.6); a third click opens it again."""
    from tests.test_lab_smoke import H, W
    from tests.test_overlays import run_window

    monkeypatch.setattr(minimize.Minimizer, "begin_morph", lambda self, *a, **k: False)
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    states: list = []
    real_bar = chrome.draw_bar
    monkeypatch.setattr(chrome, "draw_bar", lambda surf, lay, st: (states.append(st.menu_on), real_bar(surf, lay, st)))
    got: list = []

    def click(pos):
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
        n = len(states)
        deadline = time.time() + 3
        while time.time() < deadline and len(states) == n:  # until a frame after the click is drawn
            time.sleep(0.02)
        time.sleep(0.2)
        got.append(states[-1])

    def script(mirror):
        lay = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0)
        more = chrome.bar_rects(lay, chrome.BarState())["more"].center
        for _ in range(3):
            click(more)

    run_window(monkeypatch, tmp_path, script)
    assert got == [True, False, True]
