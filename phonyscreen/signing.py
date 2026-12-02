"""Release signatures: Ed25519 in minisign's format, so a release can also be checked by hand with
the standard tool (``minisign -Vm PhonyScreen-windows.zip -P <public key>``).

- Public key: base64 of ``b"Ed" + key id (8 bytes) + Ed25519 public key (32 bytes)``.
- Signature file (``.minisig``), four lines::

      untrusted comment: <anything>
      base64(b"ED" + key id + Ed25519 signature of BLAKE2b-512(file))
      trusted comment: <text>
      base64(Ed25519 signature of (the 64 signature bytes + the trusted comment text))

  The trusted comment is covered by the second signature, so it can carry facts the app relies
  on: PhonyScreen puts the file name, the version and the file's SHA-256 there.
- Secret key (the GitHub secret ``PHONYSCREEN_SIGNING_KEY``; never in the repository): one line,
  ``PHONYSCREEN-RELEASE-KEY-1 <key id hex> <base64 Ed25519 seed>``.

The app only verifies (``verify``); ``sign`` and ``generate`` are for the release workflow
(tools/sign_release.py) and the tests.
"""

from __future__ import annotations

import base64
import hashlib
import os

SECRET_PREFIX = "PHONYSCREEN-RELEASE-KEY-1"


class SignatureError(Exception):
    """The signature doesn't verify (wrong key, changed file or comment, malformed)."""


def _ed25519():
    from cryptography.hazmat.primitives.asymmetric import ed25519

    return ed25519


def _b64(text: str) -> bytes:
    try:
        return base64.b64decode(text.strip(), validate=True)
    except Exception as e:  # noqa: BLE001
        raise SignatureError(f"not base64: {e}") from None


def parse_public_key(text: str) -> tuple[bytes, bytes]:
    """(key id, 32-byte public key) from a minisign public key (the base64 line; a key file works too)."""
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip() and not ln.startswith("untrusted comment:")]
    if not lines:
        raise SignatureError("empty public key")
    raw = _b64(lines[-1])
    if len(raw) != 42 or raw[:2] != b"Ed":
        raise SignatureError("not an Ed25519 minisign public key")
    return raw[2:10], raw[10:]


def public_key_text(key_id: bytes, public: bytes) -> str:
    return base64.b64encode(b"Ed" + key_id + public).decode()


def generate() -> tuple[str, str]:
    """A new key pair: (secret key line, public key line)."""
    ed = _ed25519()
    seed, key_id = os.urandom(32), os.urandom(8)
    pub = ed.Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes_raw()
    return f"{SECRET_PREFIX} {key_id.hex()} {base64.b64encode(seed).decode()}", public_key_text(key_id, pub)


def parse_secret_key(text: str) -> tuple[bytes, bytes]:
    """(key id, 32-byte seed)."""
    parts = text.strip().split()
    if len(parts) != 3 or parts[0] != SECRET_PREFIX:
        raise SignatureError("not a PhonyScreen release secret key")
    key_id, seed = bytes.fromhex(parts[1]), _b64(parts[2])
    if len(key_id) != 8 or len(seed) != 32:
        raise SignatureError("malformed secret key")
    return key_id, seed


def sign(data: bytes, secret: str, trusted_comment: str,
         untrusted_comment: str = "signature from the PhonyScreen release key") -> str:
    """The ``.minisig`` text for ``data`` (prehashed: BLAKE2b-512 of the file is signed)."""
    if "\n" in trusted_comment or "\r" in trusted_comment:
        raise ValueError("the trusted comment must be one line")
    ed = _ed25519()
    key_id, seed = parse_secret_key(secret)
    key = ed.Ed25519PrivateKey.from_private_bytes(seed)
    sig = key.sign(hashlib.blake2b(data, digest_size=64).digest())
    global_sig = key.sign(sig + trusted_comment.encode("utf-8"))
    return (f"untrusted comment: {untrusted_comment}\n"
            f"{base64.b64encode(b'ED' + key_id + sig).decode()}\n"
            f"trusted comment: {trusted_comment}\n"
            f"{base64.b64encode(global_sig).decode()}\n")


def verify(data: bytes, signature: str, public_key: str) -> str:
    """Check ``data`` against a ``.minisig`` text with the given public key; returns the trusted
    comment (verified). Raises SignatureError for anything that doesn't verify."""
    from cryptography.exceptions import InvalidSignature

    ed = _ed25519()
    key_id, pub = parse_public_key(public_key)
    lines = signature.replace("\r\n", "\n").split("\n")
    if len(lines) < 4 or not lines[0].startswith("untrusted comment:") or not lines[2].startswith("trusted comment: "):
        raise SignatureError("malformed signature file")
    raw = _b64(lines[1])
    if len(raw) != 74:
        raise SignatureError("malformed signature")
    alg, sig_key_id, sig = raw[:2], raw[2:10], raw[10:]
    if sig_key_id != key_id:
        raise SignatureError(f"signed with another key ({sig_key_id[::-1].hex()}, expected {key_id[::-1].hex()})")
    if alg == b"ED":
        message = hashlib.blake2b(data, digest_size=64).digest()
    elif alg == b"Ed":  # minisign's legacy mode: the whole file is signed
        message = data
    else:
        raise SignatureError("unknown signature algorithm")
    trusted = lines[2][len("trusted comment: "):]
    global_sig = _b64(lines[3])
    key = ed.Ed25519PublicKey.from_public_bytes(pub)
    try:
        key.verify(sig, message)
    except InvalidSignature:
        raise SignatureError("the file doesn't match its signature") from None
    try:
        key.verify(global_sig, sig + trusted.encode("utf-8"))
    except InvalidSignature:
        raise SignatureError("the trusted comment doesn't match its signature") from None
    return trusted
