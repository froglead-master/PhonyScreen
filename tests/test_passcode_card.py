"""The number pad only on request (owner 2026-12-14): a click that wakes the locked phone shows a card (type the
passcode on the keyboard, or open the number pad); a touchscreen tap opens the pad; no passcode: neither."""

import os
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import chrome, inputs, introcards, viewer  # noqa: E402
from tests.test_lab_smoke import H, W  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402


def test_card_drawing():
    pygame.init()
    surf, hits = introcards.passcode_card(360, 1.5)
    assert set(hits) == {"pad", "close"} and surf.get_rect().contains(hits["pad"])
    surf3, _ = introcards.passcode_card(360, 1.5, typed=3)  # dots, never the digits
    assert surf3.get_size() == surf.get_size()


def locked_window(monkeypatch, tmp_path, script, has_passcode=None):
    seen = {"card": [], "keypad": 0}
    real_card = viewer.passcode_card

    def card(width, ui, typed=0, *a):
        surf, hits = real_card(width, ui, typed, *a)
        seen["card"].append((surf.get_size(), dict(hits), typed))
        return surf, hits

    real_keypad = viewer.draw_keypad

    def keypad(*a):
        seen["keypad"] += 1
        return real_keypad(*a)

    monkeypatch.setattr(viewer, "passcode_card", card)
    monkeypatch.setattr(viewer, "draw_keypad", keypad)

    def wrapped(mirror):
        mirror.backlight = "off"  # asleep: the locked view
        mirror.has_passcode = has_passcode
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        time.sleep(0.4)
        script(mirror, seen)

    run_window(monkeypatch, tmp_path, wrapped)
    return seen


def phone_center():
    bz = viewer.bezel_width(W, H)
    return (bz + W // 2, inputs.phone_origin_y() + bz + H // 2)


def click(pos):
    for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
        pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
        time.sleep(0.05)


def card_pos(seen, key):
    """Where the viewer put the card's button (its draw_pass_card, at 100 %)."""
    bz = viewer.bezel_width(W, H)
    lay = chrome.compute((W, H), bz, 1.0)
    (w, h), hits, _ = seen["card"][-1]
    x = lay.screen.centerx - w // 2
    y = lay.screen.bottom - h - max(32, int(lay.screen.h * 0.045))
    return hits[key].move(x, y).center


def test_a_click_wakes_it_with_the_card_and_typed_digits_go_as_the_pads(monkeypatch, tmp_path):
    got = {}

    def script(mirror, seen):
        click(phone_center())  # wakes it
        time.sleep(0.3)
        got["woke"] = [e for _, e in mirror.posted if e[0] in ("button", "swipe_up")]
        got["card"] = bool(seen["card"]) and seen["keypad"] == 0  # the card, not the pad
        n = len(mirror.posted)
        for ch, key in (("4", pygame.K_4), ("2", pygame.K_2)):
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key, mod=0, unicode=ch, scancode=0))
            pygame.event.post(pygame.event.Event(pygame.TEXTINPUT, text=ch))
            time.sleep(0.1)
        time.sleep(0.2)
        got["typed"] = [e for _, e in mirror.posted[n:] if e[0] in ("key", "type_text")]
        got["dots"] = seen["card"][-1][2]
        click(card_pos(seen, "pad"))
        time.sleep(0.3)
        got["pad"] = seen["keypad"] > 0

    seen = locked_window(monkeypatch, tmp_path, script)
    assert got["woke"][0][0] == "button" and got["woke"][1][0] == "swipe_up"  # Home + the swipe to the passcode
    assert got["card"]
    assert got["typed"] == [("key", True, ord("4")), ("key", False, ord("4")),
                            ("key", True, ord("2")), ("key", False, ord("2"))]  # once each, as the pad sends them
    assert got["dots"] == 2
    assert got["pad"]  # Number pad opened it
    assert seen["card"]


def test_a_touchscreen_tap_opens_the_pad(monkeypatch, tmp_path):
    def script(mirror, seen):
        size = pygame.display.get_surface().get_size()
        x, y = phone_center()
        for t in (pygame.FINGERDOWN, pygame.FINGERUP):
            pygame.event.post(pygame.event.Event(t, touch_id=1, finger_id=3, x=x / size[0], y=y / size[1],
                                                 dx=0, dy=0, pressure=1.0))
            time.sleep(0.05)
        time.sleep(0.3)

    seen = locked_window(monkeypatch, tmp_path, script)
    assert seen["keypad"] > 0 and not seen["card"]


def test_no_passcode_no_card_no_pad(monkeypatch, tmp_path):
    got = {}

    def script(mirror, seen):
        click(phone_center())
        time.sleep(0.3)
        got["woke"] = [e[0] for _, e in mirror.posted if e[0] in ("button", "swipe_up")]

    seen = locked_window(monkeypatch, tmp_path, script, has_passcode=False)
    assert got["woke"] == ["button", "swipe_up"]  # woken and swiped up: that unlocks it
    assert not seen["card"] and seen["keypad"] == 0


