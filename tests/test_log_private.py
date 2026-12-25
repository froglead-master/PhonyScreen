"""What the log and a report never say (0.9.1): which app was opened, in which folder something was saved, how many photos are hidden,
Windows' short form of a name. Every name here is made up."""

import asyncio
import inspect
import logging
import re
import threading
import zipfile
from pathlib import Path

import pytest

from phonyscreen import appsearch, capture, logsetup, logwords, oldcopies, photosdb, report, viewer

BANK = "com.examplebank.Direct-1"
SECRETS = ("jane", "doe", "o'neil", "example company", "myproj", "fileserver", "cv ", "private")
PATHS = [
    (r"screenshot saved: C:\Users\janedoe\Pictures\PhonyScreen\PhonyScreen 2026-12-20 10.00.01.png (812 KB), copied",
     "screenshot saved: <standard folder> (812 KB), copied"),
    (r"screenshot saved: C:\Users\Jane Doe\OneDrive - Example Company\Pictures\PhonyScreen\PhonyScreen 2026-12-20 10.00.01.png (812 KB)",
     "screenshot saved: <chosen folder> (812 KB)"),
    (r"recording to D:\Jane Doe (work)\Videos\PhonyScreen\PhonyScreen 2026-12-20 10.00.01.mp4", "recording to <chosen folder>"),
    (r"recording saved: D:\Doe, Jane\PhonyScreen\x (2).mp4 (12.0 s, 1206x2622 at 30 fps: 360 frames, 200 new pictures, 0 skipped)",
     "recording saved: <chosen folder> (12.0 s, 1206x2622 at 30 fps: 360 frames, 200 new pictures, 0 skipped)"),
    (r"recording saved: D:\Doe\x.mp4 (3.0 s, 12 pictures)", "recording saved: <chosen folder> (3.0 s, 12 pictures)"),
    (r"photos: saved 3 of 3 to E:\Jane (3 failed)\iPhone (0 failed)", "photos: saved 3 of 3 to <chosen folder> (0 failed)"),
    (r"photos: saved 3 of 3 to C:\Users\janedoe\Pictures\iPhone (0 failed)", "photos: saved 3 of 3 to <standard folder> (0 failed)"),
    (r"x failed: [WinError 3] The system cannot find the path: 'D:\\Jane\\O'Neil Ltd\\iPhone\\IMG_0001.jpg.part'",
     "x failed: [WinError 3] The system cannot find the path: '<folder>'"),
    (r"argv=['--install-setup', 'C:\\Users\\JANEDO~1\\AppData\\Local\\Temp\\PhonyScreen-update-x1\\PhonyScreen-Setup.exe', '0.9.0']",
     r"argv=['--install-setup', '%USERPROFILE%\\AppData\\Local\\Temp\\PhonyScreen-update-x1\\PhonyScreen-Setup.exe', '0.9.0']"),
    (r"log: C:\Users\janedoe\AppData\Roaming\PhonyScreen\phonyscreen.log", r"log: %USERPROFILE%\AppData\Roaming\PhonyScreen\phonyscreen.log"),
    (r"earlier PhonyScreen (pid 12): closed  [D:\Jane Doe\src\.venv\Scripts\python.exe phonyscreen.py -v]", "earlier PhonyScreen (pid 12): closed  [<folder>]"),
    (r'  File "D:\Jane Doe\src\PhonyScreen\phonyscreen\mirror.py", line 12, in x', r'  File "<folder>\phonyscreen\mirror.py", line 12, in x'),
    (r'  File "C:\Users\janedoe\a\Lib\site-packages\pymobiledevice3\remote\x.py", line 3', r'  File "<folder>\site-packages\pymobiledevice3\remote\x.py", line 3'),
    (r"old copies: the shortcuts started D:\Doe, Jane\PhonyScreen.exe, C:\Users\janedoe\Desktop\x\PhonyScreen.exe; pointing them here",
     "old copies: the shortcuts started <chosen folder>; pointing them here"),
    (r'  File "C:\Users\janedoe\Python313\Lib\asyncio\base_events.py", line 3', r'  File "<folder>\Python313\Lib\asyncio\base_events.py", line 3'),
    (r"old copies: removed D:\Tools\Doe, Jane", "old copies: removed <chosen folder>"),
    (r"old copies: 3 file(s) in C:\Users\janedoe\Downloads\Jane, x couldn't be removed", "old copies: 3 file(s) in <chosen folder> couldn't be removed"),
    (r"install: couldn't remove the zip copy in D:\Doe; Jane: some files are in use", "install: couldn't remove the zip copy in <chosen folder>: some files are in use"),
    (r"dropped file not sent (3 KB): PermissionError: [Errno 13] Permission denied: 'D:\\Private\\CV Jane Doe.pdf'",
     "dropped file not sent (3 KB): PermissionError: [Errno 13] Permission denied: '<folder>'"),
    (r"start with Windows: on (\\fileserver\home\janedoe\PhonyScreen\PhonyScreen.exe)", r"start with Windows: on (<folder>\PhonyScreen.exe)"),
    (r"C:\Windows\System32\foo.dll and D:\Jane\bar", r"C:\Windows\System32\foo.dll and <folder>"),
    (r"couldn't read D:\JANEDO~1\MYPROJ~2.ABC\x.png", "couldn't read <folder>"),
    (r"unknown line about D:\Tools\Doe, Jane; x (2)", "unknown line about <folder>)"), (r"unknown D:\Doe, Jane: gone", "unknown <folder>: gone"),
    (r"couldn't read JANEDO~1\x.txt", r"couldn't read <short-name>\x.txt"),
    (r"C:\Program Files\PhonyScreen\JANEDO~1.TXT, gone", r"C:\Program Files\PhonyScreen\<short-name>, gone"),
    (r"%USERPROFILE%\AppData\Local\PhonyScreen\JANEDO~1\x", r"%USERPROFILE%\AppData\Local\PhonyScreen\<short-name>\x"),
    (r"in C:/Users/jane doe/x.txt", "in <folder>"), (r"home C:\Users\janedoe", "home %USERPROFILE%"),
    (rf"icon C:\Users\janedoe\AppData\Roaming\PhonyScreen\app-icons\{BANK}.png", r"icon %USERPROFILE%\AppData\Roaming\PhonyScreen\app-icons\<app>.png"),
]


