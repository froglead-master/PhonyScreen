"""iPhone notifications and calls on Windows (v0.4): what shows, where, and what a click does.

``NotificationCenter`` lives on the window thread. It takes the Bluetooth link's events (``ancs.AncsLink``),
applies Settings > Notifications, and shows each one as PhonyScreen's own dark card in the screen's corner
(``cardwin.py``, drawn here). Owner 2026-12-10, after trying all three looks: cards ("more unique"); the
Windows-notification and mixed looks are gone. A card goes away after a few seconds, so each notification also
goes into Windows' notification list as a silent copy (``toasts.py``: no banner, no sound; owner 2026-12-10).
The copy leaves the list when the iPhone clears the notification or its card is clicked; closing the card
leaves it there.

Stacks (owner 2026-12-12): notes from one app share one card, the newest on top with "N more" and the
edges of the others under it; the card keeps its key (``Item.stack``), so a new note from the same app
nudges it instead of sliding in a second card. The first click on a stack unfolds it (owner, same day):
a slim header (the app, Show less, Clear) and every note as its own card, which then open / close one by
one; Show less folds them back. × or a swipe on a folded stack clears all of it.

Calls: an incoming call (ANCS category 1) shows the caller with Answer / Decline; once answered, iOS sends an
ongoing call (category 12) whose negative action hangs up. The call itself stays on the iPhone (or its
AirPods). With "Windows' notifications" chosen, Windows shows them instead, by the rules in ``calltoasts.py``: a call is
either a card or Windows', never both (``cards``). A missed call shows once (iOS sends the missed-call list again in bursts of new uids),
and not at all when it was declined here (iOS makes a missed call of it).

Text stays in memory; nothing here is logged but kinds and counts.
"""

from __future__ import annotations

import contextlib
import logging
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import pygame

from phonyscreen import ancs, calltoasts, cardlook
from phonyscreen.cardlook import CARD_GAP, CARD_MARGIN, CARD_W

logger = logging.getLogger(__name__)

NOTE_SECONDS = 7.0  # a card stays this long ...
CUT_SECONDS = 12.0  # ... this long when its text is cut ("Show all")
AFTER_SECONDS = 4.0  # ... and at least this long after the pointer or a finger left the cards
ENDED_SECONDS = 1.0  # a call that stopped ringing: its card waits this long for "in a call" to take its place (the iPhone
# may report the end first), so it doesn't blink
MAX_NOTE_CARDS = 3  # stacks (apps) on screen at once
MAX_IN_STACK = 50  # notes a stack remembers (its count)
# below a maximized window's title bar: its minimize / maximize / close buttons (32 px tall at 100 %; browser
# tab rows and Explorer's ~40) stay visible and clickable under the cards (owner 2026-12-10)
CARD_TOP = 64
MAX_LISTED = 200  # copies in Windows' list we remember (to take them out when the phone clears them)
MISSED_KEPT = 500  # missed calls remembered by caller and time (10 minutes long until 0.9.2: later the next one brought an old one back)
DECLINED_WITHIN = 10.0  # s: a caller's missed call this soon after Decline here is that call (measured: 0.3 s)
CALL_KEY = "call"
__all__ = ["CARD_GAP", "CARD_MARGIN", "CARD_W", "NotificationCenter"]  # (the cards' sizes: cardlook.py)
# app names Apple's own apps report by bundle id; others come from the phone (Get App Attributes)
KNOWN_APPS = {"com.apple.MobileSMS": "Messages", "com.apple.mobilephone": "Phone", "com.apple.mobilemail": "Mail",
              "com.apple.mobilecal": "Calendar", "com.apple.reminders": "Reminders", "com.apple.facetime": "FaceTime",
              "com.apple.Passbook": "Wallet", "com.apple.Health": "Health", "com.apple.findmy": "Find My"}
# short: Settings > Notifications' first row; a hint below says what to do (panel.NOTIFY_HINTS)
STATUS_TEXT = {"starting": "Starting…", "connecting": "Looking for it…", "connected": "Connected",
               "not paired": "Not paired", "no notifications shared": "Not reachable", "off": "Off",
               "error": "Something went wrong", "unavailable": "Not available", "no bluetooth": "No Bluetooth"}

# Windows' own "quiet" (Do Not Disturb, full screen, presentation): only calls show as cards then
QUNS_ACCEPTS_NOTIFICATIONS = 5
DND_MODES = {1: "only priority notifications", 2: "only alarms"}  # ToastNotificationMode; 0 = unrestricted


