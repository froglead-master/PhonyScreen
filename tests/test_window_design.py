"""v0.1.0 window design: real iPhone shapes, sizes and sharp sizes, the pill / panel layout (it must
fit a 13-14" laptop at 125-150 %), the settings panel, setup flow, battery, screenshots and
recordings."""

import os
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import mirror
from phonyscreen import capture, chrome, models, sizing, style, viewer  # noqa: E402
from phonyscreen import panel as setpanel  # noqa: E402
from phonyscreen.setupwin import SetupError, SetupFlow  # noqa: E402

FRAME = (1216, 2656, 1206, 2622)  # iPhone 17 stream: coded size, visible size


@pytest.fixture
def fonts():
    """The "⋯" menu's layout measures its words (v0.8.3)."""
    pygame.font.init()
    style.reset()


# -- real iPhone shapes ---------------------------------------------------------------------------
def test_corner_radius_comes_from_the_model():
    assert models.corner_fraction((1206, 2622)) == pytest.approx(62 * 3 / 1206)  # iPhone 17: 62 pt
    assert models.corner_fraction((1179, 2556)) == pytest.approx(55 * 3 / 1179)  # iPhone 15 / 16: 55 pt
    assert models.corner_fraction((2622, 1206)) == models.corner_fraction((1206, 2622))  # either orientation
    unknown = models.corner_fraction((1300, 2800))
    assert unknown == pytest.approx(models.corner_fraction((1206, 2622)))  # newest family's proportions


def test_screen_radius_follows_the_connected_phone():
    models.set_display((1170, 2532))  # iPhone 12-14: 47.33 pt
    try:
        assert viewer.screen_radius(390, 844) == pytest.approx(47.33, abs=0.05)
    finally:
        models.set_display(models.DEFAULT_DISPLAY)
    assert viewer.screen_radius(402, 874) == pytest.approx(62.0, abs=0.05)


def test_physical_size():
    assert models.screen_height_inches((1206, 2622)) == pytest.approx(2622 / 460)
    assert sizing.actual_height(None) is None
    assert sizing.actual_height(166.0, (1206, 2622)) == round(2622 / 460 * 166)  # 14" 1920x1200 laptop


# -- sizes ----------------------------------------------------------------------------------------
def test_sharp_plan_is_an_exact_fraction_of_the_phone_pixels():
    for k in (1, 2, 3):
        out_w, out_h, vw, vh, sharp = sizing.plan(*FRAME, round(2622 / k))
        assert sharp and vh == round(2622 / k) and vw == round(1206 / k)
    out_w, out_h, vw, vh, sharp = sizing.plan(*FRAME, 700)
    assert not sharp and abs(vh - 700) <= 3 and out_w % 2 == 0
    assert vw / vh == pytest.approx(1206 / 2622, abs=0.004)


def test_free_sizes_are_fine_grained():
    heights = {sizing.plan(*FRAME, h)[3] for h in range(600, 700)}
    assert len(heights) >= 20  # ~4-5 px steps (even widths), not the old 64 px width steps (~140 px)


def test_sharp_sizes_and_targets():
    avail, actual = 996, sizing.actual_height(166.0, (1206, 2622))
    assert [k for k, _h in sizing.sharp_heights(2622, avail)] == [3, 4]  # 1:1 and 1/2 (1311 px) don't fit 1080p
    assert [k for k, _h in sizing.sharp_heights(2622, 1392)] == [2, 3, 4]  # 1440p
    assert sizing.target_height("sharp3", 0.7, 2622, avail, actual) == 656  # a v0.2.1 save is "medium" now
    assert sizing.target_height("medium", 0.3, 2622, avail, actual) == 656  # 1080p: medium is the sharp 1/4
    assert sizing.target_height("small", 0.3, 2622, avail, actual) == round(avail * 0.5)  # no sharp size near
    assert sizing.target_height("actual", 0.7, 2622, avail, None) == round(avail * 0.7)  # no size known: free
    assert sizing.target_height("", 5.0, 2622, avail, actual) == avail  # never bigger than the monitor


# -- layout ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("work,ui", [((1920, 1032), 1.5), ((1920, 1152), 1.5), ((1920, 1032), 1.25),
                                     ((1366, 728), 1.0), ((2560, 1552), 1.5)])
