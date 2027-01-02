# Releasing PhonyScreen

## Publishing a release

1. Set the version in `phonyscreen/__init__.py` (`__version__ = "0.1.1"`), merge to `main`.
   - **Before that, the ignored advisories** (owner 2026-12-22): for every `--ignore-vuln` in
     `.github/workflows/security.yml`, check whether a fixed version is out (`pip index versions PACKAGE`, the
     advisory's page). If it is, take it into the lock (`tools/lock_requirements.py`) and drop the ignore, in its own
     PR before the version bump. Nothing else says so: an ignored advisory keeps pip-audit green. The same PR takes the
     flaw out of SECURITY.md's "Known flaws in the parts we use"; a new ignore goes in there.
   - **The hand pass**, then: install that `main` build and go through [the checklist below](#the-hand-pass-before-a-tag),
     and write its result into the version-bump PR. No tag without it.
2. Tag it: `git tag v0.1.1` then `git push origin v0.1.1`. Then approve the run's `release` job on GitHub
   (Actions › the run › Review deployments): nothing is signed or published before that.
   - **0.9.2: two steps of that job run for the first time** (owner 2027-01-02): "Keep the signed files" with its upload, and
     "Attach to release" with the new `action-gh-release` 3.1.1. Once the owner has approved the job, Claude watches both and tells
     them the result of each: is the artifact `signed-release-1` there with all 12 files, and is the release public with all 12
     ([how to look](#if-the-publish-step-fails))? Take this note out after 0.9.2.
3. The **Build Windows app** workflow builds the zip and the setup (`installer/PhonyScreen.iss`, Inno
   Setup on the runner; a silent install, start and uninstall are smoke-tested), checks that the tag
   matches `__version__`, signs them (`tools/sign_release.py`, in its `release` job, once the x64 and the
   Arm64 builds have passed) and attaches them to the GitHub Release: `PhonyScreen-windows.zip`,
   `PhonyScreen-Setup.exe` and their Arm64 twins (`-arm64`), each with its `.minisig` (the signature)
   and `.sha256`. If the signing key is missing or wrong, the workflow fails and nothing is
   published. A zip copy updates from the zip, and its "Install PhonyScreen" downloads the setup;
   an installed copy (v0.4 and later: its window runs without admin rights) updates by running the
   setup. Keep publishing both: v0.3 and older only know the zip.
   The Arm64 files (since 2026-12-11) are built by a second job on GitHub's Arm runner
   (`windows-arm64`): `PhonyScreen-windows-arm64.zip` and `PhonyScreen-Setup-arm64.exe`. An Arm64 PC
   updates to those (`updater.release_from_json`; a release without them: the x64 files, which run
   emulated); an x64 PC never takes them. Each signature names its own file, and the updater checks the
   file under the name it chose. Keep the x64 names as they are: every older version looks for them.
   If its last step fails: [If the publish step fails](#if-the-publish-step-fails).
4. Edit the release notes on GitHub if you like. The first lines appear in the in-app update
   notice.
   - **Set the title to `PhonyScreen X.Y.Z`** (`gh release edit vX.Y.Z --title "PhonyScreen X.Y.Z"`): the workflow
     names the release after its tag (`v0.8.2`), and every release before it is titled this way (docs/GITHUB.md;
     0.8.2 went out as "v0.8.2" until the owner noticed, 2026-12-22).
   - **Before each edit of a published release's notes, read the live notes first** (`gh release view vX.Y.Z --json
     body`) and compare them with what you're about to send. If they differ, someone edited them on GitHub: work
     that edit into yours, or ask, before replacing anything. `gh release edit --notes-file` replaces the whole text.
     The 0.7.5 notes were updated first and checked after (nothing was lost); check first, every time.

5. **Known issues, in step with the release** (owner 2026-12-21, every release): the
   [`known issue`](https://github.com/froglead-master/PhonyScreen/issues?q=is%3Aopen+label%3A%22known+issue%22) issues
   and open requests are what users check before reporting.
   **A version only once the fix is merged** (owner 2027-01-02): known issues, comments and release notes name the version
   a fix comes in only when it's in `main`. Until then they say "a later version". (#305 promised big files in pieces
   for 0.9.2, and then that moved.)
   1. **Before the tag:** list the open known issues (and requests) this release fixes, and give the release notes a
      **Fixed known issues** section linking each. None fixed: no section, and the version-bump PR says so.
   2. **In the version-bump PR,** for the owner to read: one comment per fixed issue: "Fixed in X.Y.Z: update from
      Settings › About › Check for updates", and the release's link.
   3. **After the release is published:** post those comments and close those issues.
   4. **Problems found during the release that users can hit** (in the hand pass, in measuring, in the logs): open a
      known issue for each, written like the others (what you see, when, why, meanwhile, how to help), drafts shown
      to the owner first.

PhonyScreen checks `https://api.github.com/repos/froglead-master/PhonyScreen/releases/latest`
about once a day (Settings › About). It ignores drafts, pre-releases and releases without a
`.minisig`.

### If the publish step fails

The `release` job's last step, "Attach to release", publishes with `softprops/action-gh-release`. Its new version
([#403](https://github.com/froglead-master/PhonyScreen/pull/403), 3.0.5 to 3.1.1) runs for the first time when **0.9.2** is
released: no pull request and no push to `main` runs that step. If it fails (owner 2027-01-02):

**Three rules.** Claude only looks, and shows the owner the state, before anything is done. Nothing is uploaded, changed,
deleted or published without the owner's yes. Nothing is built again and the tag isn't moved: no "Re-run all jobs", no new
tag, no `tools/sign_release.py` by hand. "Re-run failed jobs" for the `release` job alone is allowed (owner 2027-01-02): it signs
the same four files of the same run, with the same result, and waits for the owner's approval again.

The job keeps the 12 signed files for 7 days before it publishes, as the run's artifact `signed-release-N` (N = the attempt).

**1. Look** (this changes nothing):

- What the step said: `gh run view RUN_ID --repo froglead-master/PhonyScreen --log-failed`.
- Is there a release or a draft for the tag, and which files does it have? There can be two entries, or none:

  ```powershell
  gh api "repos/froglead-master/PhonyScreen/releases?per_page=10" --jq '.[] | select(.tag_name == \"vX.Y.Z\") | \"id \(.id), draft \(.draft), \(.assets | length) files\", (.assets[] | \"  \(.name) \(.state) \(.size) \(.digest)\")'
  ```

  Complete = 12 files, each `uploaded`: `PhonyScreen-windows.zip`, `PhonyScreen-Setup.exe`, `PhonyScreen-windows-arm64.zip`
  and `PhonyScreen-Setup-arm64.exe`, each with its `.minisig` and its `.sha256`. Any other state is a broken upload.
- Can the public see it? Asked without signing in: 404 = no (none, or a draft), 200 = yes.

  ```powershell
  curl.exe -s -o NUL -w "%{http_code}" https://api.github.com/repos/froglead-master/PhonyScreen/releases/tags/vX.Y.Z
  ```

- Are the files this run's own? Download the 12 files the run kept (they come in a folder `attempt-N`) and what the release
  has, each into a new, empty folder:

  ```powershell
  gh run download RUN_ID --repo froglead-master/PhonyScreen --name signed-release-1 --dir run-files
  ```

  ```powershell
  gh release download vX.Y.Z --repo froglead-master/PhonyScreen --dir release-files
  ```

  Each file the release has is the same in both folders (`Get-FileHash`), each of the four builds has the SHA-256 in its
  `.sha256`, and the signatures of the kept files are good. From the project folder, on the tag's commit, once per file:

  ```powershell
  .venv\Scripts\python -c "import sys, pathlib; from phonyscreen import updater; p = pathlib.Path(sys.argv[1]); updater.verify_release(p.read_bytes(), pathlib.Path(sys.argv[1] + '.minisig').read_text(), sys.argv[2], file=p.name); print('signature ok', p.name)" run-files\attempt-1\PhonyScreen-Setup-arm64.exe X.Y.Z
  ```

**2. Show the owner:** the error, a release, a draft or nothing, which of the 12 files are there and which are missing or
broken, whether the public can see it, whether the files match, and which case below it is. Then wait.

**3. Finish it, on the owner's yes:**

- **The first choice after a one-time failure** (GitHub didn't answer, an upload broke off) **while nothing is public:** re-run
  the failed job. First make sure that `release` is the only job that failed: `--failed` runs every failed job again.

  ```powershell
  gh run view RUN_ID --repo froglead-master/PhonyScreen --json jobs --jq '.jobs[] | .name + \": \" + .conclusion'
  ```

  ```powershell
  gh run rerun RUN_ID --failed --repo froglead-master/PhonyScreen
  ```

  The owner approves it again (Actions › the run › Review deployments). It goes on with a draft that's already there and
  publishes by itself at the end. Then look again as in 1: 200, 12 files.
- **It failed again:** by hand, with the kept files.
  - There's a draft: upload what's missing from `run-files\attempt-N`, never with `--clobber`. A broken upload of the same name
    has to be deleted first, which needs a yes of its own.

    ```powershell
    gh release upload vX.Y.Z run-files\attempt-1\PhonyScreen-Setup.exe.minisig --repo froglead-master/PhonyScreen
    ```

  - There's none: make a draft with all 12.

    ```powershell
    gh release create vX.Y.Z (Get-ChildItem run-files\attempt-1 -File).FullName --repo froglead-master/PhonyScreen --verify-tag --draft --generate-notes --title "PhonyScreen X.Y.Z"
    ```

  - Look again as in 1 and show the owner. A draft with all 12, all matching, is published on their yes:

    ```powershell
    gh release edit vX.Y.Z --repo froglead-master/PhonyScreen --verify-tag --draft=false --latest
    ```

- **It's public but not complete:** say that first, people can download it already. No re-run: the step would replace files
  people may be downloading. The owner decides whether it goes back to a draft
  (`gh release edit vX.Y.Z --repo froglead-master/PhonyScreen --draft=true`) until it's complete.
- **It's public, with all 12, all matching:** the step failed after its work was done. Nothing to repair, and no re-run.
- **The step before, "Keep the signed files", failed:** nothing was published yet. Re-run the failed job, as above.

Then go on with "Publishing a release", step 4.

## The hand pass before a tag

Scripts check that a feature works; only use checks that it feels right (the second UX review, N2: 0.7.1 and 0.7.2
mostly fixed how the release before them felt: the bar coming back on every click, the shadow popping in animations,
an old picture back from the tray).

- **Who:** the owner, by hand, with the iPhone. A scripted run of the same steps is a different check and doesn't
  count as the hand pass.
- **On what:** the **installed** copy of the build that will be tagged, never a run from source: the drag hint,
  start-up time and the first-start checks only ever showed there. After the version bump has merged, install the
  setup CI built for that `main` push over the current install (`PhonyScreen-Setup-arm64.exe` on an Arm PC,
  `PhonyScreen-Setup.exe` on x64):

  ```powershell
  gh run download (gh run list --repo froglead-master/PhonyScreen --branch main --workflow build.yml --limit 1 --json databaseId --jq '.[0].databaseId') --repo froglead-master/PhonyScreen --name PhonyScreen-Setup-arm64
  ```

- **How long:** about ten minutes. Start with the iPhone asleep, on Wi-Fi.
- **After an iOS update** on the test iPhone: the next release gets the whole pass, "Every release" included, even
  if little changed. PhonyScreen sits on an undocumented Apple service, and iOS 27.3 was the first update that
  visibly changed something (the screen-sharing icon in the Dynamic Island for a while after a restart,
  2026-12-15).
- **Each step has a pass condition** you can answer in a second. Anything else you notice goes into the result too.

### New in this release

Rewritten in every version-bump PR: what just shipped, checked first. For **0.9.1** (10j's first item, setup's errors):

- [ ] **The setup over 0.9.0:** with 0.9.0 open, run the new setup by hand. It closes PhonyScreen, installs and starts it
  again; Settings › About says 0.9.1, and your settings are as they were.
- [ ] **One normal setup** with your own iPhone: every step ticks, Wi-Fi access too, up to "All set", and the iPhone doesn't ask
  for Trust. Then the picture.
- [ ] **Setup without the cable:** it waits at "iPhone connected" and goes on once the iPhone is plugged in.
- [ ] **Setup with the iPhone locked:** it goes on, or says that it's locked and goes on once it's unlocked.
- [ ] **A normal start** over Wi-Fi, then over the cable: the picture comes as before.
- [ ] **The cable out and the iPhone's Wi-Fi off:** "Couldn't connect" with its countdown; Open setup opens it.
- [ ] **Report an issue:** the log has setup's lines and not the iPhone's ID.
- [ ] **Optional, another iPhone** that has never trusted this PC, with your own unplugged, only up to the Trust step: a minute
  before the tap, then Don't Trust, plugged in again, Trust; close setup and unplug it before PhonyScreen starts again.

### Every release

- [ ] **Start:** open PhonyScreen with the iPhone asleep. The three steps tick off and the picture comes within about
  8 s over Wi-Fi. Note the log's "time to picture" line.
- [ ] **Locked iPhone:** lock it, click the phone. A card asks for the passcode; typing it on the keyboard unlocks
  the iPhone and the card closes.
- [ ] **Tray and back:** the close button hides it in the tray, the shadow going with the window, nothing left
  behind. Back from the tray: no old picture flashes, the shadow doesn't pop in after the window, the bar is as you
  left it (shown or faded), same size and place.
- [ ] **Mini mode** (Ctrl+0): small, in a corner, on top. Dragged elsewhere, it slides to the nearest corner. Back
  to the full window: the same size and place as before.
- [ ] **Settings:** every page opens, nothing is cut off or overlaps. Theme Auto / Dark / Light recolours the panel
  at once; the phone's frame and bar stay dark.
- [ ] **File drop:** drag a PDF from Explorer over the window: "Drop to send to iPhone". Drop it: the card with Open
  Files and Paste; Paste in Files makes the file.
- [ ] **A notification:** Settings › About › Developer › Test notification: a card at the top right with the Messages
  icon. Then a real one (a message to yourself): its card, and a click on it opens the app on the iPhone; Windows'
  list (Win + N) has a silent copy.
- [ ] **Quit** from the tray menu: the iPhone locks (if its screen was on), and no PhonyScreen process is left in
  Task Manager.

### After publishing

Once the release is on GitHub, the way every existing user will take (it can't be seen before a newer release
exists; the 0.7.3 pass left the tray dot for "when the next release is out"):

- [ ] **The update from the release before:** put the previous release back once (its setup from its GitHub release
  page, installed over this one), start it, and Settings › About › Check for updates. The settings button and the
  tray icon get a blue dot, the tray menu says "Update available" and opens Settings › About; Install restarts it
  as the new version, which then shows its own number in About.
- [ ] **CI's update test, moved to this release** (every build also updates from the newest published release, beside
  0.8.1; owner 2026-12-22): in `.github/workflows/build.yml` set `NEWEST_RELEASE` and the two `NEWEST_SETUP_*` hashes,
  from the release's own files:

  ```powershell
  gh release view --repo froglead-master/PhonyScreen --json tagName,assets --jq '.tagName, (.assets[] | select(.name | endswith(".exe")) | .name + " " + .digest)'
  ```

  The builds keep both old setups in the Actions cache, by version (GitHub counts each download of a release's file). So a
  new version is downloaded until a run on `main` has passed with it, and again after a week without builds.

  If `updater.SETUP_ARGS` changed in this release, `$newest` in `tools/ci_setup_smoke.ps1` too. A PR of its own.
  Forgotten, `tests/test_install.py` fails in the next version-bump PR.

### The result

One line in the version-bump PR before the tag, copied into the release notes: `Hand pass 2026-12-15, installed
0.7.4 (Arm64): passed` or what was noticed (`… passed; the screen-sharing icon stayed after Quit`). The after-publishing
check goes into the release notes once it's done (`Update from 0.7.3: passed`). A tag with no such line is a
skipped pass, and it shows.

## How updates are protected

An update is installed with admin rights (a zip copy runs as administrator; an installed copy runs
the setup through one elevated step) and PhonyScreen isn't code-signed, so a forged update would get
admin rights on the user's PC. Before anything is installed, the app checks:

- the **signature**: Ed25519 in minisign's format, made with the release key. The app contains
  only the public half (`PUBLIC_KEY` in `phonyscreen/updater.py`). It never reads a key from
  anywhere else (no environment variable, no config file), so nothing on the PC can swap it.
- the signed comment, which names the **file**, the **version** and the zip's **SHA-256**. A
  changed zip, an old signed release offered as new, or a different file is refused.

Anything that doesn't verify is refused, logged (`update … REFUSED`) and not installed. The
download is held in memory while it is checked, and unpacked next to the install folder (same
permissions as the app itself), never in a temp folder another program could change.

You can check a release by hand with [minisign](https://jedisct1.github.io/minisign/):

    minisign -Vm PhonyScreen-windows.zip -P RWSYX68qEkY1MswhB/+1lWtk7H4NgYrEQewEOO7birC/vcX6pa+z8owy

## The signing key

The **secret key** is one line, `PHONYSCREEN-RELEASE-KEY-1 <key id> <secret>`. Anyone with it can
publish an update that every PhonyScreen installs with admin rights. It exists in two places:

1. **GitHub**: repository secret `PHONYSCREEN_SIGNING_KEY` (Settings › Secrets and variables ›
   Actions). GitHub never shows it again, and only workflows of this repository can use it. Pull
   requests from forks don't get it.
2. **Your backup**: in your password manager (or another encrypted, offline place). The tool below
   writes it to `%USERPROFILE%\PhonyScreen-release-signing-key-SECRET.txt`: copy the line into the
   password manager, check it's there, then delete the file and empty the Recycle Bin. Don't email
   it, don't put it in OneDrive or a chat, never commit it. (The first key, made on 2026-12-02, was
   never backed up: its file was deleted before the line was saved anywhere. It was replaced before
   any release, so no installed copy trusted it.)

**Making a new pair** (first setup, or after a leak or a loss). Run it yourself, in the project
folder:

    .venv\Scripts\python tools\new_signing_key.py

It makes the pair, checks it, writes the backup file (never over an existing one, never in a
OneDrive folder), sets the GitHub secret with `gh` (the value goes in on standard input), and puts
the public key into `updater.PUBLIC_KEY` and the `minisign` line above. It shows only the public
key. Commit those two files through a pull request.

Anyone working on the code, Claude Code sessions included, never reads, prints, copies or commits
the secret key or the file holding it, and never asks for it. Nothing but the release workflow
needs it: tests sign with throwaway keys, and the app only knows the public key
(`updater.PUBLIC_KEY`).

Keeping it safe:
- Protect the GitHub account (two-factor login, nobody else with admin access to the repository).
  Whoever can change the workflow on `main` and push a tag can sign a release.
- Only the `release` job of `.github/workflows/build.yml` uses the secret, and only on `v*` tags.

## If the signing key leaks or is lost

What the key can and can't do: installed copies look for updates only in this repository's Releases (the
GitHub API over HTTPS) and install only what verifies with the public key built into them. So a leaked key
on its own isn't enough to reach anyone: it also takes publishing a release here (the owner's GitHub
account, or a workflow change merged to `main` plus a tag) or breaking HTTPS to GitHub. The GitHub account
is the real root of trust; the key is the second lock.

**If the key leaks** (seen anywhere it shouldn't be: a log, a chat, a commit, a lost device with the backup):

1. **Contain**, the same hour: in GitHub, check the Releases page, the tags, `.github/workflows/` on `main`,
   recent Actions runs, the account's sessions, personal access tokens, SSH / deploy keys, collaborators
   and the security log. Delete any release you didn't publish. If anything looks wrong, treat the
   GitHub account as taken: change its password, sign out every session, revoke every token, re-check
   two-factor, and only then go on.
2. **New pair**: run `tools\new_signing_key.py` (above). It replaces the GitHub secret with the new key and
   puts the new public key into `updater.PUBLIC_KEY`; keep the old secret line in the password manager for
   step 3, marked "leaked, do not use".
3. **A moving release.** Once the installed versions carry the recovery key (below), sign it with that
   instead ("Using it") and skip the rest of this step. Before that: **signed with the old key**:
   installed copies only trust the old key, so the release
   that brings the new public key has to be signed with the old one, or nothing updates by itself. Bump the
   version, merge the new public key, put the **old** secret back into `PHONYSCREEN_SIGNING_KEY` for this
   one tag, tag and publish, then set the secret to the new key again and check the release workflow
   didn't run with the old one since. From the next release on, everything is signed with the new key, and
   copies that installed the moving release refuse anything the old key signs.
4. **Tell users**: release notes and README: "the update signing key was replaced on <date>; anything signed
   with key id <old id> after that date is not ours". Users who would rather not trust an update signed with
   the leaked key download the new version by hand from the Releases page and check it with the new public
   key (the `minisign` line above), which is also published outside GitHub (froglead.com, once that page
   exists).
5. Delete the old secret line from the password manager once every supported version has the new key.

Until a copy has the moving release, whoever holds the leaked key and can also publish here could serve it
an update: that's why step 1 comes first, and why the GitHub account matters most.

**If the key is lost** (not leaked: the GitHub secret is gone and the backup too): no installed copy can be
updated automatically any more. Make a new pair, publish the next version signed with it, and ask users,
in the release notes, the README and on froglead.com, to download that version by hand once (Settings ›
About will keep saying an update failed to verify). From that version on, updates work again.

### The recovery key

Decided with the owner 2026-12-11. A second key pair, made once, whose public half is built into the app
next to the release key (`updater.RECOVERY_KEY`): every PhonyScreen accepts a release signed with either.
Its secret half lives only offline, apart from the release key: in the password manager and on paper in a
safe place; never on GitHub, never in a CI secret, never on a PC that builds releases. It signs nothing
except a moving release after the release key was lost or leaked, so neither case needs a manual download
and a leaked key never has to sign again.

Recovery public key: `RWSg0PiBqECLd0t+ASNHsnOCW06PhfcQLvhPZLXvBK4bSvdZdMKkC+Ba`

**Making it** (once; the owner runs it, like the release key):

    .venv\Scripts\python tools\new_signing_key.py --recovery

It writes the secret to `%USERPROFILE%\PhonyScreen-release-RECOVERY-key-SECRET.txt` (never to GitHub),
puts the public half into `updater.RECOVERY_KEY` and the line above, and shows only the public key. Copy
the line into the password manager, print it, delete the file, and merge the two changed files through a
pull request. From the release that has it, every update can be rescued.

**Using it** (instead of step 3 of the leak plan, or after a loss):

1. Make a new release key (`tools\new_signing_key.py`), and a new recovery key too
   (`--recovery --out` another file): the old recovery secret will have been on a PC.
2. Bump the version, merge both new public keys, push the tag, but don't approve the `release` job: build
   only. Download the four files from the run's artifacts.
3. On a PC you trust, with the old recovery secret in `PHONYSCREEN_SIGNING_KEY` for that one command
   window: `python tools\sign_release.py FILE vX.Y.Z` for each of the four files (it checks the signature
   with the keys the app trusts). Close the window; delete the secret from that PC.
4. Create the GitHub release for the tag by hand and attach the four files with their `.minisig` and
   `.sha256`. Installed copies accept it with the recovery key (logged as such) and from then on trust only
   the new keys.

## What an update does on the user's PC

**An installed copy** (v0.4 and later, from `PhonyScreen-Setup.exe`): Install (a click) → download the
setup and its signature → verify → ask Windows for admin rights once (`PhonyScreen.exe --install-setup`,
which verifies the files again, refuses an older version and copies the setup into the admin-only
`Program Files\PhonyScreen.setup`) → PhonyScreen closes → the setup runs silently, stops the
PhonyScreen Tunnel service, replaces the files and starts PhonyScreen again as the user. No automatic
rollback on this path; the setup is installed and uninstalled on every build. Saying no to Windows'
prompt leaves everything as it was.

**A zip copy:**

Install (a click; never on its own) → download → verify → unpack next to the install folder as
`PhonyScreen.update-<version>` → start the new version from there as the update helper → when it
says it runs, PhonyScreen closes → the helper swaps the folders (the old one stays as
`PhonyScreen.previous`) → starts the new version and waits up to 90 s for its window → if it
doesn't come, puts `PhonyScreen.previous` back and starts it. The next start says what happened.
Once the new version has run fine for a minute, `PhonyScreen.previous` and the update's state file
(`PhonyScreen.update.json`) are deleted (if PhonyScreen closes sooner, on its next start; since
2026-12-10). The new version does this, so it already works for the update to the release that
has it, and that release also removes a `PhonyScreen.previous` left by earlier updates.
Settings and logs (`%APPDATA%\PhonyScreen`) aren't touched.

## Testing an update end to end

How the update path was tested on 2026-12-02, before the first real release. The unit tests
(`tests/test_updater.py`) cover the pieces; this runs the real thing:

1. **Real builds**: two PyInstaller builds with CI's flags (`.github/workflows/build.yml`), an old
   and a new `__version__`, in a short folder such as `C:\pse2e` (long paths break
   PyInstaller: MAX_PATH).
2. **A fake GitHub**: a local HTTP server that answers like the "latest release" API, serving the
   new build's zip and its `.minisig`. Point the app at it with `PHONYSCREEN_UPDATE_API`. The
   signature is still checked against the embedded `updater.PUBLIC_KEY`, so build the test copies
   with a throwaway pair's public key in it (`signing.generate()`) and sign the test zip with that
   throwaway secret (`tools/sign_release.py`, with the throwaway in `PHONYSCREEN_SIGNING_KEY` for
   that one command), never with the real key.
3. **No phone, no admin prompt**: start the test copies with `PHONYSCREEN_NO_ELEVATE=1` and
   `PHONYSCREEN_TEST_NO_PHONE=1` (an earlier run found the owner's iPhone on USB and connected).
4. **Clicks**: `SetCursorPos` + `PostMessage` (SDL takes a click's position from the real pointer,
   so both are needed). **Pictures**: `PrintWindow` (other windows may cover the test window).
5. Check: the notice appears, Install swaps the folders (`PhonyScreen.previous` kept) and the new
   version starts; with a new version that can't start, the helper puts the old one back.

The scripts lived in a session's scratchpad; rebuild them from this description.

A real update from GitHub worked on 2026-12-09: the owner's v0.1.0, run as admin, installed the
published v0.1.1 from Settings › About and restarted as 0.1.1. Not checked separately: an install
under Program Files, and a rollback from a published release that fails to start.

## Dependencies

What runs in the builds is pinned so a release can't change under us (security pass, 2026-12-11):

- **Python packages**: `requirements.txt` (the app) and `requirements-dev.txt` (tests, PyInstaller) say what
  we want; `requirements.lock` pins every package they pull in, with the SHA-256 of every file PyPI has for
  it (both builds, x64 and Arm64, from one universal file). CI installs only that, with
  `pip install --require-hashes`: a package swapped on PyPI, or a version that wasn't locked, fails the
  build. Exception: lzfse and pylzss are built from source on the Arm64 runner, and pip doesn't hash-check
  the build tools it fetches for that (setuptools). To change a version, edit `requirements.txt` and run
  `python -m pip install uv` then `python tools/lock_requirements.py`; `tests/test_requirements_lock.py`
  fails while the two disagree.
- **GitHub Actions** are pinned to commit SHAs (the tag in a comment), so a moved tag can't change what
  runs. Dependabot (`.github/dependabot.yml`) opens a pull request when one has a new release.
- **Permissions**: the workflow's token is read-only; only the `release` job may write, and only it sees the
  signing key. It runs after both builds, on Ubuntu, and installs nothing but `cryptography`
  (`requirements-sign.lock`): the builds run third-party code (PyInstaller and every package), the job that
  signs doesn't. It runs in the protected `release` environment: GitHub holds it until the owner approves
  it (Actions › the run › Review deployments), and only for `v*` tags. A tag ruleset ("Release tags v*")
  lets only repository admins create, move or delete those tags. The signing key can be moved from the
  repository's secrets into that environment's (Settings › Environments › release), so no other job can
  read it. On every other run, `release-check` signs the four files with a throwaway key as a check.
- **Known flaws**: the "Security checks" workflow runs `pip-audit` on the lock files (pushes, pull requests
  and every Monday) and CodeQL on the Python code and the workflows (findings in the Security tab). It
  isn't a required check: a newly published flaw shouldn't block unrelated work, but look at it before a
  release.
