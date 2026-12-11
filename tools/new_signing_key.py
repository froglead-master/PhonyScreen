"""Make a new release signing key pair (docs/RELEASING.md › The signing key). The owner runs it:

    .venv\\Scripts\\python tools\\new_signing_key.py

What it does, in this order:
1. makes the pair and checks that a signature made with the secret verifies with the public key;
2. writes the secret key line to a backup file (default
   %USERPROFILE%\\PhonyScreen-release-signing-key-SECRET.txt; it never overwrites a file and refuses
   a folder synced by OneDrive);
3. sets it as the GitHub secret PHONYSCREEN_SIGNING_KEY with `gh secret set` (the value goes in on
   standard input, never on a command line);
4. puts the public key into phonyscreen/updater.py and docs/RELEASING.md (commit those).

It prints only the public key, never the secret. If step 3 fails, the backup file stays and the
code is left unchanged: fix `gh` (e.g. `gh auth login`) and run
`gh secret set PHONYSCREEN_SIGNING_KEY --repo froglead-master/PhonyScreen < BACKUPFILE`, then this
again with --no-github --reuse BACKUPFILE.

Options: --out FILE (backup file), --repo OWNER/NAME, --no-github (skip step 3), --reuse FILE (take
the secret from an existing backup file instead of making a new pair), --root DIR (repository
folder to update; default: this one).

The recovery key (docs/RELEASING.md "If the signing key leaks or is lost"): `--recovery` makes the second
pair instead. Its secret never goes to GitHub (no step 3; default backup file
%USERPROFILE%\\PhonyScreen-release-RECOVERY-key-SECRET.txt): keep it offline (password manager and a printed
copy), apart from the release key. Its public half goes into updater.RECOVERY_KEY and docs/RELEASING.md.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from phonyscreen import signing  # noqa: E402

SECRET_NAME = "PHONYSCREEN_SIGNING_KEY"
DEFAULT_REPO = "froglead-master/PhonyScreen"
CODE_RE = re.compile(r'^PUBLIC_KEY = "RW[A-Za-z0-9+/]{54}"(?=\r?$)', re.M)
DOC_RE = re.compile(r"(minisign -Vm PhonyScreen-windows\.zip -P )RW[A-Za-z0-9+/]{54}")
RECOVERY_CODE_RE = re.compile(r'^RECOVERY_KEY = "(?:RW[A-Za-z0-9+/]{54})?"(?=\r?$)', re.M)
RECOVERY_DOC_RE = re.compile(r"(Recovery public key: `)(?:RW[A-Za-z0-9+/]{54}|none yet)`")


def public_from_secret(secret: str) -> str:
    key_id, seed = signing.parse_secret_key(secret)
    ed = signing._ed25519()
    pub = ed.Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes_raw()
    return signing.public_key_text(key_id, pub)


def self_check(secret: str, public: str) -> None:
    sig = signing.sign(b"PhonyScreen key check", secret, "key check")
    if signing.verify(b"PhonyScreen key check", sig, public) != "key check":
        raise SystemExit("the new key pair didn't verify: nothing was changed")


def update_repo(root: Path, public: str, recovery: bool = False) -> None:
    code, doc = root / "phonyscreen" / "updater.py", root / "docs" / "RELEASING.md"
    c, d = (open(p, encoding="utf-8", newline="").read() for p in (code, doc))  # keep their line endings
    code_re, doc_re = (RECOVERY_CODE_RE, RECOVERY_DOC_RE) if recovery else (CODE_RE, DOC_RE)
    if len(code_re.findall(c)) != 1 or len(doc_re.findall(d)) != 1:
        raise SystemExit(f"couldn't find the public key in {code} / {doc}: update them by hand to {public}")
    name = "RECOVERY_KEY" if recovery else "PUBLIC_KEY"
    with open(code, "w", encoding="utf-8", newline="") as f:
        f.write(code_re.sub(f'{name} = "{public}"', c))
    with open(doc, "w", encoding="utf-8", newline="") as f:
        f.write(doc_re.sub(lambda m: m.group(1) + public + ("`" if recovery else ""), d))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Make a new PhonyScreen release signing key pair.")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--recovery", action="store_true", help="make the offline recovery key (never sent to GitHub)")
    ap.add_argument("--repo", default=DEFAULT_REPO)
    ap.add_argument("--no-github", action="store_true")
    ap.add_argument("--reuse", type=Path)
    ap.add_argument("--root", type=Path, default=ROOT)
    args = ap.parse_args(argv)
    if args.out is None:
        name = "PhonyScreen-release-RECOVERY-key-SECRET.txt" if args.recovery else "PhonyScreen-release-signing-key-SECRET.txt"
        args.out = Path(os.path.expanduser("~")) / name
    if args.recovery:
        args.no_github = True  # the recovery key's secret stays offline

    if args.reuse:
        secret = args.reuse.read_text(encoding="utf-8").strip()
        public = public_from_secret(secret)
        backup = args.reuse
    else:
        out = args.out.resolve()
        if out.exists():
            print(f"{out} already exists: move it away first (it may hold a key)", file=sys.stderr)
            return 1
        if "onedrive" in str(out).lower():
            print(f"{out} is in a OneDrive folder: choose a folder that isn't synced (--out)", file=sys.stderr)
            return 1
        secret, public = signing.generate()
    self_check(secret, public)

    if not args.reuse:
        out.parent.mkdir(parents=True, exist_ok=True)
        with open(out, "x", encoding="utf-8", newline="\n") as f:  # "x": never overwrite
            f.write(secret + "\n")
        backup = out
        print(f"secret key written to {backup}")

    if not args.no_github:
        res = subprocess.run(["gh", "secret", "set", SECRET_NAME, "--repo", args.repo],
                             input=secret, text=True, capture_output=True)
        if res.returncode != 0:
            print(f"setting the GitHub secret failed: {(res.stderr or res.stdout).strip()[-400:]}", file=sys.stderr)
            print(f"the backup is in {backup}; the code is unchanged (see this script's notes)", file=sys.stderr)
            return 1
        print(f"GitHub secret {SECRET_NAME} set on {args.repo}")

    update_repo(args.root, public, recovery=args.recovery)
    print(f"{'recovery ' if args.recovery else ''}public key: {public}")
    print("written to phonyscreen/updater.py and docs/RELEASING.md")
    if args.recovery:
        print("Keep the recovery secret apart from the release key: password manager plus a printed copy,")
        print("never on GitHub or on a PC that builds releases. It is used only after a lost or leaked key.")
    print()
    print("Next: copy the line from the backup file into your password manager, check it's there,")
    print(f"then delete {backup} (and empty the Recycle Bin).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
