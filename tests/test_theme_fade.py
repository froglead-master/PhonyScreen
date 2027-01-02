"""A theme change cross-fades (roadmap 10b, 2026-12-18): the settings panel and the setup window go from the old
theme's picture to the new one over ~0.22 s, no wipe; also when Auto follows Windows; the shadow's panel hairline
changes half-way through; Windows' Animation effects off = at once."""

import threading
import time

import pygame

from phonyscreen import chrome, minimize, panel, segmented, setupwin, style, uianim, viewer, winwindow
from tests.test_lab_smoke import H, W
from tests.test_overlays import run_window
from tests.windowloop import deadline, find_live, post_quit, wait_until


def _record_fades(monkeypatch):
    starts = []
    real = uianim.CacheFade.start

    def start(self, old, new, rects, now, duration, under=None, wait=False):
        starts.append(([pygame.Rect(r) for r in rects], duration, old.get_size(), new.get_size(), time.perf_counter()))
        return real(self, old, new, rects, now, duration, under, wait)

    monkeypatch.setattr(uianim.CacheFade, "start", start)
    return starts


def test_theme_choice_cross_fades_the_whole_panel(monkeypatch, tmp_path):
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    monkeypatch.setattr(minimize, "animations_enabled", lambda: True)
    starts = _record_fades(monkeypatch)
    shadow_at = []
    from phonyscreen import shadow as shadowmod

    real_update = shadowmod.Shadow.update

    def update(self, lay, radius, theme):
        shadow_at.append((time.perf_counter(), theme))
        return real_update(self, lay, radius, theme)

    monkeypatch.setattr(shadowmod.Shadow, "update", update)
    got = {}
    spots = {}  # set by the script: (panel background, the Theme bar's track) to read as each frame is shown
    shown = []  # (panel px, bar px) of each frame shown, read in the window's own thread (never mid-drawing)
    real_flip, real_display_update = pygame.display.flip, pygame.display.update

    def read_shown():
        if spots:
            screen = pygame.display.get_surface()
            shown.append((tuple(screen.get_at(spots["panel"]))[:3], tuple(screen.get_at(spots["bar"]))[:3]))

    def flip():
        read_shown()
        return real_flip()

    def update_rects(*args):
        read_shown()
        return real_display_update(*args)

    monkeypatch.setattr(pygame.display, "flip", flip)
    monkeypatch.setattr(pygame.display, "update", update_rects)

    def click(pos):
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=1, touch=False))
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=pos, button=1, touch=False))

    def script(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        click(chrome.bar_rects(lay, chrome.BarState())["settings"].center)
        time.sleep(0.8)
        sp = find_live(panel.SettingsPanel, lambda o: "theme" in o._bars, "Settings drawn")
        bar, texts, _on, keys, ui, _area = sp._bars["theme"]
        light = segmented.segment_rects(bar, texts, ui)[keys.index("light")]
        starts.clear()
        shadow_at.clear()
        spot = (bar.centerx, bar.top)  # the Theme bar's top edge (the thumb's soft shadow never reaches it)
        got["bar_before"] = tuple(pygame.display.get_surface().get_at(spot))[:3]
        spots.update(panel=(sp._content.x + 4, sp._content.bottom - 6), bar=spot)
        got["t"] = time.perf_counter()
        click(light.center)
        wait_until(lambda: any(s[1] == uianim.THEME_FADE for s in starts), what="the theme fade")
        got["started"] = next(s[4] for s in starts if s[1] == uianim.THEME_FADE) - got["t"]
        x, y = sp._content.x + 4, sp._content.bottom - 6  # the page's background
        time.sleep(0.3)
        got["samples"] = list(shown)
        time.sleep(0.6)
        got["end"] = tuple(pygame.display.get_surface().get_at((x, y)))[:3]
        got["bar_end"] = tuple(pygame.display.get_surface().get_at(spots["bar"]))[:3]
        got["theme"] = style.theme

    run_window(monkeypatch, tmp_path, script)
    assert got["theme"] == "light"
    dark, light = style.THEMES["dark"]["PANEL"], style.THEMES["light"]["PANEL"]
    assert any(all(d < m < li for d, m, li in zip(dark, p, light)) for p, _b in got["samples"])  # part-way between
    assert got["end"] == light
    # the Theme bar itself (its thumb gliding as the theme changes) is at the same point of the fade as the panel
    # around it (owner 2026-12-18: it jumped to the new theme at once, a light bar in a dark panel)
    checked = 0
    for panel_px, bar_px in got["samples"]:
        f = (panel_px[0] - dark[0]) / (light[0] - dark[0])
        if not 0.02 < f < 0.98:
            continue  # (not part-way at that moment)
        checked += 1
        want = [d + (li - d) * f for d, li in zip(got["bar_before"], got["bar_end"])]
        assert all(abs(b - w) <= 12 for b, w in zip(bar_px, want)), (bar_px, want, f)
    assert checked, got["samples"]
    assert got["started"] < 0.25  # (from the click: the new theme's first drawing, ~0.1 s here)
    theme_fades = [s for s in starts if s[1] == uianim.THEME_FADE]
    assert len(theme_fades) == 1, starts
    rects, _dur, old_size, new_size, _t = theme_fades[0]
    assert old_size == new_size and rects == [pygame.Rect((0, 0), new_size)]  # the whole panel, from its old picture
    light_shadow = [t for t, theme in shadow_at if theme == "light"]
    assert light_shadow and light_shadow[0] - got["t"] >= uianim.THEME_FADE / 2 - 0.02  # the hairline: half-way


def test_theme_change_is_at_once_with_animations_off(monkeypatch, tmp_path):
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    monkeypatch.setattr(minimize, "animations_enabled", lambda: False)
    got = {}

    def script(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        btn = chrome.bar_rects(lay, chrome.BarState())["settings"].center
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=btn, button=1, touch=False))
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=btn, button=1, touch=False))
        time.sleep(0.8)
        sp = find_live(panel.SettingsPanel, lambda o: "theme" in o._bars, "Settings drawn")
        bar, texts, _on, keys, ui, _area = sp._bars["theme"]
        light = segmented.segment_rects(bar, texts, ui)[keys.index("light")]
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=light.center, button=1, touch=False))
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=light.center, button=1, touch=False))
        time.sleep(0.15)  # (well inside a fade's time)
        x, y = sp._content.x + 4, sp._content.bottom - 6  # the page's background
        got["px"] = tuple(pygame.display.get_surface().get_at((x, y)))[:3]

    run_window(monkeypatch, tmp_path, script)
    assert got["px"] == style.THEMES["light"]["PANEL"]  # already all light


