"""A made-up Apple service with a made-up iPhone on its cable, for setup's tests (0.9.1). It speaks usbmuxd's and lockdown's own
protocol on a local port, so pymobiledevice3's real code asks, pairs and saves; nothing reaches an iPhone, Apple's service or its
Lockdown folder. What it answers is set on the object, also while a test runs."""

import plistlib
import socket
import struct
import threading
import time

UDID = "00000000-MADEUPIPHONE0001"


class FakeIPhone:
    def __init__(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048).public_key()
        self.public_key = key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.PKCS1)
        self.values = {"DeviceName": "Test iPhone", "ProductVersion": "27.3", "ProductType": "iPhone18,3", "BuildVersion": "24C69",
                       "UniqueDeviceID": UDID, "DeviceClass": "iPhone", "DevicePublicKey": self.public_key, "WiFiAddress": "00:00:00:00:00:01"}
        self.plugged = 1  # the number of this plugging-in; 0 = off the cable
        self.trusts = None  # the HostCertificate the iPhone takes
        self.trust_answer = "PairingDialogResponsePending"  # what it says to Pair: "" = trusted
        self.locked = False
        self.silent = set()  # requests it never answers
        self.hang_up = set()  # requests it ends the connection at
        self.cuts = 0  # ends the connection at this many Pairs, then no more (pymobiledevice3 tries each one twice)
        self.cut_after = 0.0  # ... each this long after it came
        self.connections = 0  # to the iPhone
        self.stored = None  # Apple's service: the pairing it has (a plist's bytes)
        self.save_answer = 0  # what it answers to SavePairRecord; 0 = saved
        self.saves = True  # False: says "saved" and keeps the old one
        self.developer_mode = False
        self.errors = {}  # request or key -> lockdown's error
        self.wifi = False
        self.written = []  # whose pairing Apple's service was told to save or delete
        self.asked = []  # every Pair that reached the iPhone
        self.requests = []
        self.dead = False  # the service takes connections and says nothing
        self.resets = False  # the service cuts every connection (ConnectionResetError on the other side)
        self.read_answer = None  # what it answers to ReadPairRecord instead: a number, or "quiet"
        self._socks = []
        self._server = socket.create_server(("127.0.0.1", 0))
        self.address = "127.0.0.1:%d" % self._server.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def close(self):
        for s in (self._server, *self._socks):
            try:
                s.close()
            except OSError:
                pass

    def pull(self):
        """The cable comes out: open connections to the iPhone break."""
        self.plugged = 0
        for s in self._socks:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def plug(self, n):
        self.plugged = n

    # -- Apple's service --
    def _serve(self):
        while True:
            try:
                s, _ = self._server.accept()
            except OSError:
                return
            self._socks.append(s)
            threading.Thread(target=self._client, args=(s,), daemon=True).start()

    @staticmethod
    def _exactly(s, n):
        data = b""
        while len(data) < n:
            got = s.recv(n - len(data))
            if not got:
                raise OSError
            data += got
        return data

    def _client(self, s):
        try:
            while True:
                size, version, kind, tag = struct.unpack("<4I", self._exactly(s, 16))
                msg = plistlib.loads(self._exactly(s, size - 16))
                if self.resets:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("hh", 1, 0))
                    return
                if self.dead or (msg["MessageType"] == "ReadPairRecord" and self.read_answer == "quiet"):
                    continue
                out = self._apple(msg)
                raw = plistlib.dumps(out)
                s.sendall(struct.pack("<4I", 16 + len(raw), version, kind, tag) + raw)
                if msg["MessageType"] == "Connect" and out["Number"] == 0:
                    self._lockdown(s)
                    return
        except (OSError, struct.error):
            pass
        finally:
            s.close()

    def _apple(self, msg):
        kind, result = msg["MessageType"], lambda n: {"MessageType": "Result", "Number": n}
        if kind == "ReadBUID":
            return {"BUID": "MADE-UP-BUID"}
        if kind == "ListDevices":
            return {"DeviceList": [{"MessageType": "Attached", "DeviceID": self.plugged,
                                    "Properties": {"SerialNumber": UDID, "ConnectionType": "USB"}}] if self.plugged else []}
        if kind == "ReadPairRecord" and self.read_answer is not None:
            return result(self.read_answer)
        if kind == "ReadPairRecord":
            return {"PairRecordData": self.stored} if self.stored else result(2)
        if kind in ("SavePairRecord", "DeletePairRecord"):
            self.written.append((kind, msg["PairRecordID"]))
        if kind == "SavePairRecord":
            if self.save_answer == 0 and self.saves:
                self.stored = msg["PairRecordData"]
            return result(self.save_answer)
        return result(0 if self.plugged else 2)

    # -- the iPhone --
    def _lockdown(self, s):
        self.connections += 1
        here = {}  # paired over this very connection: the other side uses that pairing from now on
        while True:
            msg = plistlib.loads(self._exactly(s, struct.unpack(">I", self._exactly(s, 4))[0]))
            what = msg["Request"]
            self.requests.append((what, msg.get("Key")))
            if {what, msg.get("Key")} & self.silent:
                self._exactly(s, 1)  # (until the other side gives up)
            if what == "Pair" and self.cuts:
                time.sleep(self.cut_after)
                self.cuts -= 1
                raise OSError
            if {what, msg.get("Key")} & self.hang_up:
                raise OSError
            raw = plistlib.dumps({"Request": what, **self._answer(what, msg, here)})
            s.sendall(struct.pack(">I", len(raw)) + raw)

    def _answer(self, what, msg, here):
        error = self.errors.get(what) or self.errors.get(msg.get("Key"))
        if error:
            return {"Error": error}
        if what == "QueryType":
            return {"Type": "com.apple.mobile.lockdown"}
        if what == "StartSession":
            if self.locked:
                return {"Error": "PasswordProtected"}
            # which pairing the other side uses shows only in TLS: pymobiledevice3 takes the service's first, then its own copy
            theirs = plistlib.loads(self.stored).get("HostCertificate") if self.stored else self.own_copy()
            ok = self.trusts is not None and self.trusts == here.get("certificate", theirs)
            return {"SessionID": "S", "EnableSessionSSL": False} if ok else {"Error": "InvalidHostID"}
        if what == "Pair":
            self.asked.append(msg["PairRecord"]["HostCertificate"])
            if self.trust_answer:
                return {"Error": self.trust_answer}
            self.trusts = here["certificate"] = msg["PairRecord"]["HostCertificate"]
            return {"EscrowBag": b"made up"}
        if what == "GetValue":
            if msg.get("Domain") == "com.apple.security.mac.amfi":
                return {"Value": self.developer_mode}
            if msg.get("Key") == "EnableWifiConnections":
                return {"Value": self.wifi}
            return {"Value": self.values.get(msg["Key"]) if msg.get("Key") else self.values}
        if what == "SetValue":
            self.wifi = msg["Value"]
            return {}
        return {"Error": "InvalidService"}

    own_copy = staticmethod(lambda: None)  # the HostCertificate in pymobiledevice3's own folder (see the fixture)


