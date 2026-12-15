"""Input from the PC turned into what the phone gets (moved out of viewer.py, 2026-12-13): typed text
(`TypedText`, `TypedWord`), the gestures (`ScrollGesture`, `PinchGesture`, `FingerTracker`, `PadBridge`,
`BezelDrag`, `SystemSwipe`) and the picture geometry they use (the frame around the screen, window -> picture
coordinates, the Home zones). docs/GESTURES.md explains the model; phonyscreen/touch.py plays the fingers."""
from __future__ import annotations

import logging
import sys
import threading
import time
import unicodedata
from typing import Any, Callable, Optional

import pygame
from pymobiledevice3.remote.core_device import vnc_server as vs

from phonyscreen import chrome
from phonyscreen import gesturelab as lab
from phonyscreen import touch as tc

logger = logging.getLogger("phonyscreen.viewer")  # the log keeps its old name (moved code)


HOME_BUTTON = vs._BTN_HOME


class TypedText:
    """Text typed on Windows comes twice: KEYDOWN (``ev.unicode``) and then TEXTINPUT. Unicode input
    (SendInput with KEYEVENTF_UNICODE, which automation tools use; likely also the emoji panel, the
    touch keyboard, IMEs and voice typing) comes only as TEXTINPUT. Keys send their character on
    KEYDOWN, so a TEXTINPUT that only repeats the KEYDOWN just before it is skipped."""

    WINDOW = 0.25  # s: the TEXTINPUT follows its KEYDOWN in the same batch of events

    def __init__(self) -> None:
        self._last = ("", 0.0)

    def key_down(self, char: str, now: float) -> None:
        self._last = (char, now)

    def to_send(self, text: str, now: float) -> str:
        """What of a TEXTINPUT still has to go to the phone ("" = its KEYDOWN sent it)."""
        char, t = self._last
        self._last = ("", 0.0)
        return "" if char and text == char and now - t <= self.WINDOW else text


def one_grapheme_each(text: str) -> bool:
    """Every character is a whole letter on the phone (one Backspace deletes it): no combining
    marks, variation selectors (❤️), joiners, skin tones, flags, keycaps, tags or control characters."""
    for c in text:
        o = ord(c)
        if (o < 0x20 or unicodedata.combining(c) or 0xFE00 <= o <= 0xFE0F or o in (0x200D, 0x20E3)
                or 0x1F3FB <= o <= 0x1F3FF or 0x1F1E6 <= o <= 0x1F1FF or 0xE0000 <= o <= 0xE007F):
            return False
    return True


class TypedWord:
    """What PhonyScreen typed since the last space, so a paste never lands right after a letter.

    Non-ASCII text is pasted (``_type_text``), and iOS's smart insert puts a space in front of a
    paste that follows a letter: k, i, ş, i came out as "ki şi" (2026-12-08). So a paste in the
    middle of a word deletes the part of the word we typed and pastes it again with the new text:
    then a space (or whatever was there before we started typing) comes before the paste.

    Only text we typed is ever deleted, and only while we know the cursor stayed behind it: a
    touch, a button, an arrow or any other key, a Cmd/Ctrl/Alt combo, the window losing focus or
    a pause of ``EXPIRE`` s forgets the word (the next paste is a plain one, as before).
    Known limit: a first letter iOS capitalized on its own (start of a sentence) comes back as typed."""

    EXPIRE = 10.0  # s without typing: the user may have touched the phone itself
    MAX = 40  # characters: longer runs aren't words, paste plainly

    def __init__(self) -> None:
        self.text = ""
        self.t = 0.0

    def forget(self) -> None:
        self.text = ""

    def _fresh(self, now: float) -> None:
        if now - self.t > self.EXPIRE:
            self.text = ""
        self.t = now

    def key(self, keysym: int, now: float) -> None:
        """A key press sent to the phone (the character's keysym, as the window sends it)."""
        self._fresh(now)
        if keysym in (0xFFE1, 0xFFE2):  # Shift doesn't move the cursor
            return
        if 0x21 <= keysym <= 0x7E:
            self.text += chr(keysym)
        elif keysym == 0xFF08:  # Backspace: our last character is gone ("" = nothing of ours left)
            self.text = self.text[:-1]
        else:  # space, Enter, Tab (a boundary), or arrows, Delete, Esc ... (the cursor may have moved)
            self.text = ""

    def paste(self, text: str, now: float) -> tuple[int, str]:
        """How to type ``text``: (characters before the cursor to paste over, what to paste). Remembers the result."""
        self._fresh(now)
        before = self.text
        if before and text and len(before) + len(text) <= self.MAX and one_grapheme_each(before + text):
            erase, out = len(before), before + text
        else:
            erase, out = 0, text
        tail = out.split()[-1] if out.split() else ""
        self.text = "" if not out or out[-1].isspace() else tail
        return erase, out


