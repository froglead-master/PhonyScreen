"""First-run setup as a checklist window (owner's pick "Setup B"): every step is listed at the left
and ticks itself off as soon as PhonyScreen sees it done; the right side explains the current step.

Only steps that can wait for something are listed (owner 2026-12-12: "Administrator rights" ticked itself
off on the installed 0.5.0, which said nothing). Administrator rights are settled before the window opens
(the Tunnel service, or Windows' prompt for a zip copy) and the firewall rule is made by the installer /
the launcher, so neither is a step; the All set page says what a zip copy does (``SetupFlow.notes``).

The flow (``SetupFlow``) runs the checks on a thread of its own; the checks are passed in, so the
flow can be tested without a phone (launcher.py passes the real ones). A check returns
``(done, detail)``; raising ``SetupError`` stops setup with that message (e.g. iOS too old), raising
``setupproblem.StepProblem`` shows what's wrong and what to do, and the step goes on checking (0.9.1).
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import pygame

from phonyscreen import minimize, style, uianim, winwindow
from phonyscreen.setupproblem import CABLE_FOR_NOW, Problem, StepProblem

logger = logging.getLogger(__name__)

# the steps whose words may go into the log. The iPhone's and the Bluetooth step show its name ("Jane's iPhone"), which stays in the
# window (0.9.1: reports for public issues held it); a new step isn't logged in words until someone has looked at them
LOGS_DETAIL = frozenset(("apple", "trust", "devmode", "image", "wifi", "hello"))

CABLE_NOTE = "PhonyScreen uses only the USB cable: that's on in Settings › General."
CABLE_READY_FOR_NOW = ("PhonyScreen is ready. Start it and plug the iPhone in: Wi-Fi access isn't on yet. PhonyScreen asks the iPhone "
                       "again each time it's plugged in.")
CABLE_READY = ("PhonyScreen is ready. From now on, start it and plug the iPhone in: it uses only the USB cable (Settings › "
               "General).")
POLL = 3.0  # seconds between checks while a step waits for the user
FOOTER_H = 98  # px at 100 %: the line, what setup is doing, the buttons
PRESSED = 0.88  # a grey button held down, darker
FOCUS = (77, 163, 255)  # the ring around the button Tab is on
GUIDE_URL = "https://github.com/froglead-master/PhonyScreen/blob/main/docs/SETUP.md"
STORE_URL = "ms-windows-store://search/?query=Apple%20Devices"
BLUETOOTH_URL = "ms-settings:bluetooth"
# owner 2026-12-11: Phone Link runs with its notifications and calls already off (Windows' Settings >
# Bluetooth & devices > Mobile devices > the iPhone); removing the phone there may take the Bluetooth pairing too
PHONE_LINK_NOTE = ("Phone Link is running too. If its notifications are on, each one shows twice: turn off "
                   "Notifications and Calls in Windows' Settings › Bluetooth & devices › Mobile devices.")


class SetupError(Exception):
    """Setup can't go on (shown to the user as is)."""


@dataclass
class Step:
    key: str
    title: str
    heading: str
    body: list[str]
    note: str = ""
    action: Optional[tuple[str, str]] = None  # (id, label) of an extra button
    art: tuple[str, ...] = ()  # small pictures of what to tap on the iPhone (see phone_art)
    guide: str = ""  # its section in docs/SETUP.md ("Open the guide" opens it there)
    optional: bool = False  # a Skip button; setup finishes without it
    state: str = "todo"  # todo, now, done, skipped, fail
    detail: str = ""  # under the title in the list
    problem: Optional[Problem] = None  # what's wrong right now (setupproblem.py)
    warning: str = ""  # from the flow's ``warnings`` when the step comes up (e.g. Phone Link runs)


