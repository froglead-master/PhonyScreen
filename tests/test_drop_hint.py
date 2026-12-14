"""Guided file drop (v0.7 R17): the hint while files are dragged over the window (dropin.py) and the card after
the drop (Open Files, Paste)."""

import ctypes
import os
import sys
import time

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import appsearch, chrome, dropfile, dropin, overlays, viewer  # noqa: E402
from tests.test_lab_smoke import H, W  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402
from tests.windowloop import wait_until  # noqa: E402


def write(tmp_path, name, data=b"x"):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def test_the_hint_says_what_a_drop_does(tmp_path):
    pdf = write(tmp_path, "Quarterly report final version.pdf")
    h = dropin.describe([pdf])
    assert h.ok and h.title == "Drop to send to iPhone"
    sub = h.sub.replace(" ", " ")
    assert "names it by its type" in sub and "not “Quarterly report fina…”" in sub  # up front: the iPhone names it
    assert dropin.describe([write(tmp_path, "a.png"), write(tmp_path, "b.jpg")]).sub == "Then paste them in any app"
    assert dropin.describe([write(tmp_path, "a.webp")]).sub == "Then paste it in any app"
    assert dropin.describe([write(tmp_path, "n.txt")]).sub == "Its text, ready to paste"
    assert dropin.describe([pdf, write(tmp_path, "z.zip")]).sub == "The iPhone names each file by its type"
    folder = dropin.describe([str(tmp_path)])
    assert not folder.ok and folder.title == "Folders can't be sent"


def test_the_card_after_a_drop():
    pdf = dropfile.Dropped("file", "a.pdf", "com.adobe.pdf", b"%PDF")
    odd = dropfile.Dropped("file", "data.xyz", dropfile.OTHER, b"1")
    pic = dropfile.Dropped("picture", "p.png", "public.png", b"1")
    assert dropfile.card([pdf]) == ("files", [dropfile.PASTE_WHERE])
    assert "On My iPhone" in dropfile.PASTE_WHERE  # which folder, not just "a folder" (hand pass of 0.7.3)
    assert dropfile.card([odd])[1][-1] == "Then rename “content” to end in .xyz."
    assert dropfile.card([pic])[0] == "paste"
    pygame.init()
    from phonyscreen import style

    style.reset()
    _s, hits = overlays.drop_card(380, 1.0, "files", ["Paste it in Files, in a folder."], False)
    assert set(hits) == {"files", "paste", "close"} and hits["files"].right > hits["paste"].right  # next step at the right
    _s, hits = overlays.drop_card(380, 1.0, "files", ["Paste it in Files, in a folder."], True)
    assert hits["paste"].right > hits["files"].right  # Files is open: Paste is next
    s_open, _h = overlays.drop_card(380, 1.0, "files", [dropfile.PASTE_WHERE], True)
    s_pasted, hits = overlays.drop_card(380, 1.0, "files", [dropfile.PASTE_WHERE], True, pasted=True)
    assert set(hits) == {"files", "paste", "close"} and hits["paste"].right > hits["files"].right  # Paste again
    assert s_pasted.get_height() > s_open.get_height()  # (its words: where it went, and what to do if it's not)
    assert "Paste again" in overlays.DROP_CARD_PASTED
    _s, hits = overlays.drop_card(380, 1.0, "paste", ["Paste it where you want it."], False)
    assert set(hits) == {"paste", "close"}