@pytest.mark.parametrize("old,new", PATHS)
def test_paths_say_no_names(old, new):
    out = logwords.paths(logwords.old_lines(old))
    assert out == new and not any(s in out.lower() for s in SECRETS) and BANK not in out
    assert logwords.paths(logwords.old_lines(out)) == out  # the log's formatter, then the report
    direct = logwords.paths(old)  # an unknown line: nothing personal either, without knowing the wording
    assert not re.search(r"jane|example company|private|myproj|fileserver", direct.lower()), direct


@pytest.mark.parametrize("line", [
    r'earlier PhonyScreen (pid 12): closed  ["C:\Program Files\PhonyScreen\PhonyScreen.exe" ]', r"pipe \\.\pipe\PhonyScreen.Tunnel", r'File "phonyscreen\mirror.py", line 3',
    "see https://example.com/a and 3/5", "std::vector ::1 a ~3 s ~10 % 12:28:57,354", "drag: reading IMG_0001.HEIC failed at 0: gone",
    "recording to the standard folder", "screenshot saved in a folder the user chose (3 KB)", "", "\\", "C:"])
def test_ordinary_lines_stay(line):
    assert logwords.paths(logwords.old_lines(line)).rstrip("\\") == line.rstrip("\\")


AT = "2026-12-20 10:00:0{},123 [77] INFO phonyscreen.x: "
OLD = (AT.format(1) + f"apps: opening {BANK}\n" + AT.format(2) + f"apps: couldn't open {BANK}: CoreDeviceError: Example Bank (\"{BANK}\") can't be\nopened: Example Bank, D:\\Doe\n"
       + AT.format(3) + "notifications: the app didn't open (CoreDeviceError: The app com.example.diary\nisn't there)\n" + AT.format(4) + "apps: opening com.apple.Health\n"
       + AT.format(5) + f"apps: no icon for {BANK}: TimeoutError\n" + AT.format(6) + "photos: 12 hidden, 5 recently deleted, 80 pages read, 3220 assets in 1.2 s\n"
       + AT.format(7) + "photos: 12 hidden, 5 recently deleted, 3220 assets in 1.2 s\n" + AT.format(8) + f"something else about {BANK} and com.apple.Health\n")
