"""Windows doesn't let us connect to the tunnel: a VPN, proxy or firewall on this PC (0.9.2, #393).

The tunnel to the iPhone has only an IPv6 address, over USB too. sing-box (v2rayN's TUN mode, with its default settings) adds a
Windows filter that blocks IPv6 for every other program; other VPNs, proxies and firewalls can do the same. The tunnel itself comes
up (it's made over the cable or IPv4), then Windows refuses the first connection to its address.

Only that connection counts. The same error numbers from a file, from the Tunnel service's pipe or from the search on Wi-Fi mean
something else, and a VPN that's on may have nothing to do with it: so nothing here looks for one to decide, it's only noted in the
log. Which of the two numbers a blocked connection gives isn't confirmed on an affected PC yet: every failed connection to the
tunnel's address leaves its number in the log. Never the address, never an adapter's name (ours holds the iPhone's number)."""

from __future__ import annotations

import asyncio
import ctypes
import logging
import struct
import sys
import time
from typing import Any, Optional

from phonyscreen import logwords

logger = logging.getLogger("phonyscreen.tunnelblock")

NUMBERS = (10013, 5)  # "access denied": WSAEACCES, and the same from a connection that Windows finishes later (asyncio's)
VPN_TYPES = (23, 53, 131)  # PPP, virtual (Wintun, WireGuard, sing-box, ...), tunnel: Windows' interface types


class TunnelBlockedError(OSError):
    """Windows refused the connection to the tunnel's own address."""


def refused(e: BaseException) -> Optional[int]:
    """The number Windows refused a connection with, or None (any other error)."""
    number = getattr(e, "winerror", None)
    return number if number in NUMBERS else None


def _internet_adapter_type() -> Optional[int]:
    """The type of the adapter that internet traffic leaves by. Asks Windows' routing table: nothing is sent."""
    if sys.platform != "win32":
        return None
    ip = ctypes.WinDLL("iphlpapi")
    index = ctypes.c_ulong()
    anywhere = struct.pack("<HH4s8s", 2, 0, bytes([1, 1, 1, 1]), b"")  # SOCKADDR_IN
    if ip.GetBestInterfaceEx(anywhere, ctypes.byref(index)):
        return None
    row = ctypes.create_string_buffer(1352)  # MIB_IF_ROW2: InterfaceIndex at 8, Type at 1128
    struct.pack_into("<I", row, 8, index.value)
    if ip.GetIfEntry2(row):
        return None
    return struct.unpack_from("<I", row, 1128)[0]


def internet_over_vpn() -> str:
    """For the log: "yes" / "no" with the adapter's type, or "unknown"."""
    try:
        kind = _internet_adapter_type()
    except Exception:  # noqa: BLE001 - only a note in the log
        kind = None
    return "unknown" if kind is None else f"{'yes' if kind in VPN_TYPES else 'no'} (type {kind})"


async def connect(rsd: Any, seconds: float) -> None:
    """``rsd.connect()`` to the tunnel's address, at most ``seconds``. ``TunnelBlockedError`` when Windows refuses it. Only the
    connection itself is looked at, not all of ``rsd.connect()``: that also reads files, which can say "access denied" too."""
    reached = False
    service = getattr(rsd, "service", None)
    dial = getattr(service, "_open_connection", None)

    async def watched(*args: Any, **kwargs: Any) -> Any:
        nonlocal reached
        try:
            result = await dial(*args, **kwargs)
        except OSError as e:
            number = refused(e)
            if number is None:
                raise
            logger.warning("Windows blocked the connection to the tunnel (%d); internet traffic goes through a VPN or proxy adapter: %s",
                           number, internet_over_vpn())
            raise TunnelBlockedError(f"Windows blocked the connection to the tunnel ({number})") from e
        reached = True
        return result

    if dial is not None:
        service._open_connection = watched
    t0 = time.perf_counter()
    try:
        await asyncio.wait_for(rsd.connect(), seconds)
    except TunnelBlockedError:
        raise
    except Exception as e:
        logger.warning("connecting to the tunnel: %s after %.1f s: %s", "its address answered, but it failed" if reached
                       else "its address didn't answer", time.perf_counter() - t0, logwords.error(e))
        raise
