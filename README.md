# PhonyScreen

[![Latest release](https://img.shields.io/github/v/release/froglead-master/PhonyScreen?label=release)](https://github.com/froglead-master/PhonyScreen/releases/latest)
[![Build](https://github.com/froglead-master/PhonyScreen/actions/workflows/build.yml/badge.svg?branch=main)](https://github.com/froglead-master/PhonyScreen/actions/workflows/build.yml)
[![License: GPL-3.0](https://img.shields.io/github/license/froglead-master/PhonyScreen)](LICENSE)

<p align="center"><img src="docs/img/demo.webp" width="300" alt="A short clip of the PhonyScreen window: scrolling the iPhone's Settings, then opening Calculator from the keyboard with Ctrl+Space and working out 12 × 12"></p>

**Your iPhone in a window on your Windows PC: see it, tap it, type on it.**<br>
No app on the iPhone, over USB or Wi-Fi; its notifications and calls come too, over Bluetooth.<br>
Free and open source (GPL-3.0), built on the screen-streaming service in iOS 27, via [pymobiledevice3](https://github.com/doronz88/pymobiledevice3).

> **Status: early preview (v0.7).** What changed in each version: [CHANGELOG.md](CHANGELOG.md). Tested on one Windows-on-Arm laptop (Snapdragon) with an iPhone 17 on iOS 27.2, over USB and home Wi-Fi. Expect rough edges.
>
> PhonyScreen is not affiliated with or endorsed by Apple. iPhone and iOS are trademarks of Apple Inc.

| | PhonyScreen | Apple's iPhone Mirroring | Microsoft's Phone Link |
| --- | --- | --- | --- |
| Computer | Windows 10 / 11 | Mac only | Windows 10 / 11 |
| See and use the iPhone's screen | ✓ | ✓ | – |
| Notifications and calls | ✓ (over Bluetooth) | ✓ | ✓ |
| Use the iPhone in your hand at the same time | ✓ | – (it stays locked) | ✓ |
| In the EU | ✓ | – (not offered) | ✓ |
| What the iPhone needs | iOS 27, Developer Mode | iOS 18, same Apple Account | Bluetooth pairing |

## What works

- Live screen at up to 60 fps, decoded in software (about 12–18 ms added on the Windows side in testing)
- Tap, swipe and type from Windows; Home, App Switcher and Lock buttons
- USB or Wi-Fi (Wi-Fi finds the phone on your network by itself); the picture shows within a few seconds of starting it
- Phone sound plays on the PC's speakers. While it plays, PhonyScreen mutes the iPhone's own speaker; a few seconds after the sound stops (and when you close PhonyScreen) the iPhone gets its speaker back. Phone calls aren't part of the mirrored sound, so you hear callers on the iPhone itself
- Shared clipboard: copy text or a picture on the phone, paste it in Windows, and the other way round
- Screenshots at the phone's full resolution (saved and copied) and screen recordings with sound (MP4)
- The window takes your iPhone's real shape: its screen's proportions and corner radius
- Locked phone: wake it and type your passcode on the keyboard, or open the built-in number pad (iOS hides its own from screen capture)
- The iPhone's notifications and calls on the PC over Bluetooth, also while PhonyScreen is hidden: Answer, Decline and Hang Up from the PC (the call's sound stays on the iPhone)
- Drop a file on the window to send it to the iPhone (a PDF, a picture, any document)
- Browse the iPhone's photos and videos and drag them into any folder or app on Windows (HEIC photos arrive as JPG)
- QR codes on the iPhone's screen: open their link on the PC or copy them
- Search the iPhone's apps from your keyboard (**Ctrl+Space**) and open one
- Mini mode: a small phone that stays on top of your other windows, in a corner of the screen
- A tray icon, **Win + Shift + I** to show or hide PhonyScreen from anywhere, and an option to start with Windows
- Keys for Spotlight, Siri, the iPhone's volume and screenshot; your keyboard's media keys control what plays on the iPhone
- Light and dark theme (follows Windows)
- Privacy options: Windows Hello before the iPhone's screen shows, a pause when PhonyScreen isn't used for a while, and locking the iPhone when Windows locks or PhonyScreen quits
- The iPhone's own keyboard and camera keep working while it's connected (the mirror pauses while the camera is on)
- Updates from inside the app, signed and checked before anything is installed
- Video restarts on its own if the stream stops

## Requirements

- Windows 10/11, x64 or Arm64 (Windows on Arm PCs have their own native build)
- iPhone on **iOS 27 or later**
- [Apple Devices](https://apps.microsoft.com/) from the Microsoft Store (provides the iPhone USB driver)
- Administrator rights once, to install (the iOS tunnel creates a virtual network adapter: the setup adds a small service, PhonyScreen Tunnel, that makes it, and a Windows Firewall rule so the phone's video stream can reach PhonyScreen; PhonyScreen itself then runs without them. A zip copy asks for them at each start instead)

## Quick start (.exe)

1. Download **`PhonyScreen-Setup.exe`** from [Releases](../../releases) (on a Windows on Arm PC: **`PhonyScreen-Setup-arm64.exe`**) and run it. It installs PhonyScreen into `C:\Program Files` (only administrators can change files there, so no other program can swap it), adds it to the Start menu, and to Settings › Apps with an uninstaller.
   > Windows SmartScreen may say "Windows protected your PC" because PhonyScreen isn't code-signed. Click **More info → Run anyway**. The source code is all here if you'd rather build it yourself.

   **Just trying it?** Download `PhonyScreen-windows.zip` (Arm: `PhonyScreen-windows-arm64.zip`) instead, unzip it anywhere and start `PhonyScreen.exe`. It works the same and asks once whether to install itself (or later: Settings › About › Install PhonyScreen); installing removes the zip folder. **Start when you log in** needs the installed copy.
2. **First time only:** plug the iPhone in by USB and start `PhonyScreen.exe`. A **Before you start** page says what you need, then a setup checklist ticks each step off as soon as it's done: Apple Devices app, iPhone connected, Trust this computer, **Developer Mode** (Settings → Privacy & Security, needs a phone restart; it has to stay on: turned off, PhonyScreen stops working until it's on again), Developer disk image and Wi-Fi access. Two optional steps follow, each with a Skip button: Notifications and calls (over Bluetooth) and Windows Hello. Administrator rights and the Windows Firewall rule aren't steps: the setup takes care of them when it installs (a zip copy asks for administrator rights at each start). A zip copy also adds itself to the Start menu and desktop. (`PhonyScreen.exe setup` opens the checklist again. If a step doesn't tick off, the [setup guide](docs/SETUP.md) explains each one.)

   <img src="docs/img/setup-all-set.png" width="560" alt="The setup checklist with every step ticked off and All set">
3. **After that:** start PhonyScreen. (Unzipped a newer download somewhere else? It points the shortcuts at itself and offers to remove the older copy.) It uses USB if the phone is plugged in; otherwise it finds the phone on your Wi-Fi by itself (no IP address needed).

## Using it

<p align="center"><img src="docs/img/window.png" width="300" alt="The PhonyScreen window: the bar with Home, App Switcher, photos, settings, more, minimize and close above an iPhone showing Settings, General"></p>

Click, drag and type on the phone as on its own screen. Two fingers on the touchpad scroll like a finger, a swipe up from the frame below the screen goes Home (hold a moment before letting go for the App Switcher), and the bar above the phone has Home, App Switcher, photos, settings and **⋯** for the rest. **Ctrl+1** = Home · **Ctrl+2** = App Switcher · **Ctrl+3** = Spotlight · **Ctrl+4** = Control Center (as in Apple's iPhone Mirroring; F1 to F10 work too) · **Ctrl+Space** = open an app.

All the gestures, keys and settings: **[docs/USING.md](docs/USING.md)**.

PhonyScreen opens its own window and shows connection progress there; no console window stays open. If the connection drops (a busy phone can briefly drop off USB or Wi-Fi), PhonyScreen shows "Reconnecting to your iPhone" over a blurred picture and connects again by itself. Starting PhonyScreen while it's already running closes the earlier window first.

**Updates**: PhonyScreen checks for a new version about once a day (Settings › About; you can turn it off). When there is one, the settings button and the tray icon get a blue dot (the tray menu says Update available), and Settings › About shows what's new and an Install button. Nothing installs without your click. Every release is signed, and PhonyScreen refuses a download that doesn't verify. The installed copy updates through the signed setup: Windows asks once for administrator rights (the files are in Program Files). A zip copy replaces its folder, and if the new version doesn't start, it goes back to the previous one by itself. Details: [docs/RELEASING.md](docs/RELEASING.md).

If something misbehaves, the log is at `%APPDATA%\PhonyScreen\phonyscreen.log`. Each session starts with a `==== PhonyScreen` line.

## Running from source

```
python -m pip install -r requirements.txt
python phonyscreen.py           # the first run opens the setup checklist (phone on USB)
python phonyscreen.py setup     # the setup checklist again
python phonyscreen.py --wifi 192.168.1.23   # force Wi-Fi to a given IP
```

Use 64-bit (x64) Python 3.13. On Windows on Arm, some dependencies have no ARM64 builds yet; the x64 Python runs fine under emulation.

## Known limitations

- iOS 27+ only. On iOS 26 the phone accepts the stream request but never sends video.
- Wi-Fi: PhonyScreen finds the phone by scanning your local network for it (Bonjour discovery was unreliable), so the phone must be on the same network as the PC, and has to have been connected by USB once.
- The developer disk image must be re-mounted after every phone restart (PhonyScreen does this automatically).
- Landscape: PhonyScreen rotates when the phone reports a rotation; if it doesn't, **⋯ → Rotate to landscape** (it toggles between portrait and landscape and never turns the picture upside down).
- Recordings keep the phone upright (a sideways app is recorded sideways). Recording sound needs "Sound on this PC" on.
- To keep sound off the phone's speaker, PhonyScreen presses the phone's Mute key. If PhonyScreen is closed unexpectedly, or while it's reconnecting, the phone can stay muted; press a volume button on the phone to bring the sound back.
- A volume button pressed on the iPhone itself while its sound plays on the PC un-mutes the iPhone without PhonyScreen noticing, so its speaker can then play along with the PC.
- Protected videos (Netflix and other streaming apps) are black in the mirror: the iPhone blanks them itself. Their sound still plays.
- While the iPhone's camera is on, the mirror is paused (see above): you can't see or control the Camera app from the PC.
- The shared clipboard handles text and pictures. Files go one way, PC to iPhone, by dropping them on the window, and arrive without their name.
- Built on an undocumented Apple service. An iOS update could change or break it at any time.

## How it works

See [docs/FINDINGS.md](docs/FINDINGS.md) for what was tested and why the viewer is built the way it is. In short: pymobiledevice3 opens an iOS 17+ tunnel (USB or Wi-Fi) and starts the phone's HEVC screen stream. PhonyScreen decodes it with FFmpeg (PyAV) in software, scales it inside the decoder, and draws only the newest frame. Touch and keys go back through the phone's HID services.

## Support

PhonyScreen is free and open source, and stays that way. If it saves you time, you can support its development through [GitHub Sponsors](https://github.com/sponsors/froglead-master): once or monthly, any amount. It's entirely optional and unlocks nothing; the app works the same either way.

## License

GPL-3.0-or-later (see [LICENSE](LICENSE)), as required by pymobiledevice3. Contributions welcome.
