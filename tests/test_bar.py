"""The bar redesigned (roadmap 10g, 2026-12-22): what fits at each width, the phone's sizes unchanged by the taller bar,
taps where they were, a button pressed and moved moves the window, the dot of the faded bar, the title, the quieter bar."""

import functools
import sys
import time

import pygame
import pytest

from phonyscreen import bardot, chrome, inputs, minimize, models, pillfade, placement, sizing, style, viewer, winwindow
from tests.test_overlays import run_window
from tests.windowloop import wait_until

SCALES = (1.0, 1.25, 1.5, 1.75, 2.0, 2.25, 2.5)
CFG = {"tips_shown": True, "keys_note_shown": True, "bar_note_shown": True}
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture(autouse=True)
def origin():
    """The window loops here leave the phone's top where theirs was; other test files take it as they're loaded."""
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


# -- the phone's sizes: none changed (owner 2026-12-22: "no size different from today's") --------------------------------
def size_of_083(content_h, work_h, ui):
    """0.8.3's sizes, written out here so a change to sizing.py shows: Small / Medium / Large -> (height, 1/k or 0)."""
    guess = max(12, min(20, round(min(int(work_h * 0.33), work_h) * 0.035)))
    avail = max(360, work_h - (max(1, round(32 * ui)) + max(1, round(6 * ui))) - 2 * guess - 12)
    return presets_of_083(content_h, avail), avail


@functools.lru_cache(maxsize=None)
def presets_of_083(content_h, avail):
    shares = {"small": 0.5, "medium": 0.7, "large": 0.88}
    share = {m: max(360, min(avail, round(avail * s))) for m, s in shares.items()}
    sharp = [(k, round(content_h / k)) for k in (1, 2, 3, 4) if 360 <= round(content_h / k) <= avail]
    out = {}
    for m, t in share.items():
        best = min(sharp, key=lambda kh: abs(kh[1] - t), default=None)
        out[m] = (best[1], best[0]) if best and abs(best[1] - t) <= 0.15 * t else (t, 0)
    for a, b in (("small", "medium"), ("medium", "large")):
        if out[a][1] and out[a][1] == out[b][1]:
            off = {m: abs(out[m][0] - share[m]) / share[m] for m in (a, b)}
            loser = a if off[a] > off[b] else b
            out[loser] = (share[loser], 0)
    return out


@functools.lru_cache(maxsize=None)
def presets_now(content_h, avail):
    return sizing.preset_heights(content_h, avail)


def test_no_size_differs_from_0_8_3_on_any_screen():
    """Every iPhone model, every work area from 700 to 2880 px high, 100-250 %: the same three sizes, and the window fits
    the work area (0.8.3's did), the gap and the bar never under what they may give."""
    gave = checked = 0
    for short, tall in models.DISPLAYS:
        for ui in SCALES:
            room, top = chrome.sizing_room(ui), chrome.origin_y(ui)
            lowest = chrome.px(chrome.MIN_BAR_H, ui) + chrome.px(chrome.MIN_GAP, ui)
            floor = sizing.min_height(ui)
            for work in range(700, 2881):
                was, _avail = size_of_083(tall, work, ui)
                now = presets_now(tall, sizing.available(work, room, viewer.bezel_width(int(work * 0.33), work)))
                assert now == was, (short, tall, ui, work)
                for h, _k in now.values():
                    if h < floor:
                        continue  # (the app's smallest phone is taller: its size is set by that, as in 0.8.3)
                    disp = (round(h * short / tall), h)
                    bz = viewer.bezel_width(*disp)
                    give = chrome.squeeze(disp, bz, ui, work)
                    assert top - give + h + 2 * bz <= work and top - give >= lowest, (short, tall, ui, work, h, give)
                    gave += give > 0
                    checked += 1
    assert checked > 400_000 and gave > 500  # (it does happen)


