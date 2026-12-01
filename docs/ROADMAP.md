# PhonyScreen roadmap

The owner's plan, agreed on 2026-12-01. Milestones are worked on **in order**. Keep this file
up to date: tick items as they land, note changes of plan with the date, and link the PR.

## How each milestone runs

1. Its own branch from `main` and its own pull request.
2. Tested on the owner's iPhone with **safe actions only** (no purchases, messages, deletions,
   settings changes or anything else that can't be undone on the phone).
3. CI green (the `windows` check; auto-merge waits for it).
4. The owner says OK before the next milestone starts.

Status: ✅ done · 🔨 in progress · ⏳ next · 💤 later

---

## 1. Gesture follow-up ✅

Done 2026-12-01 in [PR #3](https://github.com/froglead-master/PhonyScreen/pull/3), CI green on `main`.

- [x] Drags that start on the frame below the screen are pure system gestures: no touches reach
  the phone, quick = Home, hold = App Switcher (`SystemSwipe`, `tc.HomeSwipe`).
- [x] Two-finger touchpad swipe up in the Home zone (bottom frame + bottom 8 % of the screen) =
  Home; rest, then lift = App Switcher; a third finger cancels.
- [x] Measured on the phone (0 touch reports, no page motion for all six cases) and confirmed by
  the owner with their own touchpad and touchscreen.

## 2. v0.1.0: design pass and first release ⏳

- [ ] **Mockups first, the owner picks**: two or three directions each for
  - the pill bar (buttons, states, hover),
  - the settings panel,
  - a first-run setup wizard (Developer Mode, trust prompt, USB → Wi-Fi pairing, firewall),
  - window sizes and corner radii that match real iPhone models (screen size, aspect ratio,
    display corner radius; Dynamic Island area left to the picture).
- [ ] Build the chosen designs; phone-tested; screenshots in the PR.
- [ ] README refresh (screenshots, setup steps, SmartScreen "More info → Run anyway").
- [ ] Owner confirms stability → tag `v0.1.0` (CI publishes the release from the tag).
- [ ] Draft the froglead.com download page (repo `froglead-master/froglead-website`, Vercel):
  preview deployment only, **not live until the owner has reviewed it**.

## 3. v0.2: everyday tools 💤

- [ ] Screenshot (full-resolution decoded frame) saved to a folder, plus "copy screenshot to
  clipboard" (`winclip` already writes CF_DIB + PNG).
- [ ] Screen recording with sound: PyAV encodes the decoded frames and the phone audio
  (already decoded in `audio.py`) into an MP4.
- [ ] Mini mode: a small always-on-top window (builds on "Keep PhonyScreen on top").
- [ ] Tray icon (show/hide, quit), start with Windows, a global show/hide hotkey
  (`RegisterHotKey`). Note: the kernel tunnel needs admin, so "start with Windows" likely needs a
  scheduled task with highest privileges rather than a plain Startup shortcut.
- [ ] Battery level and charging state in the bar (lockdown battery domain or the diagnostics
  relay; poll slowly).
- [ ] Keyboard shortcuts: Spotlight (Cmd+Space), Siri, lock, volume up/down, phone screenshot,
  and the PC's media keys (play/pause, next, previous) forwarded to the phone (Consumer page
  buttons through the same path as Home and Mute).
- [ ] Drop a file on the window → its text or picture goes on the phone's clipboard.

## 4. v0.3: phone content on Windows 💤

- [ ] Browse the phone's photos and videos and drag them to Windows (AFC / DCIM; an OLE drag
  source on Windows).
- [ ] QR code detection in the picture, with "Open link" / "Copy".
- [ ] Search and launch phone apps from Windows (installed app list + icons, DVT launch).

## 5. v0.4: research first, build if feasible 💤

- [ ] **Notifications and calls via Bluetooth ANCS**: phone notifications as Windows
  notifications, Answer / Decline for calls. Research: WinRT GATT client access to ANCS, the
  pairing / bonding flow, and coexistence with Phone Link (which may already hold the
  connection). Write findings in `docs/FINDINGS.md`, then decide with the owner.
- [ ] **Dim the phone's screen**: test whether PhonyScreen can open a one-time iOS Shortcut that
  sets brightness to minimum. HID brightness keys don't work (see CLAUDE.md); the level can be
  read back through the diagnostics relay to check the result. Open question: how to trigger the
  Shortcut from the PC without touching the phone.

## 6. Later, separate project: iOS companion app 💤

A paid iOS app, **separate program, no GPL code inside it**, talking to PhonyScreen over a
simple documented protocol.

- [ ] Webcam + microphone for Windows.
- [ ] Lock Screen "Connected" Live Activity.
- [ ] Send to PC (share sheet).
- [ ] The protocol written up as its own document under a permissive licence, so the app can
  implement it without taking GPL code; PhonyScreen's side stays GPL.

---

## Change log

- 2026-12-01: roadmap written; milestone 1 marked done (PR #3).
