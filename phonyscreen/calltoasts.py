"""Calls as Windows' own notifications (0.9.2; Settings › Notifications › Show messages and calls as: Windows' notifications).

``WindowsCalls`` = the rules, on the window's thread, without anything of Windows in it. ``CallToaster`` = the thread that talks to
Windows. ``notify.NotificationCenter`` still knows every call; what's here only decides where it shows. Decided by the owner on 25
and 28 December 2026, after two tries by hand with made-up calls:

- The whole call stays in Windows' notifications: ringing (Decline, Answer), then the running time (Hang Up, Hide). Every change is a
  new notification under a new name: a changed one sometimes stayed invisible, and a click on a "pendingUpdate" one never arrived as
  its button.
- For ``GUARD`` s after one appears, changes or moves its buttons do nothing (a double click on Answer would hang up): Windows takes
  the notification away with the click, so it's shown again. The time of the click counts, not when we get to it.
- x or Hide during the call: quietly into Windows' list, with Hang Up. x while it rings: it stays in the list only while it rings.
- Windows takes a call away by itself: within ``AT_ONCE`` s it doesn't show this call (Do Not Disturb without calls, 40 ms): our card
  does, and Windows isn't asked again for it. Later: shown once more, then the card. (Without this rule: 298 times in 11 s.) The
  quiet ones for the list go "by itself" at once too: normal.
- Never both for the same call. No name or number of a caller gets into the log."""

from __future__ import annotations

import contextlib
import logging
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional
from xml.sax.saxutils import escape, quoteattr

logger = logging.getLogger(__name__)

GUARD = 1.0
AT_ONCE = 1.0
ANSWER_WAIT = 4.0  # s after Answer: the iPhone still rings, so it's shown again (the click took it away)
MAX_SHOWS = 6  # times one call is shown without a click in between, whatever happens: then its card
RINGS = "iPhone call · sound on the iPhone"
BUTTONS = {"ringing": (("Decline", "decline", "decline"), ("Answer", "answer", "answer")),
           "call": (("Hang Up", "hangup", "decline"), ("Hide", "hide", "hide"))}  # words, action, icon
# plain buttons, coloured icons (the owner's pick B): (answer, decline / hang up, hide) by Windows' own mode
COLORS = {"dark": ((108, 203, 95), (255, 120, 130), (255, 255, 255)), "light": ((16, 124, 16), (196, 43, 28), (26, 26, 26))}


def clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


@dataclass
class _Call:
    name: str
    kind: str  # ringing / call
    started: float  # wall time
    tag: Optional[str] = None  # its notification's name at Windows now
    since: float = 0.0  # when that one was shown
    guard: float = 0.0  # its buttons do nothing until then
    quiet: bool = False  # only in Windows' list (x or Hide during the call)
    away: bool = False  # x while it rang: in the list until it stops ringing, then nowhere
    stopped: bool = False  # it doesn't ring any more; "in a call" may follow
    again: bool = False  # Windows took it away by itself once already
    card: bool = False  # our card shows it, for good
    shows: int = 0
    answered: Optional[float] = None
    second: int = -1


