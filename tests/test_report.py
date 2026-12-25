"""Report an issue (report.py): the log zip is safe to post in a public issue."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from phonyscreen import panel, report

HOME = r"C:\Users\jdoe"
UDID = "00008150-001A2C3E0E12345F"


def scrubber() -> report.Scrubber:
    return report.Scrubber([("jdoe", "<user>"), ("DESKTOP-AB12CD", "<pc>"), ("admin", "<user>")], HOME, [UDID])


def test_scrubber_removes_who_and_where() -> None:
    text = (f"==== PhonyScreen 0.7.3 (pid 1, parent 2, not admin, user jdoe, frozen)\n"
            f"log: {HOME}\\AppData\\Roaming\\PhonyScreen\\phonyscreen.log and C:/Users/jdoe/x\n"
            f"udid {UDID} another 00008110-000C11223344556E legacy 0123456789abcdef0123456789abcdef01234567\n"
            "wifi 192.168.1.42 10.0.0.7 172.20.1.1 169.254.3.4 public 8.8.8.8 local 127.0.0.1\n"
            "Opening a Wi-Fi tunnel to 192.168.50.115...\n"
            "tunnel fd7a:1b2c:3d4e::1 link fe80::1c2d:3e4f:5a6b:7c8d%12 full 2001:db8:1:2:3:4:5:6\n"
            "bt 11:22:33:aa:bb:cc mail jane.doe@example.com pc DESKTOP-AB12CD JDOE\n")
    out = scrubber()(text)
    for secret in ("jdoe", "JDOE", "Users", UDID, "00008110", "0123456789abcdef", "192.168.1", "10.0.0.7",
                   "172.20.1", "169.254.3", "50.115", "8.8.8.8", "fd7a", "1c2d", "2001:db8", "11:22:33", "jane", "example.com",
                   "AB12CD"):
        assert secret not in out, secret
    assert "%USERPROFILE%\\AppData\\Roaming" in out
    assert "192.168.x.x" in out and "10.x.x.x" in out and "127.0.0.1" in out
    assert "<udid>" in out and "<mac>" in out and "<email>" in out and "<pc>" in out and "<user>" in out


def test_scrubber_keeps_ordinary_text() -> None:
    """Times, versions, words that are also common user names, and C++ names stay as they are."""
    text = ("2026-12-15 12:28:57,354 [123] INFO phonyscreen: not admin, pymobiledevice3 11.61.1, "
            "std::vector, ::1, 1206 x 2622 at 30 fps, Windows 10.0.26100.1234\n")
    assert scrubber()(text) == text
    short = report.Scrubber([("me", "<user>")])
    assert short("the frame came") == "the frame came"  # too short to replace safely


def test_tail_keeps_whole_lines_from_both_files(tmp_path) -> None:
    old, new = tmp_path / "phonyscreen.log.1", tmp_path / "phonyscreen.log"
    old.write_bytes("".join(f"old {i}\n" for i in range(100)).encode())
    new.write_bytes(b"new 1\nnew 2\n")
    text = report.tail_text([old, new], 40)
    assert text.endswith("new 1\nnew 2\n")
    assert all(line.startswith(("old ", "new ")) for line in text.splitlines())  # cut at a line start
    assert report.tail_text([tmp_path / "missing.log"], 10) == ""


def test_make_report_zip(tmp_path) -> None:
    logs = tmp_path / "PhonyScreen"
    logs.mkdir()
    log = logs / "phonyscreen.log"
    log.write_text(f"user jdoe at {HOME}\\x udid {UDID} wifi 192.168.1.42\n", encoding="utf-8")
    (logs / "crash.log").write_text(f'File "{HOME}\\app\\x.py", line 1\n', encoding="utf-8")
    out = tmp_path / "Downloads"
    path = report.make_report(log, [("Connection", "Wi-Fi"), ("iPhone", "iPhone 17")], {"theme": "system"},
                              folder=out, scrub=scrubber())
    assert path.parent == out and path.name.startswith("PhonyScreen report ") and path.suffix == ".zip"
    with zipfile.ZipFile(path) as z:
        assert sorted(z.namelist()) == ["about.txt", "crash.log", "phonyscreen.log"]
        everything = "".join(z.read(n).decode("utf-8") for n in z.namelist())
        about = z.read("about.txt").decode("utf-8")
    for secret in ("jdoe", UDID, "192.168.1.42"):
        assert secret not in everything
    assert "Wi-Fi" in about and "iPhone 17" in about and '"theme": "system"' in about and "Version:" in about
    second = report.make_report(log, folder=out, scrub=scrubber())  # same minute: a new name
    assert second != path and second.exists()


def test_issue_url_fills_the_form() -> None:
    url = report.issue_url({"version": "0.7.3", "windows": "Windows 11 24H2 (build 26100.1)",
                            "build": "installed, x64 build on an x64 PC"},
                           [("Status", "Connected"), ("iPhone", "iPhone 17"), ("iOS", "27.2")])
    parsed = urlparse(url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == report.ISSUE_URL
    q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    assert q == {"template": "bug_report.yml", "version": "0.7.3",
                 "windows": "Windows 11 24H2 (build 26100.1), installed, x64 build on an x64 PC",
                 "iphone": "iPhone 17, iOS 27.2"}
    assert "iphone" not in parse_qs(urlparse(report.issue_url({"version": "1"})).query)


def test_form_fields_match_the_url() -> None:
    """The ids the URL fills are the bug report form's own."""
    form = (Path(__file__).parent.parent / ".github" / "ISSUE_TEMPLATE" / report.TEMPLATE).read_text(encoding="utf-8")
    for field in ("version", "windows", "iphone"):
        assert f"id: {field}\n" in form