def test_a_no_counts_only_after_a_long_run():
    """The owner's iPhone (a passcode, used all day) read "no" on two of seven connections (log 2026-12-14). A "no"
    hides the passcode card and the number pad: an iPhone with a passcode then can't be unlocked from the PC,
    while a card shown to one without a passcode goes away by itself. So "no" counts only after a run long enough
    that wrong answers don't make one (review of #212: 3 would within days at that rate); until then the card shows."""
    from phonyscreen.mirror import NO_PASSCODE_AFTER as N
    from phonyscreen.mirror import passcode_from

    assert N >= 8
    assert passcode_from(True, False, 0) == (True, True, 0)
    assert passcode_from(False, False, 0) == (None, False, 1)  # a first "no" (a tester's first connection): card
    assert passcode_from(False, False, N - 2) == (None, False, N - 1)
    assert passcode_from(False, False, N - 1) == (False, False, N)  # the run is long enough: no passcode, no card
    assert passcode_from(None, False, N) == (False, False, N)  # an unknown reading changes nothing
    assert passcode_from(False, True, 0) == (True, True, 1)  # had one: an odd "no" doesn't take the card away
    assert passcode_from(True, True, 3) == (True, True, 0)  # (the run of "no" starts over)
    assert passcode_from(False, True, N - 1) == (False, False, N)  # a full run after a "yes": the passcode removed
    assert passcode_from(None, False, 0) == (None, False, 0) and passcode_from(None, True, 0) == (True, True, 0)


class _Rsd:
    """Lockdown answering PasswordProtected with the next of ``values`` (the last one repeats)."""
    udid = "00008150-TEST"

    def __init__(self, *values):
        self.values = list(values)

    async def get_value(self, domain=None, key=None):
        assert key == "PasswordProtected"
        v = self.values.pop(0) if len(self.values) > 1 else self.values[0]
        if isinstance(v, Exception):
            raise v
        return v


def _reader(monkeypatch):
    import asyncio

    from phonyscreen import config
    from phonyscreen import mirror as mirror_mod

    cfg: dict = {}
    monkeypatch.setattr(config, "load_config", lambda: dict(cfg))
    monkeypatch.setattr(config, "update_config", lambda **kw: cfg.update(kw))
    monkeypatch.setattr(mirror_mod, "PASSCODE_REREAD", (0.0, 0.0))

    def read(*values):
        m = mirror_mod.LeanMirror.__new__(mirror_mod.LeanMirror)
        m._rsd, m.has_passcode, m.lost = _Rsd(*values), None, None
        asyncio.run(m._read_passcode_set())
        return m.has_passcode

    return read, cfg


def test_a_no_is_read_again_in_the_same_connection(monkeypatch):
    """Both wrong "no" came right after an asleep iPhone was woken: a connection reading "no" asks twice more, and
    any "yes" wins; only three "no" make it a "no" connection."""
    read, cfg = _reader(monkeypatch)
    assert read(False, True) is True and cfg["passcode_seen"]["00008150-TEST"] == [True, 0]
    assert read(False, False, True) is True
    assert read(False, False, False) is True and cfg["passcode_seen"]["00008150-TEST"] == [True, 1]
    assert read(False, OSError("no answer")) is True and cfg["passcode_seen"]["00008150-TEST"] == [True, 1]  # unknown


def test_the_mirror_keeps_what_each_iphone_said(monkeypatch):
    from phonyscreen import mirror as mirror_mod

    read, cfg = _reader(monkeypatch)
    n = mirror_mod.NO_PASSCODE_AFTER
    assert [read(False) for _ in range(2)] == [None, None]  # the card shows on early "no" connections
    assert read(True) is True and cfg["passcode_seen"]["00008150-TEST"] == [True, 0]
    assert [read(False) for _ in range(n - 1)] == [True] * (n - 1)  # odd "no"s: the card stays
    assert read(False) is False  # a full run in a row: the passcode was removed
    for i in range(12):  # only the last few iPhones are kept
        mirror_mod.save_passcode_seen(f"u{i}", True, 0)
    assert len(cfg["passcode_seen"]) == mirror_mod.PASSCODE_PHONES and "u11" in cfg["passcode_seen"]


def test_the_mirror_reads_whether_a_passcode_is_set(monkeypatch):
    import asyncio

    from phonyscreen import config
    from phonyscreen import mirror as mirror_mod

    monkeypatch.setattr(config, "load_config", lambda: {})  # (no iPhone remembered: as before)
    monkeypatch.setattr(mirror_mod, "PASSCODE_REREAD", (0.0, 0.0))

    class Rsd:
        def __init__(self, value):
            self.value = value

        async def get_value(self, domain=None, key=None):
            assert key == "PasswordProtected"
            if isinstance(self.value, Exception):
                raise self.value
            return self.value

    # (an iPhone with no UDID can't be counted: a "no" stays unknown, the card shows)
    for value, want in ((True, True), (False, None), (OSError("no answer"), None), ("odd", None)):
        m = mirror_mod.LeanMirror.__new__(mirror_mod.LeanMirror)
        m._rsd, m.has_passcode, m.lost = Rsd(value), None, None
        asyncio.run(m._read_passcode_set())
        assert m.has_passcode is want
