"""One note of what's on the iPhone's clipboard now (known issue #349): a copy is skipped only if the iPhone holds exactly
that. Until then each side remembered only the last text and the last picture on their own, so the same text copied again
after a picture wasn't sent, and the picture was pasted.

Real here: the window loop, ``LeanMirror``'s queue and loops, and pymobiledevice3's clipboard monitor. Made up: the iPhone's
clipboard itself (``IPhone``) and Windows' (conftest's ``fake_clipboard``)."""

import asyncio
import contextlib
import io
import logging
import os
import threading
import time
import types

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
from pymobiledevice3.remote.core_device import pasteboard_service as pb  # noqa: E402

from phonyscreen import config, dropfile, viewer, winclip  # noqa: E402
from tests.test_keys import key  # noqa: E402
from tests.test_lab_smoke import FakeMirror  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402

TEXT, OTHER_TEXT = "milk and eggs", "tea"


def png(colour):
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (8, 8), colour).save(out, "PNG")
    return out.getvalue()


PICTURE, OTHER_PICTURE = png((200, 30, 30)), png((30, 30, 200))


class IPhone:
    """An iPhone's clipboard: what it holds, a number that goes up with each change, and a notification for it."""

    def __init__(self):
        self.items, self.count, self.sets, self.fail, self.listeners = [], 0, [], 0, []

    def _change(self, items):
        self.items, self.count = items, self.count + 1
        for q in list(self.listeners):
            q.put_nowait(1)

    def snapshot(self):
        return {"pasteboard": {"items": self.items, "metadata": {"nonce": "n", "changeCount": self.count}}}

    def set(self, items):  # from the PC
        if self.fail:
            self.fail -= 1
            raise OSError("the iPhone didn't take it")
        self.sets.append(self.holds(items))
        self._change(items)

    def copy(self, what, uti="public.png"):  # by its user
        if isinstance(what, str):
            what = [pb.text_item(what)]
        elif isinstance(what, bytes):
            what = [pb.data_item(uti, what)]
        self.loop.call_soon_threadsafe(self._change, what)

    def holds(self, items=None):
        items = self.items if items is None else items
        if not items:
            return None
        data = items[0]["data"].get(items[0]["types"][0], {}).get("data")
        return data.decode() if items[0]["types"][0].startswith("public.utf8") else data


def connect_to(monkeypatch, phone):
    """pymobiledevice3's clipboard services, talking to ``phone``."""
    class Service:
        def __init__(self, rsd):
            self.service = self

        async def connect(self):
            await asyncio.sleep(0)

        async def close(self):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def send_request(self, request, wanting_reply=True):
            phone.set(request["items"])
            self.reply = phone.snapshot()

        async def receive_response(self):
            return self.reply

        async def set(self, items, *a):
            phone.set(items)

        async def set_text(self, text, *a):
            phone.set([pb.text_item(text)])

        async def get(self, *a):
            return phone.snapshot()

    class Notifications:
        def __init__(self, rsd):
            self.q = asyncio.Queue()

        async def __aenter__(self):
            phone.listeners.append(self.q)
            return self

        async def __aexit__(self, *a):
            phone.listeners.remove(self.q)

        async def notify_register_dispatch(self, name):
            pass

        async def receive_notification(self):
            while True:
                await self.q.get()
                yield {"Name": pb.PASTEBOARD_CHANGED_NOTIFICATION}

    monkeypatch.setattr(pb, "PasteboardService", Service)
    monkeypatch.setattr(pb, "NotificationProxyService", Notifications)


