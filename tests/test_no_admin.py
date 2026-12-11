"""v0.4, the installed window without admin rights (PR 2): updates through the signed setup and one elevated
step, start at login as a Run entry, and no removing of copies in Program Files."""

import hashlib
import sys
from pathlib import Path

import pytest

from phonyscreen import autostart, install, oldcopies, signing, updater


@pytest.fixture(scope="module")
def keys():
    return signing.generate()


@pytest.fixture
def test_key(monkeypatch, keys):
    monkeypatch.setattr(updater, "PUBLIC_KEY", keys[1])
    return keys[0]


def signed(data: bytes, secret: str, version: str, file: str = install.SETUP_ASSET) -> str:
    return signing.sign(data, secret, updater.trusted_comment(version, hashlib.sha256(data).hexdigest(), file))


@pytest.fixture
def staged(monkeypatch):
    out = []
    monkeypatch.setattr(updater, "stage_setup",
                        lambda data, name=install.SETUP_ASSET: out.append(("stage", data)) or Path(f"staged-{name}"))
    monkeypatch.setattr(updater, "start_setup", lambda path: out.append(("start", path)))
    monkeypatch.setattr(updater, "__version__", "0.4.0")
    return out


def files(tmp_path, data: bytes, sig: str, name: str = install.SETUP_ASSET):
    setup, sigf = tmp_path / name, tmp_path / (name + ".minisig")
    setup.write_bytes(data)
    sigf.write_text(sig, encoding="utf-8")
    return str(setup), str(sigf)


def test_the_elevated_step_runs_only_a_signed_newer_setup(tmp_path, test_key, staged):
    data = b"MZ setup 0.4.1"
    setup, sig = files(tmp_path, data, signed(data, test_key, "0.4.1"))
    run = updater.elevated_setup_main
    assert run(["--install-setup", setup, sig], lambda: True) == 2  # bad arguments
    assert run(["--install-setup", setup, sig, "0.4.1"], lambda: False) == 3  # not elevated
    assert staged == []
    assert run(["--install-setup", setup, sig, "0.4.1"], lambda: True) == 0
    assert staged == [("stage", data), ("start", Path("staged-PhonyScreen-Setup.exe"))]  # the bytes it verified


def test_the_elevated_step_refuses_a_swapped_wrong_or_older_setup(tmp_path, test_key, staged):
    good = b"MZ setup 0.4.1"
    setup, sig = files(tmp_path, b"MZ evil", signed(good, test_key, "0.4.1"))  # swapped in the user's temp folder
    assert updater.elevated_setup_main(["--install-setup", setup, sig, "0.4.1"], lambda: True) == 4
    setup, sig = files(tmp_path, good, signed(good, test_key, "0.4.1", file=updater.ASSET))  # the zip's signature
    assert updater.elevated_setup_main(["--install-setup", setup, sig, "0.4.1"], lambda: True) == 4
    old = b"MZ setup 0.3.0"
    setup, sig = files(tmp_path, old, signed(old, test_key, "0.3.0"))  # a real, older release: no downgrades
    assert updater.elevated_setup_main(["--install-setup", setup, sig, "0.3.0"], lambda: True) == 4
    assert staged == []


@pytest.mark.parametrize("code,phase,quits", [(0, "installing", True), (None, "error", False),
                                              (4, "refused", False), (5, "error", False)])
def test_an_installed_copy_without_admin_updates_through_the_setup(monkeypatch, tmp_path, code, phase, quits):
    rel = updater.Release(version="0.4.1", tag="v0.4.1", page="p", size=1, zip_url="z", sig_url="z.minisig", notes="", setup_url="s",
                          setup_sig_url="s.minisig")
    monkeypatch.setattr(updater, "needs_elevated_update", lambda: True)
    monkeypatch.setattr(updater, "install_dir", lambda: tmp_path)
    monkeypatch.setattr(updater, "download_setup_and_signature", lambda r, p=None: (b"MZ", "sig"))
    asked = []

    def elevated(args):
        asked.append(args)
        assert Path(args[1]).read_bytes() == b"MZ"  # handed over in a temp folder...
        return code

    monkeypatch.setattr(updater, "run_elevated", elevated)
    monkeypatch.setattr(updater, "download_verified", lambda *a: pytest.fail("not the zip: Program Files needs admin"))
    monkeypatch.setattr(updater, "quitting_for_update", False)
    quit_called = []
    upd = updater.Updater(on_quit=lambda: quit_called.append(True), release=rel)
    upd._install(rel, [])
    assert asked and asked[0][0] == "--install-setup" and asked[0][3] == "0.4.1"
    assert not Path(asked[0][1]).exists()  # ...and removed again
    assert upd.phase == phase and bool(quit_called) == quits
    if code is None:
        assert "permission" in upd.message


