# PhonyScreen first-run test: brief for testers

Thank you for helping. This takes about 30 minutes.

## What this is

PhonyScreen is a free, open-source Windows app that shows your iPhone in a window on your PC, so you can click and
type on it. It is an early preview. We want to see how the first installation goes for someone who has never used it.

**We are testing the app and its instructions, not you.** If something is confusing, that is the app's fault, and
exactly what we need to find.

## What you need

- A Windows 10 or 11 PC where you can install software (you will be asked for administrator rights)
- An iPhone on iOS 27 or later, and its USB cable
- About 30 minutes without interruptions

## What will change on your devices

You decide at every step whether to go on. Stopping is a useful result, not a failure.

- **On the PC:** PhonyScreen is installed, with a small background service and a Windows Firewall rule. It may also
  ask you to install Apple's free "Apple Devices" app.
- **On the iPhone:** nothing is installed. You will be asked to trust the PC, and to turn on an iPhone setting that
  restarts the phone once.

Everything can be undone afterwards; see "Undoing it" below.

## Before we start

- Your iPhone's screen will be visible on the PC, and I will be watching. Close anything private first.
- Turn on Do Not Disturb or a Focus on the iPhone, so message previews don't appear.
- I take notes on what happens. I don't record the screen or sound unless you agree first, and nothing with your
  name is published.

## Your task

1. Start at this page: <https://github.com/froglead-master/PhonyScreen>
2. Get PhonyScreen onto your PC and get your iPhone's screen to show in its window.
3. Do it the way you would if you were alone at home. Read as much or as little as you normally would.
4. **Say out loud what you are thinking**: what you expect, what surprises you, what you are looking for.

I won't help or explain while you work, even if you ask. That feels unfriendly, but it is how we find the places
where people get stuck. If you would give up at some point, say so. That is the most valuable thing you can tell us.

## Once the iPhone shows

I'll ask you to try five small things:

1. Open any app on the iPhone from the PC.
2. Type a few words somewhere harmless (the search field is fine).
3. Scroll a page.
4. Go back to the Home Screen.
5. Hide PhonyScreen, then bring it back.

Then a few short questions, and we're done.

## Undoing it

- **Remove PhonyScreen:** Windows Settings › Apps › Installed apps › PhonyScreen › Uninstall. The Apple Devices app
  can be removed the same way.
- **Turn the iPhone setting back off:** iPhone Settings › Privacy & Security › Developer Mode › off. PhonyScreen
  stops working while it is off.
- **Withdraw the PC's trust (optional):** iPhone Settings › General › Transfer or Reset iPhone › Reset › Reset
  Location & Privacy. This withdraws trust from every computer and resets location and privacy prompts for all
  apps, so only do it if you want this PC's trust gone.
- **If you paired Bluetooth during setup:** remove the iPhone under Windows Settings › Bluetooth & devices, and
  forget the PC under iPhone Settings › Bluetooth.

Questions afterwards: ask the person who ran your test, or open an issue at
<https://github.com/froglead-master/PhonyScreen/issues>.
