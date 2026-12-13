"""Keys in the real window loop (SDL dummy driver, fake phone): Esc never quits PhonyScreen."""

import asyncio
import os
import threading
import time
from collections import deque

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import mirror as stream
from phonyscreen import inputs
from phonyscreen import config, viewer  # noqa: E402
from tests.test_lab_smoke import FakeMirror  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402


def run_window(monkeypatch, tmp_path, script):
    mirror = FakeMirror()
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        box["mirror"] = mirror
        ready.set()
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    state = {"quit_by_test": False, "errors": []}

    def runner():
        try:
            for _ in range(500):  # until the window loop is up
                if mirror.display_map is not None:
                    break
                time.sleep(0.02)
            time.sleep(0.3)
            script(mirror)
        except Exception as e:  # pragma: no cover
            state["errors"].append(e)
        finally:
            state["quit_by_test"] = True
            wait_until(post_quit, what="pygame to take the QUIT")

    threading.Thread(target=runner, daemon=True).start()
    t0 = time.perf_counter()
    with deadline():
        assert viewer.main([]) == 0
    return mirror, state, time.perf_counter() - t0


def key(k, mod=0, unicode="", scancode=0):
    for t in (pygame.KEYDOWN, pygame.KEYUP):
        pygame.event.post(pygame.event.Event(t, key=k, mod=mod, unicode=unicode, scancode=scancode))
        time.sleep(0.05)


def test_esc_never_quits(monkeypatch, tmp_path):
    seen = {}

    def script(mirror):
        key(pygame.K_ESCAPE, unicode="\x1b")
        key(pygame.K_ESCAPE, unicode="\x1b")
        time.sleep(0.6)
        seen["after_esc"] = list(mirror.posted)

    mirror, state, _ = run_window(monkeypatch, tmp_path, script)
    assert state["quit_by_test"] and not state["errors"]  # the window was still open when the test closed it
    esc = [e for _, e in seen["after_esc"] if e[0] == "key" and e[2] == 0xFF1B]
    assert esc == [("key", True, 0xFF1B), ("key", False, 0xFF1B)] * 2  # went to the phone instead


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()


def test_ctrl_plus_minus_zero_go_to_the_phone(monkeypatch, tmp_path):
    """The size shortcuts are gone (2026-12-02): Ctrl+= / Ctrl+- / Ctrl+0 are Cmd shortcuts on the phone."""
    seen = {}

    def script(mirror):
        seen["h0"] = mirror.target_height
        for k in (pygame.K_EQUALS, pygame.K_MINUS, pygame.K_0):
            key(k, mod=pygame.KMOD_LCTRL)
        time.sleep(0.5)
        seen["posted"] = list(mirror.posted)
        seen["h1"] = mirror.target_height

    mirror, state, _ = run_window(monkeypatch, tmp_path, script)
    keys = [e for _, e in seen["posted"] if e[0] == "key"]
    for k in (pygame.K_EQUALS, pygame.K_MINUS, pygame.K_0):
        assert [("key", True, viewer.CMD_KEYSYM), ("key", True, k), ("key", False, k),
                ("key", False, viewer.CMD_KEYSYM)] == keys[:4]
        keys = keys[4:]
    assert seen["h1"] == seen["h0"]  # the phone's size didn't change


# -- TEXTINPUT (2026-12-08): Unicode input comes without a KEYDOWN -------------------------------------
def test_typed_text_skips_only_the_keydowns_own_character():
    t = viewer.TypedText()
    t.key_down("ı", 1.0)
    assert t.to_send("ı", 1.01) == ""  # sent on KEYDOWN
    assert t.to_send("ı", 1.02) == "ı"  # a second one is new text
    t.key_down("a", 2.0)
    assert t.to_send("b", 2.01) == "b"
    t.key_down("a", 3.0)
    assert t.to_send("a", 3.0 + viewer.TypedText.WINDOW + 0.1) == "a"  # not its KEYDOWN's any more
    t.key_down("", 4.0)  # F5, Esc ...: no character
    assert t.to_send("x", 4.0) == "x"


def test_text_input_events_like_keydown():
    K = lambda c: [("key", True, ord(c)), ("key", False, ord(c))]  # noqa: E731
    assert viewer.text_input_events("iI.") == K("i") + K("I") + K(".")
    assert viewer.text_input_events("ıİç") == [("type_text", "ıİç")]
    assert viewer.text_input_events("a😀b\n") == K("a") + [("type_text", "😀")] + K("b")


