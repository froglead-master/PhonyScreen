"""Time to picture (v0.7 R6, starttime.py): the connecting screen's named steps and the start's log line."""

import os
import re
import time
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402

from phonyscreen import overlays, starttime, style  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def test_messages_map_to_three_steps():
    assert starttime.step_of("Looking for your iPhone...") == 0
    assert starttime.step_of("Waiting for your iPhone on Wi-Fi. Unlock it (or plug it in with USB)...") == 0
    assert starttime.step_of("Opening a Wi-Fi tunnel to 192.168.1.5...") == 1
    assert starttime.step_of("Mounting the developer disk image (needed after every phone restart)...") == 1
    assert starttime.step_of("Starting video...") == 2
    assert starttime.step_of("Something else") is None
    # under the steps only what asks something of the user
    assert starttime.detail("Opening a Wi-Fi tunnel to 192.168.1.5...") == ""
    assert starttime.detail("Starting video...") == ""
    assert "Unlock it" in starttime.detail("Waiting for your iPhone on Wi-Fi. Unlock it (or plug it in with USB)...")


def test_launcher_still_says_what_the_steps_match():
    """Every message start matched here is still said by the launcher, the instance check or the mirror."""
    said = "".join((ROOT / "phonyscreen" / name).read_text(encoding="utf-8")
                   for name in ("launcher.py", "instances.py", "mirror.py"))
    for start, _step in starttime.STEP_OF:
        assert re.search(r'(say\(|set_status\(|status = )f?"' + re.escape(start), said), start
    for start in starttime.ROUTINE:
        assert start == "Connecting" or re.search(r'f?"' + re.escape(start), said), start


def test_the_start_line():
    tl = starttime.Timeline(100.0)
    tl.mark("window", 101.5)
    assert tl.see("Looking for your iPhone...", 102.0) == 0
    tl.see("Opening a Wi-Fi tunnel to 1.2.3.4...", 103.4)
    tl.see("Tunnel up.", 108.0)
    tl.see("Starting video...", 110.6)
    tl.see("Starting video...", 111.0)  # (the first time counts)
    line = tl.picture(112.9, "wifi")
    assert line == ("time to picture: 12.9 s over Wi-Fi (window 1.5 s, found 3.4 s, connected 10.6 s, "
                    "picture 12.9 s)")
    assert tl.picture(130.0, "wifi") is None  # once per start


def test_process_start_is_in_the_past():
    t0 = starttime.process_start()
    assert t0 <= time.time() and time.time() - t0 < 3600


def test_connecting_screen_shows_the_steps():
    pygame.init()
    style.reset()
    w, h = 420, 912
    s = pygame.Surface((w, h + 40))
    overlays.draw_connecting(s, 40, w, h, "Waiting for your iPhone on Wi-Fi. Unlock it (or plug it in with USB)...",
                             False, 0.0, step=0)
    a = pygame.image.tobytes(s, "RGB")
    s2 = pygame.Surface((w, h + 40))
    overlays.draw_connecting(s2, 40, w, h, "Starting video...", False, 0.0, step=2)
    assert pygame.image.tobytes(s2, "RGB") != a
    greens = sum(1 for x in range(0, w, 2) for y in range(40, h + 40, 2) if s2.get_at((x, y))[:3] == style.GREEN)
    assert greens > 10  # two steps ticked off
    pygame.quit()
