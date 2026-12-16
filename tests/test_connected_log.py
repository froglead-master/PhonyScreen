"""The iPhone's model and iOS version in the log, once per connection ("connected: iPhone 17, iOS 27.3 (24C69)";
owner: it answers on the spot whether the iPhone has updated)."""
import asyncio
import logging
import threading

from pymobiledevice3.remote.remote_service_discovery import RemoteServiceDiscoveryService

from phonyscreen import config, mirror, models


def test_the_line():
    assert models.phone_line("iPhone18,3", "27.3", "24C69") == "iPhone 17, iOS 27.3 (24C69)"
    assert models.phone_line("iPhone99,9", "28.0", None) == "iPhone99,9, iOS 28.0"  # newer than the table
    assert models.phone_line(None, None, "24C69") == "iPhone (model not known), iOS version not known"  # never
    # the screen-size guess


class Rsd:
    def __init__(self, product_type="iPhone18,3", version="27.3", build="24C69"):
        self.product_type, self.product_version, self._build = product_type, version, build

    @property
    def product_build_version(self):
        if self._build is None:
            raise KeyError("BuildVersion")  # (pymobiledevice3 reads it from the handshake's properties)
        return self._build


def test_what_an_rsd_says():
    assert mirror.connected_phone(Rsd()) == "iPhone 17, iOS 27.3 (24C69)"
    assert mirror.connected_phone(Rsd(build=None)) == "iPhone 17, iOS 27.3"  # a part that can't be read
    assert mirror.connected_phone(object()) == "iPhone (model not known), iOS version not known"
    # pymobiledevice3's own class, before its handshake: its properties raise; never the log line's end
    unconnected = RemoteServiceDiscoveryService(("fd00::1", 1))
    assert "version not known" in mirror.connected_phone(unconnected)


def test_logged_once_per_connection(monkeypatch, caplog):
    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.05,))
    monkeypatch.setattr(config, "load_config", lambda: {})
    versions = iter(["27.2.1", "27.3"])  # the iPhone updated between the two connections

    class FakeRsd(Rsd):
        def __init__(self, addr):
            super().__init__(version=next(versions))

        async def connect(self):
            pass

        async def close(self):
            pass

    box: dict = {"status": ""}
    runs = []

    class FakeMirror:
        def __init__(self, rsd, target_h):
            self.lost, self._phone_muted = None, False
            runs.append(self)

        async def run(self):
            await asyncio.sleep(0.02)
            if len(runs) == 1:
                self.lost = "the phone stopped answering"  # dropped: connect again
            else:
                box["quit"] = True  # the window closes

    class Link:
        def open(self, set_status):
            return ("fd00::1", 1000)

        def close(self):
            pass

        def check(self):
            return None

    monkeypatch.setattr(mirror, "RemoteServiceDiscoveryService", FakeRsd)
    monkeypatch.setattr(mirror, "LeanMirror", FakeMirror)
    with caplog.at_level(logging.INFO, logger="phonyscreen.viewer"):
        t = threading.Thread(target=mirror.run_backend, args=(box, 900, threading.Event(), None, Link()),
                             daemon=True)
        t.start()
        t.join(10)
    assert not t.is_alive()
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("connected: ")]
    assert lines == ["connected: iPhone 17, iOS 27.2.1 (24C69)", "connected: iPhone 17, iOS 27.3 (24C69)"]
