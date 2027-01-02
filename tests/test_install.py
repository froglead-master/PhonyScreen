"""The setup (v0.4, owner 2026-12-10: an installer makes PhonyScreen easier to manage): installer/PhonyScreen.iss,
phonyscreen/install.py, and what the updater does for an installed copy and for a zip copy moving over."""

import hashlib
import os
import re
import time
from pathlib import Path

import pytest

from phonyscreen import install, instances, signing, updater

ROOT = Path(__file__).resolve().parent.parent
ISS = (ROOT / "installer" / "PhonyScreen.iss").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def keys():
    return signing.generate()


@pytest.fixture
def test_key(monkeypatch, keys):
    monkeypatch.setattr(updater, "PUBLIC_KEY", keys[1])
    return keys[0]


def signed(data: bytes, secret: str, version: str, file: str) -> str:
    return signing.sign(data, secret, updater.trusted_comment(version, hashlib.sha256(data).hexdigest(), file))


# -- the setup script and the code agree -------------------------------------------------------------
def test_setup_script_matches_the_code():
    assert "AppId={" + install.APP_ID + "\n" in ISS  # Inno writes a literal "{" as "{{"
    assert re.search(r"^OutputBaseFilename=(.+)$", ISS, re.M).group(1) == "{#SetupName}"
    names = dict(re.findall(r'#if Arch == "(\w+)"\s+#define SetupName "([^"]+)"', ISS))  # per architecture
    names["x64"] = re.search(r'#else\s+#define SetupName "([^"]+)"', ISS).group(1)
    assert {m: n + ".exe" for m, n in names.items()} == {m: install.setup_asset(m) for m in install.ARCHES}
    assert f"ViewerMutex = '{instances.MARKER_NAME}'" in ISS  # waits for this mutex before installing
    assert "{param:LAUNCH|0}" in ISS and "/LAUNCH=1" in updater.SETUP_ARGS
    assert "DefaultDirName={autopf}\\PhonyScreen" in ISS  # Program Files: start at login and old copies rely on it
    assert "PrivilegesRequired=admin" in ISS
    # the uninstaller closes a running PhonyScreen with the launcher's own command, which no viewer treats as one
    assert 'Parameters: "close"' in ISS and "close" in instances.NOT_A_VIEWER
    # the updater's leftovers next to the install folder go with the uninstall
    for leftover in (".previous", ".update.json", ".update-started"):
        assert "{app}" + leftover in ISS


def test_build_makes_signs_and_publishes_the_setup():
    yml = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    smoke = (ROOT / "tools" / "ci_setup_smoke.ps1").read_text(encoding="utf-8")
    assert "installer\\PhonyScreen.iss" in yml and "/DArch=arm64" in yml
    # the release job signs and publishes (security pass, 2026-12-11: only it holds the key)
    release = yml[yml.index("\n  release:\n"):]
    sign_step = release[release.index("Sign the release"):release.index("Attach to release")]
    assert 'sign_release.py "$f"' in sign_step
    for m in install.ARCHES:  # both setups built, smoke-tested, signed and published (Arm64 build, 2026-12-11)
        name = install.setup_asset(m)
        assert f"ci_setup_smoke.ps1 -Setup .\\{name}" in yml
        assert name in sign_step and updater.zip_asset(m) in sign_step
        for f in (name, name + ".minisig", updater.zip_asset(m), updater.zip_asset(m) + ".minisig"):
            assert f in release
    assert install.APP_ID in smoke  # the smoke test checks the uninstall entry


def test_ci_updates_from_the_newest_published_release():
    """Every build is installed over 0.8.1 and over the newest release. The pin moves after each release
    (docs/RELEASING.md): a version-bump PR adds its own heading, so a pin that isn't one of the two newest was forgotten."""
    yml = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    pin = re.search(r'^  NEWEST_RELEASE: "([\d.]+)"$', yml, re.M).group(1)
    released = re.findall(r"^## (\d+\.\d+\.\d+) \(", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M)
    assert pin in released[:2], f"CI's update test starts from {pin}, not from the newest release ({released[:2]})"
    hashes = [re.search(rf"^  {v}: ([0-9a-f]{{64}})$", yml, re.M).group(1)
              for v in ("NEWEST_SETUP_SHA256", "NEWEST_SETUP_ARM64_SHA256")]
    assert hashes[0] != hashes[1]
    for m, v in (("x64", "NEWEST_SETUP_SHA256"), ("arm64", "NEWEST_SETUP_ARM64_SHA256")):
        name = install.setup_asset(m)
        assert f"v$env:NEWEST_RELEASE/{name}" in yml and f"-ne $env:{v})" in yml
        assert f"-Setup .\\{name} -Part from-newest -Old .\\old-newest.exe -OldVersion $env:NEWEST_RELEASE" in yml
        assert f"-Setup .\\{name} -Part from-081 -Old .\\old-081.exe" in yml  # 0.8.1's stays