def test_help_is_its_own_page_before_about() -> None:
    """Owner 2026-12-15: apart from Support, on a page of its own. Order and words from the UX review the same day:
    the way someone in trouble goes (the fix, whether it's known, then telling us), "Report an issue"."""
    assert panel.PAGES[-2:] == ("Help", "About")
    rows = panel.page_rows("Help", {})
    assert [(r.kind, r.key, r.label) for r in rows] == [("button", "gestures", "Gestures and keys"),
                                                        ("button", "setup_guide", "Setup guide"),
                                                        ("button", "known_issues", "Known issues"),
                                                        ("button", "report", "Report an issue")]
    hints = {r.key: r.hint for r in rows}
    assert "Nothing is sent for you" in hints["report"] and "problem" not in " ".join(hints.values()).lower()
    assert {"setup_guide", "known_issues"} <= panel.OPENS_BROWSER and "report" not in panel.OPENS_BROWSER
    assert not any(r.key in ("report", "known_issues", "setup_guide") for r in panel.page_rows("About", {}))


def test_help_pages_are_the_projects_own() -> None:
    assert report.KNOWN_ISSUES_URL.startswith("https://github.com/froglead-master/PhonyScreen/issues?")
    assert "label%3A%22known+issue%22" in report.KNOWN_ISSUES_URL
    assert report.SETUP_GUIDE_URL == "https://github.com/froglead-master/PhonyScreen/blob/main/docs/SETUP.md"
    assert (Path(__file__).parent.parent / "docs" / "SETUP.md").exists()


def test_report_card_words() -> None:
    """What the card must say before anything is attached (UX review): GitHub is public, what the log leaves out."""
    from phonyscreen import overlays

    text = " ".join(overlays.REPORT_CARD_LINES)
    assert "public" in text
    for left_out in ("name", "iPhone ID", "type", "clipboard", "notifications", "photos"):
        assert left_out in text


def test_email_link_fills_what_we_know() -> None:
    from urllib.parse import unquote

    url = report.email_url({"version": "0.7.3", "windows": "Windows 11 24H2", "build": "installed"},
                           [("iPhone", "iPhone 17"), ("iOS", "27.2")], Path("PhonyScreen report 2026-12-15 14.00.zip"))
    assert url.startswith("mailto:support@froglead.com?subject=") and "+" not in url
    body = unquote(url)
    assert "PhonyScreen 0.7.3" in body and "iPhone 17, iOS 27.2" in body
    assert "PhonyScreen report 2026-12-15 14.00.zip" in body


