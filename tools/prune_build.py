"""Remove what the packaged app never uses from a PyInstaller build (polish pass "Smaller download", 2026-12-11).

``python tools/prune_build.py dist/PhonyScreen x64|arm64``: deletes the paths in PRUNE under ``_internal``
(those missing are skipped), and the tunnel driver's wintun.dll for every other architecture, and prints how
much went. CI runs it after PyInstaller, before the smoke tests, for
both builds. Only things that are never loaded: data and tests of packages, codecs PyAV links lazily,
Pillow's optional plugins. Each entry says why it is safe; the smoke tests check the app still loads.
"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

PRUNE = [
    ("pygame/docs", "pygame-ce's HTML documentation"),
    ("pygame/examples", "pygame-ce's example games"),
    ("pygame/tests", "pygame-ce's own tests"),
    ("PIL/_avif.*.pyd", "Pillow's AVIF plugin (it loads without it: AvifImagePlugin.SUPPORTED = False)"),
]


WINTUN = {"x64": "amd64", "arm64": "arm64"}  # pytun_pmd3's folder names (it picks by Python's own build)


def prune(root: Path, arch: str) -> int:
    base = root / "_internal"
    if not base.is_dir():
        raise SystemExit(f"not a PyInstaller one-folder build: {root}")
    if arch not in WINTUN:
        raise SystemExit(f"unknown architecture {arch!r}")
    freed = 0
    rules = list(PRUNE) + [(f"pytun_pmd3/wintun/bin/{d.name}", f"the tunnel driver for {d.name} ({arch} build)")
                           for d in (base / "pytun_pmd3/wintun/bin").glob("*") if d.is_dir() and d.name != WINTUN[arch]]
    for pattern, why in rules:
        for p in sorted(base.glob(pattern)):
            size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else p.stat().st_size
            shutil.rmtree(p) if p.is_dir() else p.unlink()
            freed += size
            print(f"pruned {p.relative_to(root)} ({size / 1048576:.1f} MB): {why}")
    print(f"pruned {freed / 1048576:.1f} MB in all")
    return freed


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    prune(Path(sys.argv[1]), sys.argv[2])
