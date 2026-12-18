"""Settings › Input and General: key caps never run into their words, and labelled choices get even room above them
(owner 2026-12-15, from a screenshot of the installed 0.7.3 at 150 %: "Ctrl + Shift + 3" ran into its label, "Copy,
paste" touched its first cap, "Shortcut keys" and "Copy photos as" sat tight under the row above)."""

import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame  # noqa: E402
import pytest  # noqa: E402

from phonyscreen import chrome, panel, style, viewer  # noqa: E402

SCALES = (1.0, 1.25, 1.5)
MODES = ("both", "fkeys")  # Ctrl + numbers, F keys only


@pytest.fixture(autouse=True)
def _fonts():
    style.init_pygame()
    style.reset()
    style.set_theme("dark")
    yield
    style.reset()


def drawn(page: str, ui: float, mode: str = "both") -> tuple[panel.SettingsPanel, pygame.Surface]:
    """The whole page drawn at once (a panel as tall as it needs), as the window draws it."""
    lay = chrome.compute((420, 912), 15, ui, panel_open=True)
    settings = dict(viewer.DEFAULT_SETTINGS)
    settings["shortcut_keys"] = mode
    info = {"connected": True, "status_short": "Connected", "shortcut_keys": mode,
            "captures": r"C:\Users\me\Pictures\PhonyScreen", "inputs_found": ("mouse", "touchpad", "touchscreen")}
    sp = panel.SettingsPanel(page=page)
    surf = pygame.Surface((lay.size[0], 6000), pygame.SRCALPHA)
    sp.draw(surf, pygame.Rect(lay.panel.x, 0, lay.panel.w, 6000), ui, settings, info)
    return sp, surf


def check_caps_rows(sp: panel.SettingsPanel, ui: float) -> int:
    """Every row with key caps and words: apart by CAPS_GAP when side by side, the caps under the words otherwise.
    Every row is looked at before it fails, so the message names all that touch."""
    gap = round(panel.CAPS_GAP * ui)
    checked, bad = 0, []
    for row, parts in sp.placed:
        if "caps" not in parts or "label" not in parts:
            continue
        caps, label = parts["caps"], parts["label"]
        name = row.label if row.kind == "key" else row.label + " / " + row.value  # the keys / the action
        side_by_side = caps.top < label.bottom and label.top < caps.bottom
        if caps.colliderect(label):
            bad.append((name, "overlap"))
        elif side_by_side:
            room = label.left - caps.right if row.kind == "key" else caps.left - label.right
            if room < gap - 1:
                bad.append((name, f"{room} px apart, at least {gap}"))
        elif not (row.kind == "action" and caps.top >= label.bottom):
            bad.append((name, "caps neither beside nor under the words"))
        checked += 1
    assert not bad, f"at {ui:.0%}: {bad}"
    return checked


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("ui", SCALES)
def test_key_caps_never_touch_their_words(ui, mode):
    sp, _surf = drawn("Input", ui, mode)
    assert check_caps_rows(sp, ui) >= 12  # the gesture rows with keys and every More keys row
    rows = {row.label: parts for row, parts in sp.placed}
    assert "Ctrl + Shift + 3" in rows and "Copy, paste" in rows


def test_the_screenshot_row_says_it_short():
    assert ("Ctrl + Shift + 3", "iPhone's screenshot") in panel.KEYS


@pytest.mark.parametrize("ui", SCALES)
def test_long_words_wrap_and_caps_move_under(monkeypatch, ui):
    """Twice the longest words of today (the case translations will hit): the words wrap, right-aligned, the row
    grows; an action's caps go under its name. Never smaller text, never touching."""
    longest = max(len(words) for words in (w for _k, w in panel.more_keys("both")))
    long_words = ("Takes the iPhone's own screenshot into its Photos library" + " again" * 10)[:2 * longest]
    keys = tuple(("Ctrl + Shift + 3", long_words) if isinstance(k, tuple) and k[0] == "Ctrl + Shift + 3" else k
                 for k in panel.KEYS)
    monkeypatch.setattr(panel, "KEYS", keys)
    acts = tuple(("Copy and paste between the PC and the iPhone",) + a[1:] if a[0] == "Copy, paste" else a
                 for a in panel.ACTIONS)
    monkeypatch.setattr(panel, "ACTIONS", acts)
    for mode in MODES:
        sp, _surf = drawn("Input", ui, mode)
        check_caps_rows(sp, ui)
        row = next(parts for r, parts in sp.placed if r.kind == "key" and r.label == "Ctrl + Shift + 3")
        one_line = style.font(max(11, round(12.5 * ui))).get_linesize()
        assert row["label"].h > 1.5 * one_line  # wrapped onto more lines
        copy = next(parts for r, parts in sp.placed if r.kind == "action" and r.label.startswith("Copy and paste"))
        assert copy["caps"].top >= copy["label"].bottom  # under the name
        right = max(p["label"].right for r, p in sp.placed if r.kind == "key")
        assert row["label"].right == right  # right-aligned like the others