def install(monkeypatch, tmp_path):
    """Everything setup asks goes to a new made-up iPhone; both places for pairing files are in ``tmp_path``."""
    from pymobiledevice3 import lockdown, pair_records

    phone = FakeIPhone()
    own, apples = tmp_path / "own", tmp_path / "apples"
    own.mkdir(), apples.mkdir()
    monkeypatch.setenv("USBMUXD_SOCKET_ADDRESS", phone.address)
    monkeypatch.setattr(lockdown, "create_pairing_records_cache_folder", lambda folder=None: own)
    monkeypatch.setattr(type(pair_records.OSUTILS), "pair_record_path", property(lambda self: apples))

    def own_copy():
        f = own / f"{UDID}.plist"
        return plistlib.loads(f.read_bytes()).get("HostCertificate") if f.exists() else None

    phone.own_copy, phone.own_folder = own_copy, own
    return phone


def old_pairing(host_certificate=b"old certificate"):
    """A pairing record from before: complete, but the iPhone doesn't know it (any more)."""
    return plistlib.dumps({"HostID": "OLD-HOST", "SystemBUID": "MADE-UP-BUID", "HostCertificate": host_certificate, "HostPrivateKey": b"old key",
                           "DeviceCertificate": b"x", "RootCertificate": b"x", "WiFiMACAddress": "00:00:00:00:00:01"})
