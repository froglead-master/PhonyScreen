"""What the build leaves out (tools/prune_build.py and the PyInstaller exclusions; polish pass "Smaller
download", 2026-12-11): only things the app never loads, for both builds."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("prune_build", ROOT / "tools" / "prune_build.py")
prune_build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prune_build)


def fake_build(tmp_path):
    base = tmp_path / "PhonyScreen" / "_internal"
    for d in ("pygame/docs/ref", "pygame/examples", "pygame/tests", "PIL", "av.libs",
              "pytun_pmd3/wintun/bin/amd64", "pytun_pmd3/wintun/bin/arm64", "pytun_pmd3/wintun/bin/x86"):
        (base / d).mkdir(parents=True)
    for f, n in (("pygame/docs/ref/a.html", 1000), ("pygame/examples/b.py", 10), ("pygame/__init__.py", 5),
                 ("PIL/_avif.cp313-win_amd64.pyd", 700), ("PIL/_webp.cp313-win_amd64.pyd", 30),
                 ("av.libs/libx265.dll", 99), ("pytun_pmd3/wintun/bin/amd64/wintun.dll", 4),
                 ("pytun_pmd3/wintun/bin/arm64/wintun.dll", 4), ("pytun_pmd3/wintun/bin/x86/wintun.dll", 4)):
        (base / f).write_bytes(b"x" * n)
    return tmp_path / "PhonyScreen", base


@pytest.mark.parametrize("arch,keep,gone", [("x64", "amd64", ("arm64", "x86")), ("arm64", "arm64", ("amd64", "x86"))])
def test_prunes_only_what_is_never_loaded(tmp_path, arch, keep, gone):
    root, base = fake_build(tmp_path)
    freed = prune_build.prune(root, arch)
    assert not (base / "pygame/docs").exists() and not (base / "pygame/examples").exists()
    assert (base / "pygame/__init__.py").exists()  # pygame itself stays
    assert not list((base / "PIL").glob("_avif*")) and (base / "PIL/_webp.cp313-win_amd64.pyd").exists()  # webp: dropped files
    assert (base / "av.libs/libx265.dll").exists()  # FFmpeg links its codec DLLs: never pruned
    assert (base / f"pytun_pmd3/wintun/bin/{keep}/wintun.dll").exists()
    assert all(not (base / f"pytun_pmd3/wintun/bin/{g}").exists() for g in gone)
    assert freed == 1000 + 10 + 700 + 4 + 4


def test_refuses_what_isnt_a_build(tmp_path):
    with pytest.raises(SystemExit):
        prune_build.prune(tmp_path, "x64")
    root, _ = fake_build(tmp_path)
    with pytest.raises(SystemExit):
        prune_build.prune(root, "sparc")


def test_both_builds_exclude_and_prune():
    yml = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    for mod in ("IPython", "jedi", "parso", "tkinter", "_tkinter"):
        assert yml.count(f"--exclude-module {mod}") == 2
    assert "prune_build.py dist\\PhonyScreen x64" in yml and "prune_build.py dist\\PhonyScreen arm64" in yml
    # pruning happens before the smoke tests in each job
    for arch in ("x64", "arm64"):
        assert yml.index(f"prune_build.py dist\\PhonyScreen {arch}") < yml.index("Smoke test the build",
                                                                             yml.index(f"prune_build.py dist\\PhonyScreen {arch}"))
