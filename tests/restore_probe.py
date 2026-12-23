"""Run by tests/test_minimized_resize.py in its own process: a real SDL window set up like PhonyScreen's (no frame,
Windows' minimize animation styles and subclass, a rounded shape) minimized, its restored size set, then restored.
Prints what happened as JSON. Not a test file itself: pytest's dummy video driver can't open real windows."""

import ctypes
import json
import os
import time

os.environ["SDL_VIDEODRIVER"] = "windows"
os.environ["SDL_VIDEO_WINDOW_POS"] = "200,150"

from phonyscreen import winwindow  # noqa: E402

winwindow.make_dpi_aware()

import pygame  # noqa: E402

from phonyscreen import minimize  # noqa: E402


def pump(seconds: float = 0.25) -> None:
    end = time.time() + seconds
    while time.time() < end:
        pygame.event.pump()
        time.sleep(0.01)


def main() -> None:
    u = ctypes.WinDLL("user32")
    u.GetForegroundWindow.restype = ctypes.c_void_p
    u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    pygame.display.init()
    old, new = (300, 600), (600, 320)
    screen = pygame.display.set_mode(old, pygame.NOFRAME)
    pygame.display.set_caption("PhonyScreen restore test")
    hwnd = pygame.display.get_wm_info()["window"]
    out: dict = {"animation": minimize.enable_windows_animation(hwnd)}
    winwindow.set_shape(hwnd, [(0, 0, old[0], old[1], 80)])
    screen.fill((40, 120, 200))
    pygame.display.flip()
    pump()
    out["start"] = winwindow.window_rect(hwnd)
    u.ShowWindow(hwnd, 6)  # SW_MINIMIZE: the next window becomes the active one
    pump()
    out["minimized"] = winwindow.is_minimized(hwnd)
    front = u.GetForegroundWindow()
    out["set"] = winwindow.set_restored_rect(hwnd, 200, 150, *new)
    winwindow.set_shape(hwnd, [(0, 0, new[0], new[1], 80)])
    pump()
    out["still_minimized"] = winwindow.is_minimized(hwnd)
    # (not "the same window still in front": someone at the PC may choose another one meanwhile)
    out["came_forward"] = front != hwnd and u.GetForegroundWindow() == hwnd
    u.ShowWindow(hwnd, 9)  # SW_RESTORE: a click on its taskbar button
    pump(0.5)
    out["restored"] = winwindow.window_rect(hwnd)
    screen = pygame.display.set_mode(new, pygame.NOFRAME)  # what the viewer does once it's back
    minimize.enable_windows_animation(hwnd)
    screen.fill((200, 120, 40))
    pygame.display.flip()
    pump()
    out["after_set_mode"] = winwindow.window_rect(hwnd)
    u.ShowWindow(hwnd, 0)  # hidden, as in the tray
    pump()
    out["hidden_refused"] = winwindow.set_restored_rect(hwnd, 200, 150, *old) is False
    out["still_hidden"] = not winwindow.is_shown(hwnd)
    pygame.quit()
    print(json.dumps(out))


if __name__ == "__main__":
    main()
