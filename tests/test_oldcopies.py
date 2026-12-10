"""Older PhonyScreen copies: which folders are offered, and that only a PhonyScreen build is ever removed."""

from __future__ import annotations

from pathlib import Path

from phonyscreen import oldcopies


def make_app(folder: Path) -> Path:
    (folder / "_internal" / "pymobiledevice3").mkdir(parents=True)
    (folder / "_internal" / "pygame").mkdir(parents=True)
    (folder / "PhonyScreen.exe").write_bytes(b"MZ")
    (folder / "_internal" / "pygame" / "big.dll").write_bytes(b"x" * 1000)
    return folder


def test_candidates(tmp_path: Path) -> None:
    here = make_app(tmp_path / "Downloads" / "PhonyScreen-0.3.0")
    older = make_app(tmp_path / "Downloads" / "PhonyScreen-0.2.4")
    from_shortcut = make_app(tmp_path / "Desktop stuff" / "PhonyScreen")
    previous = make_app(tmp_path / "Program Files" / "PhonyScreen.previous")  # the updater's own
    not_app = tmp_path / "Documents"
    not_app.mkdir()
    (not_app / "PhonyScreen.exe").write_bytes(b"MZ")  # an exe alone isn't enough
    kept = make_app(tmp_path / "kept")
    got = oldcopies.candidates(
        here,
        [str(here), str(older), str(older), str(previous), str(not_app), str(kept), str(tmp_path / "gone"),
         str(tmp_path)],  # a parent of this copy: never
        [str(from_shortcut / "PhonyScreen.exe"), str(here / "PhonyScreen.exe")],
        [str(kept)],
    )
    assert got == [older, from_shortcut]


def test_remember_puts_this_copy_first(tmp_path: Path) -> None:
    cfg = {"install_dirs": [r"C:\A", r"C:\Here", r"C:\B"]}
    assert oldcopies.remember(cfg, Path(r"C:\Here")) == [r"C:\Here", r"C:\A", r"C:\B"]
    many = {"install_dirs": [rf"C:\{i}" for i in range(20)]}
    assert len(oldcopies.remember(many, Path(r"C:\Here"))) == oldcopies.REMEMBER


def test_remove_only_a_build_and_never_this_one(tmp_path: Path) -> None:
    here = make_app(tmp_path / "here")
    older = make_app(tmp_path / "older")
    other = tmp_path / "photos"
    other.mkdir()
    (other / "keep.jpg").write_bytes(b"jpg")
    assert oldcopies.remove(other, here) is not None and (other / "keep.jpg").exists()
    assert oldcopies.remove(here, here) is not None and here.exists()
    assert oldcopies.remove(older, here) is None and not older.exists()


def test_only_really_older_copies(tmp_path: Path) -> None:
    here = make_app(tmp_path / "new")
    same = make_app(tmp_path / "same")
    newer = make_app(tmp_path / "newer")
    older = make_app(tmp_path / "older")
    unknown = make_app(tmp_path / "unknown")  # built before versions were written: still offered
    (newer / "_internal" / "phonyscreen-version.txt").write_text("0.4.0\n", encoding="utf-8")
    (older / "_internal" / "phonyscreen-version.txt").write_text("0.2.4", encoding="utf-8")
    got = oldcopies.candidates(here, [str(same), str(newer), str(older), str(unknown)], [], [],
                               "0.3.1", {str(same): "0.3.1"})
    assert got == [older, unknown]


def test_program_files_install_is_never_offered_from_elsewhere(tmp_path: Path, monkeypatch) -> None:
    """Owner 2026-12-10: a fresh unzip in Downloads would have offered to remove the Program Files install."""
    downloads = make_app(tmp_path / "Downloads" / "PhonyScreen")
    program_files = make_app(tmp_path / "Program Files" / "PhonyScreen")
    monkeypatch.setattr(oldcopies, "in_program_files", lambda f: "Program Files" in str(f))
    assert oldcopies.candidates(downloads, [str(program_files)], [], [], "0.3.1", {}) == []
    # the other way round: the Program Files copy offers an older one left in Downloads
    assert oldcopies.candidates(program_files, [str(downloads)], [], [], "0.3.1", {str(downloads): "0.3.0"}) == [downloads]


def test_record_version_keeps_only_listed_folders() -> None:
    cfg = {"install_dirs": [r"C:\A"], "install_versions": {r"C:\A": "0.3.0", r"C:\Gone": "0.2.0"}}
    assert oldcopies.record_version(cfg, Path(r"C:\Here"), "0.3.1") == {r"C:\A": "0.3.0", r"C:\Here": "0.3.1"}
