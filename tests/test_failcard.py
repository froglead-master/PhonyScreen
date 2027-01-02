"""The "Couldn't reconnect" / "Couldn't connect" card (roadmap 10c, item 4). Until 0.9.0 the last button was below the picture
for all problem texts in mini mode and on small phones, and the text ignored Windows' scaling."""

import os
import sys
import threading
import time

import pygame
import pytest

from phonyscreen import connectproblem as cp
from phonyscreen import failcard, overlays, sizing, style, viewer
from tests.test_lab_smoke import H, W
from tests.test_overlays import run_window
from tests.windowloop import wait_until

SCALES = (1.0, 1.25, 1.5, 2.0)
PROBLEMS = {name: p for name, p in vars(cp).items() if isinstance(p, cp.Problem)}
WORK = {1.0: (728, 1040, 1400), 1.25: (708, 1020, 1380), 1.5: (690, 1008, 1464), 2.0: (648, 960, 1344)}  # px high


@pytest.fixture
def pg():
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    pygame.display.set_mode((100, 100))
    style.reset()
    failcard._DRAWN.clear()
    yield
    pygame.quit()
    style.reset()
    failcard._DRAWN.clear()


def heights(ui):
    """Every phone size there is: Small / Medium / Large on several monitors, the smallest, and mini mode's range."""
    out = {sizing.min_height(ui)}
    for work in WORK[ui]:
        out |= {max(sizing.min_height(ui), round(work * f)) for f in (0.5, 0.7, 0.88)}
        out |= {sizing.mini_height(work, work, ui, share) for share in (0.25, 0.4, 0.6)}
    return sorted(out)


def screens(ui):
    for h in heights(ui):
        w = round(h * 1206 / 2622)
        yield w, h
        yield h, w  # on its side


def buttons(name, p, w, h, ui, reconnect, **kw):
    s = pygame.Surface((w, h + 30), pygame.SRCALPHA)
    kept = []
    if reconnect:
        hits = viewer.draw_reconnect_failed(s, 30, w, h, "", p, ui=ui, keep=kept, **kw)
    else:
        hits = viewer.draw_connecting(s, 30, w, h, "", True, 0.0, problem=p, ui=ui, keep=kept, **kw)
    return hits, kept[0]


@pytest.mark.parametrize("reconnect", [True, False], ids=["reconnect", "connect"])
@pytest.mark.parametrize("ui", SCALES)
def test_every_button_is_inside_the_picture_with_room_around_its_words(pg, ui, reconnect):
    n = 0
    for name, p in PROBLEMS.items():
        for w, h in screens(ui):
            hits, words = buttons(name, p, w, h, ui, reconnect, retry_in=5.0)
            n += 1
            where = (name, w, h, ui)
            picture = pygame.Rect(0, 30, w, h)
            assert len(hits) == (3 if p.download else 4 if p.setup else 3) - (0 if reconnect else p.setup or p.download or p.no_setup), where
            for k, r in hits.items():
                assert picture.contains(r), (where, k, r)
                label = min(style.measure(t, max(1, round(13 * ui)), "semibold")
                            for t in (failcard.LABELS[k], failcard.SHORT.get(k, failcard.LABELS[k])))
                assert r.w - label >= 2 * round(10 * ui) - 1, (where, k)
                assert r.h >= round(32 * ui) - 1, where
            rects = list(hits.values())
            assert not any(a.colliderect(b) for i, a in enumerate(rects) for b in rects[i + 1:]), where
            assert picture.contains(words) and not any(words.colliderect(r) for r in rects), where
    assert n > 100


@pytest.mark.parametrize("ui", SCALES)
def test_the_words_of_the_buttons_are_the_ones_drawn(pg, ui, monkeypatch):
    """The label measured above is the one on the button: the short one only where the long one has no room."""
    for w, h in screens(ui):
        d = failcard._choose(w, h, ui, "Couldn't reconnect", cp.NO_WIFI, "Trying again in 5 s", ["retry", "help", "report"], False)
        assert d.fits_width and d.h <= h, (w, h)
        if w >= 330 * ui and h > w:
            assert d.labels["report"] == "Report an issue"
        if d.look.small:
            assert w < failcard.NARROW * ui or h < 340 * ui


def test_nothing_moves_from_second_to_second(pg):
    """The countdown, a try under way and "Searching…": the buttons stay where they are, or a click would miss."""
    for reconnect in (True, False):
        for w, h in ((302, 656), (402, 874), (207, 450), (874, 402)):
            places = [buttons("NO_WIFI", cp.NO_WIFI, w, h, 1.5, reconnect, **kw)[0]
                      for kw in ({"retry_in": 5.0}, {"retry_in": 61.0}, {"retry_in": None}, {"retry_in": None, "searching": True})]
            assert all(p == places[0] for p in places), (w, h, reconnect)


def test_text_follows_windows_scaling():
    """The locked, paused and connecting screens too (owner 2026-12-22). At 150 %, Medium on the owner's laptop: 14 px."""
    assert overlays.body_size(402, 874, 1.5) == 20
    for ui in SCALES:
        for w, h in screens(ui):
            assert overlays.body_size(min(w, h), max(w, h), ui) >= round(12 * ui)


