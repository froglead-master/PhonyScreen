"""After typing ç / ş / emoji through the phone's clipboard, PhonyScreen puts the phone's earlier text back. That
put-back, read back by the clipboard monitor, is not a copy made on the phone: it must not reach Windows'
clipboard (owner 2026-12-11, phone session: it replaced what was copied on Windows; after a dropped file,
the file's text would have gone there)."""

import asyncio
import time
import types

from phonyscreen import mirror as stream
from phonyscreen import viewer


def mirror():
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m._typed_texts, m._pushed_images = set(), set()
    m._clip_known, m._put_back, m._clip_seq = "the phone's own text", (None, 0.0), 0
    m.phone_clip = m.phone_image = None
    sets = []

    async def set_clip(text):
        sets.append(text)

    m._set_phone_clipboard = set_clip
    return m, sets


def test_the_put_back_text_isnt_a_phone_copy(monkeypatch):
    monkeypatch.setattr(stream, "RESTORE_AFTER", 0.0)
    m, sets = mirror()
    asyncio.run(m._restore_phone_clipboard())
    assert sets == ["the phone's own text"]
    m._on_device_clipboard(types.SimpleNamespace(text="the phone's own text", image=None))  # read back
    assert m.phone_clip is None  # nothing for Windows' clipboard
    m._on_device_clipboard(types.SimpleNamespace(text="the phone's own text", image=None))  # copied again later
    assert m.phone_clip == (1, "the phone's own text", False)  # a real copy on the phone goes to Windows as before


def test_a_new_copy_on_the_phone_still_reaches_windows(monkeypatch):
    monkeypatch.setattr(stream, "RESTORE_AFTER", 0.0)
    m, _ = mirror()
    asyncio.run(m._restore_phone_clipboard())
    m._on_device_clipboard(types.SimpleNamespace(text="something copied on the phone", image=None))
    assert m.phone_clip == (1, "something copied on the phone", False)


def test_the_put_back_echo_expires(monkeypatch):
    m, _ = mirror()
    m._put_back = ("old", time.monotonic() - stream.PUT_BACK_ECHO - 1)
    m._on_device_clipboard(types.SimpleNamespace(text="old", image=None))
    assert m.phone_clip == (1, "old", False)  # long after: a copy like any other
