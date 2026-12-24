"""The QR code's card (roadmap 10c, item 5): the site it opens is always there, whole or with its end."""

import gc
import os
import sys
import time

import pygame
import pytest

from phonyscreen import qrcard, qrscan, style, viewer, windowcard
from tests.test_failcard import SCALES, screens
from tests.test_lab_smoke import H, W
from tests.test_overlays import run_window
from tests.windowloop import wait_until

CYRILLIC, CYRILLIC_SITE = "https://\u0430\u0440\u0440\u04cf\u0435.com/login", "xn--80ak6aa92e.com"  # "apple.com" in Cyrillic letters
TURKISH = "https://çiçek.example/menu"
LONG = "https://summer-exhibition.tickets.visitors.harbour-museum.example/visit"
CODES = ["https://a.example", "https://tickets.harbour-museum.example/visit", LONG, CYRILLIC, TURKISH, "https://" + "a" * 60 + "." + "b" * 60 + ".example",
         "Table 12, ask for the vegetarian menu", "WIFI:S:Harbour Guests;T:WPA;P:secret;;", "x" * 300]


@pytest.fixture
def pg():
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    pygame.display.set_mode((100, 100))
    style.reset()
    qrcard._DRAWN.clear()
    yield
    pygame.quit()
    style.reset()
    qrcard._DRAWN.clear()


def look(text):
    return qrcard.look_of(qrscan.Found(text, (), (1, 1)))


# -- where it goes ------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["https://evil.example\\@good.example", "https://evil.example\\.good.example/", "https://%65vil.example",
                                  "https://good.example%00.evil.example", "https://good.example\u0085.evil.example", "https:/evil.example",
                                  "https:///evil.example", "https://", "https://good.example:99999999/", "https://good.example:x/",
                                  "javascript:alert(1)", "file:///C:/x", "https://good..example\u3002evil/",
                                  # an address in numbers, but not as anyone writes it
                                  "http://0x7f.1/", "http://2130706433/", "http://017700000001/", "http://127.1/", "http://256.1.1.1/",
                                  "http://\u200b0x7f.1/", "http://\uff11\uff12\uff17.1/", "http://[::ffff:1.2.3.4]/", "http://[::1%25eth0]/"])
def test_only_a_plain_link_opens(text):
    assert qrscan.link_of(text) is None and qrscan.site_of(text) == ("", "")
    assert look(text)[3] is False  # Copy only


@pytest.mark.parametrize("text, site, opens", [
    ("https://good.example@evil.example/", "evil.example", "https://good.example@evil.example/"),
    ("https://WWW.Example.com:8443/A?b#c", "example.com", "https://www.example.com:8443/A?b#c"),
    ("https://good\u3002example/x", "good.example", "https://good.example/x"),  # a full-width dot
    ("https://go\u200bod.example", "good.example", "https://good.example"),  # an invisible character
    ("http://[::1]:80/", "[::1]", "http://[::1]:80/"),
    (CYRILLIC, CYRILLIC_SITE, f"https://{CYRILLIC_SITE}/login"),
    (TURKISH, "çiçek.example", "https://xn--iek-1lab.example/menu"),
    (f"https://{CYRILLIC_SITE}", CYRILLIC_SITE, f"https://{CYRILLIC_SITE}"),
    ("https://\u017fafe.example/", "safe.example", "https://safe.example/"),  # an old long s, as a browser reads it
    ("https://\u212aite.example/", "kite.example", "https://kite.example/"),  # the Kelvin sign
    ("http://192.168.1.1/x", "192.168.1.1", "http://192.168.1.1/x"),
])
def test_what_it_says_is_where_it_goes(text, site, opens):
    assert qrscan.site_of(text)[0] == site and qrscan.link_of(text) == opens


def test_foreign_letters():
    assert qrscan.site_of(CYRILLIC) == (CYRILLIC_SITE, "Foreign letters, looks like \u0430\u0440\u0440\u04cf\u0435.com")
    assert qrscan.site_of(TURKISH) == ("çiçek.example", "xn--iek-1lab.example")
    assert qrscan.site_of("https://\u0430pple.example")[0].startswith("xn--")  # one Cyrillic letter among Latin ones
    assert qrscan.site_of("https://1\u0662.example")[0].startswith("xn--")  # another alphabet's digit
    assert qrscan.site_of(f"https://{CYRILLIC_SITE}") == (CYRILLIC_SITE, "")  # already written that way: as it is
    assert qrscan.site_of("https://plain.example/ç") == ("plain.example", "")