def test_textinput_reaches_the_phone_once(monkeypatch, tmp_path):
    seen = {}

    def batch(*events):  # one batch, like SDL queues them
        for t, kw in events:
            pygame.event.post(pygame.event.Event(t, **kw))
        time.sleep(0.1)

    def script(mirror):
        dn = dict(key=pygame.K_i, mod=0, scancode=12)
        # Turkish Q: the I key gives ı on KEYDOWN and TEXTINPUT
        batch((pygame.KEYDOWN, dict(dn, unicode="ı")), (pygame.TEXTINPUT, dict(text="ı")),
              (pygame.KEYUP, dict(dn, unicode="")))
        # Shift+I and "." as keys
        batch((pygame.KEYDOWN, dict(dn, mod=pygame.KMOD_LSHIFT, unicode="I")), (pygame.TEXTINPUT, dict(text="I")),
              (pygame.KEYUP, dict(dn, mod=pygame.KMOD_LSHIFT, unicode="")))
        # Unicode input: TEXTINPUT only
        batch(*[(pygame.TEXTINPUT, dict(text=c)) for c in "iIıİç"])
        time.sleep(0.4)
        seen["posted"] = [e for _, e in mirror.posted if e[0] in ("key", "type_text")]

    mirror, state, _ = run_window(monkeypatch, tmp_path, script)
    assert not state["errors"]
    I = viewer.text_input_events  # noqa: E741
    assert seen["posted"] == ([("type_text", "ı")] + [("key", True, ord("I")), ("key", False, ord("I"))]
                              + I("i") + I("I") + I("ı") + I("İ") + I("ç"))


# -- iOS's smart insert puts a space before a paste that follows a letter (2026-12-08) ----------------
def typed(word, steps, t=0.0):
    """Feed keys (str of ASCII) and pastes (("paste", text)); return the (erase, paste) plans."""
    plans = []
    for s in steps:
        t += 0.1
        if isinstance(s, tuple):
            plans.append(word.paste(s[1], t))
        else:
            for c in s:
                word.key(ord(c) if len(c) == 1 else c, t)
    return plans


def test_midword_paste_pastes_the_word_again():
    w = inputs.TypedWord()
    # k i ş i -> "kiş" pasted after 2 Backspaces, then i as a key: "kişi"
    assert typed(w, ["ki", ("paste", "ş"), "i"]) == [(2, "kiş")]
    assert w.text == "kişi"
    # görüşürüz: every paste after the first letter brings the word so far with it
    w = inputs.TypedWord()
    assert typed(w, ["g", ("paste", "ö"), "r", ("paste", "ü"), ("paste", "ş"), ("paste", "ü"), "r",
                     ("paste", "ü"), "z"]) == [(1, "gö"), (3, "görü"), (4, "görüş"), (5, "görüşü"), (7, "görüşürü")]


def test_paste_at_a_word_start_is_plain():
    w = inputs.TypedWord()
    assert typed(w, [("paste", "ş"), "u"]) == [(0, "ş")]  # nothing of ours before it
    assert w.text == "şu"
    w.key(0x20, 1.0)  # space: a new word
    assert w.paste("ç", 1.1) == (0, "ç")
    w.key(0xFF0D, 1.2)  # Enter
    assert w.paste("ğ", 1.3) == (0, "ğ")
    assert w.paste("x yz", 1.4) == (1, "ğx yz") and w.text == "yz"
    assert w.paste("ü ", 1.5) == (2, "yzü ") and w.text == ""


def test_typed_word_forgets_when_the_cursor_may_have_moved():
    w = inputs.TypedWord()
    for k in (0xFF51, 0xFF53, 0xFF52, 0xFFFF, 0xFF1B, 0xFF09):  # arrows, Delete, Esc, Tab
        w.key(ord("a"), 1.0)
        w.key(k, 1.0)
        assert w.paste("ş", 1.0) == (0, "ş")
        w.forget()
    w.key(ord("a"), 1.0)
    w.forget()  # a touch, a button, focus lost
    assert w.paste("ş", 1.0) == (0, "ş")
    w.forget()
    w.key(ord("a"), 1.0)
    assert w.paste("ş", 1.0 + inputs.TypedWord.EXPIRE + 1) == (0, "ş")  # the user may have used the phone
    w.forget()
    w.key(ord("a"), 1.0)
    w.key(0xFFE1, 1.0)  # Shift for İ doesn't move the cursor
    assert w.paste("İ", 1.0) == (1, "aİ")


