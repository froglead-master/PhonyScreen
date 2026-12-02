# Feature research

Research for features not built yet. Each section says what is known (from pymobiledevice3's code,
Apple's tools, or a test on the phone) and what still has to be tried.

## Sending a file from the PC to an app on the iPhone (for v0.2, 2026-12-02)

**The wish:** drop a PDF from the laptop on PhonyScreen and send it in WhatsApp on the iPhone,
with no app installed on the iPhone.

**Short answer:** most likely yes, through the iPhone's clipboard: PhonyScreen puts the file on the
phone's pasteboard as a PDF, and you paste it where you want it. This needs no iPhone app, and
PhonyScreen already puts pictures there the same way. Two things are unknown until tried on the
phone: whether WhatsApp's chat accepts a pasted PDF (if not, Files or Notes does, and WhatsApp's
share button takes it from there), and what name the pasted file gets. No route writes straight into
WhatsApp.

### Routes

| Route | Without an iPhone app | Reaches WhatsApp | Notes |
|---|---|---|---|
| **1. Phone clipboard (pasteboard) with a file type** | Yes | Paste in the chat, if WhatsApp accepts it; else paste into Files or Notes, then share | Recommended. Same service as today's clipboard sync |
| 2. An app's Documents folder over USB/Wi-Fi (`house_arrest`) | Yes, but only apps with file sharing on | Open in Files › On My iPhone › that app, then share | Not for WhatsApp; needs an app like Pages or VLC |
| 3. CoreDevice file service (`appDataContainer`) | No | No | Apple's `devicectl device copy to`; meant for developers' own apps |
| 4. iCloud Drive for Windows | Yes (iCloud on both) | Files › iCloud Drive, then share | Works today without PhonyScreen; seconds to minutes; needs iCloud for Windows |
| 5. AirDrop | – | – | Not possible from Windows (no AWDL) |
| 6. WhatsApp for Windows | – | Directly | Not through the phone at all, but the shortest way for this exact wish |

**1. Pasteboard.** `com.apple.coredevice.pasteboardservice` (the clipboard sync PhonyScreen
already uses) takes a SET with items of any type: `data_item(uti, data)` in pymobiledevice3. Today
PhonyScreen sends text and `public.png`. A PDF would go as `com.adobe.pdf`, and other files by their
type (`public.jpeg`, `org.openxmlformats.wordprocessingml.document`, `public.zip-archive`...). Then
the user long-presses a text field and taps **Paste**, or presses Ctrl+V in PhonyScreen while a field
has focus (sent to the phone as Cmd+V, as today). Facts already known: the service carries large
data in pieces (HTTP/2 frames sized to the peer's window), and a SET needs no app on the phone. To
try on the phone:
- The size limit: a SET of a 1 MB, 10 MB and 50 MB PDF; how long each takes over USB and Wi-Fi.
- Where a pasted PDF lands: Files (paste into a folder), Notes (as an attachment), Mail (compose),
  WhatsApp (the chat's text field; check what the preview offers before anything is sent).
- The file name: a pasted item may arrive as "Pasted PDF" or similar. Check whether the item's
  metadata can carry a name (iOS's own pasteboard items can have a suggested name; whether this
  service passes one is unknown).
- More than one file at once (one pasteboard item per file).

**2. App Documents (`house_arrest`).** `com.apple.mobile.house_arrest` (pymobiledevice3:
`HouseArrestService`, `apps afc --documents BUNDLE`) opens an app's Documents folder over AFC, but
iOS allows it only for apps that turn on file sharing (`UIFileSharingEnabled`, the apps listed under
Files in Apple Devices). A file placed there shows in Files › On My iPhone › that app, and the share
button sends it to WhatsApp. To check: which apps on the owner's phone allow it (Apple Devices lists
them). Most likely WhatsApp does not.

**3. CoreDevice file service.** `com.apple.coredevice.fileservice` (pymobiledevice3 `FileService`)
has domains `appDataContainer`, `appGroupDataContainer`, `temporary` and `systemCrashLogs`. This is
what `devicectl device copy to` uses, for apps a developer installed for debugging. To check once:
whether it opens WhatsApp's container (almost certainly refused for App Store apps).

**4. iCloud Drive.** With iCloud for Windows, PhonyScreen could copy a dropped file into the iCloud
Drive folder; it appears in Files › iCloud Drive on the phone. Slow and needs iCloud on both sides,
so only a fallback.

### Suggested design (not built)

- Drop a file on the PhonyScreen window: a PDF, picture or other file goes onto the phone's
  pasteboard as its type. A toast says "On the iPhone's clipboard: tap and hold a text field, then
  Paste". Text files keep today's behaviour (their text).
- A big file shows progress, and a file over the limit (found in the test) says so.
- Later: "Save to iPhone" for apps with file sharing (route 2), if the owner has one.

### Test plan (safe actions, owner's OK first)

1. Put a small PDF on the phone's pasteboard with the existing `PasteboardMonitor` plus a
   `com.adobe.pdf` item, and read the pasteboard back to confirm the type and size.
2. Paste into Notes (a new note, deleted after), into Files (a new folder), and into Mail compose
   (cancelled, not sent).
3. WhatsApp: paste into the owner's own chat ("Message yourself") and look at the preview; send
   only if the owner says so.
4. Repeat with 10 MB and 50 MB PDFs, over USB and Wi-Fi; note times and failures.
