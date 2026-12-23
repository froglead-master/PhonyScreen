"""The log says why notifications didn't connect (owner 2026-12-23): on that day they failed for 38 minutes, and one line stood
for "the iPhone didn't answer" and "it answered without offering them". Never a name or an address in it."""

import asyncio
import logging
import sys
import time
import types

import pytest

from phonyscreen import ancs

NAME, ADDRESS = "Mira's iPhone 17", "a1:b2:c3:d4:e5:f6"


def windows(monkeypatch, devices):
    """Windows' Bluetooth: (name, status of the answer or None = can't be opened, its services)."""
    closed = []

    class Device:
        def __init__(self, n):
            self.n = n

        async def get_gatt_services_for_uuid_async(self, _uuid, _mode):
            _name, status, services = devices[self.n]
            return types.SimpleNamespace(status=status, services=services)

        def close(self):
            closed.append(self.n)

    class LE:
        @staticmethod
        def get_device_selector_from_pairing_state(_paired):
            return ""

        @staticmethod
        async def from_id_async(ident):
            n = int(ident.partition("#")[2])
            return None if devices[n][1] is None else Device(n)

    class Info:
        @staticmethod
        async def find_all_async_aqs_filter(_sel):
            return [types.SimpleNamespace(name=d[0], id=f"BluetoothLE-{ADDRESS}#{n}") for n, d in enumerate(devices)]

    bt = types.SimpleNamespace(BluetoothAdapter=None, BluetoothCacheMode=types.SimpleNamespace(UNCACHED=1), BluetoothLEDevice=LE,
                               BluetoothConnectionStatus=None)
    monkeypatch.setitem(sys.modules, "winrt.windows.devices.bluetooth", bt)
    names = ("GattClientCharacteristicConfigurationDescriptorValue", "GattCommunicationStatus", "GattSession",
             "GattSessionStatus", "GattSharingMode")  # (imported before the phone is looked for)
    monkeypatch.setitem(sys.modules, "winrt.windows.devices.bluetooth.genericattributeprofile",
                        types.SimpleNamespace(**dict.fromkeys(names)))
    monkeypatch.setitem(sys.modules, "winrt.windows.storage.streams", types.SimpleNamespace(DataReader=None))
    monkeypatch.setitem(sys.modules, "winrt.windows.devices.enumeration", types.SimpleNamespace(DeviceInformation=Info))
    return closed


@pytest.mark.parametrize("status, said", [(1, "didn't answer"), (0, "answered without it"), (2, "answered with an error"),
                                          (3, "Windows refused access"), (None, "couldn't be opened"),
                                          (9, "no answer known")])
def test_each_reason_has_its_words(monkeypatch, status, said):
    closed = windows(monkeypatch, [(NAME, status, [])])
    with pytest.raises(ancs.NotReady) as e:
        asyncio.run(ancs.find_phone())
    assert str(e.value) == f"no paired device offers ANCS (iPhone: {said})"
    assert e.value.status == "no notifications shared"  # what Settings and setup go by
    assert closed == ([] if status is None else [0])


def test_several_devices_by_kind_and_a_renamed_iphone(monkeypatch):
    windows(monkeypatch, [("Desk keyboard", 0, []), ("Mira", 1, [])])
    with pytest.raises(ancs.NotReady) as e:
        asyncio.run(ancs.find_phone("mira"))
    assert str(e.value) == "no paired device offers ANCS (iPhone: didn't answer, other device: answered without it)"


def test_the_one_that_offers_them_is_taken_as_before(monkeypatch):
    windows(monkeypatch, [("Desk keyboard", 0, []), (NAME, 0, ["the service"])])
    dev, service = asyncio.run(ancs.find_phone())
    assert (dev.n, service) == (1, "the service")


def test_the_log_line_has_no_name_or_address(monkeypatch, caplog):
    windows(monkeypatch, [(NAME, 1, [])])
    said = []
    link = ancs.AncsLink(lambda kind, value: said.append(value), phone_name=NAME)
    with caplog.at_level(logging.DEBUG):
        link.start()
        end = time.monotonic() + 10
        while "session ended" not in caplog.text and time.monotonic() < end:
            time.sleep(0.01)
        link.stop()
    assert "Bluetooth session ended: NotReady: no paired device offers ANCS (iPhone: didn't answer)" in caplog.text
    assert "no notifications shared" in said
    assert "Mira" not in caplog.text and ADDRESS not in caplog.text
