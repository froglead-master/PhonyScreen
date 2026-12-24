"""Files dropped on the window (v0.2): what goes on the phone's clipboard, and the window's part."""

import asyncio
import io
import os
import time

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import dropfile, viewer  # noqa: E402
from tests.test_keys import run_window  # noqa: E402


@pytest.fixture(autouse=True)
def _quit_pygame():
    yield
    pygame.quit()


def write(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def png_bytes(fmt="PNG"):
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (4, 3), (200, 10, 10)).save(out, fmt)
    return out.getvalue()


def test_files_go_as_what_they_are(tmp_path):
    d = dropfile.read(write(tmp_path, "Report 2026.PDF", b"%PDF-1.7 x"))
    assert (d.kind, d.uti, d.data, d.name) == ("file", "com.adobe.pdf", b"%PDF-1.7 x", "Report 2026.PDF")
    assert dropfile.read(write(tmp_path, "a.docx", b"PK")).uti == "org.openxmlformats.wordprocessingml.document"
    assert dropfile.read(write(tmp_path, "a.zip", b"PK")).uti == "public.zip-archive"
    assert dropfile.read(write(tmp_path, "a.weird", b"x")).uti == "public.content"  # Files ignores public.data
    assert dropfile.read(write(tmp_path, "noext", b"x")).uti == "public.content"


def test_pictures_and_text(tmp_path):
    png = png_bytes()
    d = dropfile.read(write(tmp_path, "p.png", png))
    assert (d.kind, d.uti, d.data) == ("picture", "public.png", png)  # as it is
    assert dropfile.read(write(tmp_path, "p.JPG", png_bytes("JPEG"))).uti == "public.jpeg"
    d = dropfile.read(write(tmp_path, "p.bmp", png_bytes("BMP")))
    assert (d.kind, d.uti) == ("picture", "public.png") and d.data[:8] == b"\x89PNG\r\n\x1a\n"  # converted
    assert dropfile.read(write(tmp_path, "broken.bmp", b"not a picture")).kind == "file"
    d = dropfile.read(write(tmp_path, "n.txt", "﻿şiir ç".encode("utf-8")))
    assert (d.kind, d.text) == ("text", "şiir ç")
    assert dropfile.read(write(tmp_path, "u16.txt", "ğ".encode("utf-16"))).text == "ğ"
    assert dropfile.read(write(tmp_path, "bin.txt", b"\xff\xfe\x00\xd8")).kind == "file"  # not text after all
    big = dropfile.read(write(tmp_path, "big.txt", b"a" * (dropfile.MAX_TEXT_BYTES + 1)))
    assert (big.kind, big.uti) == ("file", "public.plain-text")


def test_refusals(tmp_path, monkeypatch):
    with pytest.raises(dropfile.DropRefused, match="folder"):
        dropfile.read(str(tmp_path))
    with pytest.raises(dropfile.DropRefused, match="empty"):
        dropfile.read(write(tmp_path, "e.pdf", b""))
    with pytest.raises(dropfile.DropRefused, match="Couldn't read"):
        dropfile.read(str(tmp_path / "gone.pdf"))
    monkeypatch.setattr(dropfile, "MAX_BYTES", 10)
    with pytest.raises(dropfile.DropRefused, match="too big"):
        dropfile.read(write(tmp_path, "b.pdf", b"x" * 11))


def test_items_and_messages(tmp_path):
    pdf = dropfile.Dropped("file", "a.pdf", "com.adobe.pdf", b"%PDF")
    pic = dropfile.Dropped("picture", "p.png", "public.png", b"\x89PNG")
    txt = dropfile.Dropped("text", "n.txt", text="hi")
    its = dropfile.items([pdf, txt])
    assert its[0] == {"types": ["com.adobe.pdf"], "data": {"com.adobe.pdf": {"data": b"%PDF"}}}
    assert its[1]["data"]["public.utf8-plain-text"] == {"data": b"hi"}
    assert "Files" in dropfile.done_message([pdf]) and "Files" in dropfile.done_message([pdf, pic])
    assert dropfile.done_message([pic]) == dropfile.done_message([txt]) == "On the iPhone's clipboard: Ctrl+V pastes it"
    assert all(len(dropfile.done_message(d)) <= 46 for d in ([pdf], [pic], [txt]))  # one line on a Medium phone
    other = dropfile.Dropped("file", "x.weird", dropfile.OTHER, b"x")
    assert dropfile.done_message([pdf, other]).endswith('rename "content" to end in .weird')
    assert dropfile.what([pdf]) == "a.pdf" and dropfile.what([pdf, pic]) == "2 files"
    assert len(dropfile.what([dropfile.Dropped("file", "x" * 60 + ".pdf")])) <= 28
    assert (dropfile.size_text(900), dropfile.size_text(1536 * 1024), dropfile.size_text(50 << 20)) == ("1 KB", "1.5 MB", "50 MB")


