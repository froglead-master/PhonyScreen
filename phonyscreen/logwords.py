"""What the log may say about folders, apps and photos (0.9.1): it goes into reports for public issues (report.py).

Two users: the log file's formatter (logsetup.py) runs ``paths`` over each line, and a report runs ``old_lines`` and
``paths`` over everything, because older lines still hold app IDs, folders and photo counts. Only the standard library,
no state, and never an exception for any text.

Folders: a path under Program Files, Windows or PhonyScreen's own AppData folder stays; of any other only the kind is left
(``STANDARD`` / ``CHOSEN`` / ``FOLDER``) and, where it's one of PhonyScreen's, the file. Names in it can be the user's, their
employer's ("OneDrive - Example Company") or a project's.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

STANDARD, CHOSEN, FOLDER = "<standard folder>", "<chosen folder>", "<folder>"
APP, SHORT = "<app>", "<short-name>"

_RECORD = r"\n\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} \["  # the next log record: an error's text can have several lines
_REST = rf"((?:(?!{_RECORD}).)*)"
# where a path starts: "C:\", "C:/", "%USERPROFILE%\", "\\server\" (each backslash may be doubled, as in argv)
_START = r"""(?:(?<![A-Za-z0-9])[A-Za-z]:(?=[\\/])|%USERPROFILE%(?=[\\/])|(?<![^\s"'(\[=])\\{2,4}(?=[^\\/\s.?][^\\/\n]*\\))"""
_QUOTED = re.compile(rf"\"({_START}[^\"\n]*)\"|'({_START}[^'\n]*(?:'(?=[^'\n]*\\)[^'\n]*)*)'")  # (an apostrophe in a name: a backslash follows)
_BARE = re.compile(rf"{_START}(?:(?!{_START})[^\"\n<>|*?])*")
_HOME = re.compile(r"""(?<![A-Za-z0-9])[A-Za-z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/)(?!Public\b)"""
                   r"""(?:[^\\/"\n<>|:*?]+(?=[\\/])|[^\\/\s"';,)\]<>|:*?]+)""", re.IGNORECASE)
# Windows' short form of a name ("JANEDO~1", for a program that asked for it), anywhere in a path
_SHORT = re.compile(r"""(?:(?<=[\\/])[^\\/\s"'<>|:*?]{1,8}~\d{1,6}|(?<![^\s"'(\[=])[^\\/\s"'<>|:*?]{1,8}~\d{1,6}(?=[\\/]))(?:\.[^\\/\s"'.,;)\]]{1,3}(?![^\\/\s"',;)\]]))?""")
_SYSTEM = re.compile(r"[a-z]:\\(?:windows|program files(?: \(x86\))?|programdata)(?:\\|$)")
_OWN_DATA = re.compile(r"%userprofile%\\appdata\\(?:roaming|local|local\\temp)\\phon(?:yscreen|epane)")
_MEDIA = re.compile(r"%userprofile%\\(?:pictures|videos|downloads)(?:\\(?:phonyscreen|iphone))?(?:\\phonyscreen [^\\]*)?")
_ICON = re.compile(r"""(app-icons\\{1,2})[^\\"'\n]+?(\.png)""", re.IGNORECASE)
# what may follow a folder's placeholder: a file of ours (a traceback's module, a build, a screenshot)
_OUR_FILE = re.compile(r"\\((?:phonyscreen\\\w+|site-packages(?:\\[\w.-]+)+|python3\d+\\lib(?:\\(?:asyncio|concurrent|futures|logging|ctypes))*\\\w+|phonyscreen)\.pyw?"
                       r"|pythonw?\.exe"
                       r"|phonyscreen(?:setup|windows|arm64|x64|report|[\d .()_-])*\.(?:exe|zip|png|mp4|log|json))$", re.IGNORECASE)


def _tidy(path: str) -> str:
    flat = re.sub(r"[\\/]+", r"\\", path)
    low = flat.lower()
    if _SYSTEM.match(low):
        return path
    if _OWN_DATA.match(low):
        return _ICON.sub(rf"\1{APP}\2", path)
    kind = STANDARD if _MEDIA.fullmatch(low) else FOLDER
    ours = _OUR_FILE.search(flat)
    return kind + ("\\" + ours.group(1) if ours else "")


def _bare(m: re.Match) -> str:
    """A path without quotes: a name can have spaces, commas and brackets, so it goes on to a colon (never in one) or the line's end.
    Rather too much taken out than a part of a name left."""
    text = m.group(0)
    at = text.rfind("/" if re.match(r"(?:[A-Za-z]:|%USERPROFILE%)/", text) else "\\") + 1
    end = re.search(r": |[)\]]*\s*$", text[at:])
    cut = at + (end.start() if end else len(text) - at)
    return _tidy(text[:cut]) + text[cut:]


def paths(text: str) -> str:
    """``text`` with every path in it cut down to what may be told (the module's docstring)."""
    if "\\" not in text and ":/" not in text and "%/" not in text:
        return text
    out = []
    for line in text.split("\n"):
        if "\\" in line or ":/" in line or "%/" in line:
            line = _HOME.sub("%USERPROFILE%", line)
            line = _QUOTED.sub(lambda m: m.group(0)[0] + _tidy(m.group(1) or m.group(2)) + m.group(0)[0], line)
            line = _SHORT.sub(SHORT, _BARE.sub(_bare, line))
        out.append(line)
    return "\n".join(out)


def folder(path: object) -> str:
    """For new lines: "the standard folder" (Pictures, Videos, Downloads where Windows puts them), "Program Files", or
    "a folder the user chose" (moved in Windows, by OneDrive, or picked)."""
    text = str(path)
    home = str(Path.home())
    if os.path.normcase(text).startswith(os.path.normcase(home) + os.sep):
        text = "%USERPROFILE%" + text[len(home):]
    low = _HOME.sub("%USERPROFILE%", text).replace("/", "\\").rstrip("\\").lower()
    if _SYSTEM.match(low):
        return "Program Files" if "program files" in low else "a system folder"
    return "the standard folder" if _MEDIA.fullmatch(low) else "a folder the user chose"


def error(e: BaseException) -> str:
    """An error that may name an app in its words: only its class and number."""
    number = getattr(e, "winerror", None) or getattr(e, "code", None) or getattr(e, "errno", None)
    return type(e).__name__ + (f" {number}" if isinstance(number, int) else "")


# --- older lines -----------------------------------------------------------------------------------------------------------
_OPENING = re.compile(rf"(apps: opening ){_REST}", re.DOTALL)
_NOT_OPENED = re.compile(rf"(apps: (?:couldn't open|no icon for) )(\S+?): {_REST}", re.DOTALL)
_FROM_NOTE = re.compile(rf"(notifications: the app didn't open \(){_REST}", re.DOTALL)
_PHOTO_COUNTS = re.compile(r"photos: \d+ hidden, \d+ recently deleted(?:, (\d+ pages read))?, \d+ assets in ")
_JPEG = re.compile(r"(?<![.\w])(photos: ).+( -> JPEG in \d)")  # every conversion, by file name
_AT = r"(?=[A-Za-z]:[\\/]|\\\\|%USERPROFILE%[\\/])"
_PLACES = [re.compile(p, re.MULTILINE) for p in (
    rf"(screenshot saved: ){_AT}(.+)( \(\d+ KB\)(?:, copied)?\r?)$",
    rf"(recording to ){_AT}(.+?)(\r?)$",
    rf"(recording saved: ){_AT}(.+)( \(\d[\d.]* s, [^()]*\)\r?)$",
    rf"(photos: saved \d+ of \d+ to ){_AT}(.+)( \(\d+ failed\)\r?)$",
    rf"(old copies: (?:removed|kept|an earlier copy is in) ){_AT}(.+?)(\r?)$",
    rf"(old copies: \d+ file\(s\) in ){_AT}(.+)( couldn't be removed\r?)$",
    rf"(old copies: the shortcuts started ){_AT}(.+)(; pointing them here\r?)$",
    rf"(install: couldn't remove the zip copy in ){_AT}(.+)(: [^:\\]*)$")]
_CLASS = re.compile(r"[A-Z]\w*(?:Error|Exception|Gone)\b")


def _class(text: str) -> str:
    m = _CLASS.match(text)
    return m.group(0) if m else "an error"


def _tail(text: str) -> str:
    return text[len(text.rstrip()):]


def _place(m: re.Match) -> str:
    low = _HOME.sub("%USERPROFILE%", m.group(2)).replace("/", "\\").lower()
    if _SYSTEM.match(low):
        return m.group(0)
    return m.group(1) + (STANDARD if _MEDIA.fullmatch(low) else CHOSEN) + m.group(3)


def app_ids(log: str) -> set[str]:
    """The apps' IDs in older lines, to replace wherever else they stand."""
    return {m.group(2).strip() for pat in (_OPENING, _NOT_OPENED) for m in pat.finditer(log)} - {"", APP}


def old_lines(text: str) -> str:
    """Older log lines without the app, the folder, the photo counts and the converted photo's name they held."""
    text = _OPENING.sub(lambda m: m.group(1) + APP + _tail(m.group(2)), text)
    text = _NOT_OPENED.sub(lambda m: f"{m.group(1)}{APP}: {_class(m.group(3))}{_tail(m.group(3))}", text)
    text = _FROM_NOTE.sub(lambda m: f"{m.group(1)}{_class(m.group(2))}){_tail(m.group(2))}", text)
    text = _PHOTO_COUNTS.sub(lambda m: "photos: " + (m.group(1) or "read") + " in ", text)
    text = _JPEG.sub(r"\1one\2", text)
    for pat in _PLACES:
        text = pat.sub(_place, text)
    return text