@pytest.mark.parametrize("ui", SCALES)
def test_the_gap_gives_first_then_the_bar(ui):
    disp, bz = (603, 1311), 20
    full = chrome.compute(disp, bz, ui)
    assert (full.bar.h, full.y0 - full.bar.bottom) == (chrome.px(40, ui), chrome.px(6, ui))
    gap = chrome.px(6, ui) - chrome.px(4, ui)
    most = gap + chrome.px(40, ui) - chrome.px(35, ui)
    for short in range(0, most + 3):
        give = chrome.squeeze(disp, bz, ui, full.size[1] - short)
        lay = chrome.compute(disp, bz, ui, squeezed=give)
        if short > most:
            assert give == 0  # it wouldn't fit anyway: the bar stays as it is
            continue
        assert give == short and lay.size[1] == full.size[1] - short
        assert full.y0 - full.bar.bottom - (lay.y0 - lay.bar.bottom) == min(short, gap)  # the gap first
        assert lay.bar.h >= chrome.px(35, ui) and lay.y0 - lay.bar.bottom >= chrome.px(4, ui)


# -- what fits ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ui", SCALES)
@pytest.mark.parametrize("mini", [False, True])
def test_every_width_shows_whole_buttons_or_moves_them_to_the_menu(ui, mini):
    seen = set()
    for w in range(round((138 if mini else 165) * ui), round(620 * ui), max(1, round(ui))):
        disp = (w, round(w * 2.174))
        lay = chrome.compute(disp, viewer.bezel_width(*disp), ui, mini=mini)
        assert lay.frame.left == 0 and lay.frame.left <= lay.bar.left and lay.bar.right <= lay.frame.right
        for locked in (False, True):
            st = chrome.BarState(mini=mini, locked=locked)
            rects = chrome.bar_rects(lay, st)
            order = list(rects.values())
            assert all(a.right <= b.left for a, b in zip(order, order[1:])) and all(lay.bar.contains(r) for r in order)
            assert {r.w for n, r in rects.items() if n != "title"} == {lay.button}
            assert lay.button >= int((26 if ui <= 1.5 else 24.5) * ui)  # (the smallest phones: a few px less from 175 %)
            pad = chrome.px(chrome.PAD, ui)
            assert order[0].left - lay.bar.left == pad and lay.bar.right - order[-1].right == pad, (w, ui)
            assert all(r.h == lay.bar.h for r in order)  # the bar's full height to hit
            assert ("keypad" in rects) is locked
            assert list(rects)[-2:] == (["expand", "close"] if mini else ["minimize", "close"])
        if not mini:
            menu = {k for k, _l, _i in chrome.menu_items(chrome.BarState(), chrome.missing(lay))}
            for name in ("rotate", "photos", "settings"):
                assert (name in chrome.bar_rects(lay, chrome.BarState())) != (name in menu)  # one place, always
            assert {"home", "switcher", "more"} <= set(chrome.bar_rects(lay, chrome.BarState()))
            seen.add(lay.buttons)
    assert mini or len(seen) == 5  # each of the table's sets (twice two rows share one)


@pytest.mark.parametrize("width, items, title", [
    (409, "home switcher rotate photos settings more", True), (408, "home switcher rotate photos settings more", True),
    (341, "home switcher rotate photos settings more", True), (340, "home switcher rotate settings more", True),
    (313, "home switcher rotate settings more", True), (312, "home switcher rotate more", True),
    (285, "home switcher rotate more", True), (284, "home switcher rotate more", False),
    (241, "home switcher rotate more", False), (213, "home switcher rotate more", False),
    (212, "home switcher more", False), (190, "home switcher more", False)])
def test_the_owners_table(width, items, title):
    lay = chrome.compute((width - 24, 700), 12, 1.0)
    assert list(chrome.bar_rects(lay, chrome.BarState()))[1:-2] == items.split() and bool(lay.title) is title
    assert lay.button == (32 if width >= 409 else 28)
    # Volume's place stays empty and moves the window until 10e
    if "volume" in lay.buttons:
        at = (lay.bar.x + 4 + (lay.title or lay.sign) + lay.button * lay.buttons.index("volume") + 5, lay.bar.centery)
        assert chrome.bar_hit(lay, chrome.BarState(), at) == "drag"