def test_keyboard_layouts_are_named() -> None:
    names = {"0000041F": "Turkish Q", "00000409": "US", "@0011": "Turkish F"}
    assert report.layout_name(0x041F041F, names).endswith(": Turkish Q")
    assert report.layout_name(0x04090409, names).endswith(": US")
    assert report.layout_name(0xF011041F, names).endswith(": Turkish F")  # a layout given by its Layout Id
    assert report.layout_name(0x12340409, {}).endswith(": 12340409")  # no name: the handle, never nothing
    text = report.about_text({"version": "1"})
    if sys.platform == "win32":
        assert "Keyboard layouts: " in text  # ("(in use)" only with a window in front: none on CI's runners)


def test_the_help_buttons_from_the_window(monkeypatch, tmp_path) -> None:
    """Report an issue saves the zip off the window thread and shows the card; its buttons open the form, the file
    and the e-mail. Known issues and Setup guide open their pages."""
    import threading
    import time

    import pygame

    from phonyscreen import chrome, minimize, viewer, winwindow
    from tests.test_lab_smoke import H, W
    from tests.test_overlays import run_window

    monkeypatch.setattr(minimize.Minimizer, "begin_morph", lambda self, *a, **k: False)
    monkeypatch.setattr(winwindow, "is_shown", lambda hwnd: True)
    calls, shown, opened = [], [], []
    zip_path = tmp_path / "PhonyScreen report.zip"

    def save_report(rows, settings):
        calls.append((threading.current_thread().name, rows, settings))
        return zip_path

    monkeypatch.setattr(viewer.problem_report, "save_report", save_report)
    monkeypatch.setattr(viewer.problem_report, "open_page", opened.append)
    monkeypatch.setattr(viewer.problem_report, "show_file", shown.append)
    seen: dict = {}
    real = viewer.report_card

    def card(width, ui, hover=None):
        surf, hits = real(width, ui, hover)
        seen["size"], seen["hits"] = surf.get_size(), hits
        return surf, hits

    monkeypatch.setattr(viewer, "report_card", card)
    real_place = viewer.report_card_place

    def place(*a):
        seen["at"] = real_place(*a)
        return seen["at"]

    monkeypatch.setattr(viewer, "report_card_place", place)
    actions = [[("button", "known_issues")], [("button", "setup_guide")], [("button", "report")]]
    monkeypatch.setattr(panel.SettingsPanel, "press", lambda self, pos: actions.pop(0) if actions else [])

    def click(pos):
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=1, touch=False))
        time.sleep(0.05)
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONUP, pos=pos, button=1, touch=False))
        time.sleep(0.4)

    def script(mirror):
        bz = viewer.bezel_width(W, H)
        lay = chrome.compute((W, H), bz, 1.0)
        click(chrome.bar_rects(lay, chrome.BarState())["settings"].center)  # open Settings
        w, _h = pygame.display.get_surface().get_size()
        for _ in range(3):  # in the panel: Known issues, Setup guide, Report an issue
            click((w - 30, 200))
        deadline = time.time() + 5
        while time.time() < deadline and "hits" not in seen:
            time.sleep(0.05)
        x, y = seen["at"]
        for key in ("form", "file", "email", "close"):
            click(seen["hits"][key].move(x, y).center)
        seen["after_close"] = dict(seen["hits"])

    run_window(monkeypatch, tmp_path, script)
    assert len(calls) == 1
    thread, rows, settings = calls[0]
    assert thread == "report" and ("Status", rows[0][1]) == rows[0] and "theme" in settings
    assert opened[:2] == [report.KNOWN_ISSUES_URL, report.SETUP_GUIDE_URL]
    assert opened[2].startswith(report.ISSUE_URL + "?template=bug_report.yml")
    assert opened[3].startswith("mailto:" + report.SUPPORT_EMAIL) and len(opened) == 4
    assert shown == [zip_path]


