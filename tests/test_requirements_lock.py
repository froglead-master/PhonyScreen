"""The hashed lock files CI installs (tools/lock_requirements.py) agree with requirements.txt: a pin changed
there without running the lock tool would otherwise build with the old version, or fail only in CI."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def locked(path: Path) -> dict[str, str]:
    """{name: version} of a lock file; every entry must carry hashes."""
    text = path.read_text(encoding="utf-8")
    entries = re.split(r"\n(?=[A-Za-z0-9])", text.strip())
    out = {}
    for entry in entries:
        m = re.match(r"([A-Za-z0-9_.\-]+)==([^\s;\\]+)", entry)
        assert m, f"{path.name}: not a pinned entry: {entry.splitlines()[0]!r}"
        assert "--hash=sha256:" in entry, f"{path.name}: {m.group(1)} has no hash"
        out[norm(m.group(1))] = m.group(2)
    return out


def pins(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*([A-Za-z0-9_.\-]+)==([^\s;#]+)", line)
        if m:
            out[norm(m.group(1))] = m.group(2)
    return out


def test_lock_has_every_pin_of_requirements():
    lock = locked(ROOT / "requirements.lock")
    for name, version in pins(ROOT / "requirements.txt").items():
        assert lock.get(name) == version, f"{name}: requirements.txt {version}, lock {lock.get(name)}: run tools/lock_requirements.py"
    for name in ("pytest", "pyflakes", "numpy", "pyinstaller"):  # requirements-dev.txt
        assert name in lock


def test_signing_uses_the_apps_cryptography():
    sign = locked(ROOT / "requirements-sign.lock")
    assert sign["cryptography"] == pins(ROOT / "requirements.txt")["cryptography"]
    assert set(sign) <= {"cryptography", "cffi", "pycparser"}  # nothing else in the job that holds the key


def test_audit_lock_is_hashed():
    assert "pip-audit" in locked(ROOT / "requirements-audit.lock")


def test_workflows_pin_actions_and_hashes():
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        text = wf.read_text(encoding="utf-8")
        for ref in re.findall(r"uses:\s*([^\s#]+)", text):
            assert re.search(r"@[0-9a-f]{40}$", ref), f"{wf.name}: {ref} isn't pinned to a commit SHA"
        for cmd in re.findall(r"pip install[^\n]*", text):
            assert "--require-hashes" in cmd, f"{wf.name}: {cmd}"
        assert "contents: write" not in text.split("jobs:")[0], f"{wf.name}: write access for every job"