class Connection(FakeMirror):
    """The window's mirror: everything about the clipboard goes through a real ``LeanMirror`` on a loop of its own."""

    def __init__(self, phone):
        super().__init__()
        self.up, self.over = threading.Event(), None
        self.thread = threading.Thread(target=lambda: asyncio.run(self._run(phone)), daemon=True)
        self.thread.start()
        assert self.up.wait(10)

    async def _run(self, phone):
        rsd = types.SimpleNamespace(service=types.SimpleNamespace(address=("::1", 1)), product_version="27.3")
        m = self.real = viewer.LeanMirror(rsd, 900)
        self.keys = []

        async def handle_key(client, down, keysym):
            self.keys.append((down, keysym))
            if down and keysym == pygame.K_v:
                self.pasted.append(phone.holds())

        async def nothing(*a, **k):
            pass

        self.pasted = []
        m._handle_key, m._ensure_keyboard, m._release_keyboard = handle_key, nothing, nothing
        m._uhs, m._kb_service_id = types.SimpleNamespace(send_keyboard=nothing), 1
        m._loop = phone.loop = asyncio.get_running_loop()
        m.input_evt, m._clip_pull_evt, self.over = asyncio.Event(), asyncio.Event(), asyncio.Event()
        await m._clipboard_monitor.start()
        tasks = [asyncio.create_task(m._input_worker()), asyncio.create_task(m._clip_pull_loop())]
        await asyncio.sleep(0.1)  # what the iPhone holds at the start is read
        self.up.set()
        await self.over.wait()
        await m._clipboard_monitor.stop()
        for t in tasks:
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await t

    phone_clip = property(lambda self: self.real.phone_clip if "real" in self.__dict__ else None, lambda self, v: None)
    phone_image = property(lambda self: self.real.phone_image if "real" in self.__dict__ else None, lambda self, v: None)
    drop_result = property(lambda self: self.real.drop_result)
    clip_unsent = property(lambda self: getattr(self.real, "clip_unsent", False))
    clip_typed_since = property(lambda self: getattr(self.real, "clip_typed_since", False))

    def post_input(self, *event):
        super().post_input(*event)
        if event[0] in ("clip_to_phone", "clip_image_to_phone", "type_text", "type_keys", "key"):
            self.real.post_input(*event)

    def pull_phone_clipboard(self, delay=0.0):
        self.real.pull_phone_clipboard(delay)

    def send_drop(self, drops):
        self.real.send_drop(drops)

    def drop(self):
        self.real._loop.call_soon_threadsafe(self.over.set)
        self.thread.join(5)


class Desk:
    """The PC with PhonyScreen open and an iPhone connected: copy on either, switch windows, paste."""

    def __init__(self, monkeypatch, clip, phone):
        self.clip, self.phone, self.box, self.windows = clip, phone, None, []
        connect_to(monkeypatch, phone)
        real_text, real_set = winclip.set_text, clip._put

        def set_text(text, hwnd=None, private=False):
            self.windows.append(text)
            return real_text(text, hwnd, private)

        def set_formats(formats, hwnd=None):
            self.windows.append("a picture")
            return real_set(image=PICTURE)

        monkeypatch.setattr(winclip, "set_text", set_text)
        monkeypatch.setattr(winclip, "set_formats", set_formats)

    @property
    def mirror(self):
        return self.box["mirror"]

    def settle(self, seconds=0.35):
        time.sleep(seconds)

    def leave(self):
        pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSLOST, window=None))
        self.settle()

    def come_back(self):
        pygame.event.post(pygame.event.Event(pygame.WINDOWFOCUSGAINED, window=None))
        self.settle()

    def copy(self, what, private=False):
        """A copy on the PC, in another window; then back to PhonyScreen."""
        self.leave()
        self.clip._put(text=what if isinstance(what, str) else None, private=private,
                       image=what if isinstance(what, bytes) else None)
        self.come_back()

    def copy_on_iphone(self, what):
        self.phone.copy(what)
        self.settle(0.5)

    def type(self, letter="\u00e7"):
        """A letter the virtual keyboard can't type: it goes through the iPhone's clipboard."""
        key(ord(letter), unicode=letter)

    def paste(self):
        key(pygame.K_v, mod=pygame.KMOD_LCTRL, unicode="\x16")
        self.settle()
        return self.mirror.pasted[-1] if self.mirror.pasted else None

    def reconnect(self, restarted=False):
        self.mirror.drop()
        if restarted:
            self.phone.items, self.phone.count = [], 0
        self.box["mirror"] = Connection(self.phone)
        self.settle(0.5)