NEW = (AT.format(1) + "apps: opening <app>\n" + AT.format(2) + "apps: couldn't open <app>: CoreDeviceError\n" + AT.format(3) + "notifications: the app didn't open (CoreDeviceError)\n"
       + AT.format(4) + "apps: opening <app>\n" + AT.format(5) + "apps: no icon for <app>: TimeoutError\n" + AT.format(6) + "photos: 80 pages read in 1.2 s\n"
       + AT.format(7) + "photos: read in 1.2 s\n" + AT.format(8) + "something else about <app> and <app>\n")


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_a_report_cleans_older_apps_and_photo_counts(tmp_path, eol):
    log = tmp_path / "phonyscreen.log"
    log.write_text(OLD.replace("\n", eol), encoding="utf-8", newline="")
    with zipfile.ZipFile(report.make_report(log, cfg={}, folder=tmp_path / "out")) as z:
        assert z.read("phonyscreen.log").decode("utf-8") == NEW.replace("\n", eol)


def test_folder_in_words(monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path(r"D:\Profiles\janedoe")))
    for path, words in ((r"D:\Profiles\janedoe\Pictures\PhonyScreen", "the standard folder"), (r"D:\Profiles\janedoe\Pictures\iPhone", "the standard folder"),
                        (r"D:\Profiles\janedoe\Videos\PhonyScreen\PhonyScreen 2026-12-20 10.00.01.mp4", "the standard folder"),
                        (r"D:\Profiles\janedoe\OneDrive\Pictures\PhonyScreen", "a folder the user chose"), (r"E:\Pictures\PhonyScreen", "a folder the user chose"),
                        (r"C:\Program Files\PhonyScreen", "Program Files")):
        assert logwords.folder(path) == words, path


def test_the_log_file_itself_has_no_folders(tmp_path):
    """New lines, an error's own words and its traceback, as they're written."""
    path = tmp_path / "x.log"
    h = logsetup.SharedRotatingFileHandler(path, maxBytes=10**6, backupCount=1, encoding="utf-8")
    h.setFormatter(logsetup.FileFormatter(logsetup.FORMAT))
    log = logging.Logger("test")
    log.addHandler(h)
    try:
        open(r"Q:\Jane Doe\private.txt")
    except OSError as e:
        log.warning("couldn't read it: %s", e)
        log.exception("stopped")
    h.close()
    text = path.read_text(encoding="utf-8")
    assert "couldn't read it: [Errno 2]" in text and "Traceback" in text and "test_log_private" not in re.sub(r'(?m)^    .*|in test\w+', "", text)
    assert "Jane" not in re.sub(r"(?m)^    .*", "", text)  # (a source line in a traceback is ours, never data; the .exe has none)


# --- the lines written now -------------------------------------------------------------------------------------------------
def test_new_lines_for_screenshots_and_recordings(monkeypatch, tmp_path, caplog):
    folder = tmp_path / "Jane Doe" / "PhonyScreen"
    monkeypatch.setattr(capture, "pictures_dir", lambda: folder)
    monkeypatch.setattr(capture, "screenshot_png", lambda *a: b"png")
    with caplog.at_level(logging.DEBUG, logger="phonyscreen"):
        path, _ = capture.save_screenshot(None, (1, 1), 0)
        assert path.parent == folder
        rec = capture.Recorder(folder / "a.mp4", (4, 4))
        rec._thread = threading.Thread(target=lambda: None)
        rec.start()
        rec.frames = 3
        assert rec.stop() == folder / "a.mp4"
    said = [r.getMessage() for r in caplog.records]
    assert said[0] == "screenshot saved in a folder the user chose (0 KB)" and said[1] == "recording to a folder the user chose"
    assert said[2].startswith("recording saved in a folder the user chose (") and "Jane" not in " ".join(said)


@pytest.fixture
def phone_loop():
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    t.join(5)
    loop.close()


