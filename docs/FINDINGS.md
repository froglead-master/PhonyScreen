# Feasibility findings (November 2026)

Hands-on test: Windows-on-Arm laptop (Snapdragon), iPhone 17 on iOS 27.2, pymobiledevice3 11.61.1.

## What worked

| Area | Result |
|---|---|
| Video | Phone sends HEVC Main, 1216 × 2656 (2624 visible), up to 60 fps, over the iOS 17+ tunnel. Recorded streams decode with zero errors in FFmpeg. |
| Input | Touch, keyboard and hardware buttons through the phone's HID services, no iOS app. |
| Lock screen | Streams while locked. iOS blanks the passcode keypad in capture; taps on its positions still work, so the laptop can unlock the phone. |
| USB | Smooth, felt instant; the Windows side added 12–18 ms. |
| Wi-Fi | Smooth over home Wi-Fi via `lockdown start-tunnel --mobdev2-host <phone IP>`. |

## Problems found, and the fixes in PhonyScreen

1. **Hardware decoding fails on Snapdragon.** The Windows/Qualcomm HEVC decoder (used by Chrome, Edge and Windows Media Player) shows green flashes and frozen frames on this stream, even though the stream itself is clean. **Fix:** software decoding with FFmpeg/PyAV, slice-threaded. Decode took 4–9 ms per frame under x64 emulation.
2. **Keyframe requests are mostly ignored.** pymobiledevice3's VNC recovery loop periodically pauses decoding and sends an RTCP PLI, then waits for an IDR frame. The phone rarely answers, so video froze for about 6 s at a time. **Fix:** never pause decoding. On a decode problem, send one PLI; if no keyframe arrives within 1 s, restart the stream, which always starts with an IDR and takes about 0.1–0.2 s.
3. **The stream stops when the phone sleeps or locks** and doesn't come back by itself. **Fix:** a watchdog restarts the stream after 6 s without video.
4. **`serve-vnc` crashes on Windows** (`os.dup()` on a socket handle). Not used by PhonyScreen, which has its own viewer.
5. **The userspace tunnel drops packets.** Use the native Wintun tunnel (`remote tunneld`) or a lockdown tunnel.
6. **Wi-Fi discovery (Bonjour) found nothing** on the test network, even with the firewall configured. Apple Devices' "Show this iPhone when on Wi-Fi" checkbox did not actually set `EnableWifiConnections`; `pymobiledevice3 lockdown wifi-connections on` did. Connecting by IP works.
7. **Windows Firewall blocked the packaged .exe.** A dismissed "allow this app?" prompt creates inbound Block rules for Public networks, and the tunnel adapter counts as Public, so the keyframe bursts were dropped (input still worked). **Fix:** the launcher removes Block rules for its own executable and adds an Allow rule.
8. **iOS 26 and earlier:** the stream request is accepted but no frames arrive.
9. **The phone drops its tunnel when it's busy** (2026-12-01, iOS 27.2.1, iPhone 17). Opening Instagram while pulling Control Center down made the phone vanish from usbmux for about 1 s ("Device is not connected"), which closed the tunnel's transport. Reproduced over USB with the in-process tunnel (once in 4 tries). Opening a second tunnel to the phone from another process (`pmd3 developer dvt launch`) does the same every time. In the owner's session (admin tunnel) every later connection timed out (WinError 121; an open one was aborted with WinError 1236), PhonyScreen kept restarting the stream on the dead tunnel, and a relaunch didn't help either. **Fix:** PhonyScreen notices a dead connection (the tunnel helper exited, tunneld lost the phone, the in-process tunnel tore itself down, or two display-info requests in a row got no answer within 5 s while video was missing or requests were failing). It then stops its tunnel helpers, builds a new tunnel, stops the phone's stale media sessions and starts again, showing "Reconnecting to your iPhone". Measured with the in-process tunnel: a torn-down tunnel is detected in under 1 s and video is back in 1.5–4 s; a silently frozen tunnel is detected in about 16 s. In the owner's run with the admin USB tunnel, tunneld logged "Disconnected from tunnel"; the phone wasn't back on USB within 5 s, so PhonyScreen connected over Wi-Fi instead, with video back 24 s after the drop. It now notices tunneld's "Disconnected" line at once, waits up to 12 s for USB before trying Wi-Fi, and skips the disk-image mount when the previous connection was working.
11. **Two PhonyScreens knock each other's tunnel down.** The phone keeps one tunnel per host: a new one makes it drop the other ("lost the heartbeat"). On 2026-12-01 a second launch didn't recognise the first (started with relative paths), ended its live Wi-Fi tunnel, and both kept reconnecting for a minute; the owner saw it as a Wi-Fi disconnect. **Fix:** earlier windows are found by the window itself; a tunnel helper is ended only when the PhonyScreen that started it is gone or being closed; and a named mutex makes a new launch wait until the earlier one is gone before it opens a tunnel. Over Wi-Fi, recovery from a cut tunnel connection takes about 4 s (in-process tunnel, measured on the phone).
10. **The Wi-Fi tunnel helper's stderr was piped and never read** after start. A full pipe (a few KB of log lines) blocks the helper at its next log line, which freezes the tunnel. **Fix:** every helper's output is read to the end and written to PhonyScreen's log (`phonyscreen.tunnel`).

