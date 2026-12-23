"""The tunnel helper says each step it takes, with its timing (owner 2026-12-21, docs/ROADMAP.md 10f).

After the iPhone dropped a tunnel while PhonyScreen sat paused in the tray, every new Wi-Fi tunnel helper hung for
47 s without a word (it prints nothing before "tunnel created"), for two hours, until a USB connection: the log
couldn't say where it stopped. Installed in the helper process (``PhonyScreen.exe pmd3 lockdown start-tunnel ...``,
also the one started ahead of time), it wraps the steps of pymobiledevice3's lockdown tunnel and logs on its logger,
whose lines reach the window's log as the helper's own ("wifi-tunnel[PID]: ..."):

1. the TCP connection to the iPhone (lockdown's port, or the service's for step 3)
2. the lockdown session (the pair record and TLS)
3. starting CoreDeviceProxy
4. the tunnel handshake
5. the tunnel's network interface

Each says "started" when it begins and "took N s" (or "failed after N s: ...") when it ends: a hang shows the last
step that started. No data and no pair-record values are logged, only the step, the address and the time."""

from __future__ import annotations

import functools
import logging
import time
from typing import Any, Callable, Optional

logger = logging.getLogger("pymobiledevice3.phonyscreen.steps")  # (pymobiledevice3's CLI prints its loggers)

TUNNEL_COMMAND = ["lockdown", "start-tunnel"]


def wants(command: list[str]) -> bool:
    """Whether a helper command line is a lockdown tunnel (the only one that says its steps)."""
    return command[:2] == TUNNEL_COMMAND


def _timed(step: str, fn: Callable[..., Any], describe: Callable[..., str] = lambda *a, **k: "") -> Callable[..., Any]:
    @functools.wraps(fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        what = describe(*args, **kwargs)
        label = f"{step} ({what})" if what else step
        logger.info("step: %s started", label)
        t0 = time.perf_counter()
        try:
            result = await fn(*args, **kwargs)
        except BaseException as e:
            logger.info("step: %s failed after %.2f s: %s", label, time.perf_counter() - t0, type(e).__name__)
            raise
        logger.info("step: %s took %.2f s", label, time.perf_counter() - t0)
        return result

    wrapper._phonyscreen_step = step  # type: ignore[attr-defined]
    return wrapper


def _wrap_classmethod(cls: Any, name: str, step: str, describe: Callable[..., str] = lambda *a, **k: "") -> None:
    fn = next(c.__dict__[name] for c in cls.__mro__ if name in c.__dict__).__func__  # (maybe a base class's)
    if getattr(fn, "_phonyscreen_step", None):
        return
    setattr(cls, name, classmethod(_timed(step, fn, describe)))


def _wrap_method(cls: Any, name: str, step: str, describe: Callable[..., str] = lambda *a, **k: "") -> None:
    fn = getattr(cls, name)
    if getattr(fn, "_phonyscreen_step", None):
        return
    setattr(cls, name, _timed(step, fn, describe))


def install() -> None:
    """Wrap the tunnel's steps (in the helper process, before pymobiledevice3's CLI runs)."""
    from pymobiledevice3 import lockdown
    from pymobiledevice3.remote import tunnel_service
    from pymobiledevice3.service_connection import ServiceConnection

    _wrap_classmethod(ServiceConnection, "create_using_tcp", "1. TCP connection",
                      lambda cls, hostname, port, *a, **k: f"port {port}")
    _wrap_classmethod(lockdown.TcpLockdownClient, "create", "2. lockdown session")
    _wrap_method(lockdown.LockdownClient, "start_lockdown_service", "3. starting a service",
                 lambda self, name, *a, **k: name.rsplit(".", 1)[-1])
    _wrap_method(tunnel_service.RemotePairingTcpTunnel, "request_tunnel_establish", "4. tunnel handshake")
    _wrap_method(tunnel_service.RemotePairingTcpTunnel, "start_tunnel", "5. tunnel interface")


def cable_means_cable() -> None:
    """A tunnel over the cable takes the iPhone on the cable or none. Apple's driver can list the same iPhone over Wi-Fi too
    (Wi-Fi sync), and pymobiledevice3 takes that one when the cable has just gone: the "USB" tunnel then went over Wi-Fi
    (2026-12-23, found for "Use only the USB cable")."""
    from pymobiledevice3 import service_connection, usbmux

    real = usbmux.select_device
    if getattr(real, "_phonyscreen_cable", False):
        return

    @functools.wraps(real)
    async def on_the_cable(udid: Any = None, connection_type: Any = None, usbmux_address: Any = None) -> Any:
        return await real(udid, "USB", usbmux_address)

    on_the_cable._phonyscreen_cable = True  # type: ignore[attr-defined]
    usbmux.select_device = service_connection.select_device = on_the_cable


def install_quietly(command: Optional[list[str]] = None) -> None:
    """``install``, unless pymobiledevice3's modules don't load: then pymobiledevice3's own start fails as it would
    have, with its usual error line. A damaged copy is recognised by that line ("PackageNotFoundError: ...", the
    window's ``damaged.in_output``); an error raised here first came out as "importlib.metadata.
    PackageNotFoundError: ..." and the copy wasn't called damaged (CI's damaged-copy check, 2026-12-21)."""
    try:
        if command is not None and "--mobdev2-host" not in command:
            cable_means_cable()
        install()
    except Exception:  # noqa: BLE001 - see above: the CLI meets the same error and says it
        pass
