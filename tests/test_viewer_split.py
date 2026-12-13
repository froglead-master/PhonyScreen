"""The viewer.py split (docs/ROADMAP.md §8) moves code into its own modules; viewer.py imports back what it
uses. This keeps the rest honest: every `viewer.X` the other modules and the tests use in code must still
exist (a moved name that only another module used got lost once: devdrive's `viewer.phone_origin_y`)."""
import ast
import glob

from phonyscreen import viewer


def _uses(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    aliases = {"viewer"}
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and n.module == "phonyscreen":
            aliases |= {a.asname or a.name for a in n.names if a.name == "viewer"}
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id in aliases:
            yield n.attr


def test_every_viewer_name_used_elsewhere_still_exists():
    missing = {}
    for path in glob.glob("phonyscreen/*.py") + glob.glob("tests/*.py"):
        if path.replace("\\", "/").endswith("phonyscreen/viewer.py"):
            continue
        for name in _uses(path):
            if not hasattr(viewer, name):
                missing.setdefault(path, set()).add(name)
    assert not missing
