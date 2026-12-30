"""What setup says when a step fails (0.9.1, roadmap 10j): what happened, what to do, the error's code small. Words only; the
pictures the owner approved are drawn from these (2026-12-25)."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from phonyscreen import diskimage
from phonyscreen.pairing import Failed

AGAIN = ("again", "Check again")
SAVED_GUIDE = "the-pairing-couldnt-be-saved"
CABLE_FOR_NOW = "Cable only for now"
BY_ITSELF = "Checks again by itself."
WHEN_PLUGGED_IN = "Checks again when you plug the iPhone in."


@dataclass(frozen=True)
class Problem:
    title: str
    what: str  # what happened
    todo: tuple[str, ...]  # what to do, step by step
    code: str  # small, under it: a number, a class name or the iPhone's own word (never an error's text)
    detail: str  # in the list at the left
    status: str = BY_ITSELF
    buttons: tuple[tuple[str, str], ...] = (AGAIN,)  # the last one is blue
    guide: str = ""  # its own section in docs/SETUP.md (else the step's)
    hold: bool = False  # nothing asks the iPhone again until it's plugged in again, or Check again


class StepProblem(Exception):
    """A step can't go on as it is: setup shows ``problem`` and keeps checking (unlike ``SetupError``, which ends it)."""

    def __init__(self, problem: Problem) -> None:
        super().__init__(f"{problem.detail} ({problem.code})")
        self.problem = problem


LOCKED = Problem("Your iPhone is locked", "It only answers this PC while it's unlocked.",
                 ("Unlock the iPhone and leave it on its Home Screen.", "Tap Trust if it asks."),
                 "iPhone: PasswordProtected", "Unlock the iPhone")


def pairing(f: Failed) -> Problem:
    """The Trust step."""
    if f.kind == "save" and f.number == 183 or f.kind == "kept":
        return Problem("The pairing couldn't be saved",
                       "Your iPhone trusts this PC. But Windows still has an older pairing with it, and Apple's service can't replace that.",
                       ("Move the older pairing file out of the way. The guide shows how.", "Then restart the PC, start setup again and tap Trust."),
                       f"Apple's service: {f.code}", "Couldn't be saved" + (" (183)" if f.number else ""), WHEN_PLUGGED_IN,
                       (AGAIN, ("guide", "Show me how")), SAVED_GUIDE, hold=True)
    if f.kind == "save":
        return Problem("The pairing couldn't be saved", "Your iPhone trusts this PC, but Apple's service couldn't save the pairing.",
                       ("Restart the PC and start setup again.", "Still the same? Open the guide."),
                       f"Apple's service: {f.code}", f"Couldn't be saved ({f.number})", WHEN_PLUGGED_IN, guide=SAVED_GUIDE, hold=True)
    if f.kind == "denied":
        return Problem("Don't Trust was tapped", "The iPhone doesn't let this PC in yet.",
                       ("Unplug the iPhone and plug it in again.", "Tap Trust and enter its passcode.",
                        "No question on the iPhone? The guide shows how to bring it back."),
                       f"iPhone: {f.code}", "Don't Trust was tapped", WHEN_PLUGGED_IN, hold=True)
    if f.kind == "locked":
        return replace(LOCKED, code=f"iPhone: {f.code}")
    if f.kind == "silent":
        return Problem("Your iPhone isn't answering", "It's on the cable, but it doesn't answer PhonyScreen.",
                       ("Unplug the iPhone, unlock it and plug it in again.", "Still the same? Try another cable or USB port, or restart the iPhone."),
                       f.code, "No answer")
    return Problem("Couldn't pair with your iPhone", "Something else went wrong while PhonyScreen was asking for Trust.",
                   ("Unplug the iPhone, unlock it and plug it in again.", "Still the same? Restart the PC and the iPhone, then start setup again."),
                   f.code, "Couldn't pair", WHEN_PLUGGED_IN, hold=True)


