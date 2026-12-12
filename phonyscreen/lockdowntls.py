"""Check over the network that the device answering is really the paired iPhone (security report 2026-12-11).

pymobiledevice3 (``service_connection.create_ssl_context``) makes lockdown's TLS with ``CERT_NONE``: it
proves this PC to the phone, but never the phone to this PC. Over Wi-Fi (``create_using_mobdev2``, the
Wi-Fi tunnel helper, ``discovery.is_my_phone``) a device on the network that answers on port 62078 could
pose as the phone (worst case: a fake mirror catching the passcode typed on the keypad), and the UDID it
reports is its own word.

The pair record holds the phone's certificate (``DeviceCertificate``, made by this PC when it paired), and
the phone shows exactly that certificate in its TLS handshakes, proving it holds the matching key. So for
every TLS handshake of a network lockdown client (``TcpLockdownClient``: the session and each service it
starts) the handshake fails unless the peer's certificate is that one: the context pymobiledevice3 makes
gets an ``SSLObject`` / ``SSLSocket`` class whose ``do_handshake`` compares the two (``_Check``). A session
that a network peer leaves without TLS (StartSession's ``EnableSessionSSL`` false) is refused too.

USB (usbmuxd) and the tunnel's own RemoteXPC lockdown are left as they are. pymobiledevice3 is pinned
(11.61.1) and patched at run time like ``phoneclip``; ``install`` is idempotent. The launcher installs it
in every process, the ``pmd3`` helpers (the Wi-Fi tunnel) included. Never log a certificate or key: only
the short fingerprints of the certificates, which are public.
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import logging
import ssl
from typing import Any, Optional

logger = logging.getLogger(__name__)

# The certificate the peer must show, and the client's list of refusals, while pymobiledevice3 builds a TLS
# context for a network lockdown client (set around ``LockdownClient.ssl_file``, read by ``create_ssl_context``)
_EXPECTED: contextvars.ContextVar[Optional[tuple[bytes, list]]] = contextvars.ContextVar(
    "phonyscreen_expected_cert", default=None)
_INSTALLED = {"done": False}


class NotThePairedPhone(ssl.SSLCertVerificationError):
    """The device on the network didn't show the paired iPhone's certificate (an ``ssl.SSLError``, so the
    handshake fails the way any TLS failure does)."""


def fingerprint(der: bytes) -> str:
    return hashlib.sha256(der).hexdigest()[:16]


def expected_certificate(pair_record: Optional[dict]) -> bytes:
    """The DER of the pair record's ``DeviceCertificate`` (``ValueError`` if it has none)."""
    pem = (pair_record or {}).get("DeviceCertificate")
    if not pem:
        raise ValueError("the pair record has no DeviceCertificate")
    if isinstance(pem, bytes):
        pem = pem.decode("ascii")
    return ssl.PEM_cert_to_DER_cert(pem.strip())


def check_peer(peer: Optional[bytes], expected: bytes) -> None:
    """Raise ``NotThePairedPhone`` unless ``peer`` (DER) is the expected certificate."""
    if peer != expected:
        got = fingerprint(peer) if peer else "none"
        logger.warning("refused a network device: its certificate (%s) isn't the paired iPhone's (%s)",
                       got, fingerprint(expected))
        raise NotThePairedPhone("the device on the network isn't the paired iPhone (its certificate doesn't match)")


class _Check:
    """Mixed into ssl.SSLObject / ssl.SSLSocket: the handshake ends with the certificate check."""

    _phonyscreen_expected: bytes = b""
    _phonyscreen_refused: list = []
    phonyscreen_verified = False

    def do_handshake(self, *args: Any) -> None:
        super().do_handshake(*args)  # type: ignore[misc]
        try:
            check_peer(self.getpeercert(binary_form=True), self._phonyscreen_expected)  # type: ignore[attr-defined]
        except NotThePairedPhone:
            self._phonyscreen_refused.append(True)
            raise
        self.phonyscreen_verified = True


