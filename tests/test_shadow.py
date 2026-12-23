"""The window's soft shadow and hairline edge (v0.7 R9, shadow.py)."""

import os
import sys

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import chrome, placement, shadow, style, viewer  # noqa: E402

UI = 1.5
DISP = (402, 874)


@pytest.fixture(autouse=True)
def _pygame():
    pygame.init()
    pygame.display.set_mode((1, 1))
    style.reset()
    yield
    pygame.quit()
    style.reset()


def picture(panel=False, theme="dark"):
    bz = viewer.bezel_width(*DISP)
    lay = chrome.compute(DISP, bz, UI, panel_open=panel)
    shapes = shadow.parts(lay, placement.screen_radius(*DISP))
    return lay, shadow.render(shapes, lay.size, UI, theme), shadow.margin(UI)


def alpha(pic, x, y):
    return pic.get_at((int(x), int(y)))[3]


def test_never_over_the_phone_or_the_pill_and_mostly_below():
    lay, pic, m = picture()
    assert pic.get_size() == (lay.size[0] + 2 * m, lay.size[1] + 2 * m)
    scr, f, b = lay.screen, lay.frame, lay.bar
    assert alpha(pic, scr.centerx + m, scr.centery + m) == 0  # the phone's picture: untouched
    assert alpha(pic, f.x + m + lay.bz // 2 + 2, f.centery + m) == 0  # its frame too, inside the hairline
    assert alpha(pic, b.centerx + m, b.centery + m) == 0  # the pill's place: clear, shown or faded away
    below = alpha(pic, f.centerx + m, f.bottom + m + round(4 * UI))
    above = alpha(pic, f.centerx + m, f.top + m - round(4 * UI))
    beside = alpha(pic, f.right + m + round(4 * UI), f.centery + m)
    assert below > beside > 0 and below > above  # light from above
    assert alpha(pic, f.centerx + m, f.bottom + m + m - 1) < below / 4  # it fades out inside the margin


def test_a_hairline_over_the_jagged_edge():
    lay, pic, m = picture()
    f = lay.frame
    edge = pic.get_at((f.x + m - 1, f.centery + m))  # right outside the window's left edge (tests/test_phone_shape.py)
    assert edge[3] > 0 and edge[0] > 0  # light (premultiplied: colour > 0), around the dark frame
    assert alpha(pic, f.x + m, f.centery + m) == 0  # nothing over the frame itself: its band stays one colour


def test_the_panel_gets_one_too_in_the_theme_colour():
    lay, dark, m = picture(panel=True, theme="dark")
    _lay, light, _m = picture(panel=True, theme="light")
    p = lay.panel
    assert alpha(dark, p.centerx + m, p.centery + m) == 0  # never over the panel
    assert alpha(dark, p.centerx + m, p.bottom + m + round(4 * UI)) > 0  # a shadow under it
    d, li = dark.get_at((p.right + m, p.centery + m)), light.get_at((p.right + m, p.centery + m))
    assert d[0] > 0 and li[0] == 0 and li[3] > 0  # light hairline on the dark panel, dark one on the light panel


def test_mini_mode():
    bz = viewer.bezel_width(DISP[0] // 2, DISP[1] // 2)
    lay = chrome.compute((DISP[0] // 2, DISP[1] // 2), bz, UI, mini=True)
    pic = shadow.render(shadow.parts(lay, 30.0), lay.size, UI)
    m = shadow.margin(UI)
    assert alpha(pic, lay.screen.centerx + m, lay.screen.centery + m) == 0
    assert alpha(pic, lay.frame.centerx + m, lay.frame.bottom + m + 6) > 0


def test_no_window_no_shadow():
    s = shadow.Shadow(None)  # tests, other systems: nothing happens
    s.update(chrome.compute(DISP, 14, UI), 40.0, "dark")
    s.hide()
    s.show()
    s.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_shadow_window_is_owned_and_follows_moves():
    """An owned window stays right above its owner (topmost with it, hidden with it when minimized) and follows its
    moves from the owner's window procedure, also inside Windows' own move loop."""
    import ctypes
    from ctypes import wintypes

    from phonyscreen import minimize, winwindow

    W = minimize._W
    owner = W.u.CreateWindowExW(0, "STATIC", None, minimize.WS_POPUP, 300, 200, 200, 400, None, None, W.hinst, None)
    assert owner
    try:
        W.u.ShowWindow(owner, 4)
        assert minimize.enable_windows_animation(owner)  # (its subclass carries the moves to the shadow)
        lay = chrome.compute(DISP, 14, 1.0)
        s = shadow.Shadow(owner)
        assert s.win is not None
        s.update(lay, 40.0, "dark")
        u = ctypes.WinDLL("user32")
        u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetWindow.restype = wintypes.HWND
        assert u.GetWindow(s.win.hwnd, 4) == owner  # GW_OWNER
        m = shadow.margin(1.0)
        o = winwindow.window_rect(owner)
        assert winwindow.window_rect(s.win.hwnd)[:2] == (o[0] - m, o[1] - m)
        winwindow.move_window(owner, 420, 260)
        assert winwindow.window_rect(s.win.hwnd)[:2] == (420 - m, 260 - m)
        assert s.win.shown
        s.hide()
        assert not s.win.shown
        s.show()
        assert s.win.shown
        W.u.ShowWindow(owner, 0)  # SW_HIDE (the tray): the shadow goes with it
        assert not s.win.shown
        s.close()
        assert s.win is None and not minimize.POS_HOOKS
    finally:
        W.u.DestroyWindow(owner)


def test_the_tray_animation_gets_the_window_with_its_shadow():
    """Owner 2026-12-14: out of the tray, the shadow came a moment after the window (a hitch at the end). The
    animation's picture is the window with its shadow and hairlines, as on screen."""
    bz = viewer.bezel_width(*DISP)
    lay = chrome.compute(DISP, bz, UI)

    class FakeWin:
        def set_picture(self, pic, margin_px):
            self.pic, self.margin = pic, margin_px

    s = shadow.Shadow(None)
    assert s.framed(pygame.Surface(lay.size, pygame.SRCALPHA)) is None  # no shadow window: the window alone
    s.win = FakeWin()
    s.update(lay, placement.screen_radius(*DISP), "dark")
    win_pic = pygame.Surface(lay.size, pygame.SRCALPHA)
    win_pic.fill((200, 10, 10, 255), lay.frame)  # the phone, opaque
    framed, m = s.framed(win_pic)
    assert m == shadow.margin(UI) and framed.get_size() == (lay.size[0] + 2 * m, lay.size[1] + 2 * m)
    c = framed.get_at((lay.frame.centerx + m, lay.frame.centery + m))
    assert (c[0], c[3]) == (200, 255)  # the phone's picture, untouched (the shadow is cut out there)
    below = framed.get_at((lay.frame.centerx + m, lay.frame.bottom + m + round(4 * UI)))
    assert 0 < below[3] < 255 and below[0] < 60  # the soft shadow under it
    on_edge = framed.get_at((lay.frame.centerx + m, lay.frame.top + m - 1))
    assert on_edge[3] > 0 and on_edge[:3] != (200, 10, 10)  # the hairline around it
    assert framed.get_at((lay.frame.centerx + m, lay.frame.top + m))[:3] == (200, 10, 10)  # the window's own pixels as they are
    assert s.win.pic.get_size() == framed.get_size()  # the same picture the shadow window shows
    assert s.framed(pygame.Surface((10, 10), pygame.SRCALPHA)) is None  # not for another size


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_shadow_fades_around_morphs_and_restores():
    """Owner 2026-12-14: the shadow mustn't pop in any animation. The resize morph fades it out (a new picture waits
    meanwhile: the new layout's shadow never shows early) and back in; a minimized window's shadow comes back
    see-through and fades in; a show during a fade-out ends it. Off every screen: nothing flashes on the desktop."""
    import time

    from phonyscreen import minimize

    W = minimize._W
    owner = W.u.CreateWindowExW(0, "STATIC", None, minimize.WS_POPUP, -3000, -3000, 200, 400, None, None, W.hinst, None)
    assert owner
    try:
        W.u.ShowWindow(owner, 4)
        s = shadow.Shadow(owner)
        lay = chrome.compute(DISP, 14, 1.0)
        s.update(lay, 40.0, "dark")
        w = s.win
        assert w.shown and w.alpha == 255

        def pump(seconds):  # the window thread: hides from a fade's thread arrive as messages
            end = time.perf_counter() + seconds
            while time.perf_counter() < end:
                pygame.event.pump()
                time.sleep(0.01)

        s.hide(fade=0.5)  # (long: checked in the middle, on a busy test machine too)
        pump(0.05)
        assert w.shown and 0 < w.alpha < 255  # fading
        s.update(chrome.compute(DISP, 14, 1.0, panel_open=True), 40.0, "dark")
        assert w._pending is not None  # waits for the fade
        pump(0.8)
        assert not w.shown and w.alpha == 0 and w._pending is not None  # out of sight, the new picture still waiting
        s.show(fade=0.5)
        assert w.shown and w._pending is None
        pump(0.05)
        assert 0 < w.alpha < 255
        pump(0.8)
        assert w.alpha == 255
        s.clear()  # minimized
        assert w.alpha == 0
        s.restored(0.12)
        pump(0.2)
        assert w.alpha == 255
        s.restored(0.12)  # not see-through: nothing to do
        assert w.alpha == 255
        s.hide(fade=0.08)
        s.show()  # the morph ended early: shown at once, the fade-out ended
        pump(0.15)
        assert w.shown and w.alpha == 255
        s.close()
    finally:
        W.u.DestroyWindow(owner)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("busy", [0.0, 0.3])
def test_the_shadow_is_there_after_a_resize_however_busy_the_window_was(busy):
    """2026-12-23: with Settings opened for the first time the window's thread was busy as the fade ended. The fade's own
    hide, sent through Windows' queue, was then taken after the show: no shadow (and no smooth edge) until the next change."""
    import ctypes
    import time
    from ctypes import wintypes

    from phonyscreen import minimize

    W = minimize._W
    u = ctypes.WinDLL("user32")
    u.IsWindowVisible.argtypes = [wintypes.HWND]
    owner = W.u.CreateWindowExW(0, "STATIC", None, minimize.WS_POPUP, -3000, -3000, 200, 400, None, None, W.hinst, None)
    try:
        W.u.ShowWindow(owner, 4)
        s = shadow.Shadow(owner)
        s.update(chrome.compute(DISP, 14, 1.0), 40.0, "dark")
        for after in ("a morph", "the tray", "a morph again"):
            s.hide(fade=0.0 if after == "the tray" else 0.05)
            s.update(chrome.compute(DISP, 14, 1.0, panel_open=after == "a morph"), 40.0, "dark")
            time.sleep(0.1 + busy)  # nothing handles the window's messages meanwhile
            s.show(fade=0.05)
            for _ in range(30):
                pygame.event.pump()
                time.sleep(0.01)
            assert s.win.shown and s.win.alpha == 255 and u.IsWindowVisible(s.win.hwnd), after
        s.hide(fade=0.05)
        time.sleep(0.15)
        s.hide()  # into the tray right after: really hidden
        assert not u.IsWindowVisible(s.win.hwnd)
        s.show()
        assert u.IsWindowVisible(s.win.hwnd) and s.win.alpha == 255
        s.close()
    finally:
        W.u.DestroyWindow(owner)