def test_setup_window_cross_fades_when_windows_switches(monkeypatch):
    monkeypatch.setattr(minimize, "animations_enabled", lambda: True)
    starts = _record_fades(monkeypatch)
    theme = {"now": "dark"}
    monkeypatch.setattr(setupwin.SetupWindow, "_theme_setting", staticmethod(lambda: theme["now"]))
    flow = setupwin.SetupFlow({"apple": lambda: (False, "")})
    flow.poll = 0.2
    win = setupwin.SetupWindow(flow)
    errors = []

    def script():
        try:
            time.sleep(1.2)  # (it's up, in dark)
            theme["now"] = "light"  # Windows switched, Auto follows it
            wait_until(lambda: any(s[1] == uianim.THEME_FADE for s in starts), what="the setup window's fade")
        except Exception as e:  # pragma: no cover
            errors.append(e)
        finally:
            wait_until(post_quit, what="pygame to take the QUIT")

    threading.Thread(target=script, daemon=True).start()
    with deadline():
        assert win.run() is False
    assert not errors
    fades = [s for s in starts if s[1] == uianim.THEME_FADE]
    assert fades and fades[0][0] == [pygame.Rect((0, 0), fades[0][2])]  # the whole window
    style.set_theme("dark")


def test_a_fade_carries_on_when_the_panel_is_redrawn_for_something_else():
    """Owner-facing case: a theme fade cut short by the next redraw for another reason made the panel jump."""
    pygame.display.init()
    pygame.display.set_mode((10, 10))
    a, b = pygame.Surface((80, 60), pygame.SRCALPHA), pygame.Surface((80, 60), pygame.SRCALPHA)
    a.fill((30, 30, 33, 255))
    b.fill((250, 250, 252, 255))
    cf = uianim.CacheFade()
    cf.start(a, b, [b.get_rect()], 0.0, uianim.THEME_FADE, under=(30, 30, 33))
    shown = b.copy()
    cf.compose(shown, 0.06)
    c = b.copy()  # the panel redrawn (something else changed too)
    cf.carry_on(b, c, 0.06)
    again = c.copy()
    cf.compose(again, 0.06)
    assert tuple(again.get_at((40, 30)))[:3] == tuple(shown.get_at((40, 30)))[:3]  # no jump
    assert cf.active(0.2) and not cf.active(uianim.THEME_FADE + 0.001)  # the time it had left, no more


def test_a_waiting_fade_counts_from_the_next_frame():
    """Drawing all of Settings in the other theme takes 80-160 ms of the fade's 220: until 0.9.2 mostly its end showed."""
    old, new = pygame.Surface((8, 8)), pygame.Surface((8, 8))
    old.fill((0, 0, 0)), new.fill((200, 200, 200))
    f = uianim.CacheFade()

    def shown(now):
        dst = new.copy()
        f.compose(dst, now)
        return dst.get_at((4, 4))[0]

    f.start(old, new, [new.get_rect()], 10.0, 0.22, under=(0, 0, 0), wait=True)
    assert shown(10.0) < 5  # the frame that took so long: still the old theme
    assert shown(10.15) < 5  # the next one is where it begins
    assert 20 < shown(10.15 + 0.11) < 180 and f.active(10.15 + 0.21)
    assert shown(10.15 + 0.23) == 200 and not f.active(10.15 + 0.23)
    f.start(old, new, [new.get_rect()], 20.0, 0.22, wait=True)
    assert f.active(20.5) and not f.active(21.1)  # never drawn (hidden): it doesn't wait for ever
    f.start(old, new, [new.get_rect()], 30.0, 0.22)
    assert not f.active(30.23)  # without it as before
