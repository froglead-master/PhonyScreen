"""The tray icon (next to the clock) and the global show / hide hotkey (Win + Shift + I).

v0.2, owner's choices (2026-12-09): a tray icon with Show / Hide, Mini mode and Quit; the window's
close button hides PhonyScreen in the tray when Settings > Tray and mini mode says so (the default); Win + Shift + I
shows or hides it from anywhere (Ctrl + Alt combinations are out: on a Turkish keyboard they are AltGr).

Runs on its own thread with a hidden window of its own (Shell_NotifyIcon and RegisterHotKey send their
messages to a window; the popup menu needs a real, if invisible, top-level window to close properly).
Clicks and the hotkey reach the viewer through ``on_event(name)``: "toggle", "show", "mini", "settings", "quit"
(Settings in the menu since v0.7: the pill bar may have faded away).
Every Win32 call has a full prototype on private DLL handles (the 64-bit truncation trap: CLAUDE.md).
"""

from __future__ import annotations

import ctypes
import io
import logging
import threading
import time
from ctypes import wintypes as wt
from typing import Any, Callable, Optional

from phonyscreen import secondstart

logger = logging.getLogger("phonyscreen.tray")

WM_CLOSE = 0x0010
WM_NULL = 0x0000
WM_HOTKEY = 0x0312
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
WM_APP_TRAY = 0x8000 + 1
WM_TIMER = 0x0113
PULSE_TIMER = 7
PULSE_STEP = 0.02  # seconds per frame of the icon's pulse
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO, NIF_SHOWTIP = 0x1, 0x2, 0x4, 0x10, 0x80
NIIF_USER, NIIF_NOSOUND = 0x4, 0x10
MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x4, 0x8, 0x4000
HOTKEY_ID = 1
HOTKEY_TEXT = "Win + Shift + I"
CARDS_KEY_ID, CARDS_KEY_TEXT = 2, "Win + Shift + K"  # the keyboard goes to the notification cards (0.9.0)
KEYS_TIMER = 8
KEYS_AGAIN = 0.5  # s between tries for a shortcut that's taken: mostly by an earlier PhonyScreen that is just closing (#381)
KEYS_CLOSING = 45.0  # s: it's gone by then (launcher._take_over gives it two tries), so another program has the shortcut
KEYS_LATER = 30.0  # s between tries after that: that program may be closed too
MF_STRING, MF_SEPARATOR, MF_CHECKED, MF_DEFAULT = 0x0, 0x800, 0x8, 0x1000
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x2, 0x100, 0x80
CMD_SHOW, CMD_MINI, CMD_QUIT, CMD_SETTINGS, CMD_UPDATE = 1, 2, 3, 4, 5

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
                ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
                ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
                ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wt.HICON)]


class NOTIFYICONIDENTIFIER(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("guidItem", ctypes.c_byte * 16)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR)]


def _dlls() -> tuple[ctypes.WinDLL, ctypes.WinDLL, ctypes.WinDLL]:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32.GetModuleHandleW.restype, kernel32.GetModuleHandleW.argtypes = wt.HMODULE, [wt.LPCWSTR]
    user32.DefWindowProcW.restype = LRESULT
    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.RegisterClassW.restype, user32.RegisterClassW.argtypes = wt.ATOM, [ctypes.POINTER(WNDCLASSW)]
    user32.CreateWindowExW.restype = wt.HWND
    user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.RegisterWindowMessageW.restype, user32.RegisterWindowMessageW.argtypes = wt.UINT, [wt.LPCWSTR]
    user32.RegisterHotKey.restype = wt.BOOL
    user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
    user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
    user32.CreatePopupMenu.restype = wt.HMENU
    user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
    user32.TrackPopupMenu.restype = wt.BOOL  # with TPM_RETURNCMD: the command id
    user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
    user32.DestroyMenu.argtypes = [wt.HMENU]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
    user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
    user32.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
    user32.CreateIconFromResourceEx.restype = wt.HICON
    user32.CreateIconFromResourceEx.argtypes = [ctypes.c_void_p, wt.DWORD, wt.BOOL, wt.DWORD, ctypes.c_int,
                                               ctypes.c_int, wt.UINT]
    user32.DestroyIcon.argtypes = [wt.HICON]
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    shell32.Shell_NotifyIconW.restype = wt.BOOL
    shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    return user32, kernel32, shell32


def icon_png(size: int) -> bytes:
    """The app icon (appicon.py's drawing) as PNG bytes; Windows makes an icon from them in memory."""
    from phonyscreen import appicon

    buf = io.BytesIO()
    appicon.render(size).save(buf, "PNG")
    return buf.getvalue()