def test_typed_word_backspace():
    w = inputs.TypedWord()
    typed(w, ["kix"])
    w.key(0xFF08, 1.0)
    assert w.paste("ş", 1.0) == (2, "kiş")
    w.forget()
    typed(w, ["k"])
    w.key(0xFF08, 1.0)
    w.key(0xFF08, 1.0)  # past what we typed: nothing of ours is ever deleted
    assert w.paste("ş", 1.0) == (0, "ş")


def test_typed_word_leaves_complex_characters_alone():
    assert inputs.one_grapheme_each("kişi😊İçğ@")
    for s in ("❤️", "é", "👍🏽", "🇹🇷", "👨‍👩‍👧", "1️⃣", "a\tb"):
        assert not inputs.one_grapheme_each(s), s
    w = inputs.TypedWord()
    w.key(ord("a"), 1.0)
    assert w.paste("❤️", 1.0) == (0, "❤️")  # how many Backspaces is ❤️? Not guessed
    assert w.paste("ş", 1.0) == (0, "ş")
    w = inputs.TypedWord()
    for c in "a" * inputs.TypedWord.MAX:
        w.key(ord(c), 1.0)
    assert w.paste("ş", 1.0) == (0, "ş")  # not a word


def test_worker_erases_and_pastes_the_word(monkeypatch):
    """Through LeanMirror's input worker: keys, a touch, Cmd+V and pastes with the real TypedWord."""
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    sent = []

    class Client:
        mod_cmd = mod_ctrl = mod_alt = False
        pressed_keys = set()

    async def handle_key(client, down, keysym):
        if keysym == viewer.CMD_KEYSYM:
            client.mod_cmd = down
        sent.append(("key", down, keysym))

    async def type_text(text, erase=0):
        sent.append(("paste", erase, text))

    m.client = Client()
    m._handle_key = handle_key
    m._type_text = type_text
    m._typed_word = inputs.TypedWord()
    m.input_buf = deque()
    m._loop = None

    def keys(s):
        for c in s:
            m.input_buf.extend([("key", True, ord(c)), ("key", False, ord(c))])

    async def main():
        m.input_evt = asyncio.Event()
        keys("ki")
        m.input_buf.append(("type_text", "ş"))
        keys("i")
        m.input_buf.append(("key", True, 0x20))
        keys("t")
        m.input_buf.append(("cursor_moved",))  # a touch down
        m.input_buf.append(("type_text", "ğ"))
        keys("a")
        for e in (("key", True, viewer.CMD_KEYSYM), ("key", True, ord("v")), ("key", False, ord("v")),
                  ("key", False, viewer.CMD_KEYSYM)):
            m.input_buf.append(e)
        m.input_buf.append(("type_text", "ç"))
        task = asyncio.create_task(m._input_worker())
        while m.input_buf:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.02)
        task.cancel()

    asyncio.run(main())
    assert [e for e in sent if e[0] == "paste"] == [("paste", 2, "kiş"), ("paste", 0, "ğ"), ("paste", 0, "ç")]


def _keyboard_mirror(events):
    """A LeanMirror with a fake HID connection holding a registered virtual keyboard."""
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)

    class Uhs:
        async def close(self):
            events.append("closed")

    class Client:
        mod_cmd = mod_ctrl = mod_alt = mod_shift = False

        def __init__(self):
            self.pressed_keys = {0x04}  # a key still held
            self.active_typing = {ord("a"): (0x04,)}

    class Pump:
        fingers = {}

    m.client = Client()
    m._typed_word = inputs.TypedWord()
    m._hid_lock = asyncio.Lock()
    m._uhs, m._kb_service_id, m._touch_service_id = Uhs(), 7, 3
    m.pump = Pump()
    m._warm_hid = lambda: events.append("warm")
    m.input_buf = deque()
    m._loop = None
    return m


def test_release_keyboard_closes_its_connection_and_reconnects_touch():
    """iOS hides its own keyboard while ours is attached (2026-12-09): closing the connection it was
    registered on removes it; touch gets a fresh connection at once; held keys are let go."""
    events = []
    m = _keyboard_mirror(events)
    asyncio.run(m._release_keyboard("test"))
    assert events == ["closed", "warm"]
    assert m._uhs is None and m._kb_service_id is None and m._touch_service_id is None
    assert not m.client.pressed_keys and not m.client.active_typing
    asyncio.run(m._release_keyboard("again"))  # nothing attached: nothing to do
    assert events == ["closed", "warm"]


