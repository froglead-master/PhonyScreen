# Keeping the GitHub repo tidy

These are the rules for working on PhonyScreen's repository, so it stays clean without big clean-ups later. They apply to the
owner and to every Claude Code session. How releases are built and signed is in [RELEASING.md](RELEASING.md).

## What is set on GitHub (leave it this way)

- **About**: a one-line description and topics (`iphone`, `ios`, `windows`, `screen-mirroring`, `pymobiledevice3`,
  `python`, `remote-control`). Social preview: `assets/social-preview.png`, uploaded in Settings › General.
- **Branches delete themselves** when their PR merges (Settings › General › Automatically delete head branches).
- **`main` is protected** (ruleset "Protect main"): changes only through a PR, the `windows` and `windows-arm64`
  checks must pass, no force pushes, no deletion.
- **`windows-arm64` is a required check** (owner 2026-12-21: #291 auto-merged with its Arm64 job red). Renaming that
  job, or `windows`, in `.github/workflows/build.yml` means updating the "Protect main" ruleset in the same change,
  or every PR waits for a check that never comes. A job GitHub lost blocks the merge: restart it.
- **Pull request creation is "Collaborators only"** (Settings › General › Features › Pull requests; owner
  2026-12-28): all of PhonyScreen's own code stays the owner's, so they can still relicense it later. For the same
  reason, code pasted into an issue is never copied in: we write our own fix.
- **Release tags** `v*`: only admins can create, move or delete them (ruleset "Release tags v*"). The `release` job
  waits for approval in the `release` environment.
- **Wiki and Projects are off**: documentation lives in `docs/`, plans in `docs/ROADMAP.md`.
- **Dependabot** opens one grouped PR a month for the GitHub Actions; `security.yml` runs pip-audit and CodeQL.

## Branches

- One branch per piece of work, cut from the latest `main`: `git fetch origin`, then
  `git switch -c NAME origin/main`.
- Name it short, lowercase, with dashes, starting with its area: `fix-…`, `polish-…`, `security-…`, `docs-…`,
  `roadmap-…`, `arm64-…`, `release-…`, or the feature's name (`mini-mode`, `file-drop`).
- Never commit to `main` directly (the ruleset refuses it anyway).
- **Once auto-merge is on, push nothing more to that branch.** A commit that arrives seconds after the merge stays
  behind on a branch nobody looks at (it happened: a docs commit pushed 2 s after PR #68 merged had to be redone
  in #69). Put a late change on a new branch with its own PR.
- When CI fails only because `main` moved on (a fix that landed there after the branch was cut), bring the branch
  up to date with `gh pr update-branch NUMBER` (a merge commit) instead of changing the code.

## Pull requests

- **Title**: `Area: what changed`, short and in plain words, e.g. `Fix: SDL sound could deadlock on stop / close`,
  `Docs: no personal paths in the public repo`. The title becomes the merge commit's message on `main`.
- **Body**: a few bullets on what changed and how it was checked (tests, phone test, owner's OK). Claude sessions
  end it with the Claude Code line.
- **When a PR merges** (owner 2026-12-14; until then every PR auto-merged as soon as it was open, and #198 merged
  with a gap that only showed in the code and took #199 to repair):
  - **Docs, tests and roadmap only** (nothing but `docs/`, `README.md`, `CHANGELOG.md`, `CLAUDE.md`, `tests/`):
    auto-merge with a merge commit as soon as the PR is open (`gh pr merge NUMBER --auto --merge`).
  - **Everything else is a behaviour PR**: the app's code (`phonyscreen/`, `phonyscreen.py`), the installer
    (`installer/`), and also `tools/`, the workflows and the `requirements*` files. Auto-merge goes on only once it
    has been **looked at**: the owner tried it on their PC, or its diff was reviewed in the owner's review chat and
    came back clean. A status summary alone doesn't count (#198's read fine; the gap was only in the diff). Fixes a
    review asks for go on the same branch while auto-merge is still off.
  - **One behaviour PR open at a time.** Each adds a line at the top of `CHANGELOG.md`'s "Unreleased", so two open
    at once conflict; the next one starts once the last has merged. (One changelog file per change was considered
    and left out for now: with one behaviour PR at a time there is little left for it to fix.)
    Exception (owner 2026-12-29): the PR that updates the pinned GitHub Actions may be open beside another one; it adds
    no changelog line.
  - Either way, CI must be green on both architectures.
- After the merge: switch the folder back to `main` and pull, so the owner tests the latest.
- **User-facing changes add a line to `CHANGELOG.md`** under "Unreleased", in the same PR: what the user notices,
  in plain words. Changes only to tests, CI, docs or the roadmap don't.

## What goes where

| Place | What |
| --- | --- |
| root | Only `README.md`, `CHANGELOG.md`, `LICENSE`, `SECURITY.md`, `CLAUDE.md`, `phonyscreen.py`, `pytest.ini`, the `requirements*` files and `.gitignore`. Nothing else new at the root without a reason. |
| `phonyscreen/` | The app's code |
| `tests/` | pytest tests (`tests/data/` for recorded inputs) |
| `tools/` | Scripts the workflow or the owner runs (signing, lock files, pruning the build) |
| `installer/` | The Inno Setup script |
| `assets/` | The app icon and the social preview |
| `docs/` | Everything written for people: setup and usage guides, findings, roadmap, releasing, this file. Pictures in `docs/img/`. |

- **No scratch files**: test drivers, one-off scripts, captures and logs stay in the session's scratchpad or in
  `%TEMP%`, never in the repo.
- **No personal details**: no Windows user names, home folders, e-mail addresses, phone numbers or private paths in
  files, tests or commit messages. Use generic paths (`C:\Users\me\…`, `%USERPROFILE%`).
- **Screenshots** in `docs/img/` show only neutral screens (Settings, Files with test content), never real messages,
  photos or notifications (made-up ones drawn by the app's own code are fine).
- **No secrets**, ever: see RELEASING.md for the signing key.

## Releases

The steps are in [RELEASING.md](RELEASING.md). To keep the release list tidy too:

1. Before tagging, in the version-bump PR: the hand pass's result (RELEASING.md, "The hand pass before a tag"); move
   `CHANGELOG.md`'s "Unreleased" lines under
   `## X.Y.Z (YYYY-MM-DD)`, and set the README's status line ("early preview (vX.Y)") to the new version.
2. After the `release` job has published it, edit the release on GitHub: **title `PhonyScreen X.Y.Z`** (the workflow
   leaves the tag as the title), and notes that open with a one-line summary (the first lines show in the app's
   update notice).
3. Never rename, move or delete a published tag: the in-app updater goes by tags.

## Dependabot PRs

- Read what changed. For a new major version, check that the changed step really ran in the PR's CI (for
  `download-artifact`, the `release-check` job runs the same step as the real release).
- It changes the workflows, so it's a behaviour PR: auto-merge once it has been looked at, as above.

## Local clean-up (once in a while)

Claude Code sessions often work in their own worktrees (under `.claude\worktrees\` or next to the project folder).
A worktree whose branch has merged and that has no uncommitted changes can go. From the project folder, in
PowerShell:

```powershell
git fetch --prune origin
```

```powershell
git worktree list
```

```powershell
git worktree remove PATH
```

```powershell
git branch --merged origin/main --format='%(refname:short)' | Where-Object { $_ -ne 'main' } | ForEach-Object { git branch -d $_ }
```

Never remove a worktree a running session uses, or one with uncommitted changes (`git -C PATH status` shows them;
`git worktree remove` refuses those unless forced: don't force it). Local branches whose GitHub branch is gone but
that `--merged` doesn't list hold commits `main` doesn't have: look at them (`git log origin/main..BRANCH`) before
deleting with `git branch -D`.

## A quick monthly look

- **Pull requests**: none forgotten open; Dependabot's handled.
- **Branches on GitHub**: only `main` and the branches of open PRs.
- **CHANGELOG**: "Unreleased" lists what merged since the last release.
- **README**: the status line names the latest release; "What it does" covers the newest features (in a few words: the details go in docs/USING.md).
- **Security tab**: no open alerts from Dependabot or CodeQL.
