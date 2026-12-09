"""Keys in the real window loop (SDL dummy driver, fake phone): Esc never quits PhonyScreen."""

import asyncio
import os
import threading
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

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


def key(k, mod=0, unicode=""):
    for t in (pygame.KEYDOWN, pygame.KEYUP):
        pygame.event.post(pygame.event.Event(t, key=k, mod=mod, unicode=unicode, scancode=0))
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
    w = viewer.TypedWord()
    # k i ş i -> "kiş" pasted after 2 Backspaces, then i as a key: "kişi"
    assert typed(w, ["ki", ("paste", "ş"), "i"]) == [(2, "kiş")]
    assert w.text == "kişi"
    # görüşürüz: every paste after the first letter brings the word so far with it
    w = viewer.TypedWord()
    assert typed(w, ["g", ("paste", "ö"), "r", ("paste", "ü"), ("paste", "ş"), ("paste", "ü"), "r",
                     ("paste", "ü"), "z"]) == [(1, "gö"), (3, "görü"), (4, "görüş"), (5, "görüşü"), (7, "görüşürü")]


def test_paste_at_a_word_start_is_plain():
    w = viewer.TypedWord()
    assert typed(w, [("paste", "ş"), "u"]) == [(0, "ş")]  # nothing of ours before it
    assert w.text == "şu"
    w.key(0x20, 1.0)  # space: a new word
    assert w.paste("ç", 1.1) == (0, "ç")
    w.key(0xFF0D, 1.2)  # Enter
    assert w.paste("ğ", 1.3) == (0, "ğ")
    assert w.paste("x yz", 1.4) == (1, "ğx yz") and w.text == "yz"
    assert w.paste("ü ", 1.5) == (2, "yzü ") and w.text == ""


def test_typed_word_forgets_when_the_cursor_may_have_moved():
    w = viewer.TypedWord()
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
    assert w.paste("ş", 1.0 + viewer.TypedWord.EXPIRE + 1) == (0, "ş")  # the user may have used the phone
    w.forget()
    w.key(ord("a"), 1.0)
    w.key(0xFFE1, 1.0)  # Shift for İ doesn't move the cursor
    assert w.paste("İ", 1.0) == (1, "aİ")


def test_typed_word_backspace():
    w = viewer.TypedWord()
    typed(w, ["kix"])
    w.key(0xFF08, 1.0)
    assert w.paste("ş", 1.0) == (2, "kiş")
    w.forget()
    typed(w, ["k"])
    w.key(0xFF08, 1.0)
    w.key(0xFF08, 1.0)  # past what we typed: nothing of ours is ever deleted
    assert w.paste("ş", 1.0) == (0, "ş")


def test_typed_word_leaves_complex_characters_alone():
    assert viewer.one_grapheme_each("kişi😊İçğ@")
    for s in ("❤️", "é", "👍🏽", "🇹🇷", "👨‍👩‍👧", "1️⃣", "a\tb"):
        assert not viewer.one_grapheme_each(s), s
    w = viewer.TypedWord()
    w.key(ord("a"), 1.0)
    assert w.paste("❤️", 1.0) == (0, "❤️")  # how many Backspaces is ❤️? Not guessed
    assert w.paste("ş", 1.0) == (0, "ş")
    w = viewer.TypedWord()
    for c in "a" * viewer.TypedWord.MAX:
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
    m._typed_word = viewer.TypedWord()
    m.input_buf = viewer.deque()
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