# The icon shows the connection (v0.6 R5): as it is while connected, faded while the iPhone sleeps or the
# picture is paused, grey and faded while not connected. The tooltip says the rest.
STATES = ("connected", "asleep", "off")


# An update is available (v0.7.3, review 2 N5: a faded bar hides the settings button's dot): a blue dot in the
# icon's top-right corner, like the settings button's, over whichever state it shows (never a colour of its own)
UPDATE_DOT = (10, 132, 255)  # style.ACCENT
DOT_SHARE, DOT_GAP = 0.42, 0.08  # the dot's size and the clear ring around it, as shares of the icon


def state_icon(img: Any, state: str, dot: bool = False) -> Any:
    """The app icon (a PIL RGBA image) for a state, with the update dot if ``dot``."""
    from PIL import Image

    if state != "connected":
        r, g, b, a = img.split()
        if state == "off":  # grey
            r = g = b = img.convert("L")
        img = Image.merge("RGBA", (r, g, b, a.point(lambda v: v * (0.55 if state == "asleep" else 0.45))))
    return with_dot(img) if dot else img


def with_dot(img: Any) -> Any:
    """The icon with the update dot, a clear ring around it so it reads on any taskbar. Drawn 4x, then smoothed."""
    from PIL import Image, ImageChops, ImageDraw

    s = img.size[0]
    big = s * 4
    d, gap = DOT_SHARE * big, max(4.0, DOT_GAP * big)
    cut, dot = Image.new("L", (big, big), 0), Image.new("L", (big, big), 0)
    ImageDraw.Draw(cut).ellipse((big - d - gap, -gap, big + gap, d + gap), fill=255)
    ImageDraw.Draw(dot).ellipse((big - d, 0, big, d), fill=255)
    cut, dot = cut.resize((s, s), Image.LANCZOS), dot.resize((s, s), Image.LANCZOS)
    r, g, b, a = img.convert("RGBA").split()
    out = Image.merge("RGBA", (r, g, b, ImageChops.multiply(a, ImageChops.invert(cut))))
    color = Image.new("RGBA", (s, s), UPDATE_DOT + (255,))
    color.putalpha(dot)
    out.alpha_composite(color)
    return out


def state_icon_png(size: int, state: str, dot: bool = False) -> bytes:
    from phonyscreen import appicon

    buf = io.BytesIO()
    state_icon(appicon.render(size), state, dot).save(buf, "PNG")
    return buf.getvalue()


def icon_key(state: str, update: bool) -> str:
    """The key of an icon made for a state, with the update dot or not."""
    return state + ("+update" if update else "")


def tip_with_update(tip: str, update: bool) -> str:
    """The tooltip, with "Update available" on a line of its own (Windows cuts tips at 127 characters)."""
    return (tip[:110] + "\nUpdate available") if update else tip[:127]


def state_and_tip(connected: bool, asleep: bool = False, paused: str = "", failed: bool = False,
                  reconnecting: bool = False, model: str = "", mode: str = "",
                  battery: Optional[tuple[int, bool]] = None, cable: bool = False) -> tuple[str, str]:
    """(icon state, tooltip) from what the window knows, e.g. ("connected", "PhonyScreen · iPhone 17 ·
    Wi-Fi · 80%"). ``paused`` = why the picture is paused ("" = it isn't)."""
    if not connected:
        why = "Plug in your iPhone" if cable else "Reconnecting…" if reconnecting else "Couldn't connect" if failed else "Connecting…"
        return "off", f"PhonyScreen · {why}"
    parts = [model or "iPhone"]
    if paused:
        parts[0] = f"{parts[0]} · {paused}"
    elif asleep:
        parts[0] = f"{parts[0]} asleep"
    if mode:
        parts.append(mode)
    if battery:
        parts.append(f"{battery[0]}%" + (" charging" if battery[1] else ""))
    tip = "PhonyScreen · " + " · ".join(parts)
    return ("asleep" if asleep or paused else "connected"), tip[:127]


def pulse_scales(step: float = PULSE_STEP) -> list[float]:
    """The icon's size per frame as the window arrives in it (polish pass, 2026-12-11): it gulps
    (down to 80 % in 90 ms) and springs back (240 ms). It can't grow: the tray gives it a fixed square."""
    out, t = [], step
    while t < 0.33:
        if t < 0.09:
            u = t / 0.09
            out.append(1 - 0.2 * (1 - (1 - u) ** 2))
        else:
            u = (t - 0.09) / 0.24
            out.append(0.8 + 0.2 * (1 - (1 - u) ** 3))
        t += step
    return out + [1.0]


