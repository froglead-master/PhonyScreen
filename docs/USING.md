# Using PhonyScreen

Everything you can do in the PhonyScreen window, by topic. The [README](../README.md) has the install steps; Settings › Shortcuts in the app shows the same gestures and keys with pictures.

## Touch and gestures

- **click / drag / hold** = tap / finger drag / long press; **right-click** = touch and hold where the pointer is (menus, Home Screen quick actions; keep it down and move to drag an icon). Settings › Shortcuts › Right-click = **Home** makes it press Home instead, and can turn on **middle-click** = Lock / wake: let go while moving and the content coasts, stop before letting go and it stays put, like a finger. Drags that start at the screen edge, or on the dark frame around it, work like iPhone edge gestures (a click on the frame without dragging does nothing): swipe up from the frame below the screen for Home, or swipe up and hold a moment before letting go for the App Switcher (these two are pure system gestures: the app underneath doesn't scroll; PhonyScreen presses Home for you, since iOS doesn't act on the injected swipe), down from the top right for Control Center, in from the left for Back.
- **touchpad**: with the pointer over the phone, two fingers move it like one finger on its screen, at the speed your fingers move: flick and it coasts, flick sideways for the next page, stop and it stops. A two-finger swipe up with the pointer at the bottom of the phone (the frame below the screen or the bottom strip of the screen) goes Home; rest your fingers a moment before lifting for the App Switcher. **Pinch** to zoom
- **mouse wheel**: each notch scrolls smoothly by a fixed step (**Shift** + wheel scrolls sideways; **Ctrl** + wheel zooms)
- **touchscreen laptops**: use your fingers directly, including two-finger pinch

## Typing and keys

- type normally, in any language: letters like ç, ş, ğ, ı, ü, ö and AltGr symbols like @ # { } work too (PhonyScreen pastes those through the phone's clipboard and puts its previous text back right after). Other **Ctrl** shortcuts go to the phone as **Cmd** shortcuts: Ctrl+C / Ctrl+V / Ctrl+A / Ctrl+Z work in phone text fields
- **shortcut keys**, the same with **Ctrl + number** or **F key**: **Ctrl+1** / **F1** = Home · **Ctrl+2** / **F2** = App Switcher · **Ctrl+3** / **F3** = Spotlight search · **Ctrl+4** / **F4** = Control Center · **Ctrl+5** / **F5** = Notification Center · **Ctrl+6** / **F6** = Siri · **Ctrl+7** / **F7** = Lock/wake · **Ctrl+8** / **F8** = screenshot · **Ctrl+9** / **F9** = record · **Ctrl+0** / **F10** = mini mode. 1 to 4 are the keys of Apple's iPhone Mirroring on a Mac. Settings › Shortcuts › Shortcut keys = **F keys only** sends Ctrl + numbers to the iPhone instead (Cmd + numbers). **Ctrl+Space** = open an app · **Esc** = closes an open menu, the settings or the keypad, else goes to the iPhone (it never quits)
- more keys for the iPhone: **Ctrl+Shift+3** = the iPhone's own screenshot (into its Photos) · **F11** / **F12** = iPhone volume down / up (not while its sound plays on the PC: its speaker is muted then) · the keyboard's **media keys** (play/pause, next, previous) control what plays on the iPhone while PhonyScreen's window is active. Control Center and Notification Center are a swipe down from the top edge, so in an app turned sideways they may not open

## The window

- **the bar above the phone**: Home, App Switcher, photos, settings, **⋯** (screenshot, record, rotate, mini mode, open an app), minimize and close. The passcode keypad button appears while the phone is locked. Drag an empty part of the bar to move the window.
- **size**: Settings › General: Small, Medium, Large and Actual size (as big as the real phone). Small, Medium and Large use an exact fraction of the iPhone's pixels (½, ⅓, ¼) when one is close, so text stays crisp. Resizing never interrupts the picture.
- **minimize**: Windows' own animation into PhonyScreen's taskbar button.
- **mini mode** (**⋯ → Mini mode** or **Ctrl+0**): a small phone with a slim bar (Home, back to full size, close) that stays on top of other windows and is fully usable. It sits in a corner of the screen: drop it anywhere and it moves to the nearest one (Settings › Window › Snap to a corner). Its size is in Settings › Window.
- **tray icon**: the close button hides PhonyScreen next to the clock, where it stays connected; click the icon or press **Win + Shift + I** anywhere to show or hide it. Quit from the tray icon's menu or with **Alt+F4**. **Animation into the tray** (Settings › Window, off by default): Scale or Genie, flying into the tray icon and back out of it. To make the close button quit, turn off Settings › Window › Close button hides it in the tray. With **Pause while hidden in the tray** on (Settings › Window; off by default), the iPhone sends no picture or sound while PhonyScreen is hidden, so its camera and speaker work as usual; the connection stays, and the picture comes back when you show it.
- **start with Windows** (off by default): Settings › Window › Start when you log in. PhonyScreen then starts when you log in, without the administrator prompt. It needs the installed copy (in `C:\Program Files`).
- **settings** (gear button): opens beside the phone, which stays usable. Phone size, shared clipboard, scroll and zoom speed, the lists of gestures and keys (Shortcuts), sound on this PC, mute iPhone speaker, theme, minimize animation, keep PhonyScreen on top, mini mode, tray and startup, the connection's status, and updates (with Show stats under Developer). Changes are remembered.
- **couldn't connect**: the window says why in a sentence and what to do (unlock the iPhone, join the same Wi-Fi, plug in the cable...), and counts down to the next try. **Try again** tries at once, **Open setup** opens the setup checklist (then connects), **Get help** opens the guide at that step.
- **light or dark**: PhonyScreen follows Windows' light / dark app mode; pick one yourself in Settings > Window > Theme