class WindowsCalls:
    """``toaster``: show(tag, name, line, kind, quiet), time(tag, line), remove(tag). ``press(key, action)``: Answer, Decline or Hang
    Up was clicked. ``changed()``: a call's card shows from now on."""

    def __init__(self, toaster: Any, press: Callable[[str, str], None], changed: Callable[[], None]) -> None:
        self.toaster, self.press, self.changed = toaster, press, changed
        self.calls: dict[str, _Call] = {}
        self.now: Callable[[], float] = time.monotonic
        self._n = 0

    def holds(self, key: str) -> bool:
        """This call is Windows' to show: no card."""
        c = self.calls.get(key)
        return c is not None and not c.card

    # -- from the iPhone --------------------------------------------------------------------------------------------------------------
    def put(self, key: str, name: str, kind: str, started: float) -> None:
        """A call is new, or changed (answered, or its name came later)."""
        c = self.calls.get(key)
        if c is None:
            c = self.calls[key] = _Call(name, kind, started)
        else:
            same, was = (c.name, c.kind) == (name, kind) and not c.stopped, c.kind
            c.name, c.kind, c.started, c.stopped = name, kind, started, False
            if same or c.card:
                return
            if kind == "call" and was == "ringing":
                c.answered = None
                if c.away:  # put away here and answered on the iPhone: out of the list, and that's it
                    self._out(c)
                    return
        self._show(c)

    def stopped(self, key: str) -> None:
        """It doesn't ring any more: off the screen and out of the list at once."""
        c = self.calls.get(key)
        if c is not None:
            c.stopped, c.answered = True, None
            self._out(c)

    def take(self, key: str) -> None:
        """It's over."""
        c = self.calls.pop(key, None)
        if c is not None:
            self._out(c)

    def all_to_cards(self, why: str) -> None:
        for c in self.calls.values():
            self._to_card(c, why)

    # -- from Windows -------------------------------------------------------------------------------------------------------------------
    def event(self, tag: str, what: str, at: float) -> None:
        """``at``: when Windows reported it (time.monotonic)."""
        key, c = next(((k, c) for k, c in self.calls.items() if c.tag == tag), (None, None))
        if key is None or c is None or c.card:
            return  # one that was replaced, or its call is over
        if what == "up":  # really handed to Windows now (its thread may have been busy)
            c.since, c.guard = max(c.since, at), max(c.guard, at + GUARD)
        elif what in ("failed", "off"):
            self._to_card(c, "Windows didn't take it" if what == "failed" else "PhonyScreen's notifications are turned off in Windows")
        elif what == "gone:0":  # x
            if c.kind == "ringing":
                logger.info("notifications: a ringing call put away (x)")
                c.away = True
            elif not c.quiet:
                logger.info("notifications: a call goes quietly into Windows' list (x)")
                c.shows, c.quiet = 0, True
                self._show(c)
            self._moved()
        elif what == "gone:2":  # by itself
            if c.quiet or c.away:
                return
            lasted = at - c.since
            if lasted < AT_ONCE or c.again:
                self._to_card(c, f"Windows took it away by itself after {lasted:.2f} s")
            else:
                logger.info("notifications: Windows took a call away by itself after %.0f s: once more", lasted)
                c.again = True
                self._show(c)
        elif what.startswith("press:"):
            self._pressed(key, c, what[6:], at)

    def _pressed(self, key: str, c: _Call, action: str, at: float) -> None:
        """Windows has taken the notification away with the click, also out of its list."""
        c.shows = 0
        hidden = c.quiet or c.away
        if at < c.guard and not hidden:
            logger.info("notifications: a click on a call came too early (%.2f s): shown again", at - (c.guard - GUARD))
            self._show(c)
        elif action == "answer" and c.kind == "ringing":
            c.away, c.answered = False, at
            self._moved()
            self.press(key, "answer")
        elif action in ("decline", "hangup"):
            self.press(key, action)  # (the call goes with it: ``take``)
        elif action == "hide" and c.kind == "call":
            c.quiet = True
            self._show(c)
        else:  # the notification itself, or a button of the state before: opens nothing, and it stays
            self._show(c)

    # -- time --------------------------------------------------------------------------------------------------------------------------------
    def tick(self, now: float, wall: float) -> None:
        for c in self.calls.values():
            if c.card:
                continue
            if c.kind == "call" and c.tag is not None:
                s = int(wall - c.started)
                if s != c.second:
                    c.second = s
                    self.toaster.time(c.tag, clock(s))
            elif c.answered is not None and now - c.answered > ANSWER_WAIT:
                c.answered = None
                logger.info("notifications: the iPhone still rings after Answer: shown again")
                self._show(c)

    def moved(self) -> None:
        """Another notification of ours went: the ones above it move down."""
        self._moved()

    # -- inside ------------------------------------------------------------------------------------------------------------------------------
    def _moved(self) -> None:
        for c in self.calls.values():
            c.guard = max(c.guard, self.now() + GUARD)

    def _out(self, c: _Call) -> None:
        if c.tag is not None:
            self.toaster.remove(c.tag)
            c.tag = None
            self._moved()

    def _show(self, c: _Call) -> None:
        if c.shows >= MAX_SHOWS:  # (a safety net: no rule above gets here)
            self._to_card(c, f"shown {c.shows} times")
            return
        self._out(c)
        self._n += 1
        c.tag, c.since, c.shows = f"{os.getpid():x}-{self._n}", self.now(), c.shows + 1
        c.second = int(time.time() - c.started)
        quiet = c.quiet or c.away
        logger.info("notifications: %s %s", "a ringing call" if c.kind == "ringing" else "a call",
                    "in Windows' list only" if quiet else "as a Windows notification")
        self.toaster.show(c.tag, c.name, RINGS if c.kind == "ringing" else clock(c.second), c.kind, quiet)
        self._moved()

    def _to_card(self, c: _Call, why: str) -> None:
        if c.card:
            return
        self._out(c)
        c.card = True
        logger.info("notifications: a call shows as a card (%s)", why)
        self.changed()


