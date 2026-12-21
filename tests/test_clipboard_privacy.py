"""Clipboard privacy: Windows copies a password manager marks private never reach the phone's clipboard (an
explicit Ctrl+V types them as keys), and phone copies marked private are marked the same way on Windows.

The window-loop tests use a fake clipboard: tests never read or change the real one on a developer's PC
(only on CI, where it holds nothing of anyone's)."""

import asyncio
import os
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import phoneclip, viewer, winclip  # noqa: E402
from tests.test_keys import key, run_window  # noqa: E402
from tests.windowloop import wait_until  # noqa: E402


# --- telling a private copy -------------------------------------------------------------------------------

def judge(formats: dict) -> bool:
    return winclip.judge_private(lambda name: name in formats, lambda name: formats.get(name))


def test_private_markers():
    assert not judge({})
    assert judge({"ExcludeClipboardContentFromMonitorProcessing": None})
    assert judge({"Clipboard Viewer Ignore": None})
    assert judge({"CanIncludeInClipboardHistory": 0})
    assert judge({"CanUploadToCloudClipboard": 0})
    assert not judge({"CanIncludeInClipboardHistory": 1, "CanUploadToCloudClipboard": 1})
    assert not judge({"CanIncludeInClipboardHistory": None})  # present but unreadable: not a zero


def test_keyable_text():
    assert viewer.keyable_text("hunter2!@#") == "hunter2!@#"
    assert viewer.keyable_text("a\r\nb\tc") == "a\nb\tc"
    assert viewer.keyable_text("şifre") is None  # only a paste types it
    assert viewer.keyable_text("x" * (viewer.PRIVATE_TYPE_MAX + 1)) is None


# --- Windows -> phone, in the real window loop -------------------------------------------------------------

class FakeClipboard:
    def __init__(self, monkeypatch, text, private):
        self.seq, self.text, self.private = 100, text, private
        monkeypatch.setattr(winclip, "sequence_number", lambda: self.seq)
        monkeypatch.setattr(winclip, "read_text", lambda: (self.text, self.private))
        monkeypatch.setattr(winclip, "is_private", lambda: self.private)
        monkeypatch.setattr(winclip, "has_image", lambda: False)


def focus():
    pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSGAINED, window=None))


def ctrl_v():
    key(pygame.K_v, mod=pygame.KMOD_LCTRL, unicode="\x16")


def sent(mirror, kind):
    return [e for _, e in mirror.posted if e[0] == kind]


def test_private_copy_never_synced_and_typed_on_paste(monkeypatch, tmp_path):
    clip = FakeClipboard(monkeypatch, "s3cret!", private=True)

    def script(mirror):
        focus()
        time.sleep(0.3)  # the focus sync looks at the clipboard
        ctrl_v()
        wait_until(lambda: sent(mirror, "type_keys"), what="the private copy typed")
        ctrl_v()  # the same copy again: typed again
        wait_until(lambda: len(sent(mirror, "type_keys")) == 2, what="typed a second time")

    mirror, state, _ = run_window(monkeypatch, tmp_path, script)
    assert not state["errors"]
    assert sent(mirror, "clip_to_phone") == []  # never on the phone's clipboard
    assert sent(mirror, "type_keys") == [("type_keys", "s3cret!")] * 2
    # no Cmd+V either: the phone would paste whatever its clipboard held
    assert not [e for _, e in mirror.posted if e[0] == "key" and e[2] == pygame.K_v]
    assert clip.seq == 100


def test_ordinary_copy_still_synced(monkeypatch, tmp_path):
    FakeClipboard(monkeypatch, "hello", private=False)

    def script(mirror):
        ctrl_v()
        wait_until(lambda: sent(mirror, "clip_to_phone"), what="the copy sent")

    mirror, state, _ = run_window(monkeypatch, tmp_path, script)
    assert not state["errors"]
    assert sent(mirror, "clip_to_phone") == [("clip_to_phone", "hello")]
    assert sent(mirror, "type_keys") == []
    assert [e for _, e in mirror.posted if e[0] == "key" and e[2] == pygame.K_v]  # Cmd+V pastes it


def test_private_copy_with_letters_only_a_paste_can_type(monkeypatch, tmp_path):
    FakeClipboard(monkeypatch, "güçlü", private=True)

    def script(mirror):
        ctrl_v()
        time.sleep(0.4)

    mirror, state, _ = run_window(monkeypatch, tmp_path, script)
    assert not state["errors"]
    assert sent(mirror, "clip_to_phone") == [] and sent(mirror, "type_keys") == []


def test_type_keys_presses_each_character():
    events = []
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m.client = object()

    async def handle_key(client, down, keysym):
        events.append((down, keysym))

    m._handle_key = handle_key
    asyncio.run(m._type_keys("aB\n"))
    assert events == [(True, 0x61), (False, 0x61), (True, 0x42), (False, 0x42), (True, 0xFF0D), (False, 0xFF0D)]


# --- phone -> Windows -----------------------------------------------------------------------------------

def snapshot(types, metadata=None):
    item = {"types": types, "data": {"public.utf8-plain-text": {"data": b"pw"}}}
    return {"pasteboard": {"items": [item], "metadata": metadata or {"changeCount": 3}}}


def test_concealed_phone_copies():
    assert not phoneclip.snapshot_concealed(snapshot(["public.utf8-plain-text"]))
    assert phoneclip.snapshot_concealed(snapshot(["public.utf8-plain-text", "org.nspasteboard.ConcealedType"]))
    assert phoneclip.snapshot_concealed(snapshot(["public.utf8-plain-text"], {"localOnly": True}))


def test_content_says_concealed():
    from pymobiledevice3.remote.core_device import pasteboard_service as pb

    phoneclip.install()
    phoneclip.install()  # twice is harmless
    plain = pb.PasteboardContent.from_snapshot(snapshot(["public.utf8-plain-text"]))
    secret = pb.PasteboardContent.from_snapshot(snapshot(["public.utf8-plain-text", "org.nspasteboard.ConcealedType"]))
    assert (plain.text, plain.concealed) == ("pw", False)
    assert (secret.text, secret.concealed) == ("pw", True)


def test_phone_copy_keeps_its_privacy():
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m._typed_texts, m._clip_seq, m._clip_known, m.phone_clip, m.phone_image = set(), 0, None, None, None
    m._put_back = (None, 0.0)

    class Content:
        text, image, concealed = "pw", None, True

    m._on_device_clipboard(Content())
    assert m.phone_clip == (1, "pw", True)


# --- the real clipboard: only on CI ---------------------------------------------------------------------

@pytest.mark.real_clipboard
@pytest.mark.skipif(not os.environ.get("CI") or os.name != "nt", reason="changes the real clipboard: CI only")
def test_real_clipboard_round_trip():
    assert winclip.set_text("not secret")
    assert winclip.read_text() == ("not secret", False)
    assert winclip.set_text("secret", private=True)
    assert winclip.read_text() == ("secret", True)
    assert winclip.is_private()
    winclip.set_text("")