def apple(f: Failed) -> Problem:
    return Problem("Apple's service isn't answering", "Apple Devices is on this PC, but its service doesn't answer PhonyScreen.",
                   ("Close Apple Devices (or iTunes) and open it again.", "Still the same? Restart the PC."), f.code, "Not answering")


def phone(f: Failed) -> Problem:
    if f.kind == "locked":
        return replace(LOCKED, code=f"iPhone: {f.code}")
    return Problem("Your iPhone isn't answering", "Windows sees an iPhone on the cable, but PhonyScreen gets no answer from it.",
                   ("Unlock the iPhone.", "Unplug it and plug it in again, straight into the PC if it's on a hub."), f.code, "Not answering")


def developer_mode(f: Failed) -> Problem:
    return Problem("Developer Mode isn't showing yet", "PhonyScreen couldn't ask the iPhone to show the Developer Mode switch.",
                   ("Unlock the iPhone and keep the cable in.", "Is the switch there already? Settings › Privacy & Security, at the very bottom."),
                   f.code, "Couldn't ask the iPhone", "Asks the iPhone again by itself.")


def wifi(f: Failed) -> Problem:
    return Problem("Wi-Fi access couldn't be turned on",
                   "The iPhone didn't accept it. PhonyScreen works with the cable, but it won't find the iPhone over Wi-Fi yet."
                   if f.kind != "silent" else
                   "The iPhone didn't answer. PhonyScreen works with the cable, but it may not find the iPhone over Wi-Fi yet.",
                   ("Unlock the iPhone and check again.", "Or go on with the cable: PhonyScreen asks again the next time the iPhone is plugged in."),
                   f.code, "Couldn't be turned on", "Tries again by itself.", (("skip", "Go on with the cable"), AGAIN))


_DOWNLOAD = re.compile(r"githubusercontent\.com|DeveloperDiskImageException|GithubRateLimitExceeded")
_NETWORK = re.compile(r"HTTPS?ConnectionPool|Max retries|getaddrinfo|NameResolution|ConnectTimeout|ReadTimeout|SSLError|ProxyError|"
                       r"HTTPError|URLError|ClientConnector|requests\.exceptions|Failed to resolve")
_REFUSED = re.compile(r"The device (failed|refused)")
_NAME = re.compile(r"\b([A-Z][A-Za-z]+(?:Error|Exception|Timeout))\b")


def image_code(output: str) -> str:
    """The error in a helper's output, by name: the iPhone's own word, else an exception's class. Never the line itself."""
    m = re.search(r"'Error': '([A-Za-z]{3,40})'", output)
    if m:
        return f"MountImage: {m[1]}"
    names = _NAME.findall(output)
    return names[-1] if names else "Unknown error"


def image(output: str) -> Problem:
    """Adding the developer disk image failed (a helper's output)."""
    code = image_code(output)
    why = diskimage.not_downloaded(output)
    if why is not None or _DOWNLOAD.search(output):
        return Problem("Apple's file couldn't be downloaded",
                       "PhonyScreen gets Apple's developer disk image from the internet, once. It isn't on this PC yet.",
                       ("Check this PC's internet connection.", "On a company network, a firewall may block githubusercontent.com.",
                        "Still the same? The guide shows how to send us a report."), why or code, "No download", "Tries again by itself.")
    if _NETWORK.search(output):  # (the image is here: what's left on the internet is Apple's signature)
        return Problem("Apple couldn't be reached", "The image is on this PC, but Apple signs it for your iPhone each time it's added.",
                       ("Check this PC's internet connection.", "On a company network, a firewall may block apple.com."),
                       code, "Apple not reached", "Tries again by itself.")
    report = ("Restart the iPhone, unlock it and leave the cable in.", "Still the same? The guide shows how to send us a report.")
    if _REFUSED.search(output):
        return Problem("The iPhone didn't take the image", "The developer disk image is on this PC, but the iPhone refused it.", report, code,
                       "Refused by the iPhone", "Tries again by itself.")
    return Problem("The image couldn't be added", "PhonyScreen couldn't add Apple's developer disk image to the iPhone.", report, code,
                   "Couldn't be added", "Tries again by itself.")