@pytest.mark.parametrize("fails", [False, True])
def test_opening_an_app_never_says_which(monkeypatch, caplog, phone_loop, fails):
    """From the search, a notification or a dropped file: all go through ``open_on_phone``."""
    from pymobiledevice3.exceptions import CoreDeviceError
    from pymobiledevice3.remote.core_device import app_service

    opened = []

    class Service:
        def __init__(self, rsd):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

        async def launch_application(self, bundle, kill_existing):
            opened.append(bundle)
            if fails:
                raise CoreDeviceError(f"Example Bank ({bundle}) can't be opened", code=10002)

    monkeypatch.setattr(app_service, "AppServiceService", Service)
    with caplog.at_level(logging.DEBUG):
        f = appsearch.AppList(lambda: (phone_loop, None)).launch(appsearch.App(BANK, "Example Bank"))
        e = f.exception(10)
    assert opened == [BANK] and (e is not None) == fails
    said = [r.getMessage() for r in caplog.records if r.name.startswith("phonyscreen")]
    assert len(said) == 1 and re.fullmatch(r"apps: one couldn't be opened after \d+\.\d\d s: CoreDeviceError 10002" if fails else r"apps: opened one in \d+\.\d\d s", said[0])
    assert not any(BANK in r.getMessage() or "Example Bank" in r.getMessage() for r in caplog.records)


def test_photos_are_never_counted_by_hidden_or_deleted():
    assert photosdb.summary(None) == "read" and list(inspect.signature(photosdb.summary).parameters) == ["db"]


def test_a_photos_name_is_only_logged_when_something_failed(monkeypatch, caplog):
    """SECURITY.md and the guide promise it: a conversion that went well doesn't name the photo, in new and in older lines."""
    from types import SimpleNamespace

    from phonyscreen import heif, photos

    monkeypatch.setattr(heif, "to_jpeg", lambda data: b"jpeg")
    chunks = [b"heic", b""]
    monkeypatch.setattr(photos, "PhoneFile", lambda *a: SimpleNamespace(read=lambda n: chunks.pop(0), close=lambda: None))
    made = photos.Converted(None, SimpleNamespace(name="IMG_0001.HEIC", path="/DCIM/100APPLE/IMG_0001.HEIC", size=4, ext="heic"))
    with caplog.at_level(logging.DEBUG, logger="phonyscreen"):
        assert made._make() == b"jpeg"
    said = [r.getMessage() for r in caplog.records]
    assert len(said) == 1 and re.fullmatch(r"photos: one -> JPEG in \d+\.\d\d s", said[0])
    for name in ("IMG_0001.HEIC", "Jane -> JPEG in 2.HEIC", "IMG_0001 (2).HEIF"):
        old = f"2026-12-20 10:00:01,123 [77] INFO phonyscreen.photos: photos: {name} -> JPEG in 0.42 s\n"
        assert logwords.old_lines(old) == logwords.old_lines(logwords.old_lines(old)) == old.replace(name, "one")
    failed = "photos: saving IMG_0001.HEIC failed: TimeoutError\nphotos: no thumbnail for IMG_0002.JPG: gone\n"
    assert logwords.old_lines(failed) == failed


def test_an_earlier_copy_is_removed_without_its_folder(tmp_path, caplog, monkeypatch):
    folder = tmp_path / "Jane Doe"
    folder.mkdir()
    monkeypatch.setattr(oldcopies, "looks_like_app", lambda f: True)
    with caplog.at_level(logging.DEBUG, logger="phonyscreen"):
        assert oldcopies.remove(folder, None) is None and not folder.exists()
    assert [r.getMessage() for r in caplog.records] == ["old copies: removed one (a folder the user chose)"]


def test_no_log_line_names_an_app():
    """A new line that logs an app's ID or name has to be thought about first."""
    for mod in Path(viewer.__file__).parent.glob("*.py"):
        for call in re.findall(r"log(?:ger)?\.\w+\((?:[^()]|\([^()]*\))*\)", mod.read_text(encoding="utf-8")):
            assert not re.search(r"\bbundle\b|\.bundle|app_id|app_label|app\.name", call), (mod.name, call)