@pytest.fixture
def run_key(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows registry")
    import winreg

    key = r"Software\PhonyScreenTest\Run"
    monkeypatch.setattr(autostart, "RUN_KEY", key)
    monkeypatch.setattr(autostart, "use_run_entry", lambda: True)
    monkeypatch.setattr(autostart, "registered_command", lambda: None)  # no old task
    yield key
    for sub in (key, r"Software\PhonyScreenTest"):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
        except OSError:
            pass


def test_start_at_login_is_a_run_entry_without_admin(run_key, monkeypatch, tmp_path):
    pf = tmp_path / "Program Files"
    exe = pf / "PhonyScreen" / "PhonyScreen.exe"
    exe.parent.mkdir(parents=True)
    for var in ("ProgramW6432", "ProgramFiles(x86)"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ProgramFiles", str(pf))
    monkeypatch.setattr(autostart, "app_exe", lambda: exe)
    assert autostart.sync() is False and autostart.registered_run() is None
    assert autostart.sync(previous=True) is True  # was on as a task (the setup removed it): carried over
    assert autostart.registered_run() == str(exe)
    assert autostart.disable() is None and autostart.registered_run() is None
    assert autostart.enable() is None and autostart.sync() is True
    other = tmp_path / "old" / "PhonyScreen.exe"
    autostart._set_run(other)
    assert autostart.sync() is True and autostart.registered_run() == str(exe)  # pointed at this copy


def test_a_window_without_admin_offers_no_copy_in_program_files(monkeypatch, tmp_path):
    monkeypatch.setattr(oldcopies, "looks_like_app", lambda f: True)
    monkeypatch.setattr(oldcopies, "in_program_files", lambda f: "Program Files" in str(f))
    here = tmp_path / "Program Files" / "PhonyScreen"
    old_pf, old_dl = tmp_path / "Program Files" / "PhonyScreen-old", tmp_path / "Downloads" / "PhonyScreen"
    found = oldcopies.candidates(here, [str(old_pf), str(old_dl)], [], [], admin=False)
    assert found == [old_dl]
    assert set(oldcopies.candidates(here, [str(old_pf), str(old_dl)], [], [], admin=True)) == {old_pf, old_dl}


# -- the native Arm64 build (2026-12-11): each PC takes its own architecture's files ---------------------
def test_the_elevated_step_takes_the_arm64_setup_signed_as_itself(tmp_path, test_key, staged):
    name = install.setup_asset("arm64")
    data = b"MZ arm64 setup 0.4.1"
    setup, sig = files(tmp_path, data, signed(data, test_key, "0.4.1", file=name), name)
    assert updater.elevated_setup_main(["--install-setup", setup, sig, "0.4.1"], lambda: True) == 0
    assert staged == [("stage", data), ("start", Path(f"staged-{name}"))]
    staged.clear()
    other = tmp_path / "x"
    other.mkdir()
    setup, sig = files(other, data, signed(data, test_key, "0.4.1"), name)  # signed as the x64 setup
    assert updater.elevated_setup_main(["--install-setup", setup, sig, "0.4.1"], lambda: True) == 4
    third = tmp_path / "y"
    third.mkdir()
    setup, sig = files(third, data, signed(data, test_key, "0.4.1", file="evil.exe"), "evil.exe")  # not ours
    assert updater.elevated_setup_main(["--install-setup", setup, sig, "0.4.1"], lambda: True) == 4
    assert staged == []
