"""The setup window's buttons (roadmap 10c, item 6c; owner 2026-12-22): the step's own button is blue and last, what setup is
doing has the whole width, a button acts when let go over it, and Tab and Enter work."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import setupwin, style  # noqa: E402

SCALES = [1.0, 1.25, 1.5, 2.0]
WAITING = "Waiting for you. This step ticks off by itself."


@pytest.fixture(autouse=True)
def pg():
    pygame.init()
    pygame.display.set_mode((100, 100))
    style.reset()
    yield
    pygame.quit()
    style.reset()


def window(key="notify", ui=1.0, error="", status=WAITING, intro=False):
    flow = setupwin.SetupFlow({})
    win = setupwin.SetupWindow(flow, intro=intro)
    win.ui = ui
    for st in flow.steps:
        if st.key == key:
            st.state = "now"
            break
        st.state = "done"
    if not intro:
        flow.error, flow.status = error, status
    return draw(win)


def draw(win):
    win.screen = pygame.Surface((round(setupwin.W * win.ui), round(setupwin.H * win.ui)))
    win.draw(win.screen, 0)
    return win


def color(win, key):
    r = win.hits[key]
    return tuple(win.screen.get_at((r.x + round(6 * win.ui), r.centery)))[:3]


def event(kind, **kw):
    return pygame.event.Event(kind, **kw)


def press(win, key, let_go=None):
    assert win._event(event(pygame.MOUSEBUTTONDOWN, button=1, pos=win.hits[key].center)) is None  # not on the press
    return win._event(event(pygame.MOUSEBUTTONUP, button=1, pos=win.hits[let_go or key].center))


def key(win, k, mod=0):
    out = win._event(event(pygame.KEYDOWN, key=k, mod=mod))
    draw(win)
    return out


@pytest.mark.parametrize("step", ["apple", "phone", "trust", "devmode", "image", "wifi", "notify", "hello"])
def test_the_steps_own_button_is_blue_and_last(step):
    win = window(step)
    buttons = [k for k in win.order if k != "guide"]
    action = next(st.action for st in win.flow.steps if st.key == step)
    blue = [k for k in buttons if color(win, k) == style.BLUE]
    if action:
        assert buttons[-1] == action[0] and blue == [action[0]] and win.primary == action[0]
    else:  # nothing to press: it ticks off by itself
        assert buttons == ["again"] and blue == [] and win.primary is None
    assert max(buttons, key=lambda k: win.hits[k].x) == buttons[-1]


def test_after_a_problem_check_again_is_the_one_to_press():
    win = window("notify", error="iOS 26 is too old")
    assert win.order == ["guide", "again"] and color(win, "again") == style.BLUE and win.primary == "again"


@pytest.mark.parametrize("ui", SCALES)
def test_nothing_touches_and_everything_is_big_enough(ui):
    for step in (st.key for st in setupwin.default_steps()):
        win = window(step, ui)
        rects = [win.hits[k] for k in win.order]
        assert all(r.h == round(36 * ui) for r in rects), (step, ui)  # the guide's link was 18 px
        assert not any(a.inflate(round(8 * ui), 0).colliderect(b) for i, a in enumerate(rects) for b in rects[i + 1:]), (step, ui)
        assert all(win.screen.get_rect().contains(r) for r in rects) and rects[0].x > round(setupwin.LEFT_W * ui)


@pytest.mark.parametrize("ui", SCALES)
def test_what_setup_is_doing_is_whole_and_the_page_ends_above_it(ui, monkeypatch):
    """No page's words reach the line, at any scale, also with Phone Link's warning."""
    texts = {}
    text = style.text
    monkeypatch.setattr(style, "text", lambda words, *a, **k: texts.setdefault(id(img := text(words, *a, **k)), (words, img))[1])
    for step in (st.key for st in setupwin.default_steps()):
        for warning in ("", setupwin.PHONE_LINK_NOTE) if step == "notify" else ("",):
            win = window(step, ui)
            next(st for st in win.flow.steps if st.key == step).warning = warning
            texts.clear()
            draw(win)
            assert any(w == WAITING for w, _i in texts.values()), (step, ui)  # never cut
            line = win.screen.get_height() - round(setupwin.FOOTER_H * ui)
            strip = win.screen.subsurface((round(setupwin.LEFT_W * ui) + 4, line - round(6 * ui), win.screen.get_width() - round(setupwin.LEFT_W * ui) - 8,
                                           round(5 * ui)))
            assert pygame.transform.average_color(strip)[:3] == tuple(style.PANEL[:3]), (step, ui, bool(warning))


def test_a_button_acts_when_let_go_over_it():
    win = window("notify")
    assert press(win, "bluetooth") == "bluetooth"
    assert press(win, "bluetooth", let_go="skip") is None  # slid off
    assert win.held is None
    win.hover = "bluetooth"
    win._event(event(pygame.MOUSEBUTTONDOWN, button=1, pos=win.hits["bluetooth"].center))
    assert color(draw(win), "bluetooth") == style.BLUE_PRESSED
    win.hover = None  # (the pointer has left it)
    assert color(draw(win), "bluetooth") == style.BLUE


def test_tab_goes_through_the_buttons_and_enter_presses():
    win = window("notify")
    seen = []
    for _ in range(5):
        key(win, pygame.K_TAB)
        seen.append(win.focus)
    assert seen == ["guide", "skip", "again", "bluetooth", "guide"]
    key(win, pygame.K_TAB, pygame.KMOD_LSHIFT)
    assert win.focus == "bluetooth"
    key(win, pygame.K_TAB, pygame.KMOD_LSHIFT)
    assert key(win, pygame.K_RETURN) == "again" and key(win, pygame.K_SPACE) == "again"
    win._event(event(pygame.MOUSEBUTTONDOWN, button=1, pos=win.hits["skip"].center))
    assert win.focus is None  # the mouse again: no ring


def test_enter_alone_presses_the_blue_button_and_nothing_without_one():
    assert key(window("apple"), pygame.K_RETURN) == "store"
    assert key(window("apple"), pygame.K_SPACE) is None
    assert key(window("phone"), pygame.K_RETURN) is None  # (nothing to press on this step)
    assert key(window(intro=True), pygame.K_RETURN) == "begin"


def test_shift_tab_first_starts_at_the_last():
    win = window("notify")
    key(win, pygame.K_TAB, pygame.KMOD_LSHIFT)
    assert win.focus == "bluetooth"


def test_the_ring_is_gone_with_its_button():
    win = window("notify")
    win.focus = "skip"
    for st in win.flow.steps:
        st.state = "done" if st.key not in ("phone",) else "now"
    draw(win)
    assert "skip" not in win.order and key(win, pygame.K_SPACE) is None


def test_what_each_button_does(monkeypatch):
    opened = []
    monkeypatch.setattr(setupwin, "_open", opened.append)
    win = window("notify")
    done = []
    monkeypatch.setattr(win.flow, "skip", lambda: done.append("skip"))
    monkeypatch.setattr(win.flow, "check_again", lambda: done.append("again"))
    monkeypatch.setattr(win, "_hello", lambda: done.append("hello"))
    for k in ("skip", "again", "hello", "guide", "store", "bluetooth", None):
        assert win._act(k) is None
    assert done == ["skip", "again", "hello"] and len(opened) == 3
    assert win._act("close") is False and win._act("start") is True


def test_the_next_step_starts_with_no_ring_and_nothing_held():
    """Found on the real window: Skip kept the ring, so a second Enter skipped the next step too."""
    win = window("notify")
    key(win, pygame.K_TAB)
    key(win, pygame.K_TAB)
    assert win.focus == "skip" and key(win, pygame.K_RETURN) == "skip"
    win._event(event(pygame.MOUSEBUTTONDOWN, button=1, pos=win.hits["skip"].center))
    for st in win.flow.steps:
        st.state = {"notify": "skipped", "hello": "now"}.get(st.key, "done")
    draw(win)
    assert win.focus is None and win.held is None
    assert win._event(event(pygame.MOUSEBUTTONUP, button=1, pos=win.hits["skip"].center)) is None
    assert key(win, pygame.K_RETURN) == "hello"  # the blue one
