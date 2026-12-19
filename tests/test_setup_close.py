"""The setup closes a running PhonyScreen ("close --setup", installer/PhonyScreen.iss) as part of an update: that
quit mustn't lock the iPhone ("Lock when PhonyScreen quits" is for the user quitting; the in-app updater skips it
too). The uninstaller's plain "close" may lock: it's quitting for good (owner 2026-12-19)."""

import os
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from phonyscreen import instances, launcher  # noqa: E402
from tests.test_overlays import run_window  # noqa: E402
from tests.windowloop import post_quit  # noqa: E402


def test_the_marker_counts_only_while_fresh(tmp_path):
    assert not instances.closed_by_setup(tmp_path)  # none
    with instances.closing_for_setup(tmp_path):
        assert instances.closed_by_setup(tmp_path)
    assert not instances.closed_by_setup(tmp_path)  # removed after
    instances.setup_close_marker(tmp_path).write_text("x")
    old = time.time() - instances.SETUP_CLOSE_FRESH - 5
    os.utime(instances.setup_close_marker(tmp_path), (old, old))
    assert not instances.closed_by_setup(tmp_path)  # a setup that died long ago means nothing


def test_close_for_the_setup_leaves_the_marker_only_while_it_closes(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(instances, "setup_close_marker", lambda folder=None: tmp_path / instances.SETUP_CLOSE_MARKER)
    monkeypatch.setattr(instances, "take_over",
                        lambda say, setup_too=False: seen.update(setup_too=setup_too)
                        or seen.setdefault("during", instances.closed_by_setup()) or 1)
    monkeypatch.setattr(instances.InstanceMarker, "wait_gone", lambda self, s: True)
    assert launcher.cmd_close(for_setup=True) == 0
    assert seen["during"] is True and not instances.closed_by_setup() and seen["setup_too"]
    seen.clear()
    assert launcher.cmd_close() == 0  # the uninstaller's: no marker
    assert seen["during"] is False and seen["setup_too"]  # (both close the setup checklist too)


def _lock_on_quit(monkeypatch, tmp_path, by_setup):
    monkeypatch.setattr(instances, "closed_by_setup", lambda folder=None, now=None: by_setup)
    got = {}

    def script(mirror):
        got["mirror"] = mirror
        time.sleep(0.3)
        post_quit()  # (WM_CLOSE: a new launch's takeover, or "close")

    run_window(monkeypatch, tmp_path, script, cfg={"settings": {"lock_on_quit": True}})
    return getattr(got["mirror"], "lock_on_stop", None)


def test_closed_by_the_setup_the_iphone_isnt_locked(monkeypatch, tmp_path):
    assert _lock_on_quit(monkeypatch, tmp_path, by_setup=True) is False


def test_quit_otherwise_still_locks_it(monkeypatch, tmp_path):
    assert _lock_on_quit(monkeypatch, tmp_path, by_setup=False) is True



EXE = r"C:\Program Files\PhonyScreen\PhonyScreen.exe"


def _procs():
    return [
        {"pid": 10, "ppid": 1, "cmd": f'"{EXE}"'},  # the window (or the first-run checklist: no paired iPhone)
        {"pid": 11, "ppid": 1, "cmd": f'"{EXE}" setup'},  # the checklist, started by Open setup or its shortcut
        {"pid": 12, "ppid": 2, "cmd": f'"{EXE}" tunnel-service'},  # the service: never closed this way
        {"pid": 99, "ppid": 1, "cmd": f'"{EXE}" close --setup'},  # the closer itself
    ]


def test_close_closes_the_setup_checklist_too_a_new_launch_doesnt():
    """The setup and the uninstaller replace or remove the checklist's files: "close" closes it whichever way it was
    started; a new launch leaves a "setup" one alone (Open setup starts it, then a window from it)."""
    viewers, _ = instances.classify(_procs(), 99, {1, 2}, (EXE,), setup_too=True)
    assert sorted(p["pid"] for p in viewers) == [10, 11]
    viewers, _ = instances.classify(_procs(), 99, {1, 2}, (EXE,))
    assert sorted(p["pid"] for p in viewers) == [10]
