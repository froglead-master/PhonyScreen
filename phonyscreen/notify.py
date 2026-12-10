"""iPhone notifications and calls on Windows (v0.4): what shows, where, and what a click does.

``NotificationCenter`` lives on the window thread. It takes the Bluetooth link's events (``ancs.AncsLink``),
applies Settings > Notifications, and routes each notification by the look picked in About > Developer
(owner 2026-12-10: all three to try, then pick one):

- "windows": Windows' own notifications (``toasts.py``), calls too (Answer / Decline, then Hang Up);
- "cards": PhonyScreen's own dark cards in the screen's corner (``cardwin.py``, drawn here);
- "mixed": calls as cards, everything else as Windows' notifications.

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

STYLES = (("windows", "Windows"), ("cards", "Cards"), ("mixed", "Mixed"))
NOTE_SECONDS = 7.0  # a card stays this long (longer while the pointer is on the cards)
MAX_NOTE_CARDS = 3
MISSED_MEMORY = 600.0  # a missed call with the same caller and time within this is the same one
CALL_KEY = "call"
# app names Apple's own apps report by bundle id; others come from the phone (Get App Attributes)
KNOWN_APPS = {"com.apple.MobileSMS": "Messages", "com.apple.mobilephone": "Phone", "com.apple.mobilemail": "Mail",
              "com.apple.mobilecal": "Calendar", "com.apple.reminders": "Reminders", "com.apple.facetime": "FaceTime",
              "com.apple.Passbook": "Wallet", "com.apple.Health": "Health", "com.apple.findmy": "Find My"}
CATEGORY_COLORS = {ancs.SOCIAL: (48, 209, 88), ancs.EMAIL: (10, 132, 255), ancs.SCHEDULE: (255, 69, 58),
                   ancs.NEWS: (255, 55, 95), ancs.MISSED_CALL: (48, 209, 88), ancs.VOICEMAIL: (48, 209, 88)}
STATUS_TEXT = {"starting": "Starting…", "connecting": "Looking for your iPhone…", "connected": "Connected",
               "not paired": "iPhone not paired with Windows", "no notifications shared":
               "Turn on Share System Notifications on the iPhone", "off": "Off", "error": "Something went wrong",
               "unavailable": "Not available"}

# Windows' own "quiet" (Do Not Disturb, full screen, presentation): only calls show as cards then
QUNS_ACCEPTS_NOTIFICATIONS = 5


def windows_accepts_notifications() -> bool:
    if sys.platform != "win32":
        return True
    try:
        import ctypes

        state = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
            return True
        return state.value == QUNS_ACCEPTS_NOTIFICATIONS
    except Exception:  # noqa: BLE001
        return True


def app_label(app_id: str, apps: dict) -> str:
    known = (apps.get(app_id) or {}).get("name") or KNOWN_APPS.get(app_id)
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
    route: str = "card"  # card / toast
    test: bool = False


class NotificationCenter:
    def __init__(self, settings: dict, apps: dict, *, perform: Callable[[int, bool], None] = lambda u, p: None,
                 open_window: Callable[[], None] = lambda: None, save_apps: Callable[[dict], None] = lambda a: None,
                 ask_app_name: Callable[[str], None] = lambda a: None,
                 toaster_factory: Optional[Callable[[], Any]] = None,
                 play_sound: Optional[Callable[[], None]] = None) -> None:
        self.settings = settings
        self.apps = apps  # app id -> {"name": str, "muted": bool}; config notify_apps
        self.perform = perform
        self.open_window = open_window
        self.save_apps = save_apps
        self.ask_app_name = ask_app_name
        self._toaster_factory = toaster_factory
        self._toaster: Any = None
        self.play_sound = play_sound or _system_sound
        self.items: dict[str, Item] = {}
        self.status = "starting"
        self.hover: Optional[str] = None
        self.changed = True  # the cards need drawing again
        self._missed: dict[tuple[str, str], float] = {}
        self._tests = 0
        self.counts: dict[str, int] = {}

    # -- settings --------------------------------------------------------------------------------
    @property
    def style(self) -> str:
        s = self.settings.get("notify_style", "cards")
        return s if s in dict(STYLES) else "cards"

    def toaster(self) -> Any:
        if self._toaster is None and self._toaster_factory is not None:
            self._toaster = self._toaster_factory()
        return self._toaster

    def _route(self, kind: str) -> str:
        style_ = self.style
        want = "toast" if style_ == "windows" or (style_ == "mixed" and kind == "note") else "card"
        if want == "toast":
            t = self.toaster()
            if t is None or not getattr(t, "ok", False):
                return "card"  # Windows refused: PhonyScreen's cards instead
        return want

    # -- from the Bluetooth link -----------------------------------------------------------------
    def on_link(self, kind: str, value: Any, *, front: bool = False, quiet: bool = False) -> None:
        if kind == "status":
            self.status = str(value)
        elif kind == "app":
            app_id, name = value
            if app_id and name:
                entry = self.apps.setdefault(app_id, {"muted": False})
                if entry.get("name") != name:
                    entry["name"] = name
                    self.save_apps(self.apps)
        elif kind == "removed":
            for key, it in list(self.items.items()):
                if it.uid == value:
                    self._drop(key)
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
        if n.category in ancs.CALLS:
            self._call(n, front)
            return
        if n.event == ancs.MODIFIED:  # a change to one on screen: new text, no new card
            it = self.items.get(str(n.uid))
            if it is not None and it.route == "card":
                it.title, it.text = self._title_text(n)
                self.changed = True
            return
        if not self.settings.get("notify", True) or n.preexisting:
            return
        if n.app_id and (self.apps.get(n.app_id) or {}).get("muted"):
            return
        if front and self.settings.get("notify_front", "show") == "hide":
            return
        if n.category == ancs.MISSED_CALL:
            key = (n.title, n.date)
            now = time.time()
            self._missed = {k: t for k, t in self._missed.items() if now - t < MISSED_MEMORY}
            if key in self._missed:
                return
            self._missed[key] = now
        route = self._route("note")
        if route == "card" and quiet:
            return  # Windows' Do Not Disturb (toasts: Windows decides)
        title, text = self._title_text(n)
        it = Item(key=str(n.uid), kind="note", title=title, text=text, app=app_label(n.app_id, self.apps),
                  app_id=n.app_id, category=n.category, uid=n.uid, silent=n.silent, route=route,
                  expires=time.monotonic() + NOTE_SECONDS)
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
        if n.category == ancs.INCOMING_CALL:
            it = Item(key=CALL_KEY, kind="ringing", title=n.title or "Unknown caller", uid=n.uid,
                      category=n.category, route=self._route("call"), started=time.time())
        else:  # an ongoing call: keep the start time if it was answered here
            old = self.items.get(CALL_KEY)
            it = Item(key=CALL_KEY, kind="call", title=n.title or (old.title if old else "Call"), uid=n.uid,
                      category=n.category, route=self._route("call"),
                      started=old.started if old is not None and old.kind == "call" else time.time())
        self._show(it)

    # -- showing --------------------------------------------------------------------------------
    def _show(self, it: Item) -> None:
        old = self.items.pop(it.key, None)
        if old is not None and old.route == "toast" and it.route != "toast":
            self._remove_toast(old.key)
        self.items[it.key] = it
        if it.route == "toast":
            self._toast(it)
        else:
            if it.kind == "note" and not it.silent and self.settings.get("notify_sound", False):
                with contextlib.suppress(Exception):
                    self.play_sound()
            notes = [k for k, v in self.items.items() if v.route == "card" and v.kind == "note"]
            for k in notes[:-MAX_NOTE_CARDS]:
                self.items.pop(k, None)
        self.changed = True

    def _toast(self, it: Item) -> None:
        from phonyscreen import toasts

        t = self.toaster()
        sound = bool(self.settings.get("notify_sound", False)) and not it.silent
        if it.kind == "note":
            xml = toasts.note_xml(it.key, it.title, it.text, it.app, sound)
        else:
            xml = toasts.call_xml(it.key, it.title, it.kind == "ringing", sound)
        if t is None or not t.show(it.key, xml):
            it.route = "card"

    def _remove_toast(self, key: str) -> None:
        t = self._toaster
        if t is not None:
            t.remove(key)

    def _drop(self, key: str) -> None:
        it = self.items.pop(key, None)
        if it is None:
            return
        if it.route == "toast":
            self._remove_toast(key)
        self.changed = True

    # -- clicks (cards, toasts) ----------------------------------------------------------------------
    def press(self, key: str, action: str) -> None:
        it = self.items.get(key)
        if action == "open":
            self.open_window()
            if it is not None and it.kind == "note":
                self._drop(key)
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
                    self._show(Item(key=key, kind="call", title=it.title, route=it.route, started=time.time(), test=True))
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
                if self.hover is not None and it.route == "card":
                    it.expires = now + 2.0
                    continue
                if it.route == "toast":
                    self.items.pop(key, None)  # Windows keeps it in its list; we forget it
                else:
                    self._drop(key)
        if any(it.kind == "call" and it.route == "card" for it in self.items.values()):
            sec = int(time.time())
            if sec != getattr(self, "_last_sec", None):
                self._last_sec = sec
                self.changed = True
        changed, self.changed = self.changed, False
        return changed

    def cards(self) -> list[Item]:
        return [it for it in self.items.values() if it.route == "card"]

    # -- About > Developer: try the looks without a phone -------------------------------------------
    def test_note(self) -> None:
        self._tests += 1
        it = Item(key=f"test-{self._tests}", kind="note", title="Gamze Uc",
                  text="Running ten minutes late, see you at the entrance.", app="Messages",
                  category=ancs.SOCIAL, route=self._route("note"), expires=time.monotonic() + NOTE_SECONDS, test=True)
        if not self.settings.get("notify_text", True):
            it.text = ""
        self._show(it)

    def test_call(self) -> None:
        self._show(Item(key=CALL_KEY, kind="ringing", title="Gamze Uc", route=self._route("call"),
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
GREEN, RED = (48, 209, 88), (255, 69, 58)


def _ellipsize(s: str, size: int, max_w: int, weight: str = "regular") -> str:
    f = style.font(size, weight)
    if f.size(s)[0] <= max_w:
        return s
    while s and f.size(s + "…")[0] > max_w:
        s = s[:-1]
    return s.rstrip() + "…"


def _button(w: int, h: int, label: str, color: tuple, hover: bool, size: int) -> pygame.Surface:
    c = tuple(min(255, v + 25) for v in color[:3]) if hover else color
    s = style.round_rect(w, h, h / 2, c).copy()
    style.blit_center(s, style.text(label, size, style.ON_ACCENT, "semibold"), (w / 2, h / 2))
    return s


def _duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60:02d}:{seconds % 60:02d}"


def render_cards(items: list[Item], ui: float, hover: Optional[str] = None,
                 now_wall: Optional[float] = None) -> tuple[Optional[pygame.Surface], list]:
    """The cards stacked bottom up (the newest note nearest the corner, calls on top): the picture and its
    hit rectangles ((x, y, w, h), "action:key")."""
    if not items:
        return None, []
    now_wall = time.time() if now_wall is None else now_wall

    def p(v: float) -> int:
        return max(1, round(v * ui))

    w = p(356)
    gap = p(10)
    pad = p(14)
    surfaces: list[tuple[pygame.Surface, list]] = []
    calls = [it for it in items if it.kind in ("ringing", "call")]
    notes = [it for it in items if it.kind == "note"]
    for it in calls + notes:
        hits: list = []
        if it.kind == "note":
            fs, small = p(14), p(12)
            icon = p(38)
            tw = w - 3 * pad - icon
            lines = style.wrap(it.text, fs, tw)[:3] if it.text else []
            if len(style.wrap(it.text, fs, tw)) > 3 and lines:
                lines[-1] = _ellipsize(lines[-1] + " …", fs, tw)
            h = pad + small + p(4) + fs + p(4) + len(lines) * (fs + p(5)) + pad
            h = max(h, icon + 2 * pad)
            s = pygame.Surface((w, h), pygame.SRCALPHA)
            s.blit(style.round_rect(w, h, p(18), CARD_BG), (0, 0))
            s.blit(style.round_rect(w, h, p(18), CARD_EDGE, 1), (0, 0))
            color = CATEGORY_COLORS.get(it.category, (110, 110, 120))
            s.blit(style.round_rect(icon, icon, p(9), color), (pad, pad))
            style.blit_center(s, style.text((it.app[:1] or "•").upper(), p(18), style.ON_ACCENT, "semibold"),
                              (pad + icon / 2, pad + icon / 2))
            x = pad * 2 + icon
            head = style.text(_ellipsize(it.app.upper(), small, tw - p(40)), small, style.ON_DARK_MUTED)
            s.blit(head, (x, pad))
            close_key = f"close:{it.key}"
            if hover is not None and hover.endswith(":" + it.key):  # the ×, on hover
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
            hits.append(((0, 0, w, h), f"open:{it.key}"))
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
            s.blit(style.text("iPhone · incoming call", p(13), style.ON_DARK_MUTED), (x, pad + p(32)))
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
        surfaces.append((s, hits))
    total = sum(s.get_height() for s, _ in surfaces) + gap * (len(surfaces) - 1)
    out = pygame.Surface((w, total), pygame.SRCALPHA)
    all_hits: list = []
    y = 0
    for s, hits in surfaces:
        out.blit(s, (0, y))
        all_hits += [((hx, hy + y, hw, hh), name) for (hx, hy, hw, hh), name in hits]
        y += s.get_height() + gap
    return out, all_hits


def premultiplied_bgra(surf: pygame.Surface) -> bytes:
    from phonyscreen import minimize

    return minimize.premultiply(minimize.surface_rgba(surf), bgra=True).tobytes()


def card_position(size: tuple[int, int], work: tuple[int, int, int, int], ui: float) -> tuple[int, int]:
    """Bottom right of the work area (above the taskbar), like Windows' own notifications."""
    m = round(16 * ui)
    return work[2] - size[0] - m, work[3] - size[1] - m
