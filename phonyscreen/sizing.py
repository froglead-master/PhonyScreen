"""How big the phone is drawn (owner's pick "Sizes C" with B's presets).

Heights here are the phone picture's height in PHYSICAL pixels: the viewer is per-monitor DPI
aware, so Windows' scaling (125 %, 150 % ...) never stretches the picture; a "sharp" size is an
exact fraction of the phone's own pixels (½ of 2622 = 1311 px), which looks crisp at any scaling.

- Presets: Small / Medium / Large (a share of the room on the monitor) and Actual size (the
  screen as big as the real phone, from the monitor's physical size; None when the monitor
  doesn't report a believable one).
- Free resize (the pill bar's grip) snaps to the sharp sizes, Actual size and Fit height.
- ``plan`` turns a target height into the decoder's output size. The same function predicts the
  picture size for the window, so the window can take its new size before a frame arrives.
"""

from __future__ import annotations

from typing import Optional

from phonyscreen import models

PRESETS = {"small": 0.5, "medium": 0.7, "large": 0.88}
MIN_H = 360
SNAP_PX = 14  # snap when the dragged height is this close (x Windows' scaling)
EDGE_MARGIN = 12  # keep this far from the monitor's edges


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


def snap_targets(content_h: int, avail: int, actual: Optional[int]) -> list[tuple[str, str, int]]:
    """(mode, label, height) the grip snaps to."""
    out = [(f"sharp{k}", "Sharp " + ("1:1" if k == 1 else f"1/{k}"), h) for k, h in sharp_heights(content_h, avail)]
    if actual and MIN_H <= actual <= avail:
        out.append(("actual", "Actual size", actual))
    out.append(("fit", "Fit height", avail))
    return out


def snap(h: int, targets: list[tuple[str, str, int]], ui: float) -> tuple[int, str, Optional[str]]:
    """The height after snapping, its mode ("" = free) and the label to show."""
    tol = SNAP_PX * ui
    best = min(targets, key=lambda t: abs(t[2] - h), default=None)
    if best is not None and abs(best[2] - h) <= tol:
        return best[2], best[0], best[1]
    return h, "", None


def target_height(mode: str, fraction: float, content_h: int, avail: int, actual: Optional[int]) -> int:
    """The picture height for a saved size setting."""
    if mode in PRESETS:
        h = round(avail * PRESETS[mode])
    elif mode == "actual" and actual:
        h = actual
    elif mode.startswith("sharp") and mode[5:].isdigit():
        h = round(content_h / int(mode[5:]))
    elif mode == "fit":
        h = avail
    else:
        h = round(avail * fraction)
    return max(MIN_H, min(avail, h))


def plan(w: int, h: int, cw: int, ch: int, target_h: int) -> tuple[int, int, int, int, bool]:
    """Decoder output for a frame w x h whose visible part is cw x ch, scaled so the visible part
    is about ``target_h`` tall: (out_w, out_h, view_w, view_h, sharp). Sharp = an exact 1/k of the
    phone's pixels (scaled with an area filter, so text stays crisp)."""
    s = min(1.0, target_h / max(1, ch))
    k = max(1, round(1 / s))
    if abs(ch / k - target_h) <= 1.0:
        out_w, out_h = max(2, round(w / k)), max(2, round(h / k) // 2 * 2)
        return out_w, out_h, min(out_w, round(cw / k)), min(out_h, round(ch / k)), True
    out_w = max(64, round(w * s / 2) * 2)
    s = out_w / w  # keep the aspect ratio exact
    out_h = max(2, int(h * s) // 2 * 2)
    return out_w, out_h, min(out_w, round(cw * s)), min(out_h, round(ch * s)), False
