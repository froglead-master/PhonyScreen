"""What a frame costs with Settings open (roadmap 10d, 2026-12-19): the iPhone sends one every 17 ms, and one that
arrives while the window is busy is never shown. The PC's inputs are looked up once, not on every frame, and a new
frame rate (~12 a second) draws its own row on About, not the whole panel (~25 ms)."""
import os
import threading
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import config, inputdevices, panel, style, viewer  # noqa: E402
from tests.test_recovery import WindowMirror  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402


def with_window(tmp_path, monkeypatch, body):
    """The real window loop with Settings open; ``body(panel, phone, frame)`` on a thread, ``frame()`` = one more
    picture from the phone, drawn by the window when it returns."""
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")
    phone, panels, errors = WindowMirror(90), [], []
    real_draw, real_flip, flips = panel.SettingsPanel.draw, pygame.display.flip, []

    def draw(self, *a, **k):
        real_draw(self, *a, **k)
        if self not in panels:
            panels.append(self)

    def flip():
        real_flip()
        flips.append(phone.stats.shown[-1] if phone.stats.shown else None)

    monkeypatch.setattr(panel.SettingsPanel, "draw", draw)
    monkeypatch.setattr(pygame.display, "flip", flip)

    def frame():
        shown, data = len(phone.stats.shown), phone.slot
        with phone.slot_lock:
            phone.slot = (*data[:5], time.perf_counter(), data[6] + 1)
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        wait_until(lambda: len(phone.stats.shown) > shown and flips and flips[-1] == phone.stats.shown[-1],
                   what="the frame")

    def run():
        try:
            wait_until(lambda: phone.display_map is not None, what="the first picture")
            pygame.event.post(pygame.event.Event(viewer.TRAY_EVENT, action="settings"))
            wait_until(lambda: panels, what="Settings")
            body(panels[0], phone, frame)
        except BaseException as e:  # noqa: BLE001 - raised below
            errors.append(e)
        finally:
            post_quit()

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        box["mirror"] = phone
        ready.set()
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        threading.Thread(target=run, daemon=True).start()
        while not box.get("quit"):
            time.sleep(0.02)

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    with deadline():
        assert viewer.main([]) == 0
    if errors:
        raise errors[0]


def test_the_inputs_are_looked_up_once(tmp_path, monkeypatch):
    """Meant to be once per run since 2026-12-10, but the result was kept in a list made anew on every turn of the
    window loop: ~2 ms on every frame with Settings open."""
    calls = []
    monkeypatch.setattr(inputdevices, "detect", lambda: calls.append(1) or ("dev_mouse",))

    def body(sp, phone, frame):
        for _ in range(5):
            frame()
        sp.page = "Input"
        frame()
        assert sp._shown == ("dev_mouse",)  # (and the Input page has them)

    with_window(tmp_path, monkeypatch, body)
    assert len(calls) == 1


# -- only the rows whose values changed --------------------------------------------------------------------
BEFORE = [("Status", "Connected"), ("Connection", "Wi-Fi"), ("iPhone", "iPhone 17"), ("iOS", "27.2"),
          ("Battery", "80%"), ("Video", "38 fps · 0 restarts"), ("Picture", "402 × 874 px")]
AFTER = [("Status", "Connected"), ("Connection", "Wi-Fi"), ("iPhone", "iPhone 17"), ("iOS", "27.2"),
         ("Battery", "79%, charging"), ("Video", "9 fps · 1 restart"), ("Picture", "a value far too long for its row" * 3)]


@pytest.fixture
def fonts():
    style.init_pygame()
    pygame.display.set_mode((10, 10))
    style.reset()
    yield
    style.set_theme("dark")
    style.reset()