def text_input_events(text: str) -> list[tuple[Any, ...]]:
    """The phone input for a piece of text, like KEYDOWN sends it: ASCII as US key positions,
    everything else (ç ş ğ ı İ ü ö, emoji ...) pasted through the phone's clipboard."""
    out: list[tuple[Any, ...]] = []
    run = ""
    for c in text:
        if 0x20 <= ord(c) <= 0x7E:
            if run:
                out.append(("type_text", run))
                run = ""
            out += [("key", True, ord(c)), ("key", False, ord(c))]
        elif c.isprintable():
            run += c
    if run:
        out.append(("type_text", run))
    return out


EDGE_MARGIN = 0.03  # touches starting this close to an edge snap to it (fraction of size)
BEZEL_FRACTION = 0.035  # dark frame around the screen, as a fraction of its short side ...
BEZEL_MIN, BEZEL_MAX = 12, 20  # ... in pixels
BEZEL_DRAG = 6  # a press on the frame becomes a touch at the nearest screen edge once it moves this far


_ORIGIN_Y = chrome.origin_y(1.0)  # top of the phone frame in the window: below the pill bar (x Windows' scaling)


# A turn the user adds to the iPhone's own rotation (#224, UX review 2026-12-15): upright, a quarter turn right or
# left; never upside down. The mini bar's button cycles them in this order; the "⋯" menu turns left / right.
TURNS = (0, 90, 270)


def shown_rotation(phone_rot: int, turn: int = 0) -> int:
    """Clockwise degrees to turn the picture: the phone's own orientation plus the user's ``turn`` (``TURNS``),
    never upside down (180 is shown upright)."""
    base = int(phone_rot) % 360
    if base == 180:
        base = 0
    shown = (base + int(turn)) % 360
    return 0 if shown == 180 else shown


def next_turn(turn: int) -> int:
    """The mini bar's rotate button: upright -> right -> left -> upright (every position within two clicks)."""
    return TURNS[(TURNS.index(turn) + 1) % len(TURNS)] if turn in TURNS else 0


def turned(turn: int, way: str) -> int:
    """The "⋯" menu's Rotate right / Rotate left: a quarter turn that way, never past upright to upside down."""
    if way == "right":
        return {270: 0, 0: 90}.get(turn, turn)
    return {90: 0, 0: 270}.get(turn, turn)


def phone_origin_y() -> int:
    return _ORIGIN_Y


def set_phone_origin_y(y: int) -> None:
    global _ORIGIN_Y
    _ORIGIN_Y = int(y)


def bezel_width(w: int, h: int) -> int:
    """The frame around a w x h phone picture: 12..20 px, growing with the phone."""
    return max(BEZEL_MIN, min(BEZEL_MAX, round(min(w, h) * BEZEL_FRACTION)))


def window_to_picture(pos: tuple[int, int], disp: tuple[int, int], bezel: int) -> tuple[int, int]:
    """Window position -> phone-picture pixels, clamped to the screen: a point on the frame maps to
    the nearest screen edge (a corner of the frame to the screen's corner)."""
    x = max(0, min(disp[0] - 1, pos[0] - bezel))
    y = max(0, min(disp[1] - 1, pos[1] - phone_origin_y() - bezel))
    return x, y


def on_bottom_frame(pos: tuple[int, int], disp: tuple[int, int], bezel: int) -> bool:
    """On the frame below the screen (window coordinates): where a two-finger swipe up means Home."""
    top = phone_origin_y() + bezel + disp[1]
    return 0 <= pos[0] < disp[0] + 2 * bezel and top <= pos[1] < top + bezel