@pytest.fixture
def desk(monkeypatch, tmp_path, fake_clipboard, caplog):
    phone = IPhone()
    d = Desk(monkeypatch, fake_clipboard, phone)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")

    def backend(box, target_h, ready, rsd_addr, prepare):
        d.box = box
        box["mirror"] = Connection(phone)
        ready.set()
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))

    monkeypatch.setattr(viewer, "run_backend", backend)

    def play(script):
        errors = []

        def runner():
            try:
                wait_until(lambda: d.box is not None and d.box.get("mirror") is not None
                           and d.mirror.display_map is not None, what="the window")
                d.settle()
                d.come_back()
                script(d)
            except BaseException as e:  # noqa: BLE001 - raised below, in the test
                errors.append(e)
            finally:
                wait_until(post_quit, what="pygame to take the QUIT")

        threading.Thread(target=runner, daemon=True).start()
        with caplog.at_level(logging.INFO), deadline():
            assert viewer.main([]) == 0
        d.mirror.drop()
        if errors:
            raise errors[0]

    d.play, d.log = play, caplog
    return d


# -- the PC's copies -----------------------------------------------------------------------------------------------------
def test_the_same_text_again_after_a_picture(desk):
    """The owner's case (2026-12-23)."""
    def script(d):
        d.copy(TEXT)
        d.copy(PICTURE)
        assert d.phone.holds() == PICTURE
        d.copy(TEXT)
        assert d.phone.holds() == TEXT and d.paste() == TEXT

    desk.play(script)


def test_the_same_picture_again_after_a_text(desk):
    def script(d):
        d.copy(PICTURE)
        d.copy(TEXT)
        d.copy(PICTURE)
        assert d.phone.holds() == PICTURE and d.paste() == PICTURE

    desk.play(script)


def test_the_same_text_again_after_a_dropped_file(desk):
    def script(d):
        d.copy(TEXT)
        d.mirror.send_drop([dropfile.Dropped("file", "a.pdf", "com.adobe.pdf", b"%PDF")])
        d.settle()
        assert d.phone.holds() == b"%PDF"
        d.copy(TEXT)
        assert d.phone.holds() == TEXT

    desk.play(script)


@pytest.mark.parametrize("theirs", [OTHER_PICTURE, [pb.data_item("com.apple.notes.richtext", b"x")]],
                         ids=["picture", "something else"])
def test_the_same_text_again_after_a_copy_on_the_iphone(desk, theirs):
    def script(d):
        d.copy(TEXT)
        d.copy_on_iphone(theirs)
        d.copy(TEXT)
        assert d.phone.holds() == TEXT

    desk.play(script)


def test_the_same_picture_again_after_typing_through_the_clipboard(desk):
    """ç is typed by pasting it; a picture can't be put back afterwards, so the iPhone holds the ç."""
    def script(d):
        d.copy(PICTURE)
        d.mirror.post_input("type_text", "\u00e7")
        d.settle(2.2)
        assert d.phone.holds() == "\u00e7"
        d.copy(PICTURE)
        assert d.phone.holds() == PICTURE

    desk.play(script)


@pytest.mark.parametrize("wait", [2.2, 0.0], ids=["later", "at once"])
def test_a_picture_then_a_typed_letter_then_ctrl_v(desk, wait):
    """The owner's try (2026-12-23): one copy, ç, Ctrl+V, and no second copy on the PC. The ç was pasted again."""
    def script(d):
        d.copy(PICTURE)
        d.type()
        d.settle(wait)
        assert d.paste() == PICTURE and d.phone.holds() == PICTURE
        n = len(d.phone.sets)
        assert d.paste() == PICTURE and len(d.phone.sets) == n  # once is enough
        d.type("\u015f")
        d.settle(wait)
        assert d.paste() == PICTURE  # and again after the next one

    desk.play(script)


def test_a_text_then_a_typed_letter_then_ctrl_v(desk):
    """Put back 1.5 s after the last letter; a Ctrl+V before that must not paste the letter either."""
    def script(d):
        d.copy(TEXT)
        d.type()
        assert d.paste() == TEXT
        d.settle(2.2)
        d.type()
        d.settle(2.2)
        assert d.phone.holds() == TEXT  # put back
        n = len(d.phone.sets)
        assert d.paste() == TEXT and len(d.phone.sets) == n  # so it isn't sent again

    desk.play(script)