12. **The window's corners were tighter than the phone's.** The window used 13.5 % of the screen width (54 pt on an iPhone 17); iOS reports `_displayCornerRadius` = 62 pt for the iPhone 16 Pro / 17 / Air / Pro Max family. **Measured on the phone** (2026-12-01, iPhone 17, iOS 27.2.1): App Switcher cards are the screen scaled down with the display's corners (the card's aspect ratio was 2.1743 vs the screen's 2.1741). The 45° point of each card corner (inset = 0.293 × r, which holds for Apple's continuous corners too: their middle arc keeps the nominal radius) gave 61.5, 61.5, 61.5 and 63.1 pt (1 px of inset ≈ 1.6 pt): 62 pt confirmed. `models.py` keeps the radius per screen size.
13. **Resizing restarted the video stream**, and each restart makes iOS show a "viewed remotely" banner. The decoder now re-plans its output size for the new window height (`LeanDecoder._replan`); measured on the phone: a grip drag from 512 to 656 px, frames at the new size, 0 restarts.

14. **During a call the owner couldn't hear the caller** (2026-12-01; the caller heard them). PhonyScreen kept the iPhone muted (HID Mute) for the whole session, and iOS leaves call audio out of the mirrored sound (audio RTP kept arriving at 100 packets/s through the call). **Fix:** mute only while sound is audible in the stream; 2.5 s of silence gives the phone its speaker back.

15. **The phone played along although "Mute iPhone speaker" was on** (2026-12-01, YouTube; louder on the phone than on the laptop). Mute is a toggle and the phone can't be asked whether it is muted. The window before had closed without its unmute press reaching the phone (nothing logged: no unmute, no error), so the next launch assumed an unmuted phone: its "mute" press unmuted it and its "unmute" press muted it. **Fix:** a press counts only once it was sent (errors aren't swallowed any more; the loop tries again), on a button connection of its own that is opened afresh after 20 s idle; closing unmutes first, tries twice and logs a failure; and whether PhonyScreen left the phone muted is saved in config.json (`phone_muted`: the phone's UDID), so the next launch starts from the truth and gives the phone its sound back when nothing plays. config.json writes are atomic now (the backend thread writes it too).

## Ideas not yet tested

- Multi-touch (pinch, two-finger gestures) from Windows touchscreens
- Audio (AAC-ELD; needs a non-macOS decoder)
- Drawing a passcode keypad overlay at the blanked keypad's positions
- Android support by bundling scrcpy
