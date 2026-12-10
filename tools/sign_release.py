"""Sign a release file (the zip, or the setup) for PhonyScreen's in-app updates (used by
.github/workflows/build.yml on tags).

    python tools/sign_release.py PhonyScreen-windows.zip v0.1.0
    python tools/sign_release.py PhonyScreen-Setup.exe v0.4.0

Reads the secret key from the environment variable PHONYSCREEN_SIGNING_KEY (a GitHub secret; see
docs/RELEASING.md) and writes FILE.minisig and FILE.sha256
next to it. Checks the result against the public key embedded in the app before it exits, so
a release signed with the wrong key fails here instead of on users' PCs.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from phonyscreen import signing, updater  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    path, version = Path(argv[0]), argv[1].lstrip("v")
    secret = os.environ.get("PHONYSCREEN_SIGNING_KEY", "").strip()
    if not secret:
        print("PHONYSCREEN_SIGNING_KEY is not set: refusing to publish an unsigned release", file=sys.stderr)
        return 1
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    sig = signing.sign(data, secret, updater.trusted_comment(version, digest, path.name))
    updater.verify_release(data, sig, version, file=path.name)  # the key the app trusts must accept it
    Path(str(path) + ".minisig").write_text(sig, encoding="utf-8", newline="\n")
    Path(str(path) + ".sha256").write_text(f"{digest}  {path.name}\n", encoding="utf-8", newline="\n")
    print(f"signed {path.name} v{version}: sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