@pytest.mark.parametrize("theirs", [OTHER_TEXT, OTHER_PICTURE, [pb.data_item("com.apple.notes.richtext", b"x")]],
                         ids=["text", "picture", "something else"])
@pytest.mark.parametrize("first", ["the letter", "their copy"])
def test_not_over_something_newer_from_the_iphone(desk, theirs, first):
    def script(d):
        d.copy(PICTURE)
        if first == "the letter":
            d.type()
            d.settle(2.2)
        d.copy_on_iphone(theirs)
        if first == "their copy":
            d.type()
            d.settle(2.2)
        n = len(d.phone.sets)
        d.paste()
        assert PICTURE not in d.phone.sets[n:] and d.phone.holds() != PICTURE

    desk.play(script)


def test_a_private_copy_and_a_typed_letter(desk):
    def script(d):
        d.copy("hunter2", private=True)
        d.type()
        d.settle(2.2)
        d.paste()
        d.settle(0.6)
        assert "hunter2" not in d.phone.sets  # typed key by key, as before
        typed = "".join(chr(k) for down, k in d.mirror.keys if down and 0x20 <= k < 0x7F)
        assert "hunter2" in typed

    desk.play(script)


def test_a_copy_the_iphone_didnt_take_is_sent_the_next_time(desk):
    def script(d):
        d.phone.fail = 1
        d.copy(TEXT)
        assert d.phone.holds() is None
        d.leave()
        d.come_back()
        assert d.phone.holds() == TEXT

    desk.play(script)


# -- a reconnect ---------------------------------------------------------------------------------------------------------
def test_the_same_text_copied_again_after_a_reconnect(desk):
    """The iPhone restarted, so its clipboard is empty: PhonyScreen can't know, and sends."""
    def script(d):
        d.copy(TEXT)
        d.reconnect(restarted=True)
        d.copy(TEXT)
        assert d.phone.holds() == TEXT

    desk.play(script)


def test_pasting_after_a_reconnect_with_no_new_copy(desk):
    def script(d):
        d.copy(TEXT)
        d.reconnect(restarted=True)
        assert d.paste() == TEXT

    desk.play(script)


def test_a_copy_lost_with_the_connection_is_sent_after_the_reconnect(desk):
    """The iPhone still holds its older text then: not something newer than a copy that never arrived."""
    def script(d):
        d.copy_on_iphone(OTHER_TEXT)
        d.phone.fail = 1
        d.copy(TEXT)
        d.reconnect()
        d.leave()
        d.come_back()
        assert d.phone.holds() == TEXT

    desk.play(script)


def test_a_copy_counts_as_unsent_until_it_is_there():
    """Also one the connection dropped before its turn came."""
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m._loop = m.input_evt = None
    m.post_input("clip_to_phone", TEXT)
    assert m.clip_unsent


def test_an_old_copy_never_replaces_what_the_iphone_copied_meanwhile(desk):
    def script(d):
        d.copy(TEXT)
        d.mirror.drop()
        d.phone.items, d.phone.count = [pb.text_item(OTHER_TEXT)], d.phone.count + 1
        d.box["mirror"] = Connection(d.phone)
        d.settle(0.5)
        d.leave()
        d.come_back()
        assert d.phone.holds() == OTHER_TEXT and d.paste() == OTHER_TEXT
        d.copy(TEXT)  # a new copy, though, is newer than the iPhone's
        assert d.phone.holds() == TEXT

    desk.play(script)


# -- the iPhone's copies -------------------------------------------------------------------------------------------------
def test_the_same_text_copied_again_on_the_iphone_after_a_picture(desk):
    def script(d):
        d.copy_on_iphone(TEXT)
        d.copy_on_iphone(PICTURE)
        d.copy_on_iphone(TEXT)
        assert d.windows == [TEXT, "a picture", TEXT] and d.clip.text == TEXT

    desk.play(script)


