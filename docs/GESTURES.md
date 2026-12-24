# Gestures: making PhonyScreen feel like a finger on the iPhone

Research and measurements behind PhonyScreen's input model (`phonyscreen/touch.py`), December 2026.
"Measured" means measured on the owner's iPhone 17 (iOS 27.2.1) with the closed-loop driver
(`phonyscreen/devdrive.py`, see the end). The driver injects synthetic input into the real window
loop and reads the phone's response from the video. Pixel figures are for a 254 × 552 px picture
(1.58 pt per px); "pt" are iOS points (the iPhone 17 screen is 402 × 874 pt).

## 1. How iOS turns touches into gestures

### What we send
PhonyScreen injects touches into the phone's `mainTouchscreen` HID surface (CoreDevice
`universalhidservice`, surface 257): 58-byte reports with up to five contacts, coordinates
0..65535, plus a 48-bit timestamp. The phone treats them like its own digitizer.

**A finger is never number 0 while another number is free** (2026-12-24, iPhone 17, iOS 27.3, #371). Each of the
report's five places has a number (0..4) and a position; empty ones are all zeros. With our finger as number 0, a Home
Screen icon followed the finger, but iOS made room for it half way to the top left corner. Taps, scrolling and long
presses were right. The owner dragged the same icon with the report changed in one thing at a time:

| Our finger | Empty places | The icon's place |
|---|---|---|
| 0 | 0, at (0, 0) (as until then) | half way |
| 2, as Xcode sends it | 0, at (0, 0) | right |
| 0 | 1 to 4, at (0, 0) | half way |
| 0 | 0, at the finger's position | right |
| a real finger | | right |

So iOS mixes finger 0 with the empty places' (0, 0) in that drag; why only there isn't known. `touch.NUMBERS` gives a
finger 2, 3, 4, 1 and only then 0. Nothing else in the report changed.

### Timing: iOS times touches by when they arrive
- **The report timestamp is ignored for velocity.** Sending every sample with the same timestamp,
  or with timestamps spaced 0.75–2× the real spacing, gave the same momentum as correct ones
  (measured). Timestamps in the phone's own clock (24 MHz mach ticks, read through DVT
  `machTimeInfo`) didn't reliably change anything either. Velocity comes from arrival time.