def test_report_card_fits_narrow_phones() -> None:
    """The smallest phone at 150 %: the title and the e-mail line wrap, the buttons stack; nothing leaves the card."""
    import pygame

    from phonyscreen import overlays, style

    style.init_pygame()
    style.reset()
    for width, ui in ((560, 1.5), (230, 1.0), (180, 0.8)):
        surf, hits = overlays.report_card(width, ui)
        box = surf.get_rect()
        assert all(box.contains(r) for r in hits.values()), (width, ui)
        assert not hits["form"].colliderect(hits["file"])
        assert hits["email"].top >= max(hits["form"].bottom, hits["file"].bottom)
    wide = overlays.report_card(560, 1.5)[1]
    assert wide["form"].top == wide["file"].top  # side by side when there's room
    narrow = overlays.report_card(180, 0.8)[1]
    assert narrow["form"].bottom <= narrow["file"].top  # stacked, the blue one first
    pygame.quit()


def test_report_card_keeps_off_the_couldnt_connect_buttons() -> None:
    """UX review of #228: on the "Couldn't connect" screen the card must not cover Try again / Open setup / Get help
    (it would take their clicks). It goes to the top of the phone instead."""
    import pygame

    from phonyscreen import viewer

    screen = pygame.Rect(20, 60, 400, 870)
    size = (376, 280)
    bottom = viewer.report_card_place(screen, size, [], 1.0)
    assert bottom[1] + size[1] < screen.bottom and bottom[1] > screen.centery  # the drop card's place
    buttons = [pygame.Rect(150, bottom[1] + 40, 100, 40)]
    top = viewer.report_card_place(screen, size, buttons, 1.0)
    assert top[1] < screen.centery and not pygame.Rect(*top, *size).colliderect(buttons[0])


def test_every_get_help_section_points_to_report_an_issue() -> None:
    """UX review of #228: the "Couldn't connect" screen's Get help opens a section of docs/SETUP.md; someone still
    stuck there should find the way to report without knowing about Settings › Help."""
    import re

    from phonyscreen import connectproblem

    guide = (Path(__file__).parent.parent / "docs" / "SETUP.md").read_text(encoding="utf-8")
    sections = {re.sub(r"[^a-z0-9 -]", "", m.group(1).lower()).replace(" ", "-"): m.start()
                for m in re.finditer(r"^## (.+)$", guide, re.M)}
    starts = sorted(sections.values()) + [len(guide)]
    anchors = {p.guide for p in vars(connectproblem).values() if isinstance(p, connectproblem.Problem)}
    anchors |= set(re.findall(r'"([a-z]+(?:-[a-z]+)+)"', (Path(connectproblem.__file__)).read_text(encoding="utf-8")))
    for anchor in anchors:
        start = sections[anchor]
        body = guide[start:next(s for s in starts if s > start)]
        assert "Report an issue" in body, anchor


