"""Light theme and following Windows' light / dark app mode (v0.2)."""

import os
import time

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import chrome, style, viewer  # noqa: E402
from phonyscreen import panel as setpanel  # noqa: E402
from tests.test_keys import run_window  # noqa: E402


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()


def test_palettes_have_the_same_names_and_switch():
    assert set(style.THEMES["dark"]) == set(style.THEMES["light"])
    dark_text = style.TEXT
    assert style.set_theme("light") and style.theme == "light"
    assert style.TEXT == style.THEMES["light"]["TEXT"] != dark_text
    assert not style.set_theme("light")  # no change: nothing to redraw
    assert style.set_theme("nonsense") and style.theme == "dark"  # unknown: dark
    assert style.ON_DARK == dark_text  # what is drawn over the phone's picture never changes


def test_setting_resolves_with_windows_mode(monkeypatch):
    monkeypatch.setattr(style, "windows_is_light", lambda: True)
    assert (style.resolve("system"), style.resolve("dark"), style.resolve("light")) == ("light", "dark", "light")
    assert style.resolve(None) == "light"  # a config from before the setting: like Windows
    monkeypatch.setattr(style, "windows_is_light", lambda: False)
    assert style.resolve("system") == "dark"
    assert viewer.DEFAULT_SETTINGS["theme"] == "system"


def test_windows_mode_is_read_from_the_registry(monkeypatch):
    import winreg

    monkeypatch.undo()  # the real reader, not conftest's
    values = {}

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(winreg, "OpenKey", lambda root, path: Key())
    monkeypatch.setattr(winreg, "QueryValueEx", lambda key, name: (values[name], 4))
    values["AppsUseLightTheme"] = 1
    assert style.windows_is_light() is True
    values["AppsUseLightTheme"] = 0
    assert style.windows_is_light() is False
    values.clear()  # value missing (old Windows): dark
    assert style.windows_is_light() is False


def _bar_and_panel():
    pygame.init()
    pygame.display.set_mode((10, 10))
    style.reset()
    lay = chrome.compute((420, 912), 15, 1.0, panel_open=True)
    s = pygame.Surface(lay.size, pygame.SRCALPHA)
    chrome.draw_bar(s, lay, chrome.BarState())
    sp = setpanel.SettingsPanel(page="General")  # (the theme: on Window until v0.7)
    sp.draw(s, lay.panel, 1.0, dict(viewer.DEFAULT_SETTINGS), {})
    return s, lay, sp


def test_bar_and_panel_follow_the_theme():
    s, lay, sp = _bar_and_panel()
    bar_px = (lay.bar.x + lay.bar.w // 2, lay.bar.y + 3)
    panel_px = (lay.panel.right - 30, lay.panel.bottom - 30)
    assert sum(s.get_at(bar_px)[:3]) < 150 and sum(s.get_at(panel_px)[:3]) < 150  # dark
    assert {"seg:theme:system", "seg:theme:dark", "seg:theme:light"} <= set(sp._hits)
    sp.press(sp._hits["seg:theme:light"].center)
    assert sp.release_press(sp._hits["seg:theme:light"].center) == [("set", "theme", "light")]
    style.set_theme("light")
    s, lay, sp = _bar_and_panel()
    assert sum(s.get_at(bar_px)[:3]) < 150 and sum(s.get_at(panel_px)[:3]) > 600  # light panel, the pill stays dark


def test_window_switches_when_windows_does(monkeypatch, tmp_path):
    """The running window follows Windows (checked twice a second), and Settings > Window > Theme wins."""
    seen = {}
    mode = {"light": False}

    def script(mirror):
        monkeypatch.setattr(style, "windows_is_light", lambda: mode["light"])
        seen["start"] = style.theme
        mode["light"] = True
        time.sleep(1.2)
        seen["after_windows"] = style.theme
        mode["light"] = False
        time.sleep(1.2)
        seen["back"] = style.theme

    run_window(monkeypatch, tmp_path, script)
    assert seen == {"start": "dark", "after_windows": "light", "back": "dark"}


def test_pill_stays_dark_in_the_light_theme():
    """Owner 2026-12-10: a white pill over the desktop was distracting; the theme is for the settings panel."""
    style.set_theme("light")
    s, lay, _sp = _bar_and_panel()
    assert sum(s.get_at((lay.bar.x + lay.bar.w // 2, lay.bar.y + 3))[:3]) < 150  # the pill: dark
    assert sum(s.get_at((lay.panel.right - 30, lay.panel.bottom - 30))[:3]) > 600  # the panel: light


def test_show_stats_is_on_about():
    keys = lambda page: [r.key for r in setpanel.page_rows(page, {"open_folds": {"developer"}})]  # noqa: E731
    assert "stats" in keys("About") and "stats" not in keys("General")
    assert "stats" not in [r.key for r in setpanel.page_rows("About", {})]  # folded away until opened (v0.7)
