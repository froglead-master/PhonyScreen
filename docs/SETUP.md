# Setting up PhonyScreen

The first time PhonyScreen starts on a PC, a setup checklist opens by itself. Every step ticks off
as soon as PhonyScreen sees it done; **Check again** looks right away. This page explains each step
and what to do when one doesn't tick off. ("Open the guide" in the checklist opens this page
at the step you're on.)

Before you start: Windows 10 or 11, an iPhone on **iOS 27 or later**, a USB cable for the first
connection, an internet connection (for the developer disk image) and about five minutes. The iPhone
restarts once, when you turn on Developer Mode. Nothing is installed on the iPhone. (A first setup
opens on a **Before you start** page with this; **Start setup** begins the checklist.)

**Installing:** run `PhonyScreen-Setup.exe` from the [latest release](https://github.com/froglead-master/PhonyScreen/releases/latest)
(`PhonyScreen-Setup-arm64.exe` on a Windows on Arm PC). It installs PhonyScreen into Program Files
with a Start-menu shortcut and an uninstaller, and the checklist opens when it starts the first time.
The zip download runs from any folder without installing, for trying it out (see
[Administrator rights](#administrator-rights) for the difference).

If Windows SmartScreen says "Windows protected your PC" when you start the setup or PhonyScreen,
click **More info → Run anyway**: PhonyScreen isn't code-signed. The source code is in this repository.

The checklist has six steps and two optional ones at the end; the steps marked "nothing to do" below tick off
by themselves while the cable is in.

## Administrator rights

Not a step in the checklist (until 0.5.0 it was, and ticked off by itself): it's settled before the
checklist opens. PhonyScreen creates a private network link to the iPhone (the same kind Apple's
developer tools use), and Windows allows that only with administrator rights.

- **Installed with `PhonyScreen-Setup.exe`:** nothing to do. The setup adds a small Windows service,
  **PhonyScreen Tunnel**, that makes this one link; PhonyScreen itself runs without administrator
  rights and Windows doesn't ask. The service starts only while PhonyScreen needs it.
- **Run from the zip:** Windows asks each time PhonyScreen starts; click **Yes**.

- **No prompt appeared:** it may be behind other windows (look for a flashing taskbar button), or
  your account isn't an administrator. Right-click PhonyScreen and choose **Run as administrator**.

## Apple Devices app

Apple Devices provides the iPhone's USB driver. Install it free from the Microsoft Store (**Open
Microsoft Store** in the checklist searches for it), open it once and accept Apple's terms, then come
back: the step ticks off by itself.

- **Installed but not ticked:** start Apple Devices, accept its terms if it asks, then click **Check
  again**.

Still not connecting? In PhonyScreen, Settings › Help › **Report an issue** saves a log to send us ([how](#still-stuck)).

## iPhone connected

Connect the iPhone with a USB cable and unlock it. The cable is only needed for this setup:
afterwards PhonyScreen also finds the iPhone on your Wi-Fi.

- **Not ticked:** try another cable or USB port (some cables only charge), and unlock the iPhone.
- **"PhonyScreen needs iOS 27 or later":** update the iPhone in **Settings › General › Software
  Update**, then start setup again (`PhonyScreen.exe setup`).

Still not connecting? In PhonyScreen, Settings › Help › **Report an issue** saves a log to send us ([how](#still-stuck)).

## Trust this computer

The iPhone asks whether to trust this computer. Tap **Trust** and enter the iPhone's passcode.

<img src="img/setup-trust.png" alt="The iPhone's Trust This Computer? question, with Trust ringed" width="150">

- **No question on the iPhone:** unplug the cable, unlock the iPhone and plug it in again.
- **You tapped Don't Trust:** the question comes back the next time you plug in. If it doesn't, reset
  the choice in **Settings › General › Transfer or Reset iPhone › Reset › Reset Location & Privacy**
  (this also resets location permissions of apps), then plug in again.
- **You tapped Trust, and nothing happens or the iPhone asks again and again:** the pairing may not have been saved. See
  [the next section](#the-pairing-couldnt-be-saved).

Still not connecting? In PhonyScreen, Settings › Help › **Report an issue** saves a log to send us ([how](#still-stuck)).

## The pairing couldn't be saved

Your iPhone trusts this PC, but Apple's service on Windows couldn't save the new pairing. PhonyScreen 0.9.0 and earlier just
stay at "Trust this computer"; from 0.9.1 on, setup says so and shows the error's number.

### Error 183: an older pairing is in the way

Windows still has an older pairing file for this iPhone, and Apple's service can't replace it.

**Is it this one?** Paste `C:\ProgramData\Apple\Lockdown` into File Explorer's address bar. If two files there have the same long
name, one ending in `.plist` with an older date and one ending in `.plist.tmp` from just now, it is.

These steps should help. Nobody has confirmed them on an affected PC yet, so please tell us in
[#383](https://github.com/froglead-master/PhonyScreen/issues/383) whether they worked:

1. Close setup and unplug the iPhone.
2. In that folder, move the file with the long name that ends in `.plist` to your Documents folder. Windows asks for
   administrator rights. Leave everything else where it is, `SystemConfiguration.plist` too.
3. Restart the PC.
4. Plug in the iPhone, start setup again and tap Trust if it asks.

If it doesn't help, you can move the file back. Once setup is through, you can delete the one in Documents.

**Please don't post these files or send them to anyone:** they hold the keys to your iPhone.

### Another number, such as 5

5 is Windows' number for "access denied". We don't know the cause of every number, and nobody has confirmed these steps
either:

1. Restart the PC, start setup again and tap Trust if it asks.
2. Still the same? Install Apple Devices again from the Microsoft Store (or iTunes, if you use that), then restart the PC.
3. If two files with the same long name are in the folder above, the steps for 183 are worth a try too.

Tell us the number if it stays: Settings › Help › **Report an issue** in PhonyScreen, or [a new issue](#still-stuck).

Still not connecting? In PhonyScreen, Settings › Help › **Report an issue** saves a log to send us ([how](#still-stuck)).

## Developer Mode

PhonyScreen uses Apple's developer screen sharing, so the iPhone has to allow it once.

1. On the iPhone, open **Settings › Privacy & Security**.
2. Scroll to the bottom, tap **Developer Mode** and switch it on.
3. Tap **Restart**. After the restart, unlock the iPhone and tap **Turn On**, then enter the passcode.

Leave the cable in while the iPhone restarts. It still trusts this PC afterwards (Trust has to come
first: the Developer Mode switch only appears once a trusted PC asks for it).

<img src="img/setup-devmode.png" alt="Settings › Privacy & Security › Developer Mode, with the switch ringed" width="150">

- **No Developer Mode entry:** it appears once the iPhone has been asked for it. Keep the cable in,
  click **Check again** in the checklist (PhonyScreen asks the iPhone), then look again at the
  bottom of Privacy & Security.
- **Still not ticked after the restart:** unlock the iPhone and tap **Turn On** in the question that
  appears after it starts up.

Developer Mode has to stay on: if you turn it off (in the same place), PhonyScreen stops working
until it's on again.

Still not connecting? In PhonyScreen, Settings › Help › **Report an issue** saves a log to send us ([how](#still-stuck)).

## Developer disk image

Nothing to do but keep the iPhone unlocked and the cable in. PhonyScreen downloads Apple's developer
disk image and adds it to the iPhone: it's what lets the iPhone share its screen. This takes up to a
minute. After an iOS update it happens again by itself when PhonyScreen connects.

If the iPhone is still restarting from Developer Mode, this step waits: once it's back, unlock it (a
restarted iPhone needs one unlock before the PC may talk to it). A restart in the middle of it is
noticed and it starts over by itself; no need to unplug the cable.

PhonyScreen downloads the file once (about 20 MB, from GitHub) and keeps it on the PC. Apple signs it for your
iPhone each time it's added, so the PC needs the internet for a moment after an iOS update too.

- **"Apple's file couldn't be downloaded":** the PC has no copy yet and couldn't get one. Check its
  internet connection. On a company network, a firewall may block `raw.githubusercontent.com`.
- **"Apple couldn't be reached":** the file is on the PC, but Apple's signature is missing. Check the
  internet connection; a firewall may block `gs.apple.com`.
- **Not ticked:** keep the iPhone unlocked and click **Check again**.

Still not connecting? In PhonyScreen, Settings › Help › **Report an issue** saves a log to send us ([how](#still-stuck)).

## Wi-Fi access

Nothing to do while the cable is in: PhonyScreen asks the iPhone to accept connections over Wi-Fi, so
the cable is optional from now on.

- **Later, PhonyScreen doesn't find the iPhone on Wi-Fi:** the PC and the iPhone must be on the same
  network, and the iPhone awake (an asleep iPhone doesn't answer on Wi-Fi: wake it). Plugging the
  cable in always works.

Still not connecting? In PhonyScreen, Settings › Help › **Report an issue** saves a log to send us ([how](#still-stuck)).

## Windows Firewall

Not a step in the checklist (until 0.5.0 it was, and always ticked off by itself). The iPhone's picture
comes in through Windows Firewall, and PhonyScreen's rule lets it through: the setup adds it, and a
zip copy adds it each time it starts.

- **You dismissed a Windows Firewall prompt:** that creates rules that block PhonyScreen; PhonyScreen
  removes them each time it starts. If the picture still doesn't come, restart PhonyScreen.

## A VPN or proxy blocks the connection

PhonyScreen reaches your iPhone through its own small network adapter on this PC, over IPv6, also with the USB cable. Some
VPNs and proxies block IPv6 for every program while they're on, and some firewalls can too. From 0.9.2 on, PhonyScreen says
that Windows blocked the connection; before that, it says "Something went wrong".

To find out: turn the VPN or proxy off for a moment. If PhonyScreen connects by itself, that was it. Then look in its
settings for one of these:

- **IPv6:** turn on IPv6 for the VPN or proxy, if it has such a setting.
- **Strict routing, or a kill switch:** turning it off can let some traffic or DNS requests bypass the VPN. Turn it back on
  if it doesn't help.

**v2rayN in TUN mode:** in its Tun Mode settings, turn on **Enable IPv6 Address**. Turning off **Strict Route** instead works
too. One of the two is enough.

**A firewall program:** allow outgoing connections for PhonyScreen.

Settings in the VPN such as "direct" or "bypass" for PhonyScreen don't help here, because the block comes first.

Still not connecting? In PhonyScreen, Settings › Help › **Report an issue** saves a log to send us ([how](#still-stuck)).

## Notifications and calls

Optional: the iPhone's notifications and calls on this PC, also while PhonyScreen is hidden in the tray.
They come over Bluetooth, separate from the cable or Wi-Fi link, so a notification shows even when the
picture isn't running. **Skip** leaves it out; Settings › Notifications has the same help later.

1. On the iPhone, open **Settings › Bluetooth** and leave that page open (the iPhone can be found only
   while it's open).
2. In the checklist, click **Open Bluetooth settings**, then **Add device › Bluetooth**, and pick the iPhone.
3. On the iPhone, tap **Pair** (the code matches the one on the PC), then **Allow** when it asks about
   notifications.

<img src="img/setup-share.png" alt="Settings › Bluetooth › (i) next to the PC, with Share System Notifications ringed" width="150">

- **Paired already, but it doesn't tick off:** on the iPhone, open **Settings › Bluetooth**, tap **(i)**
  next to this PC and turn on **Share System Notifications**. The iPhone must be nearby with Bluetooth on.
- **"No Bluetooth on this PC":** the PC has no Bluetooth, or it's turned off. Skip this step.
- **Phone Link runs too:** if its notifications are on, each notification shows twice. Turn off
  **Notifications** and **Calls** in Windows' **Settings › Bluetooth & devices › Mobile devices**, on the
  iPhone's page. Don't remove the iPhone there: that may also remove the Bluetooth pairing PhonyScreen uses.
- Answer / Decline answer or end the call on the iPhone; the call's sound stays on the iPhone (or its AirPods).

## Windows Hello

Optional: Windows asks for your face, fingerprint or PIN before the iPhone's screen shows, when
PhonyScreen opens and when it comes back from the tray. Until then the phone's picture is covered and
nothing you type or click reaches it; the connection, the sound and notifications keep going. After a
yes it doesn't ask again for 5 minutes, and it always asks again after Windows was locked, went to
sleep or switched user. **Use Windows Hello** asks once and turns it on; **Skip** leaves it out, and
Settings › Privacy has the same switch.

The iPhone's own passcode isn't stored: you still type it on the iPhone or on PhonyScreen's keypad.

- **"Windows Hello isn't set up on this PC":** set up a PIN, face or fingerprint in Windows'
  **Settings › Accounts › Sign-in options** (the checklist opens that page), then click **Use Windows
  Hello** again.
- If Windows Hello is removed later, PhonyScreen shows the iPhone without it and says so.

## iPhone is locked

"Your iPhone is locked. Unlock it to connect." on the **Couldn't connect** screen means the iPhone turned the
connection down because it's locked. After it restarts, an iPhone accepts no connection from a computer until it
has been unlocked once with its passcode.

- Unlock the iPhone (right after a restart, with the passcode: Face ID and Touch ID work only after that) and leave
  it on the Home Screen.
- PhonyScreen tries again by itself; **Try again** does it right away.
- Still the same with the iPhone unlocked: unplug the cable and plug it in again. If the iPhone asks whether to
  trust this computer, see [Trust this computer](#trust-this-computer).

Still not connecting? In PhonyScreen, Settings › Help › **Report an issue** saves a log to send us ([how](#still-stuck)).

## Damaged files

"PhonyScreen's files are damaged. Run the setup again." means some of PhonyScreen's own files on this PC are missing
or changed, for example after a setup that was stopped halfway, or an antivirus that removed one. Your iPhone and the
Wi-Fi are fine, and trying again wouldn't help, so PhonyScreen doesn't.

- Click **Open download page** ([froglead.com/phonyscreen](https://www.froglead.com/phonyscreen)), download the setup
  and run it. It closes PhonyScreen, puts every file
  back, and keeps your settings and the pairing with your iPhone.
- It comes back after a while: look in your antivirus' history (in Windows Security: Virus & threat protection ›
  Protection history) for files of PhonyScreen it removed.

Still the same? In PhonyScreen, Settings › Help › **Report an issue** saves a log to send us ([how](#still-stuck)).

## Still stuck?

Check the [known issues](https://github.com/froglead-master/PhonyScreen/issues?q=is%3Aissue+is%3Aopen+label%3A%22known+issue%22) first: yours may be there already.

In PhonyScreen, open Settings › Help and click **Report an issue**. It saves the log to your Downloads folder,
without your Windows user name, your PC's name, your iPhone's name and ID or your network addresses. Then **Open the form**
on the card opens the [bug report form](https://github.com/froglead-master/PhonyScreen/issues/new?template=bug_report.yml) on GitHub: attach the zip there. No GitHub account? The card's
email line writes to support@froglead.com instead. If PhonyScreen doesn't start at all, the log is at
`%APPDATA%\PhonyScreen\phonyscreen.log` (each start begins with a `==== PhonyScreen` line).

A report also leaves out which apps you opened, the folders you chose and how many photos are hidden. It can still hold when you
used PhonyScreen, that calls were answered or declined and when, the kinds of notifications ("social", "health"), and a photo's
file name (`IMG_0001.JPG`) when saving or showing it failed. It's a zip with text files: have a look before you share it.