def quiet_state() -> Optional[int]:
    """Windows' SHQueryUserNotificationState (5 = accepts notifications; 2 busy / full screen, 3 presentation,
    6 quiet time, 7 an app in full screen, 1 locked); None if it can't be read."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        state = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return None
        return state.value
    except Exception:  # noqa: BLE001
        return None


def _notification_mode() -> int:
    """Windows' ToastNotificationManagerForUser.NotificationMode (about 1 ms). Raises where Windows doesn't have it (it
    came with Windows 11 build 23504) or doesn't answer."""
    from winrt.windows.ui.notifications import ToastNotificationManager

    return int(ToastNotificationManager.get_default().notification_mode)


_dnd_told = False  # Windows didn't answer: said in the log once


def do_not_disturb() -> Optional[int]:
    """Windows' Do Not Disturb: 0 off, else one of ``DND_MODES``; None if Windows doesn't say. ``quiet_state`` doesn't know
    it: with it on it still answers "accepts notifications" (known issue #344: the cards were never held back)."""
    global _dnd_told
    if sys.platform != "win32":
        return None
    try:
        return _notification_mode()
    except Exception as e:  # noqa: BLE001 - as before then: full screen and presentations only
        if not _dnd_told:
            _dnd_told = True
            logger.info("notifications: Windows doesn't say whether Do Not Disturb is on (%s)", type(e).__name__)
        return None


def windows_busy() -> str:
    """Why Windows wouldn't show a notification now, "" if it would. Asked for each one as it arrives, so turning Do Not
    Disturb on or off counts at once."""
    mode = do_not_disturb()
    if mode in DND_MODES:
        return f"Do Not Disturb, {DND_MODES[mode]}"
    state = quiet_state()
    return "" if state is None or state == QUNS_ACCEPTS_NOTIFICATIONS else f"state {state}"


def windows_accepts_notifications() -> bool:
    return not windows_busy()


def app_label(app_id: str, apps: dict) -> str:
    known = ancs.clean((apps.get(app_id) or {}).get("name") or "") or KNOWN_APPS.get(app_id)
    if known:
        return known
    tail = app_id.rsplit(".", 1)[-1] if app_id else ""
    return tail[:1].upper() + tail[1:] if tail else "iPhone"


@dataclass
class Item:
    key: str
    kind: str  # note / ringing / call
    title: str
    text: str = ""
    app: str = ""
    app_id: str = ""
    category: int = ancs.OTHER
    uid: Optional[int] = None
    started: float = 0.0  # a call: when it began (for the timer)
    expires: Optional[float] = None
    silent: bool = False
    test: bool = False
    at: float = field(default_factory=time.monotonic)  # when it came ("now", "2 min")
    hidden: bool = False  # "Show message text" is off: its kind instead of its text
    folded: bool = False  # a call's card folded to a small capsule (× or a swipe): the iPhone goes on
    ended: Optional[float] = None  # a call that stopped ringing then (``ENDED_SECONDS``)
    waiting: bool = False  # no room on the screen now: its time runs once it shows

    @property
    def stack(self) -> str:
        """The card it shows on: one per app (a note without an app has its own)."""
        return f"app:{self.app_id or self.app or self.key}"


def stacks(items: list[Item]) -> list[tuple[str, list[Item]]]:
    """The notes by app, newest stack first: (the stack's key, its notes newest first)."""
    groups: dict[str, list[Item]] = {}
    for it in reversed([i for i in items if i.kind == "note"]):
        groups.setdefault(it.stack, []).append(it)
    return list(groups.items())


TEST_APP = "com.apple.MobileSMS"  # the test card's app (Messages): its icon shows if fetched


