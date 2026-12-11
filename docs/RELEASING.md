# Releasing PhonyScreen

## Publishing a release

1. Set the version in `phonyscreen/__init__.py` (`__version__ = "0.1.1"`), merge to `main`.
2. Tag it: `git tag v0.1.1` then `git push origin v0.1.1`. Then approve the run's `release` job on GitHub
   (Actions › the run › Review deployments): nothing is signed or published before that.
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
4. Edit the release notes on GitHub if you like. The first lines appear in the in-app update
   notice.

PhonyScreen checks `https://api.github.com/repos/froglead-master/PhonyScreen/releases/latest`
about once a day (Settings › About). It ignores drafts, pre-releases and releases without a
`.minisig`.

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

If the key leaks: make a new pair (above), merge the new public key, and publish a release.
Installed copies only trust the old key, so they would accept updates signed by whoever holds the
leaked key until they have the new version. Say so in the release notes, and ask users to download
that release by hand.

If the key is lost (not leaked): same steps. Users then download the next version by hand once.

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
   and a new `__version__`, in a short folder such as `C:\Users\cemto\pse2e` (long paths break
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
