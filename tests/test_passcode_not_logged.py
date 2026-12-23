"""No passcode digit, and not how many were typed, ever reaches the log or a report (owner 2026-12-23): the same typing
with two passcodes of other digits and lengths must leave exactly the same lines, also with every debug line on."""

import asyncio
import logging
import os
import re
import time
import types
import zipfile

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import report, viewer  # noqa: E402
from tests.test_passcode_card import card_pos, click, locked_window, phone_center  # noqa: E402
from tests.windowloop import wait_until  # noqa: E402

PASSCODES = ("4829", "7351604", "903617825541")  # made up
FORMAT = "%(asctime)s [%(process)d] %(levelname)s %(name)s: %(message)s"


@pytest.fixture
def log(tmp_path):
    """Everything PhonyScreen and the library log, down to debug, in a file as the real log is."""
    root, path = logging.getLogger(), tmp_path / "phonyscreen.log"
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter(FORMAT))
    names = ["phonyscreen", "pymobiledevice3"]
    before = root.level, [logging.getLogger(n).level for n in names]
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    for n in names:
        logging.getLogger(n).setLevel(logging.DEBUG)
    yield path
    root.removeHandler(handler)
    handler.close()
    root.setLevel(before[0])
    for n, level in zip(names, before[1]):
        logging.getLogger(n).setLevel(level)


def lines(path, start=0):
    """The log from ``start`` on, without its times and process number, and without durations."""
    text = path.read_text(encoding="utf-8")[start:]
    return [re.sub(r"\d+\.\d+ s\b", "N s", re.sub(r"^\S+ \S+ \[\d+\] ", "", ln)) for ln in text.splitlines()]


def in_report(path, tmp_path):
    z = report.make_report(path, [("iPhone", "iPhone 17")], {"theme": "dark"}, cfg={}, folder=tmp_path / "reports")
    with zipfile.ZipFile(z) as f:
        return "\n".join(f.read(n).decode("utf-8") for n in f.namelist())


def type_digits(code):
    for ch in code:
        for t in (pygame.KEYDOWN, pygame.KEYUP):
            pygame.event.post(pygame.event.Event(t, key=ord(ch), mod=0, unicode=ch, scancode=0))
        pygame.event.post(pygame.event.Event(pygame.TEXTINPUT, text=ch))
        time.sleep(0.02)


@pytest.mark.parametrize("how", ["keyboard", "pad"])
def test_the_window_says_nothing_about_it(monkeypatch, tmp_path, log, how):
    said, whole = [], []
    for i, code in enumerate(PASSCODES):
        folder = tmp_path / str(i)
        folder.mkdir()
        start = {}

        def script(m, seen):
            click(phone_center())  # wakes it: the card
            wait_until(lambda: seen["card"], what="the passcode card")
            time.sleep(0.3)
            if how == "pad":
                click(card_pos(seen, "pad"))
                wait_until(lambda: seen["keypad"], what="the number pad")
            start["at"], n = log.stat().st_size, len(m.posted)
            type_digits(code)
            wait_until(lambda: sum(e[0] == "key" and e[1] for _t, e in m.posted[n:]) >= len(code), what="the digits sent")
            assert "".join(chr(e[2]) for _t, e in m.posted[n:] if e[0] == "key" and e[1]) == code  # they did go to the iPhone
            time.sleep(2.6)  # the card goes by itself

        with monkeypatch.context() as patch:
            locked_window(patch, folder, script)
        said.append(lines(log, start["at"]))
        whole.append(in_report(log, folder))
    assert said[0] == said[1] == said[2], said
    for code, text in zip(PASSCODES, whole):
        assert code not in text and code not in log.read_text(encoding="utf-8")
        assert "digit" not in text.lower() and "passcode typed" not in text.lower()


def mirror(sent):
    """The real mirror and the library's own key handling, down to the keyboard report that goes to the iPhone."""
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)

    async def send_keyboard(sid, keys):
        sent.append(frozenset(keys))

    async def nothing(*a, **k):
        return None

    m._uhs, m._kb_service_id = types.SimpleNamespace(send_keyboard=send_keyboard), 1
    m.client = types.SimpleNamespace(mod_cmd=False, mod_ctrl=False, mod_alt=False, mod_shift=False, pressed_keys=set(),
                                     active_typing={}, active_combos={})
    m._ensure_keyboard = m._set_phone_clipboard = m._restore_phone_clipboard = nothing
    m._typed_texts, m._clip_restore_task, m._kb_used_t = set(), None, 0.0
    m._spawn = lambda coro: asyncio.ensure_future(coro)
    return m


def test_the_mirror_says_nothing_about_it(log):
    said = []
    for code in PASSCODES:
        sent, start = [], log.stat().st_size

        async def main():
            m = mirror(sent)
            for ch in code:
                await m._handle_key(m.client, True, ord(ch))
                await m._handle_key(m.client, False, ord(ch))

        asyncio.run(main())
        assert sum(1 for keys in sent if keys) == len(code)
        said.append([x for x in lines(log, start) if "asyncio" not in x])
    assert said[0] == said[1] == said[2], said


def test_a_pasted_private_copy_and_other_letters_say_no_length(log, monkeypatch):
    """A passcode kept in a password manager, or one with letters the keyboard can't send."""
    monkeypatch.setattr(viewer.LeanMirror, "_handle_key", lambda self, *a: asyncio.sleep(0))
    said = []
    for code in PASSCODES:
        start = log.stat().st_size

        async def main():
            m = mirror([])
            await m._type_keys(code)
            await m._type_text(code + "ş")
            await m._type_text(code + "ş", erase=len(code))

        asyncio.run(main())
        said.append([x for x in lines(log, start) if "asyncio" not in x])
    assert said[0] == said[1] == said[2] and len(said[0]) == 3, said