# -- how it's shown -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ui", SCALES)
def test_the_site_shows_everywhere_with_its_end_and_nothing_runs_out(pg, ui, monkeypatch):
    drawn = []
    real = style.text

    def text(words, size, color, weight="regular"):
        drawn.append((words, size, color, weight))
        return real(words, size, color, weight)

    monkeypatch.setattr(style, "text", text)
    for w, h in screens(ui):
        screen = pygame.Rect(0, 0, w, h)
        for code in CODES:
            title, small, site, link = look(code)
            drawn.clear()
            qrcard._DRAWN.clear()
            card, hits = qrcard.card((title, small, site, link), w, h, ui)
            where = (w, h, ui, code[:40])
            for y in (0, h // 3, h - 40):  # wherever the code is: all of the card inside the picture
                at = pygame.Rect(*qrcard.place(pygame.Rect(w // 3, y, 40, 40), screen, card.get_size(), ui), *card.get_size())
                assert screen.contains(at), (where, at)
            assert set(hits) == ({"open", "copy", "close"} if link else {"copy", "close"}), where
            rects = list(hits.values())
            assert all(card.get_rect().contains(r) for r in rects), where
            assert not any(a.colliderect(b) for i, a in enumerate(rects) for b in rects[i + 1:]), where
            for k, words in (("open", ("Open", "Open link")), ("copy", ("Copy", "Copied"))):
                if k in hits:
                    assert hits[k].w - min(style.measure(t, round(13 * ui), "semibold") for t in words) >= round(16 * ui) - 1, where
            shown = "".join(t for t, _s, _c, weight in drawn if weight == "semibold" and t not in ("Open", "Open link", "Copy"))
            if site:  # whole, or what's left of it is its end
                assert shown == title or (shown.startswith("…") and title.endswith(shown[1:]) and len(shown) > 8), (where, shown)
            else:
                assert title.replace(" ", "").startswith(shown.rstrip("…").replace(" ", "")), (where, shown)


def test_the_usual_site_is_whole_at_every_size_on_the_owners_laptop(pg):
    for w, h in ((302, 656), (402, 874), (603, 1311), (265, 576), (207, 450)):
        title = look(CODES[1])[0]
        narrow = w < qrcard.NARROW * 1.5
        room = min(w - 24, 435) - round((12 + 8 + 28 + 7) * 1.5) - (0 if narrow else 36)
        lines = qrcard.fit(title, 20, room - 8, 4 if narrow else 3 if w < 360 else 2, True, "semibold")
        assert "".join(lines) == title, (w, h, lines)


@pytest.mark.parametrize("w, h", [(402, 874), (207, 450)])
def test_the_foreign_letters_line_is_whole_at_every_size(pg, monkeypatch, w, h):
    drawn = []
    real = style.text
    monkeypatch.setattr(style, "text", lambda t, *a, **k: drawn.append(t) or real(t, *a, **k))
    qrcard.card(look(CYRILLIC), w, h, 1.5)
    words = " ".join(drawn)
    assert "".join(drawn).startswith(CYRILLIC_SITE)
    assert "Foreign letters, looks like \u0430\u0440\u0440\u04cf\u0435.com" in words.replace("  ", " ")


def test_letters_the_font_doesnt_have(pg):
    """No row of empty boxes behind "looks like"."""
    assert qrcard._drawable("\u0430\u0440\u0440\u04cf\u0435.com") and not qrcard._drawable("\u4f8b\u3048.example")


def test_lines_never_break_inside_xn(pg):
    for width in range(60, 200, 7):
        lines = qrcard._break("shop.xn--80ak6aa92e-shop.example", 16, width, "semibold")
        assert "".join(lines) == "shop.xn--80ak6aa92e-shop.example"
        if width > 60:
            assert not any(ln.endswith("xn-") for ln in lines)


# -- in the real window -------------------------------------------------------------------------------------------------
@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("touch", [False, True], ids=["mouse", "finger"])
def test_buttons_act_when_let_go_on_the_same_one_with_the_same_code(monkeypatch, tmp_path, fake_clipboard, touch):
    opened, at = [], {"pos": (0, 0)}
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    monkeypatch.setattr(pygame.mouse, "get_pos", lambda: at["pos"])
    drawn = {}
    real, real_place = qrcard.card, qrcard.place

    def card(*a, **k):
        out = real(*a, **k)
        drawn.update(hits=out[1], copied=a[6] if len(a) > 6 else k.get("copied", False), pressed=a[5] if len(a) > 5 else None)
        return out

    def place(*a):
        drawn["at"] = real_place(*a)
        return drawn["at"]

    monkeypatch.setattr(qrcard, "card", card)
    monkeypatch.setattr(qrcard, "place", place)

    def send(kind, pos):
        if touch:
            size = pygame.display.get_surface().get_size()
            pygame.event.post(pygame.event.Event({"down": pygame.FINGERDOWN, "up": pygame.FINGERUP}[kind], touch_id=1, finger_id=3,
                                                 x=pos[0] / size[0], y=pos[1] / size[1], dx=0.0, dy=0.0))
        else:
            at["pos"] = pos
            pygame.event.post(pygame.event.Event({"down": pygame.MOUSEBUTTONDOWN, "up": pygame.MOUSEBUTTONUP}[kind], pos=pos,
                                                 button=1, touch=False))
        time.sleep(0.15)

    def script(m):
        sc = next(o for o in gc.get_objects() if isinstance(o, qrscan.QrScanner))
        monkeypatch.setattr(sc, "offer", lambda *a, **k: None)

        def code(text):
            sc.found = qrscan.Found(text, ((100, 300), (300, 300), (300, 500), (100, 500)), (W * 2, H * 2))
            sc.version += 1
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
            time.sleep(0.3)

        def button(name):
            return drawn["hits"][name].move(drawn["at"]).center

        code("https://a.example/one")
        n = len(m.posted)
        send("down", button("open"))
        assert opened == []  # not before it's let go
        send("up", button("copy"))  # slid to another button: nothing
        assert opened == [] and fake_clipboard.text is None
        send("down", button("open"))
        code("https://b.example/two")  # another code came under the pointer: the press stays with the one it was on
        send("up", button("open"))
        assert opened == ["https://a.example/one"]
        opened.clear()
        time.sleep(0.6)
        send("down", button("open"))
        send("up", button("open"))
        assert opened == ["https://b.example/two"]
        send("down", button("copy"))
        send("up", button("copy"))
        assert fake_clipboard.text == "https://b.example/two" and drawn["copied"]
        wait_until(lambda: not drawn["copied"], what="Copy again")
        send("down", button("close"))
        send("up", button("close"))
        drawn.clear()
        pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
        time.sleep(0.3)
        assert not drawn  # put away
        assert not [e for _t, e in m.posted[n:] if e[0] in ("touch", "clip_to_phone")]  # nothing reached the iPhone

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True})


AT = ((100, 300), (300, 300), (300, 500), (100, 500))  # the code's corners in the iPhone's picture


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
@pytest.mark.parametrize("touch", [False, True], ids=["mouse", "finger"])
@pytest.mark.parametrize("name", ["copy", "open"])
@pytest.mark.parametrize("meanwhile", ["read again", "a little lower", "much lower", "lost", "lost and back", "new picture", "another code"])
def test_a_press_counts_whatever_is_read_until_its_let_go(monkeypatch, tmp_path, fake_clipboard, touch, name, meanwhile):
    """The card is read and placed anew all the time. Held down it stays as it was pressed, so the click isn't lost (2 of 9
    were in a run on 2026-12-23) and never goes to another code than the one pressed on (owner)."""
    opened, at, drawn, got = [], {"pos": (0, 0)}, {}, {}
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    monkeypatch.setattr(pygame.mouse, "get_pos", lambda: at["pos"])
    real, real_place = qrcard.card, qrcard.place

    def card(look, *a, **k):
        out = real(look, *a, **k)
        drawn.update(hits=out[1], look=look)
        return out

    def place(*a):
        drawn["at"] = real_place(*a)
        return drawn["at"]

    monkeypatch.setattr(qrcard, "card", card)
    monkeypatch.setattr(qrcard, "place", place)

    def send(down, pos):
        if touch:
            size = pygame.display.get_surface().get_size()
            pygame.event.post(pygame.event.Event(pygame.FINGERDOWN if down else pygame.FINGERUP, touch_id=1, finger_id=3,
                                                 x=pos[0] / size[0], y=pos[1] / size[1], dx=0.0, dy=0.0))
        else:
            at["pos"] = pos
            pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN if down else pygame.MOUSEBUTTONUP, pos=pos, button=1,
                                                 touch=False))
        time.sleep(0.12)

    def script(m):
        sc = next(o for o in gc.get_objects() if isinstance(o, qrscan.QrScanner))
        monkeypatch.setattr(sc, "offer", lambda *a, **k: None)

        def read(text, lower=0):
            sc.found = None if text is None else qrscan.Found(text, tuple((x, y + lower) for x, y in AT), (W * 2, H * 2))
            sc.version += 1
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
            time.sleep(0.15)

        one, two = "https://a.example/one", "https://b.example/two"
        read(one)
        time.sleep(0.6)
        n = len(m.posted)
        pos = drawn["hits"][name].move(drawn["at"]).center
        send(True, pos)
        if meanwhile == "read again":
            read(one)
        elif meanwhile == "a little lower":
            read(one, 60)
        elif meanwhile == "much lower":
            read(one, 400)
        elif meanwhile.startswith("lost"):
            read(None)
            if meanwhile == "lost and back":
                read(one, 20)
        elif meanwhile == "new picture":
            for _ in range(3):
                pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
                time.sleep(0.05)
        else:
            read(two)
        send(False, pos)
        time.sleep(0.2)
        got["done"] = opened if name == "open" else [fake_clipboard.text]
        got["phone"] = [e for _t, e in m.posted[n:] if e[0] in ("touch", "clip_to_phone")]
        if meanwhile == "another code":  # let go: the card is the new code's now
            time.sleep(0.2)
            got["then"] = drawn["look"] == qrcard.look_of(sc.found)

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True})
    assert got["done"] == ["https://a.example/one"] and got["phone"] == [] and got.get("then", True)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_a_code_that_just_took_anothers_place_isnt_opened_by_the_click_meant_for_that(monkeypatch, tmp_path, fake_clipboard):
    opened, drawn = [], {}
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    real, real_place = qrcard.card, qrcard.place
    monkeypatch.setattr(qrcard, "card", lambda *a, **k: drawn.update(hits=(out := real(*a, **k))[1]) or out)
    monkeypatch.setattr(qrcard, "place", lambda *a: drawn.update(at=(p := real_place(*a))) or p)

    def script(m):
        sc = next(o for o in gc.get_objects() if isinstance(o, qrscan.QrScanner))
        monkeypatch.setattr(sc, "offer", lambda *a, **k: None)

        def read(text, wait):
            sc.found = qrscan.Found(text, AT, (W * 2, H * 2))
            sc.version += 1
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
            time.sleep(wait)

        def click():
            pos = drawn["hits"]["open"].move(drawn["at"]).center
            for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
                pygame.event.post(pygame.event.Event(t, pos=pos, button=1, touch=False))
                time.sleep(0.05)

        read("https://a.example/one", 0.8)
        n = len(m.posted)
        read("https://b.example/two", 0.1)
        click()  # aimed at the first
        time.sleep(0.2)
        assert opened == [] and not [e for _t, e in m.posted[n:] if e[0] == "touch"]
        time.sleep(0.5)
        click()
        time.sleep(0.2)
        assert opened == ["https://b.example/two"]

    run_window(monkeypatch, tmp_path, script, cfg={"tips_shown": True, "keys_note_shown": True})


def test_a_fingers_nearest_button():
    hits = {"a": pygame.Rect(0, 0, 100, 32), "b": pygame.Rect(110, 0, 100, 32)}
    assert windowcard.hit(hits, (103, 16)) is None
    assert windowcard.hit(hits, (50, 36), 44) == "a" and windowcard.hit(hits, (150, -5), 44) == "b"
    assert windowcard.hit(hits, (50, 60), 44) is None
