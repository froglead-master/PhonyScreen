"""Report an issue (report.py): the log zip is safe to post in a public issue."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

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
        scr = chrome.compute((W, H), bz, 1.0, panel_open=True).screen
        cw, ch = seen["size"]
        x, y = scr.x + 12, scr.bottom - ch - max(40, int(scr.h * 0.06))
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
