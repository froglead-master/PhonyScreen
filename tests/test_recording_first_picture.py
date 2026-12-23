"""A recording starts with the picture already on screen, at the moment Record is pressed (roadmap 10i, owner 2026-12-23):
a still iPhone may send no new one for seconds, and a recording that never got one had nothing to save. Only while the
window really shows that picture: an old one never ends up in a video."""

import time

import pytest

import pygame

from phonyscreen import capture, hello, mirror as mirrormod, viewer
from tests.test_overlays import run_window
from tests.windowloop import wait_until


# -- the video itself --------------------------------------------------------------------------------------------------
def _frame(av, level):
    import numpy as np

    return av.VideoFrame.from_ndarray(np.full((192, 64), level, np.uint8), format="yuv420p")


def _pictures(av, path):
    with av.open(str(path)) as c:
        return [(f.time, int(f.to_ndarray()[:128].mean())) for f in c.decode(video=0)]


def test_a_still_screen_is_recorded_from_the_press(tmp_path):
    av = pytest.importorskip("av")
    rec = capture.Recorder(tmp_path / "still.mp4", visible=(64, 128))
    rec.start(_frame(av, 90))
    time.sleep(1.0)  # (not one new picture)
    assert rec.stop() == tmp_path / "still.mp4"
    pics = _pictures(av, tmp_path / "still.mp4")
    assert pics[0][0] == 0 and pics[-1][0] >= 0.85 and all(abs(v - 90) <= 3 for _t, v in pics)
    assert rec.fresh == 0  # (the log's "new pictures": the ones that came while it ran)


def test_a_slow_encoder_doesnt_move_the_start(tmp_path, monkeypatch):
    """Opening the encoder takes ~0.1 s on the owner's PC: the first picture is still at 0, the next one at its time."""
    av = pytest.importorskip("av")
    real = capture.Recorder._open_video
    monkeypatch.setattr(capture.Recorder, "_open_video", lambda self, *a: (time.sleep(0.3), real(self, *a))[1])
    rec = capture.Recorder(tmp_path / "slow.mp4", visible=(64, 128))
    rec.start(_frame(av, 90))
    wait_until(lambda: rec.frames >= 3, what="the encoder")
    at = rec.seconds
    rec.add_frame(_frame(av, 200))
    time.sleep(0.4)
    assert rec.stop() is not None
    pics = _pictures(av, tmp_path / "slow.mp4")
    assert pics[0][0] == 0 and abs(pics[0][1] - 90) <= 3
    assert at - 0.01 <= next(t for t, v in pics if v > 150) <= at + 0.15


def test_without_a_picture_on_screen_nothing_is_made_up(tmp_path):
    rec = capture.Recorder(tmp_path / "none.mp4", visible=(64, 128))
    rec.start()
    time.sleep(0.2)
    assert rec.stop() is None and rec.frames == 0


# -- only while the window really shows it -----------------------------------------------------------------------------
PIC = object()


class FakeRecorder:
    made: list = []
    seconds = 0.0

    def __init__(self, visible=None):
        FakeRecorder.made.append(self)

    def start(self, first=None):
        self.first = first

    def stop(self):
        return None


def ctrl9():
    for kind in (pygame.KEYDOWN, pygame.KEYUP):
        pygame.event.post(pygame.event.Event(kind, key=pygame.K_9, mod=pygame.KMOD_LCTRL, unicode="", scancode=pygame.KSCAN_9))
        time.sleep(0.03)


def pressed_record(monkeypatch, tmp_path, before=None, cfg=None, box=None):
    """Ctrl+9 in the real window loop after ``before(mirror)``: the picture each started recording was given."""
    monkeypatch.setattr(capture, "Recorder", FakeRecorder)
    monkeypatch.setattr(FakeRecorder, "made", [])

    def script(m):
        m.last_av_frame = PIC
        if before is not None:
            before(m)
            time.sleep(0.4)
        ctrl9()
        time.sleep(0.3)

    settings = {"qr_codes": False, "hide_bar": "off", **(cfg or {})}
    run_window(monkeypatch, tmp_path, script, box_extra=box,
               cfg={"tips_shown": True, "keys_note_shown": True, "settings": settings})
    return [r.first for r in FakeRecorder.made]