def default_steps() -> list[Step]:
    return [
        Step("apple", "Apple Devices app", "Install Apple Devices",
             ["The free Apple Devices app gives Windows the iPhone's USB driver: get it in the Microsoft Store.",
              "Install it, open it once and accept Apple's terms, then come back here: this step ticks off by "
              "itself."],
             action=("store", "Open Microsoft Store"), guide="apple-devices-app"),
        Step("phone", "iPhone connected", "Connect your iPhone",
             ["Connect the iPhone with a USB cable and unlock it.",
              "The cable is only needed for this setup: afterwards PhonyScreen also connects over Wi-Fi."],
             guide="iphone-connected"),
        Step("trust", "Trust this computer", "Trust this computer",
             ["On the iPhone, tap Trust and enter its passcode.",
              "No question on the iPhone? Unplug the cable, unlock the iPhone and plug it in again."],
             art=("trust",), guide="trust-this-computer"),
        Step("devmode", "Developer Mode", "Turn on Developer Mode",
             ["1.  On the iPhone, open Settings › Privacy & Security.",
              "2.  Scroll down, tap Developer Mode and switch it on.",
              "3.  Tap Restart. After the restart, unlock the iPhone and tap Turn On.",
              "Leave the cable in while the iPhone restarts."],
             note="Nothing is installed on the iPhone. Developer Mode has to stay on: turned off, PhonyScreen "
                  "stops working until it's on again.",
             art=("devmode",), guide="developer-mode"),
        Step("image", "Developer disk image", "Preparing the iPhone",
             ["Nothing to do here but keep the iPhone unlocked and the cable in. Still restarting from Developer "
              "Mode? Unlock it once it's back: this step waits for it.",
              "PhonyScreen downloads Apple's developer disk image and adds it to the iPhone: it lets the iPhone "
              "share its screen. This takes up to a minute. After every iPhone restart PhonyScreen does it "
              "again by itself."], guide="developer-disk-image"),
        Step("wifi", "Wi-Fi access", "Wi-Fi access",
             ["Nothing to do here: PhonyScreen asks the iPhone to accept connections over Wi-Fi.",
              "From now on the cable is optional: PhonyScreen finds the iPhone on your Wi-Fi when the PC and "
              "the iPhone are on the same network."], guide="wi-fi-access"),
        # v0.4: over Bluetooth, separate from the cable / Wi-Fi link; optional (Skip)
        Step("notify", "Notifications and calls", "Notifications and calls",
             ["Optional: the iPhone's notifications and calls on this PC, also while PhonyScreen is hidden.",
              "1.  On the iPhone, open Settings › Bluetooth and leave it open.",
              "2.  Click Open Bluetooth settings › Add device › Bluetooth and pick the iPhone.",
              "3.  On the iPhone, tap Pair, then Allow."],
             note="Paired already? On the iPhone, tap (i) next to this PC in Settings › Bluetooth and turn on "
                  "Share System Notifications.",
             action=("bluetooth", "Open Bluetooth settings"), art=("share",), guide="notifications-and-calls",
             optional=True),
        # v0.7 R13: optional (Skip); the button asks Windows Hello once and turns it on (hello.setup_turn_on)
        Step("hello", "Windows Hello", "Windows Hello",
             ["Optional: Windows asks for your face, fingerprint or PIN before the iPhone's screen shows, when "
              "PhonyScreen opens or comes back from the tray.",
              "After a yes, not again for 5 minutes. Always again after Windows was locked."],
             note="The iPhone's own passcode is still typed on the iPhone or PhonyScreen's keypad.",
             action=("hello", "Use Windows Hello"), guide="windows-hello", optional=True),
    ]


@dataclass
class SetupFlow:
    checks: dict[str, Callable[[], tuple[bool, str]]]
    steps: list[Step] = field(default_factory=default_steps)
    warnings: dict[str, Callable[[], str]] = field(default_factory=dict)  # step key -> a warning, or ""
    cable_only: bool = False  # "Use only the USB cable" is on: the steps say so (setup itself only ever uses the cable)
    notes: list[str] = field(default_factory=list)  # said on the All set page (e.g. a zip copy asks for admin)
    status: str = ""
    error: Optional[str] = None
    finished: bool = False
    not_saved: Any = None  # pairing.Failed: Apple's service couldn't save the new pairing (for "Couldn't connect" after setup)
    _poke: threading.Event = field(default_factory=threading.Event)
    _skip: threading.Event = field(default_factory=threading.Event)
    _again: bool = False  # Check again was pressed; the check that waits for it takes it
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: Optional[threading.Thread] = None
    poll: float = POLL

    def __post_init__(self) -> None:
        if self.cable_only:
            for st in self.steps:
                if st.key == "phone":
                    st.body = [st.body[0], CABLE_NOTE]
                elif st.key == "wifi":
                    st.body = ["Nothing to do here.", CABLE_NOTE + " Turn it off there to use Wi-Fi too."]

    @property
    def current(self) -> Optional[Step]:
        return next((s for s in self.steps if s.state in ("now", "fail")), None)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="setup", daemon=True)
        self._thread.start()

    def set_status(self, text: str) -> None:
        """A check says what it's doing (the window's status line): the step's own page again, if a problem showed."""
        cur = self.current
        if cur is not None and cur.problem is not None:
            cur.problem, cur.detail = None, ""
        self.status = text

    def check_again(self) -> None:
        self._again = True
        self._poke.set()

    def take_again(self) -> bool:
        """Was Check again pressed since the last check? (Once.)"""
        again, self._again = self._again, False
        return again

    def stopped(self) -> bool:
        return self._stop.is_set()

    def skip(self) -> None:
        """Leave the current step out, if it's optional, or if its problem offers that (go on with the cable)."""
        cur = self.current
        if cur is not None and (cur.optional or can_skip(cur.problem)) and not self.error:
            self._skip.set()
            self._poke.set()

    def stop(self) -> None:
        self._stop.set()
        self._poke.set()

    def join(self, seconds: float) -> None:
        """Until the check under way has ended, at most ``seconds``."""
        if self._thread is not None:
            self._thread.join(seconds)

    def _run(self) -> None:
        for step in self.steps:
            step.state = "now"
            self._skip.clear()
            warn = self.warnings.get(step.key)
            if warn is not None:
                try:
                    step.warning = warn() or ""
                except Exception as e:  # noqa: BLE001 - a warning that broke is no reason to stop
                    logger.info("setup warning %s failed: %s", step.key, e)
            check = self.checks.get(step.key)
            while not self._stop.is_set():
                if self._skip.is_set():
                    step.state, step.detail = "skipped", CABLE_FOR_NOW if step.key == "wifi" else "Skipped"
                    step.problem = None
                    logger.info("setup: %s skipped", step.key)
                    break
                if step.problem is None:  # (a problem stays as it is while setup checks by itself)
                    self.status = "Checking…"
                try:
                    ok, detail = check() if check else (True, "")
                except SetupError as e:
                    step.state, step.detail, self.error, step.problem = "fail", "Can't continue", str(e), None
                    self.status = ""
                    logger.warning("setup stopped at %s: %s", step.key, e)
                    return
                except StepProblem as e:
                    if self._stop.is_set():
                        return
                    if step.problem != e.problem:
                        logger.warning("setup: %s: %s (%s)", step.key, e.problem.title, e.problem.code)
                    step.detail, self.status, step.problem = e.problem.detail, e.problem.status, e.problem
                    self._wait(step)
                    continue
                except Exception as e:  # a check that broke: say so, keep trying
                    ok, detail, step.problem = False, "", None
                    self.status = f"Couldn't check: {e}"
                    logger.warning("setup check %s failed: %s", step.key, e)
                if ok:
                    step.state, step.detail, step.problem = "done", detail, None
                    logger.info("setup: %s done%s", step.key, f" ({detail})" if detail and step.key in LOGS_DETAIL else "")
                    break
                if step.problem is not None:  # it's gone, the step still waits
                    step.problem, step.detail = None, ""
                if not self.status.startswith("Couldn't"):
                    self.status = detail or "Waiting for you. This step ticks off by itself."
                self._wait(step)
            if self._stop.is_set():
                return
        self.status = ""
        self.finished = True

    def _wait(self, step: Step) -> None:
        """Until the next check: ``poll``, or Check again (then the step's own page shows while it checks)."""
        self._again = False  # (one pressed during the last check isn't meant for the next)
        self._poke.wait(self.poll)
        self._poke.clear()
        if self._again and step.problem is not None:
            step.problem, step.detail = None, ""