PAD_HOME_ZONE = 0.08  # two-finger Home zone: the frame below the screen plus this much of the screen's bottom
PAD_TOP_ZONE = 0.06  # two-finger top-edge zone: the frame above the screen plus this much of its top (~ the status bar)


def in_pad_top_zone(pos: tuple[int, int], disp: tuple[int, int], bezel: int) -> bool:
    """Where a two-finger touchpad swipe down starts at the top edge itself (window coordinates): the frame above
    the screen plus the top PAD_TOP_ZONE of the screen. Notification Center (top left) and Control Center (top
    right) start only there; a scroll's finger stays 28 pt from the edges, so they opened only now and then
    (owner 2026-12-14). Sideways and upward two-finger moves there still scroll."""
    top = phone_origin_y() + bezel
    return 0 <= pos[0] < disp[0] + 2 * bezel and top - bezel <= pos[1] < top + disp[1] * PAD_TOP_ZONE


def in_pad_home_zone(pos: tuple[int, int], disp: tuple[int, int], bezel: int) -> bool:
    """Where a two-finger touchpad swipe up means Home (window coordinates): the frame below the
    screen plus the bottom PAD_HOME_ZONE of the screen. The frame alone (12-20 px) was too thin to
    hit reliably with a touchpad pointer (owner, 2026-12-01). In the screen part, sideways and
    downward two-finger moves still scroll; a scroll upward started there goes Home instead (1 of 38
    recorded upward strokes started there)."""
    if on_bottom_frame(pos, disp, bezel):
        return True
    top = phone_origin_y() + bezel
    return (bezel <= pos[0] < bezel + disp[0]
            and top + disp[1] * (1 - PAD_HOME_ZONE) <= pos[1] < top + disp[1])


def touchpad_up_sign() -> int:
    """Sign of the wheel's precise_y when two fingers move UP on the touchpad. Windows' setting
    (Settings > Touchpad > Scrolling direction; registry value PrecisionTouchPad / ScrollDirection):
    0 = "Down motion scrolls up" (the default; fingers up give negative values, measured on the
    owner's PC on 2026-11-24 from raw touchpad contacts), 1 = "Down motion scrolls down"."""
    if sys.platform != "win32":
        return -1
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\PrecisionTouchPad") as k:
            value, _ = winreg.QueryValueEx(k, "ScrollDirection")
        return 1 if int(value) == 1 else -1
    except (OSError, ValueError):
        return -1


def on_bezel(pos: tuple[int, int], disp: tuple[int, int], bezel: int) -> bool:
    """On the frame around the screen (window coordinates)?"""
    y0 = phone_origin_y()
    outer = pygame.Rect(0, y0, disp[0] + 2 * bezel, disp[1] + 2 * bezel)
    return outer.collidepoint(pos) and not pygame.Rect(bezel, y0 + bezel, *disp).collidepoint(pos)


class BezelDrag:
    """A press on the frame waits. Moved BEZEL_DRAG px, it becomes a touch that starts at the nearest
    screen edge (where iOS starts Home, Back, Notification and Control Center); let go before that,
    it was a tap on the frame and does nothing. Keyed by "mouse" or a touchscreen finger id."""

    def __init__(self) -> None:
        self.pending: dict[Any, tuple[tuple[int, int], tuple[int, int]]] = {}  # key -> (press pos, edge point)
        self.systems: set[Any] = set()  # pending presses on the bottom frame: system gestures (SystemSwipe)

    def press(self, key: Any, pos: tuple[int, int], edge: tuple[int, int], system: bool = False) -> None:
        self.pending[key] = (pos, edge)
        if system:
            self.systems.add(key)
        else:
            self.systems.discard(key)
        lab.rec("decide", what="bezel_press", key=key, pos=pos, edge=edge, system=system)

    def system(self, key: Any) -> bool:
        """A pending press on the bottom frame (ask before ``move`` turns it into a drag)."""
        return key in self.systems and key in self.pending

    def move(self, key: Any, pos: tuple[int, int]) -> Optional[tuple[int, int]]:
        """The edge point where the touch starts, once the press has moved far enough; else None."""
        p = self.pending.get(key)
        if p is None or max(abs(pos[0] - p[0][0]), abs(pos[1] - p[0][1])) < BEZEL_DRAG:
            return None
        del self.pending[key]
        lab.rec("decide", what="bezel_drag_start", key=key, edge=p[1], system=key in self.systems)
        return p[1]

    def release(self, key: Any) -> bool:
        """True if this was a pending press (a tap on the frame: ignore it)."""
        self.systems.discard(key)
        if self.pending.pop(key, None) is None:
            return False
        lab.rec("decide", what="bezel_tap_ignored", key=key)
        return True

    def waiting(self, key: Any) -> bool:
        return key in self.pending


