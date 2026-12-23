"""Runs the real window loop in gesture lab mode against a fake phone (SDL dummy video driver):
two-finger scroll, a pointer Home drag from the bottom frame, a touchscreen Home swipe from the
bottom frame, a tap on the frame; then checks what reached the "phone" and that the recording
can be analyzed."""

import os
import threading
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import inputs
from phonyscreen import config, gesturelab, gesturelab_analyze, viewer  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402

W, H, PAD_W = 420, 912, 448  # visible picture, decoded width (multiple of 64)


class FakeMirror:
    def __init__(self):
        self.posted = []
        self.phone_clip = self.phone_image = None
        self.status = ""
        self.backlight = "activeOn"
        self.stats = viewer.Stats()
        self.slot_lock = threading.Lock()
        self.newframe_pending = threading.Event()
        self.display_map = None
        self._rotation = 0
        self._display_size = (1206, 2622)
        self.target_height = H
        self.recorder = self.battery = self.frame_geometry = self.last_av_frame = None
        self.camera_paused = False
        self.tray_paused = False
        self.tray_calls = []
        self.slot = (bytes(PAD_W * H * 3), PAD_W, H, W, H, time.perf_counter(), 1)

    @property
    def last_feed_t(self):
        return time.perf_counter()

    def post_input(self, *event):
        if gesturelab.REC is not None:
            gesturelab.on_post(event)
        self.posted.append((time.perf_counter(), event))

    def request_stop(self):
        pass

    def request_restart(self, *a, **k):
        pass

    def set_sound(self, on):
        pass

    def set_pc_level(self, level):
        self.pc_level = level

    def set_tray_paused(self, on):
        self.tray_paused = on
        self.tray_calls.append(on)

    def set_mute_phone(self, on):
        pass

    def pull_phone_clipboard(self, delay=0.0):
        pass