# -- taps stay where they were ------------------------------------------------------------------------------------
@pytest.mark.parametrize("ui", SCALES)
def test_a_tap_lands_on_the_same_point_of_the_phone(ui):
    before = inputs.phone_origin_y()
    try:
        for h, mini in ((360, False), (656, False), (874, False), (1311, False), (300, True), (595, True)):
            for disp in ((round(h * 0.46), h), (h, round(h * 0.46))):
                bz = viewer.bezel_width(*disp)
                for squeezed in (0,) if mini else (0, 3):
                    lay = chrome.compute(disp, bz, ui, mini=mini, squeezed=squeezed)
                    inputs.set_phone_origin_y(lay.y0)
                    for fx, fy in ((0, 0), (0.5, 0.5), (0.03, 0.97), (0.999, 0.999)):
                        want = (int(fx * disp[0]), int(fy * disp[1]))
                        at = (lay.screen.x + want[0], lay.screen.y + want[1])
                        assert inputs.window_to_picture(at, disp, bz) == want
                        assert chrome.bar_hit(lay, chrome.BarState(mini=mini), at) is None
    finally:
        inputs.set_phone_origin_y(before)


# -- the title -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ui", SCALES)
def test_every_model_fits_the_title(fonts, ui):
    from pymobiledevice3.irecv_devices import IRECV_DEVICES

    names = {models.model_name(d.product_type) for d in IRECV_DEVICES
             if d.product_type.startswith("iPhone") and int(d.product_type[6:].split(",")[0]) >= 12}
    assert "iPhone 17 Pro Max" in names
    fs, room = max(11, round(13 * ui)), chrome.px(72, ui) - chrome.px(5, ui)
    for name in names:
        shown = chrome._fit_title(name, fs, room)
        assert shown in (name, name.split(" ", 1)[1]), (name, shown)  # whole, or without "iPhone": never cut
        assert style.measure(shown, fs, "semibold") <= room


def test_title_words():
    say = lambda **k: chrome.title_lines(chrome.BarState(**k))  # noqa: E731
    assert say() == ("iPhone", "Searching", "search")
    assert say(model="iPhone 17", link="wifi") == ("iPhone 17", "Wi-Fi", "wifi")
    assert say(model="iPhone 17", link="usb")[1:] == ("USB", "usb")
    assert say(model="iPhone 17", lost=True) == ("iPhone 17", "Searching", "warning")


def test_a_quieter_bar_behind_another_window(fonts):
    lay = chrome.compute((420, 912), 15, 1.0)

    def brightest(name, **k):
        s = pygame.Surface(lay.size, pygame.SRCALPHA)
        chrome.draw_bar(s, lay, chrome.BarState(model="iPhone 17", link="wifi", **k))
        r = chrome.bar_rects(lay, chrome.BarState())[name]
        return max(sum(s.get_at((x, y))[:3]) for x in range(r.left, r.right) for y in range(r.top, r.bottom))

    for name in ("title", "home", "settings", "close"):
        assert brightest(name, inactive=True) < 480 < brightest(name)
    assert brightest("home", inactive=True, hover="home") > 700  # the one under the pointer lights up


def test_update_and_recording_dots(fonts):
    wide, narrow = chrome.compute((420, 912), 15, 1.0), chrome.compute((280, 608), 12, 1.0)
    st = chrome.BarState
    assert chrome.update_on(wide, st(update=True)) == "settings" == chrome.update_on(wide, st(update=True, recording=True))
    assert chrome.update_on(narrow, st(update=True)) == "more"
    assert chrome.update_on(narrow, st(update=True, recording=True)) is None  # red comes first on the "⋯" ...

    def blue_row(state):
        s = pygame.Surface(narrow.size, pygame.SRCALPHA)
        chrome.draw_menu(s, narrow, state)
        r = chrome.menu_rects(narrow, state)[1]["settings"]
        return sum(1 for x in range(r.left, r.right) for y in range(r.top, r.bottom)
                   if (c := s.get_at((x, y)))[2] > 200 and c[0] < 80)

    assert blue_row(st(update=True, recording=True)) > 10 and blue_row(st()) == 0  # ... the row keeps the blue one


