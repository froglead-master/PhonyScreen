# PhonyScreen roadmap

The owner's plan, agreed on 2026-12-01. Milestones are worked on **in order**. Keep this file
up to date: tick items as they land, note changes of plan with the date, and link the PR.

## How each milestone runs

1. Its own branch from `main` and its own pull request.
2. Tested on the owner's iPhone with **safe actions only** (no purchases, messages, deletions,
   settings changes or anything else that can't be undone on the phone).
3. CI green (the `windows` check; auto-merge waits for it). A PR that changes the app merges only once it has been
   looked at, one at a time (docs/GITHUB.md, "When a PR merges").
4. The owner says OK before the next milestone starts.

Status: ✅ done · 🔨 in progress · ⏳ next · 💤 later

## Versions ahead

Planned 2026-12-18 (owner). A minor version ships a milestone; a patch carries its follow-ups. 0.9.0 split in two, with
dates, on 2026-12-22 (owner); new dates, and the other cards back in 0.9.0, on 2026-12-23 (owner). 0.9.0 came earlier than
planned (owner 2026-12-24). A small 0.9.1 in between, and what was 0.9.1 is 0.9.2 since 2026-12-25 (owner). 0.9.2 with a shorter
list, and 0.9.3 "Files" with the rest, since 2027-01-02 (owner).

