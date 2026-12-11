"""The recovery key (docs/RELEASING.md "If the signing key leaks or is lost"): a release signed with it is
accepted next to the release key, only once the app carries its public half; the key tool makes it without
sending it to GitHub."""

import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

from phonyscreen import signing, updater

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import new_signing_key as nsk  # noqa: E402


@pytest.fixture
def repo(tmp_path):
    """A copy of the two files the key tool changes."""
    root = tmp_path / "repo"
    for rel in ("phonyscreen/updater.py", "docs/RELEASING.md"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes((ROOT / rel).read_bytes())
    return root


def signed(secret: str, version: str = "9.9.9", file: str = updater.ASSET) -> tuple[bytes, str]:
    data = b"a release " + version.encode()
    comment = updater.trusted_comment(version, hashlib.sha256(data).hexdigest(), file)
    return data, signing.sign(data, secret, comment)


@pytest.fixture
def keys(monkeypatch):
    release, recovery, stranger = signing.generate(), signing.generate(), signing.generate()
    monkeypatch.setattr(updater, "PUBLIC_KEY", release[1])
    monkeypatch.setattr(updater, "RECOVERY_KEY", recovery[1])
    return release, recovery, stranger


def test_either_key_verifies(keys):
    release, recovery, stranger = keys
    for secret in (release[0], recovery[0]):
        data, sig = signed(secret)
        updater.verify_release(data, sig, "9.9.9")
    data, sig = signed(stranger[0])
    with pytest.raises(updater.UpdateRefused, match="another key"):
        updater.verify_release(data, sig, "9.9.9")


def test_recovery_signature_still_checks_everything(keys):
    _release, recovery, _stranger = keys
    data, sig = signed(recovery[0], "9.9.9")
    with pytest.raises(updater.UpdateRefused, match="version"):
        updater.verify_release(data, sig, "9.9.10")
    with pytest.raises(updater.UpdateRefused, match="another file"):
        updater.verify_release(data, sig, "9.9.9", file="PhonyScreen-Setup.exe")
    with pytest.raises(updater.UpdateRefused):
        updater.verify_release(data + b"!", sig, "9.9.9")


def test_no_recovery_key_no_second_chance(keys, monkeypatch):
    _release, recovery, _stranger = keys
    monkeypatch.setattr(updater, "RECOVERY_KEY", "")
    assert updater.trusted_keys() == [updater.PUBLIC_KEY]
    data, sig = signed(recovery[0])
    with pytest.raises(updater.UpdateRefused):
        updater.verify_release(data, sig, "9.9.9")


def test_an_explicit_key_is_the_only_one(keys):
    release, recovery, _stranger = keys
    data, sig = signed(recovery[0])
    with pytest.raises(updater.UpdateRefused):
        updater.verify_release(data, sig, "9.9.9", release[1])


def test_shipped_code_has_a_valid_recovery_slot():
    assert updater.RECOVERY_KEY == "" or signing.parse_public_key(updater.RECOVERY_KEY)
    assert updater.RECOVERY_KEY != updater.PUBLIC_KEY
    text = (ROOT / "docs" / "RELEASING.md").read_text(encoding="utf-8")
    assert len(nsk.RECOVERY_DOC_RE.findall(text)) == 1
    assert (f"`{updater.RECOVERY_KEY}`" if updater.RECOVERY_KEY else "`none yet`") in text


def test_tool_makes_the_recovery_key_offline(repo, tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(nsk.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    out = tmp_path / "recovery.txt"
    assert nsk.main(["--recovery", "--out", str(out), "--root", str(repo)]) == 0
    assert calls == []  # never sent to GitHub
    secret = out.read_text(encoding="utf-8").strip()
    code = (repo / "phonyscreen" / "updater.py").read_text(encoding="utf-8")
    public = nsk.RECOVERY_CODE_RE.search(code).group(0)[len('RECOVERY_KEY = "'):-1]
    assert signing.verify(b"x", signing.sign(b"x", secret, "t"), public) == "t"
    assert f'PUBLIC_KEY = "{updater.PUBLIC_KEY}"' in code  # the release key untouched
    assert f"Recovery public key: `{public}`" in (repo / "docs" / "RELEASING.md").read_text(encoding="utf-8")
    shown = capsys.readouterr()
    assert secret.split()[-1] not in shown.out + shown.err