class SystemSwipe:
    """A drag that starts on the frame below the screen is a system gesture: no touches reach the
    phone (iOS took the injected drag as one in the app and scrolled a scrollable page a little),
    and when it lets go, up and lifted = Home, up and held = App Switcher (tc.HomeSwipe's rules).
    Drags that start on the screen stay ordinary touches. Keyed like BezelDrag."""

    def __init__(self) -> None:
        self.active: dict[Any, tc.HomeSwipe] = {}

    def start(self, key: Any, y: float, h: float, t: float) -> None:
        s = tc.HomeSwipe()
        s.down(h - 1, h, t)  # from the bottom edge of the screen
        s.move(y, t)
        self.active[key] = s
        lab.rec("decide", what="system_swipe_start", key=key)

    def owns(self, key: Any) -> bool:
        return key in self.active

    def move(self, key: Any, y: float, t: float) -> None:
        s = self.active.get(key)
        if s is not None:
            s.move(y, t)

    def end(self, key: Any, y: float, t: float) -> Optional[str]:
        s = self.active.pop(key, None)
        return s.up(y, t) if s is not None else None

    def cancel(self) -> None:
        self.active.clear()


def snap_to_edges(x: int, y: int, w: int, h: int) -> tuple[int, int]:
    """iOS starts system gestures (Home, Control Center, back) only from the very edge."""
    mx = max(6, round(w * EDGE_MARGIN))
    my = max(6, round(h * EDGE_MARGIN * 0.6))
    x0, y0 = x, y
    if x < mx:
        x = 0
    elif x > w - 1 - mx:
        x = w - 1
    if y < my:
        y = 0
    elif y > h - 1 - my:
        y = h - 1
    if lab.REC is not None and (x, y) != (x0, y0):
        lab.rec("decide", what="edge_snap", frm=(x0, y0), to=(x, y), size=(w, h))
    return x, y


SCROLL_MIN, SCROLL_MAX = 0.10, 0.50  # what 0% and 100% on the Scroll speed row mean


def scroll_factor(settings: dict) -> float:
    return SCROLL_MIN + (SCROLL_MAX - SCROLL_MIN) * float(settings["scroll"])


def phone_pt_per_px(mirror: Any, disp: tuple[int, int]) -> float:
    """Phone points per picture pixel (iPhone screens are 3x: 1206 px = 402 pt)."""
    ds = getattr(mirror, "_display_size", None) or (1206, 2622)
    return (min(ds) / 3.0) / max(1, min(disp))


def scroll_gain(settings: dict) -> float:
    """"Scroll speed" as a multiplier for the touchpad and the mouse wheel: 0.5x .. 1.5x (default 0.95x)."""
    return 0.5 + float(settings["scroll"])


PAD_WHEEL_QUIET = 1.2  # Windows keeps sending wheel events this long after the fingers lift (its own coasting)


