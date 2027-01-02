"""PhonyScreen launcher: one command from "phone nearby" to "phone in a window".

    phonyscreen                 connect (USB if plugged in, else finds the phone on Wi-Fi) and open the viewer
    phonyscreen setup           one-time setup over USB (Developer Mode, Wi-Fi access)
    phonyscreen --usb           force USB
    phonyscreen --wifi IP       force Wi-Fi, trying this IP first
    phonyscreen pmd3 ...        run a pymobiledevice3 command (used internally by the .exe)

Needs administrator rights (the iOS 17+ tunnel creates a virtual network adapter);
PhonyScreen asks for them itself.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import json
import logging
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from phonyscreen import __version__, connectproblem, damaged, diskimage
from phonyscreen.config import load_config, save_config, update_config

logger = logging.getLogger("phonyscreen.launcher")
tunnel_log = logging.getLogger("phonyscreen.tunnel")

WIFI_WAIT_SECONDS = 60  # keep looking for an asleep phone this long
USB_RETURN_SECONDS = 12  # after a USB connection dropped, wait this long for the phone to be back on USB before Wi-Fi


# -- helpers -------------------------------------------------------------------
_status_cb = None  # set while the viewer window is open: progress messages show there too
CONSOLE_HIDDEN = False
# v0.4: the installed copy runs without admin rights; the PhonyScreen Tunnel service starts the tunnel
# helpers (tunnelsvc.py). Set by main() when this process isn't elevated and the service is there.
USE_SERVICE = False
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW for helper processes


def say(msg: str) -> None:
    with contextlib.suppress(Exception):  # no console (pythonw, hidden): print can fail
        print(f"[PhonyScreen] {msg}", flush=True)
    logger.info("%s", msg)
    if _status_cb is not None:
        _status_cb(msg)


def hide_own_console() -> bool:
    """Hide the console window if PhonyScreen owns it (double-clicked, or the elevated relaunch).
    A terminal the user started PhonyScreen from is left alone."""
    if sys.platform != "win32":
        return False
    import ctypes

    try:
        kernel32 = ctypes.windll.kernel32
        hwnd = kernel32.GetConsoleWindow()
        if not hwnd:
            return False
        pids = (ctypes.c_uint32 * 8)()
        if kernel32.GetConsoleProcessList(pids, 8) > 1:  # shared with cmd/PowerShell
            return False
        ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
        return True
    except Exception:
        return False


def no_console() -> bool:
    """The packaged app is a windowed exe (v0.4): no console at all, so errors go to a message box.
    It used to be a console exe that hid its console; with Windows Terminal as the console host that no longer
    works, and the window without admin rights (the tunnel service) showed a terminal beside it (2026-12-11)."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    import ctypes

    try:
        return not ctypes.windll.kernel32.GetConsoleWindow()
    except Exception:
        return False


def offer_report(msg: str) -> None:
    """The "PhonyScreen stopped" box, with an offer to save a report (report.py): Yes saves the cleaned log to
    Downloads, shows it and opens the bug report form."""
    if sys.platform != "win32":
        return
    text = (f"{msg}\n\nSave a report for the developer? It saves the log to Downloads (without your user name or "
            "your iPhone's ID) and opens the bug report form on GitHub.")
    answer = 0
    with contextlib.suppress(Exception):
        import ctypes

        answer = ctypes.windll.user32.MessageBoxW(None, text, "PhonyScreen", 0x10 | 0x4)  # MB_ICONERROR | MB_YESNO
    if answer == 6:  # IDYES
        try:
            from phonyscreen import report

            report.report_now()
        except Exception:
            logger.exception("report: not saved")


def pmd3_cmd(*args: str) -> list[str]:
    """Command line that runs pymobiledevice3, both from source and from the frozen .exe. Both go through
    ``main``'s ``pmd3`` passthrough, so the helpers check the phone's certificate too (lockdowntls.py)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "pmd3", *args]
    return [sys.executable, str(Path(__file__).resolve().parent.parent / "phonyscreen.py"), "pmd3", *args]


def pmd3_wait_cmd() -> list[str]:
    """A helper that loads pymobiledevice3, then waits for its command line on stdin (standby.py)."""
    return pmd3_cmd()[:-1] + ["pmd3-wait"]


def run_pmd3(*args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        pmd3_cmd(*args), capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW
    )


def _service_installed() -> bool:
    from phonyscreen import tunnelsvc

    return tunnelsvc.installed()


def is_admin() -> bool:
    if sys.platform != "win32":
        return os.geteuid() == 0 if hasattr(os, "geteuid") else True
    import ctypes

    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin(argv: list[str]) -> bool:
    """Re-run this program elevated (UAC prompt). Returns True if the elevated copy was started."""
    import ctypes

    if getattr(sys, "frozen", False):
        exe, params = sys.executable, argv
    else:
        exe, params = sys.executable, [os.path.abspath(sys.argv[0]), *argv]
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, subprocess.list2cmdline(params), None, 1)
    return rc > 32


def rule_in_place(output: Optional[str]) -> bool:
    """From ``ensure_firewall_rule``'s PowerShell: exactly one allow rule of ours, as it should be."""
    for line in (output or "").splitlines():
        if line.strip().startswith("allow="):
            return line.strip() == "allow=1"
    return False


def ensure_firewall_rule() -> None:
    """Allow incoming traffic for this program. The phone sends video as incoming UDP over the
    tunnel; without a rule, Windows Firewall silently drops it (input still works, video never
    arrives). Needs admin, which PhonyScreen already has."""
    if sys.platform != "win32":
        return
    program = sys.executable
    name = "PhonyScreen"
    # If a Windows "allow this app?" prompt for this program was dismissed, Windows created
    # inbound BLOCK rules for it (typically for Public networks, which is how the tunnel
    # adapter is classified). Block beats allow, so remove those first.
    # The app used to be called PhonePane: drop its rule. Then say whether our allow rule is there as it should be.
    # Nothing changes when all is in order (2026-12-14: the rule was deleted and added again at every start, and
    # since the start makes it beside the tunnel, a Wi-Fi tunnel dropped 1.3 s after that; Windows re-checks
    # open connections when its firewall rules change). Enum values, not netsh's words: those are translated.
    ps_program = program.replace("'", "''")
    out = subprocess.run(
        [
            "powershell", "-NoProfile", "-NonInteractive", "-Command",
            "$rules = @(Get-NetFirewallApplicationFilter"
            f" | Where-Object {{ $_.Program -ieq '{ps_program}' }} | Get-NetFirewallRule);"
            " $rules | Where-Object { $_.Action -eq 'Block' } | Remove-NetFirewallRule;"
            " Get-NetFirewallRule -DisplayName 'PhonePane' -ErrorAction SilentlyContinue | Remove-NetFirewallRule;"
            f" $ok = @($rules | Where-Object {{ $_.DisplayName -eq '{name}' -and $_.Action -eq 'Allow' -and"
            " $_.Direction -eq 'Inbound' -and $_.Enabled -eq 'True' -and $_.Profile -eq 'Any' }).Count;"
            " \"allow=$ok\"",
        ],
        capture_output=True,
        text=True,
        creationflags=NO_WINDOW,
    )
    if rule_in_place(out.stdout):
        return
    # Replace any old allow rule for this exact program path, then add a fresh one.
    subprocess.run(
        ["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}", f"program={program}"],
        capture_output=True,
        creationflags=NO_WINDOW,
    )
    res = subprocess.run(
        [
            "netsh", "advfirewall", "firewall", "add", "rule", f"name={name}", "dir=in", "action=allow",
            f"program={program}", "enable=yes", "profile=any",
        ],
        capture_output=True,
        text=True,
        creationflags=NO_WINDOW,
    )
    if res.returncode != 0:
        say(f"Couldn't add a Windows Firewall rule ({res.stdout.strip() or res.stderr.strip()}); "
            "if video doesn't appear, allow PhonyScreen in Windows Firewall.")


_firewall: Optional[threading.Thread] = None