def can_skip(problem: Optional[Problem]) -> bool:
    return problem is not None and any(key == "skip" for key, _label in problem.buttons)


def guide_url(step: Optional[Step]) -> str:
    """The guide at the step's section, or at its problem's own one."""
    section = "" if step is None else (step.problem.guide if step.problem is not None else "") or step.guide
    return f"{GUIDE_URL}#{section}" if section else GUIDE_URL


# -- pictures of the iPhone ------------------------------------------------------------------------
ART_W, ART_H = 150, 260  # one small phone (at 100 % scaling)
IOS_BG, IOS_CELL, IOS_TEXT, IOS_DIM, IOS_BLUE = (22, 22, 24), (40, 40, 44), (245, 245, 247), (150, 150, 158), (10, 132, 255)


def phone_art(kind: str, ui: float = 1.0) -> pygame.Surface:
    """A small drawn iPhone showing what to tap: "trust" (the Trust This Computer? question),
    "devmode" (Settings > Privacy & Security > Developer Mode, switched on) or "share" (Settings >
    Bluetooth > (i) next to the PC: Share System Notifications, switched on). The thing to tap is
    ringed in the accent colour."""
    def p(v: float) -> int:
        return max(1, round(v * ui))

    w, h = p(ART_W), p(ART_H)
    surf = pygame.Surface((w, h), pygame.SRCALPHA)
    surf.blit(style.round_rect(w, h, p(24), (12, 12, 14)), (0, 0))
    surf.blit(style.round_rect(w, h, p(24), (64, 64, 70), 1.2), (0, 0))
    inner = pygame.Rect(p(6), p(6), w - p(12), h - p(12))
    surf.blit(style.round_rect(inner.w, inner.h, p(19), IOS_BG), inner.topleft)
    island = pygame.Rect(0, 0, p(40), p(11))
    island.midtop = (w // 2, inner.top + p(6))
    surf.blit(style.round_rect(island.w, island.h, island.h / 2, (0, 0, 0)), island.topleft)
    fs, small = max(8, round(9.5 * ui)), max(7, round(8.5 * ui))

    def ring(r: pygame.Rect) -> None:
        g = r.inflate(p(6), p(6))
        surf.blit(style.round_rect(g.w, g.h, min(g.h / 2, p(10)), IOS_BLUE, max(1.5, 2 * ui)), g.topleft)

    def alert(title: str, body: list[str], buttons: tuple[str, str], tap: int) -> None:
        dim = pygame.Surface(inner.size, pygame.SRCALPHA)
        dim.blit(style.round_rect(inner.w, inner.h, p(19), (0, 0, 0, 120)), (0, 0))
        for i in range(4):  # an app behind the question, dimmed
            surf.blit(style.round_rect(inner.w - p(20), p(16), p(6), IOS_CELL), (inner.x + p(10), inner.y + p(34) + i * p(22)))
        surf.blit(dim, inner.topleft)
        box = pygame.Rect(0, 0, inner.w - p(16), p(104))
        box.center = (w // 2, inner.centery + p(6))
        surf.blit(style.round_rect(box.w, box.h, p(12), (52, 52, 58)), box.topleft)
        y = box.y + p(10)
        t = style.text(title, fs, IOS_TEXT, "semibold")
        surf.blit(t, (box.centerx - t.get_width() // 2, y))
        y += t.get_height() + p(2)
        for line in body:
            img = style.text(line, small, IOS_DIM)
            surf.blit(img, (box.centerx - img.get_width() // 2, y))
            y += img.get_height()
        by = box.bottom - p(26)
        pygame.draw.line(surf, (78, 78, 86), (box.x, by), (box.right - 1, by))
        pygame.draw.line(surf, (78, 78, 86), (box.centerx, by), (box.centerx, box.bottom - 1))
        for i, label in enumerate(buttons):
            cell = pygame.Rect(box.x + i * box.w // 2, by, box.w // 2, box.bottom - by)
            img = style.text(label, fs, IOS_BLUE, "semibold" if i == tap else "regular")
            surf.blit(img, img.get_rect(center=cell.center))
            if i == tap:
                ring(img.get_rect(center=cell.center).inflate(p(8), p(2)))

    def switch_cell(y: int, lines: tuple[str, ...], ringed: bool) -> int:
        cell = pygame.Rect(inner.x + p(8), y, inner.w - p(16), p(14) + len(lines) * (small + p(2)))
        surf.blit(style.round_rect(cell.w, cell.h, p(8), IOS_CELL), cell.topleft)
        ty = cell.y + p(7)
        for line in lines:
            surf.blit(style.text(line, small, IOS_TEXT), (cell.x + p(7), ty - p(2)))
            ty += small + p(2)
        sw = pygame.Rect(0, 0, p(26), p(15))
        sw.midright = (cell.right - p(6), cell.centery)
        surf.blit(style.round_rect(sw.w, sw.h, sw.h / 2, style.GREEN), sw.topleft)
        knob = p(13)
        surf.blit(style.circle(knob, (255, 255, 255)), (sw.right - knob - p(1), sw.y + p(1)))
        if ringed:
            ring(sw)
        return cell.bottom

    if kind == "share":
        x, y = inner.x + p(8), inner.y + p(26)
        back = style.text("‹ Bluetooth", small, IOS_BLUE)
        surf.blit(back, (x, y))
        y += back.get_height() + p(8)
        surf.blit(style.text("This PC", max(9, round(11.5 * ui)), IOS_TEXT, "semibold"), (x, y))
        y += p(22)
        y = switch_cell(y, ("Share System", "Notifications"), True) + p(5)
        for line in ("Allow this device to", "show the iPhone's", "notifications."):
            surf.blit(style.text(line, small, IOS_DIM), (x + p(2), y))
            y += small + p(3)
        y += p(10)
        for label in ("Disconnect", "Forget This Device"):
            cell = pygame.Rect(x, y, inner.w - p(16), p(20))
            surf.blit(style.round_rect(cell.w, cell.h, p(6), IOS_CELL), cell.topleft)
            surf.blit(style.text(label, small, IOS_BLUE), (cell.x + p(7), cell.centery - small // 2 - p(2)))
            y += p(24)
    elif kind == "trust":
        alert("Trust This Computer?", ["Your settings and data", "will be accessible from", "this computer."],
              ("Trust", "Don't Trust"), 0)
    elif kind == "devmode":
        x, y = inner.x + p(8), inner.y + p(26)
        back = style.text("‹ Privacy & Security", small, IOS_BLUE)
        surf.blit(back, (x, y))
        y += back.get_height() + p(8)
        surf.blit(style.text("Developer Mode", max(9, round(11.5 * ui)), IOS_TEXT, "semibold"), (x, y))
        y += p(22)
        cell = pygame.Rect(x, y, inner.w - p(16), p(26))
        surf.blit(style.round_rect(cell.w, cell.h, p(8), IOS_CELL), cell.topleft)
        surf.blit(style.text("Developer Mode", small, IOS_TEXT), (cell.x + p(7), cell.centery - small // 2 - p(2)))
        sw = pygame.Rect(0, 0, p(26), p(15))
        sw.midright = (cell.right - p(6), cell.centery)
        surf.blit(style.round_rect(sw.w, sw.h, sw.h / 2, style.GREEN), sw.topleft)
        knob = p(13)
        surf.blit(style.circle(knob, (255, 255, 255)), (sw.right - knob - p(1), sw.y + p(1)))
        ring(sw)
        y = cell.bottom + p(8)
        for line in ("Developer Mode allows", "developer tools to run."):
            surf.blit(style.text(line, small, IOS_DIM), (x + p(2), y))
            y += small + p(3)
        y += p(10)
        for i in range(3):
            surf.blit(style.round_rect(cell.w, p(18), p(6), IOS_CELL), (x, y))
            y += p(22)
    return surf


# -- the window ------------------------------------------------------------------------------------
W, H, LEFT_W = 880, 560, 300


# "Before you start" (v0.6 R2): shown before the first setup's checks start
INTRO = ["You need the iPhone's USB cable, iOS 27 or later, and about five minutes.",
         "The iPhone restarts once, when you turn on Developer Mode. Nothing is installed on it.",
         "Each step ticks itself off as soon as PhonyScreen sees it done."]
INTRO_NOTE = ("Developer Mode has to stay on: turned off, PhonyScreen stops working until it's on again. "
              "The cable is only needed for setup: afterwards PhonyScreen connects over Wi-Fi too.")


class SetupWindow:
    def __init__(self, flow: SetupFlow, intro: bool = False) -> None:
        self.flow = flow
        self.intro = intro  # "Before you start" first; the checks wait for "Start setup"
        self.hover: Optional[str] = None
        self.held: Optional[str] = None  # the button pressed: it acts when let go over it
        self.focus: Optional[str] = None  # the button Tab is on (its ring); None until Tab is used
        self.primary: Optional[str] = None  # the blue button, as drawn: Enter presses it
        self.order: list[str] = []  # Tab's order, as drawn
        self._page: Optional[str] = None  # the step drawn last
        self.hits: dict[str, pygame.Rect] = {}
        self.ui = 1.0
        self.hwnd: Optional[int] = None
        self._art: dict[tuple[str, float], pygame.Surface] = {}
        self._hello_busy = False  # Windows Hello's dialog is up (the Windows Hello step)
        self.closed_by_x = False  # the window's own x, not Alt+F4, the installer or Windows shutting down (all of them: QUIT)

    def p(self, v: float) -> int:
        return max(1, round(v * self.ui))

    def run(self) -> bool:
        """Show the window until setup is finished and the user starts PhonyScreen (True) or closes it (False)."""
        winwindow.make_dpi_aware()  # sharp at 125 / 150 % (the launcher does it first; this is for direct use)
        winwindow.sdl_click_through()  # "Check again" works on the first click after another window
        style.init_pygame()  # (not pygame.init: no sound device for pygame's mixer)
        style.set_theme(style.resolve(self._theme_setting()))
        screen = pygame.display.set_mode((W, H), pygame.NOFRAME)
        pygame.display.set_caption("PhonyScreen setup")
        with contextlib.suppress(Exception):
            self.hwnd = pygame.display.get_wm_info()["window"]
        self.ui = 1.0
        screen = self._fit_dpi(screen)
        if not self.intro:
            self.flow.start()
        step = 0
        dpi_checked = time.perf_counter()
        theme_fade = uianim.CacheFade(minimize.animations_enabled)  # a theme change cross-fades (roadmap 10b)
        try:
            while True:
                if time.perf_counter() - dpi_checked >= 0.5:  # moved to a monitor with other scaling
                    dpi_checked = time.perf_counter()
                    screen = self._fit_dpi(screen)
                    shown = screen.copy()  # (the last frame, in the old theme)
                    if style.set_theme(style.resolve(self._theme_setting())):  # Windows switched light / dark
                        theme_fade.start(shown, shown, [shown.get_rect()], time.perf_counter(), uianim.THEME_FADE,
                                         under=(0, 0, 0))  # (the window's own picture: already opaque)
                for ev in pygame.event.get():
                    if ev.type == pygame.QUIT:
                        return False
                    if ev.type in (getattr(pygame, "WINDOWDISPLAYCHANGED", -1), getattr(pygame, "WINDOWSIZECHANGED", -1)):
                        screen = self._fit_dpi(screen)  # another monitor: its scaling, our size
                    if ev.type == pygame.MOUSEMOTION:
                        self.hover = self._hit(ev.pos)
                    ended = self._act(self._event(ev))
                    if ended is not None:
                        return ended
                self.draw(screen, step)
                if theme_fade.old is not None and theme_fade.old.get_size() == screen.get_size():
                    theme_fade.compose(screen, time.perf_counter())  # the old theme's picture fading out
                pygame.display.flip()
                if step == 0:
                    from phonyscreen import updater

                    updater.mark_started()
                step += 1
                time.sleep(1 / 30)
        finally:
            self.flow.stop()
            pygame.quit()

    def _event(self, ev: "pygame.event.Event") -> Optional[str]:
        """The button this event presses, if any: with the mouse when it's let go over the button it was pressed on, with
        Enter or Space the one Tab is on, with Enter alone the blue one."""
        if winwindow.HELD.is_set():  # Windows Hello's dialog is in front of this window
            return None
        if ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            self.held, self.focus = self._hit(ev.pos), None
            if self.held is None and ev.pos[1] < self.p(60):
                winwindow.start_drag(self.hwnd)
        elif ev.type == pygame.MOUSEBUTTONUP and ev.button == 1:
            held, self.held = self.held, None
            return held if held is not None and self._hit(ev.pos) == held else None
        elif ev.type == pygame.KEYDOWN and ev.key == pygame.K_TAB and self.order:
            back = bool(ev.mod & pygame.KMOD_SHIFT)
            at = self.order.index(self.focus) if self.focus in self.order else (0 if back else -1)
            self.focus = self.order[(at + (-1 if back else 1)) % len(self.order)]
        elif ev.type == pygame.KEYDOWN and ev.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
            if self.focus in self.order:
                return self.focus
            return self.primary if ev.key != pygame.K_SPACE else None
        return None

    def _act(self, hit: Optional[str]) -> Optional[bool]:
        """Does what button ``hit`` does; not None: the window is done (``run``'s answer)."""
        if hit == "close":
            self.closed_by_x = True
            return False
        if hit == "start":
            return True
        if hit == "minimize":
            pygame.display.iconify()
        elif hit == "again":
            self.flow.check_again()
        elif hit == "begin":
            self.intro = False
            self.flow.start()
        elif hit == "guide":
            _open(guide_url(self.flow.current))
        elif hit == "store":
            _open(STORE_URL)
        elif hit == "bluetooth":
            _open(BLUETOOTH_URL)
        elif hit == "hello":
            self._hello()
        elif hit == "skip":
            self.flow.skip()
        return None

    def _hello(self) -> None:
        """The Windows Hello step's button: Windows asks once (on a thread); a yes turns the setting on."""
        if self._hello_busy:
            return
        self._hello_busy = True
        winwindow.hold_ready(self.hwnd)
        self.flow.set_status("Confirm it's you in Windows Hello…")

        def save() -> None:
            from phonyscreen.config import load_config, update_config

            update_config(settings={**(load_config().get("settings") or {}), "hello": True})

        def work() -> None:
            from phonyscreen import hello

            try:
                hello.setup_turn_on(self.hwnd, save)
            finally:
                self._hello_busy = False
                self.flow.check_again()

        threading.Thread(target=work, daemon=True, name="setup-hello").start()

    @staticmethod
    def _theme_setting() -> object:
        """Settings > General > Theme, as saved by the main window ("system" on a first run)."""
        with contextlib.suppress(Exception):
            from phonyscreen.config import load_config

            return (load_config().get("settings") or {}).get("theme", "system")
        return "system"

    def _fit_dpi(self, screen: pygame.Surface) -> pygame.Surface:
        """Size the window for its monitor's scaling (physical pixels); again when that changes."""
        ui = winwindow.ui_scale(self.hwnd)
        current = pygame.display.get_surface()
        if current is not None:
            screen = current
        if abs(ui - self.ui) < 0.01 and screen.get_size() == (self.p(W), self.p(H)):
            return screen
        if abs(ui - self.ui) >= 0.01:
            logger.info("setup window: Windows scaling %d %%", round(ui * 100))
        self.ui = ui
        size = (self.p(W), self.p(H))
        if screen.get_size() != size:
            screen = pygame.display.set_mode(size, pygame.NOFRAME)
        winwindow.set_shape(self.hwnd, [(0, 0, size[0], size[1], self.p(36))])
        return screen

    def _hit(self, pos: tuple[int, int]) -> Optional[str]:
        for key, r in self.hits.items():
            if r.collidepoint(pos):
                return key
        return None

    def draw(self, s: pygame.Surface, frame: int) -> None:
        p, ui = self.p, self.ui
        w, h = s.get_size()
        self.hits, self.order, self.primary = {}, [], None
        cur = self.flow.current
        problem = cur.problem if cur is not None else None  # (once: the flow's thread may change it while this draws)
        page = "intro" if self.intro else f"{cur.key} {problem.title if problem else ''}" if cur else ""
        if page != self._page:  # another step: no ring and nothing held, or a second Enter on Skip skipped this one too
            self._page, self.focus, self.held = page, None, None
        s.fill(style.PANEL)
        left = pygame.Rect(0, 0, p(LEFT_W), h)
        s.fill(style.NAV_BG, left)
        pygame.draw.line(s, style.NAV_LINE, (left.right, 0), (left.right, h))
        # title with the app icon
        with contextlib.suppress(Exception):
            from phonyscreen import appicon

            img = appicon.render(p(30))
            s.blit(pygame.image.frombytes(img.tobytes(), img.size, "RGBA"), (p(22), p(22)))
        s.blit(style.text("Set up PhonyScreen", max(14, round(16 * ui)), style.TEXT, "semibold"), (p(62), p(26)))
        y = p(76)
        fs, small = max(12, round(13 * ui)), max(10, round(11 * ui))
        for st in self.flow.steps:
            row = pygame.Rect(p(12), y, left.w - p(24), p(48))
            if st.state in ("now", "fail"):
                s.blit(style.round_rect(row.w, row.h, p(10), style.NOW_ROW if st.state == "now" else style.FAIL_ROW), row.topleft)
            c = (row.x + p(20), row.y + p(18))
            d = p(20)
            if st.state == "done":
                style.blit_center(s, style.circle(d, style.GREEN), c)
                style.blit_center(s, style.icon("check", p(14), style.ON_ACCENT), c)
            elif st is cur and problem is not None:
                style.blit_center(s, style.icon("warning", d, style.WARN), c)
            elif st.state == "now":
                style.blit_center(s, style.spinner(d, frame // 2 % 12, style.ACCENT), c)
            elif st.state == "fail":
                style.blit_center(s, style.icon("warning", d, style.RED), c)
            elif st.state == "skipped":
                style.blit_center(s, style.round_rect(d, d, d / 2, style.RING, 1.5), c)
                style.blit_center(s, style.round_rect(p(8), max(2, p(2)), 1, style.MUTED), c)
            else:
                style.blit_center(s, style.round_rect(d, d, d / 2, style.RING, 1.5), c)
            title_color = style.TEXT if st.state in ("now", "fail") else (style.DONE_TEXT if st.state == "done" else style.MUTED)
            room = row.w - p(48)  # never past the column (owner 2026-12-12: a detail ran into the page)
            s.blit(style.text(style.ellipsize(st.title, fs, room), fs, title_color), (row.x + p(40), row.y + p(7)))
            if st.detail:
                s.blit(style.text(style.ellipsize(st.detail, small, room), small, style.MUTED), (row.x + p(40), row.y + p(26)))
            y += p(52)
        # window buttons
        for i, name in enumerate(("close", "minimize")):
            r = pygame.Rect(w - p(14) - (i + 1) * p(34), p(14), p(32), p(32))
            if self.hover == name:
                s.blit(style.round_rect(r.w, r.h, p(9), style.CLOSE_HOVER if name == "close" else style.PILL_HOVER), r.topleft)
            on = style.ON_ACCENT if self.hover == name == "close" else style.TEXT
            style.blit_center(s, style.icon(name, p(16), on), r.center)
            self.hits[name] = r
        # the current step
        x0, cw = left.right + p(32), w - left.right - p(64)
        ty = p(70)
        if self.intro:
            self._text_block(s, "Before you start", INTRO, INTRO_NOTE, x0, ty, cw)
            self._footer(s, x0, [("begin", "Start setup")], frame)
            return
        if self.flow.finished:
            no_wifi = any(st.key == "wifi" and st.state == "skipped" for st in self.flow.steps)
            body = [CABLE_READY if self.flow.cable_only else CABLE_READY_FOR_NOW if no_wifi else
                    "PhonyScreen is ready. From now on, just start it: it finds your iPhone over USB or Wi-Fi by itself.",
                    "Keep the iPhone unlocked the first time so the picture can start."]
            if any(st.state == "skipped" and st.key == "notify" for st in self.flow.steps):
                body.append("Notifications and calls: Settings › Notifications whenever you want them.")
            if any(st.state == "skipped" and st.key == "hello" for st in self.flow.steps):
                body.append("Windows Hello: Settings › Privacy whenever you want it.")
            body += self.flow.notes
            warnings = [st.warning for st in self.flow.steps if st.warning and st.state == "done"]
            self._text_block(s, "All set", body, "", x0, ty, cw, warnings)
            self._footer(s, x0, [("start", "Start PhonyScreen")], frame, guide=False)
            return
        if cur is None:
            return
        n = self.flow.steps.index(cur) + 1
        where = f"Step {n} of {len(self.flow.steps)}" + (" · optional" if cur.optional else "")
        s.blit(style.text(where, small + 1, style.MUTED), (x0, ty - p(26)))
        if problem is not None and not self.flow.error:
            self._problem(s, problem, x0, ty, cw)
            self._footer(s, x0, list(problem.buttons), frame, True, problem.status, problem.buttons[-1][0] != "guide", busy=False)
            return
        if self.flow.error:
            self._text_block(s, cur.heading, [self.flow.error], "", x0, ty, cw)
        elif cur.art:  # pictures of what to tap at the right, the text beside them
            art_w = len(cur.art) * p(ART_W) + (len(cur.art) - 1) * p(12)
            ax = x0 + cw - art_w
            for i, kind in enumerate(cur.art):
                key = (kind, ui)
                if key not in self._art:
                    self._art[key] = phone_art(kind, ui)
                s.blit(self._art[key], (ax + i * (p(ART_W) + p(12)), ty + p(52)))
            self._text_block(s, cur.heading, cur.body, cur.note, x0, ty, cw - art_w - p(24), [cur.warning])
        else:
            self._text_block(s, cur.heading, cur.body, cur.note, x0, ty, cw, [cur.warning])
        if self.flow.error:  # only checking again helps: that's the button to press
            self._footer(s, x0, [("again", "Check again")], frame)
            return
        buttons = [("skip", "Skip")] if cur.optional else []
        buttons.append(("again", "Check again"))
        self._footer(s, x0, buttons + ([cur.action] if cur.action else []), frame, bool(cur.action), self.flow.status)

    def _footer(self, s: pygame.Surface, x0: int, buttons: list[tuple[str, str]], frame: int, primary: bool = True,
                status: str = "", guide: bool = True, busy: bool = True) -> None:
        """The line under the page: what setup is doing, across the whole width; the guide at the left; the buttons at the
        right, the step's own one last and blue (``primary``; owner 2026-12-22: "Check again" was, although setup checks
        by itself every ``POLL`` s)."""
        p = self.p
        w, h = s.get_size()
        right, y = w - p(32), h - p(50)
        fs = max(12, round(13 * self.ui))
        pygame.draw.line(s, style.NAV_LINE, (x0, h - p(FOOTER_H)), (right, h - p(FOOTER_H)))
        if status:
            d = p(14)
            left = d + p(8) if busy else 0  # (no spinner while it waits for the user to do something)
            line = style.text(style.ellipsize(status, fs, right - x0 - left), fs, style.DONE_TEXT)
            sy = h - p(FOOTER_H) + p(19)
            if busy:
                style.blit_center(s, style.spinner(d, frame // 2 % 12, style.ACCENT), (x0 + d // 2, sy))
            s.blit(line, (x0 + left, sy - line.get_height() // 2))
        if guide:
            img = style.text("Open the guide", fs, style.LINK)
            r = pygame.Rect(x0 - p(10), y, img.get_width() + p(20), p(36))
            self._plate(s, "guide", r, None)
            style.blit_center(s, img, r.center)
        places, x = [], right
        for key, label in reversed(buttons):
            blue = primary and key == buttons[-1][0]
            img = style.text(label, fs, style.ON_ACCENT if blue else style.TEXT, "semibold" if blue else "regular")
            r = pygame.Rect(x - img.get_width() - p(32), y, img.get_width() + p(32), p(36))
            places.append((key, r, img, blue))
            x = r.left - p(10)
        for key, r, img, blue in reversed(places):  # (Tab goes from left to right)
            self._plate(s, key, r, "blue" if blue else "grey")
            style.blit_center(s, img, r.center)
        self.primary = buttons[-1][0] if primary else None

    def _plate(self, s: pygame.Surface, key: str, r: pygame.Rect, kind: Optional[str]) -> None:
        """A button's shape: quiet, under the pointer, or held down; and the ring where Tab is."""
        p = self.p
        over = self.hover == key
        held = self.held == key and over
        if kind == "blue":
            color = style.BLUE_PRESSED if held else style.BLUE_HOVER if over and self.held is None else style.BLUE
        else:
            color = style.PILL_HOVER if over and (held or self.held is None) else style.BUTTON if kind else None
            if held:
                color = tuple(round(c * PRESSED) for c in style.PILL_HOVER[:3])
        if color is not None:
            s.blit(style.round_rect(r.w, r.h, p(10), color), r.topleft)
        if self.focus == key:
            ring = r.inflate(2 * p(4), 2 * p(4))
            s.blit(style.round_rect(ring.w, ring.h, p(14), FOCUS, p(2)), ring.topleft)
        self.hits[key] = r
        self.order.append(key)

    def _problem(self, s: pygame.Surface, problem: Problem, x: int, y: int, w: int) -> int:
        """What's wrong with the step: what happened, what to do, the code small. Returns where it ends."""
        p, ui = self.p, self.ui
        big, fs, small = max(18, round(24 * ui)), max(12, round(14 * ui)), max(11, round(12 * ui))
        style.blit_center(s, style.icon("warning", p(24), style.WARN), (x + p(12), y + p(17)))
        for line in style.wrap(problem.title, big, w - p(36), "semibold"):
            s.blit(style.text(line, big, style.TEXT, "semibold"), (x + p(36), y))
            y += big + p(8)
        y += p(16)
        for line in style.wrap(problem.what, fs, w):
            s.blit(style.text(line, fs, style.BODY), (x, y))
            y += fs + p(8)
        y += p(14)
        s.blit(style.text("What to do", fs, style.TEXT, "semibold"), (x, y))
        y += fs + p(12)
        for n, todo in enumerate(problem.todo, 1):
            s.blit(style.text(f"{n}.", fs, style.BODY), (x, y))
            for line in style.wrap(todo, fs, w - p(22)):
                s.blit(style.text(line, fs, style.BODY), (x + p(22), y))
                y += fs + p(8)
            y += p(6)
        for line in style.wrap(problem.code, small, w):
            s.blit(style.text(line, small, style.MUTED), (x, y + p(8)))
            y += small + p(6)
        return y + p(2)

    def _text_block(self, s: pygame.Surface, heading: str, body: list[str], note: str, x: int, y: int, w: int,
                    warnings: Optional[list[str]] = None) -> None:
        p, ui = self.p, self.ui
        s.blit(style.text(heading, max(18, round(24 * ui)), style.TEXT, "semibold"), (x, y))
        y += p(48)
        fs = max(12, round(14 * ui))
        for para in body:
            for line in style.wrap(para, fs, w):
                s.blit(style.text(line, fs, style.BODY), (x, y))
                y += fs + p(8)
            y += p(8)
        if note:
            small = max(11, round(12.5 * ui))
            y += p(4)
            for line in style.wrap(note, small, w):
                s.blit(style.text(line, small, style.MUTED), (x, y))
                y += small + p(6)
        for warning in warnings or ():
            if not warning:
                continue
            small = max(11, round(12.5 * ui))
            y += p(10)
            style.blit_center(s, style.icon("warning", p(16), style.WARN), (x + p(8), y + small // 2 + p(1)))
            for line in style.wrap(warning, small, w - p(26)):
                s.blit(style.text(line, small, style.BODY), (x + p(26), y))
                y += small + p(6)


def _open(url: str) -> None:
    import webbrowser

    with contextlib.suppress(Exception):
        webbrowser.open(url)
