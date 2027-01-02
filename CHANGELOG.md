# Changelog

What changed in each release, in short. Each version's full notes are on its [release page](https://github.com/froglead-master/PhonyScreen/releases).

## Unreleased

- **No "Missed call" for a call you declined on the PC**: the iPhone makes a missed call of it, and PhonyScreen announced that. Calls you didn't answer are still announced, and now each one only once: an older one could come again with the next missed call
- **An update no longer leaves its setup behind**: about 60 MB stayed in `C:\Program Files\PhonyScreen.setup` after an update inside PhonyScreen. What's there from earlier updates goes, too
- **Dragging an icon out of the dock no longer goes Home**: a press near the bottom of the screen that rests first, as for a long press, isn't taken for a swipe up any more ([#379](https://github.com/froglead-master/PhonyScreen/issues/379))
- **Small things**: the app search's words stay in their box in mini mode ([#380](https://github.com/froglead-master/PhonyScreen/issues/380)), a theme change fades from its start, and the iPhone's corners follow the real ones more closely
- **Calls as Windows' notifications**: with Settings › Notifications › Show messages and calls as › **Windows' notifications**, a call now comes as one too, from ringing (**Decline**, **Answer**) to the end (the running time, **Hang Up**, **Hide**). × or **Hide** during a call puts it into Windows' list (Win + N), still with Hang Up. For its first second the buttons do nothing, so a double click on Answer can't hang up. A call that Windows doesn't show, for example with Do Not Disturb on and its switch for calls off, comes as PhonyScreen's card instead, never both. Cards stay the default
- **An update through winget never gets stuck**: if another program was using one of PhonyScreen's files, `winget upgrade` waited for an answer to a question that nobody may have seen. Now it ends with an error (exit code 7), nothing has changed, and PhonyScreen keeps working. Close the other program, then run it again
- **A burst is one picture in Photos**, the one the iPhone shows, instead of all of its pictures
- **Photos tells you when it couldn't read all of the iPhone's photo library**: then a photo you've just hidden or deleted may still show, or one you've just taken may be missing. Until now that happened without a word. PhonyScreen tries once more first, hides everything it knows to be hidden, and shows new photos in any case
- **A VPN, proxy or firewall that blocks the connection is named**: some of them, such as v2rayN in TUN mode, block IPv6 for every other program, and PhonyScreen's connection to the iPhone uses it, also over USB ([#393](https://github.com/froglead-master/PhonyScreen/issues/393)). The window said "Something went wrong". Now it says that Windows blocked the connection, **Get help** opens [what to change](docs/SETUP.md#a-vpn-or-proxy-blocks-the-connection), and PhonyScreen connects by itself once nothing blocks it any more
- **After an iOS update, Apple's file is no longer downloaded again**: PhonyScreen adds Apple's developer disk image to the iPhone in setup, and again after an iOS update. If you set up on or after 20 December 2026, it downloaded that file (about 20 MB) again each time, and couldn't show the iPhone when the download failed. Now it uses the copy on your PC. If there's no copy and the download fails, setup and the window say so, instead of telling you to restart the iPhone. Apple also signs the file each time it's added: if Apple can't be reached, both say that too, and PhonyScreen keeps trying by itself
- **More connection errors say what to do**: six network errors that said "Something went wrong" now say that your iPhone stopped answering
- **Starting PhonyScreen again shows its open window**: if it's already open, behind another window or hidden in the tray, the Start menu, the taskbar and the desktop icon now bring that window to the front, with Windows Hello as usual. Until now a second start closed the open one, locked the iPhone and connected again. If the open one hangs or has had no connection for half a minute, or if it's another version, the new one still takes its place
- **Closing setup goes back to PhonyScreen**: if you opened setup from "Couldn't connect" and close it with its ×, PhonyScreen opens again and connects. Until now nothing was left. If something is still missing, "Couldn't connect" says what, and PhonyScreen doesn't make the iPhone ask for Trust
- **Start when you log in** leaves a PhonyScreen alone that you've opened yourself in the meantime
- **A PhonyScreen that runs as administrator closes properly** when another one takes its place. It was ended by force after 10 seconds
- **Win + Shift + I and Win + Shift + K work after a second start**: if you started PhonyScreen while it was still open, for example from the Start menu while it was in the tray, the new window closed the old one, but both shortcuts did nothing until the next start ([#381](https://github.com/froglead-master/PhonyScreen/issues/381)). The new one now takes them over as soon as the old one is gone. The same goes for another program that uses one of them: PhonyScreen gets it once that program lets go

## 0.9.1 (2026-12-28)

- **Setup says what's really wrong**: most errors looked like waiting. If your iPhone trusts the PC but Apple's service can't save the pairing, setup stayed at "Trust this computer" for good and the iPhone asked again and again ([#383](https://github.com/froglead-master/PhonyScreen/issues/383)). Now every step says what happened and what to do, with the error's number or name, and setup no longer keeps asking the iPhone
- **Wi-Fi access is ticked only when it's on**: it was ticked even when the iPhone hadn't taken it. You can check again, or go on with the cable for now
- **"Couldn't connect" names that problem too**, and doesn't try again by itself then, because each try could make the iPhone ask
- **The setup guide** has steps for a pairing that couldn't be saved. Nobody has confirmed them on an affected PC yet
- **"Report an issue" left personal details in the report**: your iPhone's name (often your first name), the apps you opened with "Open an app", names of folders you save to, how many photos are hidden or deleted, and in some paths a short form of your Windows user name. PhonyScreen no longer logs the first four, and reports take all five out, also of older log lines. **A report made with an earlier version can still hold them**: make a new one before you share it. [What a report can still hold](docs/SETUP.md#still-stuck)

## 0.9.0 (2026-12-25)

- **A new bar above the iPhone**: it shows the iPhone's model and whether it's connected over Wi-Fi or USB, has bigger buttons (easier to hit with a finger) and Rotate, and gets quieter while you work in another window. On a smaller phone, Photos, Settings and then Rotate move into "⋯".
- **Move the window by any button on the bar**: press a button and drag, and the window moves; the button then doesn't act. In mini mode there was hardly any other place to drag it by
- **A Volume button on the bar**, at full size and in mini mode: click it to mute, hold it, scroll over it or tap it for a slider. It's PhonyScreen's own volume, never the iPhone's, and its icon shows the level. On a small phone it's a row with a slider in "⋯". F11 and F12 now show the same slider
- **One Rotate in place of two**: it turns the picture right, then left, then back upright. "Gestures and keys" is no longer in "⋯": it's in Settings › Help
- **New notification and call cards**, dark like the bar: who wrote (initials, or the app's icon), the app and how long ago, two lines of text with **Show all** for the rest, and the × always in sight. With message text off, the card says what it is: "New message", "New email"
- **Fold a call away**: the × or a swipe to the right makes a call's card a small capsule while the iPhone rings on, or with the call's time. A click opens it again
- **Cards hold still under the pointer**: a new one waits below, and one that goes leaves its gap until you move away. They stay a little longer when their text is cut, and on a small screen calls always stay in sight. When you put a card away yourself, the others move up at once
- **Swiping away the newest message of an open stack no longer hides the next one**
- **The cards by keyboard**: Win + Shift + K goes to them. The arrows move between cards, Tab goes to the buttons, Enter does what a click does, Delete what the × does, and Esc goes back to where you were typing. Cards never take the keyboard by themselves
- **Messages as Windows' notifications, if you like them better**: Settings › Notifications › Show messages as. PhonyScreen's cards stay the default, and calls are always cards. A message you clear on the iPhone leaves Windows' list too
- **Do Not Disturb holds the cards back**: with Windows' Do Not Disturb on, messages showed as cards all the same. Now they only go into Windows' list; calls still show
- **A second call no longer takes away the first one's card**: when it ended, the first call couldn't be hung up from the PC any more. Each call has its own card now
- **A call's card goes when Bluetooth drops**: it stayed for good, its time running on, because the iPhone could no longer say that the call had ended. If the call is still on when Bluetooth is back, its card comes back
- **The shared clipboard sends the same thing again when it should**: text, then a picture, then the same text pasted the picture, because PhonyScreen thought the iPhone still had the text. It now keeps track of what is on the iPhone's clipboard, in both directions. A copy that was lost, with a dropped connection for example, is sent the next time
- **"Couldn't reconnect" and "Couldn't connect" as one clear card**: every button is inside the picture at every size, also in mini mode and with the phone on its side (the last ones were cut off), nothing moves while it tries again, and taps on a touchscreen work. Its text follows Windows' scaling, and so does the text on the locked, paused and connecting screens and on the report card
- **Setup's blue button is the one to press**: it was "Check again" on every step, although setup checks by itself every few seconds. Now it's the step's own button (Open Microsoft Store, for example), what setup is doing has a whole line, and Tab and Enter work
- **Use only the USB cable**: a switch in Settings › General. With it on, PhonyScreen doesn't connect over Wi-Fi. Without the cable the window says "Plug in your iPhone" and connects once you do. Notifications and calls still come over Bluetooth
- **A change in Settings no longer gets lost**: when the iPhone had a new address on the Wi-Fi, PhonyScreen could put back the settings from its start
- **App icons land where you drop them**: dragged on the Home Screen, an icon followed the pointer, but the iPhone made room for it half way to the top left corner
- **A dropped picture never points to the Files app**: pictures and text go over as themselves and paste in a message, for example, not in Files. Dropped together with a document, the card now says so
- **Sharper text at Actual, in mini mode and at every size in between**: letters came out jagged and unevenly thick there, because the picture was made smaller by leaving pixels out. Sizes don't change
- **A deeper blue for blue buttons**, so their white words are easier to read
- **A QR code's card names the site its link opens**, on a line of its own, on every phone size, in mini mode too. Names with foreign letters say so ("Foreign letters, looks like apple.com"), and its buttons work with a finger
- **A Stop button on the recording sign**, also in mini mode and for a finger: a recording could only be stopped from "⋯" or with a key
- **Short messages are easier to read**: one bubble instead of one for every line, with a mark that says whether it worked, up longer the longer they are, and never behind a card
- **The passcode card fits in mini mode too**: its words ran out of the card there. A wider **Number pad** button, bigger dots for what you typed, and the same height all along
- **The log no longer says how long a typed text was**: a passcode pasted from a password manager left its length there. Digits themselves were never logged
- **The first tips are no longer cut**: every tip is readable on every phone size, and **All gestures** opens the full list in Settings
- **"Starting video…" no longer stays while PhonyScreen is only paused**: when the connection dropped and came back during a pause, the window looked as if it couldn't connect. It now says that it's paused, or that the iPhone's camera is on. With Windows Hello on, its screen comes first, also before the first picture
- **The window's size changes at once without a connection too**: a click on Small, Medium or Large, or mini mode, did nothing until the picture was back, and then the window jumped
- **PhonyScreen really ends when you close it while it looks for the iPhone**: it went on searching for up to a minute with no window, also after "Open setup", and could still open a connection
- **Windows Hello with your face fails less often**: Windows only takes the answer while its own window is in front, and it sometimes opened behind PhonyScreen, mostly when PhonyScreen ran as administrator. PhonyScreen now asks once its window is in front and brings Windows' window forward. If two answers in a row are lost, it says so and suggests your PIN
- **Windows Hello asks once more by itself**: now and then Windows loses its own answer, and the iPhone stayed covered although you had said yes. PhonyScreen now asks again, once. Only a yes shows the iPhone; if it fails again, click to try again
- **Switching windows no longer restarts the picture**: with nothing moving on the iPhone, going to another window, or coming back after copying something on the PC, could restart the picture a few seconds later, with iOS's "viewed remotely" banner on the iPhone
- **Recordings start with the picture on screen**: when nothing moves, the iPhone now and then sends no new picture for a few seconds. A short recording made just then could end as "Recording failed". It now starts with the picture you see, the moment you press Record
- **The setup asks less often about a file in use**: after "Try again", a file that another program held for just a moment more brought the same question straight back. The setup now waits a few seconds for it first, as it already did before asking the first time
- **The iPhone's frame is drawn sharply at every Windows scale**: its corners now have the iPhone's own curve instead of quarter circles, its lines are equally wide all the way round, and the light dots along its edge on a light desktop are gone
- **The window's shadow no longer goes missing**: opening Settings for the first time, or changing the size while PhonyScreen was busy, could leave the window without its shadow until the next change

## 0.8.3 (2026-12-22)

- **Call cards no longer answer or decline by accident**: pressing Decline and sliding to Answer before letting go answered the call (and the other way round), and a click on a message just as a call came in could land on the call's buttons. Now a click on the notification cards counts only when you press and let go on the same button, and Answer, Decline and Hang Up wait half a second after they appear or move before they take a click (#322)
- **"Sound on this PC" works at once, also for recordings**: with it turned off while PhonyScreen was running, a recording still had the iPhone's sound, although PhonyScreen said "Recording without sound". Off now means silent from that moment, on the PC and in recordings, and the iPhone's own speaker comes back at once. Turning it on after starting with it off now plays the sound right away, where it stayed silent until the next connection. With it off, PhonyScreen can pause while a video plays on the iPhone, if you don't use it for a while (Settings › Privacy › Pause when not used) (#315)
- **The whole "⋯" menu on a sideways phone**: with the picture turned or the iPhone sideways, the menu's last rows fell outside the window at the smaller sizes, also the one that turns the picture back. When one column doesn't fit, the menu now has two, so every row is in reach at every size. On a small upright phone the longest names no longer run past the menu's edge; a row that is too narrow for its key leaves the key out (#318)

## 0.8.2 (2026-12-22)

- **Sending a big file no longer stalls the picture as long**: after a file dropped on the window reached the iPhone, PhonyScreen downloaded it straight back from the iPhone's clipboard, and again at every connection's start and each time its window lost focus, over the same Wi-Fi link as the picture. A 44 MB file froze the picture for seconds, and the next connection started at a few frames a second. PhonyScreen now looks only at what kind of copy is on the iPhone's clipboard, and fetches it only when it's text or a picture, the only things it brings to Windows
- **Clicks on PhonyScreen's own cards never reach the iPhone**: a tap with a finger on a card (the tips, the support card, the older-copy card, the QR code's chip) or on the app search box, a right-click on any card or the number pad, or a second quick click after the first had closed a card went through to the iPhone underneath, as a tap or a touch and hold. Now what you press decides: anything PhonyScreen drew over the iPhone keeps the click or the tap, even when the window was busy for a moment. The "⋯" menu now also works with a finger, and a click made just as the window changes size (mini mode, Rotate) no longer lands on the iPhone
- **The setup leaves other programs alone**: to replace its files, the setup let Windows close any program or service that had one of them open, which could also hit ones that have nothing to do with PhonyScreen. It now closes only PhonyScreen itself. If another program is using one of the files, the setup asks you to try again, also during an update, where it used to stop without saying so
- **A file in use no longer breaks PhonyScreen**: if another program had one of PhonyScreen's files open, the setup used to stop halfway, after removing most of the old files, and PhonyScreen couldn't start until the setup ran again. The setup now checks every file before it changes anything; you can try again or cancel, and Cancel leaves PhonyScreen as it was and starts it again. Once files are being replaced, there's no Cancel button

## 0.8.1 (2026-12-20)

- **Smoother motion**: the iPhone's pictures arrive a little early or late, above all over Wi-Fi, which showed as small jumps while scrolling. Each one now waits until its turn, at most 50 ms and not at all while they arrive evenly, so motion is steadier and the picture a few milliseconds later. To turn it off: Settings › About › Developer › **Smooth out the picture**
- **The mouse wheel stops when you do**: after a fast spin of the wheel, the iPhone's list went on scrolling for up to a few seconds, and much too far. Now it scrolls the distance you turned and stops almost at once. Slow scrolling and the touchpad are as before
- **Smoother picture with Settings open**: with Settings open, the window spent time on every frame that the iPhone's next picture sometimes needed. The frame rate shown in Settings › About made the whole panel draw again about 12 times a second, on every page; now only the changed line is drawn, and only on About. And the PC's mouse, touchpad and touchscreen are looked up once, not on every frame
- **Damaged files are called that**: when some of PhonyScreen's own files are missing or damaged (a setup stopped halfway, an antivirus that removed one), the window now says **PhonyScreen's files are damaged. Run the setup again.** with a button to the download page. Until now it blamed the Wi-Fi or the iPhone, after up to a minute, and kept trying

## 0.8.0 (2026-12-19)

- **The setup closes PhonyScreen itself**: running the setup by hand while PhonyScreen was open (in the tray, say) could stop with "Access is denied" on PhonyScreen.exe. The setup now closes a running PhonyScreen the way the uninstaller does, and waits until it and its Tunnel service have really stopped
- **Updating no longer stops halfway**: installing over an earlier version could end with "The specified service has been marked for deletion" while setting up PhonyScreen's Tunnel service. The setup now updates the service in place, and waits a moment when Windows is still removing an old one
- **The first click on the bar always counts**: with the bar above the phone set to hide (always, or in mini mode), a click on one of its buttons while it was fading back in went to the window behind, so the first click did nothing and the second worked. Now any click on the bar while it fades lands in PhonyScreen
- **Colours closer to Apple's**: in the light theme the switches use Apple's own green and the grey hints are a little darker, so they're easier to read; the selected page in Settings is in semibold
- **A little steam**: hover over **Support PhonyScreen** (Settings › About) or the support card's **Support** button and the coffee cup's steam rises gently, settling back when the pointer leaves; a tap on a touchscreen plays it once. With Windows' Animation effects off the cup stays still. The support card's buttons now light up under the pointer even while the iPhone's screen is still
- **Developer opens smoothly**: in Settings › About, the folded Developer section slides open and closed instead of snapping, the rows below moving with it and its arrow turning. With Windows' Animation effects off it opens at once, as before
- **Photos fade in**: in the Photos panel, each thumbnail fades in over its grey tile as it loads instead of popping in, and switching between All, Videos and Screenshots cross-fades the grid. With Windows' Animation effects off they show at once, as before. Thumbnails that load while the iPhone's screen is still now show straight away, without waiting for the iPhone's picture to move
- **Theme changes fade**: switching between light and dark (in Settings, or Windows' own switch with Auto) cross-fades the settings panel and the setup window instead of switching at once
- **Softer hover and press**: in Settings, the Photos panel and the bar above the phone, the highlight under the pointer fades in and out instead of snapping, and a button you hold down dims a little. Buttons now act when you let go, as on a Mac or an iPhone: slide off a button before letting go and nothing happens
- **Choices and the Photos tabs look like the iPhone's**: the selected choice is a capsule that slides to the one you pick, in the iPhone's style instead of a blue fill, and the words not selected are a little softer. You can also drag it from one choice to another; a choice changes only when you let go, and dragging off it changes nothing. The light theme's switches that are off stand out a little more
- **Switches shaped like the iPhone's**: a capsule-shaped knob in the iPhone's own proportions (measured from iOS 27), sized to sit with the words beside them at every Windows scale. Pressed, the knob stretches slightly toward the other side, then slides straight across. As on the iPhone, letting go flips it even with the pointer dragged away, and you can drag the knob to the side you want
- **Switches move like Apple's**: in Settings, pressing a switch stretches its knob, and letting go slides it across as the colour changes. A switch now changes when you let go. With Windows' Animation effects off they change at once, as before

## 0.7.5 (2026-12-16)

- **No more endless "Reconnecting"** (#240): when the connection drops and can't come back (for example, the iPhone's Wi-Fi is off), PhonyScreen now shows why after about 30 seconds, over the blurred picture, with **Try again**, **Get help** and **Report an issue** (**Open setup** when that's the way out). It keeps trying in the background, and the picture comes back by itself once the iPhone answers
- **Windows Hello no longer lets the iPhone show when asking fails** (#239): when Windows Hello's prompt ended in an error, the iPhone showed with "Couldn't ask Windows Hello". Now it stays covered, and a click asks again. A key press or a click on PhonyScreen's tray icon while the prompt is up can make it fail, and so can a Windows Hello window still open from before: close it, then click. While the prompt is up, hiding PhonyScreen to the tray waits and says **Answer Windows Hello first**, because hiding left the prompt on screen. The iPhone shows without Windows Hello only when Windows confirms that Hello isn't set up on this PC, or when Windows Hello can't be asked three times in a row
- **Windows Hello no longer stays stuck after you approve** (#239): Windows Hello's answer to PhonyScreen's prompt could fail even after you approved with your face or fingerprint, again and again, so the iPhone stayed covered. After two such failures in a row, PhonyScreen asks with Windows Hello's standalone prompt instead, which didn't fail that way in our tests, and goes back to the usual one after your next yes. The iPhone still shows only once you approve

## 0.7.4 (2026-12-15)

- **A Help page in Settings**: **Gestures and keys**, **Setup guide**, **Known issues** (what we already know about) and **Report an issue**. Report an issue saves a log in your Downloads folder, with your Windows user name, PC name, iPhone ID and network addresses taken out, and a card over the iPhone says what to do with it: **Open the form** (GitHub's, with your version, Windows and iPhone filled in), **Show the file**, or, without a GitHub account, send it by email. Nothing is sent by itself. When PhonyScreen stops with an error, its message offers to save the same log. Buttons that open a web page now show a small arrow
- **Rotate in mini mode, both ways** (#224): mini mode's bar has a rotate button that turns the picture a quarter turn per click, upright, right, left, for apps that don't turn by themselves, such as baby monitors and other camera feeds. It shows in blue while the picture is turned, and so does the **⋯** button at full size, whose tooltip then adds "Picture turned". The **⋯** menu has **Rotate left** and **Rotate right** in place of one switch. The turn goes back to upright when the iPhone turns by itself, locks or connects again, and it's never kept for the next start.
- **Settings › Input's keys no longer run into their words**: in More keys, "Ctrl + Shift + 3" overlapped its label at 150 %; it now reads "iPhone's screenshot", and any words too long for the room beside their keys wrap onto a second line. "Copy, paste" puts its keys on a line under the name when they'd touch it. "Shortcut keys" on Input and "Copy photos as" on General get the same room above them as the other choices
- **No more crash when the iPhone turns while PhonyScreen is minimized**: if the iPhone turned between portrait and landscape (for example when it locked during a landscape video) while the window sat in the taskbar, PhonyScreen could stop with "subsurface rectangle outside surface area". Windows now opens it straight to its new size and shape when you bring it back, instead of showing the old size first. And when PhonyScreen does stop with an error, you get one message, not a second "Unhandled exception" box after it
- **Text copied on the iPhone pastes on Windows again**: a copy whose text the iPhone offers only further down its list (a link, or text from some apps) arrived with no text, so there was nothing to paste. PhonyScreen now fetches the text for those copies too
- **The ⋯ menu closes when you click ⋯ again**: since 0.6, a second click on **⋯** closed the menu and opened it again at once, so only Esc or a click elsewhere closed it
- **Tooltips stay on the phone**: since 0.6, the **⋯** button's tooltip ran off the phone's left edge at the Small and Medium sizes at 150 %. A tooltip too wide for the phone now goes onto two or three lines, and names such as "Control Center" stay together

## 0.7.3 (2026-12-14)

- **The gesture pictures play**: in Settings › Input, the picture you point at shows its gesture moving: the finger or pointer on its path, the mouse button or touchpad fingers, and then what happens on the iPhone (the page scrolls, the app shrinks Home, the App Switcher's cards fan out). The mouse and touchpad pictures now show the iPhone beside them. On a touchscreen, tap a picture to play it. With Windows' animation effects off they stay still
- **Settings › Privacy by moment**: under "When you step away", one row for each moment: when Windows locks, when hidden in the tray (**Keep on**, **Pause**, or **Lock**, which pauses and locks the iPhone, not while a recording runs), when not used (with **Lock as it pauses**, shown only while the pause is on), when PhonyScreen quits, and Windows Hello. Before, a pause group and a lock group each had their own "when hidden" and "when not used". Your choices are kept; a lock when hidden now also pauses the picture
- **The bar above the phone fades away in mini mode by default**: Settings › General › Hide the bar above the phone is now Off / **In mini mode** / Always. If you never turned it on, the bar in mini mode now fades two seconds after the pointer leaves and comes back near the top: that's the new default, not a bug (choose Off to keep it). The first time it fades, a note says how to bring it back. If you had it on, it's Always
- **The ⋯ menu in groups**: places on the iPhone (Open an app, Control Center, Notification Center), then PhonyScreen's tools (Screenshot, Record, Rotate, Mini mode), then Gestures and keys, with a line between them
- **An update shows on the tray icon too**: a small blue dot on the icon, like the one on the settings button, a line in its tooltip, and **Update available** in its menu, which opens Settings › About. A faded bar no longer hides that an update is there
- **Settings' choices have room for their names**: a row of choices gives each its name's width ("In mini mode" filled its third edge to edge)
- **No pause in mini mode**: Pause when not used no longer blanks mini mode while it's on screen, which you watch without clicking (a map, a timer); hidden in the tray, it still pauses. Going into mini mode from a paused window brings the picture back
- **Settings › Input › Shortcut keys says what F keys only is for**: with it, Ctrl + 1 to 9 reach the iPhone, where they switch Safari's tabs (tab 1 to 8, and 9 = the last one)
- **"Your iPhone is locked" gets its own help**: Get help on that Couldn't connect screen opens a short section about it in the setup guide (it opened Trust this computer). And the one-time Support PhonyScreen card no longer shows in a session where the connection failed or dropped; it waits for a better one
- **A dropped file's card shows the way that works**: the iPhone's Files app ignored the card's Paste button, so for a file the card now says to right-click an empty spot in a folder in Files and choose Paste (the iPhone's own Paste, which pastes it at once), next to **Open Files**. A click on the card's empty part no longer taps the iPhone under it
- **The passcode card no longer goes missing after a reconnect**: the iPhone sometimes reports, wrongly, that it has no passcode, and then a click on the locked iPhone showed neither the passcode card nor the number pad. A "no passcode" is checked again within the same connection and no longer believed at once: the card shows unless the iPhone has said so for ten connections in a row
- **The iPhone's camera works while PhonyScreen is hidden in the tray**: when the Wi-Fi connection dropped and came back while PhonyScreen was hidden (with Pause or Lock chosen for the tray), the iPhone's picture and sound started again anyway and kept running hidden, which left the Camera app black. A connection made while PhonyScreen is paused now waits until it is shown again

## 0.7.2 (2026-12-14)

- **The number pad only when you ask for it**: a click that wakes the locked iPhone shows a small card instead. Type the passcode on your keyboard (dots show how many digits went in), or click **Number pad**. A tap on a touchscreen still opens the pad, and an iPhone without a passcode gets neither
- **No old picture when coming back from the tray**: with Pause while hidden in the tray on, the iPhone's last picture is blurred while PhonyScreen is hidden and as it comes back, until the iPhone sends a new one
- **Back from the tray, the window settles first**: with Pause while hidden in the tray on, the iPhone's picture and sound (which also wake its screen) start half a second after the window is back, not at the same moment
- **The window's shadow no longer pops in and out during animations**: it flies with the window into and out of the tray, and fades out and back in when the window changes size (Settings, Photos, the size presets, mini mode, Rotate) and when it comes back from the taskbar
- **Back from the tray without Settings or Photos open**: a panel that was open when PhonyScreen went to the tray is closed when it comes back
- **Notification Center and Control Center with two fingers on the touchpad**: with the pointer at the top of the phone (on the frame above the screen or its top strip), a two-finger swipe down now starts at the iPhone's top edge, so Notification Center (top left) and Control Center (top right) open every time and follow your fingers. Before, it opened only now and then
- **Connecting over Wi-Fi to an asleep iPhone**: PhonyScreen waits up to 4.5 seconds for it to answer at its address before searching the network (2 seconds was sometimes too short, and the search took 5 seconds more)
- **Support PhonyScreen** (Settings › About): a link to GitHub Sponsors if you'd like to chip in. Entirely optional; it unlocks nothing. Once, after a couple of weeks of use, a small card asks too

## 0.7.1 (2026-12-14)

- **Settings › Input: the Mouse / Touchpad / Touchscreen choices** have the same rounded corners as the page list, and each is as wide as its name ("Touchscreen" touched its edge)
- **Settings and Photos fade in and out beside the phone**, and the iPhone's picture no longer goes black for a moment when they open or close
- **The faded bar above the phone stays away when you click or swipe on the phone**: a click, a tap or a swipe at the bottom brought it back for two seconds. It comes back as the pointer gets near the top, as before
- **About 2 seconds faster to connect over Wi-Fi when the iPhone is asleep**: PhonyScreen knocks on its address again every 0.4 seconds, so the iPhone's Wi-Fi, woken by the first knock, answers the next one

## 0.7.0 (2026-12-14)

- **Faster starts**: connecting starts while the window loads, the connection's helper is loaded before it's needed, and the iPhone on USB and the developer disk image are checked in a fraction of a second instead of about a second and two. From opening PhonyScreen to the iPhone's picture in measured runs: about 5 seconds over Wi-Fi and USB, from 18 and 13
- **Connecting shows its steps**: Finding your iPhone, Connecting, Starting the picture, ticked off as they're done, instead of one changing line; only a message that asks something of you (unlock the iPhone) shows under them. The log notes how long each start took to the first picture
- **Guided file drop**: while you drag files over the window it says "Drop to send to iPhone", and up front that the iPhone names a document by its type. After the drop a card offers **Open Files** (opens the Files app on the iPhone) and **Paste**, so you don't need to know Ctrl+V. The drag hint needs the installed copy
- **Pause when not used** (Settings › Privacy; 15 minutes by default): with no click, key or touch in PhonyScreen for that long, the iPhone's picture and sound pause and the connection stays, so the iPhone can lock itself again (the picture keeps it awake). A click brings them back and isn't sent to the iPhone. Not while the iPhone's sound plays or a recording runs. Optionally, Lock the iPhone › When not used
- **Windows Hello to show the iPhone** (Settings › Privacy, or the last setup step; off by default): when PhonyScreen opens or comes back from the tray, Windows asks for your face, fingerprint or PIN before the iPhone's screen shows. Not again within 5 minutes of a yes, always again after Windows was locked or slept
- **Settings regrouped**: General, Input (scroll and zoom speed with all the gestures and keys), Sound, Notifications, Tray and mini mode, a new **Privacy** page (shared clipboard, message text in notifications, pause while hidden, when to lock the iPhone) and About (now with the connection's details; the developer switches folded away)
- **No 8-second wait on a PC with no sound output** (no speakers or headphones, or the output turned off): the window opened 8 seconds late, and the iPhone's picture froze for 8 seconds each time mirroring started
- **A soft shadow and a thin light edge around the window**, so the dark phone keeps its outline on a dark wallpaper and stands off a light one; the window's rounded edges are smoother too
- **The bar above the phone can fade away** (Settings › General › Hide the bar above the phone, off by default): it goes two seconds after the pointer leaves the top of the phone and comes back as the pointer gets near, also in mini mode. **Settings** is now in the tray icon's menu too

## 0.6.0 (2026-12-13)

- **Setup: a "Before you start" page** (what you need, about five minutes, one iPhone restart) and "Step 2 of 7" over each step
- **Setup no longer gets stuck at "Developer disk image"** after the iPhone restarts for Developer Mode: it waits for the iPhone to come back and be unlocked, and starts over by itself if the iPhone restarts mid-way (no unplugging the cable)
- **"Couldn't connect" says why and what to do**: one sentence for each known problem (iPhone locked, not on the same Wi-Fi, not plugged in, Developer Mode off, not trusted any more...), a countdown to the next try, and Try again, Open setup and Get help buttons
- **New shortcut keys**: Ctrl + 1 Home, 2 App Switcher, 3 Spotlight, 4 Control Center (as in Apple's iPhone Mirroring), 5 Notification Center, 6 Siri, 7 Lock, 8 screenshot, 9 record, 0 mini mode. F1 to F10 do the same in the same order; Settings › Shortcuts can keep Ctrl + numbers for the iPhone instead. The iPhone's own screenshot is Ctrl + Shift + 3
- **Control Center and Notification Center** in the ··· menu
- **Right-click = touch and hold** where the pointer is: menus and Home Screen quick actions open, as with Control-click in Apple's iPhone Mirroring. Settings › Shortcuts › Right-click = Home brings back the old way. Middle-click Lock is now a setting there, off
- **Notification cards can sit in the bottom-right corner** (Settings › Notifications › Cards; top right stays the default); new ones push the others up. An **Open Mobile devices** button next to the Phone Link note, and the incoming call card says the call's sound stays on the iPhone
- **F11 / F12 change PhonyScreen's volume while the iPhone's sound plays on the PC** (they did nothing then), with a small level indicator; also Settings › Sound › Volume on this PC
- **A black picture with sound playing gets a note**: protected videos (Netflix and the like) are black in the mirror, so PhonyScreen says it may be one instead of looking broken
- **Quick tips the first time**: Home from below the screen, right-click for touch and hold, Ctrl + Space; and **Gestures and keys** in the ··· menu
- **Fewer "viewed remotely" banners on the iPhone**: when nothing on the iPhone's screen moves, PhonyScreen keeps the picture instead of restarting the video every 15-45 seconds
- **Hiding in the tray no longer turns on Do Not Disturb for a moment**: the animation's window covered the whole screen, which Windows took for a full-screen app
- **The tray icon shows the connection**: in colour when connected, faded while the iPhone sleeps, grey while not connected; its tooltip says which iPhone, USB or Wi-Fi, and the battery
- **PhonyScreen locks the iPhone when Windows locks and when you quit it** (mirroring kept the iPhone awake, so it stayed unlocked); Settings › General › Lock the iPhone, with an option for hiding in the tray

## 0.5.1 (2026-12-12)

- **Notifications slide** in from the edge of the screen and slide back out when they go; the others move up or down to make room
- **Notifications from the same app stack** on one card, the newest on top with how many more are under it. A click unfolds the stack so every notification shows (Show less folds it again); closing or swiping a stack clears it all
- **Swipe a notification away**: drag it to the right (or flick it) and it goes, as its × would; a short drag springs back
- Fixed: emoji in notifications showed as empty boxes, and a long link ran out of its notification card
- Fixed: the first click on PhonyScreen while another app was in front only brought it forward, so the close button, the other buttons and the phone needed a second click
- Setup no longer lists steps that tick themselves off (Administrator rights, Windows Firewall), and says on each step what to do
- Security: over Wi-Fi, PhonyScreen checks it is really talking to your iPhone (the certificate from when you trusted this PC), so another device on the network can't pose as it
- Security: over USB, PhonyScreen no longer runs a local web server (pymobiledevice3's tunneld) that other programs and web pages could use to reach the iPhone or drop its connection

## 0.5.0 (2026-12-11)

- **Native Arm64 build** for Windows on Arm PCs (`PhonyScreen-Setup-arm64.exe`): no x64 emulation, about a quarter less processor work while the picture moves. Arm PCs update to it on their own
- **Animations on the GPU**, at the screen's own refresh rate (up to 120 Hz): resizing, rotating and mini mode on a spring, with the phone, the bar and the settings panel each moving on their own; Genie and Scale into the tray, and the tray icon reacts as the window arrives
- **Notifications** show the app's icon, and a click opens the app on the iPhone
- **Private clipboard copies stay private**: a password manager's copy on Windows never goes to the iPhone's clipboard, and a private copy on the iPhone stays out of Windows' clipboard history
- A download about 22 % smaller, and much less work while the window is idle
- The window fits its monitor again when it moves to a smaller screen
- Fixed: typing Turkish letters or emoji could replace what you had copied on Windows; after updating itself, the installed copy started with administrator rights; a zip copy next to an installed PhonyScreen had no video
- Security: releases signed in a separate approved step, every dependency checked by hash, and a recovery key for updates

## 0.4.0 (2026-12-11)

- **Notifications and calls** from the iPhone over Bluetooth, with Answer, Decline and Hang Up
- **Installer** (`PhonyScreen-Setup.exe`) into `C:\Program Files`, with an uninstaller
- **No admin prompt**: the installed copy runs without administrator rights; a small service, PhonyScreen Tunnel, makes the one connection that needs them
- Fixed: a crash when the iPhone refused its sound during a call

## 0.3.1 (2026-12-10)

- **Photos panel**: photos in Hidden and Recently Deleted no longer show
- **Older copies** are offered for removal only when they are really older

## 0.3.0 (2026-12-10)

- **Photos**: browse the camera roll beside the phone and drag photos into any folder or app (HEIC arrives as JPG)
- **QR codes** on the iPhone's screen: open the link or copy it
- **Open an app** with Ctrl+Space
- Older copies of PhonyScreen are found and offered for removal

## 0.2.4 (2026-12-10)

- **Settings › Shortcuts** lists every gesture and key by action, for mouse, touchpad and touchscreen
- Settings and tray fixes

## 0.2.3 (2026-12-10)

- **Smooth size changes** for phone sizes, mini mode and Rotate
- Minimize uses Windows' own animation; Scale or Genie into the tray (optional)
- Fixed: "i" + "ş" typed as "i iş" in search fields on a Turkish keyboard
- Updates delete the previous version once the new one has run for a minute

## 0.2.2 (2026-12-10)

- The iPhone's camera is ready in a second or two instead of about 10 seconds
- Phone size is one row: Small, Medium, Large, Actual
- Clearer speed sliders, a Shortcuts page, and the iPhone's real model in Settings › Connection

## 0.2.1 (2026-12-10)

- **Pause while hidden in the tray** (optional)
- The theme's first choice is called Auto

## 0.2.0 (2026-12-09)

- **Keys for the iPhone**: Spotlight, Siri, its own screenshot, volume and media keys
- **Drop a file on the window** to send it to the iPhone
- **Light theme**, following Windows

## 0.1.3 (2026-12-09)

- **Mini mode**, a **tray icon** with Win + Shift + I, and **start with Windows**
- Keep PhonyScreen on top works now
- Updates show in Settings › About

## 0.1.2 (2026-12-09)

- The iPhone's own keyboard and camera work while connected

## 0.1.1 (2026-12-09)

- Turkish words typed without a stray space, emoji panel and voice typing reach the iPhone
- Reconnects after a Wi-Fi drop

## 0.1.0 (2026-12-07)

First release: the iPhone's live screen in a window, controlled from the PC over USB or Wi-Fi, with its sound, a shared clipboard, screenshots and recordings, a locked-phone keypad, a setup checklist and signed in-app updates.