def test_ci_runs_the_setup_the_way_the_updater_does():
    smoke = (ROOT / "tools" / "ci_setup_smoke.ps1").read_text(encoding="utf-8")
    now = re.findall(r'"([^"]+)"', re.search(r"^\$now = @\((.+?)\)", smoke, re.M).group(1))
    assert sorted([*now, "/NORESTART"]) == sorted(updater.SETUP_ARGS)  # (/NORESTART: Start-Setup adds it)


# -- which copy is the installed one ---------------------------------------------------------------
def test_is_installed(tmp_path):
    app = tmp_path / "PhonyScreen"
    app.mkdir()
    assert install.is_installed(app, location=app)
    assert install.is_installed(app, location=Path(str(app).upper()))  # Windows paths ignore case
    assert not install.is_installed(tmp_path / "Downloads" / "PhonyScreen", location=app)
    assert not install.is_installed(None, location=app)


def test_dev_runs_are_never_the_installed_copy():
    assert install.this_copy_installed() is False  # tests run from source


# -- updates of an installed copy keep its uninstaller -----------------------------------------------
class FakeProc:
    def poll(self):
        return None


def test_update_swap_carries_the_uninstaller_over(tmp_path, monkeypatch):
    install_dir = tmp_path / "PhonyScreen"
    (install_dir / "_internal").mkdir(parents=True)
    (install_dir / "PhonyScreen.exe").write_text("old")
    (install_dir / "unins000.exe").write_bytes(b"uninstaller")
    (install_dir / "unins000.dat").write_bytes(b"log")
    app = tmp_path / "staged" / "PhonyScreen"
    (app / "_internal").mkdir(parents=True)
    (app / "PhonyScreen.exe").write_text("new")
    versions = []
    monkeypatch.setattr(install, "set_display_version", lambda v, folder=None: versions.append((v, folder)))

    def start(exe, args, env):
        Path(env[updater.MARKER_ENV]).write_text("0.5.0")
        return FakeProc()

    assert updater.apply_update(install_dir, app, "0.5.0", "0.4.0", 0, [], start=start) == "done"
    assert (install_dir / "PhonyScreen.exe").read_text() == "new"
    assert (install_dir / "unins000.exe").read_bytes() == b"uninstaller"
    assert (install_dir / "unins000.dat").read_bytes() == b"log"
    assert versions == [("0.5.0", install_dir)]  # Settings > Apps shows the new version


def test_carry_uninstaller_never_overwrites(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "unins000.exe").write_bytes(b"old")
    (new / "unins000.exe").write_bytes(b"shipped")
    (old / "PhonyScreen.exe").write_bytes(b"x")
    assert install.carry_uninstaller(old, new) == 0
    assert (new / "unins000.exe").read_bytes() == b"shipped" and not (new / "PhonyScreen.exe").exists()


# -- the setup in a release, signed like the zip ---------------------------------------------------
def release_json(base: str, with_setup: bool = True) -> dict:
    assets = [{"name": updater.ASSET, "browser_download_url": f"{base}/{updater.ASSET}", "size": 1},
              {"name": updater.SIG_ASSET, "browser_download_url": f"{base}/{updater.SIG_ASSET}"}]
    if with_setup:
        assets += [{"name": install.SETUP_ASSET, "browser_download_url": f"{base}/{install.SETUP_ASSET}"},
                   {"name": install.SETUP_ASSET + ".minisig", "browser_download_url": f"{base}/{install.SETUP_ASSET}.minisig"}]
    return {"tag_name": "v0.4.0", "body": "", "html_url": base, "assets": assets}


def test_release_knows_its_setup():
    rel = updater.release_from_json(release_json("https://x"))
    assert rel.setup_url == f"https://x/{install.SETUP_ASSET}" and rel.setup_sig_url.endswith(".minisig")
    old = updater.release_from_json(release_json("https://x", with_setup=False))  # v0.3 releases: zip only
    assert old is not None and old.setup_url == "" and old.setup_sig_url == ""


def test_setup_signature_is_checked_for_its_own_file(test_key):
    data = b"MZ setup bytes"
    updater.verify_release(data, signed(data, test_key, "0.4.0", install.SETUP_ASSET), "0.4.0", file=install.SETUP_ASSET)
    # the zip's signature can't pass for the setup, nor the setup's for the zip
    with pytest.raises(updater.UpdateRefused, match="another file"):
        updater.verify_release(data, signed(data, test_key, "0.4.0", updater.ASSET), "0.4.0", file=install.SETUP_ASSET)
    with pytest.raises(updater.UpdateRefused, match="another file"):
        updater.verify_release(data, signed(data, test_key, "0.4.0", install.SETUP_ASSET), "0.4.0")


def test_stage_setup_writes_a_fresh_folder(tmp_path):
    folder = tmp_path / "PhonyScreen.setup"
    folder.mkdir()
    (folder / "leftover.exe").write_bytes(b"x")
    path = updater.stage_setup(b"setup", folder)
    assert path == folder / install.SETUP_ASSET and path.read_bytes() == b"setup"
    assert not (folder / "leftover.exe").exists()


