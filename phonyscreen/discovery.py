"""Find the paired iPhone on the local network without Bonjour.

Bonjour/mDNS discovery is often blocked (routers, Windows firewall, network profiles). Instead:
1. try the last known address,
2. otherwise probe every address on the laptop's local /24 networks for the iPhone's
   lockdown port (62078), in parallel,
3. confirm each responder is *this* phone by connecting with its pair record
   (`create_using_mobdev2(host, udid)` only succeeds for the paired device with that UDID).
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
from typing import Any, Awaitable, Callable, Iterable, Optional

from phonyscreen.tunnelblock import refused

logger = logging.getLogger("phonyscreen.discovery")

LOCKDOWN_PORT = 62078
PROBE_TIMEOUT = 0.8
MAX_PARALLEL = 128
_blocked: list[str] = []  # addresses Windows didn't let the running scan try (a VPN or firewall): counted for the log, 0.9.2


def local_subnets() -> list[ipaddress.IPv4Network]:
    """The /24 networks around each private IPv4 address of this machine."""
    import ifaddr

    nets: list[ipaddress.IPv4Network] = []
    for adapter in ifaddr.get_adapters():
        for ip in adapter.ips:
            if not isinstance(ip.ip, str):
                continue  # IPv6 entries are tuples
            addr = ipaddress.IPv4Address(ip.ip)
            if not addr.is_private or addr.is_loopback or addr.is_link_local:
                continue
            prefix = max(24, ip.network_prefix or 24)  # never scan more than 254 hosts per adapter
            net = ipaddress.IPv4Network(f"{addr}/{prefix}", strict=False)
            if net not in nets:
                nets.append(net)
    return nets


async def port_open(host: str, port: int = LOCKDOWN_PORT, timeout: float = PROBE_TIMEOUT) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError) as e:
        if refused(e) is not None:
            _blocked.append(host)
        return False
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()
    return True


async def responders(hosts: Iterable[str]) -> list[str]:
    sem = asyncio.Semaphore(MAX_PARALLEL)

    async def probe(h: str) -> Optional[str]:
        async with sem:
            return h if await port_open(h) else None

    found = await asyncio.gather(*(probe(h) for h in hosts))
    return [h for h in found if h]


async def is_my_phone(host: str, udid: Optional[str]) -> Optional[str]:
    """Return the phone's UDID if ``host`` is a paired iPhone (and ``udid`` when one is given)."""
    from pymobiledevice3.lockdown import create_using_mobdev2

    try:
        lockdown = await asyncio.wait_for(create_using_mobdev2(hostname=host, udid=udid), 8)
    except Exception as e:
        logger.debug("%s is not the phone: %s", host, e)
        return None
    try:
        return lockdown.udid
    finally:
        with contextlib.suppress(Exception):
            await lockdown.close()


async def find_phone_async(udid: Optional[str], last_ip: Optional[str],
                            knocked: bool = False) -> Optional[tuple[str, str]]:
    """Return ``(ip, udid)`` of the paired phone, or None. ``knocked``: ``last_ip`` was just knocked on with no
    answer (the launcher's shortcut): not again, it's scanned with the rest."""
    if last_ip and not knocked and await knock(last_ip):
        found = await is_my_phone(last_ip, udid)
        if found:
            return last_ip, found
    hosts: list[str] = []
    for net in local_subnets():
        hosts.extend(str(h) for h in net.hosts())
    hosts = [h for h in dict.fromkeys(hosts) if h != last_ip or knocked]
    logger.info("scanning %d addresses for the iPhone", len(hosts))
    _blocked.clear()
    answered = await responders(hosts)
    if _blocked:  # (looks like "nobody there" otherwise; the card stays the search's own)
        logger.warning("scanning for the iPhone: %d addresses, %d blocked by Windows", len(hosts), len(_blocked))
    for host in answered:
        found = await is_my_phone(host, udid)
        if found:
            return host, found
    return None


KNOCK_EVERY = 0.4  # a fresh connection attempt this often while knocking
KNOCK_SECONDS = 4.5  # how long to knock: an asleep iPhone answered after 1.5-3 s once, after 2-4 s the next time
# (2026-12-14; 2 s missed it and the scan found it 5 s later). If the address has changed, the scan starts this late


async def knock(host: str, port: int = LOCKDOWN_PORT, timeout: float = KNOCK_SECONDS,
                every: float = KNOCK_EVERY) -> bool:
    """Whether ``host`` answers, trying again with a new connection every ``every`` s until ``timeout``. An asleep
    iPhone's Wi-Fi misses the first try (2026-12-14, the owner's installed copy: a 1.5 s try failed, the next one
    right after answered at once), and Windows sends that try's SYN again only after 3 s: the first knock wakes it,
    a later one gets in. How long it takes to wake varies (0.7.1's first start: no answer within 2 s): ``KNOCK_SECONDS``."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    tries: list[asyncio.Future] = []
    try:
        while True:
            left = end - loop.time()
            if left <= 0.05:
                break
            tries.append(asyncio.ensure_future(port_open(host, port, left)))
            done, _ = await asyncio.wait(tries, timeout=min(every, left), return_when=asyncio.FIRST_COMPLETED)
            if any(t.result() for t in done):
                return True
            tries = [t for t in tries if not t.done()]
        return any(await asyncio.gather(*tries)) if tries else False
    finally:
        for t in tries:
            t.cancel()


async def _unless(stopped: Optional[Callable[[], bool]], work: Awaitable[Any]) -> Any:
    """``work``, given up (None) within a moment of ``stopped()``: the window has closed."""
    task = asyncio.ensure_future(work)
    while not task.done():
        await asyncio.wait({task}, timeout=0.1)
        if stopped is not None and stopped() and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
            return None
    return task.result()


def answers(host: str, timeout: float = KNOCK_SECONDS, stopped: Optional[Callable[[], bool]] = None) -> bool:
    """Whether ``host`` answers on the lockdown port (no session: v0.7 R6), knocking until it does (``knock``)."""
    return bool(asyncio.run(_unless(stopped, knock(host, timeout=timeout))))


def find_phone(udid: Optional[str], last_ip: Optional[str], knocked: bool = False,
               stopped: Optional[Callable[[], bool]] = None) -> Optional[tuple[str, str]]:
    return asyncio.run(_unless(stopped, find_phone_async(udid, last_ip, knocked)))
