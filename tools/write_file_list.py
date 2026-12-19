"""Write the packaged app's list of files (v0.8.1): ``python tools/write_file_list.py dist/PhonyScreen``.

The build's last step before the zip and the setup (after the version file). PhonyScreen compares itself with it
when a connection can't start, to say its files are damaged instead of blaming Wi-Fi (phonyscreen/damaged.py).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from phonyscreen import damaged  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) != 2 or not (Path(sys.argv[1]) / "_internal").is_dir():
        raise SystemExit(__doc__)
    root = Path(sys.argv[1])
    print(f"{damaged.LIST_FILE}: {damaged.write_list(root)} files")
    bad = damaged.missing_files(root)
    if bad:
        raise SystemExit(f"the list doesn't match the build: {bad[:5]}")
