"""Report an issue (owner 2026-12-15): a log for a bug report, safe to post in a public GitHub issue.

``make_report`` writes ``PhonyScreen report YYYY-MM-DD HH.MM.zip`` to the user's Downloads: the end of the log
(``LOG_BYTES``, over ``phonyscreen.log.1`` and ``phonyscreen.log``), the end of ``crash.log`` and ``about.txt``
(version, build, Windows, the connection's details, the settings). Every text goes through ``Scrubber`` first: the
Windows user name and home folder, the PC's name, the iPhone's name and ID (UDID), IP and MAC addresses and e-mail
addresses become placeholders. (The iPhone's name isn't logged since 0.9.1; older lines still hold it, ``phone_names``.) The log never holds typed text, clipboard contents, notification text or photos
(SECURITY.md), so what's left is timings, kinds and errors; ``about.txt`` adds the keyboard layouts (#223). Nothing
is sent anywhere. Settings › Help's "Report an issue" (Report a problem on About, Send feedback, Report a bug, all
on 2026-12-15; the last rename from the UX review) calls ``save_report``, and the window's report card offers the
form (``issue_url``: version, Windows and iPhone filled in), the zip in Explorer (``show_file``) and an e-mail to
``SUPPORT_EMAIL`` (``email_url``). The "PhonyScreen stopped" box has no window for the card: ``report_now`` shows
the zip and opens the form at once.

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
import unicodedata
import zipfile
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import quote, urlencode

from phonyscreen import TEST_BUILD, __version__, logwords

logger = logging.getLogger(__name__)

ISSUE_URL = "https://github.com/froglead-master/PhonyScreen/issues/new"
SUPPORT_EMAIL = "support@froglead.com"  # the card's "No GitHub account?" line (owner 2026-12-15)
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
# up to 0.9.0 setup logged the iPhone's name, "setup: phone done (NAME · iOS 27.3)", and its Bluetooth name, "setup: notify done
# (NAME)". A name can hold anything, ")" and " · iOS 5" too: all of the record counts, up to the next one's date
_SETUP_NAME = re.compile(r"(setup: (phone|notify) done) \(((?:(?!\n\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} \[).)*)", re.DOTALL)
_IOS_END = re.compile(r" · iOS (\d[\d.]*)\Z")
# an iPhone called like one of the log's own words: only setup's lines are cleaned, or the log couldn't be read any more
LOG_WORDS = {"phone", "setup", "ios", "apple", "info", "warning", "error", "usb", "wifi", "wi-fi", "done", "notify", "tunnel", "the"}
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


def _setup_name(m: re.Match) -> tuple[str, str]:
    """(the iPhone's name, " · iOS 27.3" or "") from one of setup's lines."""
    body = m.group(3).rstrip().removesuffix(")")
    ios = _IOS_END.search(body) if m.group(2) == "phone" else None  # (a Bluetooth name may end like that itself)
    return (body[:ios.start()], ios.group(0)) if ios else (body, "")


def _hide_setup_name(m: re.Match) -> str:
    body = m.group(3)
    return f"{m.group(1)} (<iphone-name>{_setup_name(m)[1]}){body[len(body.rstrip()):]}"


def phone_names(log: str) -> set[str]:
    """The iPhone's names (its own and the one over Bluetooth) that setup's older lines hold."""
    return {name for m in _SETUP_NAME.finditer(log) if (name := _setup_name(m)[0].strip())}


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
        self._phones: list[re.Pattern] = []
        self._apps: list[re.Pattern] = []

    def know_apps(self, ids: Iterable[str]) -> None:
        """Apps' IDs from older lines (logwords.app_ids), to replace wherever they stand."""
        self._apps = [_word(i) for i in sorted(ids, key=len, reverse=True) if "." in i]

    def know_phones(self, names: Iterable[str]) -> None:
        """iPhones' names to replace wherever they stand (setup's own lines are cleaned without knowing them)."""
        forms: set[str] = set()
        for name in names:
            if len(name) < MIN_NAME or name.casefold() in COMMON_NAMES | LOG_WORDS:
                continue
            for n in (name, name.replace("\u2019", "'"), name.replace("'", "\u2019")):  # iOS writes "Jane\u2019s iPhone"
                forms |= {n, unicodedata.normalize("NFC", n), unicodedata.normalize("NFD", n)}
        self._phones = [_word(n) for n in sorted(forms, key=len, reverse=True)]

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
        text = _SETUP_NAME.sub(_hide_setup_name, text)  # first: the user's name in it would be replaced otherwise, the rest not
        for pat, rep in self._paths:
            text = pat.sub(rep, text)
        text = logwords.paths(logwords.old_lines(text))
        for pat in self._phones:
            text = pat.sub("<iphone-name>", text)
        for pat in self._apps:
            text = pat.sub(logwords.APP, text)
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
    return {"version": f"{__version__} ({TEST_BUILD})", "build": f"{kind}, {python} build on an {install.arch()} PC",
            "windows": windows_name()}


def about_text(facts: dict[str, str], connection: Iterable[tuple[str, str]] = (),
               settings: Optional[dict] = None) -> str:
    lines = ["PhonyScreen report", time.strftime("Made %Y-%m-%d %H:%M"), "",
             f"Version: {facts.get('version', '')}", f"Build: {facts.get('build', '')}",
             f"Windows: {facts.get('windows', '')}"]
    layouts = keyboard_layouts()
    if layouts:  # #223: typing goes wrong with some layouts; the first thing to ask a reporter (UX review)
        lines.append("Keyboard layouts: " + ", ".join(layouts))
    rows = list(connection)
    if rows:
        lines += ["", "Connection:"] + [f"  {k}: {v}" for k, v in rows]
    if settings:
        lines += ["", "Settings:", json.dumps(settings, indent=2, sort_keys=True, default=str)]
    return "\n".join(lines) + "\n"


def _layout_names() -> dict[str, str]:
    """Windows' keyboard layouts by KLID ("0000041F") and by their "Layout Id" ("@0011"): their English names."""
    names: dict[str, str] = {}
    with contextlib.suppress(Exception):
        import winreg

        root = r"SYSTEM\CurrentControlSet\Control\Keyboard Layouts"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as k:
            i = 0
            while True:
                try:
                    klid = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                with contextlib.suppress(OSError), winreg.OpenKey(k, klid) as sub:
                    text = str(winreg.QueryValueEx(sub, "Layout Text")[0])
                    names[klid.upper()] = text
                    with contextlib.suppress(OSError):
                        names["@" + str(winreg.QueryValueEx(sub, "Layout Id")[0]).upper()] = text
    return names


def layout_name(hkl: int, names: dict[str, str]) -> str:
    """A keyboard layout handle as "language: layout" ("tr-TR: Turkish Q"); its ids when Windows has no name."""
    lang, dev = hkl & 0xFFFF, (hkl >> 16) & 0xFFFF
    locale = f"{lang:04x}"
    with contextlib.suppress(Exception):
        import ctypes

        buf = ctypes.create_unicode_buffer(85)
        if ctypes.WinDLL("kernel32").LCIDToLocaleName(lang, buf, 85, 0):
            locale = buf.value
    if dev & 0xF000 == 0xF000:  # a layout id: the KLID whose "Layout Id" it is
        name = names.get(f"@{dev & 0x0FFF:04X}")
    else:
        name = names.get(f"{dev:08X}") or names.get(f"{lang:08X}")
    return f"{locale}: {name}" if name else f"{locale}: {hkl & 0xFFFFFFFF:08x}"


def keyboard_layouts() -> list[str]:
    """The PC's keyboard layouts, the one in use first ("(in use)"). Not what was typed: only which keyboard."""
    if sys.platform != "win32":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32")
        user32.GetKeyboardLayoutList.argtypes = (ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))
        user32.GetKeyboardLayoutList.restype = ctypes.c_int
        user32.GetKeyboardLayout.argtypes = (wintypes.DWORD,)
        user32.GetKeyboardLayout.restype = ctypes.c_void_p
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        n = user32.GetKeyboardLayoutList(0, None)
        arr = (ctypes.c_void_p * max(1, n))()
        n = user32.GetKeyboardLayoutList(n, arr)
        hkls = [int(h or 0) for h in arr[:n]]
        active = int(user32.GetKeyboardLayout(user32.GetWindowThreadProcessId(user32.GetForegroundWindow(), None))
                     or 0)
    except Exception:
        return []
    names = _layout_names()
    ordered = ([active] if active in hkls else []) + [h for h in hkls if h != active]
    return [layout_name(h, names) + (" (in use)" if h == active else "") for h in ordered]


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
    logs = [log_path.with_name(log_path.name + ".1"), log_path]
    whole = tail_text(logs, sys.maxsize)  # (all of it: setup may have run long before the end)
    scrub.know_phones(phone_names(whole))
    scrub.know_apps(logwords.app_ids(whole))
    log = tail_text(logs, LOG_BYTES)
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
    show_file(path)
    open_page(url)