class ScrollGesture:
    """Touchpad scrolling when only wheel events arrive (no raw touchpad contacts): a one-finger drag
    on the phone that follows the wheel deltas and lifts RELEASE_AFTER after they stop. Windows' own
    coasting arrives as more deltas, and the finger then rests before lifting, so nothing flings
    twice.

    One exception: two fingers swiping UP with the pointer on the bottom frame (below the screen)
    press Home. Only the frame: with the old zone (bottom 6 % of the screen too), scrolling a list
    with the pointer resting near the bottom went Home by accident (gesture lab, 2026-11-24)."""

    RELEASE_AFTER = 0.12
    HOME_DISTANCE = 0.08  # fingers up this far (fraction of the screen height) on the bottom frame: Home
    HOME_QUIET = 1.0  # after Home, swallow the rest of that swipe (Windows' own coasting) this long

    def __init__(self, up_sign: int = -1) -> None:
        self.stroke: Optional[tc.Stroke] = None
        self.last = 0.0
        self.up_sign = up_sign  # sign of dy when the fingers move up (Windows' scroll direction setting)
        self.home: Optional[list] = None  # [fingers-up px so far, Home sent] during a swipe on the bottom frame
        self.home_quiet_until = 0.0

    @property
    def active(self) -> bool:
        return self.stroke is not None or self.home is not None

    def feed(self, start: tuple[int, int], dx: float, dy: float, w: int, h: int, now: float,
             home_bar: bool = False, pt: float = 1.0) -> list[tuple]:
        """``home_bar``: the pointer is on the bottom frame. Returns ("touch", ...) events, or
        ('button', HOME_BUTTON) for a swipe up on the bottom frame."""
        out: list[tuple] = []
        if not self.active and now < self.home_quiet_until:
            self.home_quiet_until = now + self.HOME_QUIET  # still coasting: keep swallowing
            return out
        if not self.active and home_bar and abs(dy) >= abs(dx) and dy * self.up_sign > 0:
            self.home = [0.0, False]
            lab.rec("decide", what="scroll_home_start", start=start)
        if self.home is not None:
            self.last = now
            self.home[0] += dy * self.up_sign
            if self.home[1]:
                self.home_quiet_until = now + self.HOME_QUIET
            elif self.home[0] >= h * self.HOME_DISTANCE:
                self.home[1] = True
                self.home_quiet_until = now + self.HOME_QUIET
                logger.info("touchpad swipe up on the bottom frame -> Home")
                lab.rec("decide", what="home", src="wheel")
                return [("button", HOME_BUTTON)]
            return out  # no touches during a swipe on the bottom frame
        if not dx and not dy:
            return out
        if self.stroke is None:
            scr = tc.Screen(w, h, pt)
            self.stroke = tc.Stroke("scroll", scr, start, tc.axis_lock(dx, dy), (dx, dy), now, out, timeshift=True)
            lab.rec("decide", what="scroll_start", start=start, at=self.stroke.pos)
        self.stroke.move(dx, dy, now, out)
        self.last = now
        return out

    def tick(self, now: float) -> list[tuple]:
        out: list[tuple] = []
        if self.active and now - self.last > self.RELEASE_AFTER:
            if self.home is not None:
                lab.rec("decide", what="scroll_home_end", sent=self.home[1])
                self.home = None
                return out
            if self.stroke is not None and now >= self.stroke.rest_until:
                lab.rec("decide", what="scroll_release", quiet=round(now - self.last, 3))
                self.stroke.lift(now, out)
                self.stroke = None
        return out


class PinchGesture:
    """Ctrl+wheel (what a touchpad pinch sends on Windows when raw contacts aren't available)
    -> two fingers pinching on the phone."""

    RELEASE_AFTER = 0.15

    def __init__(self) -> None:
        self.active = False
        self.center = (0, 0)
        self.dist = 0.0
        self.last = 0.0
        self.limits = (20.0, 200.0)

    def _points(self) -> list[tuple[float, float]]:
        cx, cy = self.center
        half = self.dist / 2
        return [(cx - half, float(cy)), (cx + half, float(cy))]

    def feed(self, center: tuple[int, int], amount: float, w: int, h: int, now: float, speed: float = 1.0) -> list[tuple]:
        short = min(w, h)
        amount *= speed
        phase = "move"
        if not self.active:
            self.limits = (24.0, short * 0.8)
            self.dist = short * 0.25
            half = self.limits[1] / 2 + 2
            self.center = (int(min(max(center[0], half), w - 1 - half)), int(min(max(center[1], 30), h - 31)))
            self.active, phase = True, "down"
            lab.rec("decide", what="pinch_start", center=self.center, wanted=center, dist=self.dist)
        self.dist = min(max(self.dist * (1.12 ** amount), self.limits[0]), self.limits[1])
        self.last = now
        return [("touch", f"pinch{i}", phase, x, y, now) for i, (x, y) in enumerate(self._points())]

    def tick(self, now: float) -> list[tuple]:
        if self.active and now - self.last > self.RELEASE_AFTER:
            self.active = False
            lab.rec("decide", what="pinch_end", dist=self.dist)
            return [("touch", f"pinch{i}", "up", x, y, now) for i, (x, y) in enumerate(self._points())]
        return []


