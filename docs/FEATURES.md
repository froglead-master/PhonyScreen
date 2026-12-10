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

## The iPhone's photos on Windows (v0.3, 2026-12-10): `phonyscreen/photos.py`

The camera roll is plain files in the phone's media folder: AFC (`com.apple.afc.shim.remote`) over the
same RSD tunnel as the video, no extra connection or pairing. `/DCIM/1xxAPPLE/` holds the originals as
the Photos app keeps them on the phone; `/PhotoData` holds the library database, thumbnails and edits
(`Mutations`), which we don't read. Measured on the owner's iPhone 17 (iOS 27.2.1, in-process USB
tunnel), counts only, no names:

- 22 folders, 3,422 items from ~6,200 files: 2,813 JPG (the phone shoots "Most Compatible"), 210 HEIC,
  69 PNG (screenshots), 302 MOV + 28 MP4; 2,736 Live Photos (picture + MOV of the same name: shown
  once); no `IMG_E` edits (iOS keeps edits in `PhotoData/Mutations`, so the panel shows originals).
  75.8 GB. Photos kept only in iCloud aren't in DCIM.
- Listing: one `stat` per file. 64 requests in flight, folders newest first, each shown as it comes:
  the first items after 1.9 s, all after 8.5 s (12 s with 24 in flight and no early display); a rescan
  asks only about new files (0.6 s).
- Each request is a round trip: thumbnails keep the file open (an open / read / close per read made a
  MOV's thumbnail 3.4 s; 1.4 s with one handle) and a HEIC grid's tiles are read in one go. Per item:
  JPG 0.3-0.5 s (the Exif thumbnail from the first 256 KB), PNG 0.1-0.5 s (whole file), HEIC 0.2-0.6 s
  (its HEVC thumbnail; some have none: the full picture, one read), MP4 0.2-0.3 s, MOV ~1.4 s (moov at
  the end of 70-130 MB files). HEIC -> JPG 0.5-0.8 s. Four workers.
- Out to Windows: a drag offers virtual files (`dragout.py`: FileGroupDescriptorW + FileContents
  IStreams, IDataObjectAsyncCapability), so Explorer copies straight from the phone on its own thread
  with its own progress. Phone-tested: a PNG dropped into an Explorer folder, byte-identical, keeping the
  time it was taken; Save to Pictures › iPhone with two items. Not yet tried: a drag from the
  installed (admin) window into Explorer, which runs without admin.
- Phone tests use `PHONYSCREEN_PHOTOS_SINCE=<unix time>`: only items taken after it are listed, so a
  test sees only the iPhone screenshots it took itself (F10), never the owner's photos.

### Deleting photos on the iPhone (tried 2026-12-10, not built)

The owner asked for Delete in the Photos panel, but only if it works over Wi-Fi. Tried on two test screenshots
(F10), never on the owner's photos:

- **Windows' iPhone channel (MTP / PTP, USB only)**: the phone shows up as the portable device "Apple iPhone"
  (folders by month, e.g. `202612_a`). Deleting a file there (IFileOperation on the shell item, no dialog) deleted
  it cleanly: gone from Photos with nothing broken, and **not** in Recently Deleted (permanent). Needs USB and an
  unlocked phone; there is no such channel over Wi-Fi.
- **Removing the file from `/DCIM` over AFC (works over Wi-Fi)**: the file is gone, but Photos still shows the
  photo (from its own thumbnails / database), now with no original behind it. Unsafe: never delete camera-roll
  files over AFC.

So the panel has no Delete (owner, 2026-12-10: skip it if it doesn't work over Wi-Fi). If it ever comes back:
USB only, through the portable device, with a confirmation that says it's permanent.

### Hidden and recently deleted photos (2026-12-10)

The owner asked whether the panel shows hidden photos: it did. iOS keeps the files of the Hidden album and of
Recently Deleted in /DCIM like any other; only the library's database (`/PhotoData/Photos.sqlite`, 209 MB on the
owner's phone, plus a 7.5 MB write-ahead log) says so. `photosdb.py` reads, straight from the phone and only in
memory, the database header, the schema and the pages of the `ZASSET` table (916 pages), with newer pages taken
from the log (a photo hidden a minute ago is only there): ~3-4 s over Wi-Fi the first time, ~2.7 s again (the
log and changed pages only). Counts only on the owner's phone: 154 hidden, 55 recently deleted, and 3 video files
that aren't in the library at all. Leaving those out, the panel shows 3,203 items: the same number as the Photos
app's library. Nothing shows before the flags are known (first items ~5.5 s over Wi-Fi instead of ~2 s); if the
database can't be read, the panel says hidden photos may show. Checked against sqlite3 on databases made in the
tests (interior pages, overflow pages, changes still in the log).
