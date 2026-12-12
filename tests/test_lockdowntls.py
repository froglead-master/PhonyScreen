"""Network lockdown connections check the paired iPhone's certificate (lockdowntls.py; security report
2026-12-11). A local TLS server plays the phone, or a device posing as it; pymobiledevice3's own
``validate_pairing`` / ``start_lockdown_service`` / ``ServiceConnection`` do the connecting."""

import asyncio
import datetime
import ssl

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from phonyscreen import lockdowntls

lockdowntls.install()

from pymobiledevice3 import lockdown as ld  # noqa: E402
from pymobiledevice3.service_connection import ServiceConnection  # noqa: E402

UDID = "00008150-001A2B3C4D5E6F70"


def _key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _cert(subject_key, name, issuer_key=None, issuer_name=None):
    now = datetime.datetime.now(datetime.timezone.utc)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_name or name)])
    return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
            .public_key(subject_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=3650))
            .sign(issuer_key or subject_key, hashes.SHA256()))


def _pem(cert):
    return cert.public_bytes(serialization.Encoding.PEM)


def _key_pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                             serialization.NoEncryption())


@pytest.fixture(scope="module")
def pki():
    """A pairing as pymobiledevice3 makes it (root -> host and device certificates), plus an impostor."""
    root_key, host_key, device_key, other_key = _key(), _key(), _key(), _key()
    root = _cert(root_key, "Root")
    host = _cert(host_key, "Host", root_key, "Root")
    device = _cert(device_key, "Device", root_key, "Root")
    # posing as the phone: a certificate with the same name and issuer, but not the pair record's
    impostor = _cert(other_key, "Device", other_key, "Root")
    record = {"HostID": "HOST", "SystemBUID": "BUID", "HostCertificate": _pem(host), "HostPrivateKey": _key_pem(host_key),
              "DeviceCertificate": _pem(device), "RootCertificate": _pem(root)}
    return {"record": record, "device": (device, device_key), "impostor": (impostor, other_key)}


def _server_context(tmp_path, cert, key, name):
    path = tmp_path / f"{name}.pem"
    path.write_bytes(_pem(cert) + _key_pem(key))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(path)
    return ctx


async def _tls_server(ctx, upgrade_later=False):
    """A phone's port: TLS from the first byte (a service), or upgraded in place (lockdown's StartSession)."""

    async def handle(reader, writer):
        try:
            if upgrade_later:
                await writer.start_tls(ctx)
            await reader.read(1)  # hold the connection until the client goes
        except Exception:
            pass
        finally:
            writer.close()

    if upgrade_later:
        server = await asyncio.start_server(handle, "127.0.0.1", 0)
    else:
        server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=ctx)
    return server, server.sockets[0].getsockname()[1]


def _client(service, record, port):
    client = ld.TcpLockdownClient(service, "HOST", identifier="127.0.0.1", system_buid="BUID", pair_record=record,
                                  port=port, hostname="127.0.0.1")
    client.all_values = {"ProductVersion": "27.2", "DeviceClass": "iPhone", "UniqueDeviceID": UDID}

    async def request(name, options=None, **kw):
        assert name == "StartSession"
        return {"SessionID": "S", "EnableSessionSSL": True}

    async def get_value(*a, **k):
        return {"UniqueDeviceID": UDID}

    async def attributes(name, include_escrow_bag=False):
        return {"Port": port, "EnableServiceSSL": True}

    client._request, client.get_value, client.get_service_connection_attributes = request, get_value, attributes
    return client


@pytest.mark.parametrize("who", ["device", "impostor"])
def test_session_tls_needs_the_paired_phones_certificate(pki, tmp_path, who, caplog):
    async def run():
        ctx = _server_context(tmp_path, *pki[who], who)
        server, port = await _tls_server(ctx, upgrade_later=True)
        async with server:
            service = await ServiceConnection.create_using_tcp("127.0.0.1", port)
            client = _client(service, dict(pki["record"]), port)
            try:
                return await client.validate_pairing(), client
            finally:
                await service.close()

    if who == "device":
        ok, client = asyncio.run(run())
        assert ok and client.paired
    else:
        with pytest.raises(Exception, match="isn't the paired iPhone"):
            asyncio.run(run())
        assert "isn't the paired iPhone's" in caplog.text


@pytest.mark.parametrize("who", ["device", "impostor"])
def test_service_tls_needs_the_paired_phones_certificate(pki, tmp_path, who):
    async def run():
        ctx = _server_context(tmp_path, *pki[who], who)
        server, port = await _tls_server(ctx)
        async with server:
            client = _client(None, dict(pki["record"]), port)
            client.paired = True
            service = await client.start_lockdown_service("com.apple.internal.devicecompute.CoreDeviceProxy")
            verified = lockdowntls.is_verified(service.writer)
            await service.close()
            return verified

    if who == "device":
        assert asyncio.run(run())
    else:
        with pytest.raises(Exception) as e:
            asyncio.run(run())
        assert isinstance(e.value, lockdowntls.NotThePairedPhone) or isinstance(
            e.value.__cause__, lockdowntls.NotThePairedPhone)


def test_a_session_without_tls_is_refused(pki, tmp_path):
    async def run():
        reader_server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)  # plain TCP, no TLS
        port = reader_server.sockets[0].getsockname()[1]
        async with reader_server:
            service = await ServiceConnection.create_using_tcp("127.0.0.1", port)
            client = _client(service, dict(pki["record"]), port)

            async def no_ssl(name, options=None, **kw):
                return {"SessionID": "S", "EnableSessionSSL": False}

            client._request = no_ssl
            try:
                await client.validate_pairing()
            finally:
                await service.close()

    with pytest.raises(Exception, match="didn't prove it is the paired iPhone"):
        asyncio.run(run())


def test_a_pair_record_without_the_phones_certificate_is_refused(pki):
    record = {k: v for k, v in pki["record"].items() if k != "DeviceCertificate"}
    client = _client(None, record, 1)
    with pytest.raises(Exception, match="no DeviceCertificate"):
        with client.ssl_file():
            pass


def test_usb_connections_are_left_alone(pki):
    """Only network clients get the check: usbmuxd is local."""
    client = ld.UsbmuxLockdownClient.__new__(ld.UsbmuxLockdownClient)
    client.pair_record = dict(pki["record"])
    with client.ssl_file() as f:
        ctx = ld.create_ssl_context(f)
    assert ctx.sslobject_class is None or not issubclass(ctx.sslobject_class, lockdowntls._Check)


def test_check_peer():
    lockdowntls.check_peer(b"abc", b"abc")
    with pytest.raises(lockdowntls.NotThePairedPhone):
        lockdowntls.check_peer(b"abd", b"abc")
    with pytest.raises(lockdowntls.NotThePairedPhone):
        lockdowntls.check_peer(None, b"abc")
    assert isinstance(lockdowntls.NotThePairedPhone("x"), ssl.SSLError)


def test_a_network_service_without_tls_is_logged(pki, caplog):
    async def run():
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            client = _client(None, dict(pki["record"]), port + 1)

            async def attributes(name, include_escrow_bag=False):
                return {"Port": port}

            client.get_service_connection_attributes = attributes
            client.paired = True
            service = await client.start_lockdown_service("com.apple.mobile.heartbeat")
            await service.close()

    asyncio.run(run())
    assert "without TLS" in caplog.text
