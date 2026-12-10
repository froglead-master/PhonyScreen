"""Which kinds of input this PC has: a mouse, a Precision Touchpad, a touchscreen (Settings > Shortcuts shows
those by default; owner 2026-12-10).

Raw Input's device list names every HID collection. A touchpad is a digitizer "touch pad" (0x0D / 0x05); a
touchscreen shows in ``GetSystemMetrics(SM_DIGITIZER)``. A touchpad also has a mouse collection (its pointer), and
so may a touchscreen: a mouse counts only if it isn't part of one of them (same device, another collection).
Virtual devices (``\\\\?\\Microsoft HID RID``, ``\\\\?\\Root#RDP_MOU``, the virtual HID framework) don't count.
Measured on the owner's Surface (2026-12-10): touchpad MSHW0238 (its mouse is MSHW0238&Col05), touchscreen
MSHW0468, SM_DIGITIZER 0xC1, and a virtual touch pad "Microsoft HID RID\\000D_0005".
"""

from __future__ import annotations

import contextlib
import ctypes
import logging
import sys
from ctypes import wintypes as wt
from typing import Iterable

logger = logging.getLogger(__name__)

MOUSE, TOUCHPAD, TOUCH = "dev_mouse", "dev_touchpad", "dev_touch"  # the Shortcuts filters' names
RIM_TYPEMOUSE, RIM_TYPEHID = 0, 2
RIDI_DEVICENAME, RIDI_DEVICEINFO = 0x20000007, 0x2000000B
SM_DIGITIZER = 94
NID_INTEGRATED_TOUCH, NID_EXTERNAL_TOUCH, NID_READY = 0x01, 0x02, 0x80


def parent(name: str) -> str:
    r"""The device a HID collection belongs to: ``\\?\HID#MSHW0238&Col05#3&868ecb2&0&0004#{...}`` ->
    ``MSHW0238#3&868ecb2&0`` (the collection number and its index dropped)."""
    parts = name.split("#")
    if len(parts) < 3:
        return name.lower()
    hwid = "&".join(p for p in parts[1].split("&") if not p.lower().startswith("col"))
    return f"{hwid}#{parts[2].rsplit('&', 1)[0]}".lower()


def real(name: str) -> bool:
    """A device of its own, not one Windows or a remote session makes up."""
    n = name.lower()
    return n.startswith("\\\\?\\hid#") and "_vhf" not in n and "hid_device_system_vhf" not in n


def classify(devices: Iterable[tuple[int, str, int, int]], digitizer: int) -> tuple[str, ...]:
    """``devices``: (type, name, HID usage page, HID usage) from Raw Input; ``digitizer``: SM_DIGITIZER.
    The kinds of input found, in the Shortcuts order."""
    devices = list(devices)
    pads = {parent(n) for t, n, page, usage in devices if t == RIM_TYPEHID and page == 0x0D and usage == 0x05 and real(n)}
    screens = {parent(n) for t, n, page, usage in devices if t == RIM_TYPEHID and page == 0x0D and usage == 0x04}
    mice = [n for t, n, _, _ in devices if t == RIM_TYPEMOUSE and real(n) and parent(n) not in pads | screens]
    touch = bool(digitizer & (NID_INTEGRATED_TOUCH | NID_EXTERNAL_TOUCH)) and bool(digitizer & NID_READY)
    return tuple(k for k, on in ((MOUSE, bool(mice)), (TOUCHPAD, bool(pads)), (TOUCH, touch)) if on)


def _list_devices() -> list[tuple[int, str, int, int]]:
    class RAWINPUTDEVICELIST(ctypes.Structure):
        _fields_ = [("hDevice", wt.HANDLE), ("dwType", wt.DWORD)]

    class HIDI(ctypes.Structure):
        _fields_ = [("dwVendorId", wt.DWORD), ("dwProductId", wt.DWORD), ("dwVersionNumber", wt.DWORD),
                    ("usUsagePage", wt.USHORT), ("usUsage", wt.USHORT)]

    class INFO(ctypes.Union):
        _fields_ = [("hid", HIDI), ("pad", wt.DWORD * 6)]  # (the mouse and keyboard members are no larger)

    class RID_DEVICE_INFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("dwType", wt.DWORD), ("u", INFO)]

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetRawInputDeviceList.argtypes = [ctypes.POINTER(RAWINPUTDEVICELIST), ctypes.POINTER(wt.UINT), wt.UINT]
    user32.GetRawInputDeviceList.restype = wt.UINT
    user32.GetRawInputDeviceInfoW.argtypes = [wt.HANDLE, wt.UINT, ctypes.c_void_p, ctypes.POINTER(wt.UINT)]
    user32.GetRawInputDeviceInfoW.restype = wt.UINT
    n = wt.UINT(0)
    if user32.GetRawInputDeviceList(None, ctypes.byref(n), ctypes.sizeof(RAWINPUTDEVICELIST)) != 0:
        return []
    arr = (RAWINPUTDEVICELIST * (n.value + 8))()  # room for a device plugged in meanwhile
    n = wt.UINT(len(arr))
    got = user32.GetRawInputDeviceList(arr, ctypes.byref(n), ctypes.sizeof(RAWINPUTDEVICELIST))
    if got == 0xFFFFFFFF:
        return []
    out = []
    for d in arr[:got]:
        size = wt.UINT(0)
        user32.GetRawInputDeviceInfoW(d.hDevice, RIDI_DEVICENAME, None, ctypes.byref(size))
        buf = ctypes.create_unicode_buffer(size.value + 1)
        if user32.GetRawInputDeviceInfoW(d.hDevice, RIDI_DEVICENAME, buf, ctypes.byref(size)) == 0xFFFFFFFF:
            continue
        info = RID_DEVICE_INFO()
        info.cbSize = ctypes.sizeof(info)
        size = wt.UINT(ctypes.sizeof(info))
        page = usage = 0
        if d.dwType == RIM_TYPEHID and user32.GetRawInputDeviceInfoW(
                d.hDevice, RIDI_DEVICEINFO, ctypes.byref(info), ctypes.byref(size)) != 0xFFFFFFFF:
            page, usage = info.u.hid.usUsagePage, info.u.hid.usUsage
        out.append((int(d.dwType), buf.value, int(page), int(usage)))
    return out


def detect() -> tuple[str, ...]:
    """The kinds of input this PC has now; () if it can't tell (not Windows, or an error)."""
    if sys.platform != "win32":
        return ()
    with contextlib.suppress(Exception):
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        user32.GetSystemMetrics.restype = ctypes.c_int
        return classify(_list_devices(), user32.GetSystemMetrics(SM_DIGITIZER))
    logger.debug("couldn't list the input devices", exc_info=True)
    return ()
