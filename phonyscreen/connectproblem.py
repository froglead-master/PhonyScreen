"""Why PhonyScreen couldn't connect, in one sentence with the next step (R4, v0.6).

The "Couldn't connect" screen shows ``explain(e).text`` and opens ``guide_url(problem)`` for Get help:
the section of docs/SETUP.md about that step. Never an exception's name or text: the log has those.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Optional

from phonyscreen import damaged

GUIDE_URL = "https://github.com/froglead-master/PhonyScreen/blob/main/docs/SETUP.md"


@dataclass(frozen=True)
class Problem:
    text: str  # one or two short sentences: what happened and what to do
    guide: str = "still-stuck"  # docs/SETUP.md section (GitHub's anchor of its heading)
    setup: bool = False  # the setup window is the way out (pairing, Developer Mode): "Open setup" comes first
    download: bool = False  # running the setup again is (our own files): "Open download page", and no more tries
    short: str = ""  # the same for a narrow phone (mini mode): what to do, in a few words (0.9.0)
    calm: bool = False  # nothing went wrong: a plug instead of the orange mark, no blue button, "It connects by itself."
    no_setup: bool = False  # setup can't help: no "Open setup" on "Couldn't connect" (0.9.2)
    hold: bool = False  # no tries by themselves: each one can make the iPhone ask again (0.9.1; Try again still tries)


NOT_ON_USB = Problem("Your iPhone isn't connected. Plug it in with the USB cable and unlock it.", "iphone-connected",
                     short="Plug the iPhone in with the USB cable and unlock it.")
# "Use only the USB cable" is on (Settings › General; #282) and no iPhone is on the cable
CABLE_TITLE = "Plug in your iPhone"
CABLE = Problem("PhonyScreen uses only the USB cable. Plug the iPhone in and unlock it.", "iphone-connected",
                short="Plug it in and unlock it.", calm=True)
NO_WIFI = Problem("Your iPhone didn't answer on Wi-Fi. Unlock it and check it's on the same Wi-Fi as this PC, "
                  "or plug it in with USB.", "wi-fi-access",
                  short="Unlock the iPhone and check its Wi-Fi, or plug it in.")
LOCKED = Problem("Your iPhone is locked. Unlock it to connect.", "iphone-is-locked",
                 short="Unlock the iPhone.")  # (its own section since v0.7.3)
TRUST_PENDING = Problem("Your iPhone asks whether to trust this PC. Tap Trust on it.", "trust-this-computer",
                        short="Tap Trust on the iPhone.")
NOT_TRUSTED = Problem("Your iPhone doesn't trust this PC any more. Open setup to pair them again.",
                      "trust-this-computer", setup=True,
                      short="The iPhone doesn't trust this PC any more.")
DEV_MODE = Problem("Developer Mode is off on your iPhone. Open setup to turn it on again.", "developer-mode",
                   setup=True,
                   short="Developer Mode is off on the iPhone.")
DISK_IMAGE = Problem("Your iPhone isn't ready for mirroring. Plug it in with USB and open setup.",
                     "developer-disk-image", setup=True,
                     short="Plug the iPhone in with USB, then open setup.")
IMAGE_DOWNLOAD = Problem("A file from Apple that the picture needs couldn't be downloaded. Check this PC's internet connection.",
                         "developer-disk-image", no_setup=True,
                         short="Apple's file couldn't be downloaded. Check the internet.")  # (0.9.2: and no copy is on this PC)
APPLE_SIGNS = Problem("Apple couldn't be reached to get your iPhone ready. Check this PC's internet connection.",
                      "developer-disk-image", no_setup=True,
                      short="Apple couldn't be reached. Check the internet.")  # (0.9.2: it signs the image each time it's added)
USB_TUNNEL = Problem("The USB connection didn't start. Unlock your iPhone and tap Trust if it asks.",
                     "trust-this-computer",
                     short="Unlock the iPhone, and tap Trust if it asks.")
NO_ANSWER = Problem("Your iPhone stopped answering. Unlock it and keep it close, or plug it in with USB.",
                    short="Unlock the iPhone and keep it close, or plug it in.")
BLOCKED = Problem("Windows blocked the connection to your iPhone. A VPN, proxy or firewall on this PC can cause this. "
                  "Get help shows what to change.", "a-vpn-or-proxy-blocks-the-connection",
                  short="Blocked by a VPN, proxy or firewall?")  # (0.9.2, #393: only from tunnelblock.connect)
SERVICE = Problem("PhonyScreen's connection service isn't working. Restart the PC, or install PhonyScreen again.",
                  short="Restart the PC, or install PhonyScreen again.")
OTHER_COPY = Problem("Another PhonyScreen is still running. Close it, and this one connects by itself.",
                     short="Close the other PhonyScreen.")
DAMAGED = Problem(damaged.TEXT, "damaged-files", download=True,
                  short="PhonyScreen's files are damaged. Run the setup again.")  # (v0.8.1)
# Apple's own service, on the way back from setup (0.9.2); SERVICE is PhonyScreen's
APPLES = Problem("Apple's service on this PC isn't answering. Setup shows what to do.", "apple-devices-app",
                 setup=True, short="Apple's service isn't answering.")


class Said(Exception):
    """A failure whose words are known already."""

    def __init__(self, problem: Problem) -> None:
        super().__init__(problem.text)
        self.problem = problem


def pairing_not_saved(number: Optional[int]) -> Problem:
    """The iPhone trusts this PC, but Apple's service couldn't save it (0.9.1, known issue #383). None: it said yes and kept the old one."""
    code = f" (error {number})" if number is not None else ""
    return Problem(f"Your iPhone trusts this PC, but Apple's service couldn't save the pairing{code}. Setup shows what to do.",
                   "the-pairing-couldnt-be-saved", setup=True, hold=True, short="The pairing couldn't be saved. Open setup.")


_REFUSED = re.compile(r"rejected the SavePairRecord request.*?'?Number'?\W+(\d+)", re.DOTALL)


def refused_save(text: str) -> Optional[int]:
    """The number Apple's service refused a new pairing with, from pymobiledevice3's message (also in a helper's output)."""
    m = _REFUSED.search(text)
    return int(m[1]) if m else None


UNKNOWN = Problem("Something went wrong while connecting. Try again, or open the guide.",
                  short="Something went wrong.")

# by class name (pymobiledevice3's exceptions, without importing them here)
_BY_CLASS = {
    "NoDeviceConnectedError": NOT_ON_USB, "DeviceNotFoundError": NOT_ON_USB,
    "PasswordRequiredError": LOCKED,
    "PairingDialogResponsePendingError": TRUST_PENDING,
    "UserDeniedPairingError": NOT_TRUSTED, "InvalidHostIDError": NOT_TRUSTED, "NotPairedError": NOT_TRUSTED,
    "DeveloperModeIsNotEnabledError": DEV_MODE, "DeveloperModeError": DEV_MODE,
    "DeveloperDiskImageNotFoundError": DISK_IMAGE, "DeveloperDiskImageServiceError": DISK_IMAGE,
    "ImageNotDownloadedError": IMAGE_DOWNLOAD, "ImageNotSignedError": APPLE_SIGNS,
    "TunnelServiceError": SERVICE,
    "TunnelBlockedError": BLOCKED,  # (never by its number alone: a file or the service's pipe gives the same ones)
    "FilesDamagedError": DAMAGED,  # (an import error becomes one only if the file list agrees: damaged.confirms)
}
# by the start of our own messages (launcher.py)
_BY_TEXT = (
    ("another PhonyScreen is still running", OTHER_COPY),
    ("No iPhone found on USB", NOT_ON_USB),
    ("Couldn't reach your iPhone over Wi-Fi", NO_WIFI),
    ("the USB tunnel failed", USB_TUNNEL),
    ("no tunnel after", NO_ANSWER),
)
# timeouts, refused, unreachable, dropped. Connections that Windows finishes later (asyncio's) have numbers of their own: 64 (gone),
# 121, 1231 / 1232 (unreachable), 1236 (aborted) (0.9.2: 64, 1231, 1232, 1236, 10052 and 10064 said "Something went wrong")
_NETWORK_WINERRORS = {64, 121, 1231, 1232, 1236, 10050, 10051, 10052, 10053, 10054, 10060, 10061, 10064, 10065}


def _chain(e: BaseException) -> list[BaseException]:
    out: list[BaseException] = []
    while e is not None and e not in out and len(out) < 8:
        out.append(e)
        e = e.__cause__ or e.__context__  # type: ignore[assignment]
    return out


def explain(e: Optional[BaseException]) -> Problem:
    """The failure as the window says it."""
    if e is None:
        return UNKNOWN
    chain = _chain(e)
    for x in chain:
        if isinstance(x, Said):
            return x.problem
        number = refused_save(str(x))
        if number is not None:
            return pairing_not_saved(number)
    for x in chain:
        for cls in type(x).__mro__:
            if cls.__name__ in _BY_CLASS:
                found = _BY_CLASS[cls.__name__]
                if found is NOT_ON_USB and "answering at" in str(x):  # pymobiledevice3 over Wi-Fi: "No device
                    return NO_WIFI  # is answering at IP" is the same error as no phone on USB
                return found
    text = str(e)
    for start, problem in _BY_TEXT:
        if text.startswith(start):
            return problem
    for x in chain:
        if isinstance(x, (asyncio.TimeoutError, TimeoutError, ConnectionError, EOFError)):
            return NO_ANSWER
        if getattr(x, "winerror", None) in _NETWORK_WINERRORS or type(x).__name__ == "ConnectionTerminatedError":
            return NO_ANSWER
    return UNKNOWN


def guide_url(problem: Problem) -> str:
    return f"{GUIDE_URL}#{problem.guide}" if problem.guide else GUIDE_URL
