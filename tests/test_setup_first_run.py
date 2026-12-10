"""The setup checklist opens by itself on a truly fresh PC (no PhonyScreen or PhonePane folder),
and "Stuck? Open the guide" opens a real page at the step you're on."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from phonyscreen import config, launcher, logsetup, setupwin

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def fresh(monkeypatch, tmp_path):
    """An empty %APPDATA%: no PhonyScreen and no PhonePane folder."""
    appdata = tmp_path / "Roaming"
    appdata.mkdir()
    monkeypatch.setattr(config, "CONFIG_PATH", appdata / "PhonyScreen" / "config.json")
    monkeypatch.setattr(config, "OLD_CONFIG_PATH", appdata / "PhonePane" / "config.json")
    calls = []
    monkeypatch.setattr(launcher, "is_admin", lambda: True)
    monkeypatch.setattr(launcher, "hide_own_console", lambda: False)
    monkeypatch.setattr(launcher, "ensure_firewall_rule", lambda: None)
    monkeypatch.setattr(logsetup, "setup", lambda **kw: None)
    monkeypatch.setattr(launcher, "cmd_setup", lambda: calls.append("setup") or 0)
    monkeypatch.setattr(launcher, "cmd_connect", lambda *a: calls.append("connect") or 0)
    return appdata, calls


def test_a_fresh_pc_opens_the_setup_checklist(fresh):
    appdata, calls = fresh
    assert launcher.main([]) == 0
    assert calls == ["setup"]
    assert not (appdata / "PhonePane").exists()


def test_a_paired_phone_connects_straight_away(fresh):
    appdata, calls = fresh
    config.save_config({"udid": "00008150-0001"})
    assert launcher.main([]) == 0
    assert calls == ["connect"]


def test_settings_from_phonepane_are_kept(fresh):
    appdata, calls = fresh
    old = appdata / "PhonePane" / "config.json"
    old.parent.mkdir()
    old.write_text(json.dumps({"udid": "00008150-0001"}), encoding="utf-8")
    assert launcher.main([]) == 0
    assert calls == ["connect"]  # the paired phone came along: no setup again


def test_a_new_process_reads_its_own_appdata(tmp_path):
    """The real import-time path in a separate process with an empty %APPDATA%: nothing there."""
    env = dict(os.environ, APPDATA=str(tmp_path))
    code = "from phonyscreen import config; print(config.CONFIG_PATH); print(config.load_config())"
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    lines = out.stdout.strip().splitlines()
    assert Path(lines[0]).parent.parent == tmp_path and lines[1] == "{}"


def _anchor(heading: str) -> str:
    """GitHub's anchor for a Markdown heading."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def test_the_guide_has_a_section_for_every_step():
    guide = (ROOT / "docs" / "SETUP.md").read_text(encoding="utf-8")
    anchors = {_anchor(h) for h in re.findall(r"^## (.+)$", guide, re.M)}
    for step in setupwin.default_steps():
        assert step.guide in anchors, step.key
        assert setupwin.guide_url(step) == f"{setupwin.GUIDE_URL}#{step.guide}"
    assert setupwin.GUIDE_URL == "https://github.com/froglead-master/PhonyScreen/blob/main/docs/SETUP.md"
    for img in re.findall(r'src="(img/[^"]+)"', guide):
        assert (ROOT / "docs" / img).exists(), img


def test_trust_and_developer_mode_show_what_to_tap():
    import pygame

    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    from phonyscreen import style

    style.reset()
    steps = {s.key: s for s in setupwin.default_steps()}
    assert steps["trust"].art == ("trust",) and steps["devmode"].art == ("devmode",)
    assert steps["notify"].art == ("share",) and steps["notify"].optional
    assert [k for k, s in steps.items() if s.optional] == ["notify"]  # the only step setup finishes without
    for kind, ui in (("trust", 1.0), ("devmode", 1.5), ("share", 1.25)):
        img = setupwin.phone_art(kind, ui)
        assert img.get_size() == (round(setupwin.ART_W * ui), round(setupwin.ART_H * ui))
        blue = sum(1 for x in range(0, img.get_width(), 2) for y in range(0, img.get_height(), 2)
                   if img.get_at((x, y))[:3] == setupwin.IOS_BLUE)
        assert blue > 10  # the ring around what to tap
    pygame.quit()
