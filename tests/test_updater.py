"""In-app updates: signatures, what gets refused, the download from a (fake) GitHub, unpacking, the
helper's swap and its rollback, and the window's update state."""

import hashlib
import io
import json
import logging
import os
import subprocess
import sys
import threading
import time
import zipfile
from functools import partial
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

import pytest

from phonyscreen import signing, updater

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def keys():
    return signing.generate()


@pytest.fixture
def test_key(monkeypatch, keys):
    """The app trusts a test key instead of the release key (only possible from inside the code)."""
    monkeypatch.setattr(updater, "PUBLIC_KEY", keys[1])
    return keys[0]


def make_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def signed(data: bytes, secret: str, version: str, file: str = updater.ASSET, sha: str = "") -> str:
    return signing.sign(data, secret, updater.trusted_comment(version, sha or hashlib.sha256(data).hexdigest(), file))


# -- signatures ------------------------------------------------------------------------------------
def test_the_embedded_release_key_is_valid():
    key_id, pub = signing.parse_public_key(updater.PUBLIC_KEY)
    assert len(key_id) == 8 and len(pub) == 32


def test_signature_round_trip_and_tampering(keys):
    secret, public = keys
    data = b"zip bytes" * 1000
    sig = signing.sign(data, secret, "hello")
    assert signing.verify(data, sig, public) == "hello"
    with pytest.raises(signing.SignatureError, match="doesn't match"):
        signing.verify(data + b"!", sig, public)  # a changed file
    lines = sig.split("\n")
    lines[2] = "trusted comment: hellO"
    with pytest.raises(signing.SignatureError, match="trusted comment"):
        signing.verify(data, "\n".join(lines), public)  # a changed version / checksum
    other = signing.generate()[1]
    with pytest.raises(signing.SignatureError, match="another key"):
        signing.verify(data, sig, other)
    for bad in ("", "nonsense", sig.replace(lines[1], "AAAA")):
        with pytest.raises(signing.SignatureError):
            signing.verify(data, bad, public)


def test_versions():
    assert updater.is_newer("v0.1.1", "0.1.0") and updater.is_newer("0.0.10", "0.0.9")
    assert not updater.is_newer("v0.1.0", "0.1.0") and not updater.is_newer("0.0.9", "0.0.10")
    assert updater.is_newer("0.2", "0.1.9") and not updater.is_newer("garbage", "0.1.0")
    assert updater.is_newer("1.0.0", "0.9.99")


def test_release_needs_a_signed_zip():
    assets = [{"name": updater.ASSET, "browser_download_url": "z", "size": 3},
              {"name": updater.SIG_ASSET, "browser_download_url": "s"}]
    rel = updater.release_from_json({"tag_name": "v0.2.0", "body": "notes", "html_url": "page", "assets": assets})
    assert rel.version == "0.2.0" and rel.zip_url == "z" and rel.sig_url == "s"
    assert updater.release_from_json({"tag_name": "v0.2.0", "assets": assets[:1]}) is None  # unsigned: ignored
    assert updater.release_from_json({"tag_name": "v0.2.0", "assets": assets, "prerelease": True}) is None
    assert updater.release_from_json({"tag_name": "nightly", "assets": assets}) is None


def test_what_is_refused(test_key, keys):
    data = make_zip({"PhonyScreen/PhonyScreen.exe": b"new"})
    updater.verify_release(data, signed(data, test_key, "0.2.0"), "0.2.0")  # all good
    cases = {
        "another version (an old signed release offered as new)": (signed(data, test_key, "0.1.5"), "0.2.0"),
        "another file": (signed(data, test_key, "0.2.0", file="Other.zip"), "0.2.0"),
        "a wrong SHA-256": (signed(data, test_key, "0.2.0", sha="0" * 64), "0.2.0"),
        "another key": (signed(data, signing.generate()[0], "0.2.0"), "0.2.0"),
        "a plain checksum instead of a signature": (hashlib.sha256(data).hexdigest(), "0.2.0"),
    }
    for why, (sig, version) in cases.items():
        with pytest.raises(updater.UpdateRefused):
            updater.verify_release(data, sig, version)
            pytest.fail(why)