def test_release_keyboard_waits_for_lifted_fingers():
    events = []
    m = _keyboard_mirror(events)
    m.pump.fingers = {"mouse": object()}  # a drag on the same connection
    asyncio.run(m._release_keyboard("test"))
    assert events == [] and m._kb_service_id == 7


def test_keyboard_detached_after_idle_and_on_focus_loss(monkeypatch):
    """Through the input worker: PC typing keeps the keyboard; KEYBOARD_IDLE without typing or the
    window losing focus detaches it."""
    events = []
    m = _keyboard_mirror(events)

    async def handle_key(client, down, keysym):
        m._kb_service_id = 7  # (re)attached by typing
        events.append(("key", keysym))

    m._handle_key = handle_key
    uhs_cls = type(m._uhs)
    now = [100.0]
    monkeypatch.setattr(viewer.time, "perf_counter", lambda: now[0])
    real_sleep = asyncio.sleep

    async def main():
        m.input_evt = asyncio.Event()
        m._push_input = lambda e: (m.input_buf.append(e), m.input_evt.set())
        worker = asyncio.create_task(m._input_worker())
        m._push_input(("key", True, ord("a")))
        await real_sleep(0.01)
        monkeypatch.setattr(viewer.asyncio, "sleep", lambda s: real_sleep(0.001))
        idle = asyncio.create_task(m._keyboard_idle_loop())
        now[0] += stream.KEYBOARD_IDLE - 1  # still typing recently: kept
        await real_sleep(0.02)
        assert "closed" not in events
        now[0] += 2  # past KEYBOARD_IDLE
        await real_sleep(0.05)
        assert events.count("closed") == 1 and m._kb_service_id is None
        idle.cancel()
        m._uhs = uhs_cls()  # touch reconnected (warm)
        m._push_input(("key", True, ord("b")))
        m._push_input(("focus_lost",))
        await real_sleep(0.02)
        assert events.count("closed") == 2
        worker.cancel()

    asyncio.run(main())


# -- shortcut keys (v0.6, shortcuts.py): Ctrl + 1 .. 0 = F1 .. F10; F11 / F12 and the media keys ---------------
def test_phone_shortcut_keys(monkeypatch, tmp_path):
    seen = {}
    C = viewer.CMD_KEYSYM
    ctrl = pygame.KMOD_LCTRL

    def script(mirror):
        key(pygame.K_1, ctrl, scancode=30)  # Home
        key(pygame.K_2, ctrl, scancode=31)  # App Switcher
        key(pygame.K_3, ctrl, scancode=32)  # Spotlight: Cmd+Space
        key(pygame.K_4, ctrl, scancode=33)  # Control Center
        key(pygame.K_5, ctrl, scancode=34)  # Notification Center
        key(pygame.K_F6)  # Siri
        key(pygame.K_7, ctrl, scancode=36)  # Lock
        key(pygame.K_AMPERSAND, ctrl, unicode="&", scancode=30)  # AZERTY's 1 key: by position, Home
        key(pygame.K_3, ctrl | pygame.KMOD_RALT, unicode="#", scancode=32)  # AltGr + 3 on Turkish Q: a character
        key(pygame.K_3, ctrl | pygame.KMOD_LSHIFT, scancode=32)  # Ctrl+Shift+3: the iPhone's own screenshot
        for k in (pygame.K_F11, pygame.K_F12, viewer.K_MEDIA_PLAY, viewer.K_MEDIA_NEXT, viewer.K_MEDIA_PREV):
            key(k)
        time.sleep(0.4)
        seen["posted"] = [e for _, e in mirror.posted
                          if e[0] in ("key", "button", "app_switcher", "swipe_down", "type_text")]

    run_window(monkeypatch, tmp_path, script)
    assert seen["posted"] == [
        ("button", (0x0C, 0x40)),
        ("app_switcher",),
        ("key", True, C), ("key", True, 0x20), ("key", False, 0x20), ("key", False, C),  # Cmd+Space
        ("swipe_down", 0.9), ("swipe_down", 0.2),
        ("button", (0x0C, 0xCF), 0, viewer.SIRI_HOLD),
        ("button", (0x0C, 0x30)),
        ("button", (0x0C, 0x40)),
        ("type_text", "#"),
        ("key", True, C), ("key", True, pygame.K_3), ("key", False, pygame.K_3), ("key", False, C),  # (+ Shift held)
        ("button", (0x0C, 0xEA)), ("button", (0x0C, 0xE9)),
        ("button", (0x0C, 0xCD)), ("button", (0x0C, 0xB5)), ("button", (0x0C, 0xB6)),
    ]


