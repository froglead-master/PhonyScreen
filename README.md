# PhonyScreen

[![Latest release](https://img.shields.io/github/v/release/froglead-master/PhonyScreen?label=release)](https://github.com/froglead-master/PhonyScreen/releases/latest)
[![Build](https://github.com/froglead-master/PhonyScreen/actions/workflows/build.yml/badge.svg?branch=main)](https://github.com/froglead-master/PhonyScreen/actions/workflows/build.yml)
[![License: GPL-3.0](https://img.shields.io/github/license/froglead-master/PhonyScreen)](LICENSE)

<p align="center"><img src="docs/img/demo.webp" width="300" alt="A short clip of the PhonyScreen window: working out 12 × 12 in the iPhone's Calculator, then turning PhonyScreen's volume down and up with the slider on the bar"></p>

**Your iPhone in a window on your Windows PC: see it, tap it, type on it.**<br>
No app on the iPhone, over USB or Wi-Fi; its notifications and calls come too, over Bluetooth. Free and open source.

> **Status: early preview (v0.9).** Tested on one Windows-on-Arm laptop with an iPhone 17 on iOS 27.3. Expect rough edges. What changed: [CHANGELOG.md](CHANGELOG.md).
>
> PhonyScreen is not affiliated with or endorsed by Apple. iPhone and iOS are trademarks of Apple Inc.

## Install

You need Windows 10 or 11, an iPhone on **iOS 27 or later**, a USB cable for the first time, and about five minutes.

1. Download **[PhonyScreen-Setup.exe](https://github.com/froglead-master/PhonyScreen/releases/latest/download/PhonyScreen-Setup.exe)** and run it (on a Windows on Arm PC: [PhonyScreen-Setup-arm64.exe](https://github.com/froglead-master/PhonyScreen/releases/latest/download/PhonyScreen-Setup-arm64.exe)).
   > If Windows says "Windows protected your PC", click **More info → Run anyway**. PhonyScreen isn't code-signed.
2. Plug the iPhone in by USB. PhonyScreen opens a setup checklist that ticks each step off by itself: the Apple Devices app, Trust this computer, and **Developer Mode** on the iPhone (it restarts once). If a step doesn't tick off: [setup guide](docs/SETUP.md).
3. From then on, just start PhonyScreen. It connects over USB, or finds the iPhone on your Wi-Fi by itself.

Just trying it? The zip on the [releases page](https://github.com/froglead-master/PhonyScreen/releases/latest) (`PhonyScreen-windows.zip`) runs from any folder without installing; it asks for administrator rights at each start.

## What it does

- **Mirror and control**: the live screen at up to 60 fps in a window shaped like your iPhone. Click, swipe and type, in any language; touchpad gestures, keyboard shortcuts, and a small always-on-top mini mode.
- **iMessage from a Windows PC**, no Mac needed: it's the iPhone's own Messages app, in the window.
- **Move things across**: a shared clipboard (text and pictures), files dropped on the window go to the iPhone, its photos drag out into any folder, screenshots and recordings with sound.
- **Notifications and calls**: as cards on the PC, also while PhonyScreen is hidden; answer and decline calls.
- **Privacy**: Windows Hello before the screen shows, and the iPhone locks when Windows locks or you step away.
- **Sound** plays on the PC; signed **updates** from inside the app.

| | PhonyScreen | Apple's iPhone Mirroring | Microsoft's Phone Link |
| --- | --- | --- | --- |
| Computer | Windows 10 / 11 | Mac only | Windows 10 / 11 |
| See and use the iPhone's screen | ✓ | ✓ | – |
| Notifications and calls | ✓ | ✓ | ✓ |
| Use the iPhone in your hand at the same time | ✓ | – | ✓ |
| In the EU | ✓ | – | ✓ |
| What the iPhone needs | iOS 27, Developer Mode | iOS 18 | Bluetooth pairing |

## Using it

<p align="center"><img src="docs/img/window.png" width="300" alt="The PhonyScreen window: the bar with the iPhone's model and Wi-Fi, Home, App Switcher, Rotate, volume, photos, settings, more, minimize and close above an iPhone showing Calculator with 12 × 12 = 144"></p>

Click and drag on the phone as on its own screen. Swipe up from the frame below the screen for Home. **Ctrl+1** Home · **Ctrl+2** App Switcher · **Ctrl+Space** open an app.

Every gesture, key and setting, and the known limitations: **[docs/USING.md](docs/USING.md)**. Something wrong? Check the [known issues](https://github.com/froglead-master/PhonyScreen/issues?q=is%3Aissue+is%3Aopen+label%3A%22known+issue%22), or Settings › Help › **Report an issue** saves a cleaned-up log and opens the [bug report form](https://github.com/froglead-master/PhonyScreen/issues/new?template=bug_report.yml).

## Running from source

```
python -m pip install -r requirements.txt
python phonyscreen.py           # the first run opens the setup checklist (phone on USB)
python phonyscreen.py setup     # the setup checklist again
python phonyscreen.py --wifi 192.168.1.23   # force Wi-Fi to a given IP
```

Use 64-bit (x64) Python 3.13, also on Windows on Arm. How it works: [docs/FINDINGS.md](docs/FINDINGS.md) (built on [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) and the screen-streaming service in iOS 27).

## Support

PhonyScreen is free and stays that way. If it saves you time, you can support it through [GitHub Sponsors](https://github.com/sponsors/froglead-master). Entirely optional; it unlocks nothing.

## License

GPL-3.0-or-later (see [LICENSE](LICENSE)), as required by pymobiledevice3. I'm not accepting pull requests right now, but bug reports and ideas are very welcome in Issues.