def test_panel_open_fits_a_laptop_screen(work, ui):
    """13-14" laptops at 125-150 % (and a small 1366x768 one): phone at the default size, panel open."""
    avail = sizing.available(work[1], chrome.origin_y(ui), 15)
    h = sizing.target_height("medium", 0.7, 2622, avail, None)
    _ow, _oh, vw, vh, _ = sizing.plan(*FRAME, h)
    bz = viewer.bezel_width(vw, vh)
    lay = chrome.compute((vw, vh), bz, ui, panel_open=True)
    assert lay.size[0] <= work[0] and lay.size[1] <= work[1]
    lay_land = chrome.compute((vh, vw), bz, ui, panel_open=True)
    assert lay_land.size[0] <= work[0] + 200 * ui  # landscape at the default size: about the screen width


def test_pill_above_the_phone_in_both_orientations():
    for disp in ((420, 912), (912, 420)):
        lay = chrome.compute(disp, 15, 1.0)
        assert lay.y0 == chrome.origin_y(1.0) and lay.bar.bottom <= lay.frame.top
        assert lay.frame.left <= lay.bar.left and lay.bar.right <= lay.frame.right  # never wider than the phone
        assert lay.size == (lay.frame.w, lay.frame.bottom)
    p = chrome.compute((420, 912), 15, 1.0, panel_open=True)
    assert p.panel.left > p.frame.right and p.panel.top == 0
    assert chrome.compute((420, 912), 15, 1.5).y0 == round(chrome.BAR_H * 1.5) + round(chrome.GAP * 1.5)


def test_pill_items_and_keypad_only_while_locked(fonts):
    lay = chrome.compute((420, 912), 15, 1.0)
    st = chrome.BarState()
    items = chrome.bar_items(lay, st)
    for name in ("home", "switcher", "settings", "more", "minimize", "close"):
        assert name in items
    for name in ("keypad", "battery", "screenshot", "record", "volume", "grip"):
        assert name not in items  # keypad only while locked; Volume comes with 10e; the rest in the "⋯" menu
    # in groups (v0.7.3, review 2 N6): places on the iPhone, tools; a divider before each group but the first
    assert [k for k, _l, _i in chrome.menu_items(st)] == ["apps", "control_center", "notification_center", "screenshot",
                                                         "record", "mini"]
    assert chrome.menu_dividers(st) == ["screenshot"]
    box, rows = chrome.menu_rects(lay, st)
    gaps = [rows[b].top - rows[a].bottom for a, b in zip(list(rows), list(rows)[1:])]
    assert gaps == [0, 0, chrome.MENU_DIVIDER, 0, 0]  # (ui 1)
    assert box.contains(rows["mini"])
    st.locked = True
    assert "keypad" in chrome.bar_items(lay, st) and "switcher" not in chrome.bar_items(lay, st)  # in its place
    rects = chrome.bar_rects(lay, st)
    for name, r in rects.items():
        assert lay.bar.contains(r), name
        assert chrome.bar_hit(lay, st, r.center) == ("drag" if name == "title" else name)


@pytest.mark.parametrize("ui", [1.0, 1.25, 1.5, 2.0])
def test_pill_buttons_fit_the_smallest_phone(ui):
    h = sizing.min_height(ui)
    _ow, _oh, vw, vh, _ = sizing.plan(*FRAME, h)
    lay = chrome.compute((vw, vh), viewer.bezel_width(vw, vh), ui)
    rects = chrome.bar_rects(lay, chrome.BarState(locked=True))
    assert "keypad" in rects  # everything fits at the smallest size
    assert min(r.w for k, r in rects.items() if k != "title") >= round(28 * ui) - 2


@pytest.mark.parametrize("disp,ui", [((166, 360), 1.0), ((276, 600), 1.5), ((420, 912), 2.0), ((912, 420), 1.0)])
def test_pill_buttons_fit_a_small_window(disp, ui):
    lay = chrome.compute(disp, viewer.bezel_width(*disp), ui)
    st = chrome.BarState(locked=True)
    rects = chrome.bar_rects(lay, st)
    ordered = sorted(rects.values(), key=lambda r: r.left)
    assert all(lay.bar.contains(r) for r in ordered)
    assert all(a.right <= b.left for a, b in zip(ordered, ordered[1:]))
    assert min(r.w for k, r in rects.items() if k != "title") >= round(28 * ui)


