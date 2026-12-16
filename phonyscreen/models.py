"""Real iPhone shapes: the display corner radius and physical size for the connected phone.

The phone tells us its screen size in pixels (DisplayService); that is enough to pick the model
family. Corner radii are what iOS itself reports (``UIScreen._displayCornerRadius``, in points),
as collected in kylebshr/ScreenCorners from real devices; the owner's iPhone 17 was checked on the
phone (App Switcher cards are drawn with the display's corner radius; docs/FINDINGS.md). A screen
size not in the table falls back to the newest family's proportions.
"""

from __future__ import annotations

from typing import Optional

# (short px, long px) -> (corner radius in points, scale px per point, families)
DISPLAYS: dict[tuple[int, int], tuple[float, int, str]] = {
    (1125, 2436): (39.0, 3, "iPhone X, XS, 11 Pro"),
    (1242, 2688): (39.0, 3, "iPhone XS Max, 11 Pro Max"),
    (828, 1792): (41.5, 2, "iPhone XR, 11"),
    (1080, 2340): (44.0, 3, "iPhone 12 mini, 13 mini"),
    (1170, 2532): (47.33, 3, "iPhone 12, 13, 14, 16e"),
    (1284, 2778): (53.33, 3, "iPhone 12 Pro Max, 13 Pro Max, 14 Plus"),
    (1179, 2556): (55.0, 3, "iPhone 14 Pro, 15, 15 Pro, 16"),
    (1290, 2796): (55.0, 3, "iPhone 14 Pro Max, 15 Plus, 15 Pro Max, 16 Plus"),
    (1206, 2622): (62.0, 3, "iPhone 16 Pro, 17, 17 Pro"),
    (1260, 2736): (62.0, 3, "iPhone Air"),
    (1320, 2868): (62.0, 3, "iPhone 16 Pro Max, 17 Pro Max"),
}
DEFAULT_DISPLAY = (1206, 2622)
PPI = 460  # every iPhone with a 3x OLED screen since the iPhone 12 (Pro Max included); 2x LCD: 326
PPI_2X = 326

_current: tuple[int, int] = DEFAULT_DISPLAY


def set_display(size: Optional[tuple[int, int]]) -> None:
    """Remember the connected phone's screen size in pixels (either orientation)."""
    global _current
    if size and min(size) > 0:
        _current = (min(size), max(size))


def display() -> tuple[int, int]:
    return _current


def _entry(size: tuple[int, int]) -> tuple[float, int, str]:
    key = (min(size), max(size))
    if key in DISPLAYS:
        return DISPLAYS[key]
    r, scale, _ = DISPLAYS[DEFAULT_DISPLAY]  # unknown: same proportions as the newest family
    return r * key[0] / DEFAULT_DISPLAY[0], scale, "iPhone"


def corner_fraction(size: Optional[tuple[int, int]] = None) -> float:
    """The screen's corner radius as a fraction of its short side."""
    s = size or _current
    r_pt, scale, _ = _entry(s)
    return r_pt * scale / min(s)


def family(size: Optional[tuple[int, int]] = None) -> str:
    return _entry(size or _current)[2]


def model_name(product_type: Optional[str]) -> str:
    """The phone's own model ("iPhone18,3" -> "iPhone 17"), from pymobiledevice3's device table. Settings >
    Connection used to show ``family()``, every model sharing the screen size (owner 2026-12-10: "iPhone
    16 Pro, 17, 17 Pro" for an iPhone 17, and no 18 Pro). Unknown to the table: the raw identifier."""
    if not product_type:
        return family()
    try:
        from pymobiledevice3.irecv_devices import IRECV_DEVICES
    except ImportError:
        return product_type
    for dev in IRECV_DEVICES:
        if dev.product_type == product_type:
            return dev.display_name.split(" (")[0]  # "iPhone 18 Pro Max (US)" -> "iPhone 18 Pro Max"
    return product_type


def phone_line(product_type: Optional[str], version: Optional[str], build: Optional[str]) -> str:
    """The iPhone's model and iOS version for the log, once per connection ("iPhone 17, iOS 27.3 (24C69)"; owner:
    it answers on the spot whether the iPhone has updated). A part not known is said so, never guessed (no
    ``family()`` here: the screen size isn't the model)."""
    model = model_name(product_type) if product_type else "iPhone (model not known)"
    ios = f"iOS {version}" if version else "iOS version not known"
    return f"{model}, {ios}" + (f" ({build})" if version and build else "")


def screen_height_inches(size: Optional[tuple[int, int]] = None) -> float:
    """Physical height of the phone's screen (portrait)."""
    s = size or _current
    scale = _entry(s)[1]
    return max(s) / (PPI if scale == 3 else PPI_2X)