# -- the remembered menu --------------------------------------------------------------------------------------------
def test_the_menu_is_laid_out_once_until_something_changes(fonts, monkeypatch):
    calls = []
    real = chrome._menu_plan
    monkeypatch.setattr(chrome, "_menu_plan", lambda lay, st: (calls.append(1), real(lay, st))[1])
    base = dict(disp=(280, 608), bz=12, ui=1.0)
    lay, st = chrome.compute(**base), chrome.BarState()
    chrome.menu_plan(lay, st)

    def again(lay2, st2):
        """How often it's measured anew, and what's remembered is what a fresh one would be."""
        calls.clear()
        plan = chrome.menu_plan(lay2, st2)
        n = len(calls)
        chrome.menu_plan(lay2, st2)
        assert len(calls) == n
        assert plan == real(lay2, st2)
        return n

    assert again(lay, st) == 0
    assert again(chrome.compute(**base), chrome.BarState(hover="home", menu_on=True, update=True, link="usb")) == 0
    assert again(chrome.compute(**{**base, "disp": (300, 652)}), st) == 1  # the picture's size
    assert again(chrome.compute(**{**base, "disp": (608, 280)}), st) == 1  # a turn
    assert again(chrome.compute(**{**base, "ui": 1.25}), st) == 1  # Windows' scaling
    assert again(chrome.compute(**{**base, "bz": 14}), st) == 1  # the frame
    assert again(chrome.compute(**base, squeezed=2), st) == 1  # a lower bar
    assert again(lay, chrome.BarState(recording=True)) == 1
    assert again(lay, chrome.BarState(keys="fkeys")) == 1
    assert again(lay, st) == 1
    style.reset()  # the font: a new window
    assert again(lay, st) == 1
    corner = models.corner_fraction()
    monkeypatch.setattr(models, "corner_fraction", lambda size=None: corner * 0.6)  # another iPhone's corners
    assert again(lay, st) == 1


@pytest.mark.parametrize("h, ui", [(656, 1.5), (874, 2.0), (475, 1.0)])
def test_small_shows_every_key(fonts, h, ui):
    """10g: only the smallest phone, upright, has no room for the shortcut labels (Small at 150 % missed by 5 px)."""
    disp = (round(h * 1206 / 2622), h)
    lay = chrome.compute(disp, viewer.bezel_width(*disp), ui)
    plan = chrome.menu_plan(lay, chrome.BarState())
    assert plan.labels == {k: t for k, t, _i in chrome.menu_items(chrome.BarState(), chrome.missing(lay))}
    assert lay.screen.contains(plan.box) and plan.box.left - lay.screen.left >= chrome.px(3, ui)


# -- dragging by a button (owner 2026-12-22) -------------------------------------------------------------------------
def test_how_far_is_a_drag():
    for ui in SCALES:
        for touch, far in ((False, 6), (True, 14)):
            assert not chrome.dragged((100, 20), (100 + int(far * ui), 20), ui, touch)
            assert not chrome.dragged((100, 20), (100 + int(far * ui / 2), 20 - int(far * ui / 2)), ui, touch)
            assert chrome.dragged((100, 20), (100 - int(far * ui) - 1, 20), ui, touch)


def _bar_window(monkeypatch, tmp_path, play, mini=False):
    """The real window: ``play(rects, send, acted)``; what its bar did and how often Windows' move loop started."""
    did = {"drags": 0, "minimized": 0, "hidden": 0, "moves": []}
    monkeypatch.setattr(viewer, "start_window_drag", lambda: did.__setitem__("drags", did["drags"] + 1))
    monkeypatch.setattr(minimize.Minimizer, "minimize", lambda self, hwnd: did.__setitem__("minimized", did["minimized"] + 1))
    monkeypatch.setattr(minimize.Minimizer, "begin_morph", lambda self, *a, **k: False)
    last = {}
    real = chrome.draw_bar

    def draw(surf, lay, st):
        last.update(rects=chrome.bar_rects(lay, st), lay=lay, st=st)
        real(surf, lay, st)

    monkeypatch.setattr(chrome, "draw_bar", draw)

    def send(kind, pos, down=True):
        extra = {"rel": (0, 0), "buttons": (int(down), 0, 0)} if kind == pygame.MOUSEMOTION else {"button": 1}
        pygame.event.post(pygame.event.Event(kind, pos=pos, touch=False, **extra))

    def script(mirror):
        wait_until(lambda: "rects" in last, what="the bar drawn")
        mirror.posted.clear()
        play(last, send, did, mirror)
        time.sleep(0.3)
        did["posted"] = [e for _t, e in mirror.posted if e[0] in ("button", "app_switcher", "touch")]
        did["quit"] = pygame.display.get_surface() is None

    run_window(monkeypatch, tmp_path, script, cfg={**CFG, "mini": mini, "settings": {"hide_bar": "off", "mini_snap": False}})
    return did


