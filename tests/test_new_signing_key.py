"""tools/new_signing_key.py: a new release key pair without ever showing the secret."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import new_signing_key as nsk  # noqa: E402

from phonyscreen import signing, updater  # noqa: E402


@pytest.fixture
def repo(tmp_path):
    """A copy of the two files the tool changes."""
    root = tmp_path / "repo"
    for rel in ("phonyscreen/updater.py", "docs/RELEASING.md"):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, root / rel)
    return root


def new_public(root: Path) -> str:
    return nsk.CODE_RE.search((root / "phonyscreen" / "updater.py").read_text(encoding="utf-8")).group(0)[14:-1]


def test_new_pair_backup_and_public_key(repo, tmp_path, capsys, monkeypatch):
    sent = {}

    def fake_run(cmd, input=None, **kw):  # stands in for `gh secret set`
        sent["cmd"], sent["input"] = cmd, input
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(nsk.subprocess, "run", fake_run)
    out = tmp_path / "keys" / "secret.txt"
    assert nsk.main(["--out", str(out), "--root", str(repo)]) == 0
    secret = out.read_text(encoding="utf-8").strip()  # a throwaway key made by this test
    public = new_public(repo)
    assert public != updater.PUBLIC_KEY
    # the secret went to gh on stdin, never on its command line, and never to the screen
    assert sent["cmd"] == ["gh", "secret", "set", "PHONYSCREEN_SIGNING_KEY", "--repo", "froglead-master/PhonyScreen"]
    assert sent["input"] == secret and secret not in " ".join(sent["cmd"])
    shown = capsys.readouterr()
    assert secret not in shown.out + shown.err and secret.split()[-1] not in shown.out + shown.err
    assert public in shown.out
    # the pair works, and the docs carry the same public key
    assert signing.verify(b"x", signing.sign(b"x", secret, "t"), public) == "t"
    assert f"-P {public}" in (repo / "docs" / "RELEASING.md").read_text(encoding="utf-8")


def test_never_overwrites_or_writes_to_onedrive(repo, tmp_path):
    out = tmp_path / "secret.txt"
    out.write_text("an existing key\n", encoding="utf-8")
    assert nsk.main(["--out", str(out), "--root", str(repo), "--no-github"]) == 1
    assert out.read_text(encoding="utf-8") == "an existing key\n"
    assert nsk.main(["--out", str(tmp_path / "OneDrive" / "s.txt"), "--root", str(repo), "--no-github"]) == 1
    assert not (tmp_path / "OneDrive").exists()
    assert new_public(repo) == updater.PUBLIC_KEY  # code unchanged


def test_github_failure_keeps_backup_and_code(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(nsk.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "gh: not logged in"))
    out = tmp_path / "secret.txt"
    assert nsk.main(["--out", str(out), "--root", str(repo)]) == 1
    assert out.exists()  # the secret isn't lost
    assert new_public(repo) == updater.PUBLIC_KEY
    # after fixing gh by hand: --reuse puts that same key's public half in the code
    assert nsk.main(["--reuse", str(out), "--root", str(repo), "--no-github"]) == 0
    secret = out.read_text(encoding="utf-8").strip()
    assert signing.verify(b"x", signing.sign(b"x", secret, "t"), new_public(repo)) == "t"


def test_line_endings_kept(repo):
    code = repo / "phonyscreen" / "updater.py"
    code.write_bytes(code.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    nsk.update_repo(repo, "RW" + "A" * 54)
    data = code.read_bytes()
    assert b'PUBLIC_KEY = "RW' + b"A" * 54 + b'"\r\n' in data and b"\n" not in data.replace(b"\r\n", b"")
