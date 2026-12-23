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
AirPods). A missed call shows once (iOS sends the missed-call list again in bursts of new uids).

Text stays in memory; nothing here is logged but kinds and counts.
"""

from __future__ import annotations

import contextlib
import logging
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

import pygame

from phonyscreen import ancs, style

logger = logging.getLogger(__name__)

NOTE_SECONDS = 7.0  # a card stays this long (longer while the pointer is on the cards)
MAX_NOTE_CARDS = 3  # stacks (apps) on screen at once
MAX_IN_STACK = 50  # notes a stack remembers (its count)
MAX_UNFOLDED = 6  # notes shown when a stack is unfolded (the header counts them all)
# below a maximized window's title bar: its minimize / maximize / close buttons (32 px tall at 100 %; browser
# tab rows and Explorer's ~40) stay visible and clickable under the cards (owner 2026-12-10)
CARD_TOP = 64
MAX_LISTED = 200  # copies in Windows' list we remember (to take them out when the phone clears them)
MISSED_MEMORY = 600.0  # a missed call with the same caller and time within this is the same one
CALL_KEY = "call"
# app names Apple's own apps report by bundle id; others come from the phone (Get App Attributes)
KNOWN_APPS = {"com.apple.MobileSMS": "Messages", "com.apple.mobilephone": "Phone", "com.apple.mobilemail": "Mail",
              "com.apple.mobilecal": "Calendar", "com.apple.reminders": "Reminders", "com.apple.facetime": "FaceTime",
              "com.apple.Passbook": "Wallet", "com.apple.Health": "Health", "com.apple.findmy": "Find My"}
CATEGORY_COLORS = {ancs.SOCIAL: (48, 209, 88), ancs.EMAIL: (10, 132, 255), ancs.SCHEDULE: (255, 69, 58),
                   ancs.NEWS: (255, 55, 95), ancs.MISSED_CALL: (48, 209, 88), ancs.VOICEMAIL: (48, 209, 88)}
# short: Settings > Notifications' first row; a hint below says what to do (panel.NOTIFY_HINTS)
STATUS_TEXT = {"starting": "Starting…", "connecting": "Looking for it…", "connected": "Connected",
               "not paired": "Not paired", "no notifications shared": "Not reachable", "off": "Off",
               "error": "Something went wrong", "unavailable": "Not available", "no bluetooth": "No Bluetooth"}

# Windows' own "quiet" (Do Not Disturb, full screen, presentation): only calls show as cards then
QUNS_ACCEPTS_NOTIFICATIONS = 5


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


def windows_accepts_notifications() -> bool:
    state = quiet_state()
    return state is None or state == QUNS_ACCEPTS_NOTIFICATIONS


def app_label(app_id: str, apps: dict) -> str:
    known = ancs.clean((apps.get(app_id) or {}).get("name") or "") or KNOWN_APPS.get(app_id)
    if known:
        return known
    tail = app_id.rsplit(".", 1)[-1] if app_id else ""
    return tail[:1].upper() + tail[1:] if tail else "iPhone"


def initials(name: str) -> str:
    words = [w for w in name.replace("+", " ").split() if w[:1].isalpha()]
    if not words:
        return ""
    return (words[0][0] + (words[-1][0] if len(words) > 1 else "")).upper()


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
        self._listed: dict[str, str] = {}  # keys with a copy in Windows' list (-> app id), oldest first
        self.icons = icons  # appicons.IconCache: the apps' icons on disk (polish pass, 2026-12-11)
        self.open_app = open_app  # a click opens the notification's app on the phone
        self.play_sound = play_sound or _system_sound
        self.items: dict[str, Item] = {}
        self.status = "starting"
        self.hover: Optional[str] = None
        self.changed = True  # the cards need drawing again
        self._missed: dict[tuple[str, str], float] = {}
        self._tests = 0
        self.counts: dict[str, int] = {}
        self.unfolded: set[str] = set()  # stacks the user opened up (each note its own card)

    # -- the copy in Windows' notification list ---------------------------------------------------
    def toaster(self) -> Any:
        if self._toaster is None and self._toaster_factory is not None:
            self._toaster = self._toaster_factory()
        return self._toaster

    def _list(self, it: Item) -> None:
        if not self.settings.get("notify_list", True):
            return
        t = self.toaster()
        if t is None or not getattr(t, "ok", False):
            return
        from phonyscreen import toasts

        icon = self.icons.path(it.app_id) if self.icons is not None and it.app_id else None
        if t.add(it.key, toasts.note_xml(it.key, it.title, it.text, it.app, icon)):
            self._listed.pop(it.key, None)
            self._listed[it.key] = it.app_id
            while len(self._listed) > MAX_LISTED:
                self._listed.pop(next(iter(self._listed)))

    def _unlist(self, key: str) -> None:
        if key in self._listed:
            del self._listed[key]
            if self._toaster is not None:
                self._toaster.remove(key)

    # -- from the Bluetooth link -----------------------------------------------------------------
    def on_link(self, kind: str, value: Any, *, front: bool = False, quiet: bool = False) -> None:
        if kind == "status":
            self.status = str(value)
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
                if it.uid == value:
                    self._drop(key)
            self._unlist(str(value))
        elif kind == "note":
            self._note(value, front, quiet)

    def _note(self, n: ancs.Note, front: bool, quiet: bool) -> None:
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
                it.title, it.text = self._title_text(n)
                self.changed = True
            if str(n.uid) in self._listed:
                title, text = self._title_text(n)
                self._list(Item(key=str(n.uid), kind="note", title=title, text=text, app=app_label(n.app_id, self.apps),
                                app_id=n.app_id))
            return
        why = ("off" if not self.settings.get("notify", True) else "already on the phone" if n.preexisting
               else "app switched off" if n.app_id and (self.apps.get(n.app_id) or {}).get("muted")
               else "window in front" if front and self.settings.get("notify_front", "show") == "hide" else "")
        if not why and n.category == ancs.MISSED_CALL:
            key = (n.title, n.date)
            now = time.time()
            self._missed = {k: t for k, t in self._missed.items() if now - t < MISSED_MEMORY}
            if key in self._missed:
                why = "same missed call"
            else:
                self._missed[key] = now
        if why:
            logger.info("notifications: %s not shown (%s)", cat, why)  # kinds only, never text
            return
        title, text = self._title_text(n)
        it = Item(key=str(n.uid), kind="note", title=title, text=text, app=app_label(n.app_id, self.apps),
                  app_id=n.app_id, category=n.category, uid=n.uid, silent=n.silent,
                  expires=time.monotonic() + NOTE_SECONDS)
        self._list(it)
        if quiet:  # Windows' Do Not Disturb: no card (calls still show); the list copy is there
            logger.info("notifications: %s held back: Windows is busy (state %s)", cat, quiet_state())
            return
        logger.info("notifications: %s card%s", cat, " + list copy" if it.key in self._listed else "")
        self._show(it)

    def _title_text(self, n: ancs.Note) -> tuple[str, str]:
        if n.category == ancs.MISSED_CALL:
            return "Missed call", n.title
        title = n.title or app_label(n.app_id, self.apps)
        if not self.settings.get("notify_text", True):
            return title, ""
        text = " · ".join(t for t in (n.subtitle, n.message) if t)
        return title, text

    def _call(self, n: ancs.Note, front: bool) -> None:
        if not self.settings.get("notify_calls", True):
            return
        if front and self.settings.get("notify_front", "show") == "hide":
            return
        old = self._call_item(n)
        key = old.key if old is not None else self._call_key()
        if n.category == ancs.INCOMING_CALL:
            it = Item(key=key, kind="ringing", title=n.title or "Unknown caller", uid=n.uid,
                      category=n.category, started=old.started if old is not None else time.time())
        else:  # an ongoing call: the time counts from when it was answered
            it = Item(key=key, kind="call", title=n.title or (old.title if old else "Call"), uid=n.uid,
                      category=n.category,
                      started=old.started if old is not None and old.kind == "call" else time.time())
        self._show(it)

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
        if it.kind == "note" and not it.silent and self.settings.get("notify_sound", False):
            with contextlib.suppress(Exception):
                self.play_sound()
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

    def _drop(self, key: str) -> None:
        if self.items.pop(key, None) is not None:
            self.changed = True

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

    def press(self, key: str, action: str) -> None:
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
        it = self.items.get(key)
        if action == "open":  # a card, or its copy in Windows' list (which Windows takes out itself)
            app_id = (it.app_id if it is not None else "") or self._listed.get(key, "")
            self.open_window()
            if app_id and not (it is not None and (it.test or it.kind != "note")):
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
                    self._show(Item(key=key, kind="call", title=it.title, started=time.time(), test=True))
                else:
                    self._drop(key)
                return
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
        for key, it in list(self.items.items()):
            if it.kind == "note" and it.expires is not None and now > it.expires:
                if self.hover is not None:
                    it.expires = now + 2.0
                    continue
                self._drop(key)
        if any(it.kind == "call" for it in self.items.values()):
            sec = int(time.time())
            if sec != getattr(self, "_last_sec", None):
                self._last_sec = sec
                self.changed = True
        if self.unfolded:
            self.unfolded &= {k for k, notes in stacks(list(self.items.values())) if len(notes) > 1}
        changed, self.changed = self.changed, False
        return changed

    def cards(self) -> list[Item]:
        return list(self.items.values())

    # -- About > Developer: try the cards without a phone -------------------------------------------
    def test_note(self) -> None:
        self._tests += 1
        it = Item(key=f"test-{self._tests}", kind="note", title="Sam Example",
                  text="Running ten minutes late, see you at the entrance.", app="Messages",
                  app_id=TEST_APP, category=ancs.SOCIAL, expires=time.monotonic() + NOTE_SECONDS, test=True)
        if self.icons is not None:  # (its icon only; a click doesn't open Messages on the phone)
            self.icons.want(TEST_APP)
        if not self.settings.get("notify_text", True):
            it.text = ""
        self._list(it)
        self._show(it)

    def test_call(self) -> None:
        self._show(Item(key=CALL_KEY, kind="ringing", title="Sam Example",
                        started=time.time(), test=True))

    def clear(self) -> None:
        for key in list(self.items):
            self._drop(key)


def _system_sound() -> None:
    if sys.platform == "win32":
        import winsound

        winsound.PlaySound("SystemNotification", winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)


# -- drawing the cards (dark, like the pill; owner's mockup B) -------------------------------------------
CARD_BG = (28, 28, 31, 245)
CARD_EDGE = (64, 64, 70)
SHELF_BG = ((40, 40, 44, 240), (34, 34, 38, 230))  # the notes under a stack's top one, nearest first
SHELF = 7  # px at 100 % each one shows under the card
GREEN, RED = (48, 209, 88), (255, 69, 58)
CARD_W, CARD_GAP, CARD_MARGIN = 356, 10, 16  # at 100 %: width, space between cards, from the screen's edge


def _ellipsize(s: str, size: int, max_w: int, weight: str = "regular") -> str:
    return style.ellipsize(s, size, max_w, weight)


def _button(w: int, h: int, label: str, color: tuple, hover: bool, size: int) -> pygame.Surface:
    c = tuple(min(255, v + 25) for v in color[:3]) if hover else color
    s = style.round_rect(w, h, h / 2, c).copy()
    style.blit_center(s, style.text(label, size, style.ON_ACCENT, "semibold"), (w / 2, h / 2))
    return s


def _duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60:02d}:{seconds % 60:02d}"


def render_card_list(items: list[Item], ui: float, hover: Optional[str] = None,
                     now_wall: Optional[float] = None,
                     icon: Optional[Callable[[str, int], Optional[pygame.Surface]]] = None,
                     unfolded: Any = ()) -> list[tuple[str, pygame.Surface, list, str, str]]:
    """Each card on its own, top down for the top-right corner (calls first, then the newest stack):
    (key, picture, hit rectangles ((x, y, w, h), "action:key") in the card's pixels, what's on top: a new
    note on a stack changes it, the card it unfolds from / folds into or ""). The corner window animates
    them one by one (cardwin.Stack). A stack in ``unfolded``: its header, then each note (the newest keeps
    the stack's card).
    ``icon(app_id, px)``: the app's icon, else a coloured letter tile."""
    if not items:
        return []
    now_wall = time.time() if now_wall is None else now_wall

    def p(v: float) -> int:
        return max(1, round(v * ui))

    w = p(CARD_W)
    pad = p(14)
    out: list[tuple[str, pygame.Surface, list, str, str]] = []
    # (card key, the key its clicks act on, item, notes on it, unfolds from, header)
    entries = [(it.key, it.key, it, 1, "", False) for it in items if it.kind in ("ringing", "call")]
    for k, notes in stacks(items):
        if k in unfolded and len(notes) > 1:
            entries.append((f"head:{k}", k, notes[0], len(notes), k, True))
            entries += [(k if i == 0 else n.key, n.key, n, 1, "" if i == 0 else k, False)
                        for i, n in enumerate(notes[:MAX_UNFOLDED])]
        else:
            entries.append((k, k, notes[0], len(notes), "", False))
    for card_key, key, it, count, origin, head in entries:
        hits: list = []
        if head:  # an unfolded stack's header: the app, Show less, Clear
            h, small = p(36), p(12)
            s = pygame.Surface((w, h), pygame.SRCALPHA)
            s.blit(style.round_rect(w, h, h / 2, CARD_BG), (0, 0))
            s.blit(style.round_rect(w, h, h / 2, CARD_EDGE, 1), (0, 0))
            cr = pygame.Rect(w - p(6) - p(26), (h - p(26)) // 2, p(26), p(26))
            lbl = style.text("Show less", small, style.ON_DARK_SOFT, "semibold")
            lr = pygame.Rect(0, (h - p(24)) // 2, lbl.get_width() + p(20), p(24))
            lr.right = cr.left - p(6)
            for r, name in ((lr, f"collapse:{key}"), (cr, f"close:{key}")):
                fill = (255, 255, 255, 46 if hover == name else 24)
                s.blit(style.round_rect(r.w, r.h, r.h / 2, fill), r.topleft)
                hits.append(((r.x, r.y, r.w, r.h), name))
            style.blit_center(s, lbl, lr.center)
            style.blit_center(s, style.icon("close", p(12), style.ON_DARK_SOFT), cr.center)
            title = _ellipsize(f"{it.app.upper()} · {count}", small, lr.left - p(16) - pad)
            s.blit(style.text(title, small, style.ON_DARK_MUTED, "semibold"), (pad + p(2), (h - small) // 2 - p(2)))
            out.append((card_key, s, hits, it.key, origin))
            continue
        if it.kind == "note":
            fs, small = p(14), p(12)
            isz = p(38)
            tw = w - 3 * pad - isz
            lines = style.wrap(it.text, fs, tw) if it.text else []
            if len(lines) > 3:
                lines = lines[:2] + [_ellipsize(lines[2] + " " + lines[3], fs, tw)]
            more = f"{count - 1} more from {it.app}" if count > 1 else ""
            h = pad + small + p(4) + fs + p(4) + len(lines) * (fs + p(5)) + (small + p(6) if more else 0) + pad
            h = max(h, isz + 2 * pad)
            layers = min(2, count - 1)  # the edges of the notes under the top one
            s = pygame.Surface((w, h + layers * SHELF * ui), pygame.SRCALPHA)
            s.set_clip(pygame.Rect(0, h - 1, w, s.get_height()))  # only below the card (it's a little see-through)
            for i in range(layers, 0, -1):
                inset, sh = p(12) * i, p(30)
                shelf = pygame.Rect(inset, h + round(i * SHELF * ui) - sh, w - 2 * inset, sh)
                s.blit(style.round_rect(shelf.w, shelf.h, p(14), SHELF_BG[i - 1]), shelf.topleft)
                s.blit(style.round_rect(shelf.w, shelf.h, p(14), CARD_EDGE, 1), shelf.topleft)
            s.set_clip(None)
            s.blit(style.round_rect(w, h, p(18), CARD_BG), (0, 0))
            s.blit(style.round_rect(w, h, p(18), CARD_EDGE, 1), (0, 0))
            pic = None
            if icon is not None and it.app_id:
                with contextlib.suppress(Exception):
                    pic = icon(it.app_id, isz)
            if pic is not None:
                s.blit(pic, (pad, pad))
            else:
                color = CATEGORY_COLORS.get(it.category, (110, 110, 120))
                s.blit(style.round_rect(isz, isz, p(9), color), (pad, pad))
                style.blit_center(s, style.text((it.app[:1] or "•").upper(), p(18), style.ON_ACCENT, "semibold"),
                                  (pad + isz / 2, pad + isz / 2))
            x = pad * 2 + isz
            head = style.text(_ellipsize(it.app.upper(), small, tw - p(40)), small, style.ON_DARK_MUTED)
            s.blit(head, (x, pad))
            close_key = f"close:{key}"
            if hover is not None and hover.endswith(":" + key):  # the ×, on hover
                cr = pygame.Rect(w - pad - p(22), pad - p(4), p(22), p(22))
                if hover == close_key:
                    s.blit(style.circle(cr.w, (255, 255, 255, 40)), cr.topleft)
                style.blit_center(s, style.icon("close", p(14), style.ON_DARK_SOFT), cr.center)
            else:
                now_img = style.text("now", small, style.ON_DARK_MUTED)
                s.blit(now_img, (w - pad - now_img.get_width(), pad))
            y = pad + small + p(4)
            s.blit(style.text(_ellipsize(it.title, fs, tw), fs, style.ON_DARK, "semibold"), (x, y))
            y += fs + p(4)
            for ln in lines:
                s.blit(style.text(ln, fs, style.ON_DARK_SOFT), (x, y))
                y += fs + p(5)
            if more:
                s.blit(style.text(_ellipsize(more, small, tw), small, style.ON_DARK_MUTED), (x, y + p(2)))
            hits.append(((0, 0, w, h), f"open:{key}"))
            hits.append(((w - pad - p(26), 0, pad + p(26), pad + p(22)), close_key))
        elif it.kind == "ringing":
            av, bh = p(52), p(44)
            h = pad + av + p(14) + bh + pad
            s = pygame.Surface((w, h), pygame.SRCALPHA)
            s.blit(style.round_rect(w, h, p(18), CARD_BG), (0, 0))
            s.blit(style.round_rect(w, h, p(18), CARD_EDGE, 1), (0, 0))
            s.blit(style.circle(av, (90, 90, 98)), (pad, pad))
            style.blit_center(s, style.text(initials(it.title) or "?", p(18), style.ON_DARK, "semibold"),
                              (pad + av / 2, pad + av / 2))
            x = pad * 2 + av
            s.blit(style.text(_ellipsize(it.title, p(18), w - x - pad), p(18), style.ON_DARK, "semibold"), (x, pad + p(6)))
            sub = "Incoming call · sound stays on the iPhone"  # answering here doesn't bring the call's sound (R16)
            s.blit(style.text(_ellipsize(sub, p(13), w - x - pad), p(13), style.ON_DARK_MUTED), (x, pad + p(32)))
            by = pad + av + p(14)
            bw = (w - 2 * pad - p(10)) // 2
            for i, (action, label, color) in enumerate((("decline", "Decline", RED), ("answer", "Answer", GREEN))):
                bx = pad + i * (bw + p(10))
                key = f"{action}:{it.key}"
                s.blit(_button(bw, bh, label, color, hover == key, p(14)), (bx, by))
                hits.append(((bx, by, bw, bh), key))
            hits.insert(0, ((0, 0, w, by), f"open:{it.key}"))
        else:  # on a call: a slim card with Hang Up
            h = p(52)
            s = pygame.Surface((w, h), pygame.SRCALPHA)
            s.blit(style.round_rect(w, h, h / 2, CARD_BG), (0, 0))
            s.blit(style.round_rect(w, h, h / 2, CARD_EDGE, 1), (0, 0))
            s.blit(style.circle(p(10), GREEN), (p(18), h // 2 - p(5)))
            bw, bh = p(92), p(36)
            x = p(38)
            s.blit(style.text(_ellipsize(it.title, p(14), w - x - bw - p(20)), p(14), style.ON_DARK, "semibold"),
                   (x, p(9)))
            s.blit(style.text(f"{_duration(now_wall - it.started)} · on your iPhone", p(12), style.ON_DARK_MUTED),
                   (x, p(28)))
            key = f"hangup:{it.key}"
            bx = w - p(8) - bw
            s.blit(_button(bw, bh, "Hang Up", RED, hover == key, p(13)), (bx, (h - bh) // 2))
            hits.append(((0, 0, bx, h), f"open:{it.key}"))
            hits.append(((bx, (h - bh) // 2, bw, bh), key))
        out.append((card_key, s, hits, it.key, origin))
    return out


def render_cards(items: list[Item], ui: float, hover: Optional[str] = None,
                 now_wall: Optional[float] = None,
                 icon: Optional[Callable[[str, int], Optional[pygame.Surface]]] = None
                 ) -> tuple[Optional[pygame.Surface], list]:
    """The cards stacked in one picture, with their hit rectangles (as they rest, after any animation)."""
    cards = render_card_list(items, ui, hover, now_wall, icon)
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


def card_area(size: tuple[int, int], work: tuple[int, int, int, int], ui: float,
              corner: str = "top") -> tuple[int, int, Optional[int]]:
    """Where the stack goes: (x, y, area height). Top right: the stack hangs from (x, y), no area. Bottom
    right: the same (x, y), and the stack sits at the bottom of an area reaching down to the work area's
    bottom edge (the margin above the taskbar), so a new card pushes the others up."""
    x, y = card_position(size, work, ui)
    if corner != "bottom":
        return x, y, None
    return x, y, max(size[1], work[3] - round(CARD_MARGIN * ui) - y)
