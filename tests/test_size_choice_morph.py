"""Phone size: the window resizes only once the choice's thumb has glided to the new size (owner 2026-12-18: on a
click the resize morph started at once, from a picture with the thumb still on the old size, so the glide never
showed). The morph's starting picture must show the thumb on the new choice, after a click and after a drag."""

import gc
import time

import pygame

from phonyscreen import chrome, minimize, panel, segmented, style, viewer, winwindow
from tests.test_lab_smoke import H, W
from tests.test_overlays import run_window
from tests.windowloop import find_live


def _settings_panel() -> panel.SettingsPanel:
    """This window's Settings, drawn (an earlier test's panel can still be uncollected garbage, and a fixed sleep
    after opening it wasn't always enough on an Arm64 runner: KeyError 'size_mode', 2026-12-21)."""
    return find_live(panel.SettingsPanel, lambda o: "size_mode" in o._bars, "Settings drawn")


def _thumb_on(picture: pygame.Surface, r: pygame.Rect) -> bool:
    """The thumb's colour inside segment ``r``, beside its words (its left end)."""
    c = picture.get_at((r.x + max(3, r.h // 4), r.centery))[:3]
    return all(abs(a - b) <= 8 for a, b in zip(c, style.SEG_THUMB[:3]))


def test_phone_size_morph_starts_from_the_new_choice(monkeypatch, tmp_path):
    taken = []  # (the morph's starting picture, the segment rects, when)

    def begin_morph(self, hwnd, window, snapshot, parts=None):
        # (on the window's thread: a look, never a wait)
        sp = next((o for o in gc.get_objects() if isinstance(o, panel.SettingsPanel) and "size_mode" in o._bars), None)
        got = sp._bars.get("size_mode") if sp is not None else None
        if got is not None:
            bar, texts, _on, keys, ui, _area = got
            taken.append((snapshot(), dict(zip(keys, segmented.segment_rects(bar, texts, ui))), time.perf_counter()))
        return False  # (tests: no overlay; the window just changes size)

    monkeypatch.setattr(minimize.Minimizer, "begin_morph", begin_morph)
    monkeypatch.setattr(minimize, "animations_enabled", lambda: True)  # (the glide plays, as on most PCs)
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    got = {}

    def post(kind, pos, held=False):
        if kind == "move":
            pygame.event.post(pygame.event.Event(pygame.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(1 if held else 0, 0, 0),
                                                 touch=False))
        else:
            pygame.event.post(pygame.event.Event(kind, pos=pos, button=1, touch=False))

    def wait_for(n, timeout=3.0):
        t0 = time.perf_counter()
        while len(taken) < n and time.perf_counter() - t0 < timeout:
            time.sleep(0.02)

    def script(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        settings_btn = chrome.bar_rects(lay, chrome.BarState())["settings"].center
        post(pygame.MOUSEBUTTONDOWN, settings_btn)
        post(pygame.MOUSEBUTTONUP, settings_btn)
        time.sleep(0.6)
        taken.clear()  # (opening Settings morphs too)
        sp = _settings_panel()
        bar, texts, _on, keys, ui, _area = sp._bars["size_mode"]
        rects = dict(zip(keys, segmented.segment_rects(bar, texts, ui)))
        cur = sp._settings["size_mode"]
        click_to = "small" if cur != "small" else "large"
        # a click
        t_click = time.perf_counter()
        post("move", rects[click_to].center)
        post(pygame.MOUSEBUTTONDOWN, rects[click_to].center)
        time.sleep(0.05)
        post(pygame.MOUSEBUTTONUP, rects[click_to].center)
        wait_for(1)
        got["click"] = (click_to, t_click)
        time.sleep(0.8)
        # a drag from that size across to another one
        sp = _settings_panel()
        bar, texts, _on, keys, ui, _area = sp._bars["size_mode"]
        rects = dict(zip(keys, segmented.segment_rects(bar, texts, ui)))
        drag_to = "medium" if click_to != "medium" else "large"
        a, b = rects[click_to].center, rects[drag_to].center
        post("move", a)
        post(pygame.MOUSEBUTTONDOWN, a)
        for i in range(1, 11):
            post("move", (a[0] + (b[0] - a[0]) * i // 10, a[1]), held=True)
            time.sleep(0.03)
        time.sleep(0.4)  # (held there: the thumb has arrived)
        post(pygame.MOUSEBUTTONUP, b)
        wait_for(2)
        got["drag"] = drag_to
        time.sleep(0.4)

    run_window(monkeypatch, tmp_path, script)
    assert len(taken) >= 2, taken
    click_to, t_click = got["click"]
    picture, rects, when = taken[0]
    assert _thumb_on(picture, rects[click_to]), "click: the morph's picture shows the thumb elsewhere"
    assert when - t_click >= 0.1  # (it waited for the glide)
    picture, rects, _when = taken[1]
    assert _thumb_on(picture, rects[got["drag"]]), "drag: the morph's picture shows the thumb elsewhere"