def start_firewall_rule() -> None:
    """``ensure_firewall_rule`` on a thread (v0.7 R6, time to picture: PowerShell and three netsh runs took ~2.5 s
    at every admin start, before connecting began). Video needs the rule only once the tunnel is up:
    ``firewall_rule_ready`` waits for it there."""
    global _firewall

    def work() -> None:
        t = time.monotonic()
        try:
            ensure_firewall_rule()
        except Exception:
            logger.exception("firewall rule failed")
        logger.info("firewall rule checked (%.1f s)", time.monotonic() - t)

    _firewall = threading.Thread(target=work, daemon=True, name="firewall")
    _firewall.start()


def firewall_rule_ready(timeout: float = 30.0) -> None:
    """Wait for ``start_firewall_rule``'s thread, if one runs (before video can come in)."""
    thread = _firewall
    if thread is None or not thread.is_alive():
        return
    t = time.monotonic()
    thread.join(timeout)
    logger.info("waited %.1f s for the firewall rule", time.monotonic() - t)


def usb_devices() -> list[dict]:
    """Devices usbmuxd sees over the cable."""
    try:
        out = run_pmd3("usbmux", "list", timeout=30)
        devices = json.loads(out.stdout or "[]")
    except Exception:
        return []
    return [d for d in devices if d.get("ConnectionType") == "USB"]


def usb_phones(timeout: float = 5.0) -> list[dict]:
    """iPhones on the cable, asked of usbmuxd in-process (v0.7 R6, time to picture: ``usb_devices`` starts a
    pymobiledevice3 process and opens a lockdown session per device, ~1.1 s at every start). Only their UDIDs
    (``UniqueDeviceID``); the setup's checks need the details: ``usb_devices``."""
    import asyncio

    async def ask() -> list:
        from pymobiledevice3 import usbmux

        return await asyncio.wait_for(usbmux.list_devices(), timeout)

    try:
        devices = asyncio.run(ask())
    except ImportError as e:
        if damaged.confirms(e):  # a part of PhonyScreen is missing, not the phone
            raise damaged.FilesDamagedError(f"couldn't ask usbmuxd ({e})") from e
        return []
    except Exception as e:  # noqa: BLE001 - no usbmuxd (Apple's driver not there): no phone on USB
        logger.debug("usbmux: %s", e)
        return []
    return [{"UniqueDeviceID": d.serial, "ConnectionType": "USB"} for d in devices if d.is_usb]


def keep_phone(cfg: dict) -> None:
    """Saves which iPhone this is and where it was found, and nothing else: ``cfg`` was read as PhonyScreen started, and
    writing all of it back undid every setting changed since (2026-12-23)."""
    update_config(**{k: cfg[k] for k in ("udid", "wifi_ip", "wifi_enabled_for") if k in cfg})


def remember_usb_phone(cfg: dict, device: dict) -> Optional[int]:
    """Over USB: remember which phone this is and allow Wi-Fi connections (once), so later
    Wi-Fi sessions can find and verify it without any setup. Returns the number Apple's service refused to save the
    pairing with, if that's why it didn't work (0.9.1)."""
    udid = device.get("UniqueDeviceID") or device.get("Identifier")
    changed, refused = False, None
    if udid and cfg.get("udid") != udid:
        cfg["udid"], changed = udid, True
    if not cfg.get("wifi_enabled_for") == udid:
        try:
            res = run_pmd3("lockdown", "wifi-connections", "on", timeout=30)
        except subprocess.TimeoutExpired:  # (it asks again the next time)
            logger.info("Wi-Fi access: no answer from the iPhone within 30 s")
        else:
            if res.returncode == 0:
                cfg["wifi_enabled_for"], changed = udid, True
            else:
                refused = connectproblem.refused_save((res.stderr or "") + (res.stdout or ""))
                logger.info("Wi-Fi access: not turned on%s", f" (the pairing couldn't be saved: {refused})" if refused else "")
    if changed:
        keep_phone(cfg)
    return refused


