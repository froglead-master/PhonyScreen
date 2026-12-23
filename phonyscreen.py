"""PhonyScreen entry point (also the PyInstaller entry for the .exe)."""

import sys


def run() -> int:
    argv = sys.argv[1:]  # as started: the pmd3 passthrough changes sys.argv
    try:
        from phonyscreen.launcher import main

        return main()
    except Exception:
        from phonyscreen import damaged

        if damaged.stopped(argv):
            return 1
        raise


if __name__ == "__main__":
    code = run()
    from phonyscreen.launcher import leave

    leave(code)
    sys.exit(code)
