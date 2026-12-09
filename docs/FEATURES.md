# Feature research

Research for features not built yet. Each section says what is known (from pymobiledevice3's code,
Apple's tools, or a test on the phone) and what still has to be tried.

## Sending a file from the PC to an app on the iPhone (for v0.2, 2026-12-02)

**The wish:** drop a PDF from the laptop on PhonyScreen and send it in WhatsApp on the iPhone,
with no app installed on the iPhone.

**Short answer (tested on the phone, 2026-12-02):** yes, in two steps. PhonyScreen can put the file
on the phone's clipboard as a PDF (no iPhone app needed, up to at least 50 MB), and it pastes into
the **Files** app as a real PDF. From there, WhatsApp's share button sends it. Pasting straight into a
WhatsApp chat does **not** work: WhatsApp's message field doesn't offer Paste for a PDF. The pasted
file is always named "PDF document" (then "PDF document 2"...); the name can't be passed along.

### Routes

| Route | Without an iPhone app | Reaches WhatsApp | Notes |
|---|---|---|---|
| **1. Phone clipboard (pasteboard) with a file type** | Yes | Paste into Files, then share to WhatsApp (pasting in the chat doesn't work) | Recommended. Tested: works up to 50 MB |
| 2. An app's Documents folder over USB/Wi-Fi (`house_arrest`) | Yes, but only apps with file sharing on | Open in Files › On My iPhone › that app, then share | Not for WhatsApp; needs an app like Pages or VLC |
| 3. CoreDevice file service (`appDataContainer`) | No | No | Apple's `devicectl device copy to`; meant for developers' own apps |
| 4. iCloud Drive for Windows | Yes (iCloud on both) | Files › iCloud Drive, then share | Works today without PhonyScreen; seconds to minutes; needs iCloud for Windows |
| 5. AirDrop | – | – | Not possible from Windows (no AWDL) |
| 6. WhatsApp for Windows | – | Directly | Not through the phone at all, but the shortest way for this exact wish |

**1. Pasteboard.** `com.apple.coredevice.pasteboardservice` (the clipboard sync PhonyScreen
already uses) takes a SET with items of any type: `data_item(uti, data)` in pymobiledevice3. Today
PhonyScreen sends text and `public.png`. A PDF would go as `com.adobe.pdf`, and other files by their
type (`public.jpeg`, `org.openxmlformats.wordprocessingml.document`, `public.zip-archive`...). Then
the user pastes it in an app that takes files: in Files, Cmd+V (Ctrl+V in PhonyScreen) in a folder,
or tap and hold an empty spot, then Paste.

**Tested on the owner's iPhone 17 (iOS 27.2), 2026-12-02, over Wi-Fi (in-process tunnel):**

| What | Result |
|---|---|
| SET of a 50 KB PDF as `com.adobe.pdf` | 0.11 s; read back intact (same 49,852 bytes, type `com.adobe.pdf`) |
| SET of a 10 MB PDF | 4.2 s (2.5 MB/s); the reply confirms the exact size |
| SET of a 50 MB PDF | 16 s (3.2 MB/s); the reply confirms the exact size |
| Paste into Files (Cmd+V in a folder) | Works: a real PDF with its thumbnail, named "PDF document"; the 50 MB one appeared within 1 s (the data was already on the phone) |
| Paste into a WhatsApp chat (own "My notes (You)" chat) | Doesn't work: Cmd+V does nothing, and tap and hold offers only AutoFill, no Paste. Nothing was sent |
| A name for the file | Not possible: an extra key on the item (`suggestedName`) makes the service drop the connection. A copy made inside Files carries its name only as a bookmark to the file on the phone (`com.apple.DocumentManager.FINode.File`, an archived file URL), which a PC can't provide |
| Apple Notes, Mail | Not installed on the owner's phone; not tried |

Not measured: USB (the phone wasn't on the cable; the kernel tunnel is likely faster than the
in-process one used here), several files at once (one pasteboard item per file), and other file
types (Word, ZIP...) in Files. The test files were deleted afterwards and the phone's previous
clipboard (a picture) was put back.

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

### Built (2026-12-09): `phonyscreen/dropfile.py`

Dropping files on the window puts them on the phone's clipboard, one pasteboard item per file.
Tested on the owner's iPhone 17 (iOS 27.2) over Wi-Fi, through the window's own drop handling, into a
test folder in Files › On My iPhone (created for the test and deleted afterwards), with Ctrl+V:

| Dropped | Sent as | In Files |
|---|---|---|
| PDF (6 KB) | `com.adobe.pdf` | "PDF document" |
| Word .docx | `org.openxmlformats.wordprocessingml.document` | "Office Open XML word processing document" |
| ZIP | `public.zip-archive` | "Zip archive.zip" |
| JPEG | `public.jpeg` | "JPEG image" |
| .txt (as text) | the text types | a file named "text" |
| Unknown ending as `public.data` or `public.item` | | nothing: the paste is ignored |
| Unknown ending as `public.content` | | a file named "content", no ending (the user renames it) |
| The same as `public.archive` / `public.text` | | "file archive" / "text" |
| PDF + ZIP in one drop (two items) | | both: "PDF document 2", "Zip archive 2.zip" |

Each small file was on the clipboard 0.1-0.3 s after the drop. So unknown types go as
`public.content`, and the note tells the user to rename "content" with its ending. Not tried: other
entries of the type table (Excel, PowerPoint, audio, video...), big files through the new path (the
50 MB test above used the same SET), and a drop from Explorer onto the elevated window
(`winwindow.allow_drops`).

### Suggested design (written before it was built)

- Drop a file on the PhonyScreen window: a PDF or other file goes onto the phone's clipboard as its
  type (pictures as pictures, text files as text, as today). A toast says "On the iPhone's
  clipboard: paste it in Files, then share it to WhatsApp" (pictures can be pasted straight into
  WhatsApp, as today).
- A big file shows progress (about 3 MB/s over Wi-Fi: 50 MB takes ~16 s).
- Optional shortcut after the drop: open Files on the phone (via Search, as in the test; CoreDevice's
  app launcher refused to start system apps), so the user only has to pick a folder and paste.
- Later: "Save to iPhone" for apps with file sharing (route 2), if the owner has one.