def test_media_keycodes_are_sdls():
    pygame.init()
    for name, k in (("audionext", viewer.K_MEDIA_NEXT), ("audioprev", viewer.K_MEDIA_PREV),
                    ("audioplay", viewer.K_MEDIA_PLAY)):
        assert pygame.key.key_code(name) == k


def test_button_hold_and_release_when_cancelled():
    """Siri's button is held SIRI_HOLD; a button is let go even if the worker is cancelled mid-hold."""
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    sent = []

    async def send(page, code, *, down):
        sent.append((code, down, time.perf_counter()))

    m._send_hid_button = send
    m._typed_word = inputs.TypedWord()
    m.input_buf = deque()
    m.client = None

    async def main():
        m.input_evt = asyncio.Event()
        m.input_buf.append(("button", (0x0C, 0xCF), 0, 0.2))
        m.input_buf.append(("button", (0x0C, 0x40)))
        m.input_buf.append(("button", (0x0C, 0xCF), 0, 5.0))
        task = asyncio.create_task(m._input_worker())
        await asyncio.sleep(0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(main())
    assert [(c, d) for c, d, _ in sent] == [(0xCF, True), (0xCF, False), (0x40, True), (0x40, False),
                                            (0xCF, True), (0xCF, False)]
    assert 0.18 < sent[1][2] - sent[0][2] < 0.4 and sent[3][2] - sent[2][2] < 0.15


def test_volume_keys_are_not_sent_while_we_hold_the_phone_muted():
    """A volume key un-mutes a muted iPhone (phone test 2026-12-09): Mute is a toggle we only count,
    so the key stays here while PhonyScreen has the phone muted."""
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    sent = []

    async def send(page, code, *, down):
        sent.append((code, down))

    m._send_hid_button = send
    m._typed_word = inputs.TypedWord()
    m.input_buf = deque()
    m.client = None
    m._mute_lock = asyncio.Lock()

    async def main():
        m.input_evt = asyncio.Event()
        task = asyncio.create_task(m._input_worker())
        for muted in (True, False):
            m._phone_muted = muted
            m.input_buf.extend([("button", (0x0C, 0xE9)), ("button", (0x0C, 0xEA)), ("button", (0x0C, 0xCD))])
            m.input_evt.set()
            await asyncio.sleep(0.3)
        task.cancel()

    asyncio.run(main())
    play = [(0xCD, True), (0xCD, False)]
    assert sent == play + [(0xE9, True), (0xE9, False), (0xEA, True), (0xEA, False)] + play


def test_word_is_selected_and_pasted_over_not_backspaced():
    """Owner 2026-12-10: "i" + "ş" came out "i iş" in Spotlight, which completes as you type ("i" ->
    "i[nstagram]"): the first Backspace only removed the completion. Shift+Left selects our letters
    whatever is shown after them; the paste replaces the selection (phone-tested, docs/FINDINGS.md #25)."""
    from pymobiledevice3.remote.core_device import hid_service as hs

    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    sent = []

    class Uhs:
        async def send_keyboard(self, sid, keys):
            sent.append(frozenset(keys))

    class Client:
        pressed_keys = set()

    async def nothing(*a, **k):
        return None

    m._uhs, m._kb_service_id, m.client = Uhs(), 7, Client()
    m._typed_texts, m._clip_restore_task = set(), None
    m._set_phone_clipboard = nothing
    m._ensure_keyboard = nothing
    m._restore_phone_clipboard = nothing

    async def main():
        await m._type_text("kiş", erase=2)

    asyncio.run(main())
    S, L, G, V = hs.KEY_LEFT_SHIFT, hs.KEY_LEFT, hs.KEY_LEFT_GUI, hs.KEY_V
    assert sent == [frozenset(x) for x in ({S}, {S, L}, {S}, {S, L}, {S}, set(), {G}, {G, V}, {G}, set())]
    assert hs.KEY_BACKSPACE not in set().union(*sent)