def _press_move_release(send, start, *path):
    send(pygame.MOUSEBUTTONDOWN, start)
    time.sleep(0.05)
    for pos in path:
        send(pygame.MOUSEMOTION, pos)
        time.sleep(0.03)
    send(pygame.MOUSEBUTTONUP, path[-1] if path else start)
    time.sleep(0.2)


@windows_only
@pytest.mark.parametrize("mini", [False, True], ids=["full", "mini"])
def test_a_shaky_click_presses_and_a_drag_never_does(monkeypatch, tmp_path, mini):
    def play(last, send, did, mirror):
        home = last["rects"]["home"].center
        _press_move_release(send, home, (home[0] + 3, home[1] + 2), (home[0] - 4, home[1] - 3), (home[0] + 2, home[1]))
        did["after_shaky"] = (did["drags"], [e for _t, e in mirror.posted if e[0] == "button"][:1])
        for name in [n for n in last["rects"] if n != "title"]:  # each of them, Close and Minimize too
            at = last["rects"][name].center
            before = did["drags"]
            mirror.posted.clear()
            _press_move_release(send, at, (at[0] + 4, at[1]), (at[0] + 9, at[1]), at)  # (back over the button: still a drag)
            did.setdefault("per", {})[name] = (did["drags"] - before, [e for _t, e in mirror.posted if e[0] != "focus_lost"])
        st = last["st"]
        did["state"] = (st.menu_on, st.settings_on, st.photos_on, st.turn, st.mini, st.pressed)

    did = _bar_window(monkeypatch, tmp_path, play, mini)
    drags, home = did["after_shaky"]
    assert drags == 0 and home, did  # Home pressed
    assert {n for n in did["per"]} >= ({"home", "rotate", "expand", "close"} if mini else
                                       {"home", "switcher", "rotate", "photos", "settings", "more", "minimize", "close"})
    for name, (drag, posted) in did["per"].items():
        assert drag == 1 and not [e for e in posted if e[0] in ("button", "app_switcher", "touch")], (name, did)
    assert did["minimized"] == 0 and did["state"] == (False, False, False, 0, mini, None) and not did["quit"]


@windows_only
def test_the_title_and_the_empty_place_move_the_window_at_once(monkeypatch, tmp_path):
    def play(last, send, did, mirror):
        lay = last["lay"]
        for at in (last["rects"]["title"].center, (last["rects"]["rotate"].right + 5, lay.bar.centery)):
            _press_move_release(send, at)

    assert _bar_window(monkeypatch, tmp_path, play)["drags"] == 2