def _hdrop_data_object(paths):
    """A real IDataObject holding CF_HDROP, as Explorer's drag has."""
    from ctypes import wintypes

    from phonyscreen import dragout as d

    shell32 = ctypes.WinDLL("shell32")
    shell32.SHCreateDataObject.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p,
                                           ctypes.POINTER(d.GUID), ctypes.POINTER(ctypes.c_void_p)]
    shell32.SHCreateDataObject.restype = ctypes.c_long
    obj = ctypes.c_void_p()
    assert shell32.SHCreateDataObject(None, 0, None, None, ctypes.byref(d.IID_IDataObject), ctypes.byref(obj)) == 0
    names = ("\0".join(paths) + "\0\0").encode("utf-16-le")
    header = (20).to_bytes(4, "little") + bytes(8) + (0).to_bytes(4, "little") + (1).to_bytes(4, "little")
    fmt = d.FORMATETC(dropin.CF_HDROP, None, d.DVASPECT_CONTENT, -1, d.TYMED_HGLOBAL)
    med = d.STGMEDIUM(d.TYMED_HGLOBAL, d._hglobal(header + names), None)
    hr = d._vcall(obj.value, 7, ctypes.c_long, [ctypes.POINTER(d.FORMATETC), ctypes.POINTER(d.STGMEDIUM), wintypes.BOOL],
                  ctypes.byref(fmt), ctypes.byref(med), True)  # IDataObject::SetData (it takes the HGLOBAL)
    assert hr == 0
    return obj.value


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_drop_target_through_com(tmp_path):
    """DragEnter / DragLeave / Drop called through the IDropTarget vtable with a real CF_HDROP data object."""
    from ctypes import wintypes

    from phonyscreen import dragout as d

    a, b = write(tmp_path, "a.pdf"), write(tmp_path, "ş.png")
    events = []
    target = dropin._DropTarget(lambda k, v: events.append((k, v)))
    ptr = target.new_ref()
    data = _hdrop_data_object([a, b])
    effect = wintypes.DWORD(7)
    PDW = ctypes.POINTER(wintypes.DWORD)
    enter = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_int64, PDW]
    assert d._vcall(ptr, 3, ctypes.c_long, enter, data, 0, 0, ctypes.byref(effect)) == 0
    assert effect.value == d.DROPEFFECT_COPY and events[-1][0] == "enter" and events[-1][1].ok
    assert d._vcall(ptr, 4, ctypes.c_long, [wintypes.DWORD, ctypes.c_int64, PDW], 0, 0, ctypes.byref(effect)) == 0
    assert d._vcall(ptr, 5, ctypes.c_long, []) == 0 and events[-1] == ("leave", None)
    d._vcall(ptr, 3, ctypes.c_long, enter, data, 0, 0, ctypes.byref(effect))
    assert d._vcall(ptr, 6, ctypes.c_long, enter, data, 0, 0, ctypes.byref(effect)) == 0  # Drop
    assert events[-1] == ("drop", [a, b])  # the names as they are (ş)
    folder = _hdrop_data_object([str(tmp_path)])
    d._vcall(ptr, 3, ctypes.c_long, enter, folder, 0, 0, ctypes.byref(effect))
    assert effect.value == d.DROPEFFECT_NONE and not events[-1][1].ok  # a folder: refused, and it says why
    d._release(data)
    d._release(folder)
    d._release(ptr)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_window_hint_then_card_opens_files_and_pastes(monkeypatch, tmp_path):
    """The real window loop: the hint while dragged over, the drop sent, the card; Open Files opens the Files
    app, Paste sends Cmd+V (not Windows' clipboard) and puts the card away."""
    pdf = write(tmp_path, "a.pdf", b"%PDF")
    opened = []

    def fake_open(provider, bundle):
        import concurrent.futures

        opened.append(bundle)
        f = concurrent.futures.Future()
        f.set_result(None)
        return f

    monkeypatch.setattr(appsearch, "open_on_phone", fake_open)
    got = {"sent": []}

    def script(mirror):
        mirror.drop_result = None

        def send_drop(drops):
            got["sent"].append(drops)
            mirror.drop_result = (1, dropfile.done_message(drops), dropfile.card(drops))

        mirror.send_drop = send_drop
        lay = chrome.compute((W, H), viewer.bezel_width(W, H), 1.0)
        def outline():  # the hint's accent outline, a margin in from the screen's left edge
            s = pygame.display.get_surface()
            return any((lambda c: c[2] > c[0] + 60)(s.get_at((x, lay.screen.centery)))
                       for x in range(lay.screen.left + 8, lay.screen.left + 24))

        got["before"] = outline()
        pygame.event.post(pygame.event.Event(viewer.DROP_EVENT, kind="enter", value=dropin.describe([pdf])))
        time.sleep(0.3)
        got["during"] = outline()
        pygame.event.post(pygame.event.Event(viewer.DROP_EVENT, kind="drop", value=[pdf]))
        wait_until(lambda: got["sent"], what="the drop sent")
        time.sleep(0.4)
        w = lay.screen.w - 24
        surf, hits = overlays.drop_card(w, 1.0, "files", dropfile.card(got["sent"][0])[1], False)
        x = lay.screen.x + 12
        y = lay.screen.bottom - surf.get_height() - max(40, int(lay.screen.h * 0.06))
        n = len(mirror.posted)
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=hits["files"].move(x, y).center, button=1))
        time.sleep(0.4)
        s2, hits2 = overlays.drop_card(w, 1.0, "files", dropfile.card(got["sent"][0])[1], True)
        y2 = lay.screen.bottom - s2.get_height() - max(40, int(lay.screen.h * 0.06))
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=hits2["paste"].move(x, y2).center, button=1))
        time.sleep(0.4)
        # the card stays after Paste (it lands only in a folder Files shows): Paste again works
        s3, hits3 = overlays.drop_card(w, 1.0, "files", dropfile.card(got["sent"][0])[1], True, pasted=True)
        y3 = lay.screen.bottom - s3.get_height() - max(40, int(lay.screen.h * 0.06))
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=hits3["paste"].move(x, y3).center, button=1))
        time.sleep(0.4)
        got["posted"] = [e for _t, e in mirror.posted[n:]]

    run_window(monkeypatch, tmp_path, script)
    assert not got["before"] and got["during"]  # the hint shows while files are over the window
    assert [[d.uti for d in drops] for drops in got["sent"]] == [["com.adobe.pdf"]]
    assert opened == [viewer.FILES_APP]
    keys = [e for e in got["posted"] if e[0] == "key"]
    assert keys == [("key", True, viewer.CMD_KEYSYM), ("key", True, pygame.K_v), ("key", False, pygame.K_v),
                    ("key", False, viewer.CMD_KEYSYM)] * 2  # Paste, then Paste again on the card that stayed
    assert not [e for e in got["posted"] if e[0] == "touch"]  # the card's buttons are no taps on the phone