def create_shortcuts() -> None:
    """Start menu and desktop shortcuts to the .exe (only for the packaged app). The installed copy has
    the setup's shortcuts (for all users): it only removes this user's Start-menu one (a duplicate a zip
    copy made) and points this user's desktop one here if there is one."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    from phonyscreen import install

    if install.this_copy_installed():
        _tidy_shortcuts_for_install()
        return
    exe = sys.executable.replace("'", "''")
    workdir = os.path.dirname(sys.executable).replace("'", "''")
    script = (
        "$s = New-Object -ComObject WScript.Shell; "
        "foreach ($d in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) { "
        "Remove-Item -ErrorAction SilentlyContinue (Join-Path $d 'PhonePane.lnk'); "  # the former name
        "$l = $s.CreateShortcut((Join-Path $d 'PhonyScreen.lnk')); "
        f"$l.TargetPath = '{exe}'; $l.WorkingDirectory = '{workdir}'; $l.IconLocation = '{exe},0'; "
        "$l.Description = 'Mirror and control your iPhone'; $l.Save() }"
    )
    res = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        creationflags=NO_WINDOW,
    )
    if res.returncode == 0:
        say("Added PhonyScreen to the Start menu and the desktop.")
    else:
        say(f"Couldn't create shortcuts: {_error_line(res.stderr)}")


def _tidy_shortcuts_for_install() -> None:
    exe = sys.executable.replace("'", "''")
    workdir = os.path.dirname(sys.executable).replace("'", "''")
    script = (
        "$s = New-Object -ComObject WScript.Shell; "
        "Remove-Item -ErrorAction SilentlyContinue (Join-Path ([Environment]::GetFolderPath('Programs')) 'PhonyScreen.lnk'); "
        "$p = Join-Path ([Environment]::GetFolderPath('Desktop')) 'PhonyScreen.lnk'; "
        "if (Test-Path $p) { $l = $s.CreateShortcut($p); "
        f"$l.TargetPath = '{exe}'; $l.WorkingDirectory = '{workdir}'; $l.IconLocation = '{exe},0'; $l.Save() }}"
    )
    res = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                         capture_output=True, text=True, creationflags=NO_WINDOW)
    if res.returncode != 0:
        logger.warning("couldn't tidy this user's shortcuts: %s", _error_line(res.stderr))


def cmd_close(for_setup: bool = False) -> int:
    """``PhonyScreen.exe close``: close every running PhonyScreen the way a new launch does (it unmutes
    the phone if it muted it) and wait until it's gone. The uninstaller runs it first; the setup runs
    ``close --setup`` (an update: the closing window doesn't lock the iPhone, ``instances.closing_for_setup``)."""
    from phonyscreen.instances import InstanceMarker, closing_for_setup, take_over

    if for_setup:
        with closing_for_setup():
            n = take_over(say, setup_too=True)
            gone = InstanceMarker().wait_gone(15.0)
        logger.info("close (setup): %d process(es) closed; %s", n, "none left" if gone else "one is still running")
        return 0 if gone else 1
    n = take_over(say, setup_too=True)
    gone = InstanceMarker().wait_gone(15.0)
    logger.info("close: %d process(es) closed; %s", n, "none left" if gone else "one is still running")
    return 0 if gone else 1


def _error_line(output: str) -> str:
    """The most useful line of pymobiledevice3's log output: the last ERROR message, if any."""
    lines = [ln.strip() for ln in output.strip().splitlines() if ln.strip()]
    errors = [ln.split(" ERROR ", 1)[1] for ln in lines if " ERROR " in ln]
    if errors:
        return errors[-1]
    return lines[-1] if lines else "no output"


def mount_developer_image(*rsd_args: str) -> None:
    say("Mounting the developer disk image (needed after an iOS update)...")
    res = run_pmd3("mounter", "auto-mount", *rsd_args, timeout=300)
    output = res.stdout + res.stderr
    if res.returncode == 0 or "already mounted" in output.lower():
        say("Developer disk image ready.")
        if image := diskimage.used(output):
            logger.info("developer disk image added: %s", image)
    elif damaged.in_output(output) and damaged.confirms(_error_line(output)):
        raise damaged.FilesDamagedError(f"the mount helper didn't start ({_error_line(output)})")
    elif (failure := diskimage.failure(output)) is not None:  # (the same check as setup's)
        raise failure
    else:
        say(f"Mount reported a problem (continuing anyway): {_error_line(output)}")


MOUNT_TIMEOUT = 150.0  # setup: one try at mounting the disk image (it takes up to a minute; then try again)


LEAVING_SETUP = threading.Event()  # PhonyScreen opens again in setup's place: a mount under way ends (connecting does it anew)


def mount_watched(still_there: Callable[[], bool], timeout: float = MOUNT_TIMEOUT,
                  poll: float = 3.0) -> tuple[str, str]:
    """Setup's `mounter auto-mount`, watched: ended when the iPhone leaves the cable (it restarts after
    Developer Mode is turned on) or after ``timeout``. Until 0.6 one run could wait 5 minutes on a phone
    that had restarted under it, and a friend of the owner's had to unplug the cable to get on
    (2026-12-13). Returns (outcome, output): "ok", "failed", "gone" or "timeout"."""
    proc = subprocess.Popen(pmd3_cmd("mounter", "auto-mount"), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                            creationflags=NO_WINDOW)
    out: list[str] = []
    reader = threading.Thread(target=lambda: out.extend(proc.stdout or ()), name="mount-output", daemon=True)
    reader.start()
    end, look = time.monotonic() + timeout, time.monotonic() + poll
    outcome = ""
    while True:
        try:
            proc.wait(timeout=min(0.2, poll))
            break
        except subprocess.TimeoutExpired:
            pass
        if LEAVING_SETUP.is_set():
            outcome = "gone"
        elif time.monotonic() > end:
            outcome = "timeout"
        elif time.monotonic() >= look:
            outcome, look = "" if still_there() else "gone", time.monotonic() + poll
        if outcome:
            with contextlib.suppress(Exception):
                proc.kill()
                proc.wait(timeout=5)
            break
    reader.join(2)
    text = "".join(out)
    if outcome:
        return outcome, text
    ok = proc.returncode == 0 or "already mounted" in text.lower()
    if ok and (image := diskimage.used(text)):
        logger.info("developer disk image added: %s", image)
    return "ok" if ok else "failed", text


# -- connection modes -----------------------------------------------------------
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _pump_output(proc: subprocess.Popen, stream, name: str, lines: Optional[queue.Queue] = None,
                 tail: Optional[collections.deque] = None,
                 on_line: Optional[Callable[[str], None]] = None) -> threading.Thread:
    """Read a helper's output to the end, into the log (and to ``lines`` / ``tail``). A pipe that
    nobody reads fills up after a few KB and then blocks the helper at its next log line: the
    Wi-Fi tunnel's stderr used to be piped and never read after start."""

    def run() -> None:
        with contextlib.suppress(Exception):
            for raw in iter(stream.readline, ""):
                line = _ANSI.sub("", raw).rstrip()
                if not line:
                    continue
                tunnel_log.info("%s[%d]: %s", name, proc.pid, line)
                if on_line is not None:
                    on_line(line)
                if tail is not None:
                    tail.append(line)
                if lines is not None:
                    lines.put(line)
        tunnel_log.info("%s[%d]: output closed", name, proc.pid)
        if lines is not None:
            lines.put(None)

    t = threading.Thread(target=run, daemon=True, name=f"{name}-output")
    t.start()
    return t


STANDBY: Optional[Any] = None  # standby.Standby: a tunnel helper started ahead of time (Tunnels.start_early)


def _helper(args: list[str], job: Optional[object], split_stderr: bool) -> subprocess.Popen:
    if USE_SERVICE:
        from phonyscreen import tunnelsvc

        request = tunnelsvc.op_for(args)
        if request is not None:  # the service runs it (as SYSTEM); its stdout / stderr come over the pipe
            return tunnelsvc.ServiceHelper(request)  # type: ignore[return-value]
    if STANDBY is not None and split_stderr:
        proc = STANDBY.take(args)  # loaded already: ~2 s less to "Tunnel up"
        if proc is not None:
            return proc
    proc = subprocess.Popen(
        pmd3_cmd(*args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE if split_stderr else subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=NO_WINDOW,
    )
    if job is not None:
        job.add(proc)  # type: ignore[attr-defined]
    return proc


def usb_tunnel_args(udid: Optional[str]) -> list[str]:
    """The USB tunnel helper: ``lockdown start-tunnel`` over usbmux, like Wi-Fi's. Until 0.5 this was
    ``remote tunneld``, whose web server on 127.0.0.1:49151 had no authentication and no Host or Origin
    check, so local programs and web pages could reach the phone through it (GHSA-5f6h-vhx8-crr5).
    ``start-tunnel`` listens on no port: it prints the tunnel's address and keeps the tunnel open."""
    return ["lockdown", "start-tunnel", *(["--udid", udid] if udid else []), "--script-mode"]


QUIET_SECONDS = 10.0  # a tunnel helper that has said nothing for this long: are PhonyScreen's files all there?
DAMAGE_GRACE = 2.0  # a helper that printed a missing-module error ends by itself; one that doesn't is ended


class SearchStopped(RuntimeError):
    """The window closed while the iPhone was being looked for."""


def _start_tunnel(args: list[str], name: str, job: Optional[object], on_line: Optional[Callable[[str], None]],
                  timeout: float, failed: str, stopped: Callable[[], bool] = lambda: False
                  ) -> tuple[subprocess.Popen, str, str]:
    """Start a ``start-tunnel --script-mode`` helper and wait for its "HOST PORT" line (stdout; the
    helper's log is on stderr). ``FilesDamagedError`` when the helper can't run because PhonyScreen's own files
    are missing (v0.8.1): the build's file list says so, asked when the helper prints an import error, says nothing
    or fails (``damaged.confirms``)."""
    try:
        proc = _helper(args, job, split_stderr=True)
    except Exception as e:
        if damaged.check():  # (e.g. the Tunnel service can't start)
            raise damaged.FilesDamagedError(f"the tunnel helper didn't start ({e})") from e
        raise
    started = time.monotonic()
    heard: dict[str, float] = {}  # "any": its last line; "import": when it printed an import error

    def watch(line: str) -> None:
        heard["any"] = time.monotonic()
        if damaged.in_output(line):
            heard.setdefault("import", time.monotonic())
        if on_line is not None:
            on_line(line)

    def files_damaged() -> bool:
        return damaged.confirms(_error_line(chr(10).join(tail))) if "import" in heard else damaged.check()

    lines: queue.Queue = queue.Queue()
    tail: collections.deque = collections.deque(maxlen=20)
    _pump_output(proc, proc.stdout, name, lines=lines)
    _pump_output(proc, proc.stderr, name, tail=tail, on_line=watch)
    deadline = time.time() + timeout
    asked = bad = False  # the file list, while the helper still runs (once)
    while time.time() < deadline:
        if stopped():
            proc.terminate()
            raise SearchStopped("the window closed")
        try:
            line = lines.get(timeout=0.5)
        except queue.Empty:
            line = ""
        if line is None or (not line and proc.poll() is not None):
            with contextlib.suppress(Exception):
                proc.wait(timeout=2)
            time.sleep(0.2)  # the last stderr lines
            error = _error_line(chr(10).join(tail))
            if files_damaged():
                raise damaged.FilesDamagedError(f"the tunnel helper couldn't run ({error})")
            raise RuntimeError(failed.format(error=error))
        parts = line.split()
        if len(parts) == 2 and parts[1].isdigit():
            say("Tunnel up.")
            return proc, parts[0], parts[1]
        held = "import" in heard and time.monotonic() - heard["import"] > DAMAGE_GRACE
        quiet = not heard and time.monotonic() - started > QUIET_SECONDS
        if not asked and (held or quiet):  # (Python itself can't start: a message box nobody sees holds the helper)
            asked, bad = True, files_damaged()
            if bad:
                break
    proc.terminate()
    if bad or files_damaged():
        raise damaged.FilesDamagedError("the tunnel helper couldn't run")
    raise RuntimeError(f"no tunnel after {timeout:.0f} s")


def start_usb_tunnel(udid: Optional[str], job: Optional[object] = None, on_line: Optional[Callable[[str], None]] = None,
                     stopped: Callable[[], bool] = lambda: False) -> tuple[subprocess.Popen, str, str]:
    say("Starting the USB tunnel...")
    return _start_tunnel(usb_tunnel_args(udid), "usb-tunnel", job, on_line, 60,
                         "the USB tunnel failed ({error}); is the phone unlocked and trusted?", stopped)


def start_wifi_tunnel(ip: str, job: Optional[object] = None, on_line: Optional[Callable[[str], None]] = None,
                      stopped: Callable[[], bool] = lambda: False) -> tuple[subprocess.Popen, str, str]:
    say(f"Opening a Wi-Fi tunnel to {ip}...")
    return _start_tunnel(["lockdown", "start-tunnel", "--mobdev2-host", ip, "--script-mode"], "wifi-tunnel", job,
                         on_line, 45, "Wi-Fi tunnel failed: {error}. "
                         "Is the phone unlocked, on the same network, and was `phonyscreen setup` run?", stopped)


class CableOnly(Exception):
    """"Use only the USB cable" was turned on while the iPhone was looked for on Wi-Fi."""


CABLE_BLINK = 2.0  # seconds a cable connection may be gone before the window asks to plug the iPhone in


def usb_only(cfg: dict) -> bool:
    """Settings › General › Use only the USB cable, as saved."""
    return bool((cfg.get("settings") or {}).get("usb_only"))


class Tunnels:
    """The tunnel to the phone, for the viewer's backend: ``open`` (find the phone and start the
    tunnel; again after the connection was lost), ``close`` (stop our tunnel helpers) and ``check``
    (is the tunnel known to be dead?). The helpers are in a Job Object: they end with PhonyScreen."""

    def __init__(self, cfg: dict, force_usb: bool, wifi_ip: Optional[str]) -> None:
        from phonyscreen.instances import KillOnCloseJob

        self.cfg, self.force_usb, self.wifi_ip = cfg, force_usb, wifi_ip
        self.procs: list[subprocess.Popen] = []
        self.job = KillOnCloseJob()
        self.mode: Optional[str] = None  # "usb" / "wifi" once open
        self.last_mode: Optional[str] = None  # how the previous connection went (kept after close)
        self.took_over = False
        self._takeover: Optional[threading.Thread] = None  # _take_over running beside the search
        self._takeover_error: Optional[BaseException] = None
        self.opens = 0
        self._dead: Optional[str] = None  # set from the helper's own output ("Disconnected from tunnel")
        self.mount_ok = False  # the last connection had video: the disk image is mounted (until an iOS update)
        self._skip_mount = False
        self._wake = threading.Event()  # Try again on "Couldn't reconnect" while the Wi-Fi search runs (#240)
        self._stop = threading.Event()  # the window has closed (``stop``)
        # Settings › General › Use only the USB cable (0.9.0, #282): nothing goes to the iPhone over Wi-Fi
        self._cable = threading.Event()
        if usb_only(cfg):
            self._cable.set()
        self.waiting_cable = False  # it's on and no iPhone is on the cable: the window says so
        self.waited_until = 0.0  # (perf_counter) until when it said so: connecting begins there
        self.after_setup = False  # setup was closed with something missing: the iPhone is never asked for Trust from here
        self.not_saved: Any = None  # ... and why the pairing is missing, if setup saw Apple's service refuse it (pairing.Failed)

    def stop(self) -> None:
        """The window has closed: a search under way ends now, and opens nothing any more. Until 0.9.0 it went on for up to
        a minute with no window, and could still take the iPhone's one connection from the setup or the next start
        (owner's log 2026-12-23)."""
        self._stop.set()
        self._wake.set()

    def set_cable_only(self, on: bool) -> None:
        """The switch changed: a Wi-Fi search under way ends now, or one starts."""
        if on:
            self._cable.set()
        else:
            self._cable.clear()
        self._wake.set()

    def _still_wanted(self) -> None:
        if self._stop.is_set():
            raise SearchStopped("the window closed")

    def _no_wifi(self) -> bool:
        """Anything on its way over Wi-Fi ends: the window closed, or only the cable is to be used from now on."""
        return self._stop.is_set() or self._cable.is_set()

    def _wifi_wanted(self) -> None:
        self._still_wanted()
        if self._cable.is_set():
            raise CableOnly("only the USB cable from now on")

    def wake(self) -> None:
        """Try again while a search for the iPhone on Wi-Fi runs (#240, from the backend): the next scan starts at
        once instead of after the pause between scans. The search's own length (``WIFI_WAIT_SECONDS``) stays."""
        self._wake.set()

    def mark_ok(self) -> None:
        """The backend got video over this connection."""
        self.mount_ok = True

    def _on_usb_line(self, line: str) -> None:
        # The tunnel's connection to the phone ended (cable out, the phone off usbmux for a moment):
        # the helper says so at once and exits right after
        if "tunnel was closed" in line:
            self._dead = "the USB tunnel lost the iPhone"

    def _on_wifi_line(self, line: str) -> None:
        # The phone stopped answering the lockdown heartbeat: it drops the tunnel's services, and the
        # helper itself only gives up ~7 s later ("tunnel was closed")
        if "lost the heartbeat" in line:
            self._dead = "the iPhone stopped answering on Wi-Fi"

    def mount(self, addr: tuple[str, int], needed: bool = False) -> bool:
        """The developer disk image over the tunnel (the backend calls it: v0.7 R6). ``needed``: the phone said
        it isn't mounted. Otherwise (the phone couldn't be asked) not after a connection that had video. True if
        the mount helper ran."""
        if self._skip_mount and not needed:  # a reconnect after a working connection: still mounted (saves ~5 s)
            logger.info("developer disk image: mounted for the last connection, not mounting again")
            return False
        mount_developer_image("--rsd", addr[0], str(addr[1]))
        return True

    def start_early(self) -> None:
        """The first ``open`` (an earlier PhonyScreen closed, the iPhone found, the tunnel up) on a thread of its
        own now, while Python loads the window (v0.7 R6, time to picture: ~1.5 s of window plus ~1 s of instance
        check off the start); the backend's first ``open`` takes its result over."""
        self._early_msgs: list[str] = []
        self._early_sink: Optional[Callable[[str], None]] = None
        self._early_result: Optional[tuple[str, Any]] = None
        self._early_done = threading.Event()

        def forward(msg: str) -> None:
            self._early_msgs.append(msg)
            sink = self._early_sink
            if sink is not None:
                sink(msg)

        def work() -> None:
            self._warm_helper()
            try:
                self._early_result = ("ok", self._open_now(forward))
            except BaseException as e:  # noqa: BLE001 - handed to the backend's open, which raises it there
                self._early_result = ("error", e)
            finally:
                self._early_done.set()

        self._early_thread = threading.Thread(target=work, daemon=True, name="connect-early")
        self._early_thread.start()

    def _warm_helper(self) -> None:
        """A tunnel helper loading while the iPhone is found (standby.py, ~2 s less to "Tunnel up"): the Tunnel
        service's when it makes the tunnel (it starts one when it starts), else our own."""
        global STANDBY
        if os.environ.get("PHONYSCREEN_NO_STANDBY") == "1" or os.environ.get("PHONYSCREEN_TEST_NO_PHONE") == "1":
            return
        try:
            if USE_SERVICE:
                from phonyscreen import tunnelsvc

                tunnelsvc.start_service()
            elif sys.platform == "win32" and is_admin():
                from phonyscreen.standby import Standby

                STANDBY = Standby(pmd3_wait_cmd, self.job)
                STANDBY.warm()
        except Exception as e:  # noqa: BLE001 - the tunnel starts its helper as before
            logger.info("no tunnel helper ahead of time: %s", e)

    def open(self, set_status: Callable[[str], None]) -> tuple[str, int]:
        thread = getattr(self, "_early_thread", None)
        if thread is not None:  # started early: show its progress here from now on, and take its result
            self._early_thread = None
            self._early_sink = set_status
            if self._early_msgs:
                set_status(self._early_msgs[-1])
            while not self._early_done.wait(0.1):
                self._still_wanted()
            global _status_cb
            _status_cb = set_status
            kind, value = self._early_result or ("error", RuntimeError("the early connect didn't finish"))
            if kind == "error":
                raise value
            return value
        return self._open_now(set_status)

    def _open_now(self, set_status: Callable[[str], None]) -> tuple[str, int]:
        global _status_cb
        _status_cb = set_status
        if not self.took_over and self._takeover is None:
            # once per launch: an earlier PhonyScreen or its tunnel may still run. It closes while the iPhone is
            # found (v0.7 R6: ~1 s); no tunnel starts before it's gone (_before_tunnel)
            self._takeover = threading.Thread(target=self._take_over_quietly, daemon=True, name="take-over")
            self._takeover.start()
        if os.environ.get("PHONYSCREEN_TEST_NO_PHONE") == "1":  # tests (update end-to-end run): leave phones alone
            self._before_tunnel()
            raise RuntimeError("test run: not looking for an iPhone (PHONYSCREEN_TEST_NO_PHONE)")
        self._still_wanted()
        self.opens += 1
        self._dead = None
        self._wake.clear()  # (a click from before this try)
        self._skip_mount, self.mount_ok = self.mount_ok, False
        say("Looking for your iPhone..." if self.opens == 1 else "Looking for your iPhone again...")
        try:
            addr = self._open()
        except Exception:
            if self._takeover is not None and not self._takeover.is_alive():
                self._before_tunnel()  # an earlier PhonyScreen that didn't close says more than "not found"
            raise
        firewall_rule_ready()  # the phone's video comes in as soon as the stream starts
        logger.info("connection %d: %s tunnel %s port %d", self.opens, self.mode, addr[0], addr[1])
        return addr

    def _take_over_quietly(self) -> None:
        try:
            self._take_over()
        except BaseException as e:  # noqa: BLE001 - raised by _before_tunnel
            self._takeover_error = e

    def _before_tunnel(self) -> None:
        """Wait for the earlier PhonyScreen to be gone (``_take_over`` on its thread); raises what it raised."""
        thread = self._takeover
        if thread is not None:
            thread.join()
            self._takeover = None
        error, self._takeover_error = self._takeover_error, None
        if error is not None:
            raise error

    def _take_over(self) -> None:
        """Close an earlier PhonyScreen, then make sure it's gone before opening a tunnel: two of them
        knock each other's tunnel down over and over (2026-12-01: a second launch didn't see the first,
        and both kept reconnecting for a minute)."""
        from phonyscreen.instances import InstanceMarker, take_over

        marker = self.marker = getattr(self, "marker", None) or InstanceMarker()
        for attempt in range(2):
            try:
                take_over(say)
            except Exception:
                logger.exception("instance check failed")
            if marker.wait_gone(12.0):
                marker.claim()
                self.took_over = True
                return
            logger.warning("an earlier PhonyScreen is still running (attempt %d)", attempt + 1)
        raise RuntimeError("another PhonyScreen is still running and didn't close. Close it, and this one "
                           "connects by itself")

    def _open(self) -> tuple[str, int]:
        while True:
            if self._cable.is_set():
                addr = self._wait_for_cable()
                if addr is not None:
                    return addr
                self.last_mode = None  # Wi-Fi is wanted now: no waiting for a cable that was pulled out (USB_RETURN_SECONDS)
            try:
                return self._open_any()
            except CableOnly:
                logger.info("only the USB cable from now on: the Wi-Fi search ends")

    def _wait_for_cable(self) -> Optional[tuple[str, int]]:
        """With "Use only the USB cable" on: the iPhone on the cable, for as long as it takes. Nothing here, or called from
        here, may reach for the network (tests/test_usb_only.py). None: the switch was turned off."""
        # a cable connection that dropped: the iPhone is often off the cable's list for a second and back
        shown_from = time.time() + (CABLE_BLINK if self.last_mode == "usb" else 0.0)
        try:
            while self._cable.is_set():
                self._still_wanted()
                devs = usb_phones()
                if devs:
                    self.waited_until, self.waiting_cable = time.perf_counter(), False
                    return self._open_usb(devs[0])
                if not self.waiting_cable and time.time() >= shown_from:
                    self.waiting_cable = True
                    say("Plug in your iPhone: PhonyScreen uses only the USB cable.")
                self._wake.wait(1)
                self._wake.clear()
            return None
        finally:
            if self.waiting_cable:  # (the switch was turned off, or the window closed)
                self.waited_until, self.waiting_cable = time.perf_counter(), False

    def _open_any(self) -> tuple[str, int]:
        cfg = self.cfg
        devs = usb_phones()
        if devs and not self.wifi_ip:
            return self._open_usb(devs[0])
        if self.last_mode == "usb" and not self.wifi_ip:
            # A dropped USB connection: the phone is usually off usbmux for a moment and then back.
            # USB comes back in seconds; a Wi-Fi tunnel takes ~10 s more.
            say("Waiting for your iPhone to come back on USB...")
            deadline = time.time() + USB_RETURN_SECONDS
            while time.time() < deadline:
                self._stop.wait(1)
                self._wifi_wanted()
                devs = usb_phones()
                if devs:
                    return self._open_usb(devs[0])
        if self.force_usb:
            raise RuntimeError("No iPhone found on USB. Plug it in, unlock it and tap Trust.")
        from phonyscreen.discovery import answers, find_phone

        # An asleep/locked iPhone often stops answering on Wi-Fi, so keep trying for a while
        # (it answers again once the screen is on) instead of failing on the first attempt.
        deadline = time.time() + WIFI_WAIT_SECONDS
        attempt = 0
        last_error = ""
        while True:
            self._wifi_wanted()
            attempt += 1
            say("Finding your iPhone on Wi-Fi..." if attempt == 1 else
                "Waiting for your iPhone on Wi-Fi. Unlock it (or plug it in with USB)...")
            if attempt > 1:
                devs = usb_phones()
                if devs:  # plugged in meanwhile: use the cable
                    return self._open_usb(devs[0])
            last_ip = self.wifi_ip or cfg.get("wifi_ip")
            knocked = attempt == 1 and bool(last_ip and cfg.get("udid"))
            if knocked and answers(str(last_ip), stopped=self._no_wifi):
                # the saved address answers: straight to the tunnel, which only works with our pairing (v0.7 R6:
                # a separate lockdown session to check the UDID first took ~0.5 s); if it fails, the next try scans
                found: Optional[tuple[str, str]] = (str(last_ip), cfg["udid"])
            else:  # (no second knock at an address that just didn't answer: it's scanned with the rest)
                found = find_phone(cfg.get("udid"), last_ip, knocked=knocked, stopped=self._no_wifi)
            self._wifi_wanted()
            if found is not None:
                ip, udid = found
                if (cfg.get("wifi_ip"), cfg.get("udid")) != (ip, udid):
                    cfg.update(wifi_ip=ip, udid=udid)
                    keep_phone(cfg)
                self._before_tunnel()
                self._wifi_wanted()
                try:
                    p, host, port = start_wifi_tunnel(ip, self.job, on_line=self._on_wifi_line, stopped=self._no_wifi)
                except SearchStopped:
                    self._wifi_wanted()  # (the switch, not the window)
                    raise
                except damaged.FilesDamagedError:  # trying again can't help
                    raise
                except RuntimeError as e:
                    last_error = str(e)
                    logger.warning("%s", e)
                else:
                    self.procs.append(p)
                    self.mode = self.last_mode = "wifi"
                    return host, int(port)  # (the disk image: the backend asks the phone, mount())
            if time.time() > deadline:
                raise RuntimeError(
                    "Couldn't reach your iPhone over Wi-Fi. Unlock it and check it's on the same Wi-Fi "
                    "as this PC, or plug it in with USB once so PhonyScreen can set up Wi-Fi."
                    + (f" (last error: {last_error})" if last_error else "")
                )
            if self._wake.wait(3):  # Try again: the next scan now
                logger.info("Try again: scanning for the iPhone now")
            self._wake.clear()

    def _without_asking(self, udid: str) -> None:
        """After setup was closed: go on only if the iPhone won't ask for Trust. Over the cable every helper pairs by itself; over
        Wi-Fi none can."""
        from phonyscreen import pairing

        try:
            pairing.can_connect(udid)
        except pairing.Failed as f:
            logger.info("after setup: not connecting, or the iPhone may ask for Trust: %s (%s)", f.kind, f.code)
            if f.kind == "unpaired" and self.not_saved is not None:
                problem = connectproblem.pairing_not_saved(self.not_saved.number)
            else:
                problem = {"unpaired": connectproblem.NOT_TRUSTED, "locked": connectproblem.LOCKED, "gone": connectproblem.NOT_ON_USB,
                           "apple": connectproblem.APPLES, "service": connectproblem.APPLES}.get(f.kind, connectproblem.NO_ANSWER)
            raise connectproblem.Said(problem) from f

    def _open_usb(self, device: dict) -> tuple[str, int]:
        if self.after_setup:
            self._without_asking(str(device.get("UniqueDeviceID") or device.get("Identifier") or ""))
        refused = remember_usb_phone(self.cfg, device)
        if refused:  # the tunnel would only make the iPhone ask once more
            raise RuntimeError(f"usbmuxd rejected the SavePairRecord request: Number {refused}")
        udid = device.get("UniqueDeviceID") or device.get("Identifier")
        self._before_tunnel()
        self._still_wanted()
        p, host, port = start_usb_tunnel(udid, self.job, on_line=self._on_usb_line, stopped=self._stop.is_set)
        self.procs.append(p)
        self.mode = self.last_mode = "usb"
        return host, int(port)

    def check(self) -> Optional[str]:
        """Why the tunnel is dead, if that can be told from here (else None; the viewer also asks the phone)."""
        if self._dead:
            return self._dead
        if self.mode == "wifi" and self._cable.is_set():
            return "only the USB cable from now on"
        for p in self.procs:
            if p.poll() is not None:
                return f"the tunnel helper exited (code {p.returncode})"
        return None

    def close(self) -> None:
        for p in self.procs:
            if p.poll() is None:
                logger.info("stopping tunnel helper %d", p.pid)
                with contextlib.suppress(Exception):
                    p.terminate()
                    p.wait(timeout=5)
                if p.poll() is None:
                    with contextlib.suppress(Exception):
                        p.kill()
        self.procs.clear()
        self.mode = None


# -- commands -----------------------------------------------------------------
def setup_checks(cfg: dict, status: Callable[[str], None] = lambda text: None, asked: Callable[[], bool] = lambda: False,
                 stopped: Callable[[], bool] = lambda: False, not_saved: Callable[[Any], None] = lambda f: None) -> dict[str, Callable[[], tuple[bool, str]]]:
    """The real checks behind the setup window's steps (setupwin.py): each returns (done, detail), or raises
    ``setupproblem.StepProblem`` with what's wrong (0.9.1; until then most errors looked like waiting).
    ``status`` shows what a long check is doing (the window's status line), ``asked`` says whether Check again was
    pressed, ``stopped`` whether the window closed; ``not_saved`` hears why a pairing couldn't be saved (None: it is)."""
    from phonyscreen import pairing, setupproblem
    from phonyscreen.setupproblem import StepProblem
    from phonyscreen.setupwin import SetupError

    state: dict = {}
    waiting_for_trust = "Waiting for Trust on the iPhone."

    def files_damaged() -> SetupError:
        return SetupError(f"{damaged.TEXT} Download it from {damaged.DOWNLOAD_URL.removeprefix('https://')}")

    def ask(what: Callable, *args: object) -> Any:
        """One of pairing.py's questions; a part of PhonyScreen that's missing isn't the iPhone's fault."""
        try:
            return what(*args)
        except (pairing.Failed, pairing.Stopped):
            raise
        except Exception as e:  # noqa: BLE001 - an import error, or one nobody thought of: it gets a name too
            if damaged.is_damage(e) and damaged.confirms(e):
                raise files_damaged() from e
            raise pairing.failed(e) from e

    def here() -> Optional[str]:
        """The iPhone setup is about, if it's on the cable."""
        on = ask(pairing.cable)
        udid = (state.get("device") or {}).get("UniqueDeviceID")
        return (udid if udid in on else None) if udid else next(iter(on), None)

    def not_apples(f: pairing.Failed) -> None:
        """Apple's service is what failed: setup says so, on whichever step it happens, and never blames the iPhone."""
        if f.kind in pairing.OURS:
            raise StepProblem(setupproblem.apple(f)) from f

    def apple() -> tuple[bool, str]:
        try:
            ask(pairing.cable)
        except pairing.Failed as f:
            if f.kind == "apple":  # (the first step: not installed yet)
                return False, "Apple Devices isn't installed or running yet."
            raise StepProblem(setupproblem.apple(f)) from f
        return True, "Installed"

    def phone() -> tuple[bool, str]:
        try:
            udid = here()
            if udid is None:
                return False, "No iPhone on the USB cable yet."
            d = ask(pairing.details, udid)
            ver = str(d.get("ProductVersion") or "")
            if not ver[:1].isdigit():
                raise pairing.Failed("other", "no iOS version")
        except pairing.Failed as f:
            not_apples(f)
            if f.kind == "gone":
                return False, "No iPhone on the USB cable yet."
            raise StepProblem(setupproblem.phone(f)) from f
        logger.info("setup: the iPhone has iOS %s", ver)  # never its name: the log goes into reports for public issues
        if int(ver.split(".")[0]) < 27:
            raise SetupError(f"This iPhone has iOS {ver}. PhonyScreen needs iOS 27 or later: update the iPhone "
                             "in Settings › General › Software Update, then start setup again.")
        state["device"] = {**d, "UniqueDeviceID": udid}
        return True, f"{d.get('DeviceName') or 'iPhone'} · iOS {ver}"

    def trust() -> tuple[bool, str]:
        udid = plugged = None
        try:
            held = state.get("held")  # (it stays while Apple's service fails: the iPhone isn't asked again because of that)
            if held is not None:
                plugged = ask(pairing.cable).get(held["udid"])
                if plugged == held["plugged"] and not asked():
                    raise StepProblem(held["problem"])  # (nothing asks the iPhone again until then)
                state.pop("held")
            udid = here()
            if udid is None:
                return False, "Plug the iPhone in and unlock it."
            plugged = ask(pairing.cable).get(udid)
            ask(pairing.trust, udid, lambda: status(waiting_for_trust), stopped)
        except pairing.Stopped:
            return False, ""
        except pairing.Failed as f:
            not_apples(f)
            if f.kind == "gone":
                return False, "Plug the iPhone in and unlock it."
            problem = setupproblem.pairing(f)
            not_saved(f if f.kind in ("save", "kept") else None)
            if problem.hold:
                state["held"] = {"problem": problem, "udid": udid, "plugged": plugged}
            raise StepProblem(problem) from f
        not_saved(None)
        return True, "Trusted"

    def devmode() -> tuple[bool, str]:
        waiting = "Waiting for Developer Mode (the iPhone restarts once)."
        try:
            udid = here()
            if udid is None:
                return False, waiting
            on = ask(pairing.developer_mode, udid, not state.get("revealed"))  # (makes the switch appear in Settings)
            state["revealed"] = True
        except pairing.Failed as f:
            not_apples(f)
            if f.kind == "unpaired":
                trusted, detail = trust()
                return False, waiting if trusted else detail
            if f.kind == "gone":
                return False, waiting
            if f.kind == "locked":  # after the restart it needs one unlock first
                return False, "Unlock the iPhone. Just restarted? Then tap Turn On."
            if state.get("revealed"):  # the switch shows already: the restart cuts a question short now and then
                logger.info("setup: Developer Mode: no answer this time (%s)", f.code)
                return False, waiting
            raise StepProblem(setupproblem.developer_mode(f)) from f
        return on, "On" if on else waiting

    def image() -> tuple[bool, str]:
        # Right after Developer Mode the iPhone restarts: off the cable for a while, then it needs one
        # unlock before the PC may talk to it (Trust stays). Wait for both, then mount, watched.
        try:
            udid = here()
            if udid is None:
                return False, "Waiting for the iPhone on the cable. Restarting? Unlock it once it's back."
            ask(pairing.ready, udid)
        except pairing.Failed as f:
            logger.info("setup: disk image waits: %s (%s)", f.kind, f.code)
            not_apples(f)
            if f.kind == "unpaired":
                trusted, detail = trust()
                return False, "Checking the iPhone…" if trusted else detail
            if f.kind == "gone":
                return False, "Waiting for the iPhone on the cable. Restarting? Unlock it once it's back."
            if f.kind == "locked":
                return False, "Unlock the iPhone. Just restarted? It needs one unlock first."
            raise StepProblem(setupproblem.phone(f)) from f
        if stopped():  # (closed during the question above)
            return False, ""
        status("Adding the developer disk image to the iPhone…")
        outcome, out = mount_watched(lambda: bool(usb_devices()))
        if outcome == "ok":
            return True, "Mounted"
        logger.info("setup: disk image %s: %s", outcome, setupproblem.image_code(out))
        try:
            ask(pairing.cable)  # ("left the cable" and a failed mount look the same when Apple's service fails)
        except pairing.Failed as f:
            not_apples(f)
        if outcome == "gone":
            return False, "The iPhone left the cable (restarting?). Unlock it once it's back."
        if outcome == "timeout":
            return False, "That took too long. Trying again…"
        if damaged.in_output(out) and damaged.confirms(_error_line(out)):
            raise files_damaged()
        if "developer mode" in out.lower() or "DeveloperModeIsNotEnabled" in out:
            return False, "Developer Mode isn't on yet: unlock the iPhone and tap Turn On."
        raise StepProblem(setupproblem.image(out))

    def wifi() -> tuple[bool, str]:
        only_cable = usb_only(cfg)  # Settings › General: then it's no error here if the iPhone doesn't take it
        try:
            udid = here()
            if udid is None:
                return False, "Connect the iPhone with the cable again."
            changed = {} if cfg.get("udid") == udid else {"udid": udid}
            try:
                ask(pairing.wifi_on, udid)
                changed["wifi_enabled_for"] = udid
            finally:  # (which iPhone it is counts either way)
                if any(cfg.get(k) != v for k, v in changed.items()):
                    cfg.update(changed)
                    keep_phone(cfg)
        except pairing.Failed as f:
            not_apples(f)
            if only_cable:
                logger.info("setup: Wi-Fi access not turned on (%s): only the cable is used", f.code)
            elif f.kind == "unpaired":
                trusted, detail = trust()
                return False, "Checking the iPhone…" if trusted else detail
            elif f.kind == "gone":
                return False, "Connect the iPhone with the cable again."
            else:
                raise StepProblem(setupproblem.wifi(f)) from f
        return True, "PhonyScreen uses only the cable" if only_cable else "On"

    def notify() -> tuple[bool, str]:  # v0.4: paired over Bluetooth and sharing notifications (optional step)
        if sys.platform != "win32":
            return True, ""
        from phonyscreen import ancs

        status, name = ancs.probe(str((state.get("device") or {}).get("DeviceName") or ""))
        if status == "ready":
            return True, name
        return False, ancs.SETUP_STATUS.get(status, "Waiting for the iPhone.")

    def hello() -> tuple[bool, str]:  # v0.7 R13 (optional): the step's button asks Windows Hello and saves it
        from phonyscreen import hello as hellomod
        from phonyscreen.config import load_config

        if (load_config().get("settings") or {}).get("hello"):
            return True, "On"
        return False, hellomod.setup_note["text"] or hellomod.SETUP_WAITING

    # no administrator / firewall steps (2026-12-12): main() settled both before the window opened
    return {"apple": apple, "phone": phone, "trust": trust, "devmode": devmode, "image": image, "wifi": wifi,
            "notify": notify, "hello": hello}


ZIP_ADMIN_NOTE = ("This copy asks Windows for administrator rights each time it starts: the link to the iPhone "
                  "needs them. Installed with PhonyScreen-Setup.exe, it doesn't ask.")


def setup_notes() -> list[str]:
    """Said on setup's All set page: a copy without the Tunnel service asks for admin at every start."""
    return [] if USE_SERVICE or sys.platform != "win32" else [ZIP_ADMIN_NOTE]


def setup_warnings() -> dict[str, Callable[[], str]]:
    """Said on a setup step when it comes up (setupwin.SetupFlow.warnings)."""
    from phonyscreen import ancs
    from phonyscreen.setupwin import PHONE_LINK_NOTE

    return {"notify": lambda: PHONE_LINK_NOTE if ancs.phone_link_running() else ""}


def _this_copy_installed() -> bool:
    """Only the installed copy uses the tunnel service (2026-12-11, the Arm64 test): a zip copy on a PC
    that also has PhonyScreen installed ran without admin through the service, so it had no firewall
    rule (no video), its "Install PhonyScreen" couldn't write to Program Files, and it took over start
    at login. A zip copy asks for admin as it always did."""
    try:
        from phonyscreen import install

        return install.this_copy_installed()
    except Exception:  # noqa: BLE001
        return False


def cmd_setup(back: bool = False) -> int:
    """The setup window; when it's done, PhonyScreen starts. ``back``: PhonyScreen was open before ("Open setup" on "Couldn't
    connect"), so setup's own x goes back to it (0.9.2). Alt+F4, the installer and Windows shutting down end it."""
    from phonyscreen.setupwin import SetupFlow, SetupWindow

    cfg = load_config()
    back = back and bool(cfg.get("udid"))
    LEAVING_SETUP.clear()
    flow = SetupFlow({}, warnings=setup_warnings(), notes=setup_notes(), cable_only=usb_only(cfg))
    flow.checks = setup_checks(cfg, status=flow.set_status, asked=flow.take_again, stopped=flow.stopped,
                               not_saved=lambda f: setattr(flow, "not_saved", f))
    window = SetupWindow(flow, intro=not cfg.get("udid"))  # "Before you start" on a first setup
    if not window.run():
        if back and window.closed_by_x:
            return _back_from_setup(flow)
        logger.info("setup closed before it was finished")
        return 1
    create_shortcuts()
    return cmd_connect(False, None, [])


def _back_from_setup(flow: Any) -> int:
    """Setup was closed with its x: PhonyScreen again. What's still missing "Couldn't connect" says; the iPhone isn't asked for Trust."""
    logger.info("setup closed: back to PhonyScreen")
    LEAVING_SETUP.set()
    flow.join(2.0)
    from phonyscreen import secondstart

    try:
        way = secondstart.show_open_copy()  # started again from the Start menu meanwhile: that one
    except Exception:  # noqa: BLE001 - never without a window because of a question
        logger.exception("back from setup")
        way = secondstart.Way(False, "asking failed")
    logger.info("back from setup: %s (%s)", "the open window" if way.shown else "a new window", way.why)
    return 0 if way.shown else cmd_connect(False, None, [], after_setup=flow)


def cmd_connect(force_usb: bool, wifi_ip: Optional[str], viewer_args: list[str], after_setup: Any = None) -> int:
    """Open the viewer window right away; connecting happens in the background with progress shown
    in the window (no console needed), and again whenever the connection is lost."""
    global _status_cb
    cfg = load_config()
    if wifi_ip and usb_only(cfg):
        logger.info("--wifi isn't used: only the USB cable (Settings › General)")
        wifi_ip = None
    if wifi_ip:
        cfg["wifi_ip"] = wifi_ip
        save_config(cfg)
    tunnels = Tunnels(cfg, force_usb, wifi_ip)
    if after_setup is not None:
        tunnels.after_setup, tunnels.not_saved = True, after_setup.not_saved
    tunnels.start_early()  # connecting starts while the window loads (v0.7 R6)

    from phonyscreen import viewer

    try:
        return viewer.main(viewer_args, prepare=tunnels)
    finally:
        _status_cb = None
        tunnels.close()


LEAVE_SECONDS = 10.0


def leave(code: int, after: float = LEAVE_SECONDS) -> None:
    """The window has closed and everything is put away: the process ends within ``after``, whatever a worker thread still
    waits for (Python waits for those). Owner's log 2026-12-23: one stayed 53 s with no window."""
    def end() -> None:
        time.sleep(after)
        logger.warning("still running %.0f s after the window closed: ending now", after)
        logging.shutdown()
        os._exit(code)

    threading.Thread(target=end, daemon=True, name="leave").start()


def main(argv: Optional[list[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["selftest"]:  # used by CI: check the packaged app can load everything it needs
        import av
        import pygame

        from phonyscreen import viewer
        from phonyscreen.audio import AacEldDecoder, sdl_library

        from phonyscreen import lockdowntls

        lockdowntls.install()  # the phone's certificate check patches this build's pymobiledevice3
        diskimage.install()  # and so does the disk image's saved copy
        sdl_library()  # the sound output (audio.SdlOutput: SDL2.dll's audio through ctypes; Arm64 build)

        av.codec.CodecContext.create("hevc", "r")
        AacEldDecoder()
        if sys.platform == "win32":  # iPhone notifications over Bluetooth, the copies in Windows' list (v0.4)
            from winrt.windows.devices.bluetooth.genericattributeprofile import GattSession
            from winrt.windows.ui.notifications import ToastNotificationManager

            print(f"winrt ok ({GattSession.__name__}, {ToastNotificationManager.__name__})")
        print(f"SDL audio ok (SDL2.dll through ctypes, SDL {'.'.join(map(str, pygame.get_sdl_version()))})")
        try:  # (the old output, kept as the fallback where it is installed: x64)
            import sounddevice

            print(f"sounddevice {sounddevice.__version__} (PortAudio {sounddevice.get_portaudio_version()[1]})")
        except Exception as e:  # noqa: BLE001
            print(f"sounddevice not there ({type(e).__name__}): SDL only")
        print(
            f"selftest ok: PhonyScreen {__version__} ({viewer.__name__}), "
            f"PyAV {av.__version__}, pygame {pygame.version.ver}"
        )
        return 0
    if argv[:2] == ["gesturelab", "analyze"]:  # dev: summarize gesture lab recordings (no phone needed)
        from phonyscreen.gesturelab_analyze import main as analyze_main

        return analyze_main(argv[2:])
    if argv[:1] == ["--apply-update"]:  # the update helper: the new version replacing the old one (updater.py)
        from phonyscreen import logsetup as _ls
        from phonyscreen import updater

        _ls.setup(verbose=False, role="update-helper")
        return updater.helper_main(argv)
    if argv[:1] == ["--install-setup"]:  # v0.4: an installed copy's update, the one elevated step (updater.py)
        from phonyscreen import logsetup as _ls
        from phonyscreen import updater

        _ls.setup(verbose=False, role="install-setup")
        return updater.elevated_setup_main(argv, is_admin)
    if argv[:1] == ["tunnel-service"]:  # v0.4: the PhonyScreen Tunnel service (tunnelsvc.py); install / remove
        from phonyscreen import logsetup as _ls
        from phonyscreen import tunnelsvc

        _ls.setup(verbose=False, role="tunnel-service")
        if argv[1:2] == ["install"]:
            ensure_firewall_rule()  # the installer runs it as admin: the window then needs no rights for it
            if getattr(sys, "frozen", False):
                from phonyscreen import secondstart

                secondstart.mark_installed()  # the setup starts PhonyScreen next: that start asks no open copy
        return tunnelsvc.main(argv[1:], lambda args: pmd3_cmd(*args), pmd3_wait_cmd)
    if argv[:1] == ["close"]:  # the uninstaller: close a running PhonyScreen first
        from phonyscreen import logsetup as _ls

        _ls.setup(verbose=False, role="close")
        return cmd_close(for_setup=argv[1:2] == ["--setup"]) if sys.platform == "win32" else 0
    if argv[:1] == ["devdrive"]:  # dev: closed-loop test driver (see phonyscreen/devdrive.py)
        from phonyscreen.devdrive import main as devdrive_main

        return devdrive_main(argv[1:])
    from phonyscreen import secondstart

    if argv in ([], [secondstart.LOGIN]):  # before anything heavy is loaded, and before Windows' administrator question
        from phonyscreen import logsetup as _ls

        _ls.setup(verbose=False, role="launcher")
        way = secondstart.Way(False, secondstart.why_not(argv))
        if not way.why:
            try:
                way = secondstart.show_open_copy(login=bool(argv))
            except Exception as e:  # noqa: BLE001 - never without a window because of a question
                logger.exception("second start")
                way = secondstart.Way(False, f"asking failed: {type(e).__name__}")
        logger.info("second start: %s", f"no new window ({way.why})" if way.shown else f"a new window ({way.why})")
        if way.shown:
            return 0
        if argv:  # (nothing after this knows it, a restart by the updater included)
            argv, sys.argv = [], sys.argv[:1]
    from phonyscreen import lockdowntls

    lockdowntls.install()  # over the network, only the paired iPhone (its certificate) is talked to
    if argv[:1] == ["pmd3"]:  # pymobiledevice3 passthrough (the .exe calls itself this way)
        from pymobiledevice3.__main__ import main as pmd3_main

        from phonyscreen import tunnelsteps

        if tunnelsteps.wants(argv[1:]):  # a tunnel helper says each step and its timing (a hang shows where)
            tunnelsteps.install_quietly(argv[1:])
        if diskimage.wants(argv[1:]):  # a good copy of the developer disk image on this PC is used (0.9.2)
            diskimage.install_quietly()
        sys.argv = ["pymobiledevice3", *argv[1:]]
        return int(pmd3_main() or 0)
    if argv[:1] == ["pmd3-wait"]:  # a tunnel helper started ahead of time (standby.py): load, then wait
        from pymobiledevice3.__main__ import main as pmd3_main

        from phonyscreen.standby import read_command

        command = read_command(sys.stdin)
        if command is None:  # closed unused
            return 0
        from phonyscreen import tunnelsteps

        if tunnelsteps.wants(command):
            tunnelsteps.install_quietly(command)
        sys.argv = ["pymobiledevice3", *command]
        return int(pmd3_main() or 0)

    from phonyscreen import logsetup, winwindow

    dpi_mode = winwindow.make_dpi_aware()  # before any window or message box: sharp at 125 / 150 %
    logsetup.setup(verbose="-v" in argv or "--verbose" in argv, role="launcher")
    logger.debug("DPI awareness: %s", dpi_mode)

    parser = argparse.ArgumentParser(prog="phonyscreen", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", nargs="?", choices=["connect", "setup", "gesturelab"], default="connect")
    parser.add_argument("--usb", action="store_true", help="force USB")
    parser.add_argument("--wifi", metavar="IP", help="force Wi-Fi, trying this phone IP first")
    parser.add_argument("--version", action="version", version=f"PhonyScreen {__version__}")
    parser.add_argument("--back", action="store_true", help=argparse.SUPPRESS)  # setup, opened from PhonyScreen (viewer.setup_command)
    args, viewer_args = parser.parse_known_args(argv)

    global USE_SERVICE
    admin = is_admin()
    if sys.platform == "win32" and not admin and os.environ.get("PHONYSCREEN_NO_ELEVATE") == "1":
        logger.warning("PHONYSCREEN_NO_ELEVATE: running without administrator rights (tests only: no tunnel)")
    elif sys.platform == "win32" and not admin and _service_installed() and _this_copy_installed():
        USE_SERVICE = True
        logger.info("no administrator rights needed: the PhonyScreen Tunnel service makes the connection")
    elif sys.platform == "win32" and not admin:
        say("Administrator rights are needed for the tunnel; asking Windows...")
        if relaunch_as_admin(argv):
            logger.info("the elevated copy continues on its own (its lines follow under its own pid)")
            return 0
        say("Not elevated. Right-click PhonyScreen and choose 'Run as administrator'.")
        return 1

    global CONSOLE_HIDDEN
    CONSOLE_HIDDEN = hide_own_console() or no_console()
    if admin:  # the installer made the rule for the installed copy
        start_firewall_rule()  # beside the connecting: Tunnels waits for it once the tunnel is up
    try:
        first_run = args.command == "connect" and not load_config().get("udid") and not args.wifi
        if args.command == "setup" or first_run:
            firewall_rule_ready()
            return cmd_setup(back=True) if args.back else cmd_setup()
        if args.command == "gesturelab":  # dev: connect as usual and record a gesture session
            viewer_args = ["--lab", *viewer_args]
        return cmd_connect(args.usb, args.wifi, viewer_args)
    except Exception as e:
        logger.exception("PhonyScreen stopped")
        if CONSOLE_HIDDEN:
            if damaged.caused(e) and damaged.offer_setup():
                return 1
            offer_report(f"PhonyScreen stopped: {e}")
            # Ours was the message: raising on would show the packaged app's own "Unhandled exception in
            # script" box after it (2026-12-15: two boxes for one error), and the log has the traceback
            return 1
        raise
    finally:
        from phonyscreen import updater as _updater

        if (getattr(sys, "frozen", False) and not CONSOLE_HIDDEN and sys.stdin and sys.stdin.isatty()
                and not _updater.quitting_for_update):  # closing for an update: the helper waits for us to exit
            with contextlib.suppress(Exception):
                input("[PhonyScreen] Press Enter to close this window.")