class NotificationCenter:
    def __init__(self, settings: dict, apps: dict, *, perform: Callable[[int, bool], None] = lambda u, p: None,
                 open_window: Callable[[], None] = lambda: None, save_apps: Callable[[dict], None] = lambda a: None,
                 ask_app_name: Callable[[str], None] = lambda a: None,
                 toaster_factory: Optional[Callable[[], Any]] = None,
                 calls_factory: Optional[Callable[[], Any]] = None,
                 play_sound: Optional[Callable[[], None]] = None,
                 icons: Any = None, open_app: Callable[[str], None] = lambda app_id: None) -> None:
        self.settings = settings
        self.apps = apps  # app id -> {"name": str, "muted": bool}; config notify_apps
        self.perform = perform
        self.open_window = open_window
        self.save_apps = save_apps
        self.ask_app_name = ask_app_name
        self._toaster_factory = toaster_factory
        self._toaster: Any = None
        self._calls_factory = calls_factory  # calltoasts.CallToaster: calls as Windows' notifications (0.9.2)
        self.windows_calls: Optional[calltoasts.WindowsCalls] = None
        self._listed: dict[str, str] = {}  # keys with a copy in Windows' list (-> app id), oldest first
        self._banners: dict[str, int] = {}  # those shown as Windows' notifications (-> the Bluetooth connection they came over)
        self._connection = 0  # counts the Bluetooth connections: an iPhone's numbers (uid) only hold for one
        self._off_seen: tuple[float, bool] = (0.0, False)  # ``windows_off``, asked at most once a second
        self.icons = icons  # appicons.IconCache: the apps' icons on disk (polish pass, 2026-12-11)
        self.open_app = open_app  # a click opens the notification's app on the phone
        self.play_sound = play_sound or _system_sound
        self.items: dict[str, Item] = {}
        self.status = "starting"
        self.hover: Optional[str] = None
        self.changed = True  # the cards need drawing again
        self._missed: dict[tuple[str, str], None] = {}  # (caller, time) of every missed call seen, the oldest first
        self._declined: dict[str, float] = {}  # caller -> when their call was declined here (until its missed call came)
        self._tests = 0
        self.counts: dict[str, int] = {}
        self.unfolded: set[str] = set()  # stacks the user opened up (each note its own card)
        self.expanded: set[str] = set()  # notes whose whole text shows ("Show all")
        self.pressed: Optional[str] = None  # what's held down on the cards
        self.focus: Optional[str] = None  # where the keyboard is on them: a button, or "card:KEY" (cardwin.py)
        self.over = False  # the pointer or a finger is on the cards: nothing goes meanwhile
        self._text_on = bool(settings.get("notify_text", True))
        self._ages: tuple = ()  # the "2 min" on the cards, as drawn

    # -- the copy in Windows' notification list ---------------------------------------------------
    def toaster(self) -> Any:
        if self._toaster is None and self._toaster_factory is not None:
            self._toaster = self._toaster_factory()
        return self._toaster

    def as_windows(self) -> bool:
        """Messages (setting ``notify_as``, 0.9.0) and calls (0.9.2) show as Windows' own notifications."""
        return self.settings.get("notify_as", "cards") == "windows"

    # -- calls as Windows' notifications ------------------------------------------------------------
    def start_calls(self) -> Any:
        """Ready for calls; what a crash left in Windows' list goes, whatever the setting is now."""
        if self.windows_calls is None and self._calls_factory is not None:
            self.windows_calls = calltoasts.WindowsCalls(self._calls_factory(), self.press, lambda: setattr(self, "changed", True))
            self.windows_calls.toaster.start()
        return self.windows_calls

    def _show_call(self, it: Item, old: Optional[Item]) -> None:
        """A new or changed call: a card, or Windows'. One that has a card already keeps it."""
        self._show(it)
        ours = self.windows_calls if old is not None else (self.start_calls() if self.as_windows() else None)
        if ours is not None and (old is None or ours.holds(it.key)):
            ours.put(it.key, it.title, it.kind, it.started)

    def call_event(self, tag: str, what: str, at: float) -> None:
        """What Windows reports about a call's notification."""
        if self.windows_calls is not None:
            self.windows_calls.event(tag, what, at)

    def end_calls(self) -> None:
        """PhonyScreen quits: its calls leave the screen and Windows' list first (closing the connection takes seconds)."""
        for it in self.calls():
            self._drop(it.key)

    def stop_calls(self) -> None:
        if self.windows_calls is not None:
            self.windows_calls.toaster.stop()

    def windows_off(self) -> bool:
        """Messages are to show as Windows' notifications, but PhonyScreen's are turned off in Windows."""
        if not self.as_windows():
            return False
        now = time.monotonic()
        if not self._off_seen[0] or now - self._off_seen[0] > 1.0:
            t = self.toaster()
            self._off_seen = (now, t is not None and bool(t.turned_off()))
        return self._off_seen[1]

    def _banner(self, it: Item, quiet: "bool | str" = "") -> bool:
        """Show a message as Windows' own notification; False if Windows has none here (then it's a card). Turned off in
        Windows: nothing shows, and Settings says so (never a card unasked)."""
        t = self.toaster()
        if t is None or not getattr(t, "ok", False):
            return False
        self._off_seen = (0.0, False)  # (ask now: it may just have changed)
        if self.windows_off():
            logger.info("notifications: not shown: PhonyScreen's are turned off in Windows")
            return True
        if not self._list(it, banner=True):
            return False
        logger.info("notifications: %s as a Windows notification%s", ancs.CATEGORY_NAMES.get(it.category, str(it.category)),
                    f" (Windows is busy: {quiet})" if quiet else "")
        if not quiet:
            self._sound(it)
        return True

    def _list(self, it: Item, banner: bool = False, update: bool = False) -> bool:
        if not banner and not self.settings.get("notify_list", True):
            return False
        t = self.toaster()
        if t is None or not getattr(t, "ok", False):
            return False
        from phonyscreen import toasts

        icon = self.icons.path(it.app_id) if self.icons is not None and it.app_id else None
        xml = toasts.note_xml(it.key, it.title, it.text or (cardlook.kind_words(it.category) if it.hidden else ""), it.app, icon)
        if not (t.add(it.key, xml, banner=True, update=update) if banner else t.add(it.key, xml)):
            return False
        self._listed.pop(it.key, None)
        self._listed[it.key] = it.app_id
        if banner:
            self._banners[it.key] = self._connection
        else:
            self._banners.pop(it.key, None)
        while len(self._listed) > MAX_LISTED:
            oldest = next(iter(self._listed))
            del self._listed[oldest]
            self._banners.pop(oldest, None)
        return True

    def _unlist(self, key: str) -> None:
        self._banners.pop(key, None)
        if key in self._listed:
            del self._listed[key]
            if self._toaster is not None:
                self._toaster.remove(key)

    # -- from the Bluetooth link -----------------------------------------------------------------
    def on_link(self, kind: str, value: Any, *, front: bool = False, quiet: "bool | str" = False) -> None:
        """``quiet``: why Windows wouldn't show a notification now (``windows_busy``)."""
        if kind == "status":
            self.status = str(value)
            if self.status != "connected":
                self._connection += 1
            if self.status != "connected":  # Bluetooth is gone: a call's end wouldn't be told any more. One still on
                for it in self.calls():  # when it's back is sent again
                    if not it.test:
                        logger.info("notifications: a call's card goes: no Bluetooth connection")
                        self._drop(it.key)
        elif kind == "app":
            app_id, name = value
            if app_id and name:
                entry = self.apps.setdefault(app_id, {"muted": False})
                if entry.get("name") != name:
                    entry["name"] = name
                    self.save_apps(self.apps)
        elif kind == "removed":  # cleared on the phone (or a call's end): the card and the copy in Windows' list go
            for key, it in list(self.items.items()):
                if it.uid == value and it.kind == "ringing" and it.ended is None:
                    it.ended, self.changed = time.monotonic(), True  # answered on the iPhone? (``tick`` drops it)
                    if self.windows_calls is not None:  # (Windows' one goes at once, the running call is a new one)
                        self.windows_calls.stopped(key)
                elif it.uid == value and it.kind != "ringing":
                    self._drop(key)
            self._unlist(str(value))
        elif kind == "note":
            self._note(value, front, quiet)

    def _note(self, n: ancs.Note, front: bool, quiet: "bool | str") -> None:
        cat = ancs.CATEGORY_NAMES.get(n.category, str(n.category))
        self.counts[cat] = self.counts.get(cat, 0) + 1
        if n.app_id and n.app_id not in self.apps:
            self.apps[n.app_id] = {"muted": False}
            self.save_apps(self.apps)
        if n.app_id and n.app_id not in KNOWN_APPS and not self.apps[n.app_id].get("name"):
            self.ask_app_name(n.app_id)
        if n.app_id and self.icons is not None and n.category not in ancs.CALLS:
            self.icons.want(n.app_id)
        if n.category in ancs.CALLS:
            self._call(n, front)
            return
        if n.event == ancs.MODIFIED:  # a change to one on screen: new text, no new card
            it = self.items.get(str(n.uid))
            if it is not None:
                it.title, it.text, it.hidden = self._title_text(n)
                self.changed = True
            if str(n.uid) in self._listed:
                title, text, hidden = self._title_text(n)
                self._list(Item(key=str(n.uid), kind="note", title=title, text=text, app=app_label(n.app_id, self.apps),
                                app_id=n.app_id, category=n.category, hidden=hidden), banner=str(n.uid) in self._banners, update=True)
            return
        again = n.category == ancs.MISSED_CALL and self._missed_again(n)  # (first: it's remembered whatever becomes of it)
        if n.preexisting and n.category == ancs.MISSED_CALL:
            return  # asked about only to remember it
        why = ("off" if not self.settings.get("notify", True) else "already on the phone" if n.preexisting
               else "app switched off" if n.app_id and (self.apps.get(n.app_id) or {}).get("muted")
               else "window in front" if front and self.settings.get("notify_front", "show") == "hide" else again or "")
        if why:
            logger.info("notifications: %s not shown (%s)", cat, why)  # kinds only, never text
            return
        title, text, hidden = self._title_text(n)
        it = Item(key=str(n.uid), kind="note", title=title, text=text, app=app_label(n.app_id, self.apps),
                  app_id=n.app_id, category=n.category, uid=n.uid, silent=n.silent, hidden=hidden,
                  expires=time.monotonic() + NOTE_SECONDS)
        if self.as_windows() and self._banner(it, quiet):
            return
        self._list(it)
        if quiet:  # Windows' Do Not Disturb: no card (calls still show); the list copy is there
            logger.info("notifications: %s held back: Windows is busy (%s)", cat, quiet)
            return
        logger.info("notifications: %s card%s", cat, " + list copy" if it.key in self._listed else "")
        self._show(it)

    def _missed_again(self, n: ancs.Note) -> str:
        """Why a missed call isn't news, or "". iOS sends its whole list again with each new one, under new uids."""
        key = (n.title, n.date or f"{n.received // 600:.0f}")  # (no time from the iPhone: the same ten minutes)
        known = key in self._missed
        self._missed.pop(key, None)
        self._missed[key] = None  # (the newest again)
        while len(self._missed) > MISSED_KEPT:
            del self._missed[next(iter(self._missed))]
        if known:
            return "same missed call"
        if n.preexisting:
            return ""
        now = time.monotonic()
        self._declined = {who: t for who, t in self._declined.items() if now - t < DECLINED_WITHIN}
        if self._declined.pop(n.title, None) is not None:  # (once: the same caller's next call is another one)
            return "declined on this PC"
        return ""

    def _title_text(self, n: ancs.Note) -> tuple[str, str, bool]:
        """(title, text, is the text hidden)."""
        if n.category == ancs.MISSED_CALL:
            return "Missed call", n.title, False
        title = n.title or app_label(n.app_id, self.apps)
        if not self.settings.get("notify_text", True):
            return title, "", True
        return title, " · ".join(t for t in (n.subtitle, n.message) if t), False

    def _call(self, n: ancs.Note, front: bool) -> None:
        if not self.settings.get("notify_calls", True):
            return
        if front and self.settings.get("notify_front", "show") == "hide":
            return
        old = self._call_item(n)
        key = old.key if old is not None else self._call_key()
        if n.category == ancs.INCOMING_CALL:
            it = Item(key=key, kind="ringing", title=n.title or cardlook.UNKNOWN_CALLER, uid=n.uid,
                      category=n.category, started=old.started if old is not None else time.time(),
                      folded=old is not None and old.folded)
        else:  # an ongoing call: the time counts from when it was answered
            it = Item(key=key, kind="call", title=n.title or (old.title if old else "Call"), uid=n.uid,
                      category=n.category,
                      started=old.started if old is not None and old.kind == "call" else time.time(),
                      folded=old is not None and old.folded)
        self._show_call(it, old)

    def calls(self) -> list[Item]:
        return [it for it in self.items.values() if it.kind in ("ringing", "call")]

    def _call_item(self, n: ancs.Note) -> Optional[Item]:
        """The card this call has already: the same notification, or, once it's answered (iOS sends a new one, with a
        uid of its own), the ringing card it came from. Another call gets a card of its own: until 0.9.0 the second one
        took the first one's card, and with its end nothing was left to hang up the first with."""
        calls = [it for it in self.calls() if not it.test]
        same = next((it for it in calls if it.uid == n.uid), None)
        if same is not None or n.category == ancs.INCOMING_CALL:
            return same
        ringing = [it for it in calls if it.kind == "ringing"]
        return next((it for it in ringing if it.title == n.title), None) or (
            ringing[0] if len(ringing) == 1 and not n.title else None)

    def _call_key(self) -> str:
        """A free key for a call's card: "call", then "call2", ..."""
        k = 1
        while (CALL_KEY if k == 1 else f"{CALL_KEY}{k}") in self.items:
            k += 1
        return CALL_KEY if k == 1 else f"{CALL_KEY}{k}"

    # -- showing --------------------------------------------------------------------------------
    def _show(self, it: Item) -> None:
        self.items.pop(it.key, None)
        self.items[it.key] = it
        self._sound(it)
        if it.kind == "note":
            for other in self.items.values():  # the stack stays up as long as its newest note
                if other.kind == "note" and other.stack == it.stack:
                    other.expires = it.expires
        groups = stacks(list(self.items.values()))
        for _key, notes in groups[MAX_NOTE_CARDS:]:  # the oldest stacks go
            for n in notes:
                self.items.pop(n.key, None)
        for _key, notes in groups[:MAX_NOTE_CARDS]:
            for n in notes[MAX_IN_STACK:]:
                self.items.pop(n.key, None)
        self.changed = True

    def _sound(self, it: Item) -> None:
        if it.kind == "note" and not it.silent and self.settings.get("notify_sound", False):
            with contextlib.suppress(Exception):
                self.play_sound()

    def _drop(self, key: str) -> None:
        it = self.items.pop(key, None)
        if it is not None:
            self.changed = True
            if it.kind != "note" and self.windows_calls is not None:
                self.windows_calls.take(key)

    def icon_ready(self, app_id: str) -> None:
        """An app's icon has just arrived: the cards and the copies of its notes on screen get it."""
        for it in list(self.items.values()):
            if it.app_id == app_id and it.kind == "note":
                self.changed = True
                if it.key in self._listed:
                    self._list(it)

    # -- clicks on the cards ----------------------------------------------------------------------
    def members(self, key: str) -> list[Item]:
        """The notes on a stack's card, newest first."""
        return next((notes for k, notes in stacks(list(self.items.values())) if k == key), [])

    def set_over(self, on: bool) -> None:
        """The pointer or a finger is on the cards, or left them: what's there stays ``AFTER_SECONDS`` more."""
        if self.over and not on:
            until = time.monotonic() + AFTER_SECONDS
            for it in self.items.values():
                if it.expires is not None:
                    it.expires = max(it.expires, until)
        self.over = on

    def set_pressed(self, target: Optional[str]) -> None:
        if target != self.pressed:
            self.pressed = target
            self.changed = True

    def set_focus(self, target: Optional[str]) -> None:
        if target != self.focus:
            self.focus = target
            self.changed = True

    def shown(self, cut: Any = (), waiting: Any = ()) -> None:
        """What the drawing found out: notes whose text is cut stay longer; the time of those with no room yet
        (``waiting``) runs once they show."""
        now = time.monotonic()
        no_room = {self.items[k].stack for k in waiting if k in self.items}
        for it in self.items.values():
            if it.kind != "note" or it.expires is None:
                continue
            if it.waiting and it.stack not in no_room:
                it.expires = max(it.expires, now + NOTE_SECONDS)
            it.waiting = it.stack in no_room
            if it.key in cut:
                it.expires = max(it.expires, it.at + CUT_SECONDS)

    def press(self, key: str, action: str) -> None:
        if action in ("fold", "unfold"):  # a call's card: small or whole; the iPhone rings or talks on either way
            it = self.items.get(key)
            if it is not None and it.kind != "note" and it.folded != (action == "fold"):
                it.folded = action == "fold"
                self.changed = True
            return
        if action == "all":  # the whole text, or two lines again
            notes = [self.items[key]] if key in self.items else self.members(key)[:1]
            if notes:
                self.expanded ^= {notes[0].key}
                self.changed = True
            return
        if action == "more":  # a stack's count: as a click on the stack
            action = "open"
        if action in ("open", "collapse") and key.startswith("app:") and key not in self.items:
            notes = self.members(key)
            if action == "collapse" or (len(notes) > 1 and key not in self.unfolded):
                # the first click unfolds a stack; Show less folds it again (nothing opens either way)
                (self.unfolded.discard if action == "collapse" else self.unfolded.add)(key)
                until = time.monotonic() + NOTE_SECONDS
                for n in notes:
                    n.expires = max(n.expires or 0.0, until)
                self.changed = True
                return
        if key.startswith("app:") and key not in self.items:  # a stack's card: every note on it
            notes = self.members(key)
            if action == "open" and notes:
                self.press(notes[0].key, "open")  # opens the app once
                notes = notes[1:]
            for n in notes:
                self.press(n.key, "open-quiet" if action == "open" else action)
            return
        if action == "open-quiet":  # (the rest of an opened stack: gone, nothing opened again)
            if key in self.items and self.items[key].kind == "note":
                self._drop(key)
            self._unlist(key)
            return
        if action in ("dismissed", "went") and self.windows_calls is not None:
            self.windows_calls.moved()
        if action == "went":  # one of Windows' notifications whose time was over: it's in the list
            return
        if action == "dismissed":  # one of Windows' notifications, put away by hand: as a card's ×
            came_over = self._banners.pop(key, None)
            self._listed.pop(key, None)
            if came_over == self._connection and self.settings.get("notify_clear_phone", False) and key.isdigit():
                self.perform(int(key), False)  # (from an earlier connection: its number may be another message's by now)
            return
        it = self.items.get(key)
        if action == "open":  # a card, or its copy in Windows' list (which Windows takes out itself)
            app_id = (it.app_id if it is not None else "") or self._listed.get(key, "")
            self.open_window()
            if app_id and not key.startswith("test-") and not (it is not None and (it.test or it.kind != "note")):
                self.open_app(app_id)  # as a tap on the phone would (polish pass, 2026-12-11)
            if it is not None and it.kind == "note":
                self._drop(key)
            self._unlist(key)
            return
        if it is None:
            return
        if action == "close":
            if it.kind == "note" and self.settings.get("notify_clear_phone", False) and it.uid is not None and not it.test:
                self.perform(it.uid, False)  # clears it on the phone too
            self._drop(key)
            return
        if action in ("answer", "decline", "hangup"):
            logger.info("notifications: %s pressed", action)
            if it.test:
                if action == "answer":
                    self._show_call(Item(key=key, kind="call", title=it.title, started=time.time(), test=True), it)
                else:
                    self._drop(key)
                return
            if action == "decline":
                self._declined["" if it.title == cardlook.UNKNOWN_CALLER else it.title] = time.monotonic()
            if it.uid is not None:
                self.perform(it.uid, action == "answer")
            if action != "answer":
                self._drop(key)  # the phone's "removed" follows; don't leave the card up meanwhile

    def set_hover(self, target: Optional[str]) -> None:
        if target != self.hover:
            self.hover = target
            self.changed = True

    # -- time ---------------------------------------------------------------------------------------
    def tick(self, now: Optional[float] = None) -> bool:
        """Expire notes (not while the pointer is on the cards); True when the cards need drawing."""
        now = time.monotonic() if now is None else now
        if self._text_on != bool(self.settings.get("notify_text", True)):
            self._text_on = not self._text_on
            for it in self.items.values():  # turned off: the texts on screen go too (nothing brings them back)
                if not self._text_on and it.kind == "note" and it.category != ancs.MISSED_CALL:
                    it.text, it.hidden, self.changed = "", True, True
        for key, it in list(self.items.items()):
            if it.ended is not None and now > it.ended + ENDED_SECONDS:
                self._drop(key)
            elif it.kind == "note" and it.expires is not None and now > it.expires:
                if self.over or self.hover is not None or it.waiting:
                    continue
                self._drop(key)
        ages = tuple(cardlook.ago(now - it.at) for it in self.items.values() if it.kind == "note")
        if ages != self._ages:
            self._ages, self.changed = ages, True
        if self.windows_calls is not None:
            if not self.as_windows():  # the setting was changed during a call
                self.windows_calls.all_to_cards("the setting")
            self.windows_calls.tick(now, time.time())
        if any(it.kind == "call" for it in self.cards()):
            sec = int(time.time())
            if sec != getattr(self, "_last_sec", None):
                self._last_sec = sec
                self.changed = True
        if self.unfolded:
            self.unfolded &= {k for k, notes in stacks(list(self.items.values())) if len(notes) > 1}
        if self.expanded:
            self.expanded &= set(self.items)
        changed, self.changed = self.changed, False
        return changed

    def cards(self) -> list[Item]:
        """What shows as a card: all but the calls Windows shows."""
        w = self.windows_calls
        return [it for it in self.items.values() if it.kind == "note" or w is None or not w.holds(it.key)]

    # -- About > Developer: try the cards without a phone -------------------------------------------
    def test_note(self) -> None:
        self._tests += 1
        it = Item(key=f"test-{self._tests}", kind="note", title="Sam Example",
                  text="Running ten minutes late, see you at the entrance.", app="Messages",
                  app_id=TEST_APP, category=ancs.SOCIAL, expires=time.monotonic() + NOTE_SECONDS, test=True)
        if self.icons is not None:  # (its icon only; a click doesn't open Messages on the phone)
            self.icons.want(TEST_APP)
        if not self.settings.get("notify_text", True):
            it.text, it.hidden = "", True
        if self.as_windows() and self._banner(it):
            return
        self._list(it)
        self._show(it)

    def test_call(self) -> None:
        for it in self.calls():  # (the last one may be put away: a new one shows)
            if it.test:
                self._drop(it.key)
        self._show_call(Item(key=self._call_key(), kind="ringing", title="Sam Example", started=time.time(), test=True), None)

    def clear(self) -> None:
        for key in list(self.items):
            self._drop(key)