# -- download from a fake GitHub -------------------------------------------------------------------
@pytest.fixture
def server(tmp_path, monkeypatch):
    root = tmp_path / "www"
    root.mkdir()
    handler = partial(SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a: None  # type: ignore[attr-defined]
    httpd = HTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    monkeypatch.setenv(updater.API_ENV, base + "/latest.json")
    yield root, base
    httpd.shutdown()


def publish(root: Path, base: str, version: str, data: bytes, sig: str, notes: str = "- Faster\n- Fixes") -> None:
    (root / updater.ASSET).write_bytes(data)
    (root / updater.SIG_ASSET).write_text(sig, encoding="utf-8")
    (root / "latest.json").write_text(json.dumps({
        "tag_name": f"v{version}", "body": notes, "html_url": base + "/page",
        "assets": [{"name": updater.ASSET, "browser_download_url": f"{base}/{updater.ASSET}", "size": len(data)},
                   {"name": updater.SIG_ASSET, "browser_download_url": f"{base}/{updater.SIG_ASSET}"}]}), encoding="utf-8")


def test_check_and_download(server, test_key):
    root, base = server
    data = make_zip({"PhonyScreen/PhonyScreen.exe": b"new"})
    publish(root, base, "9.9.9", data, signed(data, test_key, "9.9.9"))
    rel = updater.check("0.1.0")
    assert rel is not None and rel.version == "9.9.9"
    seen = []
    assert updater.download_verified(rel, lambda done, total: seen.append((done, total))) == data
    assert seen and seen[-1] == (len(data), len(data))
    assert updater.check("9.9.9") is None  # up to date


def test_a_tampered_download_is_refused_and_logged(server, test_key, caplog):
    root, base = server
    data = make_zip({"PhonyScreen/PhonyScreen.exe": b"new"})
    sig = signed(data, test_key, "9.9.9")
    publish(root, base, "9.9.9", data + b"evil", sig)  # the file changed after signing
    rel = updater.check("0.1.0")
    with caplog.at_level(logging.WARNING, logger="phonyscreen.updater"), pytest.raises(updater.UpdateRefused):
        updater.download_verified(rel)
    assert any("REFUSED" in r.getMessage() for r in caplog.records)


# -- unpacking and the helper ----------------------------------------------------------------------
def test_stage_unpacks_next_to_the_install_and_refuses_escapes(tmp_path):
    install = tmp_path / "PhonyScreen"
    install.mkdir()
    app = updater.stage(make_zip({"PhonyScreen/PhonyScreen.exe": b"new", "PhonyScreen/_internal/x.dll": b"x"}),
                        install, "0.2.0")
    assert app == tmp_path / "PhonyScreen.update-0.2.0" / "PhonyScreen" and (app / "PhonyScreen.exe").read_bytes() == b"new"
    with pytest.raises(updater.UpdateRefused, match="outside"):
        updater.stage(make_zip({"../evil.exe": b"x"}), install, "0.2.1")
    assert not (tmp_path / "evil.exe").exists()
    with pytest.raises(updater.UpdateRefused, match="no PhonyScreen.exe"):
        updater.stage(make_zip({"readme.txt": b"x"}), install, "0.2.2")


def fake_install(tmp_path: Path) -> tuple[Path, Path]:
    install = tmp_path / "PhonyScreen"
    (install / "_internal").mkdir(parents=True)
    (install / "PhonyScreen.exe").write_text("old")
    app = tmp_path / "staged" / "PhonyScreen"
    (app / "_internal").mkdir(parents=True)
    (app / "PhonyScreen.exe").write_text("new")
    return install, app


class FakeProc:
    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code

    def kill(self):
        self.code = -9

    def wait(self, timeout=None):
        return self.code


def test_helper_swaps_and_keeps_the_previous_version(tmp_path):
    install, app = fake_install(tmp_path)
    started = []

    def start(exe, args, env):  # the new version starts and shows its window
        started.append((exe.read_text(), args))
        Path(env[updater.MARKER_ENV]).write_text("0.2.0")
        return FakeProc()

    assert updater.apply_update(install, app, "0.2.0", "0.1.0", 0, ["-v"], start=start) == "done"
    assert (install / "PhonyScreen.exe").read_text() == "new"
    assert (tmp_path / "PhonyScreen.previous" / "PhonyScreen.exe").read_text() == "old"
    assert started == [("new", ["-v"])]
    assert updater.read_state(updater.state_file(install))["phase"] == "done"


@pytest.mark.parametrize("how", ["crashes", "hangs"])
def test_helper_rolls_back_when_the_new_version_does_not_start(tmp_path, how):
    install, app = fake_install(tmp_path)
    started = []

    def start(exe, args, env):
        started.append(exe.read_text())
        if exe.read_text() == "new":
            return FakeProc(code=3 if how == "crashes" else None)  # no window: exits, or never shows one
        return FakeProc()

    result = updater.apply_update(install, app, "0.2.0", "0.1.0", 0, [], start=start, start_timeout=1.0)
    assert result == "rolled_back"
    assert (install / "PhonyScreen.exe").read_text() == "old"  # the previous version is back
    assert started == ["new", "old"]  # and was started again
    st = updater.read_state(updater.state_file(install))
    assert st["phase"] == "rolled_back" and st["version"] == "0.2.0" and st["previous"] == "0.1.0"
    assert ("exited with code 3" if how == "crashes" else "didn't open its window") in st["reason"]


def test_helper_reports_ready_before_anything_changes(tmp_path):
    """The old version only closes once the new one (the helper) runs."""
    install, app = fake_install(tmp_path)
    phases = []
    real_write = updater.write_state

    def spy(path, **values):
        phases.append((values["phase"], (install / "PhonyScreen.exe").read_text() if install.exists() else None))
        real_write(path, **values)

    updater.write_state = spy
    try:
        updater.apply_update(install, app, "0.2.0", "0.1.0", 0, [], start=lambda e, a, env: (
            Path(env[updater.MARKER_ENV]).write_text("x"), FakeProc())[1])
    finally:
        updater.write_state = real_write
    assert phases[0] == ("ready", "old") and phases[-1] == ("done", "new")


def test_wait_helper_ready(tmp_path):
    install = tmp_path / "PhonyScreen"
    install.mkdir()
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(5)"])
    try:
        updater.write_state(updater.state_file(install), phase="ready")
        assert updater.wait_helper_ready(proc, install, timeout=2)
    finally:
        proc.kill()
    dead = subprocess.Popen([sys.executable, "-c", "raise SystemExit(4)"])
    dead.wait()
    updater.write_state(updater.state_file(install), phase="starting")
    assert not updater.wait_helper_ready(dead, install, timeout=2)  # a new version that can't even start


def test_mark_started_writes_the_marker_once(tmp_path, monkeypatch):
    marker = tmp_path / "started"
    monkeypatch.setenv(updater.MARKER_ENV, str(marker))
    updater.mark_started()
    assert marker.exists() and updater.MARKER_ENV not in os.environ


# -- the window's state --------------------------------------------------------------------------
def test_updater_state(server, test_key):
    root, base = server
    data = make_zip({"PhonyScreen/PhonyScreen.exe": b"new"})
    publish(root, base, "9.9.9", data, signed(data, test_key, "9.9.9"))
    upd = updater.Updater()
    upd.check()
    for _ in range(100):
        if upd.phase != "checking":
            break
        time.sleep(0.05)
    assert upd.phase == "available" and upd.notice is not None and upd.notice.version == "9.9.9"
    upd.later()
    assert upd.notice is None  # Later hides it
    upd.install([])  # from source: never installs, says why
    assert upd.phase == "available" and "source" in upd.message


def test_sign_release_tool(tmp_path, monkeypatch, keys):
    z = tmp_path / updater.ASSET
    z.write_bytes(make_zip({"PhonyScreen/PhonyScreen.exe": b"x"}))
    env = {k: v for k, v in os.environ.items() if k != "PHONYSCREEN_SIGNING_KEY"}
    out = subprocess.run([sys.executable, str(ROOT / "tools" / "sign_release.py"), str(z), "v0.2.0"],
                         capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 1 and "unsigned" in out.stderr  # no key: no release
    env["PHONYSCREEN_SIGNING_KEY"] = keys[0]  # a key the app doesn't trust: caught before publishing
    out = subprocess.run([sys.executable, str(ROOT / "tools" / "sign_release.py"), str(z), "v0.2.0"],
                         capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode != 0 and "another key" in out.stderr


def test_notes_preview():
    from phonyscreen.updatecard import notes_preview

    notes = ("## What's Changed\n* Esc never quits by @someone in https://github.com/x/pull/13\n"
             "* **Sharp** setup window\n\n**Full Changelog**: https://github.com/x/compare/a...b")
    assert notes_preview(notes) == ["Esc never quits", "Sharp setup window"]


def test_helper_closes_other_copies_running_from_the_install_folder(tmp_path, monkeypatch):
    from phonyscreen import instances

    install = tmp_path / "PhonyScreen"
    exe = str(install / "PhonyScreen.exe")
    procs = [{"pid": 11, "cmd": f'"{exe}" --usb'}, {"pid": 12, "cmd": f'"{exe}" pmd3 remote tunneld'},
             {"pid": 13, "cmd": r'"C:\Other\PhonyScreen\PhonyScreen.exe"'}, {"pid": 14, "cmd": f'"{exe}"'}]
    ended = []
    monkeypatch.setattr(updater.sys, "platform", "win32")
    monkeypatch.setattr(instances, "list_processes", lambda: procs)
    monkeypatch.setattr(instances, "end_process", lambda pid, graceful=0.0: ended.append(pid) or "closed")
    updater._end_others(install, keep=14)
    assert ended == [11, 12]  # not another install, not the one already being waited for


def test_quitting_for_an_update_skips_the_enter_prompt():
    import inspect

    from phonyscreen import launcher

    src = inspect.getsource(launcher.main)
    assert "quitting_for_update" in src and src.index("quitting_for_update") < src.index("Press Enter")


def test_update_shows_in_settings_about_not_over_the_phone():
    """2026-12-09 (owner): the notice box over the phone was in the way. The update lives in Settings ›
    About (what's new, Install, release notes) and the settings button gets a dot."""
    from phonyscreen import chrome, panel

    info = {"version": "0.1.1", "update_status": "PhonyScreen 0.1.2 is available.", "update_available": "0.1.2",
            "update_notes": ("Keyboard fix", "Camera fix")}
    rows = panel.page_rows("About", info)
    kinds = [(r.kind, r.key or r.label or r.hint) for r in rows]
    assert ("header", "What's new in 0.1.2") in kinds
    assert ("note", "· Keyboard fix") in kinds and ("note", "· Camera fix") in kinds
    assert ("button", "install_update") in kinds and ("button", "release_notes") in kinds
    plain = panel.page_rows("About", dict(info, update_available="", update_notes=()))
    assert not any(r.key in ("install_update", "release_notes") or r.label.startswith("What's new") for r in plain)
    st = chrome.BarState(update=True, hover="settings")
    assert chrome.TIPS["settings"] == "Settings"
    import pygame

    pygame.init()
    try:
        surf = pygame.Surface((800, 200), pygame.SRCALPHA)
        lay = chrome.compute((400, 900), 16, 1.0)
        chrome.draw_bar(surf, lay, st)  # draws the dot without error
    finally:
        pygame.quit()
    import phonyscreen.updatecard as uc

    assert not hasattr(uc, "draw")  # no notice over the phone any more


# -- the previous version and the update's state are deleted once the new one proved itself (2026-12-10) --
def _installed(tmp_path, phase, shown=False):
    install = tmp_path / "PhonyScreen"
    install.mkdir()
    (install / "PhonyScreen.exe").write_text("new")
    old = tmp_path / "PhonyScreen.previous"
    old.mkdir()
    (old / "PhonyScreen.exe").write_text("old")
    updater.write_state(updater.state_file(install), phase=phase, version="0.2.3", previous="0.2.2",
                        **({"shown": True} if shown else {}))
    return install, old


def test_good_update_deletes_the_previous_version_after_a_minute(tmp_path, monkeypatch):
    later = []
    monkeypatch.setattr(updater, "_later", lambda delay, fn: later.append((delay, fn)))
    install, old = _installed(tmp_path, "done")
    res = updater.take_result(install)
    assert res["phase"] == "done" and old.exists()  # shown first, nothing deleted yet
    assert [d for d, _ in later] == [updater.KEEP_PREVIOUS] and updater.KEEP_PREVIOUS == 60.0
    later[0][1]()  # the minute passed
    assert not old.exists() and not updater.state_file(install).exists()
    assert (install / "PhonyScreen.exe").read_text() == "new"  # the running version is untouched
    assert updater.take_result(install) is None


def test_closed_before_the_minute_next_start_cleans_up(tmp_path, monkeypatch):
    later = []
    monkeypatch.setattr(updater, "_later", lambda delay, fn: later.append((delay, fn)))
    install, old = _installed(tmp_path, "done", shown=True)
    assert updater.take_result(install) is None  # nothing to show again
    assert [d for d, _ in later] == [0.0]
    later[0][1]()
    assert not old.exists() and not updater.state_file(install).exists()


def test_rollback_state_goes_once_shown(tmp_path, monkeypatch):
    monkeypatch.setattr(updater, "_later", lambda delay, fn: pytest.fail("nothing to delete after a rollback"))
    install = tmp_path / "PhonyScreen"
    install.mkdir()
    updater.write_state(updater.state_file(install), phase="rolled_back", version="0.2.3", previous="0.2.2")
    assert updater.take_result(install)["phase"] == "rolled_back"  # told once
    assert updater.state_file(install).exists()
    assert updater.take_result(install) is None
    assert not updater.state_file(install).exists()  # next start: gone


def test_cleanup_cut_short_is_tried_again(tmp_path, monkeypatch):
    install, old = _installed(tmp_path, "done", shown=True)
    monkeypatch.setattr(updater.shutil, "rmtree", lambda p, ignore_errors=False: None)  # files in use: nothing deleted
    updater.cleanup_after_update(install)
    assert old.exists() and updater.state_file(install).exists()  # the state stays: the next start tries again