- **So bunching kills flicks.** pymobiledevice3 leaves Nagle's algorithm on (the default for TCP
  sockets, [RFC 1122 §4.2.3.4](https://www.rfc-editor.org/rfc/rfc1122#page-98),
  [TCP_NODELAY](https://learn.microsoft.com/en-us/windows/win32/winsock/ipproto-tcp-socket-options)):
  a small report waits for the ACK of the previous one, so samples arrive in clumps. Measured
  before the fix: the same 300 px/s flick coasted 0–170 px at random, and a 100 ms click arrived as
  an 18 ms tap that alert buttons ignore. With TCP_NODELAY, every 300 px/s flick coasted 151–202 px,
  in both directions.
- **Identical positions are ignored.** A finger held perfectly still before lifting still flicked
  the content (coast 206–281 px after a 50–200 ms hold). With a 0.3 px back-and-forth tremor
  during the hold, the flick died after ~100 ms, as with a real finger (coast 0) (measured). Real
  fingers are never perfectly still; synthetic ones must not be either.

### Scrolling (UIScrollView)
- **Slop and recognition.** A pan starts only after the finger moved ~10 pt
  ([UIPanGestureRecognizer](https://developer.apple.com/documentation/uikit/uipangesturerecognizer)
  gives no number; a developer saw first deltas of
  [10–30 px](https://developer.apple.com/forums/thread/670167)). Measured: slow drags move the
  content by finger − 7 px (≈ 11 pt). Motion before recognition is lost, and recognition comes a
  little after the slop, so fast-starting drags lose more: a 52 px drag over 150 ms moved the
  content 31 px, an ease-out 52 px glide only 15–30 px. A gentle 1.3–2 slop move over 24 ms plus
  16 ms of rest, then the glide: exactly 52 px.
- **Tracking.** After recognition, content follows the finger 1:1 (measured 33–34 px for a 40 px
  drag, 70–72 px for 80 px).
- **Momentum.** On lift, the scroll view keeps the finger's velocity and decays it exponentially:
  `decelerationRate` normal = 0.998 per ms, so the coast distance ≈ v · 0.998 / (1 − 0.998) / 1000
  ≈ 0.5 s × v ([UIScrollView mechanics](https://medium.com/@esskeetit/scrolling-mechanics-of-uiscrollview-142adee1142c),
  [projection](https://medium.com/ios-os-x-development/gestures-in-fluid-interfaces-on-intent-and-projection-36d158db7395),
  Apple's WWDC18 "Designing Fluid Interfaces"). Measured coast vs. release speed:

  | finger speed | 190 pt/s | 253 pt/s | 317 pt/s | 380 pt/s | 475 pt/s | 633 pt/s | 871 pt/s |
  |---|---|---|---|---|---|---|---|
  | coast (px) | 0 | 0–66 | 105–143 | 88–93 | 125–143 | 176–180 | 199–263 |

  Below ~250 pt/s there is no momentum. Above it, the coast grows with speed, close to the 0.5 s × v
  model.

### Paging, edges, long press, pinch
- **Page flips** (Home Screen pages, paging scroll views) go by distance or velocity: a slow drag
  of 30 % of the width that ends in a hold snaps back; a 50 px flick at 500 px/s flips (measured).
- **Back swipe.** A rightward swipe went Back even when it started 40 pt from the left edge
  (measured, Settings), so on iOS 27 a horizontal drag anywhere in a navigation stack can go Back.
  Drags of 30° or steeper from horizontal never did. Horizontal motion is the risk, not the edge.
- **Home and App Switcher.** iOS doesn't act on injected swipes up from the bottom edge (found
  earlier, see CLAUDE.md), so PhonyScreen recognises them and presses the Home button: once for
  Home, twice 150 ms apart for the App Switcher.
- **Long press.** UIKit's long-press recognizer fires after `minimumPressDuration` (default
  0.5 s) if the finger moves less than `allowableMovement` (10 pt)
  ([UILongPressGestureRecognizer](https://developer.apple.com/documentation/uikit/uilongpressgesturerecognizer)).
  A held click is a held finger; the rest tremor (~0.5 pt) is far inside the allowance.
- **Pinch.** Two contacts; the zoom follows the ratio of their distances and the pan follows their
  midpoint. Measured: a touchpad pinch out zoomed Safari in, pinch in zoomed back out.

## 2. Other mirroring tools

- **Apple iPhone Mirroring (macOS)**: a trackpad or Magic Mouse swipe scrolls freely in any
  direction; a plain mouse wheel scrolls vertically and click-drag scrolls sideways (Shift + scroll
  too). Home is a click on the bar at the bottom or ⌘1, the App Switcher ⌘2, Spotlight ⌘3. Swiping
  up doesn't go Home ([Apple](https://support.apple.com/120421),
  [Mac User Guide](https://support.apple.com/en-au/guide/mac-help/mchl444d53a6),
  [MacMost](https://macmost.com/how-to-use-iphone-mirroring-with-your-mac.html)). It feels native
  because Apple can feed the phone real scroll events with the Mac's own momentum. Our closest
  route, the pointer surface 1281, is unexplored (CLAUDE.md), so we synthesise finger touches.
- **scrcpy (Android)**: mouse clicks and drags become touches. The wheel is injected as
  `ACTION_SCROLL`, documented as "a physical mouse wheel… not a finger swipe gesture", so some apps
  scroll at odd speeds. An optional HID mode presents a real mouse
  ([mouse.md](https://github.com/Genymobile/scrcpy/blob/master/doc/mouse.md),
  [scroll message](https://docs.tangoapp.dev/scrcpy/control/scroll)).
- **Windows Phone Link (Android apps)**: the wheel scrolls vertically, right-click goes back,
  click-and-hold is a long press. Some apps need a touchscreen PC
  ([Microsoft](https://support.microsoft.com/en-US/Windows/Apps/mobileapps/use-apps-from-your-android-device-on-your-pc)).

What they share: direct manipulation where possible (drag = finger), the platform's own momentum,
and shortcuts or buttons for system gestures that a pointer can't do well. iOS has no wheel-event
path open to us, so wheel and touchpad scrolling must be good finger synthesis.

## 3. Windows input: which source is closest to the finger

- **Precision touchpad as wheel events.** Windows turns two-finger scrolling into fractional
  `WM_MOUSEWHEEL` / `WM_MOUSEHWHEEL` deltas ([high-resolution wheel](https://msdn.microsoft.com/en-us/library/dn613935(v=vs.85))),
  and after the fingers lift it keeps sending its own inertia. From the owner's touchpad
  (2026-11-24, raw contacts and wheel recorded together): 0.58 wheel units (1 unit = 120 delta) per
  mm of finger travel; after a fast lift, wheel events for up to 550 ms carrying 2–4× the distance
  the fingers moved. The wheel stream can't tell when the fingers left or how fast they were going.
  Fed to the phone as a drag, Windows' inertia became a slow drag with a zero-speed release, so
  iOS's own momentum never happened. That was the old "clunky" feel.
- **Direct Manipulation** gives apps touchpad panning with Windows' inertia
  ([Direct Manipulation](https://learn.microsoft.com/en-us/windows/win32/directmanipulation/direct-manipulation-portal),
  used e.g. by [Blender](https://developer.blender.org/rBe58b18888c0e)). It's Windows' physics,
  not iOS's.
- **Raw touchpad contacts** (Raw Input on the HID digitizer collection,
  [Precision Touchpad collection](https://learn.microsoft.com/en-us/windows-hardware/design/component-guidelines/touchpad-windows-precision-touchpad-collection),
  [protocol](https://learn.microsoft.com/en-us/windows-hardware/design/component-guidelines/touchpad-protocol-implementation)):
  every finger's position in mm at the touchpad's report rate (125 Hz on the owner's 120 × 80 mm
  pad), with lift known exactly. Only the first `contact count` slots of a report are this frame's;
  hybrid pads spread a frame over several reports. **This is the most faithful source**: it is
  what the fingers did. PhonyScreen uses it when available and falls back to wheel events.
- **Touchscreen**: WM_POINTER touch input, delivered by SDL as FINGER events with real positions;
  1:1 by nature. (Mouse-in-pointer is off by default for desktop apps,
  [EnableMouseInPointer](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-enablemouseinpointer).)
- **Mouse wheel**: notches of ±1.0 (120 delta). High-resolution wheels and touchpads without raw
  access send fractions.

## 4. The input model (phonyscreen/touch.py)

**Touch pump** (on the phone connection's loop): every virtual finger is played like a digitizer
would report it, one report every 8 ms with all fingers in it. Each sample is played 12 ms after
it happened (time to interpolate); bunched input is spread back out with its own spacing, then
caught up at most 25 % faster. A finger whose position hasn't changed for 30 ms gets a ±40/65535
(~0.5 pt) tremor. A tap keeps its real length.

| Input | Becomes |
|---|---|
| Touchscreen | 1:1 fingers with real timing; a lone finger near an edge snaps to it; frame presses become edge swipes; swipe up from the bottom = Home, swipe up and hold = App Switcher |
| Pointer | click = tap, drag = finger drag, hold = long press, drag from the frame = edge gesture; same Home / App Switcher rules; right-click = touch and hold (at least `LONG_PRESS` 0.6 s; or Home: a setting), middle click = lock (a setting, off) |
| Touchpad, raw contacts | Two fingers moving = one finger dragging at the pointer, at a fixed gain (a stroke over the whole touchpad height ≈ one phone screen, times "Scroll speed"), axis-locked within 25° (no sideways drift, so no accidental Back), lifted when the fingers lift, at their speed: iOS momentum and page flips happen as with a finger. Fingers spreading or pinching first (2 mm before the centroid moves 1.2 mm) = two-finger pinch. Swipe up with the pointer in the Home zone (the bottom frame plus the bottom 8 % of the screen) = a system gesture (no touches): decided when the fingers lift, Home, or App Switcher if they rested first (under 20 mm/s smoothed over 150 ms, for 0.3 s; the touchpad keeps reporting resting fingers every 8 ms). Sideways or downward in the screen part of the zone still scrolls. Resting fingers, three fingers, or the pointer elsewhere send nothing. Windows' wheel events are ignored while the fingers are down and 1.2 s after (its inertia). |
| Mouse wheel | each notch glides 10 % of the screen height (× "Scroll speed") in 150 ms (ease-out); notches in a row keep one finger down; out of room it grips again at the far side, 150 pt in from the edge (clear of the app's bars, which don't scroll the list), and goes on with the distance left; more than 0.7 s behind (a free-spinning wheel), more notches add nothing; the finger rests 0.2 s, then lifts: no fling. Shift + wheel scrolls sideways |
| Touchpad, wheel only | one finger following the wheel deltas, lifted 0.12 s after they stop (Windows' inertia included) |
| Ctrl + wheel (pinch without raw contacts) | two-finger pinch |

**Scroll strokes** (touchpad, wheel) share three rules. They *engage*: down, 1.5 slops over
24 ms, 16 ms rest, then the real motion; touchpad motion is played that much later with its own
timing, so even a flick shorter than the engage keeps its speed. They start where they have room
(at the pointer, pushed back along the axis until 60 % of the screen lies ahead). They *re-grip*
at the edge: rest 0.1 s, lift, grip again on the far side.

## 5. Results (closed loop, iPhone 17, iOS 27.2.1)

| Check | Result |
|---|---|
| Pointer slow drag 40 / 80 px | content 33–34 / 70–72 px (finger − iOS slop) |
| Pointer flick 40 px at 350 px/s | coasts (181–223 px total) |
| Pointer flick, then hold 150 ms, then release | no coast (24–30 px) |
| Wheel, 1 / 3 notches (target 52 / 157 px) | 44–58 / 159–174 px, no fling |
| Touchpad 8 mm slowly, rest, lift (fingers 52 px) | 45–58 px, no coast |
| Touchpad 8 mm flick at 300 mm/s | coasts (194–290 px) |
| Touchpad flick, then rest 150 ms | no coast (23–58 px) |
| Home Screen: pointer flick / touchpad flick | page flips; a slow 30 % drag that ends in a hold snaps back |
| Swipe up from the bottom frame / and hold | Home / App Switcher (pointer, finger and two touchpad fingers; holds with ~5 px / 0.8 mm drift and jitter, measured 2026-12-01). No touch reports reach the phone and a scrollable page doesn't move (a drag started on the screen moved it ~100 px) |
| Touchpad pinch out / in (Safari) | zooms in / out |
| Rotated view (rotate button) | drags map onto the phone's axes |
| Input → first moving frame on the PC | **98 ms median** (84–143 ms; ~300 ms before the Nagle fix), plus ~5 ms decode and draw |

Latency was measured over pymobiledevice3's in-process tunnel (`--userspace`, no admin rights). The
normal app uses the kernel tunnel, which should be no slower. The figure includes iOS's own pan
recognition and the pump's 12 ms play delay.

Not verified on hardware: a real touchscreen laptop (only synthetic FINGER events), and real fingers
on the touchpad with the new path (synthetic raw contacts went through the real code; the owner's
recorded traces are in the tests).

## 6. Reproducing: the closed-loop driver

`python phonyscreen.py devdrive SCRIPT.py --userspace [--height N]` runs the viewer in gesture-lab
mode and calls `run(d)` from SCRIPT on another thread. `d` feeds pointer, wheel, finger and raw
touchpad events into the window loop (`mouse_down/move/up`, `wheel`, `finger`, `pad`), reads the
touches sent and the content motion per frame (`mark`, `since_mark`, `content`, `wait_still`), and
can `launch` apps and take `screenshot`s for the developer (keep them out of the repo). Pointer
calls take picture pixels (they convert with `win()` themselves). Use
`SDL_VIDEODRIVER=dummy` (no window) and `PHONYSCREEN_NO_RAW_TOUCHPAD=1` (ignore the real touchpad
while you test). The video estimator underestimates fast motion (blocky frames, repeating text
lines), so measure distances by matching a band of the still frames before and after, as the
numbers above were.