class Monitor:
    def __init__(self, fail=False):
        self.sets, self._set_tasks, self.fail = [], set(), fail

    async def _set(self, items, fingerprint, timeout):
        if self.fail:
            raise OSError("gone")
        self.sets.append(items)


def _mirror(monitor):
    m = viewer.LeanMirror.__new__(viewer.LeanMirror)
    m._clipboard_monitor, m._clip_restore_task, m._pushed_images = monitor, None, set()
    m._clip_known, m.drop_result, m._rsd = "old", None, None
    m.note_link_error = lambda *a: None
    return m


def test_send_drop_sets_the_phone_clipboard_and_reports():
    pdf = dropfile.Dropped("file", "a.pdf", "com.adobe.pdf", b"%PDF")
    pic = dropfile.Dropped("picture", "p.png", "public.png", b"\x89PNG")
    mon = Monitor()
    m = _mirror(mon)

    async def main():
        restore = m._clip_restore_task = asyncio.ensure_future(asyncio.sleep(30))
        await m._send_drop([pdf, pic])
        await asyncio.sleep(0)
        assert restore.cancelled()  # a typed ç's "put the old text back" must not replace the file

    asyncio.run(main())
    assert mon.sets == [dropfile.items([pdf, pic])]
    assert m.drop_result == (1, dropfile.done_message([pdf, pic]), dropfile.card([pdf, pic]))
    assert m._clip_known is None and len(m._pushed_images) == 1  # the picture isn't read back as a phone copy
    asyncio.run(m._send_drop([dropfile.Dropped("text", "n.txt", text="hi")]))
    note = [dropfile.Dropped("text", "n.txt", text="hi")]
    assert m.drop_result == (2, dropfile.done_message(note), dropfile.card(note))
    assert m._clip_known == "hi"


def test_send_drop_failure_is_told():
    m = _mirror(Monitor(fail=True))
    asyncio.run(m._send_drop([dropfile.Dropped("file", "a.pdf", "com.adobe.pdf", b"%PDF")]))
    assert m.drop_result == (1, "Couldn't send a.pdf to the iPhone", None)  # (no card: a toast)


def test_drop_on_the_window_reaches_the_mirror(monkeypatch, tmp_path):
    """DROPBEGIN / DROPFILE x2 / DROPCOMPLETE through the real window loop: one send with both files."""
    a, b = write(tmp_path, "a.pdf", b"%PDF"), write(tmp_path, "p.png", png_bytes())
    got = []

    def script(mirror):
        mirror.drop_result = None
        mirror.send_drop = lambda drops: (got.append(drops), setattr(mirror, "drop_result", (1, "done")))
        pygame.event.post(pygame.event.Event(pygame.DROPBEGIN))
        for p in (a, b):
            pygame.event.post(pygame.event.Event(pygame.DROPFILE, file=p))
        pygame.event.post(pygame.event.Event(pygame.DROPCOMPLETE))
        t0 = time.perf_counter()
        while not got and time.perf_counter() - t0 < 5:
            time.sleep(0.05)
        time.sleep(0.3)
        pygame.event.post(pygame.event.Event(pygame.DROPBEGIN))  # a folder: refused, nothing sent
        pygame.event.post(pygame.event.Event(pygame.DROPFILE, file=str(tmp_path)))
        pygame.event.post(pygame.event.Event(pygame.DROPCOMPLETE))
        time.sleep(0.4)

    _, state, _ = run_window(monkeypatch, tmp_path, script)
    assert not state["errors"]
    assert len(got) == 1 and [(d.kind, d.uti) for d in got[0]] == [("file", "com.adobe.pdf"), ("picture", "public.png")]


def test_pictures_and_text_are_never_sent_to_files():
    """They go over as themselves: Files has no Paste for them (owner 2026-12-23: PNGs that the steps sent to Files)."""
    from phonyscreen import dropin

    pic = dropfile.Dropped("picture", "p.png", "public.png", b"\x89PNG")
    txt = dropfile.Dropped("text", "n.txt", text="hi")
    pdf = dropfile.Dropped("file", "a.pdf", "com.adobe.pdf", b"%PDF")
    for drops in ([pic], [pic] * 9, [txt], [pic, txt]):
        kind, lines = dropfile.card(drops)
        assert kind == "paste" and "Files" not in " ".join(lines) + dropfile.done_message(drops)
    for paths in (["a.png"], ["a.png", "b.jpg"], ["n.txt"]):
        assert "Files" not in dropin.describe(paths).sub
    for drops, what in (([pdf, pic], "Pictures paste"), ([pdf, txt], "Text pastes"), ([pdf, pic, txt], "Pictures and text paste")):
        kind, lines = dropfile.card(drops)
        assert kind == "files" and lines == [dropfile.PASTE_WHERE, f"{what} elsewhere, such as in a message."]
        assert dropfile.done_message(drops) == f"On the iPhone's clipboard: files paste in Files, {what.lower()} elsewhere"