<p align="center"><img src="img/window-menu.png" width="250" alt="The more menu open: Screenshot F5, Record screen F6, Rotate to landscape"> <img src="img/window-settings.png" width="609" alt="The settings panel beside the phone: General with phone size, sharp sizes, share clipboard and the screenshots folder"></p>

## Phone content

- **screenshot** (**⋯ → Screenshot** or **Ctrl+8**): saved in Pictures\PhonyScreen and copied to the clipboard. **Record** (**⋯ → Record screen** or **Ctrl+9**): the screen at the phone's full resolution and a steady 30 frames a second, with the phone's sound, saved in Videos\PhonyScreen when you stop.
- **the iPhone's photos** (photo button on the bar): the camera roll opens beside the phone, newest first, by month, with All / Videos / Screenshots. Click to select (**Ctrl** or **Shift** for more, **Ctrl+A** for all), then drag them into any folder or app: Windows copies them straight from the iPhone with its own progress. **Save to Pictures** copies them to Pictures\iPhone. HEIC photos arrive as JPG so everything opens them; Settings › General › Copy photos as can keep the originals. Live Photos copy as the picture; photos kept only in iCloud aren't on the iPhone, so they don't show.
- **QR codes**: when one is on the iPhone's screen, a small bar under it offers **Open link** (web links only, in your browser) and **Copy**. Settings › General › QR codes turns it off.
- **open an app** (**Ctrl+Space** or **⋯ → Open an app**): type a few letters of an app's name, then **Enter** (or click it) and it opens on the iPhone. **Ctrl+3** (or **F3**) opens the iPhone's own search.
- **drop a file on the window** and it goes on the iPhone's clipboard as what it is: a PDF or other document (up to 100 MB) is pasted in the iPhone's **Files** app (open a folder, **Ctrl+V**) and shared from there, a picture pastes into any app, a small .txt arrives as text. A file type the iPhone doesn't know arrives as "content": rename it there with its ending. The iPhone names a pasted document after its type ("PDF document"): the file's name can't be sent along

## Notifications and calls

- **notifications**: the iPhone's notifications show as cards in the top-right corner of the screen, also while PhonyScreen is hidden in the tray, and each one also goes quietly into Windows' notification list. They come over Bluetooth, so the PC must be paired with the iPhone and **Share System Notifications** on (iPhone: Settings › Bluetooth › (i) next to the PC); the setup checklist's last step and the [setup guide](SETUP.md#notifications-and-calls) walk through it. Settings › Notifications turns single apps off
- **calls**: a ringing call shows the caller with **Answer** and **Decline**, then **Hang Up** while it lasts. The call's sound stays on the iPhone
- If Phone Link shows the iPhone's notifications too, each one shows twice: turn them off in one of the two

## Locked phone and camera

- **locking the iPhone**: while PhonyScreen shows the iPhone, its picture keeps the iPhone awake (Auto-Lock doesn't run). So PhonyScreen locks it when Windows locks and when you quit PhonyScreen (Settings › General › Lock the iPhone; also an option for hiding in the tray). It only presses Lock while the iPhone's screen is on, so a sleeping iPhone isn't woken. If PhonyScreen crashes or is ended from Task Manager it can't lock the iPhone: its own Auto-Lock takes over again then, unless Auto-Lock is set to Never.
- **locked phone**: PhonyScreen shows a blurred background with a lock; click to wake it. PhonyScreen swipes past Face ID to the passcode screen, so you can type the code on the keypad or the keyboard (**Show passcode screen** brings it back if iOS timed out)
- **the iPhone's camera**: while the Camera (or another app using the camera) is open on the iPhone, PhonyScreen pauses and shows "iPhone camera is on", because iOS gives the camera a black picture while the screen is streamed. It comes back by itself when the camera closes.
