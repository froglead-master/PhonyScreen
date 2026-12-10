"""Windows' own notifications for iPhone notifications and calls (v0.4, style "windows" / "mixed").

An unpackaged app shows toasts under an AppUserModelID registered in the user's registry
(HKCU\\Software\\Classes\\AppUserModelId\\<id>: name and icon), so they appear as "PhonyScreen" in the
notification list and follow Windows' Do Not Disturb. Checked 2026-12-10 from a normal process on the
owner's PC (the notifier's setting answered "enabled"); from Claude Code's shell the registry is
redirected into the desktop app's package and Windows doesn't know the id.

Buttons (Answer / Decline / Hang Up) and clicks come back through the toast's Activated event while
PhonyScreen runs: ``on_action(key, action)`` on a WinRT thread. Whether they also do from the window
running as admin is for the owner's try (About > Developer > Notifications look).
"""

from __future__ import annotations

import contextlib
import logging
import sys
from pathlib import Path
from typing import Any, Callable, Optional
from xml.sax.saxutils import escape, quoteattr

logger = logging.getLogger(__name__)

AUMID = "Froglead.PhonyScreen"  # the same id the dev runs give the window (viewer); the setup's shortcut later
GROUP = "iphone"
KEEP = 50  # toasts kept referenced (their Activated events need the object alive)


def _register(icon: Optional[Path]) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{AUMID}") as k:
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "PhonyScreen")
        if icon is not None:
            winreg.SetValueEx(k, "IconUri", 0, winreg.REG_SZ, str(icon))


def _icon_file() -> Optional[Path]:
    """The app icon as a PNG next to config.json (Windows reads it for the notification's header)."""
    try:
        from phonyscreen import appicon
        from phonyscreen.config import CONFIG_PATH

        path = CONFIG_PATH.parent / "notification-icon.png"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            appicon.render(64).save(path, "PNG")
        return path
    except Exception as e:  # noqa: BLE001 - the notifications work without an icon
        logger.info("toasts: no icon file: %s", e)
        return None


def note_xml(key: str, title: str, text: str, attribution: str, sound: bool) -> str:
    lines = "".join(f"<text>{escape(t)}</text>" for t in (title, text) if t)
    attr = f'<text placement="attribution">{escape(attribution)}</text>' if attribution else ""
    audio = "" if sound else '<audio silent="true"/>'
    return (f"<toast launch={quoteattr('open:' + key)}><visual><binding template=\"ToastGeneric\">{lines}{attr}"
            f"</binding></visual>{audio}</toast>")


def call_xml(key: str, caller: str, ringing: bool, sound: bool) -> str:
    """Ringing: Answer / Decline (Windows' incoming-call layout, stays until answered); on a call: Hang Up."""
    if ringing:
        actions = (f'<action content="Answer" arguments={quoteattr("answer:" + key)} activationType="foreground"/>'
                   f'<action content="Decline" arguments={quoteattr("decline:" + key)} activationType="foreground"/>')
        scenario, line = ' scenario="incomingCall"', "Incoming call on your iPhone"
    else:
        actions = f'<action content="Hang Up" arguments={quoteattr("hangup:" + key)} activationType="foreground"/>'
        scenario, line = "", "On a call on your iPhone"
    audio = "" if sound and ringing else '<audio silent="true"/>'
    return (f"<toast launch={quoteattr('open:' + key)}{scenario}><visual><binding template=\"ToastGeneric\">"
            f"<text>{escape(caller or 'Unknown caller')}</text><text>{escape(line)}</text></binding></visual>"
            f"<actions>{actions}</actions>{audio}</toast>")


class Toaster:
    """Shows and removes toasts; ``ok`` False if Windows refused (the caller falls back to cards)."""

    def __init__(self, on_action: Callable[[str, str], None]) -> None:
        self.on_action = on_action
        self.ok = False
        self._notifier: Any = None
        self._shown: dict[str, Any] = {}  # tag -> ToastNotification (kept: its events need it alive)
        if sys.platform != "win32":
            return
        try:
            from winrt.windows.ui.notifications import ToastNotificationManager

            _register(_icon_file())
            self._notifier = ToastNotificationManager.create_toast_notifier(AUMID)
            self.ok = True
        except Exception as e:  # noqa: BLE001
            logger.warning("toasts: Windows notifications unavailable: %s", e)

    def show(self, tag: str, xml: str) -> bool:
        if not self.ok:
            return False
        try:
            from winrt.windows.data.xml.dom import XmlDocument
            from winrt.windows.ui.notifications import ToastActivatedEventArgs, ToastNotification

            doc = XmlDocument()
            doc.load_xml(xml)
            toast = ToastNotification(doc)
            toast.tag, toast.group = tag, GROUP

            def activated(_s: Any, args: Any) -> None:
                try:
                    arg = ToastActivatedEventArgs._from(args).arguments or ""
                except Exception:  # noqa: BLE001
                    arg = ""
                action, _, key = arg.partition(":")
                self.on_action(key or tag, action or "open")

            toast.add_activated(activated)
            toast.add_failed(lambda _s, a: logger.warning("toasts: Windows didn't show one (%s)", a.error_code))
            self.remove(tag)
            self._notifier.show(toast)
            self._shown[tag] = toast
            while len(self._shown) > KEEP:  # the oldest stay in Windows' list; their buttons stop working
                self._shown.pop(next(iter(self._shown)))
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("toasts: couldn't show one: %s", e)
            return False

    def remove(self, tag: str) -> None:
        if self._shown.pop(tag, None) is None or not self.ok:
            return
        with contextlib.suppress(Exception):
            from winrt.windows.ui.notifications import ToastNotificationManager

            ToastNotificationManager.history.remove(tag, GROUP, AUMID)

    def clear(self) -> None:
        for tag in list(self._shown):
            self.remove(tag)
