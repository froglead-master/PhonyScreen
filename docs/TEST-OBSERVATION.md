# PhonyScreen first-run test: observer's guide and sheet

For the person running the test. One copy of the sheet per tester. The tester gets [TESTER-BRIEF.md](TESTER-BRIEF.md).
Filled-in sheets stay out of the repository (they describe people and their devices); only the tally and what was
decided go into docs/ROADMAP.md.

The stages follow the setup checklist as of 0.7.2 (`phonyscreen/setupwin.py`). If its steps change, update the
sheet to match.

## What this test answers

1. Where do people stop, hesitate or need help between the GitHub page and the first picture?
2. Does the SmartScreen warning stop them? This decides code signing (R1).
3. Do they understand and accept Developer Mode?
4. Does it work on devices the owner's setup doesn't cover?

## Who to ask

Five people who have never seen PhonyScreen. Between them, cover as many of these as possible:

- an Intel or AMD PC (the owner's is Windows on Arm)
- Windows 10
- display scaling at 125 % or 150 %
- a second monitor
- an iPhone of a different size or shape from the owner's
- at least two people who are not developers

## Rules for the observer

- **Don't help, explain or point.** Not even "it's the other button".
- If they ask what to do: "What would you do if I weren't here?"
- If they go quiet: "What are you thinking?" Nothing more.
- **Step in only** when they have been stuck for three minutes, or are about to do something that could harm their
  devices or data. Give the smallest hint that gets them moving, and mark it as help on the sheet.
- If they want to stop, let them. Write down where and why, in their words.
- Don't defend the app. Don't promise fixes.
- Write what they **do** and **say**, not what you think they meant.

## Definitions

- **Hesitated:** paused 10 seconds or more, re-read something, or went back.
- **Stopped:** would not go on without help, or said they would give up here.
- **Helped:** you said or did anything that moved them forward.

---

## Sheet

**Tester code:** ______ **Date:** ______ **PhonyScreen version:** ______

| | |
| --- | --- |
| PC make and model | |
| Processor (Intel / AMD / Arm) | |
| Windows version | |
| Display scaling, number of monitors | |
| iPhone model and iOS version | |
| How technical (1 = avoids settings, 2 = comfortable, 3 = developer) | |
| Has used Apple's iPhone Mirroring or Phone Link before | |
| Agreed to recording (yes / no) | |

**Start time:** ______

### Stages

Write the clock time when each stage is reached. Leave a stage blank if it didn't come up.

| # | Stage | Time | Hesitated | Stopped | Helped | What they did and said |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | GitHub page: says in their own words what PhonyScreen is | | | | | |
| 2 | Finds the download | | | | | |
| 3 | Picks a file (note which: setup or zip, x64 or Arm64; right for their PC?) | | | | | |
| 4 | Browser or Windows download warning | | | | | |
| 5 | SmartScreen "Windows protected your PC" | | | | | |
| 6 | Administrator prompt and installer | | | | | |
| 7 | First start: "Before you start" page (do they read it?) | | | | | |
| 8 | Apple Devices app | | | | | |
| 9 | iPhone connected by cable | | | | | |
| 10 | "Trust This Computer?" on the iPhone | | | | | |
| 11 | Developer Mode: finds the setting | | | | | |
| 12 | Developer Mode: restart, then confirms it on the iPhone | | | | | |
| 13 | "Preparing the iPhone" | | | | | |
| 14 | Wi-Fi access | | | | | |
| 15 | Optional steps offered (notifications, Windows Hello): taken or skipped? | | | | | |
| 16 | **First picture of the iPhone** | | | | | |
| 17 | Locked iPhone: wakes it and enters the passcode | | | | | |

**Time from start to first picture:** ______ min **Number of times helped:** ______

**Reached the first picture:** yes / no. If no, stopped at stage ______ because: 

### Tasks after the first picture

| # | Task | Done alone | Seconds | What they tried first |
| --- | --- | --- | --- | --- |
| 1 | Open any app | | | |
| 2 | Type a few words | | | |
| 3 | Scroll a page | | | |
| 4 | Go to the Home Screen | | | |
| 5 | Hide PhonyScreen and bring it back | | | |

### Things to watch for (tick if seen)

- [ ] Did not notice the bar above the phone
- [ ] Right-clicked expecting a menu
- [ ] Tried to resize the window by dragging an edge or corner
- [ ] Looked at the iPhone instead of the PC to do something
- [ ] Surprised that the iPhone's own screen stays on and unlocked
- [ ] Unsure whether Developer Mode is safe, or asked what it does
- [ ] Anything blurry, cut off or misplaced on their screen (note scaling and monitor)
- [ ] An error message they could not act on (copy its words)

### Closing questions

1. What did you expect to happen that didn't?
2. Was there a moment you would have given up if you were alone? Where?
3. Will you leave Developer Mode on? Why, or why not?
4. Would you use this again? For what?
5. If you could change one thing, what would it be?

### Their words

Up to three things they said, word for word:

---

## After all five

### Tally

Count testers per stage.

| Stage | Hesitated | Stopped | Helped |
| --- | --- | --- | --- |
| 3 Picks a file | | | |
| 5 SmartScreen | | | |
| 11–12 Developer Mode | | | |
| Every other stage with one or more marks | | | |

**First picture reached:** ___ of 5. **Median time to first picture:** ___ min.

### Reading the result

- **SmartScreen (stage 5):** two or more of five stopped or needed help: sign the installer. None or one: the
  decision to wait stands.
- **Any stage where two or more stopped:** fix before anything else, including new features.
- **Any stage where three or more hesitated:** the wording or the picture at that step needs work.
- **A problem seen on only one device:** note the device; it may be a scaling, monitor or processor issue, not a
  design one.
- Five testers find the common problems, not the rare ones. Treat the counts as direction, not as measurements.
