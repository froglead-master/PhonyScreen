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
5. **The userspace tunnel drops packets.** Use the native Wintun tunnel (`lockdown start-tunnel`).
6. **Wi-Fi discovery (Bonjour) found nothing** on the test network, even with the firewall configured. Apple Devices' "Show this iPhone when on Wi-Fi" checkbox did not actually set `EnableWifiConnections`; `pymobiledevice3 lockdown wifi-connections on` did. Connecting by IP works.
7. **Windows Firewall blocked the packaged .exe.** A dismissed "allow this app?" prompt creates inbound Block rules for Public networks, and the tunnel adapter counts as Public, so the keyframe bursts were dropped (input still worked). **Fix:** the launcher removes Block rules for its own executable and adds an Allow rule.
8. **iOS 26 and earlier:** the stream request is accepted but no frames arrive.
9. **The phone drops its tunnel when it's busy** (2026-12-01, iOS 27.2.1, iPhone 17). Opening Instagram while pulling Control Center down made the phone vanish from usbmux for about 1 s ("Device is not connected"), which closed the tunnel's transport. Reproduced over USB with the in-process tunnel (once in 4 tries). Opening a second tunnel to the phone from another process (`pmd3 developer dvt launch`) does the same every time. In the owner's session (admin tunnel) every later connection timed out (WinError 121; an open one was aborted with WinError 1236), PhonyScreen kept restarting the stream on the dead tunnel, and a relaunch didn't help either. **Fix:** PhonyScreen notices a dead connection (the tunnel helper exited, tunneld lost the phone, the in-process tunnel tore itself down, or two display-info requests in a row got no answer within 5 s while video was missing or requests were failing). It then stops its tunnel helpers, builds a new tunnel, stops the phone's stale media sessions and starts again, showing "Reconnecting to your iPhone". Measured with the in-process tunnel: a torn-down tunnel is detected in under 1 s and video is back in 1.5–4 s; a silently frozen tunnel is detected in about 16 s. In the owner's run with the admin USB tunnel, tunneld logged "Disconnected from tunnel"; the phone wasn't back on USB within 5 s, so PhonyScreen connected over Wi-Fi instead, with video back 24 s after the drop. It now notices tunneld's "Disconnected" line at once, waits up to 12 s for USB before trying Wi-Fi, and skips the disk-image mount when the previous connection was working.
11. **Two PhonyScreens knock each other's tunnel down.** The phone keeps one tunnel per host: a new one makes it drop the other ("lost the heartbeat"). On 2026-12-01 a second launch didn't recognise the first (started with relative paths), ended its live Wi-Fi tunnel, and both kept reconnecting for a minute; the owner saw it as a Wi-Fi disconnect. **Fix:** earlier windows are found by the window itself; a tunnel helper is ended only when the PhonyScreen that started it is gone or being closed; and a named mutex makes a new launch wait until the earlier one is gone before it opens a tunnel. Over Wi-Fi, recovery from a cut tunnel connection takes about 4 s (in-process tunnel, measured on the phone).
10. **The Wi-Fi tunnel helper's stderr was piped and never read** after start. A full pipe (a few KB of log lines) blocks the helper at its next log line, which freezes the tunnel. **Fix:** every helper's output is read to the end and written to PhonyScreen's log (`phonyscreen.tunnel`).

12. **The window's corners were tighter than the phone's.** The window used 13.5 % of the screen width (54 pt on an iPhone 17); iOS reports `_displayCornerRadius` = 62 pt for the iPhone 16 Pro / 17 / Air / Pro Max family. **Measured on the phone** (2026-12-01, iPhone 17, iOS 27.2.1): App Switcher cards are the screen scaled down with the display's corners (the card's aspect ratio was 2.1743 vs the screen's 2.1741). The 45° point of each card corner (inset = 0.293 × r, which holds for Apple's continuous corners too: their middle arc keeps the nominal radius) gave 61.5, 61.5, 61.5 and 63.1 pt (1 px of inset ≈ 1.6 pt): 62 pt confirmed. `models.py` keeps the radius per screen size. **The curve itself** (2026-12-23): our corners were quarter circles; the iPhone's are Apple's continuous ones, whose curvature grows from nothing over ~1.5 radii. Apple doesn't publish the curve. PaintCode read it out of iOS 7 (`UIBezierPath(roundedRect:cornerRadius:)`, published 2013); those points have a small kink where their pieces meet, so `phoneshape.py` has our own construction: the arc of the nominal radius over the middle 22°, one cubic on each side that starts at 1.6 radii without curvature and meets the arc with the arc's. It lies within 0.4 % of the radius of those points (0.4 px at Large and 150 %; a quarter circle: 1.2 px). **Compared with a real App Switcher card** (2026-12-24, iPhone 17, iOS 27.2.1; one picture of PhonyScreen's window at Actual, so 1/2.29 of the iPhone's pixels; the owner opened it, deleted after measuring): the Calculator card was 787 px high, a 62 pt corner 55.8 px there. Its two corners with a clean background: 62.6 and 62.8 pt at 45°, so 62 pt holds. Our curve lay 0.43 and 0.33 px (rms) from the card's edge, a quarter circle 0.68 and 0.59 px. What's left is in the easing: a longer one (1.8 radii, arc from 40°) came to 0.19 px at 62 pt, so the iPhone's corners may ease in a little longer than iOS 7's points. In the window that would be at most 0.45 px at Medium and 0.67 px at Large and 150 %. Not changed then: one picture at less than half the resolution was too little to tune the curve by. **Again at the iPhone's full resolution** (2026-12-24, iOS 27.3, PhonyScreen's own screenshot, 1206 x 2622; deleted after measuring): the card was 826 x 1798 px, a 62 pt corner 127.4 px. Its two clean corners: 61.96 and 61.97 pt at 45°. Our curve lay 0.39 and 0.40 px (rms) from the edge, at most 0.9, a quarter circle 1.06 px, at most 2.3. The best of 30 curves is again the longer one: 1.8 radii, arc from 37°, 0.11 px at 62 pt. Two pictures agree now, so 0.9.1 can take it.
13. **Resizing restarted the video stream**, and each restart makes iOS show a "viewed remotely" banner. The decoder now re-plans its output size for the new window height (`LeanDecoder._replan`); measured on the phone: a grip drag from 512 to 656 px, frames at the new size, 0 restarts.

