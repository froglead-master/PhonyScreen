"""The native Arm64 build's releases (2026-12-11): an Arm64 PC takes the Arm64 zip and setup when the release
has them, else the x64 ones (which run emulated, as before); an x64 PC never takes Arm64 files; every file is
verified under the name it was chosen as."""

import hashlib

import pytest

from phonyscreen import install, signing, updater


def release(*names):
    assets = []
    for n in names:
        assets += [{"name": n, "browser_download_url": f"https://x/{n}", "size": 5},
                   {"name": n + ".minisig", "browser_download_url": f"https://x/{n}.minisig"}]
    return {"tag_name": "v0.5.0", "body": "notes", "html_url": "https://x/r", "assets": assets}


ALL = ("PhonyScreen-windows.zip", "PhonyScreen-Setup.exe", "PhonyScreen-windows-arm64.zip", "PhonyScreen-Setup-arm64.exe")


def test_names():
    assert updater.zip_asset("x64") == updater.ASSET and updater.zip_asset("arm64") == "PhonyScreen-windows-arm64.zip"
    assert install.setup_asset("x64") == install.SETUP_ASSET
    assert install.setup_asset("arm64") == "PhonyScreen-Setup-arm64.exe"
    assert updater.setup_names() == {"PhonyScreen-Setup.exe", "PhonyScreen-Setup-arm64.exe"}


def test_this_pc(monkeypatch):
    import platform

    for machine, want in (("ARM64", "arm64"), ("AMD64", "x64"), ("aarch64", "arm64"), ("x86", "x64")):
        monkeypatch.setattr(platform, "machine", lambda m=machine: m)
        assert install.arch() == want


def test_each_pc_takes_its_own_files():
    rel = updater.release_from_json(release(*ALL), "arm64")
    assert (rel.zip_name, rel.setup_name) == ("PhonyScreen-windows-arm64.zip", "PhonyScreen-Setup-arm64.exe")
    assert rel.zip_url.endswith("-arm64.zip") and rel.setup_url.endswith("-arm64.exe")
    rel = updater.release_from_json(release(*ALL), "x64")
    assert (rel.zip_name, rel.setup_name) == ("PhonyScreen-windows.zip", "PhonyScreen-Setup.exe")


def test_an_arm64_pc_falls_back_to_x64_and_an_x64_pc_never_takes_arm64():
    rel = updater.release_from_json(release("PhonyScreen-windows.zip", "PhonyScreen-Setup.exe"), "arm64")
    assert rel.zip_name == "PhonyScreen-windows.zip" and rel.setup_name == "PhonyScreen-Setup.exe"
    assert updater.release_from_json(release("PhonyScreen-windows-arm64.zip", "PhonyScreen-Setup-arm64.exe"), "x64") is None


def test_downloads_are_verified_under_the_chosen_name(monkeypatch):
    secret, public = signing.generate()
    monkeypatch.setattr(updater, "PUBLIC_KEY", public)
    data = b"PK arm64 zip"

    def sign(file):
        return signing.sign(data, secret, updater.trusted_comment("0.5.0", hashlib.sha256(data).hexdigest(), file))

    rel = updater.release_from_json(release(*ALL), "arm64")
    files = {rel.zip_url: data, rel.sig_url: sign("PhonyScreen-windows-arm64.zip").encode()}
    monkeypatch.setattr(updater, "_get", lambda url, limit, timeout=30.0, progress=None: files[url])
    assert updater.download_verified(rel) == data
    files[rel.sig_url] = sign("PhonyScreen-windows.zip").encode()  # the x64 zip's signature on the Arm64 file
    with pytest.raises(updater.UpdateRefused):
        updater.download_verified(rel)