class FingerTracker:
    """Touchscreen fingers -> fingers on the phone, 1:1 with their real timing. A lone finger near an
    edge snaps to it (iOS starts edge gestures only at the very edge); one that swipes up from the
    bottom edge presses Home (iOS ignores injected Home swipes), held still first: App Switcher."""

    def __init__(self) -> None:
        self.down_ids: set[int] = set()
        self.solo: Optional[int] = None  # the lone finger that may be a Home swipe
        self.swipe = tc.HomeSwipe()
        self.home_swipe = False  # set by up() when that finger swiped up: the caller presses Home
        self.app_switcher = False  # set by up() when it swiped up and held still: the caller opens the App Switcher

    def down(self, finger: int, x: int, y: int, w: int, h: int, now: Optional[float] = None) -> list[tuple]:
        now = time.perf_counter() if now is None else now
        if finger in self.down_ids or len(self.down_ids) >= 5:
            return []
        if not self.down_ids:  # a lone finger near the edge starts an edge gesture
            x, y = snap_to_edges(x, y, w, h)
            self.solo = finger
            self.swipe.down(y, h, now)
        else:
            self.solo = None  # a second finger: not a Home swipe
            self.swipe.cancel()
        self.down_ids.add(finger)
        return [("touch", ("f", finger), "down", x, y, now)]

    def move(self, finger: int, x: int, y: int, now: Optional[float] = None) -> list[tuple]:
        now = time.perf_counter() if now is None else now
        if finger not in self.down_ids:
            return []
        if self.solo == finger:
            self.swipe.move(y, now)
        return [("touch", ("f", finger), "move", x, y, now)]

    def up(self, finger: int, x: Optional[int] = None, y: Optional[int] = None, now: Optional[float] = None) -> list[tuple]:
        now = time.perf_counter() if now is None else now
        if finger not in self.down_ids:
            return []
        self.down_ids.discard(finger)
        if self.solo == finger:
            self.solo = None
            what = self.swipe.up(y if y is not None else 0, now) if y is not None else None
            if what == "home":
                self.home_swipe = True
            elif what == "switcher":
                self.app_switcher = True
        return [("touch", ("f", finger), "up", x, y if y is not None else 0.0, now) if x is not None
                else ("touch", ("f", finger), "up", None, 0.0, now)]


class PadBridge:
    """Raw touchpad contacts (padraw, its own thread) -> PadGesture -> the phone. ``context()``
    describes the window when a gesture starts; ``post(event)`` sends one to the phone."""

    def __init__(self, context: Callable[[], Optional[tc.PadContext]], post: Callable[[tuple], None],
                 natural: bool = True) -> None:
        self.context = context
        self.post = post
        self.frames = tc.PadFrames()
        self.gesture = tc.PadGesture(natural)
        self.lock = threading.Lock()
        self.last_down = -1e9  # last frame with fingers on the touchpad
        self.size_mm = (120.0, 80.0)
        self.seen = False

    def on_report(self, dev: int, contacts: list, count: int, size_mm: list, t: Optional[float] = None) -> None:
        t = time.perf_counter() if t is None else t
        if lab.REC is not None:
            lab.rec("pad", d=dev, n=count, c=contacts, size=size_mm)
        with self.lock:
            self.seen = True
            if size_mm and size_mm[1] > 10:
                self.size_mm = (float(size_mm[0]), float(size_mm[1]))
            frame = self.frames.report(contacts, count)
            if frame is None:
                return
            if frame:
                self.last_down = t
            events = self.gesture.frame(t, frame, self.context)
        for e in events:
            self.post(e)

    def tick(self, t: float) -> None:
        with self.lock:
            events = self.gesture.tick(t)
        for e in events:
            self.post(e)

    def owns_wheel(self, t: float) -> bool:
        """Wheel events now come from the touchpad (fingers on it, or Windows still coasting after
        they lifted): the raw contacts already drive the phone, so ignore them."""
        return self.gesture.active or t - self.last_down < PAD_WHEEL_QUIET