def _system_sound() -> None:
    if sys.platform == "win32":
        import winsound

        winsound.PlaySound("SystemNotification", winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


# -- drawing the cards: cardlook.py ----------------------------------------------------------------------
def render_card_list(items: list[Item], ui: float, hover: Optional[str] = None, now_wall: Optional[float] = None,
                     icon: Optional[Callable[[str, int], Optional[pygame.Surface]]] = None, unfolded: Any = (),
                     **more: Any) -> list[cardlook.Card]:
    """``cardlook.render_card_list`` for these items."""
    return cardlook.render_card_list(items, stacks(items), ui, hover, now_wall, icon, unfolded, **more)


def render_cards(items: list[Item], ui: float, hover: Optional[str] = None,
                 now_wall: Optional[float] = None,
                 icon: Optional[Callable[[str, int], Optional[pygame.Surface]]] = None, **more: Any
                 ) -> tuple[Optional[pygame.Surface], list]:
    """The cards stacked in one picture, with their hit rectangles (as they rest, after any animation)."""
    cards = render_card_list(items, ui, hover, now_wall, icon, **more)
    if not cards:
        return None, []
    gap = max(1, round(CARD_GAP * ui))
    total = sum(c[1].get_height() for c in cards) + gap * (len(cards) - 1)
    out = pygame.Surface((cards[0][1].get_width(), total), pygame.SRCALPHA)
    all_hits: list = []
    y = 0
    for _key, s, hits, *_rest in cards:
        out.blit(s, (0, y))
        all_hits += [((hx, hy + y, hw, hh), name) for (hx, hy, hw, hh), name in hits]
        y += s.get_height() + gap
    return out, all_hits


def premultiplied_bgra(surf: pygame.Surface) -> bytes:
    from phonyscreen import minimize

    return minimize.premultiply(minimize.surface_rgba(surf), bgra=True).tobytes()


def card_position(size: tuple[int, int], work: tuple[int, int, int, int], ui: float) -> tuple[int, int]:
    """Top right of the work area, like macOS (owner 2026-12-10): Windows' own pop-ups come up bottom right,
    where the cards would overlap them. Below the title-bar buttons of a maximized window (``CARD_TOP``)."""
    m = round(CARD_MARGIN * ui)
    return work[2] - size[0] - m, work[1] + round(CARD_TOP * ui)


CORNERS = ("top", "bottom")  # Settings > Notifications > Cards (v0.6 R16; top right is the owner's default)


def card_area(cards: list[cardlook.Card], work: tuple[int, int, int, int], ui: float,
              corner: str = "top") -> tuple[int, int, Optional[int], int]:
    """Where the stack goes: (x, y, area height, the height there is). Top right: the stack hangs from (x, y), no area.
    Bottom right: the same (x, y), and the stack sits at the bottom of an area reaching down to the work area's
    bottom edge (the margin above the taskbar), so a new card pushes the others up. On a small screen it starts
    higher up if the calls need it (``cardlook.top_offset``)."""
    x, _y = card_position(cards[0][1].get_size(), work, ui)
    y = work[1] + cardlook.top_offset(cards, max(1, round(CARD_GAP * ui)), work[3] - work[1], ui, round(CARD_TOP * ui))
    room = work[3] - round(CARD_MARGIN * ui) - y
    return x, y, (room if corner == "bottom" else None), room