# -- Windows ---------------------------------------------------------------------------------------------------------------------------------
def windows_mode() -> str:
    """Windows' own mode (its notifications follow it, not the apps' mode), asked for each one."""
    with contextlib.suppress(Exception):
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return "light" if winreg.QueryValueEx(k, "SystemUsesLightTheme")[0] else "dark"
    return "light"


def call_xml(name: str, kind: str, face: Optional[Path] = None, icons: Optional[dict[str, Path]] = None) -> str:
    """``{line}`` = what changes every second (NotificationData). ``useButtonStyle``: without it Windows stacks the buttons."""
    name = name.replace("{", "(").replace("}", ")")  # (braces would name such data)
    logo = f'<image placement="appLogoOverride" hint-crop="circle" src={quoteattr(face.as_uri())}/>' if face is not None else ""
    acts = "".join(f'<action content={quoteattr(words)} arguments="{action}"'
                   + (f" imageUri={quoteattr(icons[icon].as_uri())}" if icons else "") + "/>" for words, action, icon in BUTTONS[kind])
    return ('<toast scenario="incomingCall" useButtonStyle="true" launch="body"><visual><binding template="ToastGeneric">'
            f"<text>{escape(name)}</text><text>{{line}}</text>{logo}</binding></visual><actions>{acts}</actions>"
            '<audio silent="true"/></toast>')


