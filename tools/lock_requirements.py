"""Write the hashed lock files CI installs with ``pip install --require-hashes`` (docs/RELEASING.md,
"Dependencies"). Run after changing requirements.txt or requirements-dev.txt, and to take newer versions:

    python -m pip install uv
    python tools/lock_requirements.py

- requirements.lock: the app, the tests and PyInstaller (both builds, x64 and Arm64: one universal file)
- requirements-sign.lock: only what tools/sign_release.py needs (the release job, which holds the key)
- requirements-audit.lock: pip-audit (the security workflow)
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FLAGS = ["--universal", "--python-version", "3.13", "--generate-hashes", "--no-header", "--quiet"]


def uv() -> list[str]:
    exe = shutil.which("uv")
    return [exe] if exe else [sys.executable, "-m", "uv"]


def compile_lock(out: str, inputs: list[str], stdin: str = "") -> None:
    cmd = uv() + ["pip", "compile", *inputs, *FLAGS, "-o", out]
    subprocess.run(cmd, cwd=ROOT, input=stdin, text=True, check=True)
    print("wrote", out)


def pinned(name: str) -> str:
    """The ``name==version`` line requirements.txt pins (signing uses the same cryptography as the app)."""
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        m = re.match(rf"\s*({re.escape(name)}==[^\s;#]+)", line, re.I)
        if m:
            return m.group(1)
    raise SystemExit(f"{name} isn't pinned in requirements.txt")


def main() -> int:
    compile_lock("requirements.lock", ["requirements.txt", "requirements-dev.txt"])
    compile_lock("requirements-sign.lock", ["-"], pinned("cryptography") + "\n")
    compile_lock("requirements-audit.lock", ["-"], "pip-audit\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