def test_lab_window_loop(tmp_path, monkeypatch):
    mirror = FakeMirror()
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setattr(gesturelab, "lab_dir", lambda: tmp_path / "lab")
    # The real touchpad would be read too: touching it during the test makes the window ignore the
    # test's wheel events (PadBridge.owns_wheel), so the scroll check failed now and then
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        box["mirror"] = mirror
        ready.set()
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    mouse = {"pos": (0, 0)}
    monkeypatch.setattr(pygame.mouse, "get_pos", lambda: mouse["pos"])

    y0 = inputs.phone_origin_y()
    bz = viewer.bezel_width(W, H)
    marks = {}
    errors = []

    def post(type_, **kw):
        pygame.event.post(pygame.event.Event(type_, **kw))

    def mouse_ev(type_, pos, **kw):
        mouse["pos"] = pos
        post(type_, pos=pos, touch=False, **kw)

    def homes_sent(n):
        """Wait for the n-th Home press: it goes out 0.12 s after the lift, later on a busy runner (a release
        build once got the touchscreen swipe's press inside the frame-tap window below and failed)."""
        wait_until(lambda: sum(e[:2] == ("button", viewer.HOME_BUTTON) for _, e in mirror.posted) >= n,
                   timeout=10, what=f"Home press {n}")

    def script():
        try:
            for _ in range(500):  # until the window loop is up and recording (slow CI runners)
                if gesturelab.REC is not None and mirror.display_map is not None:
                    break
                time.sleep(0.02)
            time.sleep(0.3)
            # 1: two-finger scroll in the middle of the screen
            gesturelab.rec("mark", name="scroll")
            mouse["pos"] = (bz + W // 2, y0 + bz + H // 2)
            for _ in range(25):
                post(pygame.MOUSEWHEEL, x=0, y=0, precise_x=0.0, precise_y=-0.35, flipped=False, which=0, touch=False)
                time.sleep(0.008)
            time.sleep(0.35)
            # 2: pointer press on the bottom frame, drag up
            gesturelab.rec("mark", name="home_drag")
            marks["drag0"] = time.perf_counter()
            x, yb = bz + W // 2, y0 + bz + H + bz // 2
            mouse_ev(pygame.MOUSEBUTTONDOWN, (x, yb), button=1)
            for i in range(1, 12):
                mouse_ev(pygame.MOUSEMOTION, (x, yb - i * 30), rel=(0, -30), buttons=(1, 0, 0))
                time.sleep(0.016)
            mouse_ev(pygame.MOUSEBUTTONUP, (x, yb - 330), button=1)
            homes_sent(1)
            time.sleep(0.1)
            marks["drag1"] = time.perf_counter()
            # 3: touchscreen finger from the bottom frame, swipe up
            gesturelab.rec("mark", name="home_touch")
            win_w, win_h = W + 2 * bz, y0 + H + 2 * bz
            fx, fy = (bz + W // 2) / win_w, (y0 + bz + H + bz // 2) / win_h
            post(pygame.FINGERDOWN, touch_id=1, finger_id=5, x=fx, y=fy, dx=0, dy=0, pressure=1.0)
            for i in range(1, 12):
                post(pygame.FINGERMOTION, touch_id=1, finger_id=5, x=fx, y=fy - i * 30 / win_h, dx=0, dy=0, pressure=1.0)
                time.sleep(0.016)
            post(pygame.FINGERUP, touch_id=1, finger_id=5, x=fx, y=fy - 330 / win_h, dx=0, dy=0, pressure=0.0)
            homes_sent(2)
            time.sleep(0.1)
            # 4: taps on the frame do nothing
            gesturelab.rec("mark", name="frame_tap")
            marks["tap0"] = time.perf_counter()
            mouse_ev(pygame.MOUSEBUTTONDOWN, (bz // 2, y0 + bz + 300), button=1)
            mouse_ev(pygame.MOUSEMOTION, (bz // 2 + 2, y0 + bz + 301), rel=(2, 1), buttons=(1, 0, 0))
            mouse_ev(pygame.MOUSEBUTTONUP, (bz // 2 + 2, y0 + bz + 301), button=1)
            post(pygame.FINGERDOWN, touch_id=1, finger_id=6, x=fx, y=fy, dx=0, dy=0, pressure=1.0)
            post(pygame.FINGERUP, touch_id=1, finger_id=6, x=fx, y=fy, dx=0, dy=0, pressure=0.0)
            time.sleep(0.2)
            marks["tap1"] = time.perf_counter()
            time.sleep(0.2)
        except Exception as e:  # pragma: no cover
            errors.append(e)
        finally:
            wait_until(post_quit, what="pygame to take the QUIT")

    threading.Thread(target=script, daemon=True).start()
    with deadline():
        assert viewer.main(["--lab"]) == 0
    assert not errors

    def posted(t0, t1):
        return [e for t, e in mirror.posted if t0 <= t <= t1]

    # Drags from the bottom frame are system gestures: no touches reach the phone (iOS would scroll
    # the page a little), only the Home press
    drag = [e for e in posted(marks["drag0"], marks["drag1"]) if e[0] == "touch"]
    assert drag == [], drag[:3]
    homes = [e for _, e in mirror.posted if e[:2] == ("button", viewer.HOME_BUTTON)]
    assert len(homes) == 2  # the pointer and the touchscreen Home swipes
    finger = [e for _, e in mirror.posted if e[0] == "touch" and isinstance(e[1], tuple)]
    assert finger == []
    assert posted(marks["tap0"], marks["tap1"]) == []  # taps on the frame send nothing
    scrolls = [e for _, e in mirror.posted if e[0] == "touch" and e[1] == "scroll"]
    assert scrolls[0][2] == "down" and scrolls[-1][2] == "up"  # the wheel scroll pressed and lifted a finger

    files = list((tmp_path / "lab").glob("lab-*.jsonl"))
    assert len(files) == 1
    info, segs = gesturelab_analyze.split_segments(gesturelab_analyze.load(files[0]))
    segs = [sg for sg in segs if sg["mark"]]  # input before the first mark makes its own segment
    assert [sg["mark"] for sg in segs] == ["scroll", "home_drag", "home_touch", "frame_tap"]
    rows = [gesturelab_analyze.analyze_segment(sg, info) for sg in segs]
    assert rows[0]["wheel"]["events"] == 25
    assert rows[1]["decisions"].get("bezel_drag_start") == 1
    assert rows[3]["decisions"].get("bezel_tap_ignored") == 2
    assert gesturelab_analyze.main([str(files[0])]) == 0


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()