def test_report_card_on_the_couldnt_connect_screen(monkeypatch, tmp_path) -> None:
    """The real window on "Couldn't connect" with the card up: the card stays off the buttons and the explanation,
    with a gap above the warning mark, and nothing of the app's name shows under it (UX review of #228)."""
    import threading
    import time

    import pygame

    from phonyscreen import config, minimize, overlays, viewer
    from tests.windowloop import deadline, post_quit, wait_until

    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")
    monkeypatch.setattr(minimize.Minimizer, "begin_morph", lambda self, *a, **k: False)
    boxes: dict = {}

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        boxes["box"] = box
        box["error"] = RuntimeError("No iPhone found on USB. Plug it in, unlock it and tap Trust.")
        box["status"] = "Couldn't connect"
        box["retry_at"] = time.perf_counter() + 600
        ready.set()
        while not box.get("quit"):
            time.sleep(0.02)

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    seen: dict = {}
    real_place = viewer.report_card_place

    def place(screen_rect, size, avoid, ui, keep=()):
        seen.update(screen=pygame.Rect(screen_rect), size=size, avoid=[pygame.Rect(r) for r in avoid],
                    keep=[pygame.Rect(r) for r in keep], ui=ui)
        seen["at"] = real_place(screen_rect, size, avoid, ui, keep)
        return seen["at"]

    monkeypatch.setattr(viewer, "report_card_place", place)
    errors = []

    def body():
        try:
            wait_until(lambda: "box" in boxes, what="the backend")
            time.sleep(0.5)
            boxes["box"]["report_saved"] = (tmp_path / "r.zip", [("Status", "Couldn't connect")], {"version": "1"})
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))
            wait_until(lambda: "at" in seen, what="the report card")
            time.sleep(0.3)
            seen["pixels"] = pygame.display.get_surface().copy()
        except Exception as e:  # pragma: no cover
            errors.append(e)
        finally:
            post_quit()

    threading.Thread(target=body, daemon=True).start()
    with deadline():
        assert viewer.main([]) == 0
    assert not errors
    card, scr = pygame.Rect(*seen["at"], *seen["size"]), seen["screen"]
    assert not any(card.colliderect(r) for r in seen["avoid"] + seen["keep"])
    if not seen["avoid"]:  # no room for both on this phone: the failure card gives way until this one is put away (0.9.0)
        bg = overlays.connecting_background(scr.w, scr.h)
        for y in range(scr.y + scr.h // 10, card.top - 2, 3):  # nothing of it is left above
            for x in range(scr.x + 20, scr.right - 20, 7):
                got, want = seen["pixels"].get_at((x, y))[:3], bg.get_at((x - scr.x, y - scr.y))[:3]
                assert max(abs(a - b) for a, b in zip(got, want)) < 12, (x, y, got, want)


def test_the_failure_card_moves_up_for_the_report_card() -> None:
    """Both show where both fit, clear of each other; else the report card alone, never one half under the other."""
    import pygame

    from phonyscreen import connectproblem, style, viewer

    pygame.init()
    pygame.display.set_mode((100, 100))
    style.reset()
    both = 0
    for ui in (1.0, 1.25, 1.5, 2.0):
        for h in range(round(360 * ui), round(980 * ui), round(40 * ui)):
            w = round(h * 1206 / 2622)
            screen = pygame.Rect(0, 0, w, h)
            card, places = viewer.report_card(viewer.report_card_width(w, ui), ui, None)
            size = card.get_size()
            assert all(card.get_rect().contains(r) for k, r in places.items() if k != "email"), (w, h, ui)
            below = size[1] + max(round(40 * ui), int(h * 0.06)) + round(10 * ui)  # (as report_room)
            for problem in (connectproblem.NO_WIFI, connectproblem.NOT_TRUSTED):
                kept: list = []
                hits = viewer.draw_reconnect_failed(pygame.Surface((w, h)), 0, w, h, "", problem, ui=ui, keep=kept, below=below)
                at = pygame.Rect(*viewer.report_card_place(screen, size, hits.values(), ui, kept), *size)
                assert screen.inflate(0, -2 * round(6 * ui)).contains(at), (w, h, ui, at)  # at full scaling, all of it
                assert not any(at.colliderect(r) for r in [*hits.values(), *kept]) and bool(hits) == bool(kept)
                assert all(screen.contains(r) for r in hits.values())
                both += bool(hits)
    assert both > 40
    pygame.quit()
    style.reset()


# --- the iPhone's name (0.9.1): setup logged it up to 0.9.0, and reports are for public issues. All names here are made up.

NAMES = ["Jane's iPhone", "Jane\u2019s iPhone", "Work (Jane)", "Jane :) (2)", "Jane \u00b7 iOS 5", "Jane \u00b7 iOS 26.1) done (x",
         "\U0001f4f1 \u00d6mer \u00c7\u0131nar", "Zoe\u0308 Example", "\u05de\u05e8\u05d9\u05dd", "J", "phone", "iPhone", "jdoe", "jdoe's iPhone",
         r"\d+ .* [Jane] $1 \1", r"C:\Users\jdoe\Jane", "Jane 192.168.1.5 jane@example.com", " Jane  Example ", "Jane\nExample",
         "2026 Jane", "%s Jane {0}", "<iphone-name> Jane", UDID]


def old_log(name: str, bluetooth: str = "") -> str:
    """What setup wrote up to 0.9.0, between ordinary lines."""
    at = "2026-12-20 10:00:0{},123 [77] INFO phonyscreen.{}\n"
    return (at.format(1, "setupwin: setup: apple done (Installed)") + at.format(2, f"setupwin: setup: phone done ({name} \u00b7 iOS 27.3)")
            + at.format(3, "setupwin: setup: trust done (Trusted)") + at.format(4, f"setupwin: setup: notify done ({bluetooth or name})")
            + at.format(5, "launcher: Tunnel up."))


CLEAN = old_log("<iphone-name>")


@pytest.mark.parametrize("name", NAMES)
def test_the_iphones_name_leaves_older_setup_lines(name) -> None:
    """Whatever is in it, and also when nobody told the scrubber the name; the lines around it stay as they are."""
    assert scrubber()(old_log(name)) == CLEAN
    assert scrubber()(old_log(name).replace("\n", "\r\n")) == CLEAN.replace("\n", "\r\n")


@pytest.mark.parametrize("name", NAMES)
def test_the_iphones_name_leaves_the_whole_report(tmp_path, monkeypatch, name) -> None:
    """Also far from setup's line, in the older file, in crash.log and in about.txt; no iPhone saved (setup never finished)."""
    log = tmp_path / "phonyscreen.log"
    log.with_name("phonyscreen.log.1").write_text(old_log(name, "Bluetooth Jane (3)"), encoding="utf-8", newline="")
    line = "2026-12-21 09:00:00,000 [78] WARNING phonyscreen.viewer: connection problem ({}): x\n"
    log.write_text(line.format(name) + line.format("Bluetooth Jane (3)"), encoding="utf-8", newline="")
    log.with_name("crash.log").write_text(f"error: {name}!\n", encoding="utf-8", newline="")
    monkeypatch.setattr(report, "LOG_BYTES", log.stat().st_size + 1)  # setup's lines are no longer in what's sent
    monkeypatch.setenv("USERNAME", "somebody")
    path = report.make_report(log, [("Status", f"Connected to {name}")], cfg={}, folder=tmp_path / "out")
    with zipfile.ZipFile(path) as z:
        texts = {n: z.read(n).decode("utf-8") for n in z.namelist()}
    assert "setup:" not in texts["phonyscreen.log"] and "Bluetooth Jane" not in texts["phonyscreen.log"]
    if name in ("J", "phone", "iPhone"):  # too short, or a word of the log's own: replacing them would garble it
        return
    for n, text in texts.items():
        assert name.strip() not in text and "Jane" not in text, n
        assert "<iphone-name>" in text or "<udid>" in text or "%USERPROFILE%" in text, n


def test_the_name_in_another_spelling() -> None:
    """iOS writes a curly apostrophe; accents come as one character or two."""
    s = scrubber()
    s.know_phones(["Jane\u2019s iPhone", "Zo\u00eb Example"])
    assert s("Jane's iPhone, JANE\u2019S IPHONE, Zoe\u0308 Example") == "<iphone-name>, <iphone-name>, <iphone-name>"
    assert s("Janet's iPhone 17, phonyscreen") == "Janet's iPhone 17, phonyscreen"


def test_a_setup_line_cut_short_is_cleaned() -> None:
    """PhonyScreen ended while it wrote, or the name ends the log."""
    for end in ("", ")", " \u00b7 iOS 27.3)", " \u00b7 iOS 27.3)\n"):
        out = scrubber()("2026-12-20 10:00:02,123 [77] INFO phonyscreen.setupwin: setup: phone done (Jane (2) Example" + end)
        assert "Jane" not in out and "Example" not in out and "<iphone-name>" in out
    new = "2026-12-28 10:00:02,123 [77] INFO phonyscreen.setupwin: setup: phone done\n"
    assert scrubber()(new) == new and report.phone_names(new) == set()


def test_the_name_is_found_in_both_lines() -> None:
    assert report.phone_names(old_log("Jane (2)", "Jane \u00b7 BT")) == {"Jane (2)", "Jane \u00b7 BT"}