@windows_only
def test_a_finger_moves_the_window_by_a_button_and_a_tap_presses(monkeypatch, tmp_path):
    where = {"xy": (300, 200)}
    got = {}

    def move(hwnd, x, y):
        where["xy"] = (x, y)

    def play(last, send, did, mirror):
        w, h = pygame.display.get_surface().get_size()
        monkeypatch.setattr(winwindow, "window_rect", lambda hwnd: (*where["xy"], where["xy"][0] + w, where["xy"][1] + h))
        monkeypatch.setattr(winwindow, "move_window", move)
        start = where["xy"]

        def finger(kind, screen):  # as Windows reports it: a place on the screen, measured from the window
            x, y = screen[0] - where["xy"][0], screen[1] - where["xy"][1]
            pygame.event.post(pygame.event.Event(kind, touch_id=1, finger_id=7, x=(x + 0.5) / w, y=(y + 0.5) / h, dx=0,
                                                 dy=0, pressure=1.0))
            time.sleep(0.06)

        close = last["rects"]["close"].center
        on = (start[0] + close[0], start[1] + close[1])
        finger(pygame.FINGERDOWN, on)
        finger(pygame.FINGERMOTION, (on[0] + 10, on[1] + 5))
        got["shaky"] = where["xy"]
        finger(pygame.FINGERMOTION, (on[0] + 20, on[1]))  # past 14 px: held from here
        for dx, dy in ((60, 30), (100, 80), (90, 70)):
            finger(pygame.FINGERMOTION, (on[0] + dx, on[1] + dy))
        finger(pygame.FINGERUP, (on[0] + 90, on[1] + 70))
        got["moved"] = (where["xy"][0] - start[0], where["xy"][1] - start[1])
        got["alive"] = pygame.display.get_surface() is not None
        home, now = last["rects"]["home"].center, where["xy"]
        for kind, d in ((pygame.FINGERDOWN, 0), (pygame.FINGERMOTION, 9), (pygame.FINGERUP, 9)):
            finger(kind, (now[0] + home[0] + d, now[1] + home[1]))
        got["home"] = [e for _t, e in mirror.posted if e[0] == "button"]
        got["stayed"] = where["xy"] == now

    did = _bar_window(monkeypatch, tmp_path, play)
    assert got["shaky"] == (300, 200) and got["moved"] == (70, 70) and got["alive"], got  # with the finger, no jump
    assert got["home"] and got["stayed"], got  # a tap that slides 9 px is a tap
    assert did["drags"] == 0 and not [e for e in did["posted"] if e[0] == "touch"]


@windows_only
def test_a_press_counts_for_the_button_that_was_drawn(monkeypatch, tmp_path):
    """The iPhone locks between the drawing and the press: App Switcher was there, not the keypad."""
    def play(last, send, did, mirror):
        at = last["rects"]["switcher"].center
        send(pygame.MOUSEBUTTONDOWN, at)
        time.sleep(0.1)
        mirror.backlight = "off"  # locks while the button is held
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        wait_until(lambda: "keypad" in last["rects"], what="the keypad on the bar")
        assert last["rects"]["keypad"].center == at  # in its place
        send(pygame.MOUSEBUTTONUP, at)
        time.sleep(0.2)
        did["keypad"] = last["st"].keypad_on

    did = _bar_window(monkeypatch, tmp_path, play)
    assert ("app_switcher",) in did["posted"] and not did["keypad"]


@windows_only
def test_no_move_loop_once_the_button_is_up(monkeypatch):
    """A flick handled late: Windows' loop would hold the window on the pointer until the next click."""
    import ctypes

    sent = []
    monkeypatch.setattr(ctypes.windll.user32, "SendMessageW", lambda *a: sent.append(a), raising=False)
    monkeypatch.setattr(ctypes.windll.user32, "ReleaseCapture", lambda *a: None, raising=False)
    monkeypatch.setattr(pygame.display, "get_wm_info", lambda: {"window": 1})
    for down, n in ((False, 0), (True, 1)):
        monkeypatch.setattr(placement, "left_button_down", lambda: down)
        placement.start_window_drag()
        assert len(sent) == n