def draw_panel(sp, rect, ui, connection):
    """The whole panel, as the window keeps it."""
    window = pygame.Surface((rect.right + 20, rect.bottom + 20), pygame.SRCALPHA)
    sp.draw(window, rect, ui, dict(viewer.DEFAULT_SETTINGS), {"version": "0.8.0", "connected": True,
            "status_short": "Connected · Wi-Fi", "update_status": "Up to date", "connection": connection})
    return window.subsurface(rect).copy()


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("ui", [1.0, 1.25, 1.5, 2.0])
@pytest.mark.parametrize("height", [370, 600, 930])
@pytest.mark.parametrize("scroll", [0, 60, 10**6])
def test_changed_rows_look_like_the_whole_panel_drawn_again(fonts, theme, ui, height, scroll):
    """72 cases, pixel for pixel: anything that changes how the panel is drawn (a background, a row's place, its
    scrolling) must hold for ``draw_values`` too."""
    style.set_theme(theme)
    rect = pygame.Rect(40, 30, round(600 * ui), round(height * ui))
    changed, whole = (panel.SettingsPanel(page="About", scroll=scroll) for _ in range(2))
    cache = draw_panel(changed, rect, ui, BEFORE)
    before = pygame.image.tobytes(cache, "RGBA")
    assert changed.draw_values(cache, rect, ui, {"connection": BEFORE}) == 0  # nothing new: nothing drawn
    assert changed.draw_values(cache, rect, ui, {"connection": AFTER}) == 3
    got, want = pygame.image.tobytes(cache, "RGBA"), pygame.image.tobytes(draw_panel(whole, rect, ui, AFTER), "RGBA")
    assert got == want
    page = pygame.Rect((0, 0), changed._content.size)
    if any(page.contains(changed._info[label][1]) for label in ("Battery", "Video")):
        assert got != before  # (a row in full view did change; of a cut one only its empty edge may show)


def test_the_72_cases_include_rows_in_sight_cut_and_out_of_it(fonts):
    seen = set()
    for ui in (1.0, 1.25, 1.5, 2.0):
        for height in (370, 600, 930):
            for scroll in (0, 60, 10**6):
                sp = panel.SettingsPanel(page="About", scroll=scroll)
                draw_panel(sp, pygame.Rect(40, 30, round(600 * ui), round(height * ui)), ui, BEFORE)
                for label in ("Battery", "Video", "Picture"):
                    r = sp._info[label][1]
                    vis = r.clip(pygame.Rect((0, 0), sp._content.size)).h
                    seen.add("whole" if vis == r.h else "cut" if vis else "out")
    assert seen == {"whole", "cut", "out"}


def test_other_pages_have_no_live_rows(fonts):
    for page in panel.PAGES:
        sp = panel.SettingsPanel(page=page)
        rect = pygame.Rect(0, 0, 600, 900)
        cache = draw_panel(sp, rect, 1.0, BEFORE)
        assert bool(sp.live_rows({"connection": BEFORE})) == (page == "About")
        assert (sp.draw_values(cache, rect, 1.0, {"connection": AFTER}) > 0) == (page == "About")


def test_a_new_value_never_draws_the_whole_panel(tmp_path, monkeypatch):
    """The window loop itself: the Video row's value changes with every frame, on About and on General."""
    whole, rows = [], []
    real_draw, real_values = panel.SettingsPanel.draw, panel.SettingsPanel.draw_values
    monkeypatch.setattr(panel.SettingsPanel, "draw", lambda self, *a, **k: (whole.append(self.page),
                                                                           real_draw(self, *a, **k))[1])

    def values(self, *a):
        n = real_values(self, *a)
        rows.append(n)
        return n

    monkeypatch.setattr(panel.SettingsPanel, "draw_values", values)

    def body(sp, phone, frame):
        for page, expected in (("General", 0), ("About", 1)):
            sp.page = page
            frame()  # the page drawn
            frame()
            whole.clear()
            for _ in range(6):
                rows.clear()
                phone.stats.restarts += 1  # "N restarts" in the Video row
                frame()
                assert sum(rows) >= expected and (expected or not sum(rows)), (page, rows)
            assert whole == [], (page, whole)
            if page == "About":
                assert sp._info["Video"][0].endswith(f"{phone.stats.restarts} restarts")
        phone.battery = (80, False)  # a row more: now the whole panel, once
        frame()
        assert whole == ["About"] and "Battery" in sp._info

    with_window(tmp_path, monkeypatch, body)