| Version | What |
| --- | --- |
| 0.8.0 | 10b, controls polish and the Apple HIG check (released 2026-12-19) |
| 0.8.1 | 10d: steadier motion (the picture buffer), the mouse wheel, Settings no longer costing frames, a clear message when PhonyScreen's own files are damaged (released 2026-12-20) |
| 0.8.2 | 10f: the setup checks for files in use and closes only PhonyScreen, presses on PhonyScreen's own UI stay with it, big files over Wi-Fi, the tunnel helper's step logging, the flaky tests (released 2026-12-22) |
| 0.8.3 | 10i: clicks that answered or declined a call by accident, "Sound on this PC" starting and stopping the sound at once, the "⋯" menu cut off on a sideways phone; more than 60 fps and another picture size looked into (not possible with what we know) (released 2026-12-22) |
| 0.9.0 | 10g, the bar redesigned (Rotate and volume on it); 10e, its volume button; from 10c the new notification and call cards, "Couldn't reconnect", the QR card, the other cards (passcode, tips, toasts with the recording's Stop button, setup's buttons) and Windows' own notifications as a choice; from 10h the setup's quiet tries, "Use only the USB cable" (the first part of #282), the sharp iPhone frame and sharper sizes. Also a recording that starts with a still screen (10i) and dragged app icons (#371). Alongside it, with no app version: 11 public page (14, the froglead.com download page, is live) (released 2026-12-25) |
| 0.9.1 (28 or 29 December 2026) | Setup shows the real error, and nothing else (10j) (version bump 2026-12-25; tagged after the hand pass) |
| 0.9.2 (12 January 2027) | What 0.9.1 left (10j, [the list](#the-list-until-12-january)): a second start shows the open window, shortcuts that always work, calls as Windows' notifications, a VPN that blocks the connection is named, a silent setup that never waits, Photos with Favorites and Videos tabs, small fixes. Copying from a card (10c) if there's time. Last new code on 9 January, the hand pass on the 10th and 11th |
| 0.9.3, "Files" (no date yet) | Big files sent in pieces, files both ways, dragging the window's edges (Auto), the second part of the Wi-Fi switch, the same corners for the cards and Settings (10h), apps that notify twice (10j) |
| 0.10.0 (2 February 2027) | 12, accessibility and languages (an older note had it as 0.8.0) |
| none yet | 13, agent mode: a decision after 0.10; 16, a final optimization pass |

**How 0.9.0 was built** (the plan of 2026-12-22 and what became of it; all of it is merged):

- **The order (owner 2026-12-22), one behaviour PR at a time;** each waits until the owner has tried it:

  1. The small setup PR (10h's first item): quiet tries after "Try again" too, and CI's update test from the newest
     published release (0.8.3) beside the one from 0.8.1.
  2. The bar (10g). Volume's place is kept in the layout, the button comes with step 3. Its phone check also measures a
     recording of a still screen, from Ctrl + 9 and from the menu (10i's last item): findings only.
  3. The Volume button (10e), on the full-size bar and in mini mode, mockups of its slider first. In the same PR: "Mute
     iPhone speaker" no longer counts as input to the iPhone (10i's watch list), with a test.
  4. The notification and call cards (10c, item 1): two PRs, the look with the calls, then the keyboard. **Two small PRs come
     between them** (owner 2026-12-23), each on its own, auto-merge off:
     - **Switching windows isn't input to the iPhone.** Losing the focus goes through `LeanMirror.post_input` ("focus_lost"), so
       `still_screen` takes it for input the iPhone never answered, and the watchdog restarts the picture ~6 s later, with
       iOS's banner. The same goes for sending Windows' clipboard to the iPhone ("clip_to_phone", "clip_image_to_phone"),
       which happens as the window gets the focus back. Fix them as "Mute iPhone speaker" was (10e), with a test that fails
       before. **Built 2026-12-23** (branch `focus-not-input`): `post_input` itself leaves the three out (`NOT_INPUT`), so
       every place that sends them is covered; a test for each failed before, and touches, keys and buttons still count.
       Merged (#347), tried by the owner: no restarts, in the log neither.
       Seen in the owner's log on 2026-12-23: Windows Hello's prompt took the focus, and 7 s after the last picture
       it restarted. Since 20 December 15 series of "no video" restarts: 1 surely after only a loss of focus, at most 5
       (the log doesn't note a loss of focus by itself, nor touches).
     - **Windows Hello asks again by itself after `0x80098044`:** once, with the prompt that has no window; if that fails too, the
       iPhone stays covered with "Click to try again." Never more than one retry, none after a No or a cancel, none while
       the window is hidden, no second dialog over one that may still be on screen; nothing shows the iPhone without a yes.
       **Built 2026-12-23** (branch `hello-retry`): PhonyScreen looks for Windows' dialog itself ("Credential Dialog Xaml
       Host", the name in Windows' own dialog module) and asks again only once it saw it and saw it close, within 2 s.
       Never seen counts as still open. Of the second prompt's answers only a yes does anything: an error, or "not set up",
       isn't counted toward the older rules that show the iPhone without Hello (those stay: owner). Checked on the owner's
       PC: the dialog has that name, was found as it opened and gone as Windows took the yes.
       Measured from the owner's log (20-23 December): 2 of 41 prompts of the installed app failed, 10 of 15 started from
       source with administrator rights (why isn't known: they differ in both); the prompt without a window failed 1 of 4.
     - **One note of what's on the iPhone's clipboard** (#349, found by the owner while trying #347; before the cards' keyboard
       too): PhonyScreen remembered the last text and the last picture it sent, each on its own, so the same text again after
       a picture was skipped and the picture pasted. The same mistake, each with a test that failed first: the same picture
       after a text; the same text after a dropped file or a copy on the iPhone; after typing ç over a picture; after a
       reconnect; a copy that failed (never tried again); and from the iPhone: the same text after a picture, a picture or
       text that had come from the PC, the first copy after a reconnect. **Built 2026-12-23** (branch `clipboard-note`,
       `clipnote.py`): a copy is skipped only if the iPhone is known to hold exactly that. After a reconnect an old copy is
       offered again, but never over something copied on the iPhone meanwhile. Unchanged: nothing from the iPhone goes back
       to it, the Snipping Tool's double update is sent once, private copies never go there.
       The owner's try (2026-12-23): all good but one, a picture copied once, ç typed, Ctrl+V: the ç again, as a picture can't
       be put back. The first test had copied the picture a second time. Now Ctrl+V sends the PC's copy again if a typed
       letter replaced it (also a text, within the 1.5 s before it's put back), never over something from the iPhone.
       Tried again by the owner: works. **Not covered, and fine so (owner):** with a dropped file or the iPhone's own picture
       on its clipboard before the ç, Ctrl+V still pastes the ç.
  5. "Couldn't reconnect" (10c, item 4).
     With it, as its own commit (owner 2026-12-23, #350): **a reconnect during a pause leaves "Starting video…" up.** The
     new connection starts no stream while paused (`_first_streams`), so it has no picture, and "Paused" is only drawn
     over one (`resting` in the viewer): the connecting screen stays until a click. In 0.7.3 to 0.8.3. In the same commit:
     - Not used for a while: "Paused. Not used for a while. Click to resume." with no picture under it.
     - The iPhone's camera on: its own text too, not "Starting video…".
     - Windows Hello: when the iPhone should be covered, its screen wins over the connecting screen, also after a
       reconnect and before the first picture.
     - Tests that fail first: each of these after the connection drops and comes back, the pause in the tray as well, and
       with Windows Hello on no picture or text from the iPhone before a yes.
     - **Built 2026-12-23** (branch `couldnt-reconnect`): seven of its ten tests failed before. The tray's pause never got
       stuck. "Couldn't connect" still shows under Windows Hello, for its buttons: nothing on it is the iPhone's. The tray
       icon said "Connecting…" during such a pause too; now it says paused.
     And as another commit (owner 2026-12-23): **the log says why notifications didn't connect.** `ancs.find_phone` drops
     the answer's status, so "didn't answer" and "answered without offering notifications" give one line. Only the text of
     its last `NotReady` changes, for each paired device by kind ("iPhone" / "other device", never a name or address):
     "no paired device offers ANCS (iPhone: didn't answer)" / "(iPhone: answered without it)" / "answered with an error" /
     "Windows refused access" / "couldn't be opened". The status, the texts in Settings and how it connects stay as they are.
     - **To watch** (owner 2026-12-23; how it connects stays as it is for now): notifications failed on every try for 38
       minutes (13:46 to 14:24), while the iPhone was reachable over Wi-Fi and Windows showed its Bluetooth as connected. One
       turn of the iPhone's Bluetooth off and on in its Settings brought them back on the next try, PhonyScreen still
       running. The PC had woken from sleep 27 s before that start; another start 40 s after waking connected in a second, so
       sleep alone doesn't explain it. The only start of its kind in the log since 20 December: the new line will say which
       of the two it is next time. In USING.md: what to do when Settings › Notifications doesn't say "Connected".
  6. The other cards (10c, item 6; from 0.9.1, owner 2026-12-23), in three PRs: (a) the toasts and the recording sign's Stop
     button; (b) the passcode card and the tips; (c) setup's buttons.
  7. The Wi-Fi mirroring switch (10h, #282): PhonyScreen's own switch.
     **If it gets tight** (owner 2026-12-23): it moves to 0.9.1 if "Couldn't reconnect" and the other cards (a) and (b) aren't
     merged by the evening of 26 December; then setup's buttons. No test and no part of the hand pass is ever skipped for
     the date; the owner hears early if it's coming.
     **Then three more, from 0.9.1** (owner 2026-12-23), in this order, one PR each, each tried by the owner before it merges:
     - The iPhone's frame drawn sharply at every Windows scale (10h): pictures of today and new first.
     - Sizes "Auto" and "Actual" (10h): findings first, nothing built before the owner has decided. If dragging the edges is
       too risky for the date, what can go in without it.
     - Windows' own notifications as a choice (10c, item 3): what's unknown is tried in Windows first.
     **Cutoff:** whatever of the three isn't merged by the evening of 26 December goes back to 0.9.1, Windows' notifications
     first. **All three were merged on 24 December** (Actual and the sizes in between sharper; dragging the edges with Auto is 0.9.3).
  8. The QR card (10c, item 5): last of all, whatever happens with those three. Its try can come in between.
  9. **The release: new pictures first** (owner 2026-12-23). The guide's and the README's pictures (`docs/img/`: they still
     show 0.8.3's bar) and the clip are redone once, in one docs PR, after the frame and the sizes are merged or moved back,
     so they show the final look. Right before the version bump.
  10. **0.9.0's hand pass gets a real second call** (owner 2026-12-23, #338: so far only simulated): a second call during the
     first, each with its own card, and ending one leaves the other. Without a third phone, a WhatsApp or FaceTime call
     from another device during a normal call may do.
  11. **And Do Not Disturb on the installed build** (owner 2026-12-23, #344): turned on in Windows, one message shows no card
      (only Windows' list) and one call shows its card. Until then only the build from source has asked Windows the new
      question. An installed app that couldn't ask it would only say so in the log ("Windows doesn't say whether Do Not
      Disturb is on"), and the cards would show again.
  12. **And three more on the installed build** (owner 2026-12-23; so far only simulated, or from source):
      - The iPhone's Wi-Fi switched off for real in its Settings, then "Open setup", then Wi-Fi back on: the old PhonyScreen
        ends and the picture returns.
      - A real folder dropped from Explorer: the message says to drop files.
      - **10 Windows Hello requests, the failures counted.** From source Windows failed 4 of 7 on 23 December, in the
        installed app 2 of 41 before. **2 or more of 10: the owner sees it before the tag.** The log now has one line per
        answer with why it was asked (start, back from the tray, click, automatic retry), whether PhonyScreen was in front
        and whether it ran as administrator.

- **Run the whole suite in one go before a PR** (~7 minutes). In parts it missed a clash between two test files that CI
  then found (#328: `test_pill_catch.py` looks through memory for the window's only `BarState`), and parts can fail for
  their order alone (a test before `test_no_sound_device.py` that leaves pygame's sound on).
- **Phone checks:** the scripts are outside the repo, in a folder `phonyscreen-tests` (its README says how; most
  have `--dry`, a made-up iPhone). A made-up iPhone isn't the real one: it "found" a failing recording that the owner's
  iPhone didn't show.

---

## 1. Gesture follow-up ✅

Done 2026-12-01 in [PR #3](https://github.com/froglead-master/PhonyScreen/pull/3), CI green on `main`.

- [x] Drags that start on the frame below the screen are pure system gestures: no touches reach
  the phone, quick = Home, hold = App Switcher (`SystemSwipe`, `tc.HomeSwipe`).
- [x] Two-finger touchpad swipe up in the Home zone (bottom frame + bottom 8 % of the screen) =
  Home; rest, then lift = App Switcher; a third finger cancels.
- [x] Measured on the phone (0 touch reports, no page motion for all six cases) and confirmed by
  the owner with their own touchpad and touchscreen.

## 2. v0.1.0: design pass and first release ✅

Branch `v0.1.0-design`. Mockups: https://claude.ai/artifact/SrJNJWZtp8qEVKhtw4nMYj (private to the owner).

- [x] **Mockups first, the owner picks** (2026-12-01): Bar B, Settings B, Setup B, Sizes C with
  B's presets in Settings. Theme: dark only (the phone frame is dark like a real phone; one look
  to build and test).
- [x] **Bar: pill above the phone** (Bar A; the side rail from PR #5 looked odd to the owner, so it
  was replaced on 2026-12-01). Always visible: Home, App Switcher, settings, "⋯", minimize, close
  (the resize grip came off on 2026-12-01). "⋯" menu: screenshot, record, rotate. Passcode keypad button only while
  the phone is locked. No battery indicator (the iPhone's own status bar shows it). (Hover-only
  bars are out: touchscreens can't hover.)
- [x] **Pulled forward from v0.2**: screenshot (saved + copied to the clipboard) and screen
  recording with sound, in the "⋯" menu. The battery is read too; it shows only in Settings >
  Connection.
- [x] **Settings: side panel** with categories, the gestures cheat sheet and the connection
  status. The window with the panel open must fit a 13-14" laptop screen at 125-150 % scaling.
- [x] **Setup: checklist window** that ticks steps off as they are detected. Includes the Windows
  admin-rights step (one line on why) and says Developer Mode can be turned off again later.
- [x] **Sizes**: Small / Medium / Large / Actual size and Sharp ½ / ⅓ / ¼ presets in Settings
  (sharp = exact fractions of the phone's pixels after Windows scaling; greyed out when they don't
  fit). The free-resize grip was removed on 2026-12-01 and the Ctrl + / Ctrl − shortcuts on 2026-12-02 (owner).
  Resizing must not restart the video stream (each restart shows iOS's "viewed remotely" banner).
- [x] **Minimize animation** like macOS: the window scales into its taskbar icon with a slight
  fade (~250 ms) and back on restore; any monitor, taskbar on any side; no stream restart. Also
  Genie, Windows' own animation (it can be switched on for our frameless window) and Off, in
  Settings > Window. Default: Scale (owner's lean; to be confirmed after the recordings).
- [x] **Real iPhone shapes**: aspect ratio from the stream; corner radius per model from what iOS
  reports (`_displayCornerRadius`, models.py); the owner's iPhone 17 measured on the phone: 61.9 pt
  (table: 62 pt; docs/FINDINGS.md #12).
- [x] Phone-tested by Claude (2026-12-01, iPhone 17, iOS 27.2.1, USB, in-process tunnel): battery,
  full-resolution screenshot, 4.5 s recording with sound, panel open / close, grip resize with a
  snap and no stream restart. Owner's own try still to come.
- [x] README refresh (rail, settings, setup checklist, screenshots / recording, sizes).
- [x] **In-app updates** (2026-12-02, so v0.1.0 users can update with one click): Settings › About
  (version, Check for updates, check automatically about once a day, on by default), a small notice
  with Install / Later, signed releases (Ed25519, key in a GitHub secret, docs/RELEASING.md), the
  previous version kept and put back if the new one doesn't start. Tested end to end with real
  builds and a local fake GitHub. [PR #21](https://github.com/froglead-master/PhonyScreen/pull/21).
- [x] **Every window per-monitor DPI aware** (2026-12-02): the setup window is sharp at 150 % and
  every window redraws at a new monitor's scaling. [PR #20](https://github.com/froglead-master/PhonyScreen/pull/20).
- [x] README screenshots of the real window (2026-12-02, [PR #25](https://github.com/froglead-master/PhonyScreen/pull/25)):
  main window, ⋯ menu and settings panel on the owner's display at 150 % (phone on Settings ›
  General), and the setup checklist's "All set" screen.
- [x] A real move between two monitors with different scaling: confirmed by the owner on
  2026-12-02 (moved while running, no issues).
- [x] A real phone call while sound plays in PhonyScreen: the iPhone must unmute when its mirrored
  sound goes quiet, so the caller can be heard on the phone (the call fix,
  [PR #8](https://github.com/froglead-master/PhonyScreen/pull/8) /
  [PR #11](https://github.com/froglead-master/PhonyScreen/pull/11)). Confirmed by the owner in a
  real call on 2026-12-08 (after the v0.1.0 release).
- [x] Theme decided: dark only for v0.1.0 (owner, 2026-12-02; the 2026-12-01 pick stands).
- [x] Owner confirmed stability → tagged `v0.1.0` on 2026-12-07: the
  [release](https://github.com/froglead-master/PhonyScreen/releases/tag/v0.1.0) was published by CI,
  signed with the release key made on 2026-12-07
  ([PR #27](https://github.com/froglead-master/PhonyScreen/pull/27); the first key was never backed
  up and never used).
- [x] A first real update v0.1.0 → v0.1.1 from GitHub: v0.1.1 released on 2026-12-09
  ([PR #33](https://github.com/froglead-master/PhonyScreen/pull/33), signed and published by CI);
  the owner updated from v0.1.0 in the app (Settings › About) and it restarted as 0.1.1.
- The froglead.com download page moved to milestone 7 (owner, 2026-12-09).

## 3. v0.2: everyday tools ✅

- Screenshot, screen recording and battery moved to v0.1.0 (the rail shows them).
- [x] Mini mode (2026-12-09, owner's pick: small and fully usable): "⋯" > Mini mode or F7, a slim pill (Home,
  [keypad], back to full size, close), always on top, its size in Settings > Window (25-60 % of the screen,
  default 40 %), snaps to the nearest corner (setting, on by default), each mode keeps its own place.
  PRs [#40](https://github.com/froglead-master/PhonyScreen/pull/40), [#41](https://github.com/froglead-master/PhonyScreen/pull/41)
  ("Keep on top" never worked before), [#42](https://github.com/froglead-master/PhonyScreen/pull/42),
  [#43](https://github.com/froglead-master/PhonyScreen/pull/43), [#44](https://github.com/froglead-master/PhonyScreen/pull/44).
  Confirmed by the owner on their desktop.
- [x] Tray icon (Show / Hide, Mini mode, Quit), a global show / hide hotkey (Win + Shift + I), the close
  button hides to the tray (setting), and Settings > Window > Start when you log in (a scheduled task with
  highest privileges, only for an install under Program Files; off by default). 2026-12-09, PRs
  [#46](https://github.com/froglead-master/PhonyScreen/pull/46), [#47](https://github.com/froglead-master/PhonyScreen/pull/47).
  Start at login is not yet tried on a real install.
- [x] Minimize animation (owner 2026-12-10): only Scale and Genie (Windows' own looked like Scale, Off looked
  odd), and it flies into the taskbar button again: it had been finding PhonyScreen's own tray icon next to the
  clock (same picture).
- [x] Phone sizes in one row, smallest to largest (owner 2026-12-10: the Sharp row overlapped Small / Medium /
  Large and was out of order): Small / Medium / Large take a sharp size (½ ⅓ ¼ of the phone's pixels) when one
  is close, then Actual size.
- [x] Settings › Touch made simpler (owner 2026-12-10): the speed sliders read Slower … Faster with a tick at
  normal and say "Normal" or "0.8×" instead of a percentage; the gesture and key lists moved to a Shortcuts page.
- [x] The iPhone's camera is usable within 1-2 s of opening while connected (it stayed black ~10 s): the pause tells
  the phone the streams are over (owner 2026-12-10, phone-tested with the owner watching; docs/FINDINGS.md #24).
- [x] Animations reworked (owner 2026-12-10): the minimize button uses Windows' own animation (no setting); Scale /
  Genie play when the close button hides PhonyScreen in the tray, into the tray icon (Windows gives its position),
  off by default. Confirmed by the owner on v0.2.3 (2026-12-10): Windows' minimize works great, Scale and Genie
  work; making them nicer is in the polish pass.
- [x] Settings tidied (owner 2026-12-10): the pill bar stays dark in the light theme, Show stats moved to About,
  shorter hints (the Pause one was wrong: the camera works while connected anyway).
- [x] Size presets, mini mode and Rotate change size smoothly (owner 2026-12-10): a 260 ms ease-out morph with a
  cross-fade, 45-58 fps on the owner's PC. Confirmed by the owner on v0.2.3 (2026-12-10): it resizes smoothly;
  more organic is in the polish pass.
- [x] Fixes before v0.3 (owner 2026-12-10): the two speed sliders line up at Normal (normal is the middle of every
  speed slider now); Settings › Shortcuts has a section each for mouse, touchpad, touchscreen and keyboard, with a
  small picture per gesture and the keys as keycaps; the tray animation choice shows only while the close button
  hides PhonyScreen in the tray; a click on the tray icon hides a window that was in front and brings one behind
  others forward, with no tray animation while it is on screen (it played on every click: the click gives the
  taskbar the foreground, so the window looked hidden); showing it again after "Pause while hidden" no longer ends
  in a stream restart (the resume task was garbage-collected mid-way, "Task was destroyed but it is pending!", and
  the watchdog restarted 6 s later; it counted in Settings › Connection).
- [x] Settings › Shortcuts by action (owner 2026-12-10): each action (Tap, Scroll, Home, App Switcher, Back, Zoom, Lock,
  Copy) with its key and a row of big pictures, one per way of doing it with the mouse, the touchpad or the
  touchscreen, their words on hover; chips at the top pick which inputs to show, by default the ones the PC has
  (checked once per run). Home also by a two-finger click on the touchpad (Windows makes it a right-click).
- [x] Optional: pause the picture and sound while PhonyScreen is hidden in the tray, keeping the connection
  (Settings > Window, off by default; owner 2026-12-09). Unit-tested; not yet tried on the phone.
- [x] Keys for the phone (2026-12-09): F8 Spotlight (Cmd+Space), F9 Siri, F10 the iPhone's own screenshot
  (Cmd+Shift+3), F11 / F12 volume down / up, and the keyboard's media keys (play/pause, next, previous)
  while the window is active; Lock was already F2. Listed in Settings > Shortcuts. All tested on the
  phone; a volume key isn't sent while PhonyScreen holds the iPhone muted (it would un-mute it,
  docs/FINDINGS.md #23). Real media keys on the owner's keyboard still to be tried.
- [x] Drop a file on the window → it goes on the phone's clipboard as what it is (text, picture, PDF
  or other file; several at once; up to 100 MB), with a note while it is sent and when it is there
  (2026-12-09). Paste it in Files (Ctrl+V in a folder) and share from there; WhatsApp's chat itself
  doesn't take a pasted PDF. Tested on the phone with PDF, Word, ZIP, JPEG, text, an unknown type and
  two files at once (docs/FEATURES.md). A drop from Explorer onto the window running as admin:
  confirmed by the owner (2026-12-09, a picture into a WhatsApp chat).
- [x] Light theme and following Windows' light and dark mode (owner 2026-12-09: both). Settings > Window >
  Theme: Auto (like Windows; the default), Dark, Light. The pill bar, its menu, the settings panel and the setup
  window follow it; the phone's frame and what is drawn over the phone's picture stay dark. Confirmed by
  the owner on the real window (2026-12-09); the first choice was renamed from "Like Windows" to "Auto".

## 4. v0.3: phone content on Windows ✅

Released as v0.3.0 on 2026-12-10 (PRs #76-#79).


- [x] Browse the phone's photos and videos and drag them to Windows (AFC / DCIM; an OLE drag
  source on Windows), [PR #76](https://github.com/froglead-master/PhonyScreen/pull/76). Owner's picks (2026-12-10): a Photos panel beside the
  phone, like Settings (mockup "A": https://claude.ai/artifact/DEkU9BuvrVFq6MESz8qyVF); HEIC photos are copied as
  JPG, with a setting to keep the originals. Built: a Photos button on the pill, the camera roll by month (All /
  Videos / Screenshots), Live Photos and edits shown once, thumbnails decoded on the PC (memory only), click /
  Ctrl / Shift / Ctrl+A to select, drag into any folder or app (Explorer copies straight from the phone with its
  own progress, in the background), Save to Pictures › iPhone. HEIC is decoded with the FFmpeg already in the app
  (no new library). Phone-tested 2026-12-10 with test screenshots only (list, thumbnails of every type, drag into
  Explorer, Save to Pictures; docs/FEATURES.md). Still to try: a drag from the installed (admin) window into
  Explorer, and the owner's own look.
- [x] QR code detection in the picture, with "Open link" / "Copy", [PR #77](https://github.com/froglead-master/PhonyScreen/pull/77).
  Owner's pick (2026-12-10): an automatic chip (Settings › General › QR codes, on by default). The newest frame's brightness plane at
  half size, zxing-cpp (Apache-2.0, 1.2 MB) on a worker twice a second while the picture changes (~5 ms with no
  code, ~40 ms with one); a chip under the code with its site (or the text / Wi-Fi name), Open link (http / https
  only, in the PC's browser), Copy, ×. Phone-tested 2026-12-10: a test QR picture pasted into Files was found in
  its thumbnail (7 ms), Copy put the link on Windows' clipboard, × closed the chip; the test picture was deleted.
- [x] Search and launch phone apps from Windows (installed app list + icons, DVT launch),
  [PR #79](https://github.com/froglead-master/PhonyScreen/pull/79). Owner's pick (2026-12-10):
  a search box over the phone. Built: Ctrl+Space (the owner's OK) or "⋯" > Open an app; the list from CoreDevice's
  app service (151 apps in 0.1-0.2 s on the owner's phone), icons from SpringBoard (memory only), matching that
  ignores case, accents and the Turkish dotted / dotless i, the last 5 opened first; Enter or a click opens the app
  with CoreDevice's launcher, which opens system apps too on iOS 27.2.1 (no DVT needed). Phone-tested 2026-12-10:
  "fıl" (Turkish keyboard) found Files with its icon, Enter opened it.
- [x] Bug (owner, 2026-12-10, v0.2.x): on the Turkish keyboard, "i" then "ş" or "ç" came out as "i iş" / "iiş" in search
  fields. Spotlight completes as you type ("i" -> "i[nstagram]") and the first Backspace of the word's re-paste only
  removed the completion. Fixed the same day (pulled forward from v0.3 by the owner): the word's start is selected with
  Shift+Left and pasted over; phone-tested in Spotlight, Settings' search and WhatsApp (docs/FINDINGS.md #25).
- [x] The previous version is removed after an update (owner, 2026-12-10, pulled forward from v0.3): once the new
  version has run fine for a minute, `PhonyScreen.previous` (~300 MB, kept for good before) and the update's state
  file are deleted; if PhonyScreen closes sooner, its next start does it. The new version does it, so it works for the update to the
  release that has it, and removes a `.previous` left by earlier updates.
- [x] Still open from the same request: a new download unzipped somewhere else leaves the older copy, its shortcuts
  and folder behind, [PR #78](https://github.com/froglead-master/PhonyScreen/pull/78). Owner's pick (2026-12-10): ask,
  then remove. Each start of the
  packaged app points the Start-menu and desktop shortcuts at itself (the start-at-login task already was) and, if
  an earlier copy is still on disk (the folders it has run from, or where the old shortcuts pointed), shows "An
  older PhonyScreen is in <folder>. Remove it? Your settings stay." with Remove / Keep (Keep is remembered). Only a
  folder that looks like a PhonyScreen build is ever removed, never this copy. Settings and logs in
  `%APPDATA%\PhonyScreen` stay. Checked: the real CI build folder is recognised (238 MB); not run as a second copy
  here (it would have re-pointed the owner's real desktop shortcut).
- Fix after v0.3.0 (owner, 2026-12-10, from reading the log): a fresh unzip of the same version in Downloads would have
  offered to remove the Program Files install. Now only a really older copy is offered (versions recorded by each start
  and written into the build), and a copy outside Program Files never offers the Program Files one. Released in v0.3.1
  ([PR #84](https://github.com/froglead-master/PhonyScreen/pull/84)).
- Delete in the Photos panel (owner 2026-12-10): skipped, by the owner's choice, because the only clean way (Windows'
  USB portable-device channel; permanent, not in Recently Deleted) doesn't work over Wi-Fi; removing the file over the
  app's own connection leaves Photos showing a photo with no original (tested on test screenshots; docs/FEATURES.md).
- Fix after v0.3.0 (owner, 2026-12-10): the Photos panel showed the Hidden album and Recently Deleted (their files stay
  in the camera roll folder). It now reads the Photos library's flags from its database on the phone (in memory, ~3 s
  over Wi-Fi) and shows what the Photos app shows: 3,203 items on the owner's phone, the same as Photos. Released in
  v0.3.1 ([PR #88](https://github.com/froglead-master/PhonyScreen/pull/88)).
- Still for the owner to try on v0.3.0: a drag from the installed (admin) window into Explorer, opening a real QR
  link, and the older-copy card with a new download.

## 5. v0.4: installer, iPhone notifications and calls on Windows ✅

Released as v0.4.0 on 2026-12-11 (PRs #87-#100).

Research done 2026-12-10 (docs/FINDINGS.md, "v0.4 research"), both items feasible on the owner's phone. Plan below
written 2026-12-10, waiting for the owner's picks; work starts after the v0.3 release. The installer and the
window without admin were added the same day (owner: an installer makes PhonyScreen easier to manage); they
come first, because they settle how notifications can show (Windows' own notifications from an app running as
admin were the main risk).

Owner's requirements (2026-12-10): PhonyScreen instead of Phone Link (ready to unpair it); calls are an important
part; notifications also while PhonyScreen is hidden in the tray, also with "Pause while hidden" on.

What the tests showed (next to Phone Link, over Bluetooth LE, no app on the phone): notifications arrive; an incoming
call shows its caller's name; Decline ends it, Answer picks it up on the iPhone; the ongoing call has a negative
action (likely Hang Up). The call's sound stays on the iPhone or its AirPods: talking through the PC (Bluetooth
Hands-Free) needs package identity, a restricted capability and the role Phone Link holds, and isn't in v0.4.

- [x] **Mockups first** (2026-12-10: https://claude.ai/artifact/PY1ZSAUMaxscdo2VzjSNvP). Where notifications and calls show:
  - A: Windows' own notifications (Action Center, Windows' Do Not Disturb, an incoming-call toast with Answer /
    Decline buttons). Needs the installer's Start-menu shortcut (it carries the AppUserModelID) and is simplest
    from a window running as the user (both below). Windows' look.
  - B: PhonyScreen's own cards in a screen corner (dark like the pill; a ringing card with the caller and Answer /
    Decline, then Hang Up while the call lasts). Full control of the look, works from any install;
    Do Not Disturb read from Windows (`SHQueryUserNotificationState`); not kept in the Action Center.
  - C: calls as B, other notifications as A.
  Also to pick: notifications while the window is open and in front (the mirror shows them already), message
  text on or off by default. The owner's call (2026-12-10): build all three, switchable under About › Developer
  ("Notifications look": Windows / Cards / Mixed, with Test notification / Test call), try each, then pick one.
- [x] **Cards, with a copy in Windows' list** (2026-12-10, PR #93). The owner tried the three looks and
  picked cards ("more unique"); the Windows and Mixed looks and the look switch are gone. A card goes away after a
  few seconds, so each notification (not calls) also goes into Windows' list (Win+N) as a silent copy: no banner of
  its own, no sound (`toasts.py`, `suppress_popup`), also while Windows' Do Not Disturb holds the card back. The copy
  leaves the list when the iPhone clears the notification or a card / the copy is clicked (opens PhonyScreen);
  closing the card leaves it. Settings › Notifications › Keep them in Windows' list (on). The cards moved to the
  top-right corner (macOS's place): Windows' own pop-ups come up bottom right, where they'd overlap; 64 px (x scaling)
  from the top, so a maximized window's minimize / maximize / close buttons stay visible. Confirmed by the owner
  (2026-12-10, window running as admin, Test notification): the card top right below the title-bar buttons, the
  copy in Win+N without a second pop-up, and a click on the copy brings PhonyScreen forward.
- [x] **Installer** (2026-12-10, PR #91; CI builds and smoke-tests it; the owner installed it on 2026-12-11, see "Window without admin").
  `installer/PhonyScreen.iss` (Inno Setup 6, on GitHub's Windows runners) builds `PhonyScreen-Setup.exe` from the
  PyInstaller folder; CI installs it silently, starts the installed exe, uninstalls and checks nothing is left.
  Minisign-signed like the zip, still not code-signed (SmartScreen's "More info → Run anyway" once). Per-machine
  into Program Files\PhonyScreen (fixed: start at login and the older-copies check rely on it), a Start-menu
  shortcut for all users (this user's zip-era shortcuts removed), an optional desktop shortcut, an entry in
  Settings › Apps. The uninstaller closes a running PhonyScreen (`PhonyScreen.exe close`, which unmutes the phone
  like a takeover), removes the firewall rule, the start-at-login task and the updater's leftovers, and asks
  whether to remove the settings (no by default; screenshots and recordings stay). `phonyscreen/install.py`:
  the installed copy = the folder the uninstall entry (HKLM) names.
  - Updates (decided in the PR): installed copies keep today's folder swap with its rollback (proven on real
    updates); the swap carries the setup's uninstaller files over and sets the version Settings › Apps shows.
    Running the setup for updates comes back with the window without admin, when updates need elevation anyway.
  - Moving today's users: v0.3's updater only knows the zip (`updater.ASSET`), so every release ships both. A zip
    copy (owner 2026-12-10: try it from the zip first, then install) works as before, offers to install once
    (a card like the older-copy one, after the first setup) and keeps "Install PhonyScreen" in Settings › About:
    the latest release's signed setup goes into an admin-only folder (`Program Files\PhonyScreen.setup`, found
    through HKLM, not environment variables) and runs with `/SILENT /LAUNCH=1`; PhonyScreen closes, the setup
    waits for its mutex, installs and starts the installed copy, which removes the zip folder (config
    `remove_after_install`, only if it `looks_like_app`) and the setup folder.
  - Left for later items: the AppUserModelID on the shortcut (with Windows' notifications, which need it; the
    exe has to set the same one), the firewall rule made at install and narrowed (with the window without admin).
- [x] **Bluetooth link, notifications and calls, all three looks** (2026-12-10, branch `v0.4-notifications`; one PR,
  since the owner tries them together; waiting for the owner's try with the phone). Moved before the window without
  admin so the looks can be tried sooner.
  - `phonyscreen/ancs.py`: `AncsLink` on its own thread and loop, from start to quit, separate from the tunnel and
    the tray pause; the paired device that offers ANCS (an iPhone first), `MaintainConnection`, the service opened
    shared (Phone Link), retries 5 → 60 s after a drop; one request at a time; `DataParser` finds our replies on the
    Data Source between Phone Link's (same uid, other attributes: skipped); pre-existing notifications skipped
    except a call that is ringing or under way; app names through Get App Attributes; text never logged.
  - `phonyscreen/notify.py`: `NotificationCenter` (window thread) routes by `notify_style`: "windows" = Windows'
    own notifications (`toasts.py`, AppUserModelID `Froglead.PhonyScreen` registered in HKCU with name and icon;
    checked from a normal process on the owner's PC), "cards" = PhonyScreen's cards (`cardwin.py`: a layered,
    always-on-top window that never takes the focus, on its own thread; drawn as mockup B), "mixed" = calls as
    cards, the rest as Windows' notifications. Windows refusing toasts falls back to cards. Cards: up to 3 notes,
    7 s each (kept while the pointer is on them), × on hover, a click opens PhonyScreen; Windows' Do Not Disturb
    holds note cards back (`SHQueryUserNotificationState`), never calls.
  - Calls: ringing (category 1) with Answer / Decline; once answered the ongoing call (12) with a timer and Hang Up
    (its negative action); a missed call once per caller and time (iOS's bursts of new uids).
  - Settings › Notifications: the link's status, iPhone notifications, Calls, Show message text, Sound, While
    PhonyScreen is in front (Show / Hide), Dismissing here clears it on the iPhone, and a switch per app that has
    sent one (config `notify_apps`: names and muted, no text). About › Developer: Notifications look, Test
    notification, Test call (nothing reaches the phone).
  - Still to do: app icons from SpringBoard (a letter on the category's colour now), Hang Up checked on a real
    call. (A click on Windows' notifications from the admin window works: confirmed with the list copy, PR #93.)
- [x] **Setup and pairing** (2026-12-11, PR #95, branch `v0.4-pairing`): a setup step "Notifications and calls": is the
  iPhone paired with Windows and is ANCS there; a button opens Windows' Bluetooth settings to pair; on the iPhone:
  Allow, and Share System Notifications (Settings › Bluetooth › (i)); drawn phone art and a docs/SETUP.md section.
  If Phone Link runs: say every notification would show twice, and how to turn its notifications off or unpair it.
  - Built: the last setup step, optional (Skip; "All set" then points to Settings › Notifications). Its check is
    `ancs.probe` (the paired LE device offering ANCS, `find_phone` shared with the link; ~0.4 s on the owner's PC,
    which found "Cem's iPhone" ready); the status line says what's missing (not paired / waiting for Allow / no
    Bluetooth). Phone Link's process (`PhoneExperienceHost.exe`, Toolhelp snapshot) puts a warning on the step and
    on "All set". Settings › Notifications: Open Bluetooth settings while not connected, the same Phone Link note.
    Existing users don't see the step (setup opens on a first run); they have Settings › Notifications.
- [x] **Phone tests** (safe actions, owner present): test calls from the owner's second phone (decline, answer, hang
  up), a test notification, the window hidden in the tray with Pause on, the phone restarted (iOS sends nothing
  until it is unlocked once), Bluetooth off and on, the PC asleep and awake, then Phone Link unpaired.
  Done 2026-12-11 with the owner (admin window over Wi-Fi, branch `v0.4-phone-tests`):
  - Notifications: Nanit, WhatsApp, Health and others as cards + Win+N copies. A ringing Clock timer sends nothing
    over ANCS (iOS's own full-screen alert). A missed call's copy left Win+N when iOS cleared it after the call back.
  - Calls: Decline ended the call (button to "action sent" 0.12 s), Answer picked it up on the iPhone and turned the
    card into the slim one, Hang Up ended it.
  - Hidden in the tray with Pause on: the streams stopped 0.1 s after the hide; a WhatsApp card showed, a click
    brought the window back with video 0.1 s later. Fixed on the way: WhatsApp's name starts with an invisible
    left-to-right mark (U+200E) and every WhatsApp card failed to draw ("Text has zero width"), silently; now
    `ancs.clean` strips format characters, `style.text` draws invisible text as nothing, card errors are logged, and
    each notification logs where it went (card / held back with Windows' state / not shown and why; kinds only).
  - Bluetooth off on the iPhone: "Not reachable" (the long status ran over its label: statuses are short now, with a
    hint under them); back to Connected 3-5 s after Bluetooth came back.
  - iPhone restart: Bluetooth notifications came back ~40 s later while it was still locked (not after the first
    unlock, as other projects reported); the picture only after the unlock (Wi-Fi tunnel + disk image mount: video
    16 s after it), on its own.
  - PC asleep and awake: neither the picture nor the Bluetooth link dropped.
  - Phone Link: not unpaired. Windows' Mobile devices page has only "Remove" for the whole phone (it may take the
    Bluetooth pairing too); its Notifications and Calls switches were already off on the owner's PC, so nothing
    showed twice. The Phone Link warning now says "if its notifications are on" and points to those switches.
- [x] **Window without admin** (PRs #97-#100; moved from the polish pass's security list): only the tunnel needs admin. A small
  Windows service installed by the setup ("PhonyScreen Tunnel", runs the tunnel with the in-process stack, so no
  tunneld left open on 127.0.0.1:49151) and the window runs as the user: no UAC prompt at each start, nothing
  parsed from the phone (video, pictures, HTML) or dropped files with admin rights, drag and drop without the UIPI
  workaround, Windows' notifications and their buttons as for any app, start at login as a plain Run entry. To
  decide in the PR: how the window reaches the phone (the tunnel's network adapter, which every local program can
  reach, or a pipe that only the signed-in user can open). Dev runs keep `--userspace`.
  - Decided 2026-12-11: the owner put frame rate first ("if A puts a risk to that we should move with B"), so no
    in-app Python network stack for the shipped app (every video packet through Python). The service keeps
    today's Wintun tunnel; the window reaches the phone through its adapter (as today) and talks to the service
    over a named pipe only for starting / stopping the two tunnel helpers.
  - PR 1 (branch `v0.4-no-admin`): `phonyscreen/tunnelsvc.py` (the service, its pipe, `ServiceHelper`), the
    launcher stops asking for admin when the service is there, the installer adds / removes it and the
    firewall rule, starts the app as the signed-in user, CI checks it. Still to do before a release (PR 2):
    updates of the installed copy (Program Files needs admin: an elevated update step, one prompt per update),
    start at login as a plain Run entry, removing older copies in Program Files, then a phone test on a real
    install.
  - PR 2 (branch `v0.4-no-admin-2`): updates of the installed copy run the release's signed setup through one
    elevated step (`--install-setup`: verifies the bytes it read once, refuses older versions, stages them in
    the admin-only setup folder; the setup restarts PhonyScreen as the user); start at login is a Run entry
    (the setup removes the old task, the app carries the choice over); copies in Program Files aren't offered
    for removal from a window without admin. Next: a phone test on a real install with the owner.
  - Real install, 2026-12-11 (the owner, PR #98's setup): installed, started from the setup's last page with no
    admin prompt, the service connected over Wi-Fi and the picture came up. But a Windows Terminal window opened
    beside it: the exe was a console program that hid its console, which doesn't work with Windows Terminal as
    the console host (before, the elevated copy always got the classic console). Now a windowed exe (PR #99).
  - Real install, continued (2026-12-11, PR #99's setup over the earlier one): no terminal; Wi-Fi and USB both
    connect through the service with the window not elevated (USB tunnel up 5.6 s after the request; the Wi-Fi
    tunnel as SYSTEM found the phone's pairing); quitting from the tray ended the helper and the service stopped
    by itself within 15 s; "Start when you log in" carried over from the old task as a Run entry and started
    PhonyScreen after a sign-out / sign-in, but only 2 minutes after the sign-in: Windows runs Run entries one
    after another, and the owner's printer and Adobe tools came first (Shell-Core events 9705-9708). Offered a
    non-elevated sign-in task instead (~5 s); the owner chose to keep the Run entry (shown in Windows' Startup
    apps). Not tested yet: an update of the installed copy through the setup (needs a newer signed release).


Not in v0.4: call sound through the PC (Hands-Free: needs package identity, which an Inno Setup install doesn't
give; only an MSIX or a sparse package signed with a trusted certificate does, and Phone Link holds the role);
replying to messages (ANCS can't); Apple Media Service (now playing, play / pause) is an idea for later.
Dimming the phone's screen while connected (an iPhone Shortcut PhonyScreen runs on connect and close) was
dropped on 2026-12-11 (owner: "users can dim it themselves"): every user would make a Shortcut first, and iOS
opens the Shortcuts app on each run, for little gain over Control Center's slider. Kept as an idea below.

## 6. Polish pass ✅

Added 2026-12-10 (owner). Things that work but could feel better; more get added here as they come up.
Released as v0.5.0 (2026-12-11), the first release with a native Arm64 build next to the x64 one. Before the
tag, the Arm64 build from `main`'s CI ran on the owner's PC with the phone (as administrator: its own Wi-Fi
tunnel through the Arm64 tunnel driver, video, sound, notifications), using about a quarter less CPU while
scrolling than the installed x64 0.4.0 (median 100 % vs 133 % of one core). It found that a zip copy next to an
installation used the installed service without admin (no firewall rule, so no video): fixed in #128 first.

The release (2026-12-11): tag `v0.5.0` on `main` (5b9e8c8, after #128 and #129), [release](https://github.com/froglead-master/PhonyScreen/releases/tag/v0.5.0)
built, signed and published by the new `release` job after the owner's approval (its first run): 12 files, the
x64 and Arm64 zips and setups (93 / 83 MB zips, 68 / 60 MB setups) with their `.minisig` and `.sha256`. Checked
against GitHub's live answer with the app's own logic: an Arm64 PC picks the Arm64 files, an x64 PC the x64 ones.
Release notes written with the owner's OK.
- An installed 0.4.0 updates to the **x64** 0.5.0: its updater only knows the x64 names. From 0.5.0 on, the
  updater picks the PC's architecture, so Arm64 PCs move to the native build at the next release (or by
  installing `PhonyScreen-Setup-arm64.exe` by hand: the same AppId, it replaces the install in place).
- [ ] The owner's plan: update the installed copy to 0.5.0 (x64) through Settings › About and use it, then
  uninstall (keeping the settings), install `PhonyScreen-Setup-arm64.exe` and use that. Report anything that
  differs between the two.
- [ ] Not tried on the phone yet: clipboard privacy (#115: a password manager's copy never reaches the phone,
  Ctrl+V types it), the sound-stop fix (#123), the monitor refit and the clipboard put-back (#113) with the
  owner's second monitor.

- [x] **Resize morph, more organic**: size presets, mini mode and Rotate change size smoothly (260 ms ease-out
  with a cross-fade, `minimize.Minimizer.begin_morph` / `finish_morph`), but it could feel more natural.
  Ideas to try: a spring curve with a slight overshoot instead of ease-out, the window's edges and the
  phone's picture moving as one (no cross-fade blur in the middle), a duration that follows the size of
  the change, a steady 60 fps.
  - Done 2026-12-11 (branch `polish-spring-morph`, on the GPU path): `phonyscreen/morphplan.py`. The window
    moves as three parts instead of one stretched picture: the phone (frame and picture as one piece, no
    double picture in the middle), the pill bar (a capsule stretching to its new size, icons fading across)
    and the settings panel (moves, its bottom edge slides; fades when only one side has it). Rotate turns
    the phone 90 degrees for real. All on a damped spring (~1.5 % overshoot) whose length follows the size of
    the change (0.22-0.42 s, ending within 2 px). Checked over a backdrop (size change with the panel open,
    mini mode, Rotate both ways) and in the real window with a fake phone (mini mode on / off, ~62 fps at
    60 Hz). The software fallback keeps the old ease-out.
  - To confirm by the owner: the feel (overshoot, length) on size presets, mini mode and Rotate.
- [x] **Scale and Genie into the tray icon, nicer**: both work (confirmed on v0.2.3). Ideas: a smoother genie
  bend and timing, a fade that follows the shrink, the icon reacting as the window arrives, the
  reverse on show feeling like the same motion.
  - Done 2026-12-11 (branch `polish-tray-animations`, GPU path; the software fallback keeps its look):
    Genie: strips of 4 rows instead of 6 (smoother edges), the sides start curving at once and the
    picture pours in at speed; out of the tray the same motion backwards (out fast, settling). Scale fades
    as it shrinks and springs out of the icon on show (the resize morph's spring). The tray icon gulps
    (shrinks to 80 % and springs back, 0.33 s) as the window arrives in it. The build time (Genie: ~55 ms
    for ~360 strips at the owner's window size) is taken from the motion, which plays that much faster, so
    nothing jumps and it ends on time; Genie out of the tray now starts ~55 ms after the click (was ~200).
  - To confirm by the owner: the feel of Scale and Genie both ways, and the icon's gulp.
- [x] **Notifications, polished** (owner 2026-12-11): the app's real icon on each notification, and a click
  that opens it as a tap on the phone would.
  - **Icons**: the cards draw a coloured letter tile today. ANCS gives only the app's bundle id, so the icon
    comes from SpringBoard over the mirror's connection (`get_icon_pngdata`, ~0.1-0.3 s per app, as the app
    search box does). Also on the silent copy in Windows' list (its app logo has to be an image file).
  - Decided 2026-12-11 (owner): icons are saved on disk, in `%APPDATA%\PhonyScreen\app-icons\`, small PNGs
    (~64 px, a few KB) only for apps that have sent a notification (config.json already lists those apps and
    their names for the per-app switches, so the files reveal nothing new; notification text is never
    saved). So icons show on the Windows copies too, and with only Bluetooth connected or right after a
    start. Refreshed at most once a day while the phone is connected (an app may change its icon); the
    uninstaller's "remove settings" choice removes the folder. No icon yet: the letter tile.
  - Built 2026-12-11 (branch `polish-notifications`): `phonyscreen/appicons.py` (fetch, 96 px rounded PNG,
    sanitized file names, at most once a day, a failed fetch waits 10 min, no app names in the log), icons on
    the cards and as the copies' logo; a click on a card or a copy opens the app on the phone
    (`appsearch.open_on_phone`) and brings the window forward; with the phone asleep it opens once unlocked
    (up to 2 minutes). Calls and the test card open nothing. Checked with tests (a fake SpringBoard over a
    real event loop, the toast XML, clicks on cards and on copies whose card had gone) and a rendered card.
  - To try with the owner (phone): real icons arriving (first notification of an app, then instantly the
    next time, also with only Bluetooth), the logo on the Windows copy, a click opening the app (unlocked,
    and asleep then unlocked). Whether a locked phone that is awake opens the app is not known yet.
  - **Click = tap on the phone**: a click on a card or on its copy in Windows' list brings PhonyScreen forward
    (out of the tray / mini mode too) and opens the notification's app on the phone (CoreDevice
    `launch_application`, as the app search box does), then clears the card and the copy. ANCS has no "open this
    notification" action (only the phone's positive / negative ones: Answer, Decline, Clear), so the app opens
    where it was, not at the exact chat. To explore: opening Notification Center on the phone and tapping that
    notification with injected touches (exact, but depends on the phone's layout; phone test with the owner).
- [x] **Higher fps transitions** (owner 2026-12-10): today the resize morph runs 45 fps with the settings panel
  open and 58 without, Genie 50-59 (Windows on Arm, x64 Python emulated). Aim for the monitor's own refresh
  rate (60, or 120 Hz and up where the screen has it) without dropped frames. Ideas to measure first: draw the
  animation on the GPU (SDL's renderer or DirectComposition) instead of software surfaces, fewer and smaller
  pixel copies per frame (half resolution while moving, the final frame sharp), Genie's mesh with numpy, frames
  paced by the screen's vblank instead of a fixed 60.
  - Done first (owner 2026-12-11: GPU animations before the curves, which build on them; branch
    `polish-gpu-animations`): `phonyscreen/gpuanim.py`. DirectComposition plays the morph, Scale and Genie:
    the pictures go to the GPU once and the motion is handed over as curves, so Windows draws every frame at
    the screen's own rate and Python only waits. Same motion as before (the curves are the software path's,
    compared in tests); the software drawing stays as the fallback.
  - Measured on the owner's PC (Snapdragon X, 2304 x 1536, the window 1650 x 1450 with the panel open): the
    screen runs at 60 Hz and Windows' dynamic refresh rate raises it to 120 Hz while something moves. GPU:
    ~120 fps for the morph, Scale and Genie (61 when the screen stays at 60); software: 52-58. DWM counted
    0 missed and 0 dropped frames. In the real window (fake phone, mini mode on / off): GPU 61-123 fps,
    software 52-56.
  - Faster start for every animation, both paths: premultiplying the window's picture took 118 ms (numpy,
    x64 emulated); pygame's `premul_alpha` does it in 5 ms. The motion now starts 25-40 ms after the click
    (was 140-180 ms); Genie's ~240 strips are built while the window's picture already shows (25-28 ms).
  - To confirm by the owner on the real window: size presets, mini mode, Rotate, Scale and Genie (both ways).
- [x] **Optimizations** (owner 2026-12-10): profile and cut CPU, memory and start-up time, so the PC stays cool
  and the battery lasts. Candidates: HEVC decoding and scaling cost per frame, idle work while the phone sleeps
  or the window is hidden, polling loops that could wait for events, time from launch to the first picture. A
  native Arm64 build for Windows on Arm (no x64 emulation) if the dependencies that didn't build before
  (cryptography, lzfse) now do. Measure before and after on the owner's PC.
  - Measured 2026-12-11 (owner's PC, x64 Python emulated on Arm), without the phone:
    - Idle: pygame 2.6's `event.wait(timeout)` polls every 1 ms; an empty window took ~1.8 % of a core and woke
      the CPU ~1000 times a second (keeps it out of deep idle). Fixed: `winwindow.EventWaiter` blocks in
      `MsgWaitForMultipleObjectsEx` and every `pygame.event.post` wakes it (~0.5 ms). The idle window now
      turns 4 times a second (its 250 ms timeout) with no redraws: 0.4-1.2 % (was 1.8-3.5 %).
    - Start-up: process start -> first window frame 1.9 s; importing the viewer is 1.25 s of it, of which
      pymobiledevice3 is 0.85 s (its utils pull in questionary / prompt_toolkit and requests, ~0.37 s, the
      CLI's). The window doesn't need it: moving the connection code (`LeanMirror`, `LeanDecoder`,
      `run_backend`, ~1,650 lines) out of viewer.py into its own module imported by the connection thread
      would open the window ~0.85 s sooner. Not done yet (a big move: own PR).
    - Arm64 build, what's missing (PyPI, every pinned package): cryptography 51 has Arm64 wheels (we have
      50.0.2: a bump); pygame 2.6.1 has none (pygame-ce 2.5.8 does: a migration); sounddevice ships PortAudio
      for x64 only (an Arm64 PortAudio, or the sound played through SDL instead); lzfse and pylzss (pyimg4,
      for the disk image) have none (built from source on an Arm runner). av, numpy, zxing-cpp, pywin32,
      winrt and wintun have Arm64 builds.
    - Decoding, x64 emulated vs native Arm64 (owner's OK to download the official Python 3.13.17 Arm64
      embeddable + av / numpy Arm64 wheels into a scratch folder; a 1206 x 2622 HEVC test clip made with
      libx265, WPP, a scrolling page; decoded as LeanDecoder does, slice threads; paired runs):
      decoding alone 12.8 -> 9.0 ms CPU per frame (-30 %); decoding + RGB at the window's size
      604 x 1312 AREA 20 -> 13.5 ms (-33 %), 874 x 1900 bilinear 26 -> 16.5 ms (-37 %): the conversion
      (swscale) is about twice as fast natively. At 60 fps about half a core less while the picture moves.
      The conversion is 30-45 % of the work under emulation. (One first x64 run gave 23 ms for decoding
      alone: the CPU's power state; compare paired runs only.)
  - **Arm64 build** (owner 2026-12-11: start it), in steps, each its own PR:
    1. pygame-ce 2.5.8 instead of pygame 2.6.1 (branch `arm64-pygame-ce`; still x64): all 457 tests pass on it
       (one tray test assumed a new window has no focus: SDL 2.32's dummy driver gives it the focus); 35 UI
       pictures (pill, menu, every settings page in both themes at 100 / 150 %, cards, the app icon) drawn
       by both match except font anti-aliasing; the real window's start-up, GPU morph (~62 fps) and idle CPU
       unchanged. To try with the owner on the phone: typing (AltGr, Turkish keys), touchpad and touchscreen
       gestures, drag and drop, moving between monitors.
    2. Sound through SDL (branch `arm64-sound`): `audio.SdlOutput` = pygame-ce's `pygame._sdl2.audio` device, s16
       stereo 48 kHz, 10 ms blocks, the same callback into the jitter buffer; sounddevice stays only as the
       fallback where it is installed (x64). On the owner's speakers (silence): ~3 % of a core while playing,
       as sounddevice, no underruns in 10 s. Found on the way: `pygame.init()` opened the sound device for
       pygame's mixer, which we never use, for the window's whole life (an audio thread and Windows' audio
       engine kept busy): the window and the setup window close it right away (`pygame.mixer.quit()`, which
       also shuts SDL's audio down: SdlOutput starts it again with `init_subsystem`). To try with the owner:
       the phone's sound, its lip sync, a phone call (the Mute presses).
       Deadlock fixed (branch `fix-sdl-audio-deadlock`, 2026-12-11; a CI run timed out once in the SDL sound
       test): pygame-ce's `AudioDevice.pause` / `close` keep the GIL while SDL takes the device lock / waits
       for its audio thread, and that thread holds the lock while our callback waits for the GIL. A stress
       loop (start, push, busy Python 0-50 ms, stop, close) hung within 1-62 cycles, every run, always in
       `stop`. The app could have frozen the same way when the sound stops (tray pause, camera, reconnect)
       or on quit. SdlOutput now opens, pauses and closes the device through ctypes on the SDL2.dll pygame-ce
       loaded (`audio.sdl_library`; ctypes lets go of the GIL during each call), and the window calls
       `audio.close_all()` before `pygame.quit()` (SDL_Quit closes open devices holding the GIL too).
       1,200 cycles without a hang; `tests/test_audio_sdl.py::test_sdl_stop_and_close_never_deadlock` (60
       cycles in a subprocess, ~4 s) hung 5 of 5 times on the old code. Same callbacks on the real device
       (100 a second).
    3. An Arm64 build in CI (branch `arm64-ci`): a `windows-arm64` job on GitHub's Arm runner, Arm64 Python,
       lzfse / pylzss built from source (no Arm64 wheels), cryptography 51.0.1 (pinned for both builds),
       sounddevice left out on Arm64, all tests, the PyInstaller build, the smoke tests and a check that
       every exe / dll / pyd is Arm64 (the tunnel driver keeps only its Arm64 wintun.dll); the zip as an
       artifact. Not a required check.
    4. Releases per architecture (branch `arm64-release`): `install.arch()` (Windows' own: `platform.machine()`
       says ARM64 in emulated x64 Python too), `PhonyScreen-windows-arm64.zip` / `PhonyScreen-Setup-arm64.exe`
       (the setup script with `/DArch=arm64`, the same AppId: it replaces an x64 install in place), signed
       under their own names in the same release by the Arm64 job. An Arm64 PC takes them (else the x64
       files, as before), an x64 PC never; each download is verified under the name chosen; the elevated
       setup step takes only our two setup names. The setup's smoke test is `tools/ci_setup_smoke.ps1` for
       both. An installed 0.4.0 still updates to the x64 build (its updater only knows the x64 names); from
       0.5.0 on, an Arm64 PC moves to the Arm64 build at the next release (see the v0.5.0 note above).
  - Ticked 2026-12-11 (owner): the Arm64 build shipped in v0.5.0 (about a quarter less CPU while scrolling than
    the x64 build on the owner's PC) and the idle window waits without polling. Left: opening the window
    ~0.85 s sooner by moving the connection code out of `viewer.py`, now part of agent mode's first step
    (splitting `viewer.py`, §7).
- [x] **Smaller download** (owner 2026-12-10: as small as possible): v0.2.3's zip is 116 MB, about 300 MB
  unpacked. Biggest installed packages (dev venv, not yet measured in the build): FFmpeg inside PyAV (65 MB; we use only the HEVC and AAC
  decoders, x264, AAC encoding and MP4), numpy with its maths library (55 MB), pygame (26 MB), and things the
  app never runs that `--collect-all` may pull in (IPython's jedi and pygments, about 36 MB; pip, setuptools).
  Ideas: exclude unused packages, a slim FFmpeg build with only what we use, numpy only where it is needed (or
  without it), better zip compression, `-OO` bytecode. UPX is out: packed exes get flagged by antivirus, and the
  app isn't code-signed. Every cut gets the smoke test and a phone test (video, sound, recording, screenshot).
  - Done 2026-12-11 (branch `polish-smaller-download`, on the Arm64 branches), measured on a local x64 build
    made like CI's: 259 MB unpacked / 115 MB zip -> 204 MB / 90 MB (-22 %), smoke tests passing.
    - PyInstaller leaves out IPython, jedi and parso (pymobiledevice3 imports IPython only inside its R&D
      shells, which PhonyScreen never opens: jedi alone was 23 MB) and tkinter (~11 MB with Tcl/Tk's data;
      only IPython and Pillow's Tk helper import it).
    - `tools/prune_build.py` after PyInstaller, before the smoke tests, in both jobs: pygame-ce's docs,
      examples and tests (13 MB), Pillow's AVIF plugin (7.5 MB; Pillow loads without it), and the tunnel
      driver's wintun.dll for the other architectures.
    - Tried and kept: FFmpeg's encoders the app never uses (x265 12 MB, SVT-AV1 7 MB, VPX, dav1d) are linked
      into FFmpeg itself: without any of them PyAV doesn't load. Cutting them needs our own FFmpeg / PyAV
      build (~40 MB less; a project of its own). numpy's OpenBLAS (20 MB) is loaded with numpy. The setup
      already uses LZMA2 ultra, solid.
  - Left for later (ticked 2026-12-11, owner): a slim FFmpeg build (decoders HEVC / AAC, the x264 encoder, MP4
    muxing only), about 40 MB less.
- [x] **Security hardening** (owner 2026-12-10: it should be secure). Already in place: signed updates (minisign,
  key in the code only), staging outside temp folders, start at login only from Program Files, logs hold sizes,
  never clipboard or typed text. To do, biggest first:
  - Done 2026-12-11 in PRs #115 (clipboard privacy), #116 (SECURITY.md, the leaked / lost key plan, the
    pairing record), #119 (the recovery key), #118 (supply chain), plus the repository settings below.
    Left to the owner: make the recovery key (`tools/new_signing_key.py --recovery`), optionally move the
    signing key into the `release` environment, and the phone tests of the clipboard privacy. The next
    release is the first through the new `release` job: approve it in GitHub (docs/RELEASING.md).
  - **Run less as admin**, **install into Program Files**, **narrower firewall rule** and **the local tunnel
    open to every program**: moved to v0.4 (installer and window without admin, 2026-12-10).
  - **Pairing record**: it gives full access to the phone. Check where it is stored and who can read it;
    restrict it to the user (and admins).
    - Checked 2026-12-11 (owner's PC): the record PhonyScreen uses is Apple's, kept by the Apple Devices app's
      usbmuxd (AppleMobileDeviceProcess) in `C:\ProgramData\Apple\Lockdown\<udid>.plist`, with an explicit
      `BUILTIN\Users:(F)` entry: every account on the PC can read and replace it. Tightening that file would
      protect little: usbmuxd hands the whole record (host private key, escrow bag) to any program that asks
      over its localhost port, even a non-admin one and with the phone unplugged (measured: a plain user
      process got all 9 keys; only the key names were printed). pymobiledevice3's own cache
      (`%USERPROFILE%\.pymobiledevice3`) is the user's, admins' and SYSTEM's only, inherited from the profile;
      the tunnel service (LocalSystem) uses the system profile's, admins and SYSTEM only. PhonyScreen keeps
      no copy of its own (config.json holds the UDID and the phone's IP).
    - Decided 2026-12-11 (owner: "document only"): leave Apple's file alone (Apple's service, other users'
      Apple tools, and it wouldn't close usbmuxd's door) and say it plainly in SECURITY.md: trust a phone
      only on a PC whose programs you trust, and how to withdraw every computer's trust on the iPhone.
  - **Clipboard privacy**: skip copies that password managers mark as private
    (`ExcludeClipboardContentFromMonitorProcessing`, `CanIncludeInClipboardHistory` = 0), so passwords copied
    on Windows don't land on the phone's clipboard; mark our own writes of phone copies the same way when asked.
    - Done 2026-12-11 (branch `security-clipboard-privacy`): a Windows copy marked private (KeePass, 1Password,
      Bitwarden and Windows' own conventions: `ExcludeClipboardContentFromMonitorProcessing`, `Clipboard Viewer
      Ignore`, `CanIncludeInClipboardHistory` or `CanUploadToCloudClipboard` = 0) is never put on the phone's
      clipboard (apps there can read it, Universal Clipboard shares it with the owner's other Apple devices).
      Ctrl+V in the window still pastes it: it is typed key by key instead (printable ASCII, Tab, Return;
      a password with ç or emoji isn't sent, a note says so). A phone copy that marks itself private
      (nspasteboard.org concealed / transient types, a local-only flag) is written to Windows marked the same
      way, so it stays out of Win+V's history and the cloud clipboard. Tests: fake clipboard in the real
      window loop; the real clipboard round trip runs on CI only.
    - To try with the owner (phone): a password copied from their Windows password manager, Ctrl+V into a
      field on the phone (typed, the phone's clipboard unchanged); a password copied on the iPhone (Passwords
      app or their manager): which marker iOS reports, and that it doesn't show in Win+V.
  - **Updates**: downgrades are already refused (the signed version must match and be newer). Missing: a
    written plan for a lost or leaked signing key (how users get a new key without trusting the old one).
    - Written 2026-12-11 (docs/RELEASING.md, "If the signing key leaks or is lost"): contain first (the GitHub
      account is the real root: updates come only from this repository's Releases), a new pair, one moving
      release still signed with the old key that carries the new public key, users told the date and key id,
      a manual download for anyone who won't trust the moving release. A lost key: users download the next
      version by hand once.
    - Recovery key (owner 2026-12-11: "build it"; branch `security-recovery-key`): `updater.RECOVERY_KEY`, a
      second trusted public key (empty until made); `verify_release` accepts either, logs a recovery-signed
      update, and checks file, version and SHA-256 the same way. `tools/new_signing_key.py --recovery` makes
      the pair without GitHub (backup file, public half into the code and docs/RELEASING.md). Procedure in
      docs/RELEASING.md "The recovery key".
    - **For the owner**: run `.venv\Scripts\python tools\new_signing_key.py --recovery` once, keep the secret
      offline (password manager + paper), merge the two changed files. Copies only trust it from the release
      that carries it.
  - **Supply chain**: pin every dependency with hashes (`pip install --require-hashes`), pin GitHub Actions to
    commit SHAs, `contents: write` only for the release job, the release behind a protected environment,
    Dependabot or `pip-audit` in CI for known flaws, and a static scan (bandit or CodeQL).
    - Done 2026-12-11 (branch `security-supply-chain`; docs/RELEASING.md "Dependencies"): `requirements.lock`
      (every package of both builds with its hashes, one universal file, `tools/lock_requirements.py` with uv),
      installed with `--require-hashes` (pip and PyInstaller included; before, numpy, pytest, pyflakes and
      PyInstaller weren't pinned at all); every action pinned to a commit SHA; the token read-only, signing and
      publishing moved to a `release` job on Ubuntu that alone sees the key and may write, installs only
      cryptography (`requirements-sign.lock`) and checks itself with a throwaway key on every other run;
      Dependabot for the actions; a "Security checks" workflow (pip-audit on the locks: no known flaws today;
      CodeQL for Python and the workflows). `tests/test_requirements_lock.py` keeps the locks and the
      workflows honest. Left: lzfse / pylzss's build tools on the Arm64 runner aren't hash-checked (pip).
    - Repository settings (owner's OK 2026-12-11, turned on by Claude the same day): a protected `release`
      environment (required reviewer: the owner; `v*` tags only) that the release job runs in, a tag ruleset
      "Release tags v*" (only admins create, move or delete them), Dependabot alerts, private vulnerability
      reporting (SECURITY.md points to it). Left to the owner: moving `PHONYSCREEN_SIGNING_KEY` from the
      repository's secrets into the environment's (Claude never handles the key); it works from either.
  - A short SECURITY.md: how to report a problem, what the app can reach on the phone and on the PC.
    - Written 2026-12-11 (`SECURITY.md`): private reports through GitHub's "Report a vulnerability" (needs
      private vulnerability reporting turned on in the repository's settings: the owner's call), what the
      app reaches and changes on the phone and the PC, what it never logs, and what users should know
      (Apple's pairing record, Wi-Fi connections, the tunnel adapter while connected, no code signing).
- [x] **Phone session for the Arm64 steps 1 and 2** (2026-12-11, the owner, a test window from the sound
  branch over Wi-Fi, `--userspace-wifi`): pygame-ce and the sound through SDL work. Typing: letters, Turkish
  letters (right text; the word typed so far is visibly pasted again, by design: iOS's smart space), AltGr
  symbols, the emoji panel (Win+.). Touchpad scroll, Home, App Switcher; touchscreen Home and drags; a dropped
  text file (0.3 s). Sound: through SDL, follows a change of Windows' output device mid-stream (the first try
  was silent because Windows' default output was the owner's tablet, used as a second screen); lip sync and
  quality good; the iPhone's speaker is muted for media sound. Ringtone previews keep playing on the iPhone:
  they use the ringer volume, which the Mute key doesn't touch (not new).
  - Fixed after it (branch `fix-monitor-fit-and-clipboard`): moved to a monitor with the same scaling but
    less room, the phone kept its size and ran under the taskbar; now a change of the monitor's work area
    takes the size preset again for it (with the resize morph) and keeps the window inside. And the phone's
    clipboard text, put back after typing ç / ş / emoji, was read back as a copy on the phone and replaced
    what was on Windows' clipboard (after a dropped file, the file's text would have gone there); the
    put-back is now never a copy.
  - Ideas: a 120 fps picture (the phone sends at most ~58 fps while scrolling, like Xcode's mirroring; the
    stream request has no frame-rate option: research); a less visible re-paste when typing Turkish letters.

## 7. v0.6: friction pass ✅

Added 2026-12-12 from the owner's UX review against Apple's iPhone Mirroring (macOS 27). The review's item numbers
(R1-R23) are kept in brackets. Small changes that fix the defaults most likely to surprise a new user; none needs
the `viewer.py` split.

- [x] **Shortcut keys remapped to Ctrl + numbers** [R11, R20] (owner 2026-12-12: the F keys grew "all over the
  place" as keys were added; the map below, Claude's proposal, approved by the owner the same day). Today: F1 Home, F2
  Lock, F3 stats (developer), F4 App Switcher, F5 / F6 / F7 PhonyScreen's screenshot / record / mini mode, F8
  Spotlight, F9 Siri, F10 the iPhone's own screenshot, F11 / F12 volume: phone and PC actions interleaved, App
  Switcher away from Home, a developer toggle in the middle, nothing for Control Center, and F keys need Fn on many
  laptops. Proposed: one order, the same for numbers and F keys (Ctrl + N = F N), Apple's 1-4 kept as Apple has them:

  | Ctrl + | F key | Action | Today |
  | --- | --- | --- | --- |
  | 1 | F1 | Home | F1 |
  | 2 | F2 | App Switcher | F4 |
  | 3 | F3 | Spotlight (the iPhone's search) | F8 |
  | 4 | F4 | Control Center | none |
  | 5 | F5 | Notification Center | none |
  | 6 | F6 | Siri | F9 |
  | 7 | F7 | Lock / wake | F2 |
  | 8 | F8 | Screenshot (PhonyScreen's) | F5 |
  | 9 | F9 | Record | F6 |
  | 0 | F10 | Mini mode | F7 |
  | | F11, F12 | iPhone volume down, up | same |

  1-5 go to a place on the phone, 6-7 are the phone's own buttons, 8-0 are PhonyScreen's tools. Unchanged: Ctrl +
  Space (app search), Esc, Win + Shift + I, media keys, Ctrl + wheel. Dropped as keys: F3 stats (the switch stays in
  About › Developer) and F10 (Ctrl + Shift + 3 already reaches the phone as Cmd + Shift + 3: check the Shift goes
  through first). Setting "Shortcut keys": Ctrl + numbers and F keys (default) / F keys only (Ctrl + numbers then go
  to the iPhone as Cmd + numbers). Numbers matched by the key's position (scancode): on AZERTY the digits need Shift,
  and AltGr + digits on Turkish Q (# $ { [ ] }) must stay characters (the AltGr check already makes them not Ctrl).
  Control Center / Notification Center: the iPad's Globe + C / Globe + N if iOS takes them over HID, else a swipe
  down from the top right / top left (phone test). Also in "⋯", in the pill's tooltips and on the Shortcuts page; a
  one-time note for existing users that the keys changed. To check on the phone: does Cmd + 1-9 do anything in apps
  people use?
  - Done 2026-12-12 (branch `shortcut-keys`): `phonyscreen/shortcuts.py` (the table, matched by scancode; setting
    `shortcut_keys` "both" / "fkeys"), Control Center / Notification Center as a swipe down from the top right / left
    (the virtual keyboard has no Globe key) and in "⋯", tooltips / menu / Settings › Shortcuts name the keys of the
    setting, the setting itself on that page, a one-time "Shortcut keys changed" note for existing users (config
    `keys_note_shown`). Phone-tested in a real window over Wi-Fi: Ctrl + 4 Control Center, Ctrl + 5 Notification
    Center, Ctrl + 2 App Switcher, Ctrl + 3 Spotlight, Esc, F1 / Ctrl + 1 Home. Siri and Lock send what F9 / F2 sent
    (not re-tried: Lock needs the owner to unlock, Siri listens). Not checked yet: Cmd + 1-9 inside apps (only
    "F keys only" gives them to the phone now); Control Center in a landscape app.
- [x] **Right-click = long press at the pointer** [R10]: opens context menus and Home Screen quick actions, like
  Apple's Control-click (a touchpad's two-finger click too). Home keeps Ctrl + 1 / F1, the pill and the swipe from
  below. Middle-click Lock becomes a setting, off by default. Phone test: quick actions open every time.
  - Done 2026-12-13 (owner: default + option): Settings › Shortcuts › Right-click = Touch and hold (default) / Home,
    and "Middle-click locks the iPhone" (off); a "Touch and hold" action on that page. A quick click holds the finger
    0.6 s (`LONG_PRESS`); held longer it stays down, moving it drags. Phone test over Wi-Fi: the Settings app's
    quick actions (from Spotlight's top hit) opened on 4 of 4 quick right-clicks, a Files folder's context menu
    opened; both closed without choosing anything.
- [x] **The "Couldn't connect" screen gets actions** [R4]: Try again now, Open setup, Get help. Every known failure
  in one sentence with the next step (wake the iPhone, join the same Wi-Fi, plug in the cable); never an exception
  name (`connect_problem` falls back to `str(e)` today).
  - Done 2026-12-13: `connectproblem.py` (11 kinds of failure: from pymobiledevice3's errors, the launcher's own
    messages and network errors; else "Something went wrong while connecting"), a countdown to the next try, and
    the buttons: Try again (only while waiting), Open setup (first where setup is the fix: Developer Mode, trust,
    disk image; starts `PhonyScreen setup` and closes this window), Get help (docs/SETUP.md at that step). The
    owner's log since 2026-11-23 had three kinds: not on Wi-Fi (8), a network timeout (4), not on USB (2). Checked
    in the real window against an address with no iPhone: pymobiledevice3 says "No device is answering at IP" with
    its no-phone-on-USB error, so that text counts as Wi-Fi.
- [x] **Tray icon shows the state** [R5]: connected / iPhone asleep / not connected, and a tooltip like "iPhone 17 ·
  Wi-Fi · 80 %" (the battery is already read).
  - Done 2026-12-13: in colour when connected, faded (55 %) while the iPhone sleeps or the picture is paused (tray
    pause, camera), grey and faded (45 %) while not connected; tooltip "PhonyScreen · iPhone 17 · Wi-Fi · 80%",
    "… asleep", "… · paused", "Connecting…", "Couldn't connect", "Reconnecting…". Checked with the real tray icon
    (every state, then a pulse) and in the window loop with a fake phone going to sleep.
- [x] **Lock the iPhone when the session ends** [R12] (owner: agreed). When Windows locks (on by default), and as
  options when PhonyScreen hides in the tray or quits. Lock is a toggle: press it only while the phone reports its
  screen on (`backlightState`), or it wakes a sleeping phone. Phone test 2026-12-12 (below, at Pause when idle):
  the video stream keeps the iPhone awake, so today a session ends with the phone unlocked until someone locks it,
  for every user; a PhonyScreen hidden in the tray without "Pause while hidden" keeps it awake for good. Suggested
  defaults: on when Windows locks and when PhonyScreen quits, off when it hides (the phone may still be in use).
  Gap (review 2026-12-13): a crash or a killed process never presses Lock. The stream ends with the process, so the
  phone's own Auto-Lock takes over again, but with Auto-Lock at Never (the owner's phone) it stays unlocked. For an
  installed copy the tunnel service outlives the window and could press Lock when the window's pipe drops, if the
  window's request asked for it (the setting on, screen on per `backlightState`). That means the service talks to
  the phone itself (RSD + IndigoHID over the tunnel), not only starts its two fixed helpers: a security review of
  that change first (it runs as LocalSystem). A zip copy has no service: its helpers end with it (kill-on-close
  job), so there the gap stays. Decide in this item: service Lock in v0.6, or the gap written in USING.md.
  - Done 2026-12-13. Owner: the crash gap goes in USING.md, the service Lock later (Ideas). Settings › General ›
    Lock the iPhone: When Windows locks (on), When PhonyScreen quits (on; not when it closes to update itself or
    for Open setup), When hidden in the tray (off). Windows' lock comes from `session.py` (WTS session
    notifications; never the input desktop, which a UAC prompt switches too). Pressed only while the phone
    reports its screen on (`LeanMirror.lock_phone`); on quit as the session's teardown, before the HID
    connection closes; not after a lost connection. Phone test with the owner over Wi-Fi: a Lock press locked the
    iPhone (screen `inactiveOn` 1.3 s later); a second request while it slept was skipped and it stayed asleep;
    Win + L locked it 54 ms after Windows locked (the owner saw it); quitting the window pressed Lock as it closed.
- [x] **Check: a still screen restarts the stream** (seen in the 2026-12-12 phone test, through the test driver over
  Wi-Fi): on the Home Screen with nothing moving the phone sent no video, and the watchdog restarted the stream every
  15-45 s ("no video for 6.0s"), each restart a "viewed remotely" banner. Check in the real window; if so, tell a
  still screen (the phone reports its screen on) from a dead stream before restarting.
  - Confirmed and fixed 2026-12-12 (branch `fix-still-screen-restarts`): the owner's own log had 251 "no video"
    restarts since 2026-11-23, 217 of them with the phone's screen on (6 in 2 minutes on 2026-12-11). The phone sends
    an RTCP report on the video stream about once a second, also while it sends no picture; pymobiledevice3 dropped
    them. Now noted (`phone_rtcp_t`): screen on + a report within `RTCP_ALIVE` (3 s) = a still screen
    (`LeanMirror.still_screen`): no restart, and the last picture stays instead of "Waiting for your iPhone". The old
    rule stays for an asleep phone, a phone that doesn't report its screen, no reports, and input unanswered by a
    picture for `STALL_SECONDS`. A keyframe request (PLI) was no usable probe: answered 3 of 5. Phone-tested in a
    real window over Wi-Fi: no video for up to 11 s on Settings, reports never older than 0.6 s, 0 restarts.
- [x] **Card position setting** [R16] (owner: agreed): top right (default, the owner's choice) or bottom right. Next to
  the Phone Link note, a button that opens Windows' Mobile devices page; the call card says the call's sound stays on
  the iPhone.
  - Done 2026-12-13: Settings › Notifications › Cards = Top right / Bottom right. Bottom right: the stack sits at
    the bottom of an area down to the work area's bottom margin, a new card pushes the others up (they glide), and
    each frame is cut to the cards so the window isn't a tall clear strip. "Open Mobile devices"
    (ms-settings:mobile-devices) under the Phone Link note; the ringing card says "Incoming call · sound stays on
    the iPhone". Checked: the stack's motion, cropped frames, and the real card window clicked in the bottom corner.
- [x] **Volume keys while the sound plays on the PC** [R18]: F11 / F12 change PhonyScreen's own volume while the
  iPhone is muted (today they do nothing), with a small level indicator.
  - Done 2026-12-13: while PhonyScreen holds the iPhone muted with its sound on the PC (`sound_here`), F11 / F12
    step PhonyScreen's volume (16 steps, played at level²; recordings keep the full sound) and a pill under the
    Dynamic Island shows the level for 1.6 s; otherwise they still go to the iPhone. Settings › Sound › Volume on
    this PC (slider, heard as it moves). Phone test with the owner over Wi-Fi: with the iPhone's sound playing (its
    speaker muted by PhonyScreen), six F11 then six F12 took the level to 10/16 and back, the owner heard it get
    quieter and louder on the PC with the iPhone silent, and the pill showed in the real window; with the sound
    stopped (the iPhone un-muted 2.5 s later) F12 / F11 went to the iPhone's own volume again.
- [x] **"Before you start" page in setup** [R2] (owner: reword): USB cable, iOS 27, about five minutes, one iPhone
  restart, nothing installed on the iPhone; Developer Mode has to stay on for PhonyScreen to work (not "can be
  switched off later"). "Step 2 of 6" in the checklist. The setup step's note and docs/SETUP.md already say
  PhonyScreen stops working until it's on again: the new page only needs to match them. README's setup line still
  says "you can turn it off again later" without that: fix it here.
  - Done 2026-12-13, with the owner's additions from a friend's setup: a first setup (no `udid`) opens on "Before
    you start" (`setupwin.INTRO`; the checks wait for Start setup), "Step N of 7" over each step, the README line
    fixed. Apple Devices: "open it once and accept Apple's terms". The friend had to unplug and replug at
    "Developer disk image" after Developer Mode restarted the iPhone: the mount was one `auto-mount` run that
    could wait 5 minutes on a phone that had restarted under it. Now the step waits for the iPhone on the cable,
    then for its first unlock (`lockdown info`), then mounts watched (`launcher.mount_watched`: ended when the
    phone leaves the cable or after 150 s, then tried again), with a line for each wait. Trust stays before
    Developer Mode: the switch only appears once a trusted PC asks for it, and iOS keeps the trust across the
    restart. Not tried on a phone (it needs Developer Mode turned off and on: a restart of the owner's iPhone).
- [x] **Tips in the first session** [R22]: Home from below the screen, right-click, Ctrl + Space; dismissible, once.
  "Gestures and keys" in "⋯".
  - Done 2026-12-13: a "Quick tips" card near the top of the phone after the first picture, each tip with its
    picture from Settings › Shortcuts; Got it or × puts it away for good (config `tips_shown`); not in mini mode or
    over the keypad, the app search, the menu or the older-copy card. "⋯" > Gestures and keys opens Settings ›
    Shortcuts.
- [x] **Protected video shows black: say so** (phone test 2026-12-12, Netflix on the owner's iPhone over Wi-Fi):
  while a title played, the mirrored picture was black except Netflix's own controls and rating badge (100 % black
  pixels once the controls hid), and the sound came through the whole time (the iPhone's speaker muted, sound
  heard in the stream every frame). The phone blanks DRM video in the stream itself; nothing to fix on our side.
  Proposed: when the phone reports its screen on, its sound plays and the picture stays all black for a few
  seconds, a small note over the picture, so it doesn't look broken. Review 2026-12-13: that alone also matches a
  podcast or music app with a dark screen, or a long fade in an ordinary video. So: only when the picture was not
  black just before it went black while the sound kept playing, black means fully black (Netflix: 100 % of pixels;
  a dark app still has text), it lasts some seconds (longer than a fade), and the words stay a maybe: "If this is a
  protected video, watch it on the iPhone". README / USING.md: a line in the limits.
  - Done 2026-12-13 (`viewer.BlackWithSound`, `draw_protected`): armed only when a picture goes fully black
    (`frame_is_black`) with real sound heard within `SOUND_RECENT` (1 s; `LeanMirror.audible_t`, not the
    mute logic's hand-set `_sound_t`), shown after `PROTECTED_SECONDS` (4 s) while the sound still plays and
    the screen is active; any picture puts it away. Phone test the same day (Netflix over Wi-Fi, a series
    episode): rating badge and burned-in place captions kept it away at first (not fully black), the note
    came 4 s after they went, a tap for the controls put it away at once, paused (sound gone) no note.
- [x] **README top and fresh screenshots** [R23]: a short recording, three lines, a small table against iPhone
  Mirroring and Phone Link (Apple's app isn't offered in the EU); screenshots with today's pill and menu.
  - Done 2026-12-13 (owner's phone over Wi-Fi, Do Not Disturb on): a 14 s animated WebP (`docs/img/demo.webp`,
    484 KB; the GIF was 4.5 MB) of the real window: Settings › General scrolled, Ctrl+Space + "calc" (typed as the
    box opens, so the full app list never shows), Calculator 12 × 12 (its history entry deleted afterwards); the
    window, ⋯ menu and settings panel stills again (a generic screenshots folder path). Captured through
    `viewer.DEV["snapshot"]` (the window cut to its shape). Comparison facts checked 2026-12-13: Phone Link has no
    iPhone screen mirroring; iPhone Mirroring is Mac only and still not offered in the EU.
- [x] **Last: the iPhone's mirroring icon with sound playing** (phone test). The owner once saw a blue / green
  mirroring icon left of the Dynamic Island while PhonyScreen ran; iOS's own screen-sharing indicator (pymobiledevice3:
  the phone's teardown stops it). Phone test 2026-12-13 over Wi-Fi, owner watching: stream start, stop and restart,
  pause and resume, lock from the PC, always-on lock screen, passcode screen and close: no icon in any. Not tried:
  sound playing on the phone (the icon was in a picture during the Netflix test). If sound brings it: a line in
  USING.md (PhonyScreen can't keep it on; the companion app's "Connected" Live Activity is the way); if not: drop it.
  - Done 2026-12-13, dropped: phone test over Wi-Fi with a Netflix episode playing (sound on the PC, the iPhone
    muted), owner watching the iPhone: no icon while it played sideways, nor on the Home Screen with the video
    going on in picture in picture, nor across a stream restart, nor at the close. Only a "viewed remotely"
    banner at the close (sound playing; the close without sound earlier that day showed none). Nothing for
    USING.md; if the icon comes back, note what was on screen.
  - Came back 2026-12-15, after the owner's iPhone updated to iOS 27.3 (between ~15:40 and 16:08 that day): the
    screen-sharing icon (a screen with a person, inside the Dynamic Island on its left) showed the whole time the
    picture streamed, in every way tried: the in-process tunnel over USB and over Wi-Fi, and the installed 0.7.3
    started normally. Then from 18:15 none, in any session (0.7.4's start, back from the tray, two test runs with
    the session started locked and unlocked, a video restart, a whole new session). The owner restarted the iPhone
    at 18:38: the icon was back in every session, a new one included. So, as far as we can tell (one iPhone, one
    day): after a restart iOS 27.3 shows the icon in every mirroring session; some time later it stops, in every
    session, until the next restart. A lock (16:13) didn't end it; what does (a time limit, iOS's "This device was
    viewed remotely from Mac" notice seen at 18:17, something else) is open. iOS's choice either way: nothing
    PhonyScreen does at a session start brings it back. USING.md and known issue #235 say so.
  - Later, optional: an hour-long watch (the Dynamic Island read every 30 s from a connected copy, with locks,
    sleeps and notifications noted) to find what ends the window. The way to a sign PhonyScreen controls is the
    companion app's "Connected" Live Activity (milestone 15).

## 8. Split `viewer.py` ✅

Moved out of agent mode on 2026-12-12: the window work in v0.7 touches the same file. Decided by the owner on
2026-12-11: so new code lands in its own module instead of growing the largest file (~4,860 lines; 83 commits
touched it, the next file 31). Pure moves, no logic changes: stream (`LeanMirror` / `LeanDecoder`), overlays, input
gestures, settings glue; `viewer.py` keeps the window loop and wiring, and names other code imports from it stay
importable there. A proposed split goes to the owner first, then one PR per move, smallest first. The window's frame
rate is checked on the owner's PC before the next move (no added work on the per-frame path).

The split, approved by the owner 2026-12-13 (`viewer.py` was 5,359 lines: `main()` 2,378, `LeanMirror` 1,245). Each
move is checked with a 30 s test mirror over Wi-Fi scrolling Settings › General (frames shown and decoded per second,
packet-to-screen time) against `main` just before. Splitting `main()` itself is left for later (its parts share state).

- [x] **1. `placement.py`** (~110 lines): window position, mini mode's corners, drag, shape, keep on top, the
  screen's corner radius. Done 2026-12-13; frame rate: `main` 45.1 shown / 56.0 decoded fps, 7.4 ms median (90 %:
  13.9), the move 44.8 / 57.5 fps, 7.1 ms (13.3).
- [x] **2. `overlays.py`** (370 lines): everything drawn over the phone's picture (locked, reconnecting, Couldn't
  connect, keypad, camera, protected video, tips, the volume pill), `cached_overlay`, the app icon. Done 2026-12-13;
  frame rate: move 1 47.4 shown / 57.8 decoded fps, 6.9 ms median (90 %: 12.1); the move 44.0 / 57.0, 7.3 ms (14.0),
  again 47.6 / 56.7, 7.1 ms (13.5): runs of the same code spread 44-48 shown fps.
- [x] **3. `inputs.py`** (535 lines): typing (`TypedText`, `TypedWord`), the gestures (scroll, pinch, fingers,
  touchpad, bezel drag, bottom-frame swipe) and the picture geometry they use. Done 2026-12-13; frame rate: move 2
  48.1 shown / 57.6 decoded fps, 7.3 ms median (90 %: 13.5); the move 45.4 / 55.3, 7.4 ms (14.8), inside the
  44-48 spread of repeated runs. The test driver still read a moved name through `viewer` (`phone_origin_y`):
  `tests/test_viewer_split.py` now checks every `viewer.X` used in code elsewhere still exists.
- [x] **4. `mirror.py`** (1,813 lines): the stream (`LeanMirror`, `LeanDecoder`, `run_backend`, their helpers and
  constants, `DEV`, `NEWFRAME`). `viewer.py` keeps the window loop, settings and wiring: 2,627 lines (from 5,359).
  Done 2026-12-13; frame rate: move 3 47.6 shown / 56.7 decoded fps, 5.9 ms median (90 %: 8.6); the move 45.1 /
  56.3, 5.9 ms (8.9). Reconnect after cutting the in-process tunnel: a new connection in 3.5 s and pictures in 4.0 s
  before, 2.9 s and 3.4 s after. Tests patch a moved constant in `mirror` now (`run_backend` still on `viewer`).

## 9. v0.7: window and privacy ✅

- [x] **The pill fades away and comes back** [R7] (owner 2026-12-12: "let's do this", above all for mini mode; the
  animation must feel like Apple would make it). An option in Settings › Window, off by default at first. The pill
  fades out (with a slight upward drift and shrink) about 2 s after the pointer leaves it, and fades back in as the
  pointer comes near the top of the phone. On a touchscreen a tap on the frame above the screen brings it back, never
  the screen's own top strip (review 2026-12-13): a tap there is iOS's scroll-to-top, and Notification Center and
  Control Center start there; a tap on the frame does nothing today, and a drag from it stays an edge swipe.
  Never hidden while "⋯", Settings or Photos is open, during a drag, or while the phone is locked. Moving the window and opening Settings
  work as now once it's back; the tray menu gets Settings too. Spring motion from `morphplan` on the GPU path
  (`gpuanim`), the window shape following it; Windows' Animation effects off -> it simply appears and disappears.
  Edge gestures keep the frame as now.
  - Built 2026-12-13 (branch `pill-fade`, PR #165): `phonyscreen/pillfade.py`, setting "Hide the bar above the
    phone", the tray menu's Settings. Phone-tested over Wi-Fi with a test script (Settings app, scrolling): 4 of 4
    fade cycles, "⋯" kept it, the real pointer brought it back and let it go; a fade costs the window thread ~9 ms
    (median) and leaves the picture's frame timing in its normal spread. Not yet tried by the owner (the feel).
- [x] **Soft shadow and a hairline edge** [R9] (owner: do it), so the dark phone keeps its outline on a dark
  wallpaper. The window shape (SetWindowRgn) gives no shadow of its own: a click-through shadow window under it, moved
  with it; checked on dark and light wallpapers. Built with the pill fade (both change the window's outline).
  - Built 2026-12-13 (branch `window-shadow`): `phonyscreen/shadow.py`. The shadow window is *owned* by ours, so
    Windows keeps it right above it (topmost and minimized with it): its picture has the window's shape cut out and
    draws the hairline over the window's jagged edge, smoothing it. Mostly below the phone (light from above), a soft
    hole where the pill is (the fade never changes it), the panel gets one too (hairline in the theme's colour). It
    follows moves from the window procedure (WM_WINDOWPOSCHANGING, also during a drag). Drawn only when the layout
    or theme changes: ~10-25 ms at the owner's size (73 ms the first time, cold caches). Checked as pictures over
    dark, mid and light backgrounds and in the real window over a white backdrop; not yet on the phone or by the
    owner.
- [x] **Settings regrouped, with a Privacy page** [R19, R15]: General (size, theme, start at login, on top), Input
  (touch speeds and keys), Sound, Notifications, Tray and mini mode, Privacy (shared clipboard, notification text,
  pause while hidden, lock when the session ends, Windows Hello, pause when idle), About (connection details, a
  folded Developer section).
  - Built 2026-12-13 (branch `settings-privacy`): the pages above, in that order; Input = the two speed sliders
    on top of the gestures and keys; General also has the bar's auto-hide, screenshots, photos and QR codes;
    Notifications' message text moved to Privacy; Developer folds (closed by default). Windows Hello and pause when
    idle join Privacy with their own items. A test checks every setting is on exactly one page.
- [x] **Windows Hello to show the phone** [R13, first level only] (owner 2026-12-12: offered, never forced). When
  PhonyScreen opens or comes back from the tray, Windows asks for the fingerprint, face or PIN before the iPhone's
  screen shows. An optional step in setup (like Notifications: a Skip button) and a switch on the Privacy page. The
  iPhone passcode is still typed on the keypad: storing it under Hello was turned down (it is the phone's master key).
  Grace period (review 2026-12-13): a click on a notification card brings the window forward, so without one Hello
  would ask on every notification acted on. No new prompt within a few minutes of the last one, and always one
  after Windows itself was locked, slept or switched user.
  - Built 2026-12-13 (branch `windows-hello`, `phonyscreen/hello.py`): setting `hello` (Privacy, off), setup's
    last step (optional, "Use Windows Hello" asks once and turns it on). Covered = no picture at all (not
    blurred), nothing sent to the phone (keys, wheel, touches, touchpad, drops, the pill's phone buttons); the
    sound, notifications and Settings keep working. Windows asks by itself once the covered window is in front
    (a window started behind others waits); after a No a click on the phone asks. `GRACE` 5 minutes; Windows
    lock, sleep and user switch (session.py) end it. Hello removed or blocked by a policy: the phone shows with a
    note (never hidden for good). The switch can't be turned off from behind the cover. Windows asked through
    `UserConsentVerifier` for our window in plain ctypes COM (no new package). Tried by the owner on their PC
    (2026-12-13, phone over Wi-Fi): the prompt at start, no prompt back from the tray within 5 minutes, a Cancel
    keeping the phone hidden, a click on it asking (no touch sent), Win + L then back from the tray asking. With
    the camera covered Windows' dialog gave up by itself (reported as a Cancel): the phone stayed hidden.
- [x] **Pause when idle** [R14] (owner: agreed): stop the streams after a set time without input, resume on the
  first click, as "Pause while hidden" does. A long default: each resume shows iOS's "viewed remotely" banner.
  Phone test 2026-12-12 (owner's iPhone, Wi-Fi, iOS 27; Auto-Lock set to 1 minute for the test, then back to the
  owner's Never): **the video stream keeps the iPhone awake.** Streaming, 3 min on the Home Screen with no input (also
  with the watchdog's restarts switched off): never dimmed. Streams paused, connection kept: dimmed (`activeDimmed`,
  the step before the lock) 21 s later and again 56 s after the owner last touched it; resuming the stream lit the
  screen at once. So pausing hands the phone back to its own Auto-Lock: the pause is what lets it lock, and with
  Auto-Lock at Never (the owner's phone) only a Lock press does (R12). Suggestion: after the idle time, pause and,
  as an option, press Lock.
  - Built 2026-12-13 (branch `pause-when-idle`, `phonyscreen/idlepause.py`): setting `idle_pause` (Privacy, "Pause
    when not used": Off / 5 min / 15 min (default) / 1 hour), `lock_on_idle` (Lock the iPhone › When not used,
    off). Input = a key, a click, the wheel, a touch or the pointer moving in the window; not while the phone's
    sound plays, a recording runs, the camera or the tray's pause holds, or it isn't connected. Paused =
    `LeanMirror.idle_paused` (one more reason in `streams_paused`, the tray pause's path), "Paused" over the
    blurred last picture, the tray icon as paused. A click, key, wheel or touch resumes; on the phone (or a key)
    it isn't sent; moving the pointer doesn't resume. Showing it from the tray and a Windows Hello yes resume it.
- [x] **Guided file drop** [R17]: "Drop to send to iPhone" while a file is dragged over the window; after the drop a
  card with "Open Files and paste" doing the steps, and up front that the iPhone names the file itself.
  - Built 2026-12-13 (branch `guided-file-drop`, `phonyscreen/dropin.py`): SDL 2 only hears of a file once it's
    dropped, so an OLE drop target of our own (IDropTarget in ctypes COM on its own STA thread) shows the hint:
    "Drop to send to iPhone" and what a drop does ("The iPhone names it by its type, not “report.pdf”"; pictures
    "Then paste it in any app"; folders refused, with the reason). Only without admin rights (the installed copy):
    Explorer can't reach an elevated window's drop target and it would take the working WM_DROPFILES drop away.
    After the drop reached the phone, a card instead of the toast: **Open Files** (CoreDevice launches Files) and
    **Paste** (Cmd+V, not Ctrl+V's path, which would send Windows' clipboard first) as two buttons, not one: Files
    opens where it was, which may be Recents or Browse, where nothing pastes; the blue one is the next step.
- [x] **Time to picture** [R6]: measure cold and warm starts over USB and Wi-Fi first, then set targets and show two
  or three named steps instead of one status line.
  - Measured 2026-12-13 from the owner's own log (79 starts, 2026-12-01 .. 12-13, the admin helper and since 0.4
    the tunnel service; times from the process start). Wi-Fi, iPhone awake, recent versions: window up ~1.5 s,
    iPhone found ~3.5 s, tunnel up ~8.5 s (**4-6 s for the tunnel**: a new pymobiledevice3 helper process each
    time, its start-up plus the handshake), disk image checked ~10.5 s (**~2 s**, even when it's mounted), sound
    ~12 s, picture ~13 s (the old log had no exact line for it: 0-2 s after the sound). USB (few samples): ~12-18 s,
    the disk image check before the tunnel (~2-5 s), the tunnel ~3-6 s. An asleep iPhone: 20-65 s, waiting for it
    to answer on Wi-Fi ("Unlock it"). Cold (after an iOS update: the disk image is really mounted): not in the
    log apart from setup.
  - Measured with the new log line (owner, 2026-12-13, run from source in an admin terminal, so the window
    comes up later than the installed copy's ~1.5 s): Wi-Fi 17.9 s (window 6.2, found 9.6, connected 15.7,
    picture 17.9), USB 12.6 s (window 3.9, found 6.0, connected 11.3, picture 12.6). Inside them: the Wi-Fi tunnel
    2.8-2.9 s, the disk image check 1.8-2.4 s, the instance check 1.0-1.5 s (once 9.3 s), connected to picture
    1.3-2.2 s.
  - Built (branch `time-to-picture`, `phonyscreen/starttime.py`): the connecting screen shows three steps
    (Finding your iPhone, Connecting, Starting the picture: done ones ticked, the current one spinning) instead of
    the status line; under them only a message that asks something ("Unlock it (or plug it in with USB)"). One log
    line per start: "time to picture: 12.9 s over Wi-Fi (window 1.5 s, found 3.4 s, connected 10.6 s, picture
    12.9 s)", counted from the process start, so real starts measure themselves from now on.
  - Targets (to be met by the follow-ups, owner's OK first): Wi-Fi with the iPhone awake **8 s** (from ~13), USB
    **6 s** (from ~12-18), after an iOS update at most 10 s more. Where the time can come from: the disk image
    check skipped while the iPhone hasn't been updated since it was mounted (~2 s); the tunnel helper started as soon
    as the window opens, or kept warm by the Tunnel service (~2-4 s); the video started without waiting for the
    first battery and screen reads (to check).
  - Faster starts, first round (branch `faster-start`): the disk image asked in-process (MobileImageMounter's
    `is_image_mounted` over the tunnel, 0.2-0.4 s instead of a ~2 s helper process; the helper mounts only when
    it's really missing); connecting (instance check, finding the iPhone, the tunnel) starts on a thread while
    Python loads the window; a saved Wi-Fi address that answers goes straight to the tunnel (no separate UDID
    check); the firewall rule (PowerShell + three netsh runs, ~2.5 s at every admin start) made beside the
    connecting and waited for once the tunnel is up. Measured by the owner (2026-12-14, source, admin terminal,
    before the firewall change): Wi-Fi **10.4-11.0 s** (from 17.9; window 3.9, found 5.4, connected 8.4), USB
    **9.6 s** (from 12.6; window 4.7, found 6.2, connected 8.2). "found" can't come before "window": the early
    thread's steps show once the window draws. Left: Python's start and imports before the launcher logs
    (~0.8 s) and the window (~3 s from source), the tunnel itself (Wi-Fi ~3 s, USB ~2 s), connected to picture
    (1.4-2 s). The installed copy skips the firewall step anyway (the installer makes the rule).
  - Round 2 (branch `faster-start-2`): a tunnel helper loaded ahead of time (`standby.py`: `pmd3-wait` loads
    pymobiledevice3, then waits for its command line; the window's own on admin runs, the Tunnel service's own when
    it starts, and the window starts the service as the search begins), the USB list asked of usbmuxd in-process
    (~0.2 s instead of ~1.1 s), the disk image counted as mounted when the tunnel lists the display service (no
    ask), an earlier PhonyScreen closed while the iPhone is found. The firewall rule is no longer deleted and added
    again at every start, only when it's missing (one Wi-Fi tunnel dropped 1.3 s after that ran beside it).
    Measured by the owner (2026-12-14, source, admin terminal, iPhone asleep with always-on display): **Wi-Fi
    5.3-5.4 s** (window 1.5, found 1.8, connected 3.6), **USB 4.7 s** (window 1.6, found 1.8, connected 3.4):
    both targets met. One more Wi-Fi run took 26 s: the tunnel dropped 2 s in (the firewall change above, or the
    asleep iPhone) and the iPhone didn't answer on Wi-Fi until it was woken. The installed copy (through the
    Tunnel service) to be measured on the next release.
  - The installed 0.7.0's first start (owner, 2026-12-14, right after the update, iPhone asleep): Wi-Fi 8.1 s:
    the window 4.1 s (the first start after an install), the tunnel through the service 2.1 s (0.6.0: 3.9-4.2 s), but
    3 s finding the iPhone: the 1.5 s check of its saved address got no answer, the next try did at once. Fixed
    (branch `wifi-wake-knock`): `discovery.knock` tries again every 0.4 s.
  - The installed 0.7.1's first start (same day, iPhone asleep): 12.7 s. The knock got no answer in 2 s, the scan
    found the iPhone at the same address 5.3 s later. Knocking now lasts up to 4.5 s (`KNOCK_SECONDS`).

## 10. v0.7.3: second UX review 🔨

Added 2026-12-14 from the owner's second UX review (of v0.7.2: findings N1-N10). Its main point: the interface has
caught up, the evidence hasn't (one user, one PC, one iPhone; four releases in ~15 hours). So a small polish release,
the public page and the foundations come before agent mode. One branch and PR each, in this order.

- [x] **Privacy page by moment** [N3]: one row per moment instead of a pause group and a lock group (where "when
  hidden" and "when not used" each showed twice). Share clipboard and message text first, then "When you step
  away" under "Mirroring keeps the iPhone awake": when Windows locks (lock), when hidden in the tray (keep
  mirroring / pause / pause and lock), when not used (off / 5 / 15 / 60 min, and lock), when PhonyScreen quits
  (lock), Windows Hello. Saved settings carried over.
  - Built 2026-12-14 (branch `privacy-by-moment`): the two switches `tray_pause` and `lock_on_hide` became one
    setting `when_hidden` (Keep on / Pause / Lock; Lock pauses too: a locked iPhone needs no picture), mapped from
    saved settings; "Lock as it pauses" shows only while the idle pause is on. Checked as drawings in both themes
    at 100 % and 150 %, and with window tests for each choice.
- [x] **Idle pause and mini mode** [N4]: mini mode is for glancing, so no click arrives and a map or a timer went
  blank after 15 minutes. The idle time doesn't count in mini mode (walking away is covered by Windows locking).
  - Built 2026-12-14 (branch `idle-mini-mode`): no idle time in mini mode; a pause from the full window ends on
    going into mini mode (the tray menu, which isn't input in the window); the hint says "Not in mini mode or
    while sound plays". The review's open case (paused by "When not used", then hidden with "Lock"): the screen
    state keeps coming during a pause (the display monitor isn't one of the streams; the R14 phone test logged
    `activeDimmed` while paused), so the lock presses when the screen is on.
  - Fix (branch `fix-idle-mini-hidden`): mini mode is exempt only while it shows; hidden in the tray with "Keep on"
    it paused never (the iPhone stayed awake), now after the idle time as before.
- [x] **Bar and update signals** [N5]: "Hide the bar" becomes Off / In mini mode / Always, "In mini mode" the
  default (the case it was built for). An available update also shows on the tray icon and as "Update available"
  in the tray menu, since a faded bar hides the settings button's dot.
  - Built 2026-12-14 (branch `bar-and-update-signals`): setting `hide_bar` replaces `pill_autohide` (on -> Always,
    off -> In mini mode: a change for everyone who never turned it on, said in the changelog). The tray: a blue dot
    in the icon's top-right corner over whichever state it shows (a clear ring around it), "Update available" as a
    tooltip line and a menu item opening Settings › About.
- [x] **"⋯" menu in groups** [N6]: on the iPhone (Open an app, Control Center, Notification Center), tools
  (Screenshot, Record, Rotate, Mini mode), then Gestures and keys, with dividers.
  - Built 2026-12-14 (branch `menu-groups`): `chrome.MENU_GROUPS`, a 9 px gap with a hairline before each group
    but the first (`menu_dividers`).
- [x] **Small things** [N10]: "Your iPhone is locked" gets its own short section in SETUP.md for Get help (it opened
  the Trust section); no support card in a session that had a connection failure.
  - Built 2026-12-14: SETUP.md "iPhone is locked" (docs PR, branch `docs-setup-locked`), then Get help pointing at it
    and the support card skipped after an error or a reconnect before it showed (branch `locked-help-support`).
- [x] **Animated gesture tiles** (owner 2026-12-14): in Settings › Input, the tile under the pointer plays its
  gesture on a loop (~1.5-2 s, a short rest): the fingertip or pointer on its real path with a fading trail, a
  ring for a press, the mouse button or touchpad fingers lit, and the effect on the phone (content scrolling, the
  app shrinking Home, the rest then the cards for App Switcher, the page sliding Back, content growing for Zoom).
  Timings follow the real thresholds (0.3 s rest, 0.6 s hold). Only the hovered tile moves; still with Windows'
  Animation effects off. Frames drawn once and kept, ~30 fps only while hovering, only the tile redrawn: the
  phone's frame rate must not change (measured). Three tiles first as clips for the owner's OK on the look
  (Scroll on the touchpad, Home with the mouse, App Switcher on the touchscreen), then the rest.
  - Samples reviewed in two rounds (2026-12-14): the rest frame is the still; resets a plain cross-fade; the
    guide arrow leaves once the motion has passed; countable cards; the phone beside the touchpad with one landmark
    that travels most of its height (its still too). Built (branch `gesture-tile-animation`, `phonyscreen/tileanim.py`):
    all 26 tiles; mouse and touchpad tiles show the phone beside the device. Measured on the owner's PC: 0.2-0.8 ms a
    frame at 100 % (2.5 ms at 150 %) on a worker, the window thread's timing unchanged while it draws, 14 us to copy a
    frame; the Input page's first drawing +8-13 ms (stills drawn ahead when Settings opens).
  - Review of #206: the cross-fade weights add up to one (unchanged parts dimmed by a quarter at each reset); the
    panel's pixels go under each frame (the tile's soft corners hardened while it played); frames released when
    Settings closes or leaves Input (~20-35 MB kept all session before); a touchscreen tap on a tile plays it.
  - Review of all 26 clips: where the finger is on the phone itself (Scroll, Pinch) the page's picture is light grey,
    not blue; a hold on two touchpad fingers fills a pill round both (one ring round two dots read as a face).
- [x] **Release checklist** [N2]: a fixed ten-minute hand pass in docs/RELEASING.md before each tag (open, lock,
  tray and back, mini mode, Settings, a file drop, a notification). Then 0.7.3.
  - Written 2026-12-14 (branch `docs-hand-pass`): docs/RELEASING.md "The hand pass before a tag": by the owner, on
    the installed build of the version bump (CI's setup artifact), a pass condition per step, a "new in this release"
    block rewritten per version, the result as one line in the version-bump PR and the release notes.
- [x] **Phone checks** (in the phone tests above, asked first): do Cmd+1 to 9 do anything in iPhone apps (Safari
  first); Ctrl+4 (Control Center) in a landscape app.
  - Phone test 2026-12-14 (owner's OK, Wi-Fi, iOS 27, the test driver; two Safari tabs of our own on example.com
    and iana.org, the owner's tabs never looked at, ours closed again): **Safari uses them**: Cmd+1 .. Cmd+8 go to
    that tab, Cmd+9 to the last one. With the default shortcut keys Ctrl + numbers are PhonyScreen's own, so Safari's
    tab keys need Settings › Input › Shortcut keys: F keys only. Cmd+T opens a tab and Cmd+W closes one; a new tab
    doesn't focus the address field by itself (Cmd+L does).
  - **Ctrl+4 opens Control Center in a landscape app, both ways round** (Safari, the iPhone lying on either side):
    its swipe down from the top right in portrait coordinates is enough. The picture stays in the panel's portrait
    shape, the app turned inside it. Notification Center (Ctrl+5) not tried: it shows the owner's notifications.
- **Alongside: first-run test with outsiders** [N1]: five people, no help, from the GitHub page to a picture,
  noting where each stops (SmartScreen, Developer Mode). Devices the owner's setup can't cover: an x64 PC,
  Windows 10, 125 % / 150 % scaling, a second monitor, another iPhone shape. A one-page tester brief from Claude;
  the testers from the owner. What they hit decides code signing (R1, in the ideas).
  - Brief and observer's sheet written 2026-12-14 (the owner's review drafted them): docs/TESTER-BRIEF.md (for each
    tester; it doesn't mention SmartScreen, so that stage stays a real test) and docs/TEST-OBSERVATION.md (rules, the
    17 stages, the tally and the decision rules: two or more of five stopping at SmartScreen = sign the installer).

- [x] **After 0.7.3** (small, noted in review): Settings › General, "Copy photos as" sits tight under the screenshots
  folder's path, with less room above it than other rows have. Done 2026-12-15 with Settings › Input's layout slips:
  a labelled choice gets the same room above it under a button's hint or a key row as under a note
  (`panel.space_before`; `tests/test_settings_layout.py`).
- **After 0.7.3** (seen once in the hand pass, 2026-12-14; known issue #241): a dropped PDF on the iPhone's clipboard was replaced by
  Windows' clipboard text (658 characters) within ~20 s, so Files pasted a "text" file. The first drop after a start,
  just after the Windows Hello prompt; the monitor logged no change after that drop (it did after the next two), then
  "phone clipboard changed (658 chars of text)" 30 s later. Two more drops with the same steps (Open Files, wait,
  right-click, Paste) pasted the PDF. Find which write put the text back (start-up push, the pull on focus lost, a
  late SET).
- [x] **0.7.4** (2026-12-15, the review's follow-ups and known issues): Settings › Help (Report an issue with a cleaned
  log and a card, Known issues, Setup guide, Gestures and keys; #219-#228), rotate in mini mode both ways (#224, #231),
  Settings › Input's layout slips (#230), and fixes: the crash when the iPhone turned while minimized (#226, #233),
  phone copies with their text further down (#229), background tasks ended mid-way (#227), the "⋯" menu reopening and
  its tooltip running off the phone (#231).
- **After 0.7.4** (the 0.7.4 hand pass; known issue #240): a connection that drops while PhonyScreen runs and can't come back (the
  iPhone's Wi-Fi turned off) stays on "Reconnecting to your iPhone" for good, retrying every 15 s: no reason, no Try
  again, Get help or Report an issue (the "Couldn't connect" screen only shows before the first picture). After
  ~30 s of failed tries, show why and those buttons over the blurred picture. Done in #244 (0.7.5): "Couldn't
  reconnect" 30 s after the drop, also while the first Wi-Fi search runs, with Try again always there.
- **After 0.7.4** (owner): log the iPhone's model and iOS version once per connection ("connected: iPhone 17, iOS
  27.3 (24C69)"): it would have answered on the spot whether the iPhone had updated. Done in #248 (0.7.5).
- **After 0.7.4** (owner, 2026-12-15; known issue #239): Windows Hello's prompt ended in an error (`0x80098044`) after the window went
  into the tray and came back within ~50 ms while the prompt was up, and the iPhone showed with "Couldn't ask Windows
  Hello, so the iPhone shows without it". Hiding to the tray doesn't cancel an open request, and any error uncovers
  the phone (`hello.Gate.result`). Fix: hiding cancels the request (covered, asked again on the return); a one-off
  error keeps the cover with "Click to try again"; the phone shows without Hello only when the availability check says
  it isn't set up. Seen twice in the owner's log that day, out of ~17 asks. Fixed in #243 (docs/FINDINGS.md #28).
- **After 0.7.4** (owner, 2026-12-16; follow-up of #239, docs/FINDINGS.md #28): a key press or a click on our tray
  icon while PhonyScreen's Windows Hello dialog is up makes the answer fail (`0x80098044`); clicking the desktop
  doesn't, and a windowless prompt from another process verified after a Shift press. Test a plain Win32 owner window plus Shift (the window-owned API, or our pygame
  window?), then decide whether the windowless prompt (`RequestVerificationAsync`) is a better default: its dialog
  can open behind other windows. Also (2026-12-16, #244's hand test, an admin run from source started in mini mode):
  three face or fingerprint approvals in a row, no key pressed, came back `0x80098044`, and since that answer never
  counts toward the three errors, the iPhone stayed covered until the run was closed (the Privacy switch asks Hello
  too); the next run verified at once. Since #250 (0.7.5; owner's design): after 2 interrupted answers in a row the
  next request uses the windowless prompt (`RequestVerificationAsync`), and a yes goes back to the window's; still
  never counted toward the three errors. Open: why the window's prompt fails at all.
- [x] **0.7.5** (2026-12-16, known issues): "Couldn't reconnect" with why and a way out when a dropped connection
  doesn't come back (#240, #244), Windows Hello keeps the iPhone covered when asking fails (#239, #243) and asks with
  its windowless prompt after two failed answers in a row (#250), and the iPhone's model and iOS version in the log
  once per connection (#248).
- **Later, low priority** (review of #233): back from the taskbar after the iPhone turned while PhonyScreen was
  minimized, the window opens in its new shape but black during Windows' restore animation (~0.3 s, measured): there
  is no picture of the new size until the first frame. Only after such a turn; an ordinary restore isn't affected.

## 10b. 0.8.0: controls polish and Apple HIG check ✅

Added 2026-12-18 (owner): the settings controls and the Photos panel should feel like Apple's own (macOS iPhone
Mirroring, iOS), never at the cost of the phone's frame rate. Before §11 because the README's screenshots come after
it. One branch and PR each, in this order; one minor version once all are in.

Rules for all of them: one small module for the UI animations (`phonyscreen/uianim.py`); its spring is morphplan's
(`SPRING_RESPONSE` 0.32 s, `SPRING_DAMPING` 0.8: on a 20 px knob the 1.5 % overshoot is 0.3 px), but it keeps its
position and speed, so a new click retargets from where the animation is, never jumps (morphplan's `spring` always
starts at rest); hover and press are short fades (~120 ms), `settle` being too slow for them. Windows' Animation
effects off = instant. Touchscreen taps animate like clicks. While a control moves, the cached panel is drawn with a
hole where it is and only the control's rect goes to the screen (like `show_tile_frame`); the window thread's cost per
frame and the phone's shown fps while animating are measured on the phone for each PR and written in its
description.

- [x] **Switches** (`polish-toggle-spring`): pressing stretches the knob toward the way it will move; letting go flips
  the setting and the knob glides on the spring and settles round; the track cross-fades `CONTROL_OFF` <-> `GREEN`. A
  click on the row's label glides without the stretch. Pressing, dragging off the control and letting go changes
  nothing (as Apple's; later dropped to match iOS 27, see the iPhone's switch below). The flip moves from the
  press to the release. Also the Notifications per-app switches.
- [x] **The iPhone's switch** (`polish-ios-switch`, owner 2026-12-18, before the segments): measured from the mirrored
  iPhone (iOS 27, Settings › Control Center, the 3x picture): track 63 x 28 pt, a 37 x 24 pt capsule knob 2 pt in;
  pressed, the knob becomes a glass lens ~1.6 times its size, over the track's edges, showing the track a little
  smaller inside, a light rim. Seen on the iPhone too: pressing its switch, dragging the finger far off and letting
  go still flipped it, so ours does the same now (owner: match iOS 27; #254's cancel on drag-off is gone), and a
  knob dragged sideways goes to that side, letting go keeping it. Ours, after the owner tried it: those proportions,
  but **22 px tall at 100 % next to 14 px words** (owner's pick of 20 / 22 / 24 px: 28 px looked large in a
  pointer-first panel; the whole row is the target), its size taken from the words' own px size so the two stay in
  proportion at every Windows scale (made from the scale apart, they drifted ~5 % from one scale to the next); **no
  glass lens** (with a pointer it read as a panel popping up): pressed, the knob only widens toward the way it will
  go, then glides back to its width, purely sideways (a 10 % squash in height made it move up and down: owner; its
  top and height are now fixed in every frame, tested); the pressed knob's shapes drawn ahead when Settings opens (the first press
  cost up to 5 ms in #254's check). Windows' per-monitor scale is the one size signal (no screen-size rule).
- [x] **Segmented choices** (`polish-segment-glide`): one drawing for Settings' choices and the Photos tabs
  (`phonyscreen/segmented.py`) in the iPhone's look, measured from the mirrored iPhone (iOS 27, the App Store's Top
  Charts, dark): a capsule track (32 on a black page, a light rim), the thumb a capsule set in by a twelfth of the
  track's height and **darker** than the track in dark (10), the words alike selected or not, a pressed segment's
  words dimmed to ~72 %. Not copied: its glass morph while switching and the ~2 % growth on press. The light colours
  couldn't be captured (the iPhone's Light switch didn't take, also by the owner's finger): iOS's standard light
  look, a white thumb with a soft shadow and a hairline rim (owner, after a first look: "All" in Photos was nearly
  invisible). Ours for a pointer: **26 px next to 12 px words at 100 %** (owner's pick of 24 / 26 / 28), from the
  words' px size like the switch; the words not selected in `TEXT_SOFT`, the selected in `TEXT` (owner). The thumb
  slides on the spring and changes width between segments of different sizes, only sideways (its top and height
  fixed; `tests/test_segmented.py` checks every frame at 100-200 %, both themes, and fails on a 1 px bob), never
  past the track's ends (the spring's overshoot squeezes it a px there); each word changes as the thumb passes. A
  choice changes on release over its track. Dragging (owner, after trying it: "drag the pill"): pressed and moved,
  the thumb glides to the segment under the pointer, segment by segment, nothing applied until the release (Phone
  size, Theme), which picks the segment under the thumb; dragged off the track it glides back to the current choice
  and letting go there changes nothing. Phone size waits for its thumb (owner: on a click the resize morph took the
  window's picture with the thumb still on the old size, so the glide never showed): the choice shows at once
  (`SettingsPanel.show_choice`), the window resizes once the thumb has arrived or after `viewer.SIZE_AFTER_GLIDE`
  0.2 s (within 1 % there); `tests/test_size_choice_morph.py` checks the morph's picture after a click and a drag. The Photos tabs are the same control (28 -> 26 px, the whole track's height their target: HIG c).
  Also (owner, same review): the light theme's off switch track darker (`CONTROL_OFF` 200 -> 188).
  `tests/test_settings_layout.py` checks every bar and its words fit at 100-200 % in both themes.
- [x] **Hover and press** (`polish-hover-press`): hover fills fade in and out (`uianim.HOVER_FADE` 0.12 s, eased
  out; a quick in-out retargets, never jumps) on the settings panel (pages, choices, chips, buttons, the fold,
  a picture's words), the Photos panel (tiles, tabs, Save / Try again) and the pill bar's buttons; a page, button or
  chip held down dims a little (`style.PRESS_DIM`, in 0.08 s, out 0.15 s; no glass), and the pill's buttons too
  (`chrome.PRESS_DIM_ALPHA`). They **act on release** (owner, after trying the first version: like macOS and iOS):
  Settings' pages, buttons, chips and the Developer fold, Photos' Save and Try again, the pill's buttons; let go
  over the same item = it acts, dragged off it first = nothing (the dim fades out off it, back on it comes back);
  touch the same. Moving the window by the pill's empty part still starts at once. The cached panels cross-fade only where the
  hover or press moved (`uianim.CacheFade`, `viewer.hover_rects`: the item before and after, gesture tiles left to
  their own fade); the pill redraws alone (`bar_levels`). Only those rects go to the screen (a window test checks a
  hover sends nothing bigger than the item). Phone check: no frames lost, a fade frame ~0.14 ms.
- [x] **Theme cross-fade** (`polish-theme-fade`): `uianim.THEME_FADE` 0.22 s of the settings panel (and the Photos
  panel) and the setup window, from the old theme's picture to the new one, also when Auto follows Windows; no
  wipe. The shadow's panel hairline (`shadow.EDGE_PANEL`) changes half-way through (`theme_change["shadow_at"]`);
  the gesture tiles' stills are keyed by theme already (`tileanim.CACHE`). The fading picture is laid on an opaque
  colour (`CacheFade.start(under=)`: ~3 times faster to blend, 0.8 ms against 2.4 ms a frame at 150 %), and a fade
  the panel is redrawn under for another reason carries on (`CacheFade.carry_on`; it used to end at once); a
  whole-panel fade draws at most 30 times a second (`viewer.FADE_PACE`). Controls in motion fade with the panel
  (owner: the Theme bar jumped to the new theme while the rest faded): in a theme fade they're drawn in the new
  theme first and the old picture fades over them with the rest (`viewer.fade_with_live`; under a hover fade they
  stay on top). Phone check (theme switched every 0.7 s
  while the iPhone's list scrolled): 20.4 % of frames not shown, the same as with the fade off (20.2 %); 8-10 %
  without switching. The cost is the panel's full redraw at each switch (~20 ms at 150 %), there before this PR.
  Animation effects off: at once. `tests/test_theme_fade.py`.
- [x] **Photos panel** (`polish-photos-fades`): a thumbnail fades in over its grey tile as it arrives
  (`uianim.THUMB_FADE` 0.2 s, from how the tile looked grey: a video's play mark, a hover shade), only those tiles
  sent to the screen; a tile first drawn with its picture, or scrolled past, doesn't fade. Switching tab cross-fades
  the grid below the tabs (`GRID_FADE` 0.2 s, laid on the panel's colour, at most 30 frames a second); the tabs'
  thumb glides on top at full rate. A thumbnail's arrival now redraws by itself (before, a still iPhone sent no frame
  to redraw with and new thumbnails waited for the next one). Phone check (Wi-Fi, the iPhone's Settings scrolled,
  every tab's first page loaded first; fades on / off): frames not shown 0.7 / 0.2 % before, 1.0 / 0.7 % with the tab
  switched every 0.7 s, 2.7 / 1.2 % while new rows' thumbnails loaded, 1.2 / 0.0 % after: in the noise. A thumbnail
  fade frame ~0.16 ms, a grid fade frame ~1.1 ms (p95 7.8 ms). Switching tab costs ~10 shown fps with or without
  the fade (the panel's full redraw). Animation effects off: at once. `tests/test_photos_fades.py`.
- [x] **About › Developer** (`polish-fold-height`): opens and closes with a height animation: the section's
  openness on the spring (`uianim.Disclosure`, ~0.3 s, no overshoot), the rows below sliding straight down and back,
  the section uncovered from the top and fading in, the arrow turning from > to v (`panel.draw_fold_arrow`; at rest
  the old drawing). Drawn from the open picture cut once, in the rows' column (never the panel's rounded corners):
  only that area and the arrow go to the screen. A page that scrolls opens at once. The first phone run found it
  never moved: the About page's connection details (frame rate) change all the time, so the panel was never
  redrawn for the fold alone; it now starts whenever the folds changed and the fold's place didn't (a window test
  changes a detail at every drawing). Phone check (Wi-Fi, the iPhone's Settings scrolled, the fold clicked every
  0.7 s; motion on / off): frames not shown 11.8 / 9.2 % before, 12.8 / 10.6 % while it opened and closed, 12.2 /
  12.3 % after: in the noise; a fold frame 0.27 ms (p95 0.8). Animation effects off: at once.
  `tests/test_fold_motion.py`.
- [x] **Support PhonyScreen: steam on hover** (`polish-steam-hover`; owner's pick of two versions shown as a GIF and
  a frame strip: "rising wisps", not "swaying in place"): over Settings › About's "Support PhonyScreen" and the
  support card's Support button, two wisps rise off the cup, wavering gently, fading in at the rim and out at the
  top, half a loop apart (`steam.py`); it eases in from the still icon and back into it when the pointer leaves, the
  wisps rising on while they fade (no snap, no freeze); a touch tap plays one loop. Tuned against shimmer (a ~1 px
  wisp moving by fractions of a pixel pulses; owner: slower or shorter rather than busier): 2.2 s instead of 1.5,
  a shorter rise and a calmer waver, 7.8 -> 2.7 % change per frame at 16 px, 2.6 % on the real window at 150 %
  (captured frame by frame). That capture also caught a flicker: the button's hover fade reached the screen with
  the cached still icon in it and the steam a moment later; the steam is now drawn into the fade's frame (a window
  test checks the icon's shape at every update). Only the icon's box is drawn, at its own pace; settled, the still
  icon is put back once and nothing more is drawn; pictures drawn ahead on a worker. The support card's buttons now
  light up when the pointer reaches them (before: on the next phone frame). Phone check (Wi-Fi, the iPhone's
  Settings scrolled, the pointer resting on the button; steam on / off): frames not shown 10.8 / 12.8 % before,
  10.9 / 13.3 % while it steamed, 12.2 / 15.1 % after: in the noise; a steam frame 0.09 ms (p95 0.2). Animation
  effects off: the still icon. `tests/test_steam.py`.
- [x] **HIG colours** (`polish-hig-colors`): light `GREEN` (40,190,80) -> Apple's systemGreen (52,199,89); light
  `MUTED` (108,108,116) -> (100,100,107) (4.18-4.5:1 on the choice bar, buttons and the page list; >= 4.8:1 after);
  the selected page's label semibold (white on blue is 3.65:1 at 13 px; Apple's table allows 3:1 for bold). Done as shown to the owner (before / after at 150 %, both
  themes): light `MUTED` on the choice bars, buttons and the page list 4.18-4.50 -> 4.72-5.07:1 (the external-link
  arrow on a hovered button 4.47:1: a picture, 3:1 is enough). Phone check (Wi-Fi, the iPhone's Settings scrolled,
  PhonyScreen's Settings switching page every 0.7 s; this branch / `main`): frames not shown 11.6 / 12.9 % before,
  7.1 / 17.2 % while switching, 6.3 / 12.4 % after: in the noise.
- [x] **The first click on a fading pill** (`fix-pill-first-click`, owner 2026-12-18): with PhonyScreen inactive,
  the first click on the pill's Settings button showed the tooltip but did nothing, the second opened Settings. Not
  #260's act-on-release: with "Hide the bar" on Always (or in mini mode) the pill fades in on a click-through
  overlay and rejoins the window's shape only ~0.35 s later, so an early click went to the window behind (real
  clicks: 0.15 s after the pointer arrived missed, 0.35 s acted). Owner's pick of two: a catcher window over the
  pill's place while it fades (`pillcatch.py`), so such a click reaches PhonyScreen; fully hidden, clicks pass
  through as before. Real clicks at 0.05 / 0.15 / 0.3 s, Always and mini mode: all acted. The pointer is looked at
  every 25 ms while the pill is hidden (60 before). Phone check (Wi-Fi, mini mode, "Hide the bar"
  Always, the pill fading out and in every ~3.4 s while the iPhone's Settings list scrolls, the pointer simulated;
  this branch / `main`): no frame lost in either (0-0.2 %); the shown fps followed what the iPhone sent (a second
  branch run 43.8 fps while fading, `main` 44.9). `tests/test_pill_catch.py`.

**HIG check** (2026-12-18; Apple's pages Toggles, Segmented controls, Buttons, Motion, Color, Dark Mode,
Accessibility, read that day; Apple's colour values checked in the page's data). The owner picked every proposal.

| | What we do | What the HIG says | Decision |
|---|---|---|---|
| a | The selected choice is a blue fill with white text | iOS and current macOS show a neutral raised thumb | Neutral thumb (segment glide PR) |
| b | `ACCENT` (10,132,255) in both themes | systemBlue (0,136,255) light / (0,145,255) dark, one set for all platforms since the Liquid Glass update | Keep ours: a few units off, and white text on it is 3.65:1 against Apple's 3.52 / 3.23 |
| b | `GREEN` dark (48,209,88), light (40,190,80) | systemGreen dark (48,209,88), light (52,199,89) | Light to Apple's |
| c | Photos tabs 22 px, Settings' choices 26 px, pages and buttons 32-34 px | at least 28 x 28 pt (macOS and iOS), 44 pt the iOS default | Photos bar to 32 px, its hits the whole bar |
| d | Light `MUTED` 4.18-4.50:1 on the choice bar, buttons and the page list (dark 4.9-6.3) | 4.5:1 for text up to 17 pt, both appearances | Darker light `MUTED` |
| d | `TEXT_OFF` 1.8-3.0:1 | disabled controls are exempt | Keep |
| d | Light theme's selected page: white on blue, 3.65:1, 13 px regular | 4.5:1, or 3:1 for bold text | Semibold label |
| - | No pressed state on buttons | "Always include a press state for a custom button" | Hover and press PR |
| - | Animation effects off = instant | make motion optional, respect Reduce Motion | Already so |
| - | Switches in list rows; choices as wide as their words | switches belong in list rows; segments "usually equal in width" | Keep (word-sized choices: owner, 0.7.3) |
| e | No keyboard focus or Tab in the panel or setup | let people use the keyboard alone | Stays with §12 R20 |

## 10d. 0.8.1: follow-ups after the controls polish ✅

Planned 2026-12-18 (owner): after 0.8.0. The first three items were 10b's "after this round" notes.

- [x] **Phone frames that never reach the screen** (owner 2026-12-18, investigate only, no fix
  yet): with nothing animating in the window, 6-11 % of the frames the decoder converted for display were never
  shown (phone checks of #254 and #256: Wi-Fi, the iPhone's Settings scrolled; ~30-40 fps shown). Find where they're
  lost and whether it's fixable without costing anything else.
  - **First lead: Settings › About redraws the whole panel on every live value** (owner 2026-12-18, after the
    Developer fold's phone check, QR codes off): with About open and nothing animating, 9-16 % of frames weren't
    shown, against 0.2-1.2 % with the Photos panel open an hour earlier. About shows the connection's live values
    (the frame rate changes every few frames), and any change redraws the whole settings panel (~20 ms at 150 %)
    again and again. Measure About against another page; if that's it, redraw only the rows that changed.
  - **Second lead: QR codes on vs off** (owner 2026-12-18, after #263's phone check): that check's runs lost
    0.2-1.2 % of frames with nothing animating (fades on and off alike), against 6-10 % in the earlier checks the
    same day. QR codes is off in the dev runs' settings now and was on in the earlier ones. Measure QR codes on
    throughout against off throughout, on the same iPhone screen (Settings scrolled, Wi-Fi), nothing else changed.
  - **First: the QR scanner** (`qrscan.QrScanner.offer` from the window loop; QR codes is on by default). In #256's
    phone check, clicking QR codes on and off every 0.7 s lost 12-14 % of frames against 6-10 % without (three
    runs), while clicking a switch with no effect ("Snap to a corner") changed nothing (7.1 % against 7.5 / 7.7 %).
    QR codes was on in every comparison run, so what's measured so far is the switching on and off (the scanner
    starting and stopping); a run with it off throughout against on throughout is the first thing to measure.
  - Then: the window loop waking late after NEWFRAME, a frame replacing the slot before the window took it, the
    0.1 s rule in `LeanDecoder`, the loop's other work between frames.
  - **Found (2026-12-19): the settings panel, on every page, not the QR scanner.** The frame rate was part of the
    panel's cache key on all pages, so the whole panel was drawn again ~12 times a second. On the iPhone a turn of the
    window loop takes 6-7 ms, with a panel redraw ~25 ms; a frame with another 17 ms behind it is lost then. With a
    fake phone (the real window loop, one seeded frame pattern, four runs): 6.0 % not shown on About, 5.3 % on General;
    frozen value ~1 %; Settings closed 0.2 %; QR codes on or off no clear difference. The Photos panel never used that
    key, which is why it looked better in #263's check.
  - **Built:** only the changed connection rows are drawn, on About alone (`SettingsPanel.draw_values`; 0.0 / 0.2 % in
    the prototype). Updating at most twice a second was left out (owner): 1.9 / 1.5 % alone, no gain on top. And the
    PC's inputs were detected on every frame with Settings open (~2 ms), their saved answer being made anew each turn.
  - **Phone check (2026-12-19, Wi-Fi, each version twice, the second time in reverse order):** full panel redraws 10.5 a
    second -> 0, a turn of the window loop on About 25.5 -> 10.6 ms (p90), frames not shown on About 1.6 -> 0.2 %, on
    General 1.4 -> 0.3 %, Settings closed 0.3 / 0.2 %.
  - **Frames the decoder skips: measured (2026-12-20)**, on the installed native Arm64 build over its own tunnel
    service (the owner asked for it whatever the Video line said). `LeanDecoder` skips a picture when another is
    already waiting and one was shown less than 0.1 s ago. It has time to spare (decode ~4 ms, convert ~3 ms, thread
    22-44 % busy), and 10 minutes didn't slow it. Skips come from frames that arrive bunched.
    - Really scrolled (a paced finger): 3 % skipped over Wi-Fi, 4 % over USB, ~55 of 57 frames a second shown.
      #280's phone check hardly scrolled: its wheel turned faster than a hand can, and the moves piled up.
    - Left alone on a list: 25-50 % skipped over Wi-Fi, under 0.3 % over USB. The iPhone's frames are one packet each
      then. The PC isn't the cause: the same on the charger (Windows' Wi-Fi power saving off) and on battery
      (Medium), with Windows' media streaming mode on, and with 35 pings a second to the router.
    - Only questions the iPhone must answer even it out: 10-20 a second leave 15-24 %, 30 a second 3-5 %, 40-50
      0-3 %. One-way RTCP reports do nothing, even 40 a second. Likely, not proven: the iPhone sends its smallest
      packets in batches.
    - Those pictures show next to nothing new: 88-93 % were the same as the one before, all changed under 0.1 % of
      their pixels. The Home Screen: 5 % skipped (the iPhone sends ~43 a second there).
    - A playing video (YouTube, 60 s each way): 3.6 % skipped with nothing sent, 2.7 % with 30 questions a second;
      skipped pictures that had changed: 87 and 81 of 3,600.
  - **Keeping Wi-Fi awake: tested and dropped** (owner's condition, 2026-12-20): it saves pictures that look the same,
    and would cost 30 questions a second, iPhone battery (not measured) and a dependency on how iOS sends over Wi-Fi.
    Not tested: something small that moves, such as a loading spinner.
- [x] **Mouse wheel: a fast spin runs on** (found and fixed 2026-12-20): 20 notches in one second kept the list moving
  2.2-2.9 s after the last notch. Two causes, both once the virtual finger runs out of screen and grips again.
  - `WheelScroll` kept aiming from the old finger position, off the screen, so every further notch lifted and gripped
    once more (~0.13 s each). The rest of the way is now measured from the new grip.
  - The new grip landed 28 pt from the edge, and the iPhone's Settings ignored it: 28-90 pt did nothing, 130 pt worked,
    the gap before it made no difference. Likely the app's bars at the top and bottom. The wheel now grips again
    `REGRIP_PT` 150 pt in. With only the first cause fixed, 20 notches moved the list 0.46 screens.
  - On the iPhone, old -> new: 8 notches (0.76 screens asked) 0.46 -> 0.71; 14 (1.33 asked) done 1.8-2.1 s -> 0.4-0.8 s
    after the last notch; 20 2.8 s -> 0.8-1.0 s. 1 and 3 notches the same.
  - A free-spinning wheel (100 notches a second) gets at most `MAX_BEHIND` 0.7 s behind; notches past that add nothing.
    If fast spins feel too short next to Apple's iPhone Mirroring (owner to judge), a mild speed-up is its own PR.
- [x] **An adaptive picture buffer, with a switch** (owner 2026-12-20): hold
  a picture only as long as the arrivals vary, at most 50 ms. Replayed on the recorded scrolling at 60 Hz (the owner's
  screen): 55 new pictures a second instead of 50, jumps over 34 ms 0.8 a second instead of 1.8, ~16 ms typical added
  delay (28 ms for 1 in 100). Skipping only when 3 or more wait gave nothing there (50), a fixed 50 ms buffer 57 at
  ~36 ms. One PR.
  - Built (`pacing.py`): Settings › About › Developer › Smooth out the picture. It reads the iPhone's own RTP
    timestamps (24,000 a second on iOS 27.3); a clock that runs differently holds nothing.
  - On the iPhone over Wi-Fi (native Arm64, scrolled steadily, 60 Hz, 3 x 40 s each way), off -> on: 44.9 -> 50.8 new
    pictures a second, 4.2 -> 2.2 jumps over 34 ms a second, typical delay 10 -> 24 ms, 1 in 100 29 -> 48 ms, longest
    hold 45 ms. Less than the replay of the earlier recordings; why isn't known.
  - **On by default** (owner 2026-12-20: can't feel the delay when typing, dragging or tapping); the switch stays.
- [x] **Say when PhonyScreen's own files are damaged** (owner 2026-12-19). A setup cancelled at "Access is denied"
  left 181 of the installed copy's 2,308 files. The open window went on from memory; its next connection failed every
  time with `PackageNotFoundError: No package metadata was found for pyimg4`, while the screen blamed Wi-Fi.
  - "Couldn't connect" / "Couldn't reconnect" say **"PhonyScreen's files are damaged. Run the setup again."** with a
    button to the download page (https://www.froglead.com/phonyscreen), instead of a Wi-Fi or iPhone
    message. A new `connectproblem.Problem` with its own button (`overlays._failure`, `connect_failure_action`),
    matched in `explain` for `PackageNotFoundError`, `ModuleNotFoundError` / `ImportError` and a missing DLL.
  - `explain` alone can't see it: the error is printed by the tunnel helper, another process, and the window only got
    "no tunnel after 45 s", then "Couldn't reach your iPhone over Wi-Fi". `launcher._start_tunnel` has to recognise it
    in the helper's output and raise an error of its own, which the Wi-Fi and USB paths pass on unchanged.
  - The helper printed the error at once but didn't exit, so each try took the full 45 s: find out why (likely a crash
    message box nobody can see, from the Tunnel service) and stop waiting as soon as the error is there. Trying again
    can't help, so no countdown either.
  - At start-up too if it's cheap: for example the build's version file and the metadata of a few packages, or a file
    list written by the build (time it first; it mustn't slow the start). A window that can't load its own modules
    never reaches that screen: its crash box should say the same.
  - Test: a missing package (no metadata, and no module) in the helper's output gives this message on both screens,
    and a real Wi-Fi failure still gives the Wi-Fi one.
  - An import error alone isn't damage (owner's review, 2026-12-19): the build's file list is asked first, and with
    every file there it stays an ordinary error with the tries going on (`damaged.confirms`; the log says so).
  - Built 2026-12-19 (`damaged.py`). Why the helper didn't exit: PyInstaller's own "Unhandled exception in script"
    box, reproduced on a copy of the installed 0.8.0 without pyimg4's metadata (error after 0.8 s, then the box).
    Helpers now print the error and end; one that is held anyway (python313.dll missing: the exe's own box, with
    no output) is ended once the build's file list (`phonyscreen-files.txt`, 23 ms for 2,305 files) shows damage.
    The start isn't checked ahead: a missing file that isn't needed must not stop a mirror that works. A copy
    whose window can't load says it in a message box; without python313.dll only the exe's own box can show.

The earbuds, the flaky tests, the lost CI machines and the watch items moved to 10f (owner 2026-12-20).

## 10f. 0.8.2: what 0.8.1 left ✅

Planned 2026-12-20 (owner), from 10d. In this order; findings before any fix. Released as 0.8.2 (owner 2026-12-21:
"release 0.8.2 with what's merged"); the earbuds, the Wi-Fi reconnect after the tray (its step logging shipped here)
and the watch items moved to 10i (0.8.3), option 2 of the big files to 10h (0.9.0).

- [x] **First: CI loses its machine in the setup's smoke test** (2026-12-19; cause found 2026-12-20): "The hosted runner
  lost communication with the server", about 45 minutes after the step began, with no log kept.
  - All 9 losses (of ~440 setup runs since 2026-12-19) were in steps that run the setup, none anywhere else. Before,
    98 jobs with one fresh install each lost none. They come in bursts: later 800 runs in a row lost none.
  - Caught on a temporary branch (jobs repeating the smoke test, reporting from outside): five losses. GitHub's own
    processes end, not the machine: `Runner.Listener` with exit code 1, 2 ms after Ctrl+C reached its console, and the
    setup's process had attached to that console. Memory, processor, disk and network were normal; one was lost two
    minutes into its job.
  - Nothing in PhonyScreen sends Ctrl+C (it closes by WM_CLOSE, then TerminateProcess). Windows' Restart Manager does,
    for the setup's `CloseApplications=yes`. Its log from a lost machine: "RestartManager found an application using one
    of our files: provjobd.exe", "Shutting down applications using our files", and 28 ms later Ctrl+C. That's GitHub's
    own helper, on the same console as its agent; a machine is lost only when it has one of our files open just then,
    hence the bursts. Shown on purpose too: an unrelated console program holding `PhonyScreen.exe` gets Ctrl+C, or
    "console closed" if its console has a window, and nothing with that closing off. On the owner's PC Restart Manager
    also stopped XtaCache, not ours (2026-12-11).
  - **Fix: `CloseApplications=no`**: the setup closes PhonyScreen and its service itself. A file still in use shows the
    setup's "Try again", in updates too (`updater.SETUP_ARGS` without `/SUPPRESSMSGBOXES`; an update started by 0.8.1
    or older still suppresses it). CI keeps every setup log (`setup-logs-x64` / `-arm64`) and also runs the setup with
    PhonyScreen hidden in the tray and with a file in use. Ticked with 0.8.2 (#289); a lost job reopens it.
- [x] **The setup checks for files in use before it deletes anything** (owner 2026-12-20; findings the same day, fix to
  be agreed). Today `[InstallDelete]` removes `_internal` first, and only then does the setup meet the file in use. Its
  undo doesn't bring files back, so ending it there leaves 5 or 6 of 2,341 files.
  - **An update started by 0.8.1 or older** (messages hidden), tried on CI with a real 0.8.1: PhonyScreen closes, the
    setup's window goes away after ~7 s with no message (exit code 5), and PhonyScreen doesn't come back. Starting it
    shows only "Failed to load Python DLL" (our "files are damaged" message needs Python too). No setup log is kept.
    Running the setup again mends it.
  - **The Cancel button while it installs** is on as well, and the old files are gone by then.
  - **The check** (prototype): after PhonyScreen has closed, open every file for writing and deleting (sharing all): it
    fails wherever the setup's own delete fails (programs, loaded DLLs, files held open). 2,341 files in 0.2 s. A
    message from the setup's own code shows even when 0.8.1 started it, so an update from 0.8.1 gets it too. With that
    message up, all files were still there, and 0.8.1 started. Its buttons aren't tried yet.
  - Proposed: the check with Try again / Cancel; after Cancel in an update, the old copy starts again;
    `AllowCancelDuringInstall=no`. Not covered: a full disk or a power cut halfway.
  - **Built (2026-12-21, owner: go ahead, CI to test both buttons and the update from 0.8.1):** `PrepareToInstall`
    checks every file after PhonyScreen has closed (a few quiet tries first), then asks "A PhonyScreen file is in use
    by another program" with Try again / Cancel (a task dialog, shown even with `/SUPPRESSMSGBOXES`). Try again closes PhonyScreen and its service again first (on CI the service had started again meanwhile, and PhonyScreen.exe itself was then in use). Cancel ends the
    setup with nothing changed and starts the copy it closed again (an update, or a window open when it began);
    `AllowCancelDuringInstall=no`. CI (`tools/ci_setup_smoke.ps1`): `in-use` = Cancel with the window open (all files
    still there while it asks, the copy back) and Try again (installed, no Cancel button to press while installing);
    `from-081` = the published 0.8.1, updated the way its updater runs the setup: Cancel keeps 0.8.1 whole and starts
    it again, then the update goes through and the new version starts.
- [x] **Big files over Wi-Fi** (owner 2026-12-21: a bug, probably what a friend saw as stutter; 0.8.2 if small, else
  0.9.0). The owner's 44 MB PDF over Wi-Fi: the iPhone closed the tunnel mid-send ("tunnel was closed"); sent again,
  it went through in 8.4 s with the picture at ~37 frames in 2 s and decode errors.
  - **Measured (2026-12-21, Wi-Fi, the Tunnel service's tunnel, a window from source):** 1 / 5 / 10 / 25 / 44 MB
    (and 44 MB three more times): all 9 arrived, the tunnel never dropped (the drop itself not reproduced). 1-10 MB
    in 0.9-3.9 s, barely touching the picture; 44 MB in 13-93 s with 4-8 s at 0 frames a second, decode errors and
    2-5 stream restarts. And a new connection while a big file was still on the iPhone's clipboard started at ~8
    frames a second for 20-30 s before sending anything.
  - **Cause of the second part, a bug:** every read of the phone's clipboard (pymobiledevice3's `read_pasteboard`:
    each item's primary type inline) brought a dropped file back in full: right after the drop (the monitor's check
    of the change it made itself), at every connection's start (`_clip_pull_loop`) and at every focus loss. Measured:
    0.2 s with nothing on it, 13.8 s and 26 MB back with 25 MB on it. PhonyScreen only ever brings text and pictures
    to Windows.
  - **Sharing the link:** up to ~10 MB they share it; above, the file and the picture fight for the one tunnel over
    one Wi-Fi link. No separate connection: the iPhone keeps one tunnel per PC and the clipboard service exists only
    inside it.
  - **Option 1, built (owner's pick for 0.8.2):** `phoneclip.install` asks for the clipboard's types first
    (`POLICY_ALL_PROMISED`, no data) and fetches content only for a text or picture type (`worth_reading`); the
    monitor recognises its own changes by their change number without reading them (`_check`). Then the same sends
    again, to see whether option 2 is needed.
  - **Option 2 (moved to 10h, 0.9.0; still needed after option 1, owner: not option 3):** the file in small pieces between video packets: its
    upload rate capped so the picture keeps its share (44 MB at ~3 MB/s = 15 s); a deeper patch into
    pymobiledevice3's connection writer. Option 3 (pausing the picture while a file goes) is out.
- [x] **Flaky tests** (owner 2026-12-18, investigation first, not in the segments PR).
  - A timing test failed once: `tests/test_wifi_knock.py::test_nobody_there_means_no_after_the_timeout` in one full
    local run on the segments branch (2026-12-18, 958 passed, 1 failed; discovery.py untouched there), then passed
    5 of 5 run alone. It asserts wall-clock time (0.9-1.5 s for a 1 s knock) and exactly 4 tries (0, 0.3, 0.6,
    0.9 s), so a busy machine can stretch either. It failed a second time the same day, again in a full local run
    (the hover-and-press branch, 973 passed), then not in the next full run (978 passed), and 0 of 40 alone with six
    processes keeping the CPU busy: which check fails is still unknown. The two checks are separate asserts now,
    each saying the time taken and the tries, so the next failure names itself; then check it against the knock's
    own timing instead of the wall clock if that's the cause.
    **Cause (2026-12-20): the test.** No load needed: 15 of 100 undisturbed runs made 3 tries, never a wrong time.
    Windows ends each 0.3 s wait up to ~16 ms late; three of them use up most of the 50 ms left for the 4th try
    (`knock` starts none with less than 0.05 s to go; the closest that passed had 0.052 s).
    **Fixed (2026-12-21, tests PR):** the test takes 3 or 4 tries, each 0.25-0.4 s after the last, the knock ending
    in 0.9-1.5 s.
  - `tests/test_tile_animation.py::test_window_plays_the_hovered_tile_and_only_updates_it` (owner 2026-12-18):
    failed once in #263's full run, then ~1 in 6 run alone, on `main` too (1 of 6) and on that branch (2 of 13). It
    reads the gesture tile's soft corner on each frame shown and expects it never to change; the failures had one
    corner pixel different between frames (43 against 51 grey), as if the tile's hover-in cross-fade from its still
    (`tileanim.HOVER_IN`) were still blending when read. Find whether the test or the drawing is at fault.
    Another gap (2026-12-20, 0.8.1's full run): its helper reads `SettingsPanel._tiles` before Settings has drawn
    them (`AttributeError`).
    **Cause (2026-12-20): the test, both times.** Caught in 2 of 36 traced runs: the panel's own hover fade reached the
    screen before the tile's first frame was ready (30-33 ms in), and the test counted that picture too. The drawing
    does one thing worth knowing: one soft corner pixel goes from 43 to 51 grey as the first frame lands, then stays.
    `_tiles` is only made in `SettingsPanel.draw`, so reading it before the first drawing fails.
    **Fixed (2026-12-21, tests PR):** it reads the corner only on the tile's own updates (at least 10), and waits
    for `_tiles` without reading it before the first drawing.
  - `tests/test_system_gestures.py::test_window_bottom_frame_drags_are_system_gestures` (2026-12-20, owner: add it):
    failed once in 0.8.1's full run on the owner's PC, then 0 of 3. The window it opens reads the PC's real clipboard:
    a picture was on it, so `clip_image_to_phone` came before the expected `app_switcher`. Tests must never depend on
    (or send) what's on the real clipboard: give every window test an empty one.
    **Measured (2026-12-20):** 100 tests in 39 files read the real clipboard, and the window hands it to the fake phone;
    none writes to it. With an empty fake one in its place the whole suite passes (1,191).
    **Fixed (2026-12-21, tests PR):** every test gets an empty fake clipboard (`tests/conftest.py`
    `FakeClipboard`, holding only what the test itself puts there); only `real_clipboard` tests (CI only) use
    the real one.
  - `tests/test_report.py::test_the_help_buttons_from_the_window` (2026-12-20): `IndexError: list index out of range`
    once on an x64 CI machine (1 failed, 1188 passed).
    **Cause (2026-12-20): a real bug in the window, small.** A press on the report card empties `report_hits` until the
    next drawing. When the window is held up and two clicks arrive in one turn, the second finds no card: it's lost, and
    goes to the iPhone as a tap behind the card. Reproduced on purpose (a 1 s hold-up: the same `IndexError`, and the
    fake phone got the tap). The update, drop, passcode, tips, support and QR cards empty theirs the same way: not tried yet.
    **Fixed (2026-12-21, owner: "what's under the pointer or finger at the moment of the press decides"):** checked
    first: a finger on the tips card or the app search box, a right-click on a card, and a second click after the
    first closed a card all reached the iPhone; the "⋯" menu's rows did nothing by finger. Now the window keeps what
    it drew over the phone at its last drawing (`viewer.shown`: the cards, the passcode card, the number pad, the
    menu, the app search) and a press there stays with PhonyScreen, any button or finger; cards keep their buttons
    until the next drawing (a closed one uses the press up); a finger works the app search, the menu's rows and every
    card; a press queued before a layout change (mini mode, Rotate, a panel opening) reaches nothing.
    `tests/test_presses_stay.py` (21 cases, incl. a held-up window; 19 of them fail without the fix).
  - Two more of the kind, once each on CI (2026-12-18): `test_fold_motion.py` (`KeyError: 'developer'`) and
    `test_theme_fade.py` (`KeyError: 'theme'`) wait a fixed 0.8 s, then read what Settings should have drawn. About 22
    window scripts in 15 files wait like that; `windowloop.wait_until` is the way.
    **Fixed (2026-12-21, tests PR):** the scripts that read Settings after a fixed sleep keep it as the least wait,
    then wait until what they read is drawn (`windowloop.find_live`, `wait_until`): fold, theme, hover and steam.
  - `tests/test_tray.py::test_when_hidden_choices[pause]` (2026-12-21, #291's Arm64 run; x64 passed): the same kind,
    a fixed 0.4 s after the close button, then the pause read; the pause came later on that runner.
    **Fixed (2026-12-21, tests PR):** it waits for the pause (and the lock) when one is due, then 0.4 s more in which
    nothing else may come; the file's other two tray tests wait for what they read the same way.
  - **Watch:** `tests/test_usb_tunnel_no_port.py`'s tunneld check failed once (owner 2026-12-21: note it as unknown
    and watch it). Cause unknown; if it fails again, keep the run's log and look before rerunning.
  - Tests that depend on their order: run alone,
    back to back, `python -m pytest tests/test_theme.py tests/test_window_design.py` fails 4 tests in
    test_window_design (`pygame.error: Invalid font (font module quit since font created)`, from `style.text`); the
    same on `main` without this round's changes, and both pass in the full suite. Some cache keeps a
    `pygame.font.Font` past a `pygame.quit()` that `style.reset()` doesn't clear. Find which, clear it in
    `style.reset()` (or don't cache Font objects there), and make the tests pass in any order (a check that runs
    those files in both orders).
    **Cause (2026-12-20): the tests.** No hidden cache: `style.font` itself keeps the fonts, and `style.reset()` does
    clear it, but 16 test files call `pygame.quit()` without it. With a reset after every quit both orders pass. The app
    isn't affected: its windows reset as they start.
    **Fixed (2026-12-21, tests PR):** `tests/conftest.py` calls `style.reset()` after every test; both orders pass.

## 10i. 0.8.3: what 0.8.2 left ✅

Planned 2026-12-21 (owner), from 10f. Findings before any fix. Closed with 0.8.3 (owner 2026-12-22: "that's everything
for 0.8.3"). **Still open,** with no version yet: Pillow (no fixed version out), the Wi-Fi reconnect after the tray
(known issue #306, waits for a hang caught in the log) and the watch items. Recording a still screen (the last item) went
into 0.9.0.

- [x] **Ask the iPhone for more than 60 fps, or another picture size** (owner 2026-12-21; investigation only).
  **Closed 2026-12-22: not possible with what we know.** Look again only when a new iOS changes the service (its
  supported features, 972 today, or its list of requests). The results are at the end of this item. The question was: check whether the DisplayService
  stream request takes a frame-rate (or maximum frame rate) option, and if it does, ask for more than 60 and measure
  what arrives. Today the iPhone sends at most about 58-60 a second.
  - Depends on Apple, which may ignore it.
  - Two tunnels for more frames are ruled out: the iPhone keeps one tunnel per computer (docs/FINDINGS.md #11), and
    both streams would carry the same frames.
  - Showing more than 60 also needs the screen at 120 Hz (the owner's is set to 60 and supports 120).
  - **From the code (2026-12-22, no iPhone):** pymobiledevice3's video request (`DisplayService.start_video_stream`,
    `startmediastream`) carries no frame rate: its options are the network type, the transport, display-by-ID, the
    display, the session ID; its offer (`media_stream_offer.py`) codec banks, feature strings (`FLS;SW:1;`), bitrate
    tiers and constants of unknown meaning. The iPhone's answer sets it: the video's `streamConfig` says
    `"Framerate": 60` (the sound's 0; with `TXMaxBitrate` 6,000,000), seen in the 2026-12-22 test logs.
  - **The developer disk image** (the copy pymobiledevice3 caches on the PC, unpacked in memory: UDIF with zlib
    blocks; nothing from it is kept in the repo): the video comes from `dtremotedisplayd`, which calls `framerate` on
    AVConference's `AVCMediaStreamConfig`, beside `customWidth`, `customHeight`, `hdrMode`, `captureSource`. Whether
    it takes that value from the request can't be read from its strings (the program is stored compressed). Its
    service offers two request types pymobiledevice3 doesn't use: `startvideooutput` and `startaudiooutput`, beside
    `startmediastream`, `stopmediastream`, `getmediasupportinfo` and `getmediastreamserverstatus`.
  - **All of this rests on undocumented Apple settings** (owner 2026-12-22): Apple can change or drop them in any iOS
    update, so whatever comes of it must fall back to today's stream by itself. Nothing unpacked from Apple's disk
    image goes into the repo.
  - **Picture size, as much as frame rate** (owner 2026-12-22; from the code): the offer's video settings have fields
    for a custom width and height, which pymobiledevice3 leaves out; none for a frame rate. Its bitrate tiers already
    go up to 100 Mbit/s, and the iPhone still answers 6. PhonyScreen would need a change to use another size:
    `content_size` takes a frame's width for the display's, so the visible part (and with it the touches) would be
    worked out wrong for a stream padded to multiples of 16.
  - **Sizes to try once (owner's OK, after 1 and 2 below, in the same session):** 402 x 874 (a third), 604 x 1312,
    804 x 1748 (two thirds): even numbers in the iPhone's shape, the largest first, one try each, so a refused
    size never hides another. After an "Invalid Parameter" (or a size that doesn't work), a normal PhonyScreen stream
    first has to start and stop cleanly, then comes the next size. Everything stops only if that check fails, a stream
    stays on, or the tunnel drops. To report: the size that really arrives, text sharpness against our scaled picture,
    decode time, bitrate, and touches landing right.
  - **Next, on the iPhone, read-only first:** (1) `getmediasupportinfo`: supported features, maybe frame rates or a
    maximum; (2) `startvideooutput` with an empty request: Apple's services usually name the first missing field,
    which shows its parameters one at a time (at worst it starts a stream, which is stopped; only fields its errors
    name, 20 requests at most; if a stream stays on, stop and tell the owner); (3) only if 1 or 2 shows
    a field for it: ask for 120 and count what arrives (the iPhone 17's screen runs at 120 Hz).
  - **Results (2026-12-22, the owner's iPhone 17, home Wi-Fi at 5 GHz, a window from source):**
    - `getmediasupportinfo`: features 972 = the main display mirrored, system audio, a virtual external display, video by
      display ID, display information, screenshots; `avcFrameworkVersion` 2265.5.2. No frame rate.
    - `startvideooutput`, empty (1 of the 20 requests): "Action 'com.apple.coredevice.feature.startvideooutput' is not
      implemented" (CoreDevice.ActionError 2). It names no field; going on would mean guessing an action name, against
      the owner's rule. Nothing stayed on, and a normal window connected cleanly afterwards.
    - 120 over USB: not run, as no frame rate can be asked for.
    - **Sizes: ignored.** 804 x 1748, 604 x 1312 and 402 x 874 were each accepted without an error, and the iPhone sent
      what it always sends (1206 x 2622, padded to 1216 x 2656 in the stream), its answer unchanged: `CustomWidth` 1216,
      `CustomHeight` 2624, `Framerate` 60, `TXMaxBitrate` 6,000,000. So text is no sharper, and touches land as before.
    - **Paced scroll, the motion tracker off** (it ran inside the size test: six runs of 5 s of the same stream, Legal
      Notices, x64 Python emulated, the PC on its charger, screen at 60 Hz):

      | | Median | 95 % under |
      | --- | --- | --- |
      | Decode | 3.9-5.0 ms | 6.2-13.8 ms |
      | Convert | 2.5-3.0 ms | 4.0-7.2 ms |
      | Window turn | 1.9-3.1 ms | 5.5-8.1 ms |

      58.2-59.4 pictures a second received, 56.4-59.4 shown; none skipped in five runs, 6 in one; 4.7-5.2 Mbit/s;
      no lost packets, no restarts. The flick glide, and any run on the installed native Arm64 build, didn't run: left for
      the final optimization pass (16), no session of their own (owner).
- [ ] **Update Pillow** (owner 2026-12-22): pip-audit reports GHSA-rr9w-vmjp-9cg9 (CVE-2026-137940) in Pillow 13.0.0,
  ImageMath's integer divide and modulo crashing on a crafted TIFF. PhonyScreen never uses ImageMath, and no fixed
  Pillow was out on 2026-12-22, so `.github/workflows/security.yml` ignores that one advisory. Once a fixed Pillow is
  out: take it into the lock (`tools/lock_requirements.py`; Pillow isn't in requirements.txt, it comes in through
  other packages, though PhonyScreen imports it directly: worth listing it there with the fixed version as the
  minimum), check what uses it (pictures on the clipboard, Photos' thumbnails, the app and tray icons, HEIC to JPEG,
  screenshots), and drop the `--ignore-vuln`.
- [x] **Bluetooth earbuds stay with the iPhone: not reproduced on the home Wi-Fi, now a watch item** (owner 2026-12-18; from 10f, owner 2026-12-21; investigate first, tell the owner before fixing):
  with PhonyScreen running, Chrome / YouTube's sound doesn't play on the owner's Sony WF-1000XM5 (multipoint,
  connected to the PC and the iPhone). Windows' output is the earbuds, Chrome and PhonyScreen at 100 in the mixer,
  the laptop's microphone is the input (no headset mode); the iPhone's audio route is the same earbuds while
  mirroring. Likely: the mirroring keeps an audio stream running on the iPhone, so the earbuds stay with it.
  - Known (from the code; corrected 2026-12-22): Settings › Sound › "Sound on this PC" never starts or stops the
    iPhone's sound stream by itself; the switch is only read when the streams start. On at that moment: the stream
    runs, and switching off only silences PhonyScreen's player. Off at that moment: no sound stream at all, so
    nothing of it can hold the earbuds (and see the item below). Both streams already stop and start mid-session (the
    camera pause; the tray's pause), so stopping only the audio stream looks possible.
  - To find out, with these earbuds shared between the iPhone and the PC (the owner listening; their installed
    PhonyScreen closed): does the video run on with the audio stream stopped, and does it start again cleanly? Where
    does the iPhone route its sound then, and do the earbuds follow the PC (at once, or only once the PC plays)?
    Does the video stream alone hold them?
  - If they follow the PC: a "Phone sound on this PC" setting (on by default) that stops the audio stream when off,
    and maybe stops it by itself after a stretch of silence (starting again when needed: how fast, and what's lost
    at the start); check the earbuds follow the PC each way.
  - If not: a short note in docs/USING.md (turn off multipoint, or send the iPhone's sound to its speaker) and a
    one-line hint in Settings › Sound.
  - Depends on Apple and Sony not changing things: the audio stream is the undocumented CoreDevice DisplayService
    one (already behind the mirroring, the camera pause and the call fix), and which device multipoint earbuds
    follow is the earbuds' and iOS's own rule, which an update to either can change.
  - **Listening test 1 (2026-12-22, the owner's WF-1000XM5, a window from source over the Tunnel service):** not
    reproduced. Six phases: PhonyScreen off; picture and sound; picture only (the sound stream stopped: our side,
    and the iPhone ends its sound session ~20 s later, `RTCPTimeoutInterval`; no per-stream identifier for
    `stop_media_stream` in the server status); the sound stream started again; quit; and the iPhone holding the
    earbuds first (YouTube on the iPhone, paused), then picture and sound. In every phase YouTube on the PC played in
    the earbuds at once, and the iPhone's ringtone sample played on its own speaker, so the owner's case (the
    iPhone's sound going to the earbuds while mirroring) wasn't tested. Learned on the way: the sound stream stops
    and starts on its own, the picture running on, and after the restart the iPhone's sound reached the earbuds
    through the PC (laggy: Wi-Fi, PhonyScreen's buffer, then Bluetooth).
  - **The network that day was the iPhone's Personal Hotspot** (it answered at 172.20.10.1), not the home Wi-Fi, and
    the picture lost a lot (the owner: "lagging while changing windows"): the first window (10:19-10:24) restarted
    its stream 13 times, 11 of them while YouTube played on the iPhone with its sound through the PC; 70 lines of
    missing picture data; 17 of 53 two-second stretches under 30 frames a second; up to 6.9 s without a picture. The
    second (10:25-10:26): 3 restarts, 10 lines, 5 of 24 stretches under 30, 11 s without a picture. To compare with
    the home Wi-Fi in the retest.
  - **Retest on the home Wi-Fi (owner's plan):** a song from the iPhone playing in the earbuds before PhonyScreen
    starts, then paused, then YouTube on the PC. If it's silent for 15 s, stop only the sound stream. "Mute iPhone
    speaker" off (the test window's `mute_phone_wanted`). Log the network and the picture loss. If it reproduces:
    no new switch; the existing "Sound on this PC" stops the iPhone's sound stream when off (the item below). If it
    doesn't: the earbuds move to the watch items. Added 2026-12-22 (owner): if YouTube is silent, after stopping the
    sound stream also a fresh start with "Sound on this PC" off, so the stream never starts. Before it, first at home, a
    one-minute check of the test scripts' real tunnels and of the iPhone's clipboard saved and put back; then the cable
    is unplugged, so the earbuds test runs over Wi-Fi (each round logs the connection it really used).
  - **Retest done (2026-12-22, home Wi-Fi at 5 GHz, really over Wi-Fi):** not reproduced. Without PhonyScreen: the song,
    then YouTube, in the earbuds. Then the song playing in the earbuds, a window started with picture and sound ("Mute
    iPhone speaker" off), the song paused, YouTube on the PC: heard in the earbuds, so stopping the sound stream and
    the start with the switch off weren't needed. The picture over ~40 s: 1 of 20 stretches under 30 a second, no
    lost data, no restart (the hotspot that morning: 17 of 53 and 5 of 24, 80 lines, 16 restarts).
- [x] **"Sound on this PC" starts and stops the iPhone's sound stream at once** (owner 2026-12-22; a bug whatever the
  earbuds do; the earbuds retest is done, so it can be built). Start PhonyScreen with the switch off, turn it on: the PC
  stays silent until the streams next start (a new connection, or after the camera's, the tray's or the idle pause).
  `LeanMirror.set_sound` notes the wish and tells the player, and there is no player: only `_first_streams` and
  `_start_streams` start the sound. Turned off, the stream runs on for nothing. What else listens to that stream
  (findings, from the code; the recording also tried without an iPhone):
  - **Recording:** it takes the sound from the stream, not from the player, so with the
    switch turned off while PhonyScreen runs, a recording still has the iPhone's sound. **That's a privacy bug today**
    (owner 2026-12-22): the window says "Recording without sound: Sound on this PC is off" (`viewer.toggle_recording`),
    and docs/USING.md says recording sound needs the switch on. **Decided (owner 2026-12-22): off means silent, no
    second option.** From the moment it's switched off: the iPhone ends its session ~20 s after ours, so the recording
    itself has to refuse the sound too. Without sound the file holds only the picture and plays fine; sound that starts
    in the middle comes in at its place (both tried). `tests/test_recording_sound_off.py` checks a recording made with
    the switch off for sound: an expected failure (strict) until this item is built, which then has to take the mark off.
    **Known issue #315** (posted 2026-12-22), closed with 0.8.3 the same day.
  - **Muting the iPhone's speaker:** nothing changes for the user. Off already unmutes the iPhone, as muting needs the
    switch, a player and sound in the stream. The stop has to unmute at once (`phone_mute_sync` after the player is
    gone), and F11 / F12 are the iPhone's volume again, as they are today with the switch off.
  - **Pause when not used:** the iPhone's sound holds the pause off (`audible_t`, heard in the last second). With no
    stream, music or a video's sound no longer does: with nobody touching the window, it pauses after the set time
    (15 minutes by default), also in the middle of a video. **Accepted (owner 2026-12-22)**, as it is today after a
    start with the switch off. docs/USING.md's "while the iPhone's sound plays" then needs "with Sound on this PC on".
  - **The protected-video note:** it shows for a black picture while sound is heard, so without the stream it never
    does: a black picture with no word why. **Accepted (owner 2026-12-22)**, as it is today after such a start.
  - **The iPhone's side:** its sound session ends ~20 s after ours (measured in listening test 1), so the earbuds may
    need that long; turning it on again starts a new one. The switch has to go through the pauses' lock
    (`_pause_lock`), or it could start the sound in the middle of a camera pause.
  - **Built for 0.8.3** (`LeanMirror.set_sound` -> `_sync_sound`): the switch is noted at once (`_lean_audio_recv` drops what
    still arrives, so nothing more plays or is recorded), the Mute key gives the iPhone its speaker back, then the
    stream stops or starts under the pauses' lock, the picture running on (the sound output closes on a thread: ~30 ms).
    Not through `post_input`: it counts as input, and on a still screen the watchdog would restart the picture for it.
    While a pause holds, or before the first streams, it's only noted. Tests: `tests/test_sound_switch.py`,
    `tests/test_recording_sound_off.py` (the expected-failure mark is off).
- [ ] **Wi-Fi reconnect after a pause in the tray** (owner 2026-12-21: in 0.8.2, findings first; many leave
  PhonyScreen in the tray). The owner's installed copy (2026-12-21), the log and the Tunnel service's own log:
  - After #292's setup reinstalled the service (09:21), its Wi-Fi tunnels worked (09:21-09:34, 09:36-09:40): the setup
    isn't the cause.
  - At 09:40:40 the iPhone dropped the tunnel while PhonyScreen sat paused in the tray (it can auto-lock then). From
    then until 11:48 every new Wi-Fi tunnel helper hung without a word for 47 s until the window gave up, 30 times,
    also once the owner had the iPhone unlocked and awake, and it answered the knock on its lockdown port. It came
    back after a USB connection (11:49); then Wi-Fi took 8.4 s, later under 1 s.
  - The helper prints nothing before "tunnel created", so the log can't say where it stopped. **Diagnostics
    (2026-12-21, owner's ask, either way):** `phonyscreen/tunnelsteps.py`: the helper (`pmd3` and the preloaded
    `pmd3-wait`, only for `lockdown start-tunnel`) logs each step with its timing: the TCP connection, the lockdown
    session, starting CoreDeviceProxy, the tunnel handshake, the tunnel's interface ("started", "took N s",
    "failed after N s"), relayed to the window's log as the helper's own lines.
  - **Reproduction (2026-12-21 evening, the installed copy, not reproduced):** in the tray at 20:05 (paused, iPhone
    locked by the setting), the iPhone dropped the tunnel at 20:16 ("lost the heartbeat"), searches while it slept;
    unlocked at 20:18: reconnected in 3.4 s. The morning had two drops and ~2 hours asleep before the hangs.
  - **Seen the same day while the iPhone dozed** (tunnels requested from the service by a test script): the helper
    gave up after ~3 s ("No device is answering ... TimeoutError"), and once hung 45 s; its traceback ended where the
    window stopped it (a 1 s close), not where it was stuck. A guess to check with the step lines: pymobiledevice3's
    TLS handshake waits up to 30 s (`DEFAULT_SSL_HANDSHAKE_TIMEOUT`) when the iPhone accepts the connection but
    doesn't answer it, which with the other steps fits the 45-47 s. The step logging, run from this PC on the real
    iPhone: connection 0.04-0.12 s, lockdown session 0.4-0.6 s, CoreDeviceProxy 0.5 s, handshake 0.03 s.
  - Next: the step logging ships in 0.8.2, so the next hang (here or on a user's PC) names its step; the fix then.
  - **Maybe related (2026-12-22, about 16:40, home Wi-Fi at 5 GHz):** for about a minute the owner's iPhone didn't answer on
    its lockdown port at all (five scans of the network), though they reported it unlocked with a page open; an hour
    before it had answered every time. Over the cable it worked at once, and over Wi-Fi again by 18:34. Why isn't known:
    it may only have been asleep or off the Wi-Fi.
- [x] **The "⋯" menu is cut off on a sideways phone, and a turn can't be undone from it** (found 2026-12-22 with 10g's
  mockups; from the layout code, not tried on the iPhone). `chrome.menu_rects` never checks the menu's height (354 px
  at 100 %) against the picture's, so the last rows lie below the window's edge.
  - **The row that turns the phone back** ("Rotate left" after a right turn, "Rotate right" after a left one):

    | Phone size | 150 % laptop (2304 x 1536) | 1080p at 100 % |
    | --- | --- | --- |
    | smallest | gone | gone |
    | Small | a 12 px strip without its words | three quarters of it |
    | Medium, Large | there | there |

  - **Also cut off:** Mini mode and Gestures and keys at Small (after a turn, or with an app that turned the iPhone
    itself sideways); at Medium, Gestures and keys on the laptop after a turn (partly on the 1080p screen), and Mini
    mode too when the iPhone itself is sideways.
  - **Until then:** Ctrl + 0 (or F10), then mini mode's rotate button until the phone is upright (two clicks after a
    right turn, one after a left one), then back to full size. A turn also ends by itself when the iPhone turns, locks,
    or reconnects.
  - **The fix, on its own, without 10g's bar:** every row reachable at every size. When one column doesn't fit the
    window, two: places on the iPhone and Gestures and keys on the left, PhonyScreen's tools on the right. At the
    smallest size also lower rows (36 -> 28 px) and 12 px text: by the font's widths about 355 of the 360 px there,
    labels included. It should only touch `menu_rects` and `draw_menu`.
  - **The same margin on both sides** (owner 2026-12-22, from the mockup of the smallest phone sideways, where the
    right column's labels almost touch the menu's edge): the longest row on the right ("Stop recording · Ctrl+9") ends
    as far from the menu's edge as the icons' drawing starts on the left, about 12 px, in both label settings.
  - Upright, every row is in reach at every size, but the longest labels run past the menu's right edge on the smallest
    phone and a little at Small on the laptop ("Notification Center · Ctrl+5" needs 208 px of a 154 or 189 px menu):
    fix it along with it if it stays small.
  - **Test:** that margin, and every row inside the window and hit by `menu_hit`, for the smallest phone and every
    preset, upright and turned both ways, at 100-200 %, with both label settings and while recording. Then a before /
    after picture for the owner.
  - **Built for 0.8.3** (`chrome.menu_plan`, which `menu_rects`, `menu_hit` and `draw_menu` follow): one column as before where
    it fits; else two, rows as high as the picture allows (36 px, 28 on the smallest phone), 12 px words and closer
    icons where 13 px don't fit, and as a last resort no keys. A phone too narrow for two (upright) keeps one column
    with slightly lower rows, and only a label that doesn't fit leaves out its key. Tests: `tests/test_sideways_menu.py`
    (every size at 100-200 % and some scalings of one's own, both ways up, each turn, both label settings, recording;
    turned and turned back through the menu in the real window).
  - **Known issue #318** (posted 2026-12-22), closed with 0.8.3 the same day. Since 0.7.4, which brought Rotate left / right and mini mode's rotate button.
- [x] **A click on the cards can answer or decline a call by accident** (found 2026-12-22 with 10c's mockups, in the
  code). **Known issue #322.** Since 0.4.0. A small fix on today's cards, on its own, without 10c's look.
  - **Tried by the owner (2026-12-22, the installed 0.8.2, Test call, a real mouse):** press Decline, slide to Answer,
    let go: it answers. Confirmed. Test notification, then Test call: the call goes on top and Decline covers the bottom
    of where the message was. Seen; no click was landed there.
  - **A press can end on another button.** `cardwin.py` looks only at where the button is let go (`WM_LBUTTONUP` ->
    `target(lparam)`): press Decline, slide to Answer, let go, and it answers. **Fix:** a click counts only if the press
    and the release are on the same button of the same card (or both on the card's free part); else nothing happens.
  - **The cards move under the pointer.** A ringing call goes on top and pushes the others down, and the hit areas move
    at once, before the cards do: on a 44 px strip where the first card ended and the second began, a click meant for a
    message presses Decline or Answer. **Fix:** Answer, Decline and Hang Up ignore clicks for 0.5 s after their card
    appears or moves (`_Card.in_t0` / `y_t0`, and the switch from ringing to in a call).
    - **During the move** (`cardwin.Stack` stepped every 20 ms, both scales): over Decline the message is still seen for
      the first 100 ms, and a click on it is already Decline's; then ~20 ms with nothing there (a click goes to the
      window behind), then the call. Over Answer: the message for 60 ms, then the call. So the half second counts from
      the moment the hit areas change, not from the end of the move.
  - **Tests:** press and release on the same button, on two buttons, on two cards, on the free part, off the card; a
    swipe still closes a note; the three buttons 0.4 s and 0.6 s after the card appears and after it moves; a click
    at every 20 ms of the move, at the places where the message was: never Answer or Decline; a call arriving between
    press and release; the same with Animation effects off, and in the bottom-right corner.
  - **Built for 0.8.3** (`cardwin.Stack.click_at`, `CALL_GUARD`): the press and the release each look up the hit under
    them, and a call button's half second runs from `Stack.set`, where the hit areas change. A redraw in place (hover,
    a call's clock) starts no new wait. While a button is held, no other one lights up. Tests:
    `tests/test_card_clicks.py` (every 20 ms of the move at 100-200 %, both corners, with and without animation, also
    on the real card window). They fail with either old rule put back, or with the wait counted from the move's end.
  - Known issue #322, closed with 0.8.3 the same day.
- [ ] **Watch** (fix only if cheap) (owner 2026-12-18): notes to keep an eye on; measure when they come
  back before changing anything.
  - **After Windows Hello's yes a sleeping iPhone isn't woken** (found in the code 2026-12-23; nobody has seen it needed, so no
    fix: owner). A yes only uncovers the picture; waking it with the passcode card takes a click (`wake`). In the owner's
    log the iPhone was asleep around 10 of 47 yeses, and its screen came on by itself within about two seconds of
    connecting each time. If it's ever needed: only while the iPhone reports its screen off (it doesn't say whether it's
    locked), once, and never after a No or an error.
  - Settings › Sound › Mute iPhone speaker went through `post_input` (`LeanMirror.set_mute_phone`), as "Sound on
    this PC" did until 0.8.3: it counts as input to the iPhone, so on a still screen the watchdog could restart the
    picture for it. From the code (2026-12-22), not seen. **Changed with 10e (0.9.0).**
  - Long two-finger touchpad scrolls grip again 28 pt from the edge, where the wheel's grips were ignored (found
    2026-12-20). The owner's long scrolls didn't stall: fix it only if it shows up.
  - Photos' video thumbnails take ~3 s to load over Wi-Fi (photos the usual fraction of that).
  - The passcode card doesn't show every time a click wakes the locked iPhone (owner's 0.8.0 hand pass,
    2026-12-19; the owner: maybe it isn't even needed). Look at when it doesn't: `LeanMirror.has_passcode` reads
    "no" on some connections (`passcode_from`, `NO_PASSCODE_AFTER`), and the card waits on other cards and the
    keypad. Then decide with the owner whether the card stays.
  - One dev start took 20 s to show the iPhone's picture over Wi-Fi (5-10 s usual; the log's "time to picture"
    line: window 3.7 s, found 3.4 s, connected 3.4 s, picture 20.3 s, so the wait was after the connection).
  - Bluetooth earbuds that stay with the iPhone (the item above; owner's WF-1000XM5, seen before 2026-12-18, not
    reproduced in two listening tests on 2026-12-22). If it comes back: turn "Sound on this PC" off, which from 0.8.3 on
    stops the iPhone's sound stream, and see whether the earbuds follow the PC after ~40 s.
  - **The iPhone lists text on its clipboard but gives no data for it** (found 2026-12-22 in the test scripts, twice in a
    row until something new was copied; the text still pasted on the iPhone the time it was tried). Cause not known. In
    the test log since 2026-12-15 it's the line "phone clipboard changed (no text; types: public.utf8-plain-text, ...)",
    7 times: 6 with exactly the three types PhonyScreen gives text it puts there, so text that came from the PC; once
    with other types, maybe a copy made on the iPhone. What a user sees (from the code, not tried):
    - Text that came from Windows: nothing. Windows has it already, and it pastes on the iPhone.
    - Text copied on the iPhone: it doesn't reach Windows, with no message; Ctrl + V on the PC pastes what was there
      before. Copying it again gives PhonyScreen a new read.
    - Such text on the iPhone as PhonyScreen connects: after typing a letter the virtual keyboard can't (ç, ş, an emoji),
      that letter stays on the iPhone's clipboard instead of the text that was there (`_clip_known` is empty, so
      `_restore_phone_clipboard` has nothing to put back).
- [x] **0.9.0: does a recording of a still screen fail? Measure first** (owner 2026-12-22). With a made-up iPhone that
  sends nothing while its page is still, a recording says "Recording failed" and leaves no file: `capture.Recorder` only
  takes new pictures. **Not so on the owner's iPhone** (0.8.3's hand pass, the installed copy, Legal Notices, Ctrl+9):
  three tries, three videos, 101 new pictures in 4.5 s, 78 in 3.4 s and, with the song stopped, 42 in 5.7 s, the first
  within 0.2 s. So the known issue drafted for it was dropped, not posted.
  - **To measure on the iPhone:** when a still page sends nothing, and a recording of it started with Ctrl+9 and from
    the "⋯" menu. Ctrl+9 also sends the Ctrl key to the iPhone, which may make it redraw; the menu sends nothing.
  - **Measured (2026-12-23, iPhone 17, iOS 27.3, Wi-Fi, Legal Notices, with the bar's build):** five recordings, five
    videos, but none started while the iPhone sent nothing. With nothing moving it goes on sending ~60 small pictures a
    second, with short pauses.
    - After a scroll, 5 s hands off: Ctrl+9 73 new pictures in 3.2 s; the menu 12 in 3.4 s, all in the first half
      second or so, then nothing for about 3 s.
    - Nothing scrolled, each recording to start after 2 s without a picture: that never came in 45 s, three times, so
      they started anyway: the menu 87 in 3.4 s, Ctrl+9 74 in 3.1 s, the menu again 71 in 3.5 s.
    - So a recording fails only if it starts and ends inside one silent spell. Those exist (the ~3 s one), but no
      recording has met one yet. Ctrl+9 and the menu behave the same.
  - **Fixed all the same (owner 2026-12-23):** a recording starts with the picture on screen (`LeanMirror.last_av_frame`,
    `capture.Recorder.start(first)`), at the moment Record is pressed: that picture is at 0 even while the encoder still
    opens (~0.1 s). Only while the window really shows it (viewer: `on_screen`), so no old picture gets into a video:
    not while the iPhone is locked or its keypad or passcode card shows, right after either or after a pause until a new
    one came, or while its camera is on. While reconnecting or covered by Windows Hello no recording starts at all.

## 10c. 0.9.0 and 0.9.2: notifications and cards, Apple HIG check and polish ⏳

Added 2026-12-18 (owner). Nothing is built before 0.8.3 is out; then it runs like 10b: one branch and PR per item, a
screenshot or frame strip before any visible change, phone-check numbers in each behaviour PR. **Split (owner
2026-12-22, item 6 moved on 2026-12-23):** items 1, 3, 4, 5 and 6 in 0.9.0 (3 since 2026-12-23); 2 in 0.9.2, if there's time.

Scope: the notification and call cards (`cardwin.py`, `notify.py`, the Windows copies in `toasts.py`; round 1, settled
2026-12-22); then, in round 2 (settled the same day), the toasts in the window, the QR chip, the passcode card, the tips card, the "Couldn't
reconnect" screen, and the setup window's buttons.

- [x] **The HIG check for the cards** (2026-12-22: notifications, managing notifications, alerts, buttons, motion, color,
  accessibility). What it adds: a pressed look; 44 px to hit on a touchscreen (except Hang Up); white text on the green
  and red buttons is 2.0 and 3.4 to 1 today (Apple asks for 4.5, or 3 for bold text); a person's picture with the app's
  icon on it for messages; the kind of a message when its text is hidden; go easy on things that vanish by themselves.
- [x] **The mockups for the cards** (three directions, then the pick; kept outside the repo). Turned down: today's look
  repaired, and one card with a list (no stacks).
- **Decided and approved (owner 2026-12-22): "B", cards that look like 10g's bar.** px at 100 %:
  - **Look:** dark in both themes, the bar's colour, 344 wide, corners 22. Name 14 semibold, then "app · time" 12, the
    text 14 on two lines, "Show all" when it's cut (PhonyScreen asks the iPhone for 300 bytes at most). The time moves on
    ("now", "2 min"). × always shows. Stacks as today, the count on a small button.
  - **Ringing:** the name on its own line (two lines if long), "Incoming call · sound on the iPhone", wide Decline
    and Answer under it (deeper red and green, 5.6 and 5.1 to 1, a handset beside the word), × in the top corner. × or a
    swipe **folds it to a small capsule** with the caller: the iPhone keeps ringing, a click brings the card back, and it
    goes when the ringing stops. In a call: one line with Hang Up ("02:34 · on iPhone"); it folds to a capsule with the time.
    These lines were shortened after measuring them in Segoe UI: today's words had 4-7 px to spare while ringing and
    were cut in a call over an hour. Now each has 24 px or more.
  - **People or apps:** the iPhone never says which (ANCS: app, title, subtitle, text, a rough category; "social" also
    covers likes). Initials with the app's icon only for an app on a short list of messaging apps and a title that looks
    like a name: letters, one to four words, not the app's name, not one word in capitals. **Unclear: the app's icon.**
    Calls: initials, or a plain figure for a number. A group chat's name can look like a person's; accepted.
  - **Message text off:** the kind instead of the text ("New message", "New email", "New notification"), from the category;
    beside "Copy code" only the app's name.
  - **Times:** 7 s, 12 s when the text is cut, 30 s with a login code; waits under the pointer, a finger or the keyboard's
    focus, then 4 s more.
  - **Nothing moves while the pointer, a finger or the focus is on the cards:** what arrives waits below. 10i's two click
    rules stay. A press that starts on a button is never a swipe.
  - **Motion:** in from the right over 48 px with a fade, out the same way. Animation effects off: at once.
  - **Keyboard: Win + Shift + K** goes to the cards (approved; Win + Shift + N is OneNote's "Open OneNote", Microsoft's own
    list). Arrows between cards, Tab to the buttons, Enter, Delete, Esc back. A card never takes the focus by itself, and
    a redraw must not lose it. If another program has the key, Settings says so (`RegisterHotKey` fails; Microsoft
    reserves Windows-key shortcuts for Windows, as for Win + Shift + I).
  - Unchanged: Do Not Disturb, the silent copies in Windows' list, what Answer / Decline / Hang Up do.
- [ ] **1. The new cards (0.9.0):** large. Best as two PRs: the look with the calls, then the keyboard.
  - **PR 1 built, iPhone check and the owner's try done (2026-12-23).** `phonyscreen/cardlook.py` has the drawing.
    Two bugs of 0.8.3 fixed first, each in its own commit: a second call took the first one's card (with its end nothing
    was left to hang up the first), and Bluetooth dropping during a call left its card up for good.
  - **Folded calls:** a call answered on the iPhone stays folded; a new one always gets a whole card. The iPhone may report the
    end of the ringing before "in a call": the card waits up to a second, without its buttons. The half second also
    covers × and the capsule, so a double click on either does nothing more.
  - **Holding still** (`Stack.set(held=True)`): what arrives waits past the last card, what goes leaves its gap; 0.35 s after
    the pointer left, everything glides to its place. Only a call that wouldn't fit on the screen that way comes at once.
  - **A small screen (owner):** calls always stay whole on it, messages give way, the oldest first, and their 7 seconds run
    once they show. The stack starts higher up if the calls need the room. Tested with two calls and three messages at
    200 % on 1366x768 and 1280x720, in both corners.
  - **After the screenshots (owner 2026-12-23):** the app's icon sits further out and the initials a little up and left, so it
    no longer covers the second one ("MO" read as "MQ"); while there are two calls, a folded one in progress says who it is
    too ("Mira Oslen · 02:34").
  - **Left out of the mockup: the soft shadow.** Windows gives a window's faintly drawn pixels the clicks too, so a shadow
    would take those meant for what is behind the cards.
  - The test cards and the tests use made-up names (owner).
  - **The owner's try** (2026-12-23, real calls and messages): the stack, holding still, message text off, a folded call that
    rang out, declining while typing in Notepad (no letter lost), answering and hanging up on the PC, a folded call
    answered on the iPhone: all good. Bluetooth turned off during a call took its card away and brought it back. Do Not
    Disturb didn't hold the cards back: an older bug, in 0.8.3 too (#344), its own small PR next. Not tried: a second call
    during the first (no third phone).
  - **iPhone check** (2026-12-23, Wi-Fi, from source, Legal Notices scrolled 10 s each, made-up cards on the PC, only the
    scrolling sent to the iPhone; pictures a second received / shown, then the window's turn, median / longest): no cards
    55.1 / 54.7, 2.7 / 36 ms; a message and a stack standing still 54.9 / 54.5, 2.9 / 33 ms; with a call's timer running
    56.9 / 56.8, 2.8 / 26 ms; that call folded 55.5 / 55.2, 2.7 / 35 ms; no cards again 56.2 / 56.2, 2.8 / 23 ms. No packets
    lost, no restarts: cards cost no frames. The timer draws one card a second, 1.2 ms at most.
  - **Do Not Disturb** (its own small PR, #344): Windows' older question (`SHQueryUserNotificationState`) says "shows
    notifications" with Do Not Disturb on, so it never held a card back; the tests had made up its answer. Now each message
    also asks the newer one (`ToastNotificationManager.notification_mode`: priority only or alarms only = no card, only
    Windows' list; about 1 ms). Calls always show. No answer (older Windows): as before, said once in the log. Checked on
    the owner's PC by turning it on and off (off, on, off, all seen); "alarms only" isn't offered there, so only with made-up
    answers. Tried by the owner on the build from source: works.
  - **PR 2, the keyboard: built 2026-12-23** (branch `cards-keyboard`, after the clipboard's PR). `tray.py` registers the key,
    `cardwin.Stack` keeps which card and button have the focus, by name; the ring is part of the card's picture.
    - It starts on a ringing call, else the top card, never on a button: Enter on a call's card opens PhonyScreen, only on
      Answer it answers. Tab goes left to right, the × last. Held down, Enter and Delete count once, and a call's buttons
      wait their half second for Enter too.
    - A card that folds, opens or is answered keeps the focus; when it goes, the next one has it; after the last one, or
      Esc, the window that had it before. After Enter on a message PhonyScreen's window comes forward instead.
    - **The owner's try (2026-12-23):** all good but one: a card put away by hand (Delete, × or a swipe) left its gap under the
      pointer. **Now the others move up at once**, and the ring goes to the card that takes the place (the one above after
      the last). What goes or comes by itself still holds still, and a call's buttons that move this way wait half a second.
      A call folded by hand counts too: the others move up to its capsule. (`Stack.put_away`, `_closing`.) Tried again by the
      owner with ×, a swipe and Delete: good.
    - Found on the way, in 0.8.3 too: swiping away the newest message of an open stack hid the next one, which takes over the
      stack's card. And that card slid out in its place; now the next one's own card moves up.
- [ ] **2. Copying from a card (0.9.2, only if there's time; owner 2027-01-02):** medium, after 1, on its own.
  - **A login code** gets a button ("Copy 482 913", copied without the space; "Copy code" while message text is off: the
    code is found first and kept in memory only while the card is up). Such a message gets a card of its own, outside its
    app's stack, and stays 30 s.
  - **Any message:** right-click › Copy message, Ctrl + C on the focused card, a finger held 0.5 s on a touchscreen. Not
    while message text is off: the text isn't kept.
  - Copying never opens the app; "Copied" shows on the card for 2 s.
  - **Private:** a copied code, and a whole message with a code in it, is written with `winclip.set_text(private=True)`:
    not in the clipboard history or the cloud, not sent to the iPhone. Other messages aren't sent back to the iPhone they
    came from (as with a QR code's text). The log says "code copied" / "message copied", never what, who or which app.
  - **When a number counts as a code; unsure = no button:** 4 to 8 digits (also 482 913, 482-913, G-482913) in the same
    sentence as words such as "doğrulama kodu", "onay kodu", "güvenlik kodu", "tek kullanımlık şifre", "tek seferlik kod",
    "verification code", "login code", "one-time password". Weaker words ("kodunuz", "şifreniz", "482913 kodu ile",
    "numaralı kodu", "your Apple Account code") need a second sign: "paylaşmayın", "don't share", "hesabını doğrula", "giriş
    yap", or a validity in minutes or seconds ("geçerli" alone doesn't count: discounts say it too). They never count when
    the message is about a delivery, an order, a discount, a door, a ticket or the like. Turkish letters are folded first
    (İ / I / ı, ş, ğ).
    Never: prices, percentages, dates, times, phone numbers, card endings, numbers after "order", "sipariş no", "takip"
    and the like; a discount, tracking, gate or postal code cancels it for the whole message. Two candidates: the one
    right next to the words, else none. Letters in the code: none (a code we miss).
  - The rule was written as a prototype. It took no wrong number in the owner's 24 messages but missed four; the improved one
    gives the wanted answer on all 73 examples (those four, the owner's traps and more of our own); they become its
    tests. Before it ships: the owner's try on real messages (nothing of them kept or logged).
- [x] **3. Windows' own notifications as a choice, messages only (0.9.0, from 0.9.1 on 2026-12-23, owner):** medium with unknowns, after 1; copying from
  a card (2) is in 0.9.2. One setting in place of today's Cards row, "Show messages as": Cards top right (default) / Cards bottom right /
  Windows' notifications. Calls stay cards.
  - **What changes:** no stacks (Windows lists them all under PhonyScreen; a heading per iPhone app is possible); no silent
    copies, as the notification itself goes to the list ("Keep them in Windows' list" is hidden); Windows decides how
    long; Win + Shift + V and Win + N instead of our key. **The same:** the per-app switches (PhonyScreen filters first),
    message text off, Do Not Disturb (Windows puts it straight into its list), a click (only while PhonyScreen runs).
  - **Turned off for PhonyScreen in Windows:** nothing shows, and Settings › Notifications says so with a button to
    Windows' settings (`ToastNotifier.setting` says DisabledForApplication); no cards instead, unasked.
    If only its banners are off, no documented way to know was found.
  - **Copying there:** Windows adds a copy button to login codes by itself, "only works for English" (Microsoft's release
    note for build 22621.1926, June 2023). Not documented, as far as found: other languages since then, whether it works
    for an app installed like ours, whether that copy is private, how an app turns it off. An app can add up to five
    buttons of its own, but no ready-made copy one: PhonyScreen does the copying, so it's private and works in Turkish.
  - **To try in Windows first:** one or two copy buttons on an English code; several at once; being told apart, closed by
    hand or timed out ("Dismissing here clears it on the iPhone").
  - **Tried 2026-12-23 and 24** (from a script, made-up messages under a test name, not as administrator; the owner's Windows 11):
    - Windows shows one banner at a time, the others wait their turn. One removed while it waits never shows.
    - Removing one (as when the iPhone clears it) takes it off the screen and out of Windows' list; after a run the list was empty.
    - Told apart: time over (the banner goes, it stays in the list) gives its own event, hiding one ourselves another, and our
      own removal gives none. So "Dismissing here" can leave out what only timed out. × by hand: still to be seen.
    - How long a banner stays is Windows' own: ~6.5 s in one run, over 20 s in two others. Not looked into why.
    - A banner can't be seen by a program (no window or accessibility entry of it was found), so **by hand, still:** Windows' own copy
      button on an English and a Turkish code, ×, a click, and the same as administrator, installed and from the zip.
  - **By hand with the owner** (2026-12-24, made-up messages over the app's own code): Windows' Copy button came on an English
    code, none on a Turkish one. × on the banner and in Win + N each told PhonyScreen "put away by hand"; a click opened the app
    on the iPhone. × and a click arrive as administrator too. Still to do, in 0.9.0's hand pass: installed and from the zip.
    Not looked at: whether a code copied by Windows' button stays out of the clipboard history.
  - **The setting:** "Cards top right / Cards bottom right / Windows' notifications" doesn't fit side by side in Settings. Of two
    versions the owner picked two rows (2026-12-24): "Show messages as" (Cards, the default / Windows' notifications), and the
    cards' corner in the row below, for calls too. **Built** the same day (branch `windows-notifications`).
- [x] **Round 2: the mockups for the rest of the scope above** (2026-12-22, against the same HIG pages; today's pieces
  drawn off screen by the app's own code, nothing tried by hand).
- **Decided for all of round 2 (owner 2026-12-22):** the cards' look (dark, title 14, text 13, small lines 12; setup
  follows the theme). Buttons get a pressed look and act on release over the same button (today they act on the press,
  unlike Settings and the bar), 44 px to hit on a touchscreen. **A deeper blue (10, 99, 201) under white words
  everywhere, Settings too:** today's `ACCENT` gives 3.6 to 1, the new one 5.8 (Apple asks for 4.5); marks and icons
  keep `ACCENT`. In and out: a short fade with an 8 px slide, at once with Animation effects off.
- [ ] **4. "Couldn't reconnect" (0.9.0): first of round 2, its own PR** ("Couldn't connect" uses the same `_failure` block).
  - **Buttons are cut off** (found 2026-12-19 for the smallest mini mode; measured 2026-12-22, it's much more): at 1080p
    and 100 % the last button is below the picture for all 11 problem texts in mini mode's default size, in the smallest
    mini mode and on the smallest phone; at 150 % for all 11 in the smallest mini mode, for 9 on the smallest phone, for
    the three that offer Open setup in the default mini mode. In the smallest mini mode Try again is partly cut too.
  - **The text ignores Windows' scaling** (`overlays.text_size`: 14 px at Medium at 150 %, as small as 9 at 100 %). **The
    locked, paused and connecting screens use it too: they follow the scaling as well, in this PR** (owner).
  - **The new one:** a card in the middle: the mark, the title, why, "Trying again in 5 s", the blue button as wide as the
    card, then Get help and Report an issue in one row, each as wide as its words need (at Small and below Help / Report,
    and Download for Open download page). On the smallest phone and in small mini mode a shorter sentence per problem.
  - **Test:** every problem text at every size preset, the smallest phone and mini mode's range, at 100-200 %: every
    button inside the picture, and at least 10 px between its words and its edge.
  - **Built 2026-12-23** (`failcard.py`, branch `couldnt-reconnect`): the approved design, for "Couldn't connect" too. Not
    discussed before: a phone on its side gets the words on the left and the buttons on the right where the tall card doesn't
    fit; Try again stays during a try on "Couldn't connect" as well, and the line under the text only says "Trying again…"
    then, so nothing moves under the pointer; the report card gets the bottom, this one moves up, and where both don't fit
    (Small) it gives way until the report card is put away. Taps on these buttons never worked on a touchscreen: now they do.
    The deeper blue is on every blue button with white words. After the pictures (owner 2026-12-23): the short sentences name
    the iPhone ("Unlock the iPhone and check its Wi-Fi, or plug it in."), and the report card's text follows Windows' scaling
    too (at Small and 150 % it was drawn at 100 %).
    **The owner's first try (2026-12-23, 16:26-16:41):** the buttons, taps and the pause good. Fixed after it, tests first:
    - **Size without a picture:** disconnected, connecting or paused, a size or mini mode was only saved (`end_resize` needed a
      mirror), and the window jumped as the picture came back. Now it follows at once in the last picture's shape
      (`last_shape`, the placeholder's before there was one), on its side too, and mini mode's key works without a connection.
    - **"Open setup" left the old PhonyScreen running:** its window closed, but a Wi-Fi search under way went on for 52 s, wrote
      its "Waiting" lines, and opened a connection to the iPhone 42 s after the setup was closed. Any quit during a search did
      this, in 0.8.3 too. Now the search ends with the window (`Tunnels.stop`), and the process at the latest 10 s after it
      (`launcher.leave`).
    - **Windows Hello:** seven requests in three starts, four of them failed by Windows (`0x80098044`). PhonyScreen itself asked
      once per start and at most once more. The log doesn't say what a request was for; nothing changed yet.
    **To do:** the owner's second try.
- [x] **5. The QR card (0.9.0): second, its own PR.** Today the site a link opens is left out when there's no room, which on the
  owner's laptop is always so at Medium; a long one is cut at its end, the part that tells a fake; on the smallest phone
  and in mini mode the bar runs past the screen (`draw_qr_chip`).
  - **The new one:** the site on its own line, always; a long one wraps (two lines, up to four on a narrow phone), and
    only then its beginning is cut, never its end. Open link and Copy under it; "Copied" on the button for 2 s. A card too
    tall for the room under the code moves up over it.
  - **Foreign letters (owner):** a name that isn't plain ASCII also shows its xn-- form (the `idna` package, already in
    the lock). Letters that aren't Latin: the xn-- form is the title, and under it "Foreign letters, looks like
    apple.com" (owner's wording: "Looks like apple.com" alone can be read as "this is apple.com"), as a small line under a
    perfect "apple.com" is easy to miss. Latin ones, Turkish too: the name is the title, the xn-- form under it.
  - **Test:** a Cyrillic "apple.com" -> xn--80ak6aa92e.com as the title, with the whole line under it, also in the
    smallest mini mode; "çiçek.example" stays, with xn--iek-1lab.example under it; a code that already holds an xn-- name
    shows it as it is; plain names show one line.
  - **Built 2026-12-23** (`qrcard.py`, `qrscan.site_of`, branch `qr-card`): as designed. Not discussed before: lines break after
    dots and hyphens; Small (under 240 px at 100 %) has a third line for the site, so usual ones are whole there; a script
    Segoe UI doesn't have says only "Foreign letters"; fewer lines where the card would be taller than a phone on its side.
  - What the card names and what opens come from the same place (`link_of`, `site_of`).
- [ ] **6. The rest, after those two (0.9.0, from 0.9.1 on 2026-12-23, owner), in small PRs:**
  - **Passcode card:** the words wrap (in mini mode they ran out of the card), Number pad as wide as the card, bigger dots
    for the digits typed. **The card keeps its height** however many digits are typed (the words keep their place under
    the dots; the mockup was measured with 0-14 digits at every size).
  - **Tips:** all three at once (owner; not one at a time), each as a title with its line under it, so nothing is cut;
    All gestures is a real button.
    **Both built 2026-12-23** (`introcards.py`, branch `passcode-tips`), as designed. Not discussed before: under 220 px at
    100 % the passcode card leaves its lock out, so the words get the room; many digits' dots get smaller and closer, so
    each one shows; the tips wait where they don't fit (a small phone on its side); "All" where "All gestures" doesn't
    fit. **To do:** the owner's look at the pictures and their try.
  - **Toasts:** one bubble with a tick, an "i" or an exclamation mark, instead of one capsule per line; 3 s, plus 1 s for
    every 20 letters, up to 8, problems at least 6; at the bottom while a card is at the top (today it hides behind the
    tips card). **The recording sign gets a Stop button** (owner); in mini mode only the time.
    **Built 2026-12-23** (`shortmsg.py`, branch `short-messages`), as designed. Not discussed before: a phone under 190 px at
    100 % shows only the time too, with 12 px text; the sign and the message go to the bottom together; what lasts until
    something follows ("Sending…", "Saving…") stays until then. **To do:** the owner's look at the pictures and their try.
  - **Setup's buttons:** the step's own button is blue and last (today "Check again" is, although setup checks by itself
    every 3 s); Check again and Skip grey; the waiting line across the whole width; Tab and Enter work. "Open the guide"
    without "Stuck?", so it stays clear of Skip on the notifications step.
    **Built 2026-12-23** (branch `setup-buttons`), as designed. Not discussed before: after a problem Check again is the
    blue one (nothing else helps); "Start PhonyScreen" at the end sits at the right like "Start setup"; Enter without Tab
    presses the blue button, and nothing on a step that has none. **To do:** the owner's look at the pictures and their try.

## 10e. 0.9.0: a volume button on the bar ✅

Added 2026-12-19 (owner). Nothing is built before 0.8.0 ships; then it runs like 10b: a screenshot or mockups
first, phone-check numbers in the PR, Animation effects off = no animation.

- [x] **First: a short HIG check and two mockups** (2026-12-23: three, on the full-size bar and in mini mode). Apple's HIG pages on buttons, sliders, popovers, icons (SF
  Symbols' speaker set) and accessibility, as a table (what we'd do, what the HIG says, the pick), and two mockups of
  the mini mode bar with the button, for the owner to pick from.
- [x] **The button** (mini mode's bar; the full-size bar too, see below): one speaker button. A click mutes or
  unmutes; the icon shows the level like Apple's speaker symbols (0-3 waves, a slash when muted). Scrolling over it,
  or holding it, opens a small pop-out slider (HIG popover / slider: anchored to the button, closed by a click
  elsewhere, the value live while dragging). Hit target big enough for touch, `uianim` hover and press, acts on
  release like the bar's other buttons, a tooltip like theirs; Animation effects off = no motion.
  - The same volume as F11 / F12 and the volume HUD (`pc_volume`, `volume_step`, `volume_hud`); muting keeps the
    iPhone's own speaker silent (with the phone-mute logic: `_phone_mute_loop`, `_press_volume`, `sound_here`).
  - The pop-out reaches outside the mini window, which is shaped to the phone and the pill: either the window's
    shape grows for it while it's open, or it's a small window of its own (owned by ours, like the pill's click
    catcher). Part of why this is 0.9.0, not 0.8.1: a feature, not a follow-up.
  - **The full-size bar too** (Claude's view, the owner to decide): yes, for consistency. The full-size bar has room
    for it, and the same control in both places is easier to learn; F11 / F12 and Settings › Sound stay as other
    ways to the same volume.
  - **Link to 10f's earbuds item:** if the audio stream can be stopped and started mid-session, "muted" could stop
    it, so muting also frees Bluetooth earbuds for the PC. Decided once that investigation has its answer.
- **Decided (owner 2026-12-23): "1", the slider under the button,** a pill over the top of the phone. Turned down: an
  upright slider like Control Center's, and the bar itself turning into the slider. With these changes to the mockup:
  1. Holding the button and moving changes the volume from where it is now, never to the pointer's place on the track
     (20 % became 60 % at once). A click or drag on the slider's own track goes straight there.
  2. Volume never moves the window: pressed and moved straight away, the slider opens and follows.
  3. The bar doesn't fade while the slider is open. Esc closes it, and nothing reaches the iPhone.
  4. F11 / F12 show the same pill in the same place, and move the slider if it's open.
  5. "Mute iPhone speaker" no longer counts as input to the iPhone, in the same PR.
- **What the HIG adds** (2026-12-23: sliders, popovers, buttons, toolbars, icons, SF Symbols, playing audio, accessibility,
  gestures): low on the left, live while dragging; a pop-out points at its button and closes on a click outside; a
  hidden gesture needs another way that shows (the tooltip, Settings › Sound, F11 / F12). It tells iPhone apps to use
  the system's volume control instead of a slider: not our case, this is only PhonyScreen's volume on the PC.
- **Built, phone check and the owner's try done (2026-12-23, #336)** (`phonyscreen/volume.py`): click = mute or back;
  held 0.35 s or moved = the slider; the wheel = a notch, the pill for 1.6 s (not from under the pointer); a finger's tap
  = the slider, whose speaker mutes. Where the bar has no room for Volume it's a row with its slider in "⋯", which stays
  open. Choices not discussed before:
  - Muted isn't saved: a new start plays at the saved volume. It stays muted over a reconnect.
  - Turned up while muted (F12, scrolling up): the volume from before comes back, and only the next step goes higher;
    F11 or scrolling down leaves it muted (owner 2026-12-23). The slider dragged while muted starts from 0, as it shows.
  - With "Sound on this PC" off the button is struck through, and a click (or turning it up) turns that on.
  - With the slider open, F11 / F12 are its own even while nothing plays (else they are the iPhone's then, as before).
  - The smallest mini mode's pill has no per cent, or its track would be 36 px long.
  - **Phone check** (2026-12-23, Wi-Fi, from source, Legal Notices scrolled 10 s each; pictures a second received / shown,
    then the window's turn, median / longest): the slider closed 58.8 / 58.8, 2.9 / 23 ms; open 59.1 / 59.0,
    3.2 / 52 ms; dragged all the time 58.3 / 58.1, 3.0 / 40 ms. No packets lost, no restarts. Muted and back, held
    open, pressed and moved, Esc twice: nothing reached the iPhone. "Mute iPhone speaker" switched four times in 16 s on
    a page that didn't move: no restart, not counted as input.

## 10g. 0.9.0: the bar redesigned ✅

Added 2026-12-20 (owner). The design was settled on 2026-12-22 (the HIG check, three bars, then two more rounds on the
picked one; the mockups and the owner's screenshot stay out of the repo). **0.8.3 is out (2026-12-22), so the build can start**:
it's one PR, before 10e's volume button.

The model: the toolbar of Apple's Xcode Simulator on macOS 26. One floating capsule above the phone: the window
buttons, the iPhone's name with its iOS version below, then Home, Screenshot and Rotate as plain icons.

- [x] **The HIG check** (2026-12-22: toolbars, windows, buttons, icons, accessibility, sliders, popovers). What it adds
  to the pick: at most three groups; a set order in which buttons move into "⋯"; a title under 15 characters; a
  hidden bar needs a sure way back; the bar goes quieter while another window is in front (today's doesn't); buttons
  at least 28 px at full size (Apple's 44 for fingers doesn't fit a phone this narrow).
- [x] **The mockups.** Turned down: three islands (the name as the menu: Photos and Settings always two clicks) and a
  bar that opens when needed (covers the top of the phone). Also a bar ~13 px wider than the phone on each side: the
  phone would no longer start at the window's left edge, which about a dozen places assume, the one that turns clicks
  into taps among them; the gap to Settings would grow from 8 to 21 px, and 10h's resizing by the edges gets harder.
- **Decided (owner 2026-12-22): "A", one capsule, never wider than the phone.** px at 100 %:
  - Left to right: the title, the phone's buttons and "⋯", a divider, minimize and close (Windows' order, on the
    right). It stays dark in both themes.
  - **Title:** the model ("iPhone 17", never the iPhone's own name: that often holds a person's name, and the bar
    shows in screen shares), with Wi-Fi or USB under it. A long model loses the first word ("17 Pro Max").
  - **Faded:** nothing stays (changed 2026-12-23: the owner tried a dot in its place and turned it down, below).
  - **Mini mode** stays in "⋯" and on F10 (Ctrl + 0): no button on the bar.
  - **Sizes:** 40 high, 6 above the phone, title 13, second line 11, icons 17 in buttons 28 wide (18 in 32 at Large).
    The Simulator's, estimated from the owner's screenshot in points: 52 high, 12 above the phone, 13 and 11, icons 19
    at a 39 pitch. The text already matches; ours stays smaller because it has more buttons.
- **What fits, by the phone's width with its frame** (px at 100 %; the first that fits):

  | From | Before minimize and close |
  | --- | --- |
  | 409 (Large) | title, Home, App Switcher, Rotate, Volume, Photos, Settings, "⋯" |
  | 341 | the same, with 28 px buttons |
  | 313 (Medium, 1080p at 100 %) | without Photos |
  | 285 (Medium, the owner's laptop at 150 %) | without Photos and Settings |
  | 241 (Small, 1080p at 100 %) | the connection's sign instead of the title |
  | 213 (Small, the owner's laptop) | also without Volume |
  | less (the smallest phone) | the connection's sign, Home, App Switcher, "⋯" |

  What isn't on the bar is in "⋯", Photos and Settings at its top. With Settings in there, the update dot is on "⋯" and
  on its row.
- **As drawn:** while the iPhone is locked the keypad takes App Switcher's place (Rotate's in mini mode), so nothing
  moves. Mini mode's bar: the connection's sign, Home, Rotate, Volume, back to full size, close. Rotate goes upright,
  right, left and back, like mini mode's button today. A tap on Volume opens its slider on a touchscreen (10e). The
  slider lies over the top of the phone, inside the window, which 10e wondered about.
- **The "⋯" menu:** the shortcut labels stay as today, by the setting `shortcut_keys` ("Ctrl+8" or "F8"); only the
  smallest phone, upright, has no room for them. One Rotate row, and only while Rotate isn't on the bar; no "Gestures
  and keys" (it's in Settings › Help). Two columns when one doesn't fit (10i's fix does that for today's menu), with
  10i's rule for the margin: the labels on the right end as far from the edge as the icons on the left start.
  - **Remember the menu's layout** (owner 2026-12-22: with this menu, not in #328). `chrome.menu_plan` measures the words
    anew twice per picture while the menu is open: ~0.55 ms each time on the iPhone check, no frames lost; 0.2-0.4 ms a
    picture more than the menu before it. Kept until something it depends on changes: the picture's size, Windows'
    scaling, a turn, a recording, the key setting, the font. A stale one could bring #318 back, so a test per input.
- [x] **The Rotate icon** (owner 2026-12-22): today's looks like "refresh". Of three of our own (a plain rounded
  rectangle with one arrow: quarter turn, tilted, upright and lying) **the tilted one**: beside App Switcher the other
  two look too much like its two upright rectangles. In the build: sharpen it at 17 px if it can be done without
  making it upright. On the 24-unit grid of `style.py`: a 9.6 x 14 rectangle, corners 2.3, turned 32 degrees to the
  left around (9.4, 13.9), line 1.8; the arrow an arc around (10.4, 13.2), radius 10.4, from 76 to 38 degrees, with a
  solid head, its tip at (20.8, 11.4).
- **Decided with the build plan (owner 2026-12-22):**
  - **Dragging:** a button pressed and moved more than a few px moves the window, at full size and in mini mode, and the
    button doesn't act; let go without moving, it's pressed. A larger distance for touch. Volume is left out if it
    clashes with its slider. Tests: a slightly shaky click is still a click; Close and Minimize never act after a drag.
  - Update and recording both on "⋯": red there, blue on its Settings row. Volume's place stays empty until 10e.
  - **No screen may lose a sharp size to the taller bar.** With today's `sizing.py` some would (24 of 336 combinations of
    common screens, scaling and taskbar): the size no longer fits (2304x1536 and 1440p at 200 %), or the smaller room
    moves the presets' shares (Medium at 1920 px high, 200 %). The fix is shown to the owner before the build.
- **Built (2026-12-22), phone check and the owner's try done (2026-12-23):**
  - **Sizes:** they are still worked out from the room 0.8.3's bar left (`chrome.sizing_room`), so none changed;
    `chrome.squeeze` lets the gap (6 -> 4) and then the bar (40 -> 35) give the few px a window misses.
    `tests/test_bar.py` compares every iPhone model at every work area from 700 to 2880 px, 100-250 %, with 0.8.3's rule
    written out there.
  - From 175 % the smallest phone and the smallest mini mode are a few px narrower than the bar needs (their frame isn't
    scaled): their buttons are 1-3 px narrower there.
  - **No dot (owner 2026-12-23, after trying it: everything else is good).** As designed and built, the faded bar left a
    dot, a small window of its own that brought it back. It's out: the bar fades away completely with 0.8.3's fade and
    comes back at the top of the phone, or on a tap on the frame above the screen. Clicks where it was go to what's
    behind; one while it fades either way still acts.
  - **Dragging:** 6 px with the mouse, 14 px with a finger (at 100 %; kept after the owner's try). A finger moves the window
    by itself (`finger_drag`), not through Windows' move loop, which follows the mouse.
  - A press counts for the button that was drawn: the iPhone locking meanwhile doesn't make App Switcher the keypad.
  - **Phone check** (2026-12-23, Wi-Fi, from source, Legal Notices scrolled 10 s each; pictures a second received / shown,
    then the window's turn, median / longest): the bar still 57.1 / 57.0, 2.3 / 18 ms; the pointer over its buttons
    56.4 / 56.2, 2.6 / 18 ms; fading to the dot (since taken out) and back, 14 fades, 56.2 / 55.1,
    2.9 / 63 ms; still again 55.8 / 55.7, 2.6 / 10 ms. No packets lost, no restarts. So a fade costs a little under one picture. Building the first fade took
    44 ms (18 of them its picture), the later ones 4-19 ms. Not compared with 0.8.3's bar in the same session.
- [x] **One PR** for the build: motion on `uianim`, interruptible, Animation effects off = at once, phone-check numbers.

## 10h. 0.9.0, 0.9.2 and 0.9.3: a Wi-Fi mirroring switch, sizes, a sharp frame, files both ways ⏳

Added 2026-12-21 (owner, from a friend's feedback). Nothing is built before 0.8.2 ships. Each item: findings first,
then mockups where it shows, then one PR. **Split (owner 2026-12-22):** the setup's quiet tries and the Wi-Fi mirroring
switch in 0.9.0, the rest in 0.9.2 (since 2027-01-02 most of it in 0.9.3, as marked below). **Since 2026-12-23** the sharp frame and the sizes are in 0.9.0 too, up to the cutoff.

- [x] **The setup tries quietly after "Try again" too (0.9.0, the first PR after 0.8.3;** owner 2026-12-22, who looks at
  it before it merges**).** Before its "file in use" question the setup tries five times, a second apart; after "Try
  again" it asks again at once (`PrepareToInstall` in `installer/PhonyScreen.iss` sets `I := 4`), so a lock of a moment
  shows the question a second time. Nothing breaks: another "Try again" installs.
  - Seen in CI (2026-12-22, `main` at 9c63fd4, x64, run 51077044311): PhonyScreen.exe was locked 0.13 s after "Try
    again", by what the log doesn't say. The test answers only once, so it waited until it gave up. The same files
    passed minutes before, and in the rerun.
  - **The PR:** the same quiet tries after "Try again", and `tools/ci_setup_smoke.ps1`'s in-use-retry answers a second
    question. If the step fails again before that, find out first what holds the file.
  - **Built (2026-12-22):** each "Try again" starts the five quiet tries over, and the log names the file each try finds.
    CI keeps a file open for ~3 s after "Try again" and wants one question about it; a second one, about a file something
    else holds, it answers, a third fails the step with the file's name. The step didn't fail again before this.
  - **Also in it (owner 2026-12-22): CI tests the update from the newest published release** (0.8.3 now), beside the one
    from 0.8.1, which stays. Its published setup, checked by its hash, then the new setup over it with its window open,
    run with the arguments that version's own updater passes: `updater.SETUP_ARGS` is `/SILENT /NORESTART /LAUNCH=1` since 0.8.2,
    without 0.8.1's `/SUPPRESSMSGBOXES`. RELEASING.md has a step to move it to the new release each time, and
    `tests/test_install.py` fails once it's a release behind. Right after a release `main` has the same version, so the
    installed PhonyScreen.exe is compared with the build's too.
- [ ] **Sizes "Auto" and "Actual" (0.9.0, from 0.9.1 on 2026-12-23, owner)** (replaces the "resizing set aside" note in "Ideas, not planned"):
  - **Auto**: dragging the window's edges snaps to the nearest size that keeps the picture sharp, picked again when
    the window moves to another monitor. (Edge resizing was removed on 2026-12-01; this brings it back, snapping.)
  - **Actual**: the real iPhone's physical size on every screen. Today's Actual (`sizing.py`: monitor raw DPI x
    2622/460 in, applied again on another monitor) is the start.
  - Before building:
    - (a) Measure how sharp text is at free sizes with high-quality scaling, against exact fractions (1/2, 1/3,
      1/4 of the phone's pixels, `sizing.preset_heights`).
    - (b) List the sharp sizes that fit on 1080p, 1440p and 4K at 100-200 % scale.
    - (c) Say whether Actual can be both physical size and sharp, or which one must give.
  - To settle with the findings: whether Small / Medium / Large stay beside Auto and Actual. A saved size must not change by
    itself after the update (owner 2026-12-23). To check too: two monitors with different scaling, the window at a screen
    edge, a touchscreen, dragging without a connection. The owner's idea to check: Auto is always a sharp size, Actual always
    the iPhone's exact real size, even if slightly soft; the same text shown in both, to decide.
  - **Findings (2026-12-23; nothing built, the owner decides):** measured with made-up iPhone text at 11 to 17 pt, through the
    decoder's own scaling (`frame.reformat`), without the stream's compression; no iPhone used.
    - **(a) The blur at in-between sizes comes from the scaling method, not from the size.** Exact fractions use the area filter,
      every other size `FAST_BILINEAR`, which skips pixels: strokes come out jagged and unevenly thick. Its error against an
      ideal picture is 24 to 32 grey levels of 255 at 1146 and 912 px. With the area filter it's 3 to 4, the same as at the
      exact 1/2 and 1/3. It costs 1.5 ms more a picture at 1146 px and 0.6 ms at 912 (8.5 instead of 7.0 ms, as much
      as Large takes today). Lanczos looks no better and takes ~100 ms.
    - **(b) Which exact sizes fit** (from `sizing.py`, with a taskbar): 1080p 1/3 and 1/4 (874, 656 px), at 200 % only 1/4; 1440p 1/3
      and 1/4; 4K 1/2, 1/3 and 1/4; the owner's laptop (2304 x 1536, 150 %) 1/2, 1/3 and 1/4. Today's names already take them
      where one is near: not sharp are Small on 1080p, Large on 1440p and 4K, and Large on 1080p at 200 %.
    - **(c) Actual is almost never an exact fraction** (owner's laptop: 1146 px = 1/2.29; 27" 4K: 930 = 1/2.82; 24" 1080p: 523 =
      1/5). With the area filter that no longer matters to the eye, so it can be both: the real size and crisp. It relies on the
      size the monitor reports, and is smaller than real where the iPhone doesn't fit (1080p at 13.3": 944 px needed).
    - **Small, Medium and Large stay.** Their heights don't change with the filter, so no saved size moves by itself.
    - **Auto as a button of its own is always one of the others** (Large on 1080p and the owner's laptop, Medium on 1440p and 4K). It
      only gets a meaning with dragging.
    - **Dragging the edges** can't use the frame: a press there starts a swipe on the iPhone. It needs a strip of its own just
      outside it (as `pillcatch.py` has for the bar), over other programs' windows, ~8 px wide: fine for a mouse, too thin
      for a finger, for which Settings stays. While dragging only an outline would jump from size to size, and the window
      changes once on letting go, so the picture's frame rate isn't touched. Two monitors: the names are worked out again on each
      one already (`refit_to_monitor`); at a screen edge the opposite corner holds still and `fit_on_monitor` moves the window
      in; without a connection sizes already work (`last_shape`). Two monitors and a touchscreen can only be tried by hand.
    - **Proposal:** the area filter at every size in 0.9.0 (one line and its tests). Dragging with Auto in 0.9.2 (now 0.9.3).
  - **Decided (owner 2026-12-24):** the area filter in 0.9.0, a PR of its own; dragging the edges with Auto in 0.9.3. Small, Medium, Large and
    Actual stay, no saved size changes by itself. **Built 2026-12-24** (branch `better-scaling`, `mirror.LeanDecoder._replan`,
    `tests/test_scaling.py`). Measured on the owner's laptop with a made-up scrolling picture through the real decoder and window
    (60 a second, a minute each, no iPhone): Actual 60.0 a second before and after, 32 and 34 pictures later than 34 ms, the
    processor at 14.9 and 15.6 %, 3.1 and 4.0 ms to scale a picture (after, once more: 60.0, 39, 16.6 %). Large is unchanged (60.0 and 59.9). In an earlier round, with
    other work on the PC, one run of each way had a single hitch (1.4 s before, 0.8 s after); on the quiet PC neither had.
- [ ] **The iPhone's frame drawn sharply at every Windows scale (100-200 %) (0.9.0, from 0.9.1 on 2026-12-23, owner)**: the bezel, its corners and the
  hairline edge (`shadow.py`), checked at each scale in both themes.
  - **Built 2026-12-23** (branch `sharp-frame`), the owner's go-ahead on the drawings the same day: Apple's continuous corners
    (`phoneshape.py`: one function for the window's shape, the frame, the screen's opening, the hairline, the shadow and the
    animations), lines a whole number of pixels wide at every scale, a smooth edge in place of Windows' steps with their light
    dots, Settings' and Photos' edge drawn the same way (their corners stay quarter circles). Compared with a real App Switcher
    card on 2026-12-24 (docs/FINDINGS.md #12): 62 pt holds, our curve within half a pixel of the card on average.
- [ ] **The corners' curve, fine-tuned (0.9.2)** (owner 2026-12-24): `phoneshape.py`'s easing from 1.6 to 1.8 radii and the arc
  from 34 to 37 degrees, as measured twice on an App Switcher card (docs/FINDINGS.md #12: 0.39 -> 0.11 px off at the
  iPhone's own resolution). The 62 pt radius stays.
- [ ] **The same corners for the cards and Settings (0.9.3)** (owner 2026-12-23): the notification and call cards, the cards over
  the picture, Settings and Photos. The bar stays as it is.
- [ ] **The theme change's fade shows from its start (0.9.2)** (owner 2026-12-23; in 0.8.3 too): the first change after a start
  redraws all of Settings in the new theme (80-160 ms), and the fade's 0.22 s (`uianim.THEME_FADE`) count from before that
  drawing, so mostly its end shows. Count from the first frame shown (`panel_fade.start` in the viewer gets the loop
  turn's time). It also makes `test_theme_choice_cross_fades_the_whole_panel` fail now and then (3 of 12 runs on main):
  that test shows whether it worked.
- [ ] **The app search's words stay in their box (0.9.2)** (found 2026-12-24 while preparing the README's clip; in 0.8.3 too): on a
  small phone, as in mini mode, "Open an app on the iPhone" and "Couldn't read the iPhone's apps" run past the box's right
  edge (`appsearch.AppSearch.draw`: the typed text and the names are cut to the room, these two aren't).
- [x] **App icons land where they're dropped** (known issue #371, found by the owner 2026-12-24; 0.8.3 too): a dragged Home
  Screen icon was placed half way to the top left corner. Our finger was number 0 in the touch report, like its empty places at
  (0, 0). Four versions of the report tried by the owner on the iPhone (docs/GESTURES.md §1); the smallest fix that works is
  Xcode's: our finger is number 2. A dragged word lands right too (the owner, the same day).
- [ ] **A press that rests first is no Home swipe (0.9.2)** (owner 2026-12-24, found in the code; the rule itself, fed a press that rests 0.6 and 1 s, says so too; not tried on the iPhone): a left press in the bottom 5 %
  that rests like a long press before it moves up (an icon in the dock, say) shouldn't go Home or open the App Switcher.
  `touch.HomeSwipe` starts at the press and never asks whether it rested before its first move: dragged up 10 % of the screen
  and slowed before the lift it counts as App Switcher, let go within 1.5 s as Home. A test of a press, a rest, then the drag;
  the swipe up and hold (`held_before_lift`) must stay as it is.
- [ ] **Big files over Wi-Fi, option 2 (0.9.3)** (known issue #305; from 10f, owner 2026-12-21: still needed after option 1, not option 3): the
  file in small pieces between video packets, its upload rate capped so the picture keeps its share (44 MB at ~3 MB/s
  = 15 s); a deeper patch into pymobiledevice3's connection writer. After option 1 (0.8.2) a 44 MB send still left
  the picture at 0 frames a second for a few seconds and restarted the stream 1-4 times (each restart can show the
  iPhone's "viewed remotely" banner). Measure the same sends before and after.
- [ ] **Files both ways by drag and drop (0.9.3)** (feasibility first, findings before anything is built):
  - (a) Can PhonyScreen learn which file is being dragged inside the iPhone's picture, without an iPhone app?
  - (b) If not: what a Files panel like the Photos panel could reach (today AFC reaches the camera roll's `/DCIM`;
    app folders and iCloud Drive are to be checked).
  - (c) Windows to iPhone: paste by itself where the file was dropped when the Files app is open on a folder (today
    a drop puts the file on the iPhone's clipboard and the drop card says how to paste it in Files: `dropfile.py`,
    `dropin.py`).
- [ ] **Wi-Fi mirroring switch (0.9.0)** ([#282](https://github.com/froglead-master/PhonyScreen/issues/282), a user,
  2026-12-20; moved from "Ideas, not planned" by the owner 2026-12-21): Settings › General, **on by default**.
  - **Off:** PhonyScreen waits for the cable, stops when it's unplugged, and never falls back to Wi-Fi.
  - **Investigate first:** whether the iPhone's own Wi-Fi access (lockdown's Wi-Fi connections, which setup turns
    on: `launcher.py`, `pmd3 lockdown wifi-connections on`) can be switched off and on again cleanly with it, so the
    cable is the only way in while it's off. Findings before building.
  - Replaces the `--usb` launch option (the shortcut it was until now).
  - **Part 1 built 2026-12-23** (branch `usb-only`), with the owner's place and words: "Use only the USB cable" in Settings ›
    General, the calm card "Plug in your iPhone" with "Use Wi-Fi too". Found on the way: a "cable" tunnel could go over
    Wi-Fi when Apple's driver lists the iPhone there too, and the launcher could put old settings back. The setup never
    searches over Wi-Fi and now says that the switch is on. PhonyScreen still turns on the iPhone's Wi-Fi access at its
    first cable connection, also with the switch on: that belongs to part 2.
  - **Decided (owner 2026-12-23):** two PRs. Only the first, PhonyScreen's own switch, in 0.9.0, after the other cards.
    Settings and the guide say only that PhonyScreen uses the cable, nothing about the iPhone's own Wi-Fi access. The second
    waits for the owner's decision, in 0.9.3. #282 is answered by the owner alone.
  - **Findings (2026-12-23, from the code and what others published; nothing tried on the iPhone yet):**
    - The iPhone's own Wi-Fi access is one value (`EnableWifiConnections`), read and written over the cable. Setup only
      ever writes "on" (`remember_usb_phone`); "off" is the same request. Whether iOS takes it, closes the way in at once
      and takes "on" again is what the iPhone check has to show.
    - **It needs the cable, both ways.** Turned off over Wi-Fi it would cut the line it came on, unconfirmed; once off, only
      the cable can turn it on again.
    - **It looks like one value for the whole iPhone, not one per PC** (the request names no PC): off would also end Wi-Fi
      syncing with iTunes, Apple Devices or a Mac.
    - **It may not close every way in:** newer iOS versions have a second one over Wi-Fi (remote pairing), which PhonyScreen
      doesn't use. So Settings must not promise "only the cable", just that PhonyScreen uses only the cable.
    - **Trap in today's code:** config `wifi_enabled_for` makes setup's "on" happen once per iPhone. Unless it's forgotten when
      the switch goes off, turning it on again would never reach the iPhone.
    - **Half-way failures:** PhonyScreen's own switch is saved first and holds by itself, whatever the iPhone does. The
      iPhone's part is only done once read back; until then it's kept as "still to do" and tried at the next cable
      connection (cable pulled, locked, refused, PhonyScreen closed). Switched on while the iPhone's is still off, the
      window has to say "plug it in once", not "didn't answer on Wi-Fi".
    - **Size:** two PRs. (1) PhonyScreen's switch: medium (launcher, window, Settings, setup, the waiting screen, words), all
      testable without the iPhone; it does everything #282 asks for except closing the access of an iPhone already set up.
      (2) The iPhone's own access: small, but only after a 10-15 minute check with the cable.

## 10j. 0.9.1, 0.9.2 and 0.9.3: setup's errors, and what 0.9.0 left ⏳

Added 2026-12-25 (owner), the day 0.9.0 came out. The first item is 0.9.1 on its own; the others are 0.9.2, in the
order below since 2027-01-02.

### The list until 12 January

Agreed 2027-01-02 (owner). The last new code goes in on 9 January; the hand pass is on the 10th and 11th. The owner tries several
finished parts together, in one test build with one list of steps.

1. Calls as Windows' notifications (merged), then the builds keep the two old setups they update from instead of downloading them
   each time.
2. A silent setup never waits for an answer: `winget upgrade` runs it, and winget has PhonyScreen since January.
3. Photos says when it couldn't read all of the iPhone's library.
4. No "Missed call" for a call declined on the PC, and no old one twice.
5. Setup goes back to PhonyScreen when it's closed; the log lines (disk image, shortcuts, mini mode).
6. Bursts in Photos, then its tabs.
7. Small fixes: the app search's words, a press that rests first, the theme change's fade, the corners' curve, the bar's title.
8. Copying from a card (10c), only if there's time.

"Fix it" comes in only if an affected user confirms the steps by 6 January.


- [x] **Setup shows the real error (0.9.1).** The iPhone can trust the PC while Apple's service can't save the new pairing (its
  answer is 183: the older pairing file is still there). Setup then waited at "Trust this computer" for good, and every try
  asked the iPhone for a new pairing. The other steps hide errors in the same way, and Wi-Fi access was ticked even when turning
  it on had failed.
  - Every step says what's really wrong, what to do next and the error code, and the log has a line. Nothing from a pairing
    file or the iPhone's number gets into the log.
  - While the pairing can't be saved, setup stops asking the iPhone. It goes on with Check again, or when the iPhone is
    plugged in again.
  - Wi-Fi access gets its tick only when it's on.
  - Pictures of every message first; every error tested with simulated answers. The guide's steps are online before the
    release that links to them, and say so as long as nobody has confirmed them on an affected PC.
  - Built 2026-12-25 (#384): setup asks the iPhone directly instead of through a helper program. A slow tap is never an error, and
    when Apple's service fails, no step blames the iPhone.
- [ ] **"Fix it" for a pairing that can't be saved (0.9.2 if confirmed by 6 January, else later),** once the steps are confirmed on an affected PC: PhonyScreen asks, then
  renames the one old file as a backup (administrator rights once) and pairs again. Nothing is deleted, and if the new
  pairing doesn't come, the old file goes back. Deleting and saving again through Apple's service doesn't help when the
  service may not replace the file (tried with made-up files: the same 183).
- [x] **The shortcuts work after a second start (0.9.2)** (known issue #381): a new copy asks Windows for Win + Shift + I and
  Win + Shift + K while the old one still has them, and didn't ask again. Findings (2026-12-25): it happened at every start with
  another copy open (4 of 4 in the owner's log, 3 of 3 tried; 76 of 76 other starts got them), the same copy hidden in the tray
  included. Now it asks again every 0.5 s until it has them (5 of 5 real starts, within 0.5 s of the old one's end), and every
  30 s if another program keeps one.
- [x] **A second start shows the open window (0.9.2)** (owner 2026-12-25): until 0.9.1 it closes the open copy and connects again (~10 s, the
  iPhone locked on the way). The new start asks the open copy first; the same copy and version, if it's fine, comes to the front
  as after a click on the tray icon, Windows Hello included. The new one takes over, as today, when the open one is another
  version or copy, hangs (no answer in 3 s), has had no connection for 30 s, or anything is unclear; also after setup and for
  "Run as administrator" over an ordinary copy. Starts by the updater never ask. A start with Windows does nothing while a copy
  is open. An administrator copy is asked to close instead of being ended by force after 10 s. Built 2026-12-25 in two parts: the
  question and the way to the front first, tried by the owner from the Start menu and with an administrator window, then the rest.
- [x] **A VPN or proxy that blocks the connection is named (0.9.2)** (#393, owner 2026-12-28): v2rayN's TUN mode blocks IPv6 for every other
  program, and the tunnel uses only IPv6. The card says that Windows blocked the connection, only when the connection to the tunnel's own
  address is refused (10013 or 5; the real number isn't confirmed yet, so the log has it whatever it is). It keeps trying by itself. The
  guide's section came first, on 28 December. Not planned: a tunnel inside PhonyScreen as a way around it (frame rate).
- [ ] **The log says which disk image was used (0.9.2, small)** (owner 2026-12-30, after #401): one line when Apple's developer disk image is
  added, with its build (27B52, 27C47) and whether it was the copy saved on the PC or a download, so a user's report shows it. The helper
  that adds the image says this already, but its output only reaches the log when it fails. While trying #401 the log couldn't tell which
  copy was used; the helper's connections and the version on the iPhone had to.
- [ ] **The log says when a shortcut is pressed (0.9.2, small)** (owner 2026-12-28): when Win + Shift + I or Win + Shift + K arrives and what
  PhonyScreen did: shown, brought to the front, hidden, not hidden because Windows Hello is asking, the keyboard went to the cards, or no
  card was there. While trying the second start, a check of Win + Shift + I failed, and the log couldn't tell a press that never came from a
  bug: a hide or show has a line, but not what caused it.
- [x] **Calls as Windows' notifications too (0.9.2)** (owner 2026-12-25 and 28), when "Windows' notifications" is chosen; cards stay the
  default. Two tries by hand with made-up calls came first. The whole call stays in Windows' notifications, from ringing to Hang Up:
  - Every change is a new notification under a new name, and its buttons do nothing for the first second. The way that should flicker
    less ("pendingUpdate") is out: every click arrived as a click on the notification itself, and the ringing call came back.
  - If Windows takes a call away by itself within a second (Do Not Disturb without calls: 40 ms), its card shows and Windows isn't
    asked again for that call; later, it's shown once more, then the card. Without this rule one call was shown 298 times in 11 s.
  - x or Hide during the call: quietly into Windows' list, with Hang Up. x while it rings: in the list until it stops ringing.
  - Out of the list when the call ends, is answered on the iPhone, Bluetooth drops or PhonyScreen quits; after a crash, at the next start.
  - Open: Windows' notification program can hang (once, after about 80 made-up calls) and still report each one as shown.
- [ ] **Setup goes back to PhonyScreen when it's closed (0.9.2),** if it was opened from the "Couldn't connect" card. Today
  PhonyScreen ends with it.
- [ ] **Apps that are also on the PC notify twice (0.9.3),** WhatsApp for example. Findings first: could PhonyScreen notice that
  and offer once to turn its own notifications for that app off? It never hides a message by itself.
- [ ] **A silent setup never waits for an answer (0.9.2)** (owner 2026-12-25): since 0.8.2 the setup asks "Try again" / "Cancel" when
  another program uses one of PhonyScreen's files, also in a silent install, where nobody may see it: `winget upgrade` would
  wait. A silent install that doesn't come from PhonyScreen's own updater (no `/LAUNCH=1`) ends after its quiet tries
  instead, with an error code and nothing changed. The updater and a setup run by hand keep the question.
- [ ] **No "Missed call" for a call declined on the PC (0.9.2)** (owner 2027-01-02, seen while trying real calls): iOS makes a missed
  call of a declined one 0.3 s later, and PhonyScreen announced it. Calls nobody answered are still announced. Found with it: iOS sends
  its whole list again with each new missed call, and PhonyScreen knew an old one for only 10 minutes.
- [ ] **The log says how mini mode was turned on or off (0.9.2, small)** (owner 2027-01-02): by the bar, the menu, the shortcut or the tray.
- [ ] **Photos says when it couldn't read all of the library (0.9.2)** (owner 2026-12-25): a photo hidden or deleted a moment ago is only
  in the library's log file. When that couldn't be read, or only part of it came, the photo showed without a warning, and a new
  one was missing. One more try, then hide everything known to be hidden, show the rest and say so.
- [ ] **Photos shows one picture per burst (0.9.2)** (owner 2026-12-25), as the iPhone does. Tried with a real burst; if a picture the
  iPhone shows would be missing then, bursts stay as they are.
- [ ] **Tabs in Photos: All, Favorites, Photos, Videos, Screenshots (0.9.2)** (owner 2026-12-25): what the iPhone's library says decides, not
  the file type. Favorites isn't there while the library can't be read. Nothing about favorites in the log, not even a number.
- [ ] **The bar's title (0.9.2)** (owner 2026-12-25): the iPhone's model and the line under it with more room.

## 11. Public page (no app version, alongside 0.9.0) ⏳

- [ ] **Screenshots from code** [N7]: `tools/screenshots.py` draws the README's window pictures (with the shadow) at
  each release, so they can't go stale (window-settings.png showed pages 0.7.0 removed within a day).
- [x] **README's "What works" in four groups** [N8]: mirror and control, move things across, notifications and
  calls, privacy and updates (21 bullets now). Done 2026-12-14 with a shorter README (friends testing it: too long,
  install steps should be first): Install right under the intro, "What it does" in those groups, the details
  (updates, the log, known limitations) moved to docs/USING.md; 117 lines -> about 65.
- [ ] **Demo clip on a Windows desktop** [N8] (the owner records it): what only this app does, a photo dragged into
  Explorer, a notification card arriving, a file dropped in.

## 12. 0.10.0: accessibility and languages 💤

Added 2026-12-12 from the UX review. The interface is drawn by the app, so Windows' accessibility layer sees one
opaque window, and all text is English, written inline.

- [ ] **Keyboard access** [R20]: move between the phone, the pill and Settings without a mouse (arrows, Enter, Esc;
  the key that enters this mode to be picked: F6 and Ctrl + numbers are taken, Alt alone as in Windows' menu bars is
  a candidate). Then a UI Automation provider so Narrator reads the pill, Settings, setup and the cards; Windows'
  contrast themes and text size.
  - Text size (checked 2026-12-18: not followed; the windows scale by their monitor's DPI only, `winwindow.ui_scale`).
    Windows' Accessibility › Text size (100-225 %) is `HKCU\Software\Microsoft\Accessibility\TextScaleFactor`;
    read it with the theme's 0.5 s check (a registry read) and scale the words only, not the layout: one factor in
    `style.font` sizes, then every fixed height that assumes a text size (rows `p(34)`, buttons, the pill's tooltips,
    cards, setup's steps) measured from the text instead, checked at 225 % on every page. The settings switch follows
    by itself (its size comes from the words' px size, `panel.text_px`).
- [ ] **Text in a string catalogue, Turkish first** [R21], once the Settings texts are settled (v0.7).
  Second review (2026-12-14, N9): ~350 user-facing strings in 26 modules, a third in the settings panel; the
  catalogue first, before agent mode adds more text, then keyboard access.

## 13. Agent mode: AI agents drive the phone, supervised (no version yet: decided after 0.10) 💤

Decided with the owner on 2026-12-09, after an evaluation of the code (no code yet). Starts only
once everything above is done. A local MCP server lets AI agents (Claude Code, Claude Desktop, any
MCP client) see the screen and operate the owner's own iPhone, for apps with no API or web
version. Opt-in, off by default.

**Supervised, no guarantees** (owner: "like Tesla's self-driving"): the owner is at the PC and
watching. Confirmation before irreversible actions and the app allowlist are best effort, and the
docs say so. Nothing is designed to hide from apps or from the user that an agent is in control.
There is no indicator of an agent on the phone (undocumented Apple service, no iOS app): everything the
user sees and controls is on Windows. (iOS 27.3 shows its own screen-sharing icon for a while after the iPhone
restarts, agent or not: it says the screen is shared, not who drives, and PhonyScreen can't keep it on.)

- [ ] **Phone spike first**, one session. Questions to answer:
  - Do the developer services' app-state notifications name the foreground app, and do they work
    over PhonyScreen's own tunnel?
  - Does CoreDevice open a third-party app over that tunnel (system apps are refused)?
  - Does injected input keep the phone from auto-locking?
  - Does anything lasting show on the phone during a session? The "viewed remotely" banner at a
    stream start, and on iOS 27.3, for a while after a restart, the screen-sharing icon in the Dynamic Island.
- [ ] MCP server inside the viewer process, reached by a small `phonyscreen mcp` stdio relay over a
  named pipe that only the user's own processes can open. A second process with its own tunnel
  would knock the viewer's off the phone. The relay skips the admin relaunch and instance takeover.
- [ ] Tools: screenshot (with frame id and age), tap, long press, swipe, scroll, type, keys,
  Home, App Switcher, wait until the screen settles, status. Not offered: Lock / wake, Mute (a
  toggle PhonyScreen tracks), the passcode, reading the phone's clipboard, uninstalling apps.
- [ ] Agent input enters at `LeanMirror` with its own coordinates (screenshot pixels → 0..65535),
  not as window events, so the owner's own input can always be told apart. Actions planned on a
  frame that has since changed are refused ("take a new screenshot").
- [ ] Safety on Windows: an "agent is driving" look on the window, a global kill hotkey (lifts any
  agent finger, drops queued typing), auto-pause on any mouse / keyboard / touch in the mirror,
  and a per-session "Allow agent control?" prompt.
- [ ] **Unlocked phone only**: the agent pauses when the phone's screen goes to sleep (auto-lock or
  side button); only the owner resumes it, from the window, after unlocking. The agent can't wake
  the phone and never enters the passcode.
- [ ] **Blocked apps by default** (suggested: banking, Wallet, Passwords, Messages, Mail, Settings;
  overridable). Enforced only if the spike finds a reliable foreground-app signal; if the app is
  unknown, the agent pauses.
- [ ] Action log: text only (time, action, coordinates, result); **no screenshots kept on disk**.
  Screenshots still go to the agent: they are its only way to see the phone, and its app keeps
  them in its own history.
- [ ] Docs: supervised use, the no-guarantee wording, and a tip to turn on a Focus mode during
  agent sessions (notification previews from other apps show up in screenshots and can carry text
  aimed at the agent).
- Later: local OCR (Windows' built-in engine) for `tap_text` and best-effort "Send / Pay / Delete"
  confirmation, opening apps (Spotlight, then CoreDevice), multi-touch tools.

## 14. froglead.com download page (no app version) ✅

Moved here from v0.1.0 on 2026-12-09 (owner): until then, the GitHub release is the download.

- [x] Draft the froglead.com download page (repo `froglead-master/froglead-website`, Vercel):
  preview deployment only, **not live until the owner has reviewed it**. Live (2026-12-19):
  https://www.froglead.com/phonyscreen. It updates itself within 15 minutes of a release.

## 15. Later, separate project: iOS companion app 💤

A paid iOS app, **separate program, no GPL code inside it**, talking to PhonyScreen over a
simple documented protocol.

- [ ] Webcam + microphone for Windows.
- [ ] Lock Screen "Connected" Live Activity.
- [ ] Send to PC (share sheet).
- [ ] The protocol written up as its own document under a permissive licence, so the app can
  implement it without taking GPL code; PhonyScreen's side stays GPL.

---

## 16. Later: a final optimization pass 💤

Added 2026-12-21 (owner). A friend reports stutter, maybe while sending a file. When this starts: ask for their PC,
connection (USB or Wi-Fi) and a log (Settings › Help › Report an issue), then measure before changing anything.

## Ideas, not planned

- **Lock the iPhone after a crash** (R12's gap, owner 2026-12-13: later): the installed copy's tunnel service
  outlives the window and could press Lock when the window's pipe drops, if the window asked for it. The service
  would then talk to the phone itself (RSD + IndigoHID over the tunnel), not only start its two fixed helpers: a
  security review first (it runs as LocalSystem). A zip copy has no service.
- **From the UX review (2026-12-12), set aside by the owner**: code signing [R1] ("not needed currently"; SignPath
  Foundation is free for open source, Azure Artifact Signing ~$10 a month) and a winget package with it [R3];
  resizing from the window and Ctrl +/- [R8] (owner: not keen; the grip and the keys were removed on 2026-12-01 /
  02; replaced on 2026-12-21 by 10h's "Auto" size, which snaps to sharp sizes); the iPhone passcode stored under Windows Hello [R13, second level] (turned down: the phone's master key on
  the PC); more than one iPhone per PC (no need seen yet). Protected video (Apple's mirroring plays it since macOS
  27): tried 2026-12-12, see "Protected video shows black" in v0.6.

- **Dim the phone's screen while connected** (dropped from v0.4 on 2026-12-11). The plan was: one shortcut the owner makes once ("PhonyScreen
  Brightness", or imported from an iCloud link in setup) run with `payloadURL` =
  `shortcuts://run-shortcut?name=...&input=text&text=<level>`: dim on connect, restore the saved level on close
  (or at the next start after a crash), the level read back through the diagnostics relay. Tested 2026-12-10:
  the URL reaches Shortcuts with nothing touched on the phone. To check: a locked phone, Auto-Brightness, getting
  back to the app that was open. Setting, off by default.
  - **Asked for by a user** (r/windowsapps, 2026-12-23): the screen off while mirroring, to save battery. Still dropped
    and unplanned; docs/USING.md's known limitations say what helps today.
  - **A dark screen instead of a dimmed one, measured:**
    - 23 November: asleep, with its always-on screen, the iPhone 17 still sends about one picture a second, but only of
      its lock screen.
    - 12 December: the picture keeps the iPhone awake (3 minutes without a touch, never dimmed); paused, it dimmed by
      itself.
    - 22 December (10i): `getmediasupportinfo` lists a "virtual external video output stream", but `startvideooutput`
      answered "not implemented".
    - 23 December, from the owner's log: a sleeping iPhone's screen came on by itself within about two seconds of
      connecting, 10 of 10 times.
  - **The only route not tried, a guess:** the virtual display instead of the iPhone's own screen. It may only show a
    copy of it, and apps stop once the iPhone locks. It is part of the same undocumented Apple service.
  - **Before any phone test:** find out from pymobiledevice3's code and our findings how such a display is asked for.
    So far neither shows it: pymobiledevice3 only asks for a display by its number (`DisplayByID`). If it means guessing
    request names or values, the test doesn't happen.
  - Looked at after 0.9.0 at the earliest, and only with the owner's OK.

- **Linux** (owner 2026-12-14: an idea, after friends testing it asked about other platforms). The iPhone side is
  cross-platform (pymobiledevice3 with Linux's open-source usbmuxd, PyAV, pygame, numpy; the in-process tunnel
  needs no root), so the picture, touch, keys and sound would likely run. But 34 of 67 modules (~17,000 of ~28,000
  lines) call Windows directly: the window's shape, shadow and animations (DirectComposition), tray and global
  hotkey, notifications and calls (WinRT Bluetooth; BlueZ there), Windows Hello, clipboard, raw touchpad, drag out,
  session lock, installer / updater / tunnel service / start at login. On top: X11 vs Wayland (shaped windows,
  always on top and global hotkeys are limited on Wayland; trays differ by desktop), packaging (Flatpak's sandbox vs
  USB and the tunnel) and no Linux PC to test on. Nothing mirrors an iPhone on Linux today (no Phone Link there).
  A cheap first step if ever: the Windows-free core from source as an unsupported preview, to see how far it gets.
- **macOS in the EU** (same day): Apple doesn't offer iPhone Mirroring in the EU, so EU Mac users have nothing.
  The same Windows-only parts would need Mac versions (AppKit / Core Animation, notifications, Touch ID), and a Mac
  build needs signing and notarization to open without warnings. Homebrew (a friend's suggestion) would fit there.

## Change log

- 2026-12-01: roadmap written; milestone 1 marked done (PR #3).
- 2026-12-01: owner picked the v0.1.0 designs; screenshot, recording and battery moved from v0.2
  to v0.1.0; dark theme only.
- 2026-12-01: after trying it, the owner replaced the side rail with the pill bar above the phone
  (no battery on the bar; screenshot, record, rotate in "⋯"). No v0.1.0 tag yet: the owner tests
  step by step first.
- 2026-12-02: DPI awareness (PR #20) and in-app updates (PR #21) merged; added the items left
  before the v0.1.0 tag: a real two-monitor move and a first real update from GitHub.
- 2026-12-02: the owner confirmed the two-monitor move; added a real call test before the tag;
  theme stays dark only for v0.1.0.
- 2026-12-02: theme for v0.1.0 decided: dark only; a light theme / following Windows' mode is a
  later item (v0.2).
- 2026-12-07: a new release signing key (PR #27); the owner confirmed stability and v0.1.0 was
  tagged and released (the real call test is still open).
- 2026-12-08: the owner confirmed a real call works. Two fixes for v0.1.1: text that comes only as
  TEXTINPUT (Unicode input: automation tools, likely the emoji panel, touch keyboard, IMEs and voice
  typing) now reaches the phone, and the backend keeps reconnecting after a CancelledError from
  closing the in-process tunnel (seen on a Wi-Fi connection loss; the window stayed open but dead).
- 2026-12-09: agent mode added as milestone 6, after everything else planned: supervised use with
  no guarantees, unlocked phone only, blocked apps by default, a text-only action log. The iOS
  companion app is now milestone 7.
- 2026-12-09: the froglead.com download page moved from v0.1.0 to milestone 7, just before the iOS
  companion app (now milestone 8). v0.1.0's last item is the first real update to v0.1.1.
- 2026-12-09: v0.1.1 released; the owner's real update from v0.1.0 through GitHub worked. v0.1.0
  is done; v0.2 is next.
- 2026-12-09: v0.1.2 released (the iPhone's own keyboard and camera work while connected). v0.2
  started: mini mode done and confirmed by the owner; updates moved into Settings > About.
- 2026-12-09: v0.2.0 released with every v0.2 item built: keys for the phone (PR #50), file drop (PR #51),
  light theme / following Windows (PR #52), after mini mode, the tray icon and start at login. Still for
  the owner to try on the installed app before v0.3 starts: real media keys, a drop from Explorer onto
  the admin window, the light theme on the desktop, start at login.
- 2026-12-10: v0.2.1 released: the theme choice is "Auto", shorter notes after a file drop, and an optional
  pause of the picture and sound while hidden in the tray (PRs #55, #56). The owner confirmed the themes
  and a drop from Explorer onto the admin window on v0.2.0.
- 2026-12-10: v0.2.2 released: the iPhone's camera ready in 1-2 s while connected (PR #62), phone sizes in one
  row (#58), minimize into the taskbar button with Scale or Genie (#59), the iPhone's own model name (#60), and
  clearer speed sliders with a Shortcuts page (#61).
- 2026-12-10: v0.2.3 released: Windows' own minimize animation and Scale / Genie into the tray icon (PR #65), the
  pill dark in both themes and shorter settings texts (#66), smooth size changes (#67), the Turkish "i" + "ş" typing
  fix (#68, #69), and the previous version deleted after an update (#70).
- 2026-12-10: v0.2.4 released: Settings › Shortcuts by action, with pictures and input filters (PR #75).
- 2026-12-10: v0.2 done (owner: "start v0.3"). Still for the owner to try when convenient: start at login on a
  real install, "Pause while hidden" with the phone, real media keys; the F8-F12 picks aren't confirmed yet.
  v0.3 started with photo browsing.
- 2026-12-10: v0.3.1 released: the Photos panel leaves out hidden and recently deleted photos (PR #88); an older copy is
  offered for removal only if it really is older, never the Program Files install (#84).
- 2026-12-10: v0.3.0 released: browse the iPhone's photos and drag them into Windows (PR #76), QR codes with Open link
  / Copy (#77), an older copy offered for removal (#78), search and open the iPhone's apps with Ctrl+Space (#79).
- 2026-12-10: the owner confirmed on v0.2.3: the previous version deleted after the update, smooth resizing,
  Windows' minimize animation, Scale and Genie into the tray icon. A polish pass added as milestone 6 (a more
  organic resize, nicer tray animations); agent mode is now milestone 7, the download page 8, the iOS
  companion app 9.
- 2026-12-11: v0.4.0 released: iPhone notifications and calls over Bluetooth (cards, Answer / Decline /
  Hang Up, a silent copy in Windows' list), the installer, and the installed window without admin rights (the
  PhonyScreen Tunnel service), phone-tested and installed by the owner. Dimming the phone's screen moved to
  the ideas. A crash fix went in just before the tag (PR #102: the PC's audio output was left unclosed when the
  iPhone refused its sound during a call; reproduced and fixed).
- 2026-12-11: the owner's installed copy updated itself to 0.4.0 through the setup: one Windows prompt, the setup
  ran silently, reinstalled the service and started 0.4.0. But 0.4.0 started elevated: the setup's "original
  user" was the elevated PhonyScreen that started it. The silent launch now goes through Explorer (next release).
- 2026-12-11: splitting `viewer.py` into smaller modules added as agent mode's first step (owner), after a
  review of the repo's tidiness.
- 2026-12-11: polish pass done and released as v0.5.0 (the first release with x64 and Arm64 builds, signed in the
  separate `release` job after the owner's approval). Before the tag the Arm64 build ran on the owner's PC with the
  phone (a quarter less CPU while scrolling) and found the zip-copy bug fixed in #128. Installed 0.4.0 copies
  update to the x64 build; the owner will install the Arm64 setup by hand after trying the update.
- 2026-12-11: the polish pass's last two items ticked (owner): Optimizations (the start-up move goes with
  agent mode's split of `viewer.py`) and Smaller download (a slim FFmpeg build left for later).
- 2026-12-12: after the owner's UX review against Apple's iPhone Mirroring, two milestones added before agent mode:
  v0.6 (friction: shortcut keys remapped to Ctrl + numbers, right-click as a long press, actions on the failure
  screen, tray state, locking the iPhone when the session ends, card position, setup wording) and v0.7 (window and
  privacy: the pill that fades, a shadow, Settings regrouped with a Privacy page, Windows Hello to show the phone,
  pause when idle). Splitting `viewer.py` became its own milestone 8 between them; agent mode is now 10,
  accessibility and languages 11, the download page 12, the iOS companion app 13. Signing, resizing from the window
  and a stored passcode went to the ideas.
- 2026-12-12: the owner approved the Ctrl + numbers shortcut map. Phone test of the review's open question: the video
  stream keeps the iPhone awake (Auto-Lock only works while the stream is paused), noted at R12 and R14; a still
  screen restarting the stream every 15-45 s added to v0.6 as a check. The protected-video test (Netflix) is still to
  do.
- 2026-12-12: protected-video phone test (Netflix): the picture is black, the sound plays on the PC. A note for
  that case added to v0.6.
- 2026-12-13: the iPhone's mirroring icon: not seen in a phone test without sound; the test with sound playing added as
  the last v0.6 item (owner).
- 2026-12-13: v0.6 done: the last item (the mirroring icon with sound playing) showed no icon, so it was dropped.
  Next: the `viewer.py` split, then v0.7, after the owner's OK.
- 2026-12-13: `viewer.py` split done in four moves (placement, overlays, inputs, mirror; 5,359 -> 2,627 lines), each
  checked for frame rate on the phone. Next: v0.7, after the owner's OK.
- 2026-12-14: v0.7 done (0.7.0-0.7.2). After the owner's second UX review, three milestones before agent mode:
  v0.7.3 (the review's polish items plus animated gesture tiles, the owner's addition), the public page, and
  accessibility and languages moved up from after agent mode. Agent mode is now 13, the download page 14, the iOS
  companion app 15. A first-run test with outsiders runs alongside.
- 2026-12-14: v0.7.3's items done (PRs #196-#214): the version bump waits for the owner's hand pass on the installed
  build, then the tag. The public page (milestone 11) is next.
- 2026-12-18: the owner added 10b, a controls polish round (animated switches, choices, hover and press, theme
  cross-fade, Photos fades, the Developer fold) with an Apple HIG check, before the public page (11).
- 2026-12-18: the owner added 10c, the same HIG check and polish for the notification and call cards, the window's
  cards and toasts and the setup window's buttons, to start once 10b is released.
- 2026-12-18: versions planned (owner): 0.8.0 = 10b; 0.8.1 = 10d (lost frames, watch items, flaky tests, the
  earbuds); 0.9.0 = 10c with 11 and 14 alongside; 0.10.0 = 12; 13 waits for a decision after 0.10.
- 2026-12-19: 10b done (#254-#270; the first click on a fading pill, #270, added on the way); 0.8.0's version bump.
- 2026-12-19: the owner added 10e, a volume button on the bar (0.9.0: a feature with a pop-out, not a follow-up).
- 2026-12-19: the owner added to 10d (0.8.1) a clear message when PhonyScreen's own files are damaged.
- 2026-12-19: 0.8.0 released (tag on 66984ae), with two setup fixes from its hand pass (#273, #275). 10d (0.8.1) is next.
- 2026-12-20: 10d done for 0.8.1 (#279, #280, #283, #284; keeping Wi-Fi awake tested and dropped, #281); 0.8.1's version
  bump. The owner moved the earbuds, the flaky tests, the lost CI machines and the watch items to a new 10f (0.8.2).
- 2026-12-20: 0.8.1 released (tag on 45ab4b7; the owner's hand pass passed). The owner added 10g, the bar redesigned
  (0.9.0). 10f (0.8.2) is next, the lost CI machines first.
- 2026-12-21: from a friend's feedback (owner), docs only, nothing built before 0.8.2 ships: 10g gains Rotate and
  volume on the bar (maybe mini mode); a new 10h (0.9.0) = sizes "Auto" and "Actual" (replacing the "resizing set
  aside" note), the frame sharp at every scale, files both ways by drag and drop (findings first); 16, a final
  optimization pass later (a friend's stutter report).
- 2026-12-21: 0.8.2 = 10f as merged (owner); a new 10i (0.8.3): more than 60 fps (investigation), the earbuds, the
  Wi-Fi reconnect after the tray, the watch items; big files' option 2 to 10h (0.9.0).
- 2026-12-22: 10i: what "Sound on this PC" really does corrected, and an item of its own for the switch (0.8.3, after
  the earbuds retest); picture sizes to try beside the frame rate (owner). Decided for the switch: off means a silent
  recording (today's is a privacy bug), Pause when not used and the protected-video note accepted as they are.
- 2026-12-22: 0.8.3 released (tag on ac3139c; the owner's hand pass and their update from 0.8.2 passed), #315, #318 and
  #322 closed. The setup PR is next, then 10g.
- 2026-12-22: 0.9.0 split in two (owner). 0.9.0, 10 January: the bar with its volume button, the new cards, "Couldn't
  reconnect", the QR card, the Wi-Fi mirroring switch. 0.9.1, 24 January: copying from a card, Windows' notifications,
  the other cards, sizes, the frame, big files, files both ways. 0.10.0 moves to 14 February. New in 10h: the setup's
  quiet tries after "Try again" (0.9.0).
- 2026-12-22: 0.8.3 = 10i as merged (#326, #327, #328; owner). Left open there: Pillow, #306, the watch items and a new
  one, recording a still screen (measured first in 0.9.0). The menu's remembered layout goes with 10g's menu.
- 2026-12-22: 10i's home session: no more than 60 fps and no other picture size can be asked for (closed), the earbuds not
  reproduced (watch item), a watch item for iPhone clipboards that can't be read. 0.8.3 is built in this order: the call
  buttons (#322), "Sound on this PC" (#315), the sideways "⋯" menu (#318) (owner).
- 2026-12-22: 10g's design settled (owner): "A", one capsule no wider than the phone, the model as its title, a dot when
  faded, mini mode only in "⋯" and on F10; the tilted Rotate icon, the build after 0.8.3. Found on the way and
  added to 10i (0.8.3): the "⋯" menu is cut off on a sideways phone.
- 2026-12-22: 10c's cards settled (owner): they look like 10g's bar, a ringing call folds instead of being closed; two new
  items, copying from a card (login codes, private) and Windows' own notifications as a choice for messages. Found on the
  way and added to 10i (0.8.3): two ways a click on the cards can answer or decline a call by accident. Approved the same
  day with Win + Shift + K for the keyboard and an improved rule for finding codes. Round 2 (toasts, QR card, passcode
  card, tips, "Couldn't reconnect", setup's buttons) settled the same day too; "Couldn't reconnect" and the QR card
  come first.
- 2026-12-23: the bar's phone check (10g) and the recordings of a still screen (10i): no packets lost, no restarts; five
  recordings, five videos, none of them started in a silent spell.
- 2026-12-23: the owner tried the bar: good, but not the dot the faded bar left, turned down and taken out. The recording
  still starts with the picture on screen (its own small PR, next), so a silent spell can't cost a recording.
- 2026-12-23: the recording fix merged (#335, tried by the owner). 10e's slider picked: "1", under the button, with five
  changes. New pictures for the guide and the README come once, right before 0.9.0's version bump (owner).
- 2026-12-23: 10e, the Volume button, merged (#336, tried by the owner). Next: the notification and call cards (10c, item 1),
  as two PRs, the look with the calls first.
- 2026-12-23: the owner found Windows Hello's yes sometimes not counting while trying the cards (known issue posted). Two
  small PRs go between the cards' look and their keyboard: switching windows, and Windows Hello asking again by itself.
- 2026-12-23: the owner tried the cards: good, but Do Not Disturb never held them back (#344). Its fix is a small PR of its
  own, before the two others.
- 2026-12-23: first public feedback: a user asked for the iPhone's screen off while mirroring, to save battery. Not planned;
  the idea now has what was measured and the one untried route, and the guide says what saves battery today. Tests refuse
  to start beside a running PhonyScreen, however it was started (owner).
- 2026-12-23: the Do Not Disturb fix (#345) tried by the owner: works. Switching windows no longer counts as input to the
  iPhone (known issue #343), its own small PR.
- 2026-12-23: Windows Hello asks once more by itself (known issue #341) written, its PR after #347.
- 2026-12-23: #347 tried by the owner: no restarts. Found on the way, older than it: the same text copied again after a
  picture isn't sent, so the picture is pasted. Its fix is one more small PR, after Windows Hello's.
- 2026-12-23: the shared clipboard's one note (known issue #349) written, its PR after Windows Hello's (#348).
- 2026-12-23: new dates (owner): 0.9.0 on 29 December, 0.9.1 on 12 January, 0.10.0 on 2 February. The other cards of 10c
  move into 0.9.0, before the Wi-Fi switch.
- 2026-12-24: 0.9.0's version bump. The frame, the scaling and Windows' notifications made it in; app icons dragged on the Home
  Screen land where they're dropped (#371, found and tried by the owner the same day). The owner moved the release forward: it
  follows the hand pass on the installed build.
- 2026-12-25: 0.9.0 released. A small 0.9.1 with setup's errors alone, everything else planned for it is 0.9.2 (owner): 10j.
- 2026-12-25: 0.9.1's version bump. Setup's errors are in, tried by the owner before two corrections from their review.
- 2026-12-28: 0.9.1 released.
- 2027-01-02: 0.9.2's list made shorter to keep 12 January; files, sizes, corners and apps that notify twice move to a new 0.9.3,
  "Files" (owner). Calls as Windows' notifications tried by the owner with real calls.