# -- the dot -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ui", SCALES)
@pytest.mark.parametrize("mini", [False, True])
def test_the_dots_place_and_picture(fonts, ui, mini):
    lay = chrome.compute((round(200 * ui), round(434 * ui)), 12, ui, mini=mini)
    r = chrome.dot_rect(lay)
    assert r.w == chrome.px(44, ui) and r.h == lay.bar.h and lay.bar.contains(r) and abs(r.centerx - lay.bar.centerx) <= 1
    pic = bardot.picture(r.w, r.h, ui)
    assert min(pic.get_at((x, y))[3] for x in range(0, r.w, 3) for y in range(0, r.h, 3)) >= 1  # all of it takes clicks
    assert pic.get_at((1, 1))[3] == 1 and pic.get_at((r.w // 2, r.h // 2))[3] == 255  # only the dot shows


@windows_only
def test_the_dots_window_takes_clicks_and_follows():
    """A real one on a window of our own: hit there, never focused, moving with its owner, hidden with it."""
    import ctypes

    from phonyscreen import pillcatch

    if minimize._W is None:
        pytest.skip("no window station")
    u = pillcatch._user32()
    u.GetWindowRect.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(ctypes.wintypes.RECT)]
    inst = u._k32.GetModuleHandleW(None)
    owner = u.CreateWindowExW(0x80 | 0x08000000, "STATIC", None, 0x80000000, 200, 200, 300, 500, None, None, inst, None)
    got = []
    dot = bardot.Dot(owner, lambda kind, x, y: got.append((kind, x, y)))
    try:
        u.ShowWindow(owner, 4)
        lay = chrome.compute((276, 470), 12, 1.0)
        dot.update(lay)
        assert not u.IsWindowVisible(dot.hwnd)  # not until the bar fades
        dot.show(True, animate=False)
        r = ctypes.wintypes.RECT()
        u.GetWindowRect(dot.hwnd, ctypes.byref(r))
        d = chrome.dot_rect(lay)
        assert (r.left, r.top, r.right, r.bottom) == (200 + d.x, 200 + d.y, 200 + d.right, 200 + d.bottom)
        assert u.IsWindowVisible(dot.hwnd) and not minimize._W.u.GetWindowLongPtrW(dot.hwnd, -20) & 0x20  # not click-through
        assert u.SendMessageW(dot.hwnd, pillcatch.WM_MOUSEACTIVATE, owner, 0) == pillcatch.MA_NOACTIVATE
        u.SendMessageW(dot.hwnd, pillcatch.WM_LBUTTONDOWN, 1, (4 << 16) | 3)
        u.SendMessageW(dot.hwnd, pillcatch.WM_LBUTTONUP, 0, (4 << 16) | 3)
        assert got == [("down", r.left + 3, r.top + 4), ("up", r.left + 3, r.top + 4)]
        for hook in list(minimize.POS_HOOKS):
            hook(owner, False, 260, 240, 0)  # the owner is about to move there
        u.GetWindowRect(dot.hwnd, ctypes.byref(r))
        assert (r.left, r.top) == (260 + d.x, 240 + d.y)
        dot.show(False, animate=False)
        assert not u.IsWindowVisible(dot.hwnd)
    finally:
        dot.close()
        u.DestroyWindow(owner)
    assert not [h for h in minimize.POS_HOOKS if getattr(h, "__self__", None) is dot]


@windows_only
def test_the_dot_and_the_catcher_each_get_their_own_clicks():
    """One window class, one procedure (Windows keeps the first): with one per catcher, the second one's messages went to
    the first, and crashed the process once that was gone."""
    import gc

    from phonyscreen import pillcatch

    u = pillcatch._user32()
    owner = u.CreateWindowExW(0x80 | 0x08000000, "STATIC", None, 0x80000000, 200, 200, 300, 500, None, None,
                              u._k32.GetModuleHandleW(None), None)
    try:
        for _ in range(3):
            got = []
            dot = bardot.Dot(owner, lambda kind, x, y: got.append(("dot", kind)))
            dot.update(chrome.compute((276, 470), 12, 1.0))
            catcher = pillcatch.Catcher(owner, lambda kind, x, y: got.append(("bar", kind)))
            catcher.place((210, 210, 100, 30))
            for hwnd in (catcher.hwnd, dot.hwnd):
                u.SendMessageW(hwnd, pillcatch.WM_LBUTTONDOWN, 1, 0)
                assert (catcher.captured, dot.win.mouse.captured) == ((True, False) if hwnd == catcher.hwnd else (False, True))
                u.SendMessageW(hwnd, pillcatch.WM_LBUTTONUP, 0, 0)
            assert got == [("bar", "down"), ("bar", "up"), ("dot", "down"), ("dot", "up")]
            dot.close()
            del dot
            gc.collect()
            u.SendMessageW(catcher.hwnd, pillcatch.WM_MOUSEMOVE, 0, 0)  # (still there, the first one gone)
            catcher.close()
            assert not pillcatch._CATCHERS
    finally:
        u.DestroyWindow(owner)


@windows_only
def test_a_finger_on_the_bar_acts_while_windows_hello_covers_the_phone(monkeypatch, tmp_path):
    from phonyscreen import hello

    monkeypatch.setattr(hello, "availability", lambda: "available")
    monkeypatch.setattr(hello, "verify", lambda hwnd: "canceled")
    monkeypatch.setenv("PHONYSCREEN_NO_HELLO_CHECK", "1")
    last, real = {}, chrome.draw_bar
    monkeypatch.setattr(chrome, "draw_bar", lambda s, lay, st: (last.update(rects=chrome.bar_rects(lay, st), st=st),
                                                                real(s, lay, st)))
    monkeypatch.setattr(minimize.Minimizer, "begin_morph", lambda self, *a, **k: False)

    def script(mirror):
        wait_until(lambda: "rects" in last, what="the bar drawn")
        w, h = pygame.display.get_surface().get_size()
        x, y = last["rects"]["settings"].center
        for kind in (pygame.FINGERDOWN, pygame.FINGERUP):
            pygame.event.post(pygame.event.Event(kind, touch_id=1, finger_id=4, x=(x + 0.5) / w, y=(y + 0.5) / h, dx=0, dy=0,
                                                 pressure=1.0))
            time.sleep(0.1)
        wait_until(lambda: last["st"].settings_on, 5, "Settings open")

    run_window(monkeypatch, tmp_path, script, cfg={**CFG, "settings": {"hello": True, "hide_bar": "off"}})


class FakeDot:
    last = None

    def __init__(self, owner, on_mouse):
        self.on_mouse, self.on, self.pic, self.hwnd, self.log = on_mouse, False, None, None, []
        FakeDot.last = self

    def update(self, lay):
        self.lay = lay

    def show(self, on, animate=True):
        if on != self.on:
            self.on = on
            self.log.append(on)

    def close(self):
        pass


@windows_only
@pytest.mark.parametrize("mini", [False, True], ids=["always", "mini"])
def test_a_click_on_the_dot_only_brings_the_bar_back(monkeypatch, tmp_path, mini):
    monkeypatch.setattr(pillfade, "HIDE_AFTER", 0.3)
    monkeypatch.setattr(winwindow, "is_on_screen", lambda hwnd: True)
    monkeypatch.setattr(winwindow, "pointer_client", lambda hwnd, also=(): None)  # a finger: no pointer comes near
    monkeypatch.setattr(winwindow, "screen_to_client", lambda hwnd, x, y: (x, y))
    monkeypatch.setattr(viewer, "apply_window_shape", lambda lay, bar=True: shapes.append(bar))
    monkeypatch.setattr(viewer.bardot, "Dot", FakeDot)
    monkeypatch.setattr(FakeDot, "last", None)  # (back to None after the test: it would keep this whole window alive)
    front = []
    monkeypatch.setattr(winwindow, "bring_forward", lambda hwnd: front.append(1))
    shapes, got = [], {}

    def script(mirror):
        wait_until(lambda: FakeDot.last.on and shapes and shapes[-1] is False, what="the bar faded to its dot")
        mirror.posted.clear()
        lay = FakeDot.last.lay
        at = chrome.dot_rect(lay).center
        got["under"] = chrome.bar_hit(lay, chrome.BarState(mini=mini), at)
        FakeDot.last.on_mouse("down", *at)
        FakeDot.last.on_mouse("up", *at)
        wait_until(lambda: shapes[-1] is True, what="the bar back")
        got["dot"] = FakeDot.last.on
        time.sleep(0.15)
        got["posted"] = [e for _t, e in mirror.posted if e[0] in ("button", "app_switcher", "touch")]
        wait_until(lambda: shapes[-1] is False, what="the bar fading again")

    run_window(monkeypatch, tmp_path, script, cfg={**CFG, "mini": mini, "settings": {"hide_bar": "always"}})
    assert got["posted"] == [] and got["dot"] is False and front == [], got