class CallToaster:
    """Windows' notifications for calls. All of it runs on a thread of its own: Windows' answers never hold up the picture.
    ``on_event(tag, what, when)`` comes from any thread: "up", "press:ACTION", "gone:REASON" (0 x, 1 by us, 2 by itself), "failed", "off"."""

    def __init__(self, on_event: Callable[[str, str, float], None]) -> None:
        self.on_event = on_event
        self._q: queue.Queue = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._up: dict[str, Any] = {}  # tag -> its notification (kept: its events need it alive)
        self._number = 1

    @staticmethod
    def _allowed() -> bool:
        return sys.platform == "win32" and not os.environ.get("PHONYSCREEN_NO_CALL_TOASTS")  # (tests: never in a real list)

    def start(self) -> None:
        """Also takes calls of an earlier PhonyScreen that crashed out of Windows' list."""
        if self._thread is None and self._allowed():
            with contextlib.suppress(OSError):  # (before the first picture of ours)
                for old in _folder().glob("face-*.png"):
                    old.unlink()
            self._thread = threading.Thread(target=self._run, daemon=True, name="call-notifications")
            self._thread.start()

    def show(self, tag: str, name: str, line: str, kind: str, quiet: bool) -> None:
        if not self._allowed():
            self._tell(tag, "failed")
            return
        self.start()
        face, icons = self._pictures(tag, name)
        self._q.put(("show", tag, call_xml(name, kind, face, icons), line, quiet))

    def time(self, tag: str, line: str) -> None:
        self._q.put(("time", tag, line))

    def remove(self, tag: str) -> None:
        self._q.put(("remove", tag))

    def stop(self, seconds: float = 2.0) -> None:
        """What was asked for before is done first."""
        if self._thread is not None:
            self._q.put(None)
            self._thread.join(seconds)

    # -- its thread --------------------------------------------------------------------------------------------------------------------------
    def _tell(self, tag: str, what: str) -> None:
        self.on_event(tag, what, time.monotonic())

    def _run(self) -> None:
        from phonyscreen import toasts

        notifier = un = Xml = None
        try:
            import winrt.windows.ui.notifications as un
            from winrt.windows.data.xml.dom import XmlDocument as Xml

            toasts._register(toasts._icon_file())
            notifier = un.ToastNotificationManager.create_toast_notifier(toasts.AUMID)
            un.ToastNotificationManager.history.remove_group_with_id(toasts.CALLS, toasts.AUMID)
        except Exception as e:  # noqa: BLE001 - calls are cards then
            logger.warning("notifications: calls can't be Windows' here (%s)", type(e).__name__)
        while (job := self._q.get()) is not None:
            what, tag = job[0], job[1]
            try:
                if what == "show" and notifier is None:
                    self._tell(tag, "failed")
                elif what == "show" and int(notifier.setting) != 0:
                    self._tell(tag, "off")
                elif what == "show":
                    self._show(un, Xml, notifier, toasts, *job[1:])
                elif what == "time" and tag in self._up:
                    self._number += 1
                    notifier.update(self._data(un, job[2]), tag, toasts.CALLS)
                elif what == "remove":
                    self._remove(un, notifier, toasts, tag)
            except Exception as e:  # noqa: BLE001 - never without a call's card because of it
                logger.warning("notifications: a call at Windows: %s failed (%s)", what, type(e).__name__)
                if what == "show":
                    self._tell(tag, "failed")

    def _data(self, un: Any, line: str) -> Any:
        d = un.NotificationData()
        d.values["line"] = line
        d.sequence_number = self._number
        return d

    def _show(self, un: Any, Xml: Any, notifier: Any, toasts: Any, tag: str, xml: str, line: str, quiet: bool) -> None:
        doc = Xml()
        doc.load_xml(xml)
        t = self._up[tag] = un.ToastNotification(doc)
        t.tag, t.group, t.suppress_popup, t.data = tag, toasts.CALLS, quiet, self._data(un, line)

        def pressed(_s: Any, args: Any) -> None:
            action = "body"
            with contextlib.suppress(Exception):
                action = un.ToastActivatedEventArgs._from(args).arguments or "body"
            self._tell(tag, f"press:{action}")

        t.add_activated(pressed)
        t.add_dismissed(lambda _s, args: self._tell(tag, f"gone:{int(args.reason)}"))
        t.add_failed(lambda _s, _a: self._tell(tag, "failed"))
        notifier.show(t)
        self._tell(tag, "up")

    def _remove(self, un: Any, notifier: Any, toasts: Any, tag: str) -> None:
        t = self._up.pop(tag, None)
        with contextlib.suppress(OSError):  # (it had gone already)
            if t is not None:
                notifier.hide(t)
        with contextlib.suppress(OSError):
            un.ToastNotificationManager.history.remove_grouped_tag_with_id(tag, toasts.CALLS, toasts.AUMID)
        with contextlib.suppress(OSError):
            (_folder() / f"face-{tag}.png").unlink(missing_ok=True)

    # -- its pictures (files: Windows reads them itself), drawn on the window's thread ------------------------------------------------------------
    def _pictures(self, tag: str, name: str) -> tuple[Optional[Path], Optional[dict[str, Path]]]:
        try:
            return draw_pictures(_folder(), tag, name, windows_mode())
        except Exception as e:  # noqa: BLE001 - it works without
            logger.info("notifications: no pictures for a call (%s)", type(e).__name__)
            return None, None


def _folder() -> Path:
    from phonyscreen import config

    return config.CONFIG_PATH.parent / "call-pictures"


def draw_pictures(folder: Path, tag: str, name: str, mode: str) -> tuple[Path, dict[str, Path]]:
    """The caller's initials (or a figure for a number), named by the notification and deleted with it, and the buttons' icons."""
    import pygame

    from phonyscreen import cardlook, style

    folder.mkdir(parents=True, exist_ok=True)
    icons = {}
    for what, icon, color in zip(("answer", "decline", "hide"), ("handset", "handset_down", "minimize"), COLORS[mode]):
        icons[what] = folder / f"{mode}-{what}.png"
        if not icons[what].exists():
            pygame.image.save(style.icon(icon, 64, color), str(icons[what]))
    face = pygame.Surface((192, 192))
    face.fill(cardlook.AVATAR)
    who = "" if any(ch.isdigit() for ch in name) or name == cardlook.UNKNOWN_CALLER else cardlook.initials(name)
    style.blit_center(face, style.text(who, 84, style.ON_DARK, "semibold") if who else style.icon("person", 118, style.ON_DARK), (96, 96))
    path = folder / f"face-{tag}.png"
    pygame.image.save(face, str(path))
    return path.resolve(), {k: p.resolve() for k, p in icons.items()}
