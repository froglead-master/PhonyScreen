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
    assert [k for k, s in steps.items() if s.optional] == ["notify", "hello"]  # setup finishes without these
    for kind, ui in (("trust", 1.0), ("devmode", 1.5), ("share", 1.25)):
        img = setupwin.phone_art(kind, ui)
        assert img.get_size() == (round(setupwin.ART_W * ui), round(setupwin.ART_H * ui))
        blue = sum(1 for x in range(0, img.get_width(), 2) for y in range(0, img.get_height(), 2)
                   if img.get_at((x, y))[:3] == setupwin.IOS_BLUE)
        assert blue > 10  # the ring around what to tap
    pygame.quit()


def test_only_steps_that_can_wait_are_listed():
    """2026-12-12 (owner, installed 0.5.0): "Administrator rights" ticked itself off, telling them nothing.
    Admin and the firewall are settled before the checklist opens; each listed step has a real check."""
    keys = [s.key for s in setupwin.default_steps()]
    assert "admin" not in keys and "firewall" not in keys
    assert set(launcher.setup_checks({})) == set(keys)
    for step in setupwin.default_steps():
        if step.key in ("image", "wifi"):  # PhonyScreen does these: the page says there's nothing to do
            assert step.body[0].startswith("Nothing to do"), step.key


def test_a_zip_copy_says_it_asks_for_admin(monkeypatch):
    monkeypatch.setattr(launcher, "USE_SERVICE", False)
    monkeypatch.setattr(launcher.sys, "platform", "win32")
    assert launcher.setup_notes() == [launcher.ZIP_ADMIN_NOTE]
    monkeypatch.setattr(launcher, "USE_SERVICE", True)
    assert launcher.setup_notes() == []


def test_step_details_stay_in_their_column():
    import pygame

    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    from phonyscreen import style

    style.reset()
    style.set_theme("dark")
    flow = setupwin.SetupFlow({})
    for st in flow.steps:
        st.state, st.detail = "done", "A detail far too long for the column it sits in, " * 3
    win = setupwin.SetupWindow(flow)
    surf = pygame.Surface((setupwin.W, setupwin.H))
    win.draw(surf, 0)
    x = setupwin.LEFT_W + 4  # just right of the column's edge: the page's background only
    assert {tuple(surf.get_at((x, y)))[:3] for y in range(60, setupwin.H - 100)} == {style.PANEL[:3]}


def test_the_first_click_on_an_inactive_window_counts(monkeypatch):
    from phonyscreen import winwindow

    monkeypatch.delenv("SDL_MOUSE_FOCUS_CLICKTHROUGH", raising=False)
    winwindow.sdl_click_through()
    assert os.environ["SDL_MOUSE_FOCUS_CLICKTHROUGH"] == "1"
    src = (ROOT / "phonyscreen" / "viewer.py").read_text(encoding="utf-8")
    assert src.index("winwindow.sdl_click_through()") < src.index("    style.init_pygame()")  # before SDL reads it