@pytest.mark.parametrize("ui", SCALES)
def test_the_other_screens_words_stay_inside(pg, ui, monkeypatch):
    """Their text grew: every line still has room at each side, and the last one ends above the picture's edge."""
    drawn = []
    real = style.blit_center

    def spy(s, img, at):
        drawn.append(img.get_rect(center=(round(at[0]), round(at[1]))))
        return real(s, img, at)

    monkeypatch.setattr(style, "blit_center", spy)
    for w, h in screens(ui):
        for draw in (lambda s: overlays.draw_paused(s, 0, w, h, ui), lambda s: overlays.draw_locked(s, 0, w, h, "iPhone is locked", ui),
                     lambda s: overlays.draw_camera_on(s, 0, w, h, ui), lambda s: overlays.draw_hello(s, 0, w, h, False, "", ui),
                     lambda s: overlays.draw_reconnecting(s, 0, w, h, "", 0.0, ui)):
            overlays._OVERLAYS.clear()
            drawn.clear()
            draw(pygame.Surface((w, h), pygame.SRCALPHA))
            assert all(r.left >= 2 and r.right <= w - 2 and r.top >= 0 and r.bottom <= h for r in drawn), (w, h, drawn)


def test_no_word_is_left_alone(pg):
    for p in PROBLEMS.values():
        for width in (150, 230, 330, 400):
            lines = failcard.even(p.text, 20, width)
            assert len(lines) == len(style.wrap(p.text, 20, width)) and " ".join(lines) == p.text
            assert all(style.measure(ln, 20) <= width for ln in lines)
    assert failcard.even(cp.NO_WIFI.text, 20, 330)[-1] != "USB."


def test_the_short_sentences_name_what_they_mean():
    """"Unlock it" said nothing on a phone too narrow for the whole sentence (owner 2026-12-23)."""
    import re

    for name, p in PROBLEMS.items():
        assert p.short, name
        if p.calm:  # its title names it, right above ("Plug in your iPhone"; the owner's words, 2026-12-23)
            assert "iPhone" in cp.CABLE_TITLE
            continue
        it = re.search(r"\b(it|its|it's)\b", p.short, re.I)
        assert it is None or re.search("iPhone|PhonyScreen", p.short[:it.start()]), (name, p.short)


def test_blue_under_white_words():
    """Apple asks for 4.5 to 1; ACCENT gave 3.6."""
    def light(c):
        v = [x / 255 / 12.92 if x / 255 <= 0.03928 else ((x / 255 + 0.055) / 1.055) ** 2.4 for x in c]
        return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]

    for blue in (style.BLUE, style.BLUE_HOVER, style.BLUE_PRESSED):
        assert 1.05 / (light(blue) + 0.05) >= 4.5, blue


def test_a_finger_gets_more_room_the_mouse_doesnt(pg):
    hits, _w = buttons("NO_WIFI", cp.NO_WIFI, 402, 874, 1.5, True, retry_in=5.0)
    r = hits["retry"]
    above = (r.centerx, r.top - 8)
    assert failcard.hit(hits, above) is None and failcard.hit(hits, above, 66) == "retry"
    between = (hits["help"].centerx, (r.bottom + hits["help"].top) // 2 + 3)
    assert failcard.hit(hits, between, 66) == "help"  # the nearer one
    assert failcard.hit(hits, (r.centerx, r.top - 40), 66) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("touch", [False, True], ids=["mouse", "finger"])
def test_buttons_act_when_let_go_on_the_same_one(monkeypatch, tmp_path, touch):
    drawn, retried = {}, threading.Event()
    real = viewer.draw_reconnect_failed

    def draw(*a, **k):
        hits = real(*a, **k)
        ox, oy = a[0].get_abs_offset()
        drawn.update(hits={n: r.move(ox, oy) for n, r in hits.items()}, pressed=k.get("pressed"), level=k["level"])
        return hits

    monkeypatch.setattr(viewer, "draw_reconnect_failed", draw)
    at = {"pos": (0, 0)}
    monkeypatch.setattr(pygame.mouse, "get_pos", lambda: at["pos"])

    def send(kind, pos):
        if touch:  # (SDL makes no mouse events from a finger: SDL_TOUCH_MOUSE_EVENTS)
            size = pygame.display.get_surface().get_size()
            finger = {pygame.MOUSEBUTTONDOWN: pygame.FINGERDOWN, pygame.MOUSEMOTION: pygame.FINGERMOTION,
                      pygame.MOUSEBUTTONUP: pygame.FINGERUP}[kind]
            pygame.event.post(pygame.event.Event(finger, touch_id=1, finger_id=5, x=pos[0] / size[0], y=pos[1] / size[1],
                                                 dx=0.0, dy=0.0))
        else:
            at["pos"] = pos
            more = {"rel": (0, 0), "buttons": (1, 0, 0)} if kind == pygame.MOUSEMOTION else {"button": 1}
            pygame.event.post(pygame.event.Event(kind, pos=pos, touch=False, **more))
        time.sleep(0.12)

    def script(m):
        box = m.box
        time.sleep(0.2)
        box["mirror"], box["reconnecting"], box["status"] = None, "x", "Reconnecting..."
        box["reconnect_since"] = time.perf_counter() - 100
        box["error"] = RuntimeError("Couldn't reach your iPhone over Wi-Fi")
        wait_until(lambda: drawn.get("level") == 1.0, what="the card, all the way in")
        retry, help_ = drawn["hits"]["retry"].center, drawn["hits"]["help"].center
        send(pygame.MOUSEBUTTONDOWN, retry)
        assert drawn["pressed"] == "retry" and "retry_now" not in box
        send(pygame.MOUSEMOTION, help_)
        assert drawn["pressed"] is None  # dragged off: let go here, nothing happens
        send(pygame.MOUSEBUTTONUP, help_)
        assert "retry_now" not in box
        send(pygame.MOUSEBUTTONDOWN, retry)
        send(pygame.MOUSEBUTTONUP, retry)
        assert box.pop("retry_now") is True
        retried.set()

    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True})
    assert retried.is_set() and opened == []
    assert H and W