# -- a zip copy installing itself ----------------------------------------------------------------
def test_zip_copy_installs_itself_and_closes(tmp_path, monkeypatch, test_key):
    data = b"MZ setup"
    rel = updater.release_from_json(release_json("https://x"))
    monkeypatch.setattr(updater, "install_dir", lambda: tmp_path / "Downloads" / "PhonyScreen")
    monkeypatch.setattr(install, "this_copy_installed", lambda: False)
    monkeypatch.setattr(updater, "latest_release", lambda: rel)
    sig = signed(data, test_key, "0.4.0", install.SETUP_ASSET)
    monkeypatch.setattr(updater, "_get", lambda url, limit, timeout=30.0, progress=None:
                        sig.encode() if url.endswith(".minisig") else data)
    monkeypatch.setattr(install, "setup_dir", lambda: tmp_path / "PhonyScreen.setup")
    started, order = [], []
    monkeypatch.setattr(updater, "start_setup", lambda path: started.append(path.read_bytes()) or order.append("setup"))
    monkeypatch.setattr(updater, "quitting_for_update", False)
    quit_called = []
    upd = updater.Updater(on_quit=lambda: quit_called.append(True))
    assert upd.can_move
    upd._move(lambda: order.append("remember"))
    assert started == [data] and order == ["remember", "setup"] and quit_called == [True]
    assert updater.quitting_for_update is True  # no "Press Enter" while the setup waits for us


def test_a_tampered_setup_is_never_run(tmp_path, monkeypatch, test_key):
    rel = updater.release_from_json(release_json("https://x"))
    monkeypatch.setattr(updater, "latest_release", lambda: rel)
    sig = signed(b"MZ setup", test_key, "0.4.0", install.SETUP_ASSET)
    monkeypatch.setattr(updater, "_get", lambda url, limit, timeout=30.0, progress=None:
                        sig.encode() if url.endswith(".minisig") else b"MZ evil")
    ran = []
    monkeypatch.setattr(updater, "start_setup", lambda path: ran.append(path))
    upd = updater.Updater(on_quit=lambda: ran.append("quit"))
    upd._move(None)
    assert ran == [] and upd.move_phase == "error" and "security check" in upd.move_message


def test_no_setup_in_the_release_says_so(monkeypatch):
    monkeypatch.setattr(updater, "latest_release", lambda: updater.release_from_json(release_json("https://x", False)))
    upd = updater.Updater()
    upd._move(None)
    assert upd.move_phase == "error" and "no installer" in upd.move_message


def test_about_offers_the_install_only_to_a_zip_copy():
    from phonyscreen import panel

    info = {"version": "0.4.0", "update_status": "", "update_available": "", "update_notes": ()}
    zip_rows = panel.page_rows("About", dict(info, can_install_app=True,
                                             install_app_status="Into Program Files and the Start menu."))
    assert ("button", "install_app") in [(r.kind, r.key) for r in zip_rows]
    assert not any(r.key == "install_app" for r in panel.page_rows("About", info))


# -- the setup an update downloaded (0.9.2) -------------------------------------------------------------------------------
@pytest.fixture
def old_setup(tmp_path, monkeypatch):
    d = tmp_path / "PhonyScreen.setup"
    d.mkdir()
    (d / install.SETUP_ASSET).write_bytes(b"MZ setup")
    monkeypatch.setattr(install, "setup_dir", lambda: d)
    return d


def test_the_downloaded_setup_goes(old_setup, caplog):
    caplog.set_level("INFO")
    assert not install.remove_setup_dir(install.SETUP_KEPT) and old_setup.is_dir()  # just written: it may be about to run
    was = time.time() - install.SETUP_KEPT - 1
    os.utime(old_setup / install.SETUP_ASSET, (was, was))
    assert install.remove_setup_dir(install.SETUP_KEPT) and not old_setup.exists()
    assert caplog.text.count("removed the downloaded setup") == 1
    assert install.remove_setup_dir() and caplog.text.count("removed") == 1  # nothing there: nothing said


def test_the_log_doesnt_say_removed_when_it_stays(old_setup, monkeypatch, caplog):
    """The window has no rights there: until 0.9.2 it said "removed" at every start, and 61 MB stayed."""
    caplog.set_level("INFO")
    monkeypatch.setattr(install.shutil, "rmtree", lambda d, ignore_errors=False: None)
    assert not install.remove_setup_dir() and "removed" not in caplog.text


def test_the_tunnel_service_and_the_uninstaller_remove_it():
    svc = (ROOT / "phonyscreen" / "tunnelsvc.py").read_text(encoding="utf-8")
    assert "install_mod.remove_setup_dir(install_mod.SETUP_KEPT)" in svc and 'name="tidy"' in svc
    iss = (ROOT / "installer" / "PhonyScreen.iss").read_text(encoding="utf-8")
    assert 'Name: "{app}.setup"' in iss[iss.index("[UninstallDelete]"):iss.index("[Code]")]
