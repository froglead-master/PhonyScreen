# PhonyScreen

**Mirror and control your iPhone from a Windows PC: no app on the phone, over USB or Wi-Fi.**

PhonyScreen shows your iPhone's screen in a window on Windows and lets you use it with your mouse, keyboard or touchscreen. Nothing is installed on the iPhone. It uses the screen-streaming service built into iOS 27 (the one Xcode's device mirroring uses), via [pymobiledevice3](https://github.com/doronz88/pymobiledevice3).

> **Status: early preview (v0.2).** Tested on one Windows-on-Arm laptop (Snapdragon) with an iPhone 17 on iOS 27.2, over USB and home Wi-Fi. Expect rough edges.
>
> PhonyScreen is not affiliated with or endorsed by Apple. iPhone and iOS are trademarks of Apple Inc.

<p align="center"><img src="docs/img/window.png" width="300" alt="The PhonyScreen window: the bar with Home, App Switcher, settings, more, minimize and close above an iPhone showing Settings, General"></p>

## What works

- Live screen at up to 60 fps, decoded in software (about 12–18 ms added on the Windows side in testing)
- Tap, swipe and type from Windows; Home, App Switcher and Lock buttons
- USB or Wi-Fi (Wi-Fi finds the phone on your network by itself)
- Phone sound plays on the PC's speakers. While it plays, PhonyScreen mutes the iPhone's own speaker; a few seconds after the sound stops (and when you close PhonyScreen) the iPhone gets its speaker back. Phone calls aren't part of the mirrored sound, so you hear callers on the iPhone itself
- Shared clipboard: copy text or a picture on the phone, paste it in Windows, and the other way round
- Screenshots at the phone's full resolution (saved and copied) and screen recordings with sound (MP4)
- The window takes your iPhone's real shape: its screen's proportions and corner radius
- Locked phone: wake it and enter your passcode from the laptop with the built-in keypad (iOS hides its own number pad from screen capture)
- Drop a file on the window to send it to the iPhone (a PDF, a picture, any document)
- Browse the iPhone's photos and videos and drag them into any folder or app on Windows (HEIC photos arrive as JPG)
- QR codes on the iPhone's screen: open their link on the PC or copy them
- Search the iPhone's apps from your keyboard (**Ctrl+Space**) and open one
- Mini mode: a small phone that stays on top of your other windows, in a corner of the screen
- A tray icon, **Win + Shift + I** to show or hide PhonyScreen from anywhere, and an option to start with Windows
- Keys for Spotlight, Siri, the iPhone's volume and screenshot; your keyboard's media keys control what plays on the iPhone
- Light and dark theme (follows Windows)
- The iPhone's own keyboard and camera keep working while it's connected (the mirror pauses while the camera is on)
- Updates from inside the app, signed and checked before anything is installed
- Video restarts on its own if the stream stops

## Requirements

- Windows 10/11 (x64, or Windows on Arm via built-in emulation)
- iPhone on **iOS 27 or later**
- [Apple Devices](https://apps.microsoft.com/) from the Microsoft Store (provides the iPhone USB driver)
- Administrator rights once, to install (the iOS tunnel creates a virtual network adapter: the setup adds a small service, PhonyScreen Tunnel, that makes it, and a Windows Firewall rule so the phone's video stream can reach PhonyScreen; PhonyScreen itself then runs without them. A zip copy asks for them at each start instead)

## Quick start (.exe)

1. Download **`PhonyScreen-Setup.exe`** from [Releases](../../releases) and run it. It installs PhonyScreen into `C:\Program Files` (only administrators can change files there, so no other program can swap it), adds it to the Start menu, and to Settings › Apps with an uninstaller.
   > Windows SmartScreen may say "Windows protected your PC" because PhonyScreen isn't code-signed. Click **More info → Run anyway**. The source code is all here if you'd rather build it yourself.

   **Just trying it?** Download `PhonyScreen-windows.zip` instead, unzip it anywhere and start `PhonyScreen.exe`. It works the same and asks once whether to install itself (or later: Settings › About › Install PhonyScreen); installing removes the zip folder. **Start when you log in** needs the installed copy.
2. **First time only:** plug the iPhone in by USB and start `PhonyScreen.exe`. A setup checklist opens and ticks each step off as soon as it's done: administrator rights (a zip copy asks Windows for them; the installed one has its service), Apple Devices, trusting the PC, **Developer Mode** (Settings → Privacy & Security, needs a phone restart; you can turn it off again later), the developer disk image, Wi-Fi access and Windows Firewall. A zip copy also adds itself to the Start menu and desktop. (`PhonyScreen.exe setup` opens the checklist again. If a step doesn't tick off, the [setup guide](docs/SETUP.md) explains each one.)

   <img src="docs/img/setup-all-set.png" width="560" alt="The setup checklist with every step ticked off and All set">
3. **After that:** start PhonyScreen. (Unzipped a newer download somewhere else? It points the shortcuts at itself and offers to remove the older copy.) It uses USB if the phone is plugged in; otherwise it finds the phone on your Wi-Fi by itself (no IP address needed).

Controls:
- **click / drag / hold** = tap / finger drag / long press: let go while moving and the content coasts, stop before letting go and it stays put, like a finger. Drags that start at the screen edge, or on the dark frame around it, work like iPhone edge gestures (a click on the frame without dragging does nothing): swipe up from the frame below the screen for Home, or swipe up and hold a moment before letting go for the App Switcher (these two are pure system gestures: the app underneath doesn't scroll; PhonyScreen presses Home for you, since iOS doesn't act on the injected swipe), down from the top right for Control Center, in from the left for Back.
- **touchpad**: with the pointer over the phone, two fingers move it like one finger on its screen, at the speed your fingers move: flick and it coasts, flick sideways for the next page, stop and it stops. A two-finger swipe up with the pointer at the bottom of the phone (the frame below the screen or the bottom strip of the screen) goes Home; rest your fingers a moment before lifting for the App Switcher. **Pinch** to zoom
- **mouse wheel**: each notch scrolls smoothly by a fixed step (**Shift** + wheel scrolls sideways; **Ctrl** + wheel zooms)
- **touchscreen laptops**: use your fingers directly, including two-finger pinch
- **the bar above the phone**: Home, App Switcher, photos, settings, **⋯** (screenshot, record, rotate, mini mode, open an app), minimize and close. The passcode keypad button appears while the phone is locked. Drag an empty part of the bar to move the window.
- **size**: Settings › General: Small, Medium, Large and Actual size (as big as the real phone). Small, Medium and Large use an exact fraction of the iPhone's pixels (½, ⅓, ¼) when one is close, so text stays crisp. Resizing never interrupts the picture.
- **minimize**: Windows' own animation into PhonyScreen's taskbar button.
- **mini mode** (**⋯ → Mini mode** or **F7**): a small phone with a slim bar (Home, back to full size, close) that stays on top of other windows and is fully usable. It sits in a corner of the screen: drop it anywhere and it moves to the nearest one (Settings › Window › Snap to a corner). Its size is in Settings › Window.
- **tray icon**: the close button hides PhonyScreen next to the clock, where it stays connected; click the icon or press **Win + Shift + I** anywhere to show or hide it. Quit from the tray icon's menu or with **Alt+F4**. **Animation into the tray** (Settings › Window, off by default): Scale or Genie, flying into the tray icon and back out of it. To make the close button quit, turn off Settings › Window › Close button hides it in the tray. With **Pause while hidden in the tray** on (Settings › Window; off by default), the iPhone sends no picture or sound while PhonyScreen is hidden, so its camera and speaker work as usual; the connection stays, and the picture comes back when you show it.
- **start with Windows** (off by default): Settings › Window › Start when you log in. PhonyScreen then starts when you log in, without the administrator prompt. It needs the installed copy (in `C:\Program Files`).
- **settings** (gear button): opens beside the phone, which stays usable. Phone size, shared clipboard, scroll and zoom speed, the lists of gestures and keys (Shortcuts), sound on this PC, mute iPhone speaker, theme, minimize animation, keep PhonyScreen on top, mini mode, tray and startup, the connection's status, and updates (with Show stats under Developer). Changes are remembered.
- **the iPhone's camera**: while the Camera (or another app using the camera) is open on the iPhone, PhonyScreen pauses and shows "iPhone camera is on", because iOS gives the camera a black picture while the screen is streamed. It comes back by itself when the camera closes.
- **screenshot** (**⋯ → Screenshot** or **F5**): saved in Pictures\PhonyScreen and copied to the clipboard. **Record** (**⋯ → Record screen** or **F6**): the screen at the phone's full resolution and a steady 30 frames a second, with the phone's sound, saved in Videos\PhonyScreen when you stop.
- **locked phone**: PhonyScreen shows a blurred background with a lock; click to wake it. PhonyScreen swipes past Face ID to the passcode screen, so you can type the code on the keypad or the keyboard (**Show passcode screen** brings it back if iOS timed out)
- type normally, in any language: letters like ç, ş, ğ, ı, ü, ö and AltGr symbols like @ # { } work too (PhonyScreen pastes those through the phone's clipboard and puts its previous text back right after). Other **Ctrl** shortcuts go to the phone as **Cmd** shortcuts: Ctrl+C / Ctrl+V / Ctrl+A / Ctrl+Z work in phone text fields
- **F1** or right-click = Home · **F2** = Lock/wake · **F3** = stats · **F4** = App Switcher · **F5** = screenshot · **F6** = record · **F7** = mini mode · **Ctrl+Space** = open an app · **Esc** = closes an open menu, the settings or the keypad, else goes to the iPhone (it never quits)
- **the iPhone's photos** (photo button on the bar): the camera roll opens beside the phone, newest first, by month, with All / Videos / Screenshots. Click to select (**Ctrl** or **Shift** for more, **Ctrl+A** for all), then drag them into any folder or app: Windows copies them straight from the iPhone with its own progress. **Save to Pictures** copies them to Pictures\iPhone. HEIC photos arrive as JPG so everything opens them; Settings › General › Copy photos as can keep the originals. Live Photos copy as the picture; photos kept only in iCloud aren't on the iPhone, so they don't show.
- **QR codes**: when one is on the iPhone's screen, a small bar under it offers **Open link** (web links only, in your browser) and **Copy**. Settings › General › QR codes turns it off.
- **open an app** (**Ctrl+Space** or **⋯ → Open an app**): type a few letters of an app's name, then **Enter** (or click it) and it opens on the iPhone. **F8** still opens the iPhone's own search.
- **drop a file on the window** and it goes on the iPhone's clipboard as what it is: a PDF or other document (up to 100 MB) is pasted in the iPhone's **Files** app (open a folder, **Ctrl+V**) and shared from there, a picture pastes into any app, a small .txt arrives as text. A file type the iPhone doesn't know arrives as "content": rename it there with its ending. The iPhone names a pasted document after its type ("PDF document"): the file's name can't be sent along
- **light or dark**: PhonyScreen follows Windows' light / dark app mode; pick one yourself in Settings > Window > Theme
- keys for the iPhone itself: **F8** = Spotlight search · **F9** = Siri · **F10** = the iPhone's own screenshot (into its Photos) · **F11** / **F12** = iPhone volume down / up (not while its sound plays on the PC: its speaker is muted then) · the keyboard's **media keys** (play/pause, next, previous) control what plays on the iPhone while PhonyScreen's window is active

<p align="center"><img src="docs/img/window-menu.png" width="250" alt="The more menu open: Screenshot F5, Record screen F6, Rotate to landscape"> <img src="docs/img/window-settings.png" width="609" alt="The settings panel beside the phone: General with phone size, sharp sizes, share clipboard and the screenshots folder"></p>

PhonyScreen opens its own window and shows connection progress there; no console window stays open. If the connection drops (a busy phone can briefly drop off USB or Wi-Fi), PhonyScreen shows "Reconnecting to your iPhone" over a blurred picture and connects again by itself. Starting PhonyScreen while it's already running closes the earlier window first.

**Updates**: PhonyScreen checks for a new version about once a day (Settings › About; you can turn it off). When there is one, the settings button gets a blue dot, and Settings › About shows what's new and an Install button. Nothing installs without your click. Every release is signed, and PhonyScreen refuses a download that doesn't verify. The installed copy updates through the signed setup: Windows asks once for administrator rights (the files are in Program Files). A zip copy replaces its folder, and if the new version doesn't start, it goes back to the previous one by itself. Details: [docs/RELEASING.md](docs/RELEASING.md).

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
- While the iPhone's camera is on, the mirror is paused (see above): you can't see or control the Camera app from the PC.
- The shared clipboard handles text and pictures. Files go one way, PC to iPhone, by dropping them on the window, and arrive without their name.
- Built on an undocumented Apple service. An iOS update could change or break it at any time.

## How it works

See [docs/FINDINGS.md](docs/FINDINGS.md) for what was tested and why the viewer is built the way it is. In short: pymobiledevice3 opens an iOS 17+ tunnel (USB or Wi-Fi) and starts the phone's HEVC screen stream. PhonyScreen decodes it with FFmpeg (PyAV) in software, scales it inside the decoder, and draws only the newest frame. Touch and keys go back through the phone's HID services.

## License

GPL-3.0-or-later (see [LICENSE](LICENSE)), as required by pymobiledevice3. Contributions welcome.