def test_in_use_it_starts_with_the_picture_on_screen(monkeypatch, tmp_path):
    assert pressed_record(monkeypatch, tmp_path) == [PIC]


def test_locked(monkeypatch, tmp_path):
    assert pressed_record(monkeypatch, tmp_path, lambda m: setattr(m, "backlight", "inactiveOn")) == [None]


def test_locked_just_as_record_is_pressed(monkeypatch, tmp_path):
    """The window hasn't drawn the locked view yet when the press is read."""
    monkeypatch.setattr(viewer, "privacy_blur", lambda s: s)

    def script(m):
        m.last_av_frame = PIC
        m.backlight = "off"
        ctrl9()
        time.sleep(0.3)

    monkeypatch.setattr(capture, "Recorder", FakeRecorder)
    monkeypatch.setattr(FakeRecorder, "made", [])
    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True, "settings": {"qr_codes": False}})
    assert [r.first for r in FakeRecorder.made] == [None]


def test_just_woken_the_picture_from_before_the_lock_doesnt_count(monkeypatch, tmp_path):
    def before(m):
        m.last_frame_t = time.perf_counter()
        m.backlight = "off"
        time.sleep(0.4)
        m.backlight = "activeOn"  # (its first new picture hasn't come yet)

    assert pressed_record(monkeypatch, tmp_path, before) == [None]


def test_woken_and_a_new_picture_came(monkeypatch, tmp_path):
    def before(m):
        m.backlight = "off"
        time.sleep(0.4)
        m.backlight = "activeOn"
        time.sleep(0.2)
        m.last_frame_t = time.perf_counter()
        pygame.event.post(pygame.event.Event(mirrormod.NEWFRAME))
        with m.slot_lock:
            m.slot = (*m.slot[:6], 2)

    assert pressed_record(monkeypatch, tmp_path, before) == [PIC]


def test_the_passcode_keypad_or_card(monkeypatch, tmp_path):
    """The iPhone is awake but still locked."""
    def before(m):
        m.backlight = "off"
        time.sleep(0.4)
        w, h = pygame.display.get_surface().get_size()
        for kind in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):  # a click wakes it, the card shows
            pygame.event.post(pygame.event.Event(kind, pos=(w // 2, h // 2), button=1, touch=False))
            time.sleep(0.05)
        m.backlight = "activeOn"
        time.sleep(0.2)
        m.last_frame_t = time.perf_counter()

    assert pressed_record(monkeypatch, tmp_path, before) == [None]


def test_the_iphones_camera_on(monkeypatch, tmp_path):
    assert pressed_record(monkeypatch, tmp_path, lambda m: setattr(m, "camera_paused", True)) == [None]


def test_just_back_from_the_camera_an_old_picture_doesnt_count(monkeypatch, tmp_path):
    def before(m):
        m.last_frame_t = time.perf_counter()
        m.camera_paused = True
        time.sleep(0.4)
        m.camera_paused = False  # (the stream starts again: no picture yet)

    assert pressed_record(monkeypatch, tmp_path, before) == [None]


def test_reconnecting_no_recording_starts(monkeypatch, tmp_path):
    def before(m):
        m.box.update(mirror=None, reconnecting=time.monotonic())

    assert pressed_record(monkeypatch, tmp_path, before) == []


def test_a_new_connection_without_a_picture_yet(monkeypatch, tmp_path):
    """The window still shows the lost connection's last picture: the new one has none to give."""
    def before(m):
        m.box.update(mirror=None, reconnecting=time.monotonic())
        time.sleep(0.4)
        m.last_av_frame, m.slot = None, None
        m.box.pop("reconnecting")
        m.box["mirror"] = m

    assert pressed_record(monkeypatch, tmp_path, before) == [None]


def test_covered_by_windows_hello_no_recording_starts(monkeypatch, tmp_path):
    monkeypatch.setattr(hello, "availability", lambda: "available")
    monkeypatch.setattr(hello, "verify", lambda hwnd: "canceled")
    assert pressed_record(monkeypatch, tmp_path, cfg={"hello": True}) == []