def icon_frame_png(size: int, k: float) -> bytes:
    """The app icon drawn at ``k`` of its size in the middle of its square."""
    from PIL import Image

    from phonyscreen import appicon

    inner = max(4, round(size * k))
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    img = appicon.render(size).resize((inner, inner), Image.LANCZOS) if inner != size else appicon.render(size)
    canvas.alpha_composite(img, ((size - inner) // 2, (size - inner) // 2))
    buf = io.BytesIO()
    canvas.save(buf, "PNG")
    return buf.getvalue()


class Tray:
    """Tray icon + global hotkey on a thread of their own. ``on_event(name)`` runs on that thread.
    ``state()`` gives (window shown, mini mode) for the menu's labels."""

    def __init__(self, on_event: Callable[[str], None], state: Callable[[], tuple[bool, bool]]) -> None:
        self.on_event = on_event
        self.state = state
        self.ok = False  # the icon is there
        self.hotkey_ok: Optional[bool] = None  # None: not known yet, False: another program has it
        self.cards_key_ok: Optional[bool] = None
        self.door: Any = None  # secondstart.Door: a new start asks this copy through our window
        self._keys_t0: Optional[float] = None  # when a shortcut was first found taken
        self.hwnd: Optional[int] = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True, name="tray")
        self._icon: Optional[int] = None
        self._balloon: Optional[tuple[str, str]] = None
        self._frames: list[int] = []  # the pulse's icons (made at the first pulse)
        self._pulse_t: Optional[float] = None
        self._size = 16
        self._state, self._tip = "connected", "PhonyScreen"  # what the window last asked for
        self._update = False  # an update is available: the dot, a tooltip line, a menu item (v0.7.3)
        self._shown_state = "connected"  # what the icon shows (the tray thread's)
        self._icons: dict[str, int] = {}  # per state, made when first needed

    def start(self, timeout: float = 3.0) -> bool:
        self._thread.start()
        self._ready.wait(timeout)
        return self.ok

    def stop(self) -> None:
        if self.hwnd:
            u = ctypes.WinDLL("user32")
            u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            u.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
        self._thread.join(timeout=2.0)

    def notify(self, title: str, text: str) -> None:
        """A Windows notification from the tray icon (e.g. "still running here")."""
        self._balloon = (title, text)
        if self.hwnd:
            u = ctypes.WinDLL("user32")
            u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            u.PostMessageW(self.hwnd, WM_APP_TRAY + 1, 0, 0)

    def set_state(self, state: str, tip: str, update: bool = False) -> None:
        """The connection's state on the icon and in its tooltip, and whether an update is available (any thread;
        only changes cost anything)."""
        tip = tip_with_update(tip, update)
        if (state, tip, update) == (self._state, self._tip, self._update):
            return
        self._state, self._tip, self._update = state, tip, update
        if self.hwnd and self.ok:
            u = ctypes.WinDLL("user32")
            u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            u.PostMessageW(self.hwnd, WM_APP_TRAY + 3, 0, 0)

    def pulse(self) -> None:
        """The icon gulps: the window has just arrived in it (any thread)."""
        if self.hwnd and self.ok:
            u = ctypes.WinDLL("user32")
            u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
            u.PostMessageW(self.hwnd, WM_APP_TRAY + 2, 0, 0)

    def icon_rect(self) -> Optional[tuple[int, int, int, int]]:
        """Where our icon is on screen (physical px: the process is DPI aware), from Windows; None
        while it sits in the hidden icons behind the ^ arrow, or without an icon."""
        if not (self.ok and self.hwnd):
            return None
        try:
            shell32 = ctypes.WinDLL("shell32")
            shell32.Shell_NotifyIconGetRect.restype = ctypes.c_long  # HRESULT
            shell32.Shell_NotifyIconGetRect.argtypes = [ctypes.POINTER(NOTIFYICONIDENTIFIER), ctypes.POINTER(wt.RECT)]
            ident = NOTIFYICONIDENTIFIER()
            ident.cbSize = ctypes.sizeof(NOTIFYICONIDENTIFIER)
            ident.hWnd, ident.uID = self.hwnd, 1
            r = wt.RECT()
            if shell32.Shell_NotifyIconGetRect(ctypes.byref(ident), ctypes.byref(r)) != 0:
                return None
            return (r.left, r.top, r.right, r.bottom) if r.right > r.left and r.bottom > r.top else None
        except (OSError, AttributeError):
            return None

    # -- the thread ----------------------------------------------------------------------------------
    def _nid(self) -> NOTIFYICONDATAW:
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        return nid

    def _add_icon(self, user32: ctypes.WinDLL, shell32: ctypes.WinDLL) -> bool:
        nid = self._nid()
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
        nid.uCallbackMessage = WM_APP_TRAY
        nid.hIcon = self._icons.get(self._shown_state) or self._icon
        nid.szTip = self._tip
        return bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))

    def _apply_state(self, user32: ctypes.WinDLL, shell32: ctypes.WinDLL) -> None:
        state = self._state if self._state in STATES else "connected"
        key = icon_key(state, self._update)
        if key not in self._icons:
            if key == "connected":
                self._icons[key] = self._icon or 0
            else:
                png = state_icon_png(self._size, state, dot=self._update)
                buf = ctypes.create_string_buffer(png, len(png))
                self._icons[key] = user32.CreateIconFromResourceEx(buf, len(png), True, 0x00030000,
                                                                   self._size, self._size, 0) or 0
        self._shown_state = key
        nid = self._nid()
        nid.uFlags = NIF_TIP | NIF_SHOWTIP | (NIF_ICON if self._pulse_t is None else 0)  # a pulse ends on it
        nid.hIcon = self._icons[key] or self._icon
        nid.szTip = self._tip
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _take_keys(self, user32: ctypes.WinDLL) -> None:
        """Ask Windows for the shortcuts we don't have yet, and again by a timer while one is taken. An earlier PhonyScreen still
        has both when a new start's window opens, and closes ~2 s later: asked only once, they were lost for good (#381)."""
        now = time.monotonic()
        first = self._keys_t0 is None
        if first:
            self._keys_t0 = now
        late = now - self._keys_t0 >= KEYS_CLOSING
        for kid, letter, text, name in ((HOTKEY_ID, "I", HOTKEY_TEXT, "hotkey_ok"), (CARDS_KEY_ID, "K", CARDS_KEY_TEXT, "cards_key_ok")):
            was = getattr(self, name)
            if was:
                continue
            if user32.RegisterHotKey(self.hwnd, kid, MOD_WIN | MOD_SHIFT | MOD_NOREPEAT, ord(letter)):
                setattr(self, name, True)
                logger.info("shortcut %s: ours%s", text, "" if first else f" after {now - self._keys_t0:.1f} s")
                continue
            error = ctypes.get_last_error()
            if first:
                logger.info("shortcut %s: taken (%d), trying again: an earlier PhonyScreen may still be closing", text, error)
            if late and was is None:
                setattr(self, name, False)  # (Settings › Notifications says so for the cards' one)
                logger.warning("shortcut %s: another program has it (%d)", text, error)
        if self.hotkey_ok and self.cards_key_ok:
            user32.KillTimer(self.hwnd, KEYS_TIMER)
        else:
            user32.SetTimer(self.hwnd, KEYS_TIMER, int((KEYS_LATER if late else KEYS_AGAIN) * 1000), None)

    def _start_pulse(self, user32: ctypes.WinDLL) -> None:
        if not self._frames:
            for k in pulse_scales()[:-1]:
                png = icon_frame_png(self._size, k)
                buf = ctypes.create_string_buffer(png, len(png))
                self._frames.append(user32.CreateIconFromResourceEx(buf, len(png), True, 0x00030000,
                                                                    self._size, self._size, 0) or 0)
        self._pulse_t = time.perf_counter()
        user32.SetTimer(self.hwnd, PULSE_TIMER, int(PULSE_STEP * 1000), None)

    def _pulse_frame(self, user32: ctypes.WinDLL, shell32: ctypes.WinDLL) -> None:
        """The frame for the time since the pulse began (timers run late, frames are skipped then)."""
        i = int((time.perf_counter() - (self._pulse_t or 0.0)) / PULSE_STEP)
        done = self._pulse_t is None or i >= len(self._frames)
        nid = self._nid()
        nid.uFlags = NIF_ICON
        current = self._icons.get(self._shown_state) or self._icon
        nid.hIcon = current if done else (self._frames[i] or current)
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
        if done:
            user32.KillTimer(self.hwnd, PULSE_TIMER)
            self._pulse_t = None

    def _menu(self, user32: ctypes.WinDLL) -> None:
        shown, mini = self.state()
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, MF_STRING | MF_DEFAULT, CMD_SHOW,
                           ("Hide PhonyScreen" if shown else "Show PhonyScreen") + f"\t{HOTKEY_TEXT}")
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if mini else 0), CMD_MINI, "Mini mode")
        user32.AppendMenuW(menu, MF_STRING, CMD_SETTINGS, "Settings")  # (v0.7 R7: the pill may have faded away)
        if self._update:  # (v0.7.3) Settings › About, where it installs
            user32.AppendMenuW(menu, MF_STRING, CMD_UPDATE, "Update available")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, CMD_QUIT, "Quit PhonyScreen")
        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)  # or the menu doesn't close when clicking elsewhere
        cmd = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(menu)
        name = {CMD_SHOW: "hide" if shown else "show", CMD_MINI: "mini", CMD_SETTINGS: "settings",
                CMD_UPDATE: "update", CMD_QUIT: "quit"}.get(cmd)
        if name:
            self.on_event(name)

    def _run(self) -> None:
        try:
            user32, kernel32, shell32 = _dlls()
        except Exception as e:  # not Windows
            logger.info("tray off: %s", e)
            self._ready.set()
            return
        taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")  # Explorer restarted: add the icon again

        def proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            try:
                if self.door is not None and self.door.message and msg == self.door.message:
                    return self.door.answer(wparam)
                if msg == WM_APP_TRAY:
                    if lparam == WM_LBUTTONUP:  # the taskbar has the foreground now: the viewer decides
                        self.on_event("click")
                    elif lparam in (WM_RBUTTONUP, WM_CONTEXTMENU):
                        self._menu(user32)
                    return 0
                if msg == WM_APP_TRAY + 1 and self._balloon:
                    nid = self._nid()
                    nid.uFlags = NIF_INFO
                    nid.szInfoTitle, nid.szInfo = self._balloon[0][:63], self._balloon[1][:255]
                    nid.dwInfoFlags = NIIF_USER | NIIF_NOSOUND
                    shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
                    return 0
                if msg == WM_APP_TRAY + 2:
                    self._start_pulse(user32)
                    return 0
                if msg == WM_APP_TRAY + 3:
                    self._apply_state(user32, shell32)
                    return 0
                if msg == WM_TIMER and wparam == PULSE_TIMER:
                    self._pulse_frame(user32, shell32)
                    return 0
                if msg == WM_TIMER and wparam == KEYS_TIMER:
                    self._take_keys(user32)
                    return 0
                if msg == WM_HOTKEY and wparam == HOTKEY_ID:
                    logger.info("shortcut %s pressed", HOTKEY_TEXT)
                    self.on_event("toggle")
                    return 0
                if msg == WM_HOTKEY and wparam == CARDS_KEY_ID:
                    logger.info("shortcut %s pressed", CARDS_KEY_TEXT)
                    self.on_event("cards")
                    return 0
                if msg == taskbar_created and taskbar_created:
                    self._add_icon(user32, shell32)
                    return 0
                if msg == WM_CLOSE:
                    nid = self._nid()
                    shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
                    if self.hotkey_ok:
                        user32.UnregisterHotKey(hwnd, HOTKEY_ID)
                    if self.cards_key_ok:
                        user32.UnregisterHotKey(hwnd, CARDS_KEY_ID)
                    user32.KillTimer(hwnd, PULSE_TIMER)
                    user32.KillTimer(hwnd, KEYS_TIMER)
                    for h in {self._icon, *self._frames, *self._icons.values()}:
                        if h:
                            user32.DestroyIcon(h)
                    user32.DestroyWindow(hwnd)
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:
                logger.exception("tray message %#x", msg)
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._proc = WNDPROC(proc)  # keep a reference: Windows calls it
        try:
            hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSW(lpfnWndProc=self._proc, hInstance=hinst, lpszClassName=secondstart.TRAY_CLASS)
            user32.RegisterClassW(ctypes.byref(wc))
            # a hidden top-level window (not message-only): the popup menu needs one to close properly
            self.hwnd = user32.CreateWindowExW(0, secondstart.TRAY_CLASS, "PhonyScreen tray", 0, 0, 0, 0, 0,
                                               None, None, hinst, None)
            if not self.hwnd:
                raise OSError(f"CreateWindowEx failed ({ctypes.get_last_error()})")
            if self.door is not None:
                self.door.open(self.hwnd)
            size = self._size = max(16, user32.GetSystemMetrics(49))  # SM_CXSMICON at the system's scaling
            png = icon_png(size)
            buf = ctypes.create_string_buffer(png, len(png))
            self._icon = user32.CreateIconFromResourceEx(buf, len(png), True, 0x00030000, size, size, 0)
            self.ok = self._add_icon(user32, shell32)
            if not self.ok:
                logger.info("tray icon couldn't be added (%d)", ctypes.get_last_error())
            self._take_keys(user32)
        except Exception as e:
            logger.info("tray off: %s", e)
            self._ready.set()
            return
        self._ready.set()
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnregisterClassW(secondstart.TRAY_CLASS, hinst)  # it calls this tray's procedure: another one in this process needs its own