def test_menu_has_screenshot_record_rotate(fonts):
    lay = chrome.compute((180, 392), 12, 1.0)  # (too narrow for Rotate, Photos and Settings on the bar)
    st = chrome.BarState(menu_on=True)
    box, rows = chrome.menu_rects(lay, st)
    assert lay.screen.contains(box)  # inside the window shape
    for key in ("screenshot", "record", "rotate", "photos", "settings"):
        assert chrome.menu_hit(lay, st, rows[key].center) == key
    st.recording = True
    assert "Stop recording" in dict((k, label) for k, label, _i in chrome.menu_items(st))["record"]


def _click(sp, key):
    """A press and a release on a page, button or chip (they act on release: roadmap 10b)."""
    sp.press(sp._hits[key].center)
    return sp.release_button(sp._hits[key].center)


# -- settings panel ---------------------------------------------------------------------------------
def _drawn_panel(page="General", h=640, ui=1.0):
    pygame.init()
    sp = setpanel.SettingsPanel(page=page)
    rect = pygame.Rect(0, 0, round(chrome.PANEL_W * ui), h)
    surf = pygame.Surface(rect.size, pygame.SRCALPHA)
    settings = dict(viewer.DEFAULT_SETTINGS)
    info = {"connection": [("Status", "Connected")], "status_short": "Connected · USB", "connected": True,
            "actual_ok": True, "sharp_ok": ("sharp3", "sharp4"), "captures": "C:\\x", "version": "0.1.0"}
    sp.draw(surf, rect, ui, settings, info)
    return sp, settings


