"""Report a bug (owner 2026-12-15): a log for a bug report, safe to post in a public GitHub issue.

``make_report`` writes ``PhonyScreen report YYYY-MM-DD HH.MM.zip`` to the user's Downloads: the end of the log
(``LOG_BYTES``, over ``phonyscreen.log.1`` and ``phonyscreen.log``), the end of ``crash.log`` and ``about.txt``
(version, build, Windows, the connection's details, the settings). Every text goes through ``Scrubber`` first: the
Windows user name and home folder, the PC's name, the iPhone's ID (UDID), IP and MAC addresses and e-mail
addresses become placeholders. The log never holds typed text, clipboard contents, notification text or photos
(SECURITY.md), so what's left is timings, kinds and errors. Nothing is sent anywhere: ``open_report`` shows the
zip in Explorer, for the user to look at, and opens the bug report form (``issue_url``) in the browser, with the
version, Windows and iPhone filled in. Settings › Help's "Report a bug" (Report a problem on About, then Send
feedback, earlier on 2026-12-15; renamed by the owner) and the "PhonyScreen stopped" box use it.

The addresses are fixed here, never read from outside.
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import os
import platform
import re
import sys
import time
import zipfile
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import urlencode

from phonyscreen import __version__

logger = logging.getLogger(__name__)

ISSUE_URL = "https://github.com/froglead-master/PhonyScreen/issues/new"
# Settings › Help's other two buttons
KNOWN_ISSUES_URL = ("https://github.com/froglead-master/PhonyScreen/issues?q=is%3Aissue+is%3Aopen"
                    "+label%3A%22known+issue%22")
SETUP_GUIDE_URL = "https://github.com/froglead-master/PhonyScreen/blob/main/docs/SETUP.md"
TEMPLATE = "bug_report.yml"
LOG_BYTES = 3_000_000  # the end of the log: a few sessions (zipped ~10 % of that)
CRASH_BYTES = 300_000
MIN_NAME = 3  # shorter names (a user called "me") would replace parts of ordinary words
# names that are also words the log uses ("not admin", "user"): replacing them would garble it, and they tell nothing
COMMON_NAMES = {"admin", "administrator", "user", "owner", "guest", "home", "pc", "test", "windows", "iphone",
                "phonyscreen", "workgroup", "azuread", "microsoftaccount", "desktop", "laptop"}

_UDID = re.compile(r"(?<![0-9A-Za-z])(?:[0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}|[0-9A-Fa-f]{40})(?![0-9A-Za-z])")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_MAC = re.compile(r"(?<![0-9A-Za-z:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Za-z:-])")
# not part of a longer dotted number (a version), but a sentence's full stop after it is fine ("to 10.0.0.7...")
_IPV4 = re.compile(r"(?<!\d)(?<!\d\.)((?:25[0-5]|2[0-4]\d|1?\d?\d)(?:\.(?:25[0-5]|2[0-4]\d|1?\d?\d)){3})(?!\d|\.\d)")
# IPv6: hex groups with "::" in them, or eight full groups (never a time of day: those have no "::" and 3 groups)
_IPV6 = re.compile(r"(?<![\w:.])(?:(?=[0-9A-Fa-f:]*::)[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}"
                   r"|[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4}){7})(?:%\w+)?(?![\w:])")
_KEEP_IPV4 = {"127.0.0.1", "0.0.0.0", "255.255.255.255"}


def _ipv4(m: re.Match) -> str:
    ip = m.group(1)
    if ip in _KEEP_IPV4:
        return ip
    a, b = (int(x) for x in ip.split(".")[:2])
    if a == 10:
        return "10.x.x.x"
    if a == 192 and b == 168:
        return "192.168.x.x"
    if a == 172 and 16 <= b <= 31:
        return "172.x.x.x"
    if a == 169 and b == 254:
        return "169.254.x.x"
    return "<ip>"


def _ipv6(m: re.Match) -> str:
    text = m.group(0)
    if text.strip(":") == "" or text in ("::1",):  # "::" alone, loopback
        return text
    if text.count(":") < 2 or not any(c.isdigit() or c.lower() in "abcdef" for c in text.replace(":", "")):
        return text
    head = text.split(":", 1)[0].lower()
    if head.startswith("fe80"):
        return "fe80::<ipv6>"
    if head[:2] in ("fc", "fd"):
        return "fd..::<ipv6>"  # the tunnel's private address
    return "<ipv6>"


def _word(name: str) -> re.Pattern:
    return re.compile(r"(?<![0-9A-Za-z])" + re.escape(name) + r"(?![0-9A-Za-z])", re.IGNORECASE)


class Scrubber:
    """Replaces what could tell who or where the user is with placeholders."""

    def __init__(self, names: Iterable[tuple[str, str]] = (), home: Optional[str] = None,
                 udids: Iterable[str] = ()) -> None:
        self._paths: list[tuple[re.Pattern, str]] = []
        if home and len(home) > 3:  # the home folder first, whole: C:\Users\name -> %USERPROFILE%
            for form in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
                self._paths.append((re.compile(re.escape(form), re.IGNORECASE), "%USERPROFILE%"))
        self._exact = [(_word(u), "<udid>") for u in udids if u and len(u) >= 8]
        self._names = [(_word(v), label) for v, label in names
                       if v and len(v.strip()) >= MIN_NAME and v.strip().lower() not in COMMON_NAMES]

    @classmethod
    def for_this_pc(cls, cfg: Optional[dict] = None) -> "Scrubber":
        cfg = cfg or {}
        env = os.environ
        names = [(env.get("USERNAME", ""), "<user>"), (env.get("COMPUTERNAME", ""), "<pc>"),
                 (env.get("USERDOMAIN", ""), "<domain>")]
        with contextlib.suppress(Exception):
            names.append((Path.home().name, "<user>"))
        udids = [str(cfg.get("udid") or "")] + [str(k) for k in (cfg.get("passcode_seen") or {})]
        home = env.get("USERPROFILE") or str(Path.home())
        return cls(names, home, udids)

    def __call__(self, text: str) -> str:
        for pat, rep in self._paths:
            text = pat.sub(rep, text)
        for pat, rep in self._exact:
            text = pat.sub(rep, text)
        text = _UDID.sub("<udid>", text)
        text = _EMAIL.sub("<email>", text)
        text = _MAC.sub("<mac>", text)
        text = _IPV6.sub(_ipv6, text)
        text = _IPV4.sub(_ipv4, text)
        for pat, rep in self._names:
            text = pat.sub(rep, text)
        return text


def tail_text(paths: Iterable[Path], limit: int) -> str:
    """The last ``limit`` bytes of the files read one after the other (older first), from a line start."""
    data = b""
    for p in paths:
        with contextlib.suppress(OSError):
            data += p.read_bytes()
    if len(data) > limit:
        data = data[-limit:]
        cut = data.find(b"\n")
        data = data[cut + 1:] if cut >= 0 else data
    return data.decode("utf-8", errors="replace")


def windows_name() -> str:
    if sys.platform != "win32":
        return platform.platform()
    v = sys.getwindowsversion()
    name = "Windows 11" if v.build >= 22000 else f"Windows {v.major}"
    with contextlib.suppress(Exception):
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as k:
            display = winreg.QueryValueEx(k, "DisplayVersion")[0]
            ubr = winreg.QueryValueEx(k, "UBR")[0]
            return f"{name} {display} (build {v.build}.{ubr})"
    return f"{name} (build {v.build})"


def system_facts() -> dict[str, str]:
    """What the bug report form asks for, about this PC and this copy."""
    from phonyscreen import install

    frozen = getattr(sys, "frozen", False)
    kind = "from source"
    if frozen:
        kind = "zip copy"
        with contextlib.suppress(Exception):
            if install.is_installed(Path(sys.executable).parent):
                kind = "installed"
    import sysconfig

    python = sysconfig.get_platform().replace("win-", "").replace("amd64", "x64")  # the build's own, not the PC's
    return {"version": __version__, "build": f"{kind}, {python} build on an {install.arch()} PC",
            "windows": windows_name()}


def about_text(facts: dict[str, str], connection: Iterable[tuple[str, str]] = (),
               settings: Optional[dict] = None) -> str:
    lines = ["PhonyScreen report", time.strftime("Made %Y-%m-%d %H:%M"), "",
             f"Version: {facts.get('version', '')}", f"Build: {facts.get('build', '')}",
             f"Windows: {facts.get('windows', '')}"]
    rows = list(connection)
    if rows:
        lines += ["", "Connection:"] + [f"  {k}: {v}" for k, v in rows]
    if settings:
        lines += ["", "Settings:", json.dumps(settings, indent=2, sort_keys=True, default=str)]
    return "\n".join(lines) + "\n"


def downloads_dir() -> Path:
    from phonyscreen import capture

    return capture.downloads_dir()


def make_report(log_path: Path, connection: Iterable[tuple[str, str]] = (), settings: Optional[dict] = None,
                cfg: Optional[dict] = None, folder: Optional[Path] = None,
                scrub: Optional[Scrubber] = None) -> Path:
    """Writes the report zip and returns its path. ``log_path`` = logsetup.log_path()."""
    scrub = scrub or Scrubber.for_this_pc(cfg)
    folder = folder or downloads_dir()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H.%M")
    path = folder / f"PhonyScreen report {stamp}.zip"
    n = 2
    while path.exists():
        path = folder / f"PhonyScreen report {stamp} ({n}).zip"
        n += 1
    log = tail_text([log_path.with_name(log_path.name + ".1"), log_path], LOG_BYTES)
    crash = tail_text([log_path.with_name("crash.log")], CRASH_BYTES)
    about = about_text(system_facts(), connection, settings)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("about.txt", scrub(about))
        z.writestr("phonyscreen.log", scrub(log) if log else "(no log)\n")
        if crash.strip():
            z.writestr("crash.log", scrub(crash))
    path.write_bytes(buf.getvalue())
    logger.info("report: saved (%d KB)", len(buf.getvalue()) // 1024)
    return path


def issue_url(facts: dict[str, str], connection: Iterable[tuple[str, str]] = ()) -> str:
    """The bug report form with what we know filled in (the form's field ids, .github/ISSUE_TEMPLATE)."""
    rows = dict(connection)
    params = {"template": TEMPLATE, "version": facts.get("version", ""),
              "windows": f"{facts.get('windows', '')}, {facts.get('build', '')}".strip(", ")}
    phone = ", ".join(x for x in (rows.get("iPhone", ""), f"iOS {rows['iOS']}" if rows.get("iOS") else "") if x)
    if phone:
        params["iphone"] = phone
    return ISSUE_URL + "?" + urlencode(params)


def open_page(url: str) -> None:
    import webbrowser

    with contextlib.suppress(Exception):
        webbrowser.open(url)


def open_report(path: Path, url: str) -> None:
    """Shows the zip in Explorer (selected) and opens the form in the browser."""
    if sys.platform == "win32":
        import subprocess

        with contextlib.suppress(Exception):
            subprocess.Popen([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe"),
                              "/select,", str(path)])
    import webbrowser

    with contextlib.suppress(Exception):
        webbrowser.open(url)


def report_now(connection: Iterable[tuple[str, str]] = (), settings: Optional[dict] = None) -> Path:
    """Makes the report and opens it with the form (the window's button, the "stopped" box)."""
    from phonyscreen import config, logsetup

    cfg: dict[str, Any] = {}
    with contextlib.suppress(Exception):
        cfg = config.load_config()
    rows = list(connection)
    path = make_report(logsetup.log_path(), rows, settings, cfg)
    open_report(path, issue_url(system_facts(), rows))
    return path