def checking_context(context: ssl.SSLContext, expected: bytes, refused: Optional[list] = None) -> ssl.SSLContext:
    """``context`` with handshakes that only succeed with a peer showing ``expected`` (DER); each refusal
    is appended to ``refused``."""
    attrs = {"_phonyscreen_expected": expected, "_phonyscreen_refused": refused if refused is not None else []}
    context.sslobject_class = type("CheckedSSLObject", (_Check, ssl.SSLObject), attrs)  # type: ignore[assignment]
    context.sslsocket_class = type("CheckedSSLSocket", (_Check, ssl.SSLSocket), attrs)  # type: ignore[assignment]
    return context


def is_verified(writer: Any) -> bool:
    """Did this stream's TLS handshake pass the check?"""
    with contextlib.suppress(Exception):
        return bool(getattr(writer.get_extra_info("ssl_object"), "phonyscreen_verified", False))
    return False


def _refusals(client: Any) -> list:
    box = client.__dict__.get("_phonyscreen_refused")
    if box is None:
        box = client._phonyscreen_refused = []
    return box


def install() -> None:
    from pymobiledevice3 import lockdown as ld
    from pymobiledevice3.exceptions import PyMobileDevice3Exception

    if _INSTALLED["done"]:
        return
    _INSTALLED["done"] = True

    class PhoneNotVerified(PyMobileDevice3Exception):
        pass

    original_context = ld.create_ssl_context
    original_ssl_file = ld.LockdownClient.ssl_file
    original_validate = ld.LockdownClient.validate_pairing

    def create_ssl_context(*args: Any, **kwargs: Any) -> ssl.SSLContext:
        context = original_context(*args, **kwargs)
        expected = _EXPECTED.get()
        return checking_context(context, *expected) if expected is not None else context

    @contextlib.contextmanager
    def ssl_file(self: Any):  # type: ignore[no-untyped-def]
        token = None
        if isinstance(self, ld.TcpLockdownClient) and self.pair_record is not None:
            try:
                expected = expected_certificate(self.pair_record)
            except ValueError:
                logger.warning("refused a network device: the pair record has no certificate to check it with")
                raise PhoneNotVerified("the pair record has no DeviceCertificate to check the device with") from None
            token = _EXPECTED.set((expected, _refusals(self)))
        try:
            with original_ssl_file(self) as f:
                yield f
        finally:
            if token is not None:
                _EXPECTED.reset(token)

    async def validate_pairing(self: Any) -> bool:
        refused = _refusals(self)
        refused.clear()
        ok = await original_validate(self)
        if refused:
            # pymobiledevice3 takes a failed handshake for a pair record the device turned down (and
            # reconnects): close that new connection to the impostor and say what it was
            self.paired = False
            with contextlib.suppress(Exception):
                await self.service.close()
            raise PhoneNotVerified("the device on the network isn't the paired iPhone (its certificate doesn't match)")
        if ok and isinstance(self, ld.TcpLockdownClient) and not is_verified(self.service.writer):
            # a real iPhone always turns the session's TLS on; a peer that doesn't is never trusted
            logger.warning("refused a network device: it started a lockdown session without TLS")
            self.paired = False
            with contextlib.suppress(Exception):
                await self.service.close()
            raise PhoneNotVerified("the device on the network didn't prove it is the paired iPhone")
        return ok

    original_service = ld.TcpLockdownClient.create_service_connection

    async def create_service_connection(self: Any, port: int, ssl_context: Optional[ssl.SSLContext] = None,
                                        strip_ssl: bool = False) -> Any:
        if port != self.port and (ssl_context is None or not issubclass(ssl_context.sslobject_class or object, _Check)):
            # lockdown's own port starts plain (StartSession upgrades it); a service the phone opens without
            # TLS can't be checked
            logger.warning("a network service on port %d without TLS: the phone can't be checked on it", port)
        return await original_service(self, port, ssl_context=ssl_context, strip_ssl=strip_ssl)

    ld.create_ssl_context = create_ssl_context
    ld.LockdownClient.ssl_file = ssl_file
    ld.LockdownClient.validate_pairing = validate_pairing
    ld.TcpLockdownClient.create_service_connection = create_service_connection
    logger.debug("network lockdown connections check the paired iPhone's certificate")
