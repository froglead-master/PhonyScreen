"""The iPhone's notifications in Windows' own: a silent copy of each in Windows' list (v0.4), or, since 0.9.0, the whole
notification with its banner (Settings › Notifications › Show messages and calls as: Windows' notifications, ``add(banner=True)``).

What pops up is PhonyScreen's own card (``notify.py``, owner 2026-12-10: "more unique"); a card goes away
after a few seconds, so each one also goes into Windows' list (Win+N) without a banner of its own
(``suppress_popup``) and without a sound, and stays there like Windows' own (owner 2026-12-10: "add the copy").
Calls don't: a ringing call in the list is of no use, and a missed one comes as its own notification. Shown as Windows'
notifications they have rules and a thread of their own (0.9.2: ``calltoasts.py``).

An unpackaged app shows toasts under an AppUserModelID registered in the user's registry
(HKCU\\Software\\Classes\\AppUserModelId\\<id>: name and icon), so they appear as "PhonyScreen" in the
notification list and follow Windows' Do Not Disturb. Checked 2026-12-10 from a normal process on the
owner's PC (the notifier's setting answered "enabled"); from Claude Code's shell the registry is
redirected into the desktop app's package and Windows doesn't know the id.

A click on one in the list comes back through the toast's Activated event while PhonyScreen runs:
``on_action(key, "open")`` on a WinRT thread. Whether it also does from the window running as admin is
for the owner's try (About > Developer > Test notification, then Win+N).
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
CALLS = "calls"  # the calls' own group (calltoasts.py): a new start clears what a crash left there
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


def note_xml(key: str, title: str, text: str, attribution: str, icon: Optional[Path] = None) -> str:
    """``icon``: the app's icon file (appicons.py), shown as the copy's logo (it has to be a file)."""
    lines = "".join(f"<text>{escape(t)}</text>" for t in (title, text) if t)
    attr = f'<text placement="attribution">{escape(attribution)}</text>' if attribution else ""
    logo = (f'<image placement="appLogoOverride" hint-crop="none" src={quoteattr(icon.resolve().as_uri())}/>'
            if icon is not None else "")
    return (f"<toast launch={quoteattr('open:' + key)}><visual><binding template=\"ToastGeneric\">{lines}{logo}{attr}"
            f"</binding></visual><audio silent=\"true\"/></toast>")


class Toaster:
    """Adds silent copies to Windows' list and removes them; ``ok`` False if Windows refused (cards only then)."""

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

    def turned_off(self) -> bool:
        """The user (or an administrator) turned PhonyScreen's notifications off in Windows: none would show."""
        if not self.ok:
            return False
        try:
            return int(self._notifier.setting) != 0  # NotificationSetting: 0 = enabled
        except Exception:  # noqa: BLE001 - not known: as if they're on
            return False

    def add(self, tag: str, xml: str, banner: bool = False, update: bool = False) -> bool:
        """Into Windows' list only, no banner (the card is the banner), no sound. ``banner``: a notification of its own
        (messages shown as Windows' notifications): Windows shows its banner, or not, as it does for any app (Do Not Disturb,
        a full-screen app), and putting it away by hand comes back as "dismissed". ``update``: a new text for one that is
        there already: no second banner."""
        if not self.ok:
            return False
        try:
            from winrt.windows.data.xml.dom import XmlDocument
            from winrt.windows.ui.notifications import ToastActivatedEventArgs, ToastNotification

            doc = XmlDocument()
            doc.load_xml(xml)
            toast = ToastNotification(doc)
            toast.tag, toast.group = tag, GROUP
            toast.suppress_popup = update or not banner

            def activated(_s: Any, args: Any) -> None:
                try:
                    arg = ToastActivatedEventArgs._from(args).arguments or ""
                except Exception:  # noqa: BLE001
                    arg = ""
                action, _, key = arg.partition(":")
                self.on_action(key or tag, action or "open")

            toast.add_activated(activated)
            if banner:
                def dismissed(_s: Any, args: Any) -> None:
                    with contextlib.suppress(Exception):  # 0 = by hand (1 = taken away by us, 2 = its time was over: it stays in the list)
                        self.on_action(tag, "dismissed" if int(args.reason) == 0 else "went")  # (went: a call above it moves down)

                toast.add_dismissed(dismissed)
            toast.add_failed(lambda _s, a: logger.warning("toasts: Windows didn't take one (%s)", a.error_code))
            self.remove(tag)
            self._notifier.show(toast)
            self._shown[tag] = toast
            while len(self._shown) > KEEP:  # the oldest stay in Windows' list; a click on them stops working
                self._shown.pop(next(iter(self._shown)))
            return True
        except Exception as e:  # noqa: BLE001
            logger.warning("toasts: couldn't add one: %s", e)
            return False

    def remove(self, tag: str) -> None:
        """Out of Windows' list (also one no longer kept referenced)."""
        self._shown.pop(tag, None)
        if not self.ok:
            return
        with contextlib.suppress(Exception):
            from winrt.windows.ui.notifications import ToastNotificationManager

            ToastNotificationManager.history.remove(tag, GROUP, AUMID)