def ink_gap_above(surf: pygame.Surface, label: pygame.Rect) -> int:
    """Pixels of panel between a label's first ink and the nearest ink above it (across the label's width)."""
    bg = style.PANEL[:3]

    def inked(x, y, limit):
        c = surf.get_at((x, y))[:3]
        return max(abs(a - b) for a, b in zip(c, bg)) > limit

    top = next(y for y in range(label.top, label.bottom) if any(inked(x, y, 40) for x in range(label.left, label.right)))
    y = top - 1
    while y > 0 and not any(inked(x, y, 12) for x in range(label.left, label.right, 2)):
        y -= 1
    return top - y - 1


@pytest.mark.parametrize("ui", SCALES)
def test_labelled_choices_have_even_room_above(ui):
    """"Shortcut keys" (under a key row) as much as "Right-click" (under a note); "Copy photos as" (under the
    screenshots folder's path) as much as "Theme" (under a note)."""
    for page, tight, normal in (("Input", "Shortcut keys", "Right-click"), ("General", "Copy photos as", "Theme")):
        sp, surf = drawn(page, ui)
        labels = {row.label: parts["label"] for row, parts in sp.placed if row.kind == "seg"}
        a, b = ink_gap_above(surf, labels[tight]), ink_gap_above(surf, labels[normal])
        assert abs(a - b) <= 1, (page, ui, tight, a, normal, b)


@pytest.mark.parametrize("ui", (1.0, 1.25, 1.5, 1.75, 2.0))
@pytest.mark.parametrize("theme", ("dark", "light"))
def test_switches_keep_clear_of_their_words(ui, theme):
    """Every switch on every page, 100-200 % (owner 2026-12-18, the 22 px switch): its words end at least the gap
    before it, and the switch sits level with the words' first line, never under them."""
    style.set_theme(theme)
    seen = 0
    for page in panel.PAGES:
        sp, _surf = drawn(page, ui)
        for row, parts in sp.placed:
            if row.kind != "toggle":
                continue
            seen += 1
            words, switch = parts["label"], parts["switch"]
            assert switch.left - words.right >= round(14 * ui) - 1, (page, row.label, ui)
            assert words.top <= switch.centery <= words.top + panel.text_px(ui) + round(6 * ui), (page, row.label, ui)
    assert seen >= 15


@pytest.mark.parametrize("ui", (1.0, 1.25, 1.5, 1.75, 2.0))
@pytest.mark.parametrize("theme", ("dark", "light"))
def test_choice_bars_fit_and_their_words_fit_their_segments(ui, theme):
    """Every choice bar on every page (the 26 px segmented control, owner's pick B, 2026-12-18): inside the page's
    column, under its label, and each segment's words inside it with room to spare."""
    style.set_theme(theme)
    seen = 0
    for page in panel.PAGES:
        sp, _surf = drawn(page, ui)
        for row, parts in sp.placed:
            if row.kind != "seg":
                continue
            seen += 1
            bar, label = parts["bar"], parts["label"]
            assert sp._content.left <= bar.left and bar.right <= sp._content.right, (page, row.label, ui)
            assert bar.top >= label.bottom, (page, row.label, ui)
            texts = [t for _k, t, _e in row.options]
            f = style.font(panel.segmented.label_px(ui))
            for t, r in zip(texts, panel.segmented.segment_rects(bar, texts, ui)):
                assert f.size(t)[0] <= r.w - round(4 * ui), (page, row.label, t, ui)
    assert seen >= 10
