"""How big the phone is drawn (owner's pick "Sizes C" with B's presets).

Heights here are the phone picture's height in PHYSICAL pixels: the viewer is per-monitor DPI
aware, so Windows' scaling (125 %, 150 % ...) never stretches the picture; a "sharp" size is an
exact fraction of the phone's own pixels (½ of 2622 = 1311 px), which looks crisp at any scaling.

- Presets (one row in Settings, smallest to largest; owner 2026-12-10): Small / Medium / Large are a
  share of the room on the monitor, moved to the nearest sharp size (an exact ½ ⅓ ¼ of the phone's
  pixels) when one is within SNAP and fits, so text is crisp on most screens without a separate
  "Sharp" choice (``preset_heights``). Actual size: the screen as big as the real phone, from the
  monitor's physical size; None when the monitor doesn't report a believable one.
- Until v0.2.1 the sharp sizes were their own row ("sharp2" .. "sharp4"); ``OLD_SHARP`` maps a saved
  one to the preset that is that size on the owner's laptop.
- Mode "" is a free size (``size`` = share of the room), saved by the Ctrl + / Ctrl - shortcuts
  of earlier versions (dropped 2026-12-02: they didn't work on the owner's Turkish keyboard, and
  the owner doesn't need them).
- ``plan`` turns a target height into the decoder's output size. The same function predicts the
  picture size for the window, so the window can take its new size before a frame arrives.
"""

from __future__ import annotations

from typing import Optional

from phonyscreen import models

PRESETS = {"small": 0.5, "medium": 0.7, "large": 0.88}
SNAP = 0.15  # a preset takes a sharp size this close to its share (relative to the share)
OLD_SHARP = {"sharp1": "large", "sharp2": "large", "sharp3": "medium", "sharp4": "small"}
MIN_H = 360
EDGE_MARGIN = 12  # keep this far from the monitor's edges


MINI_SHARE = 0.40  # mini mode: the phone is 40 % of the monitor's height by default (a third felt small to the owner)
MINI_SHARES = (0.25, 0.60)  # the range of Settings > Tray and mini mode > Size
MINI_MIN = 300  # ... but at least this tall (x Windows' scaling): the slim pill's buttons must fit


def mini_height(work_h: int, avail: int, ui: float, share: float = MINI_SHARE) -> int:
    """The phone picture's height in mini mode: ``share`` of the monitor's work area (the setting)."""
    share = min(MINI_SHARES[1], max(MINI_SHARES[0], share))
    return min(avail, max(round(MINI_MIN * max(1.0, ui)), round(work_h * share)))


def min_height(ui: float) -> int:
    """Smallest phone picture: the pill bar's buttons must fit across it at Windows' scaling."""
    return round(MIN_H * max(1.0, ui))


def available(work_h: int, chrome_h: int, bz: int) -> int:
    """Largest picture height that fits the monitor's work area."""
    return max(MIN_H, work_h - chrome_h - 2 * bz - EDGE_MARGIN)


def actual_height(raw_dpi: Optional[float], display: Optional[tuple[int, int]] = None) -> Optional[int]:
    if not raw_dpi:
        return None
    return round(models.screen_height_inches(display) * raw_dpi)


def sharp_heights(content_h: int, avail: int) -> list[tuple[int, int]]:
    """(k, height) for the exact fractions 1/k of the phone's pixels that fit."""
    return [(k, round(content_h / k)) for k in (1, 2, 3, 4) if MIN_H <= round(content_h / k) <= avail]


def preset_heights(content_h: int, avail: int) -> dict[str, tuple[int, int]]:
    """Small / Medium / Large: (height, k) with k > 0 when the height is the sharp 1/k of the phone's
    pixels. Each takes the sharp size nearest its share when that is within SNAP and fits; two
    presets never take the same one (the nearer keeps it, the other keeps its share), so they
    stay distinct and in order."""
    sharp = sharp_heights(content_h, avail)
    out: dict[str, tuple[int, int]] = {}
    for mode, share in PRESETS.items():
        t = max(MIN_H, min(avail, round(avail * share)))
        best = min(sharp, key=lambda kh: abs(kh[1] - t), default=None)
        out[mode] = (best[1], best[0]) if best and abs(best[1] - t) <= SNAP * t else (t, 0)
    modes = list(PRESETS)
    for a, b in zip(modes, modes[1:]):
        (ha, ka), (hb, kb) = out[a], out[b]
        if ka and ka == kb:  # both took the same sharp size: the one farther from its share lets go
            ta, tb = (max(MIN_H, min(avail, round(avail * PRESETS[m]))) for m in (a, b))
            loser = a if abs(ha - ta) / ta > abs(hb - tb) / tb else b
            out[loser] = (ta if loser == a else tb, 0)
    return out


def target_height(mode: str, fraction: float, content_h: int, avail: int, actual: Optional[int]) -> int:
    """The picture height for a saved size setting."""
    mode = OLD_SHARP.get(mode, mode)
    if mode in PRESETS:
        h = preset_heights(content_h, avail)[mode][0]
    elif mode == "actual" and actual:
        h = actual
    elif mode == "fit":
        h = avail
    else:
        h = round(avail * fraction)
    return max(MIN_H, min(avail, h))


def plan(w: int, h: int, cw: int, ch: int, target_h: int) -> tuple[int, int, int, int, bool]:
    """Decoder output for a frame w x h whose visible part is cw x ch, scaled so the visible part
    is about ``target_h`` tall: (out_w, out_h, view_w, view_h, sharp). Sharp = an exact 1/k of the
    phone's pixels (every size is scaled with the area filter, mirror.LeanDecoder._replan)."""
    s = min(1.0, target_h / max(1, ch))
    k = max(1, round(1 / s))
    if abs(ch / k - target_h) <= 1.0:
        out_w, out_h = max(2, round(w / k)), max(2, round(h / k) // 2 * 2)
        return out_w, out_h, min(out_w, round(cw / k)), min(out_h, round(ch / k)), True
    out_w = max(64, round(w * s / 2) * 2)
    s = out_w / w  # keep the aspect ratio exact
    out_h = max(2, int(h * s) // 2 * 2)
    return out_w, out_h, min(out_w, round(cw * s)), min(out_h, round(ch * s)), False