def test_panel_toggles_slides_and_pages():
    sp, settings = _drawn_panel("Input")  # (Touch until v0.7)
    track, row = sp._sliders["scroll"]
    acts = sp.press((track.x + track.w // 2, track.centery))
    assert acts == [("set", "scroll", 0.45)]  # the middle is normal speed
    assert sp.motion((track.right + 50, track.centery), held=True) == [("set", "scroll", 1.0)]
    assert sp.release()
    sp.press(sp._hits["page:Sound"].center)
    sp.release_button(sp._hits["page:Sound"].center)  # (pages act on release: roadmap 10b)
    assert sp.page == "Sound"
    sp2, _ = _drawn_panel("Sound")
    assert sp2.press(sp2._hits["toggle:sound"].center) == []  # a switch changes on release (roadmap 10b)
    assert sp2.release_press(sp2._hits["toggle:sound"].center) == [("toggle", "sound")]
    sp3, _ = _drawn_panel("General")
    assert sp3.press(sp3._hits["seg:size_mode:actual"].center) == []  # a choice changes on release (roadmap 10b)
    assert sp3.release_press(sp3._hits["seg:size_mode:actual"].center) == [("set", "size_mode", "actual")]
    assert not any("sharp" in k for k in sp3._hits)  # one row of sizes (2026-12-10)
    sp4, _ = _drawn_panel("Tray and mini mode")
    sp4.press(sp4._hits["seg:tray_effect:genie"].center)
    assert sp4.release_press(sp4._hits["seg:tray_effect:genie"].center) == [("set", "tray_effect", "genie")]
    sp5, _ = _drawn_panel("Window")  # a page name from before v0.7 (still in a running window's state): its new page
    assert sp5.page == "General"


def test_panel_scrolls_when_short():
    sp, _ = _drawn_panel("Input", h=300, ui=1.5)
    assert sp._content_h > 300
    sp.wheel(-5, 1.5)
    assert sp.scroll > 0


def test_shortcuts_page_by_action():
    """Owner 2026-12-10: by action, then a picture per input side by side (its words on hover), keys on the
    action's line, and filters for the inputs this PC has."""
    rows = setpanel.page_rows("Input", {})  # its own page since 2026-12-10, with the speeds on Input since v0.7
    actions = [r.label for r in rows if r.kind == "action"]
    assert actions[:7] == ["Tap, drag", "Touch and hold", "Scroll", "Home", "App Switcher", "Back", "Zoom"]
    assert [r.key for r in rows[:2]] == ["scroll", "pinch_speed"]  # the two sliders first, never buried
    filters = next(r for r in rows if r.kind == "filters")
    assert all(on for *_, on in filters.options)  # nothing known: all inputs
    home = next(r for r in rows if r.kind == "tiles" and r.key == "Home")
    assert [icon for icon, *_ in home.options] == ["dev_mouse", "dev_touchpad", "dev_touch"]
    hold = next(r for r in rows if r.kind == "tiles" and r.key == "Touch and hold")
    assert [how for _, how, *_ in hold.options][:3] == ["Right-click", "Hold the button down", "Click with two fingers"]
    # right-click = Home (the setting): it moves to Home; middle-click shows with Lock only when it's on
    old = setpanel.page_rows("Input", {"right_click": "home", "middle_click_lock": True})
    home = next(r for r in old if r.kind == "tiles" and r.key == "Home")
    assert "Click with two fingers" in [how for _, how, *_ in home.options]  # Windows: a right-click = Home
    hold = next(r for r in old if r.kind == "tiles" and r.key == "Touch and hold")
    assert "Right-click" not in [how for _, how, *_ in hold.options]
    assert any(r.kind == "tiles" and r.key == "Lock / wake" for r in old)
    assert not any(r.kind == "tiles" and r.key == "Lock / wake" for r in rows)
    assert [r.key for r in rows if r.kind in ("seg", "toggle")] == ["shortcut_keys", "right_click", "middle_click_lock"]
    for r in rows:
        for name in r.icons:
            assert name in style._ICONS
        if r.kind == "tiles":
            for icon, how, frame, motion in r.options:
                assert {icon, frame, motion} <= set(style._ICONS) and how
    keys = {r.label: r.value for r in rows if r.kind == "action"}
    assert keys["Home"] == "Ctrl + 1, F1" and keys["App Switcher"] == "Ctrl + 2, F2" and keys["Lock / wake"] == "Ctrl + 7, F7"
    assert keys["Copy, paste"] == "Ctrl + C, Ctrl + V"
    more = {r.label: r.value for r in rows if r.kind == "key"}
    assert more["Ctrl + 4, F4"] == "Control Center" and more["Ctrl + Shift + 3"] == "iPhone's screenshot"
    assert not any(r.kind == "key" and "F1" in r.label.split(", ") for r in rows)  # with their action
    fk = {r.label: r.value for r in setpanel.page_rows("Input", {"shortcut_keys": "fkeys"}) if r.kind == "action"}
    assert fk["Home"] == "F1"
    assert setpanel.key_caps("Ctrl + C, Ctrl + V") == [("cap", "Ctrl"), ("sep", "+"), ("cap", "C"), ("gap", ""),
                                                      ("cap", "Ctrl"), ("sep", "+"), ("cap", "V")]
    sp, _ = _drawn_panel("Input", h=1800, ui=1.5)  # draws (every picture, keycaps) without errors
    assert sp._content_h > 600
    tile = next(k for k in sp._tips if k.startswith("tile:Home:"))
    sp.motion(sp._hits[tile].center, held=False)
    assert sp.hover == tile and sp._tips[tile][1] == "Mouse: Drag up from below the screen"
    assert any(r.kind == "info" and r.label == "Status" for r in setpanel.page_rows("About", {"connection": [("Status", "x")]}))


def test_shortcuts_show_the_inputs_this_pc_has():
    found = ("dev_touchpad", "dev_touch")  # the owner's Surface
    assert setpanel.shortcut_inputs(None, found) == found  # automatic
    assert setpanel.shortcut_inputs(None, ()) == ("dev_mouse", "dev_touchpad", "dev_touch")  # can't tell: all
    assert setpanel.shortcut_inputs(["dev_mouse"], found) == ("dev_mouse",)  # picked with the filters
    assert setpanel.shortcut_inputs(["bogus"], found) == found
    rows = setpanel.page_rows("Input", {"inputs_found": found})
    assert not any(icon == "dev_mouse" for r in rows if r.kind == "tiles" for icon, *_ in r.options)
    lock = rows.index(next(r for r in rows if r.kind == "action" and r.label == "Lock / wake"))
    assert rows[lock + 1].kind != "tiles"  # only the mouse's middle-click: just its key is left
    # the filters: a click turns one on / off and from then on it's the pick, never none
    pygame.init()
    sp = setpanel.SettingsPanel(page="Input")
    surf = pygame.Surface((round(chrome.PANEL_W * 1.0), 800), pygame.SRCALPHA)
    settings = dict(viewer.DEFAULT_SETTINGS)
    assert settings["shortcut_inputs"] is None
    sp.draw(surf, surf.get_rect(), 1.0, settings, {"inputs_found": found})
    assert _click(sp, "filter:dev_mouse") == [("set", "shortcut_inputs", ["dev_mouse", "dev_touchpad", "dev_touch"])]
    assert _click(sp, "filter:dev_touch") == [("set", "shortcut_inputs", ["dev_touchpad"])]
    settings["shortcut_inputs"] = ["dev_touch"]
    sp.draw(surf, surf.get_rect(), 1.0, settings, {"inputs_found": found})
    assert _click(sp, "filter:dev_touch") == []  # the last one stays
    assert viewer.load_settings({"shortcut_inputs": ["dev_touch", "x"]})["shortcut_inputs"] == ["dev_touch"]
    assert viewer.load_settings({})["shortcut_inputs"] is None


# -- setup flow -------------------------------------------------------------------------------------
def test_setup_flow_ticks_steps_off_as_they_get_done():
    state = {"devmode": 0}

    def devmode():
        state["devmode"] += 1
        return state["devmode"] >= 3, "On" if state["devmode"] >= 3 else "Waiting"

    checks = {k: (lambda: (True, "ok")) for k in ("apple", "phone", "trust", "image", "wifi")}
    checks["devmode"] = devmode
    flow = SetupFlow(checks, poll=0.01)
    assert [s.key for s in flow.steps] == ["apple", "phone", "trust", "devmode", "image", "wifi", "notify", "hello"]
    flow.start()
    for _ in range(300):
        if flow.finished:
            break
        time.sleep(0.01)
    assert flow.finished and all(s.state == "done" for s in flow.steps)
    assert state["devmode"] == 3
    dm = next(s for s in flow.steps if s.key == "devmode")
    assert "has to stay on" in dm.note and "stops working" in dm.note  # v0.6 R2: it must stay on


def test_the_notifications_step_can_be_skipped_and_warns_about_phone_link():
    checks = {k: (lambda: (True, "ok")) for k in ("apple", "phone", "trust", "devmode", "image", "wifi")}
    asked = []
    checks["notify"] = lambda: asked.append(1) or (False, "Not paired with Windows yet.")
    flow = SetupFlow(checks, poll=0.01, warnings={"notify": lambda: "Phone Link is running too"})
    flow.start()
    for _ in range(300):
        if flow.current is not None and flow.current.key == "notify" and asked:
            break
        time.sleep(0.01)
    step = flow.current
    assert step.key == "notify" and step.warning == "Phone Link is running too" and not flow.finished
    assert flow.status == "Not paired with Windows yet."
    flow.skip()
    for _ in range(300):
        if flow.finished:
            break
        time.sleep(0.01)
    assert flow.finished and step.state == "skipped" and step.detail == "Skipped"


def test_only_optional_steps_can_be_skipped():
    flow = SetupFlow({"apple": lambda: (False, "")}, poll=0.01)
    flow.start()
    for _ in range(300):  # poll, don't sleep a fixed time (a busy CI runner)
        if flow.current is not None:
            break
        time.sleep(0.01)
    flow.skip()
    time.sleep(0.1)
    assert flow.current is not None and flow.current.key == "apple" and flow.current.state == "now"
    flow.stop()


def test_setup_stops_on_a_phone_too_old():
    def phone():
        raise SetupError("needs iOS 27")

    flow = SetupFlow({"phone": phone}, poll=0.01)
    flow.start()
    time.sleep(0.2)
    assert flow.error == "needs iOS 27" and flow.current.key == "phone" and not flow.finished


# -- battery ------------------------------------------------------------------------------------------
def test_parse_battery():
    assert mirror.parse_battery({"CurrentCapacity": 82, "MaxCapacity": 100, "IsCharging": False}) == (82, False)
    assert mirror.parse_battery({"CurrentCapacity": 50, "ExternalConnected": True}) == (50, True)
    assert mirror.parse_battery({"CurrentCapacity": 100, "ExternalConnected": True, "FullyCharged": True}) == (100, False)
    assert mirror.parse_battery({}) is None


# -- screenshots and recordings -------------------------------------------------------------------------
def _gradient(w, h):
    return bytes((x * 255 // w) for _y in range(h) for x in range(w) for _c in range(3))


def test_screenshot_is_full_resolution_and_turned(tmp_path, monkeypatch):
    av = pytest.importorskip("av")
    from PIL import Image
    import io

    import numpy as np

    frame = av.VideoFrame.from_ndarray(np.zeros((40, 24, 3), np.uint8), format="rgb24")
    png = capture.screenshot_png(frame, (20, 36), 90)
    img = Image.open(io.BytesIO(png))
    assert img.size == (36, 20)  # visible part only, turned for landscape
    monkeypatch.setattr(capture, "pictures_dir", lambda: tmp_path / "pics")
    path, copied = capture.save_screenshot(frame, (20, 36), 0, lambda png: True)
    assert path.exists() and copied and path.suffix == ".png"


def _yuv_frame(av, np, w, h, shade):
    planes = np.empty((h * 3 // 2, w), np.uint8)
    planes[:h] = shade
    planes[h:] = 128
    return av.VideoFrame.from_ndarray(planes, format="yuv420p")


def test_crop_keeps_the_visible_screen_in_yuv():
    av = pytest.importorskip("av")
    import numpy as np

    w, h = 64, 40
    y = np.tile(np.arange(w, dtype=np.uint8), (h, 1))  # Y: column index
    u = np.full((h // 2, w // 2), 10, np.uint8)
    v = np.full((h // 2, w // 2), 200, np.uint8)
    u[:, -2:] = 99  # padding columns of the chroma planes
    planes = np.concatenate((y.ravel(), u.ravel(), v.ravel())).reshape(-1, w)
    out = capture.crop_yuv420(av.VideoFrame.from_ndarray(planes, format="yuv420p"), (60, 34))
    assert (out.width, out.height) == (60, 34)
    o = out.to_ndarray().ravel()
    oy = o[:34 * 60].reshape(34, 60)
    ou = o[34 * 60: 34 * 60 + 17 * 30].reshape(17, 30)
    ov = o[34 * 60 + 17 * 30:].reshape(17, 30)
    assert (oy[:, 59] == 59).all()  # Y kept, padding cut
    assert (ou == 10).all() and (ov == 200).all()


def test_recording_is_full_resolution_at_a_steady_rate(tmp_path):
    av = pytest.importorskip("av")
    import numpy as np

    W, H, VIS = 256, 304, (246, 290)  # coded frame with padding, visible screen
    rec = capture.Recorder(tmp_path / "rec.mp4", visible=VIS, fps=30)
    rec.start()
    pcm = bytes(480 * 4)  # 10 ms of silence, s16 stereo
    t0 = time.perf_counter()
    n = 0
    while time.perf_counter() - t0 < 1.5:
        el = time.perf_counter() - t0
        if not 0.5 < el < 0.9 and n % 3 == 0:  # irregular new pictures with a still pause
            rec.add_frame(_yuv_frame(av, np, W, H, (n * 7) % 255))
        rec.add_sound(pcm)
        n += 1
        time.sleep(0.01)
    path = rec.stop()
    assert path is not None and path.exists()
    with av.open(str(path)) as c:
        assert {s.type for s in c.streams} == {"video", "audio"}
        v = c.streams.video[0]
        assert (v.codec_context.width, v.codec_context.height) == VIS  # full resolution, padding cropped
        times = [f.time for f in c.decode(video=0)]
    steps = {round((b - a) * 30) for a, b in zip(times, times[1:])}
    assert len(times) >= 30 * 1.2 and steps <= {1, 2}  # a steady 30 fps, a still screen repeats its picture
    assert rec.fresh < rec.frames  # repeats filled the pause


def test_handing_frames_never_blocks_the_decoder():
    rec = capture.Recorder()
    rec._started = True  # not running: frames are only kept
    t = time.perf_counter()
    for i in range(20000):
        rec.add_frame(i)
    assert time.perf_counter() - t < 0.5 and rec._latest == 19999


def test_settings_pages_regrouped_and_long_switch_labels_wrap():
    """v0.7 (R19, R15): General, Input, Sound, Notifications, Tray and mini mode, Privacy, About; every setting on
    exactly one page. 2026-12-09 (owner's screenshot): "Close button hides PhonyScreen in the tray" ran under its
    switch: a long label wraps beside the switch."""
    import pygame

    from phonyscreen import panel, style

    assert panel.PAGES == ("General", "Input", "Sound", "Notifications", "Tray and mini mode", "Privacy", "Help",
                           "About")
    seen: dict = {}
    for page in panel.PAGES:
        for r in panel.page_rows(page, {"open_folds": {"developer"}}):
            if r.key and r.kind not in ("header", "fold", "tiles", "button"):
                seen.setdefault(r.key, []).append(page)
    assert all(len(pages) == 1 for pages in seen.values()), seen
    assert set(viewer.DEFAULT_SETTINGS) - set(seen) == {"size"}  # (a free size from older versions: no row)
    assert {k for k, (p,) in seen.items() if p == "Privacy"} == {
        "clipboard", "notify_text", "when_hidden", "hello", "idle_pause", "lock_on_windows_lock", "lock_on_quit",
        "lock_on_idle"}
    assert seen["stats"] == ["About"]  # a developer thing (owner 2026-12-10), folded away
    assert {"on_top", "theme", "autostart", "size_mode"} <= {k for k, (p,) in seen.items() if p == "General"}
    for old, new in panel.OLD_PAGES.items():  # a page name from before v0.7 opens its new page
        assert new in panel.PAGES and old not in panel.PAGES
    pygame.init()  # before any text is measured (it worked only after an earlier test left pygame running)
    try:
        style.reset()
        lines = style.wrap("Win\u00a0+\u00a0Shift\u00a0+\u00a0I shows it", 12, 10)  # 10 px: every word too long
        # the no-break group stays whole; other words break inside since 2026-12-12 (a link left its card)
        assert lines[0] == "Win\u00a0+\u00a0Shift\u00a0+\u00a0I" and "".join(lines[1:]) == "showsit"
        sp = panel.SettingsPanel()
        short = sp._row_h(panel.Row("toggle", "x", "Short"), 1.5, 300)
        long = sp._row_h(panel.Row("toggle", "x", "A very long label that cannot fit beside the switch at all"), 1.5, 300)
        assert long > short  # wrapped onto more lines instead of running under the switch
    finally:
        pygame.quit()


# -- one row of sizes, sharp when close (owner 2026-12-10) ---------------------------------------------
@pytest.mark.parametrize("avail, want", [
    (1361, {"small": (656, 4), "medium": (874, 3), "large": (1311, 2)}),  # owner's 2304 x 1536 at 150 %
    (958, {"small": (479, 0), "medium": (656, 4), "large": (874, 3)}),  # 1080p at 100 %
    (1310, {"small": (656, 4), "medium": (874, 3), "large": (1153, 0)}),  # 1440p: 1/2 misses by a pixel
    (1979, {"small": (874, 3), "medium": (1311, 2), "large": (1742, 0)}),  # 4K at 150 %
    (646, {"small": (360, 0), "medium": (452, 0), "large": (568, 0)}),  # 768p: nothing sharp fits
])
def test_presets_take_a_sharp_size_when_close(avail, want):
    got = sizing.preset_heights(2622, avail)
    assert got == want
    hs = [got[m][0] for m in ("small", "medium", "large")]
    assert hs == sorted(hs) and len(set(hs)) == 3  # in order, never two the same
    for h, k in got.values():
        if k:
            assert sizing.plan(*FRAME, h)[4]  # the decoder treats it as sharp (area filter)


def test_two_presets_never_share_a_sharp_size(monkeypatch):
    monkeypatch.setattr(sizing, "PRESETS", {"small": 0.62, "medium": 0.66, "large": 0.9})
    got = sizing.preset_heights(2622, 1361)  # small 844 and medium 898 are both near 1/3 (874)
    assert [k for _h, k in got.values()].count(3) == 1
    hs = [got[m][0] for m in ("small", "medium", "large")]
    assert hs == sorted(hs)


def test_segments_are_sized_by_their_labels():
    """0.7.3: in equal thirds "In mini mode" filled its segment edge to edge. Each choice gets its label plus padding,
    the rest shared equally; labels that can't fit that way get equal parts."""
    spans = setpanel.seg_spans([20, 80, 40], 240, 16)
    assert spans[0][0] == 0 and sum(w for _x, w in spans) == 240  # the whole bar, no gap
    assert all(b[0] == a[0] + a[1] for a, b in zip(spans, spans[1:]))  # side by side
    room = [w - t for (_x, w), t in zip(spans, [20, 80, 40])]
    assert max(room) - min(room) <= 1 and min(room) >= 16  # the same room round each label, at least the padding
    assert setpanel.seg_spans([200, 200], 240, 16) == [(0, 120), (120, 120)]  # too wide: equal parts


def test_old_sharp_setting_is_mapped():
    assert viewer.load_settings({"size_mode": "sharp2"})["size_mode"] == "large"
    assert viewer.load_settings({"size_mode": "sharp3"})["size_mode"] == "medium"
    assert viewer.load_settings({"size_mode": "sharp4"})["size_mode"] == "small"
    assert viewer.load_settings({"size_mode": "actual"})["size_mode"] == "actual"
    # one row of phone sizes (the sharp row is gone); the other choices on General: theme, how photos are copied
    assert [r.label for r in setpanel.page_rows("General", {"actual_ok": True}) if r.kind == "seg"] == [
        "Phone size", "Theme", "Hide the bar above the phone", "Copy photos as"]


def test_speed_sliders_say_slower_faster_and_normal():
    """Owner 2026-12-10: "30%" meant nothing. A speed slider shows Normal or how much faster / slower."""
    scroll, zoom = setpanel.page_rows("Input", {})[:2]
    assert setpanel.speed_text(scroll, 0.45) == "Normal"
    assert setpanel.speed_text(scroll, 0.30) == "0.8×"  # the owner's setting: (0.5 + 0.3) / (0.5 + 0.45)
    assert setpanel.speed_text(scroll, 1.0) == "1.6×"
    assert setpanel.speed_text(zoom, 0.5) == "Normal" and setpanel.speed_text(zoom, 0.9) == "1.8×"
    assert setpanel.speed_text(zoom, 0.1) == "0.2×"
    for r in (scroll, zoom):  # normal exactly in the middle of the track: both line up there (owner 2026-12-10)
        assert setpanel.slider_frac(r, r.normal) == 0.5
        assert setpanel.slider_value(r, 0.5) == r.normal
        assert setpanel.slider_frac(r, r.lo) == 0.0 and setpanel.slider_frac(r, r.hi) == 1.0
        steps = round((r.hi - r.lo) / r.step)
        for i in range(steps + 1):  # every step can still be reached, and shows where it is
            v = round(r.lo + i * r.step, 2)
            assert setpanel.slider_value(r, setpanel.slider_frac(r, v)) == v
    plain = next(r for r in setpanel.page_rows("Tray and mini mode", {}) if r.key == "mini_size")
    assert plain.key == "mini_size" and setpanel.slider_frac(plain, 0.425) == 0.5  # not a speed: linear
    assert viewer.load_settings({"pinch_speed": 2.0})["pinch_speed"] == 0.9  # older range: clamped
    assert "Input" in setpanel.PAGES  # (Touch and Shortcuts until v0.7)


def test_iphone_model_is_the_phones_own():
    """Settings > Connection names the phone the way it reports itself, not every model of its screen size."""
    assert models.model_name("iPhone18,3") == "iPhone 17"
    assert models.model_name("iPhone19,2") == "iPhone 18 Pro"
    assert models.model_name("iPhone19,3") == "iPhone 18 Pro Max"  # "(US)" dropped
    assert models.model_name("iPhone99,9") == "iPhone99,9"  # newer than the table: the identifier
    assert models.model_name(None) == models.family()  # not known yet: the screen-size guess