def test_a_picture_from_the_pc_copied_again_on_the_iphone(desk):
    def script(d):
        d.copy(PICTURE)
        d.settle(3.2)  # (pymobiledevice3 takes the same content within 3 s for our own)
        d.copy(TEXT)
        d.copy_on_iphone(PICTURE)
        assert d.windows == ["a picture"]

    desk.play(script)


def test_a_text_from_the_pc_copied_on_the_iphone_after_a_private_copy(desk):
    """Windows holds the password then: the iPhone's copy is the newer one."""
    def script(d):
        d.copy(TEXT)
        d.settle(3.2)
        d.copy("hunter2", private=True)
        d.copy_on_iphone(TEXT)
        assert d.windows == [TEXT]

    desk.play(script)


def test_the_first_copy_on_the_iphone_after_a_reconnect(desk):
    """Each connection counts the iPhone's copies from 1: the first one looked like the last connection's only one."""
    def script(d):
        d.copy_on_iphone(TEXT)
        d.reconnect()
        d.copy_on_iphone(OTHER_TEXT)
        assert d.windows == [TEXT, OTHER_TEXT]

    desk.play(script)


# -- what must stay as it was --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("theirs", [TEXT, PICTURE], ids=["text", "picture"])
def test_a_copy_from_the_iphone_never_goes_back(desk, theirs):
    def script(d):
        d.copy_on_iphone(theirs)
        assert len(d.windows) == 1
        for _ in range(2):
            d.leave()
            d.come_back()
        d.paste()
        d.reconnect(restarted=True)
        d.leave()
        d.come_back()
        d.paste()
        assert d.phone.sets == []

    desk.play(script)


def test_nor_when_a_clipboard_manager_writes_it_again(desk):
    def script(d):
        d.copy_on_iphone(TEXT)
        d.copy(TEXT)
        assert d.phone.sets == []

    desk.play(script)


def test_a_copy_from_the_pc_isnt_read_back_as_the_iphones(desk):
    def script(d):
        for what in (TEXT, PICTURE, TEXT):
            d.copy(what)
            d.leave()
            d.come_back()
        assert d.windows == [] and d.phone.sets == [TEXT, PICTURE, TEXT]

    desk.play(script)


def test_the_snipping_tools_double_update_is_sent_once(desk):
    def script(d):
        d.copy(PICTURE)
        d.clip._put(image=PICTURE)  # Windows' number goes up again, the picture is the same
        d.come_back()
        d.clip._put(image=PICTURE)
        d.paste()
        assert d.phone.sets == [PICTURE] and d.mirror.pasted == [PICTURE]

    desk.play(script)


def test_a_private_copy_never_reaches_the_iphones_clipboard(desk):
    def script(d):
        d.copy("hunter2", private=True)
        d.paste()
        d.reconnect(restarted=True)
        d.leave()
        d.come_back()
        d.paste()
        d.phone.fail = 1  # nor after a copy that failed
        d.copy(TEXT)
        d.copy("hunter2", private=True)
        d.leave()
        d.come_back()
        assert d.phone.sets == []

    desk.play(script)


# -- the log -------------------------------------------------------------------------------------------------------------
def test_the_log_says_what_and_why_but_not_the_content(desk):
    def script(d):
        d.copy(TEXT)
        d.copy(TEXT)
        d.copy(PICTURE)
        d.copy(PICTURE)
        d.copy("hunter2", private=True)
        d.copy_on_iphone(OTHER_TEXT + "!!")
        d.leave()
        d.come_back()

    desk.play(script)
    said = desk.log.text
    for line in ("Windows text -> phone clipboard (13 chars)", "Windows text not sent: the iPhone's clipboard has it already",
                 "Windows picture -> phone clipboard", "Windows picture not sent: the iPhone's clipboard has it already",
                 "Windows copy marked private: not sent", "Windows copy not sent: it came from the iPhone"):
        assert line in said, line
    for secret in (TEXT, "milk", "hunter2", OTHER_TEXT + "!!"):
        assert secret not in said
