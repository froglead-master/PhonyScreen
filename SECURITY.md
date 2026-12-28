# Security

## Reporting a problem

Please report security problems privately: on GitHub, open the repository's **Security** tab and choose
**Report a vulnerability**. Don't open a public issue for them. Say what you found, how to reproduce it and
which version you used (Settings › About).

Supported: the latest release. Fixes ship as a new release, which installed copies offer in Settings › About.

## What PhonyScreen can reach

**On the iPhone**, through the pairing ("Trust This Computer") and Developer Mode: the screen's picture and
sound, touches, keys and the phone's buttons, the clipboard (both ways), the camera roll (`/DCIM`, read only,
and the Photos library's list of hidden and deleted items), the list of apps (to open one), app icons,
battery and display state. Over Bluetooth: notifications and calls (Apple's notification service, ANCS).
It deletes nothing on the phone. What it changes, besides what you do on its screen: it mounts Apple's
developer disk image (needed for the picture), turns on Wi-Fi connections for paired computers, and
presses the phone's Mute while the phone's sound plays on the PC (and again after).

**On the PC**: its own settings, log and app-icon cache in `%APPDATA%\PhonyScreen`; screenshots and
recordings in Pictures and Videos; photos you save in Pictures\iPhone; the clipboard; a Windows Firewall
rule for its own program. The installed copy also adds the **PhonyScreen Tunnel** service (runs as
LocalSystem, started on demand): it only starts the two pymobiledevice3 tunnel helpers with fixed
arguments, for signed-in users of this PC, and stops 15 seconds after the last one.

**Report an issue** (Settings › Help) saves the end of the log to Downloads with the Windows user name (its short form in
paths too), the PC's name, the iPhone's name and ID, and IP / MAC addresses replaced, and sends nothing: you attach it to an
issue yourself. Since 0.9.1 it also takes out what older log lines can hold: the apps opened on the iPhone, folders you chose
and how many photos are hidden or deleted.

**Not logged**: what you type, clipboard contents, notification text, photos. Since 0.9.1 also not the iPhone's name, which app
was opened, the folders you chose or how many photos are hidden or deleted. The log holds sizes, kinds and timings.

**What a report can still hold**: when you used PhonyScreen, that calls were answered or declined and when, the kinds of
notifications ("social", "health"), never who or what; and a photo's file name (`IMG_0001.JPG`) when saving or showing it failed.

## How it protects you

- **Updates are signed** (Ed25519, minisign format). The app checks the signature against the public key
  built into it, the file, the version (never older) and the SHA-256 before installing anything; see
  [docs/RELEASING.md](docs/RELEASING.md), which also has the plan for a lost or leaked signing key.
- **Private clipboard copies** that a password manager marks as such are never put on the phone's
  clipboard; pasting one into the phone types it instead. Copies the phone marks private are marked the
  same way on Windows (no clipboard history, no cloud clipboard).
- **Least privilege**: the installed window runs as you; only the tunnel service has admin rights, and its
  pipe takes two fixed requests. Start at login only for a copy in Program Files.
- **A second start** asks the open PhonyScreen with one of three fixed numbers: its version and state, show the window (as a
  click on the tray icon does, Windows Hello included), or close. No text, path or command is taken. If PhonyScreen runs as
  administrator, this is the one message it lets through from programs without those rights; Windows itself also lets clicks on
  the tray icon through.
- **Releases are built on GitHub** from this repository, by its workflow only.

## Known flaws in the parts we use

GitHub checks every package PhonyScreen ships for known flaws: at each change to the code, and every Monday. Open now:

- **Pillow 13.0.0**, CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9): a crafted TIFF picture can crash Pillow's ImageMath.
  PhonyScreen never uses ImageMath. No fixed Pillow was out on 22 December 2026; PhonyScreen takes it when one is.

## What you should know

- **The pairing record** gives full access to the phone (as a Mac or PC that you trusted has). Apple's
  Apple Devices / iTunes service keeps it in `C:\ProgramData\Apple\Lockdown` and hands it to any program on
  this PC that asks; PhonyScreen can't change that. Only trust an iPhone on a PC whose programs you trust.
  To withdraw the trust of every computer: on the iPhone, Settings › General › Transfer or Reset iPhone ›
  Reset › Reset Location & Privacy.
- **Wi-Fi connections**: PhonyScreen turns on the phone's Wi-Fi connections for paired computers, so the
  pairing record works on your network too. Over Wi-Fi it checks the phone's certificate from the pairing,
  so another device on the network can't pose as your iPhone (since the release after 0.5.0).
- **While connected**, the tunnel to the phone is a network adapter on the PC: other programs on this PC can
  reach the phone's developer services through it, as with Apple's own tools. PhonyScreen itself opens no
  port on the PC for it (until 0.5.0 the USB tunnel ran pymobiledevice3's tunneld, a local web server that
  web pages could reach too).
- PhonyScreen **isn't code-signed** (Windows SmartScreen asks once); download it only from this repository's
  Releases page.