14. **During a call the owner couldn't hear the caller** (2026-12-01; the caller heard them). PhonyScreen kept the iPhone muted (HID Mute) for the whole session, and iOS leaves call audio out of the mirrored sound (audio RTP kept arriving at 100 packets/s through the call). **Fix:** mute only while sound is audible in the stream; 2.5 s of silence gives the phone its speaker back.

15. **The phone played along although "Mute iPhone speaker" was on** (2026-12-01, YouTube; louder on the phone than on the laptop). Mute is a toggle and the phone can't be asked whether it is muted. The window before had closed without its unmute press reaching the phone (nothing logged: no unmute, no error), so the next launch assumed an unmuted phone: its "mute" press unmuted it and its "unmute" press muted it. **Fix:** a press counts only once it was sent (errors aren't swallowed any more; the loop tries again), on a button connection of its own that is opened afresh after 20 s idle; closing unmutes first, tries twice and logs a failure; and whether PhonyScreen left the phone muted is saved in config.json (`phone_muted`: the phone's UDID), so the next launch starts from the truth and gives the phone its sound back when nothing plays. config.json writes are atomic now (the backend thread writes it too). **Measured on the phone** (Wi-Fi, a YouTube video, the laptop's playback off, the laptop microphone correlated with the mirrored sound: about 5-6 muted, 10-49 when the phone's speaker plays): the phone was still muted from the owner's session while PhonyScreen thought it wasn't (the bug); every Mute press reached the phone; with the saved state a new launch kept it muted with no press; a pause unmuted it 3.1 s later and resuming muted it 0.1 s later (both checked by the mic); after a hard kill the next launch stayed in step; a normal close unmuted it for real. HID Play/Pause (Consumer 0x0C/0xCD) pauses and resumes YouTube. Injected touches did nothing in these test sessions (in-process Wi-Fi tunnel; buttons worked), while the owner's own window handled clicks the same day: not investigated.

16. **Taps did nothing for minutes while buttons worked** (2026-12-01 20:37-20:41, a test session over the in-process Wi-Fi tunnel; the touch reports were sent and recorded, across a reconnect and a new process). Not reproduced on 2026-12-02. Ruled out on the phone, each with a finger left down (its lift never sent) and then a tap: a clean reconnect, the phone dropping a frozen tunnel on the heartbeat, a second tunnel taking the phone over (as two PhonyScreens do), and an in-session stream restart. Taps worked after every one: the phone lifts a dead connection's fingers itself, so PhonyScreen needs no clean-up for it. Cause still unknown; if it comes back, keep the gesture lab recording (`touchrep` events show what was sent) and note what the phone showed. Pitfalls met on the way: devdrive's `mouse_down/move` take picture pixels and call `win()` themselves (passing `win()` coordinates lands the tap elsewhere), and in Settings the General row under the floating search bar ignores taps at its centre.
17. **The volume indicator after a Mute press is readable, but not used.** About 1 s after an injected Mute press iOS shows its volume slider at the left edge (portrait), gone by 2.5 s: muted = empty slider with a crossed-out speaker, unmuted = a white fill (the volume level) with a plain speaker. It is visible in the mirror and in recordings each time PhonyScreen mutes or unmutes. Not used to confirm the state: every press reached the phone in testing (#15), the slider is translucent over light apps and wallpapers, moves in landscape, may not show on a locked screen, and a wrong reading would trigger an extra press, which inverts the toggle: the bug #15 fixed.

18. **The window stayed open but never reconnected** (2026-12-08 19:28, `--userspace-wifi`, the phone stopped answering). Closing pymobiledevice3's in-process tunnel raised `asyncio.CancelledError` (a cancelled close waiter in `close_stream_writer`). It is a `BaseException`, so `contextlib.suppress(Exception)` around `wait_for(close(), 5)` and `except Exception` around `asyncio.run(main())` let it through and the backend thread ended; closing the window then raised "Event loop is closed" in `request_stop`. Now cleanup steps go through `settle()` (swallows a *stray* CancelledError: the current task's `cancelling()` is 0), connect / `mirror.run()` treat a stray one as an error, and `run_backend` starts a new event loop if one still ends with an error (keeping `muted` and `lost`).

19. **Unicode input never reached the phone** (2026-12-08, pygame test window, Turkish Q). Text sent with SendInput `KEYEVENTF_UNICODE` (automation tools; likely the emoji panel, touch keyboard, IMEs, voice typing: inferred, not tested) arrives only as `TEXTINPUT`, and the viewer read characters only from `KEYDOWN.unicode`. Normal typing gives both events with the same character (I key on Turkish Q: KEYDOWN `ı` + TEXTINPUT `ı`). Now TEXTINPUT is handled too; `TypedText` skips a TEXTINPUT that repeats the KEYDOWN just before it (0.25 s), and `text_input_events` sends ASCII as keys, the rest through the clipboard paste. On the phone (2026-12-08, `--userspace-wifi`, Settings search): the emoji panel (Win+.) works, 😊 and ❤️ each arrived once ("typed 1 / 2 character(s) through the phone clipboard": ❤️ is U+2764 + U+FE0F). The real Turkish "i" key (set-1 scancode 0x28, SDL 52; pressed with SendInput KEYEVENTF_SCANCODE) gives `i` as a key, Shift+it `İ` as one paste. Voice typing (Win+H, the owner said "merhaba dünya") arrives as TEXTINPUT and reached the phone. Not tested: the touch keyboard, IMEs and a Turkish hardware-keyboard layout set on the iPhone (with it, ASCII sent as US key positions would come out wrong: `i` → `ı`, `.` → `ç`; the owner's phone uses the default layout, `.` came through right).

20. **iOS adds a space before a paste that follows a letter** (2026-12-08; fixed 2026-12-09). Non-ASCII letters are pasted (`_type_text`), and iOS's smart insert puts a space in front of pasted text when the character before the cursor is a letter: k, i, ş, i typed on Turkish Q gave "ki şi" in Settings search; voice typing "merhaba dünya" gave "merhaba d ünya"; two emoji gave "😊 ❤️". The log shows only the letters were sent (one paste per non-ASCII letter, no space). So any Turkish word with ç ş ğ ı İ ü ö after its first letter comes out split. Option+letter is no complete way around (PhonyScreen doesn't send Alt; Apple's US layout has no Option combo for ş or ğ). Fix: `TypedWord` (in the input worker, in the order events are sent) remembers what PhonyScreen typed since the last space; a paste mid-word sends that many Backspaces and pastes the word so far with the new text, so a space (or what was there before we typed) precedes every paste. It forgets on a touch down, a button, any key but letters / Shift / Backspace, a Cmd/Ctrl/Alt combo, the window losing focus and after 10 s without typing, so only our own just-typed text is ever deleted. Characters that aren't one Backspace each (❤️ with its variation selector, skin tones, flags, combining marks) are pasted plainly as before. On the phone (Settings search, real Turkish Q keys by scancode): "kişi görüşürüz" at 0.15 s per key and "çiçek güzel" at 0.07 s per key (keys queued behind the pastes) came out right. Side effect: a first letter iOS capitalized by itself comes back as typed ("kişi", not "Kişi", at the start of a field).

21. **The iPhone's own keyboard didn't show while PhonyScreen was connected** (owner, 2026-12-09). PhonyScreen registers a virtual hardware keyboard on the phone (pymobiledevice3's `create_keyboard_service`) at the first key typed on the PC, the passcode keypad's digits included, and it stayed for the whole session; iOS hides its on-screen keyboard while a hardware keyboard is attached. On the phone (2026-12-09, `--userspace-wifi`, Spotlight's search field): before any PC typing the on-screen keyboard showed; after typing on the PC it was gone; a keyboard registered on a connection of its own disappeared when that connection closed (the on-screen keyboard came back on the next tap), and so did one on the shared connection when a stream restart replaced it. pymobiledevice3 has no call to remove a keyboard. **Fix:** the keyboard is detached (its connection closed, touch reconnected at once) after `KEYBOARD_IDLE` (10 s) without PC typing or when the window loses focus, never while a finger is down; the next key attaches it again (~0.4 s, keys wait in the queue). On the phone with the fix: typing hid the on-screen keyboard, 10 s later it came back by itself (field still focused, no tap), typing again hid it and the letter arrived.
22. **The iPhone's camera shows black while PhonyScreen streams** (owner, 2026-12-09). Measured with the owner looking at the phone (iPhone 17, iOS 27.2, `--userspace-wifi`, Camera app opened from the mirror, no photos taken): video + sound streams: black; sound stream stopped, video on: black, also after reopening Camera; all streams stopped (tunnel and HID connection kept): the camera picture came back by itself within ~10 s; video started again with Camera open: the stream came up and the camera went black again; video stopped, only the sound stream: black. So **any** DisplayService media stream (video or sound) takes the camera; the phone gives it to the stream, not to Camera. The mirror shows the Camera app's controls with a dark preview and iOS's green camera dot at the top. Video calls (FaceTime, WhatsApp) presumably lose the camera the same way (not tested). Touch input needs a running media stream too (pymobiledevice3's `create_keyboard_service` notes; not tested here), so a paused mirror can't be controlled from the PC either. **Fix: the mirror pauses while a camera is on.** The camera driver's IORegistry entry (`AppleH16CamIn` on the iPhone 17; read through the diagnostics relay like the battery, 0.1-0.3 s) has `BackCameraStreaming`, `BackSuperWideCameraStreaming`, `FrontCameraStreaming` = True while a camera is on, with or without our streams, and False once Camera closes (measured: closed / open while streaming / open while paused / closed while paused). `FrontIRCameraStreaming` is Face ID and doesn't count. `_camera_loop` reads it every second: on → both streams stop and the window shows "iPhone camera is on"; off twice in a row → video and sound start again (one "viewed remotely" banner). If the camera can't be read for 15 s while paused, the mirror comes back anyway. Touches and keys from the PC are dropped while paused. On the phone (2026-12-09): Camera opened from the mirror → paused 0.9 s later, the camera picture came back on the phone (owner); the owner closed Camera → mirror back (video 0.2 s, sound 0.6 s after the resume), touch worked.
23. **Keys for the phone, and a volume key un-mutes a muted iPhone** (2026-12-09, iPhone 17, iOS 27.2, `--userspace-wifi`). Through the window's own key handling: Cmd+Space on the virtual keyboard opens Spotlight; Cmd+Shift+3 takes the iPhone's own screenshot (thumbnail bottom left, saved to Photos); Consumer 0x0C/0xCF (Voice Command) held 1 s starts Siri (Home dismisses it); 0xE9 / 0xEA move the volume (the Ringer bar when nothing plays, the media slider at the left edge while something does); 0xCD pauses and resumes what plays (YouTube: the stream's sound stopped and came back), 0xB5 / 0xB6 went to the next video and back. With nothing playing, 0xCD did nothing (no app to resume). **Volume against Mute:** with a video playing, Mute (0xE2) showed the slider empty with a crossed-out speaker; Volume Up then showed a level and a plain speaker; the next Mute muted again; Volume Down un-muted too. So any volume key un-mutes, and since Mute is a toggle PhonyScreen only counts, a volume key sent while it holds the phone muted would invert every later press. **Fix:** `_press_volume` doesn't send the key while `_phone_muted` (one lock with the Mute presses); nothing is lost, the speaker is silent then and the PC's sound doesn't follow the phone's volume. **Still open:** the iPhone's own side buttons do the same and PhonyScreen can't see them: a volume button pressed on the phone while PhonyScreen holds it muted leaves the count inverted (the speaker plays along with the PC, and is muted when the sound stops) until Mute is pressed once more; no way to read the mute state is known.

24. **The camera stayed black ~10 s after the pause** (owner, 2026-12-10, v0.2.0). The camera pause (#22) only closed PhonyScreen's end of the video and sound streams. The phone's media session stays alive until the phone gives up on it, and while it lives the camera stays blocked: about 10 s of black after opening Camera. pymobiledevice3's `stop_all_streams` sends CoreDevice's `StopRequest`, which runs the phone's teardown (stops the remote observation, releases the camera and microphone). **Fix:** the pause sends it first, then closes our end. On the phone (iPhone 17, iOS 27.2.1, `--userspace-wifi`, the owner watching the phone, Camera opened through Spotlight, twice): PhonyScreen paused 1.1-1.3 s after Camera opened, the stop took 0.1-0.2 s, and the camera was black for about 1-2 s (owner). Going Home brought the mirror back 2.9 s later, with live frames. The same stop now runs for the tray pause.

25. **"i" + "ş" gave "i iş" in search fields** (owner, 2026-12-10, v0.2.x). Reproduced in Spotlight (iPhone 17, iOS 27.2.1, `--userspace-wifi`, real Turkish Q key events): Spotlight completes as you type, and after "i" the field shows "i[nstagram] — Open" with the completion selected. `TypedWord`'s re-paste (#20) sent one Backspace before pasting "iş": it removed only the completion, so the "i" stayed and iOS's smart insert put its space before the paste: "i iş". The same with "ki" + "ş" -> "k kiş" and a plain Backspace after "i" (the completion went, the "i" stayed). Tried on the phone: a forward Delete (HID 0x4C) before the Backspaces didn't remove the completion ("k kiş", "i iş"); selecting our characters with Shift+Left and pasting over the selection gave "kiş" and "iş". **Fix:** `_type_text` selects the last n characters with Shift+Left (explicit reports) and pastes over them. With the fix, in Spotlight: "iş", "iç", "kişi", "görüşürüz" (0.15 s per key) and "i", 2 s pause, "ş" came out right (Spotlight then shows its own suggestion after the text, e.g. "iş[Cep] — Open", which isn't typed); in Settings' search (no completions): "iş", "kişi"; in WhatsApp's message field (the owner's own "My notes (You)" chat, nothing sent, all deleted again): "iş", "iç", "kişi", "görüşürüz" and "i", pause, "ş".

26. **tunneld let web pages reach the phone over USB** (security report 2026-12-11, GHSA-5f6h-vhx8-crr5; every version up to 0.5.0). For USB PhonyScreen ran pymobiledevice3's `remote tunneld`: a web server on 127.0.0.1:49151 with no authentication and no Host or Origin check. Any local program, and a web page (a WebSocket to `/connect`, which browsers don't hold to CORS; DNS rebinding to read the UDID from `/`), could reach the phone's developer services through it, or stop the tunnel with a plain GET of `/shutdown`. **Fix:** USB uses `lockdown start-tunnel --udid UDID --script-mode` like Wi-Fi (`launcher.usb_tunnel_args`): it prints the tunnel's address and listens on no port. It logs "tunnel was closed" the moment the phone drops (cable out, off usbmux for a moment) and exits, like tunneld's "Disconnected from tunnel"; the reconnect path is unchanged (a new helper each time). It no longer reuses a tunneld someone else runs. `tests/test_usb_tunnel_no_port.py` runs the real command line with the phone faked and checks its process listens on nothing (and that the same check catches tunneld). Other programs on the PC can still reach the phone through the tunnel's network adapter while it is up (SECURITY.md), as with Apple's own tools.

27. **Over Wi-Fi the PC never checked it was talking to the phone** (security report 2026-12-11, GHSA-5f6h-vhx8-crr5, the low-risk part; every version up to 0.5.0). pymobiledevice3's `create_ssl_context` uses `CERT_NONE`: lockdown's TLS proves this PC to the phone, never the phone to this PC, and the UDID check uses what the device says itself. A device on the network answering on port 62078 (after ARP spoofing, say) could pose as the phone; worst case a fake mirror catching the passcode typed on the keypad. **Fix:** `lockdowntls.py`, patched into pymobiledevice3 at run time in every PhonyScreen process, the `pmd3` helpers included (from source too: `pmd3_cmd` runs `phonyscreen.py pmd3`). For a network lockdown client (`TcpLockdownClient`: `discovery.is_my_phone`, the Wi-Fi tunnel helper, `--userspace-wifi`) each TLS handshake, the session's and every service's, fails unless the peer's certificate is the pair record's `DeviceCertificate` (the SSL context's `sslobject_class` / `sslsocket_class` check after the handshake; TLS proves the peer holds its key). A session left without TLS is refused, a pair record without `DeviceCertificate` too, and a network service without TLS is logged. The refusal logs both certificates' short SHA-256 fingerprints, never a certificate or key. USB and the tunnel's RemoteXPC lockdown are unchanged. `tests/test_lockdowntls.py`: a local TLS server with the paired certificate and with an impostor's.

28. **Windows Hello failed with `0x80098044`** (known issue #239; owner's log 2026-12-15; hand tests with the owner 2026-12-16, dev runs over Wi-Fi). PhonyScreen asks through `IUserConsentVerifierInterop.RequestVerificationForWindowAsync`, so the dialog belongs to our window. Until 0.7.4 any failure showed the iPhone ("Couldn't ask Windows Hello"). #239's own case (hidden and shown again within ~50 ms with Win + Shift + I while the dialog was up) had both causes below.
    - **Settled: a leftover dialog stays, and can make the next prompt fail.** Hiding the window (`SW_HIDE`, the tray) or quitting while the dialog is up leaves it on screen (every time: 2 quits, every hide): cancelling the request (`IAsyncInfo.Cancel`) ends the async operation at once but doesn't close the dialog. A new request then opens a second dialog beside it. After a quit mid-prompt and a new start, answering that second dialog with no key pressed failed with `0x80098044` once and verified once (1 of 2 failed). Once every Hello dialog is cancelled, the next request verifies, from the same window too. Minimizing mid-prompt leaves nothing behind: one dialog, the request stays open.
    - **Open: a key press or a tray icon click fails the prompt only when the dialog is ours.** One Shift press, or Win + Shift + I (whether the window hid or not), while PhonyScreen's dialog was up made the answer fail with `0x80098044` in every run (4), and so did one click on PhonyScreen's tray icon (the hide blocked, no key pressed; 1 run). In the same dialog a typed PIN worked, and so did clicking the desktop and back. A windowless request from a separate process (`RequestVerificationAsync`, no owner window; PhonyScreen still running) verified after a Shift press (1 run). Not known yet: whether the window-owned API or our pygame window causes it (docs/ROADMAP.md).
    - **The installed copy, 0.7.5's hand pass** (owner, 2026-12-16, not admin, started from the Start menu): five Shift presses during the window's prompt changed nothing (each prompt ended in Cancel or a yes as the owner chose), so the "every run" above held only for the runs from source. The first prompt of one start, asked 0.3 s after the process began, came back `0x80098044` after a face approval; a click's second prompt verified. Clicks on PhonyScreen's window while its prompt was up never reached it (the window prompt keeps its owner from taking input: no "Answer Windows Hello first" from the ×), and that prompt ended `0x80098044` after 68 s. Since #250, two such answers in a row make the next request windowless; the pass couldn't bring that about by hand.
    - **In PhonyScreen** (`hello.py`): `0x80098044` is its own result, "interrupted": the dialog showed, so Hello works on this PC. It keeps the cover with "Click to try again." and never counts toward the three errors in a row that show the iPhone without Hello (otherwise a few Shift presses would show it). Hiding to the tray waits while the dialog is up ("Answer Windows Hello first"), so it can't leave one behind; a hide that gets through anyway still cancels the request.
    - **2026-12-23 (#341):** in the owner's log since 20 December the installed app's prompt failed this way 2 of 41 times, one started from source as administrator 10 of 15, the prompt without a window 1 of 4 (why they differ isn't known). PhonyScreen now asks once more by itself, without a window, if it saw Windows' dialog close (its window class is "Credential Dialog Xaml Host", of `CredentialUIBroker.exe`; seen on the owner's PC, open for 3 s and gone as the yes arrived).
    - **2026-12-23, likely cause: the dialog wasn't the window in front.** `0x80098044` is `WINBIO_E_INVALID_TICKET`. The
      owner's log since 20 December: 22 of 41 requests failed as administrator, 2 of 41 without; with or without a window
      made little difference (17 of 27 and 5 of 14); a typed PIN worked when a face had just failed. Others report the same with a face only:
      KeePassWinHello (issue 120; pull request 159, unreviewed) and Bitwarden (pull request 14953) say Windows refuses a face's
      answer when "Credential Dialog Xaml Host" isn't in front while the camera looks. It fits: another process opens it,
      and Windows limits who may take the front from an administrator's window; Shift and the tray icon move the input
      elsewhere. Not proven here before the owner's tries: the log didn't say which window was in front.
    - Measured with two real windows of our own (not as administrator): another program's window did open behind ours,
      `SetForegroundWindow` from PhonyScreen brought it forward, and nothing our window does took the front back (pygame's
      `set_mode` as the first picture comes, on top on and off, a move, a show from the tray).
    - **The owner's tries with the dialog brought forward (2026-12-23, as administrator, a face only):** the log has 9
      requests, the start and 8 returns from the tray: 9 verified, none failed (before: 22 of 41 failed). In all 9 the dialog
      opened behind our window, was in front after 0.1 s, and was in front as the answer came. Likely the cause, not proven:
      the older log lines don't say what was in front when an answer failed.
    - **But our window then went behind another one.** Windows' dialog switches its owner (our window) off. Rebuilt with real
      windows of three programs: when the dialog goes while the owner is still off, Windows puts the next window in front;
      with the owner on again, the owner. Switched on as the answer comes was too late: in the owner's 4 tries Windows had
      closed the dialog by then, another window came up and PhonyScreen followed ~0.1 s later (at the start not at all: a
      Command Prompt's front can't be taken back). So our window goes on again while the dialog is still in front, and
      reacts to nothing until it's gone (`winwindow.HELD`: a click or touch isn't an activation, the viewer drops input).
      Measured with real windows, the order every ~2 ms and Windows' own reports of the window in front: before, another
      window above ours for 130-165 ms; now never, the front goes from the dialog straight to ours, in 14 cases (both kinds
      of prompt, on top on and off, closing before and after the answer, Cancel, a lost answer, the dialog's program killed,
      a real click on our window meanwhile). Not as administrator. If Windows still picks another window, `take_front` gets it back
      (a plain `SetForegroundWindow` is refused then; the input queues joined for that moment work). Neither if the user
      went to another window: it keeps the front. As administrator the dialog used to stay behind ours, so ours never lost
      the front; that's why it showed only now.

## v0.4 research (2026-12-10)

Desk research and a read-only look at the owner's PC. Nothing has been tried on the phone yet; the
experiments at the end of each part need the owner's OK first.

### Notifications and calls over Bluetooth (ANCS)

**What ANCS is.** A GATT service on the iPhone (Apple's spec), UUID `7905F431-B5CE-4E99-A40F-4B1E122D00D0`,
with Notification Source `9FBF120D-6301-42D9-8C58-25E699A21DBD` (notify: added / modified / removed, category,
flags, a 32-bit UID), Control Point `69D1D8F3-45E1-49A8-9821-9BBDFDAAD9D9` (write: ask for a notification's
app, title, message, date; Perform Notification Action) and Data Source `22EAC6E9-24D6-4BB5-BE44-B36ACE7C7BFB`
(notify: the answers). Incoming call = category 1, missed call = 2. Perform Notification Action with ActionID 0
(positive) answers an incoming call, 1 (negative) declines it. It needs an encrypted, bonded LE link; the iPhone
asks "Allow notifications?" once, and each paired device has a "Share System Notifications" switch
(Settings › Bluetooth › (i)). There is no reply action: ANCS is read-only apart from positive / negative.

**It is done on Windows already.** Several MIT-licensed apps show iPhone notifications on Windows over ANCS with
no app on the phone and no Phone Link: [chime](https://github.com/Sadique523/chime) (C#, toasts with
Accept / Decline for calls), [island-bridge](https://github.com/1Filipek2/island-bridge) (C#),
[tug](https://github.com/Davenee12/tug) (Rust) and [iphone-companion](https://github.com/312arjun/iphone-companion)
(Python with bleak, the WinRT GATT client; also Apple Media Service for now playing). Two ways to get the link:

- **Central** (iphone-companion): the iPhone is paired in Windows Settings › Bluetooth › Add device (code on both,
  Allow on the phone), then the app opens the phone's GATT services through WinRT. Python can do this with bleak
  or the `winrt-*` packages: a new dependency for PhonyScreen, no native code.
- **Peripheral** (chime, tug; also how Apple describes it): the PC advertises a service solicitation for the ANCS
  UUID and the iPhone connects to it. Windows' `BluetoothLEAdvertisementPublisher` lists the 128-bit solicitation
  section (0x15) among those an app may set. A write-up on Linux found iOS also wanted a HID service and an
  appearance in the advertisement before it listed the device.

Gotchas these projects report: subscribe only after the phone's Allow (earlier subscriptions stay silent); nothing
connects after an iPhone restart until it has been unlocked once (not so on the owner's iPhone, 2026-12-11: notifications
came ~40 s after a restart, still locked); a Focus silences a call completely (no ANCS
event); the app in the foreground on the phone posts nothing; message text needs Show Previews = Always; a new LE
pairing once changed an existing headset's link key on Linux. iOS 26.3 added "Notification Forwarding" to one
third-party accessory at a time, in the EU only; whether it changes ANCS there is unknown.

**The owner's PC today** (read-only check of Windows' device list and processes, phone not contacted): the iPhone is
already paired with this PC over Bluetooth Classic and LE ("Cem's iPhone", AVRCP, Phonebook Access), and Phone
Link 1.26102 is installed and running (`PhoneExperienceHost`, `CrossDeviceService`). So Phone Link likely shows
the iPhone's notifications and calls here already.

**Next to Phone Link: it works** (tested 2026-12-10 on the owner's PC with bleak's WinRT packages in a scratch
venv, Phone Link running and connected; the iPhone was already paired, no prompt on the phone). The paired iPhone
lists ANCS (also AMS `89D3502B-...`, Battery, Current Time, Device Information); `open_async(SharedReadAndWrite)`
returned Success, the three characteristics read back (Control Point write, the two sources notify), and
subscribing to both sources succeeded. In 30 s nothing arrived, not even the notifications already on the phone:
iOS sends those (flag PreExisting) when the first client turns them on, and Phone Link already had. A 5-minute run caught no
new notification either, and at its end Windows said the service object was closed: Windows drops an idle LE link
unless an app sets `GattSession.MaintainConnection` (the script does now). The call test
below showed that new notifications do arrive next to Phone Link.
So PhonyScreen and Phone Link can both read ANCS; both would toast every notification, so users who switch should
turn Phone Link's notifications off or unpair it (the owner prefers PhonyScreen and is ready to unpair Phone Link,
2026-12-10).

**Calls.** Answer / Decline and the caller's name over ANCS: yes (tested, below). The call's sound stays on the
phone (or its AirPods): ANCS only signals, and the mirrored sound has no call audio (iOS leaves it out, see
CLAUDE.md). Talking through the PC needs Hands-Free (HFP), which Windows gives apps only through
`PhoneLineTransportDevice` (Windows.ApplicationModel.Calls): package identity (an MSIX or a sparse package; signed),
the restricted capability `phoneLineTransportManagement`, reportedly a Limited Access Feature unlock, and only one
app holds the role (Phone Link today: `DeniedBySystem` for others). Reports are poor: a packaged app on build 26300
(the owner's build) saw `RegisterApp` do nothing (Microsoft Q&A, 2026-10, no answer); open-source MyPhone reports it
"somewhat" working and buggy (2026-04); none for iPhones. Microsoft also confirmed that the December 2026 update
KB5135566 can break hands-free calling, Phone Link included. Verdict: call sound on the PC is out of reach for now;
Answer / Decline + caller name are in reach.

**What it adds.** With the window open the notifications are on the mirrored phone already; ANCS matters while
PhonyScreen is hidden in the tray (owner, 2026-12-10: notifications must show there, also with "Pause while hidden"
on), minimized, or the tunnel is down. Bluetooth is separate from the tunnel, so the pause doesn't touch it.
Answer / Decline work without unlocking the phone.

**Call test, 2026-12-10** (the owner called their iPhone from another phone; the script acted only on calls whose
caller title matched that caller's name, ignoring case and accents, and printed no other titles; Phone Link
connected the whole time):

- Each call arrived as Added / IncomingCall (flags Important, Positive, Negative) within the first ring. Asking the
  Control Point for its attributes gave App Identifier `com.apple.mobilephone` and the caller's contact name in
  ~0.1 s.
- **Decline**: Perform Notification Action, ActionID 1 (negative), 4 s in: write Success, the call ended at once and
  turned into a missed call (Removed IncomingCall, then the MissedCall notifications rebuilt).
- **Answer**: ActionID 0 (positive), 4 s in: write Success, the call was picked up on the iPhone. iOS then posted a
  notification of category **12** (not in Apple's spec, which stops at 11) with flags Important + Negative for the
  ongoing call, removed when the call ended 10 s later: an "active call" item whose negative action is likely
  Hang Up (not tried).
- Other notifications arrived too (one Social item, counted only), so a new notification reaches a second ANCS
  client while Phone Link is subscribed.
- The Data Source is shared: Phone Link's attribute requests (for the missed calls) came back to our client as well,
  and the first version of the script lost its place in them. Match replies to one's own requests by
  `[0][UID][first attribute ID]` and drop the rest.
- Missed calls come as a burst of Removed / Added MissedCall items (iOS rebuilds the list; the old UIDs go away):
  show only the newest, keyed by UID.

### Dim the phone's screen with a Shortcut

Known (CLAUDE.md): HID brightness keys do nothing; the level reads back through the diagnostics relay
(`AppleARMBacklight` › `IODisplayParameters`, ~170 ms), so a change can be checked.

**The Shortcut.** Shortcuts has a Set Brightness action (0-100 %). A shortcut runs from a URL:
`shortcuts://run-shortcut?name=<name>&input=text&text=<value>`, or the `shortcuts://x-callback-url/run-shortcut`
form with `x-success` to return somewhere afterwards. One shortcut the owner makes once ("PhonyScreen Brightness":
Get Numbers from Input → Set Brightness) can both dim and restore.

**Opening the URL from the PC.** CoreDevice's `launchapplication` request takes a `payloadURL` inside `options`,
shaped `{"relative": "<url>"}`: the field `xcrun devicectl device process launch --payload-url` fills. Another
project (DIYgod/pinky PR #3, 2026-11) opened https links in Safari on iOS 27 this way; the same URL as
`__PayloadURL` in `platformSpecificOptions` was ignored. pymobiledevice3 11.61.1's
`AppServiceService.launch_application` doesn't send the field, but its `invoke` can send the request as is (no
change to the pinned package).

**Tested on the phone 2026-12-10** (iPhone 17, iOS 27.2.1, in-process Wi-Fi tunnel, phone unlocked, screenshots
through DVT): Shortcuts launched with `payloadURL` = `shortcuts://run-shortcut?name=PhonyScreen%20Probe%20Missing`
came to the front with its own message "Could not find the shortcut "PhonyScreen Probe Missing"", so the URL
reaches the app and `run-shortcut` is parsed, with nothing touched on the phone (launch 0.23 s). Settings ignores
`App-prefs:` URLs this way: `App-prefs:General&path=About`, `App-prefs:DISPLAY` and a fresh launch all reopened its
last page. Brightness before: `brightness` 20420 / 65536, `rawBrightness` 311.

**How it would work.** On connect: read the level, run the shortcut with the minimum, read again to confirm. On
disconnect or close: run it with the saved level. If PhonyScreen dies, the next start restores it (level saved in
config). To check on the phone: the Shortcuts app comes to the front for a moment (visible in the mirror; return
with `x-success` or Home), whether a locked phone asks to unlock first, and whether Auto-Brightness moves the level
back (Shortcuts has no Auto-Brightness action as far as found; the owner said the video doesn't depend on
brightness).

**Fallbacks** (not needed now that `payloadURL` works): Spotlight (F8, type the shortcut's name, Enter) with the
keys PhonyScreen already sends; or a Personal Automation "When <app> is opened → Set Brightness", with PhonyScreen
opening that app through CoreDevice. Not pursued: Reduce White Point through the Accessibility Shortcut
(side-button presses; five presses start Emergency SOS).

**Next on the phone:** the owner makes the shortcut once; PhonyScreen opens
`shortcuts://run-shortcut?name=PhonyScreen%20Brightness&input=text&text=5`, reads the level before and after, then
restores it. Then: a locked phone, Auto-Brightness on, and getting back to the app that was open. Setup could offer
the shortcut as an iCloud link (`shortcuts://import-shortcut`, the owner taps Add) instead of building it by hand.

## Ideas not yet tested

- Multi-touch (pinch, two-finger gestures) from Windows touchscreens
- Audio (AAC-ELD; needs a non-macOS decoder)
- Drawing a passcode keypad overlay at the blanked keypad's positions
- Android support by bundling scrcpy