def email_url(facts: dict[str, str], connection: Iterable[tuple[str, str]], path: Path) -> str:
    """A new e-mail to ``SUPPORT_EMAIL`` for someone without a GitHub account: what we know filled in, and where
    the zip is (a mailto: link can't attach it; the user does). Spaces as %20: mail apps show "+" as it is."""
    rows = dict(connection)
    phone = ", ".join(x for x in (rows.get("iPhone", ""), f"iOS {rows['iOS']}" if rows.get("iOS") else "") if x)
    body = "\n".join(["What happened:", "", "", "How to make it happen again:", "", "",
                      f"PhonyScreen {facts.get('version', '')}", f"{facts.get('windows', '')}, {facts.get('build', '')}"]
                     + ([f"iPhone: {phone}"] if phone else [])
                     + ["", f"Please attach the report from your Downloads folder: {path.name}"])
    query = urlencode({"subject": f"PhonyScreen {facts.get('version', '')}: issue report", "body": body},
                      quote_via=quote)
    return f"mailto:{SUPPORT_EMAIL}?{query}"


def show_file(path: Path) -> None:
    """The zip, selected in Explorer."""
    if sys.platform == "win32":
        import subprocess

        with contextlib.suppress(Exception):
            subprocess.Popen([os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe"),
                              "/select,", str(path)])


def save_report(connection: Iterable[tuple[str, str]] = (), settings: Optional[dict] = None) -> Path:
    """The report zip in Downloads, opening nothing (the window's card offers the form, the file and e-mail)."""
    from phonyscreen import config, logsetup

    cfg: dict[str, Any] = {}
    with contextlib.suppress(Exception):
        cfg = config.load_config()
    return make_report(logsetup.log_path(), list(connection), settings, cfg)


def report_now(connection: Iterable[tuple[str, str]] = (), settings: Optional[dict] = None) -> Path:
    """Makes the report and opens it with the form: the "stopped" box, which has no window for the card."""
    rows = list(connection)
    path = save_report(rows, settings)
    open_report(path, issue_url(system_facts(), rows))
    return path
