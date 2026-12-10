"""Which kinds of input the PC has (Settings > Shortcuts shows those by default; owner 2026-12-10)."""

from phonyscreen import inputdevices as d

HID, MOUSE = d.RIM_TYPEHID, d.RIM_TYPEMOUSE
G = "#{4d1e55b2-f16f-11cf-88cb-001111000030}"
# The owner's Surface (2026-12-10, from Raw Input's device list): touchpad, touchscreen, keyboard, no mouse
SURFACE = [
    (HID, r"\\?\Microsoft HID RID\000D_0005\1", 0x0D, 0x05),  # a virtual touch pad
    (HID, r"\\?\HID#MSHW0468&Col01#3&164d2e9c&0&0000" + G, 0x0D, 0x04),  # the touchscreen
    (HID, r"\\?\HID#MSHW0238&Col06#3&868ecb2&0&0005" + G, 0x0D, 0x05),  # the touchpad
    (HID, r"\\?\HID#MSHW0238&Col02#3&868ecb2&0&0001" + G, 0x0D, 0x0F),
    (HID, r"\\?\HID#HID_DEVICE_SYSTEM_VHF&Col01#4&da574a1&0&0000" + G, 0x01, 0x0D),
    (MOUSE, r"\\?\HID#MSHW0238&Col05#3&868ecb2&0&0004#{378de44c-56ef-11d1-bc8c-00a0c91405dd}", 0, 0),  # its pointer
    (1, r"\\?\HID#Target_SAM&Category_HID&Col01#5&155fe92f&0&0000#{884b96c3-56ef-11d1-bc8c-00a0c91405dd}", 0, 0),
]


def test_the_owners_surface():
    assert d.classify(SURFACE, 0xC1) == (d.TOUCHPAD, d.TOUCH)  # its touchpad's pointer isn't a mouse


def test_a_usb_mouse_counts_and_virtual_ones_dont():
    usb = (MOUSE, r"\\?\HID#VID_046D&PID_C52B&MI_01&Col01#8&2b7c1f6&0&0000#{378de44c-56ef-11d1-bc8c-00a0c91405dd}", 0, 0)
    rdp = (MOUSE, r"\\?\Root#RDP_MOU#0000#{378de44c-56ef-11d1-bc8c-00a0c91405dd}", 0, 0)
    assert d.classify(SURFACE + [usb], 0xC1) == (d.MOUSE, d.TOUCHPAD, d.TOUCH)
    assert d.classify(SURFACE + [rdp], 0xC1) == (d.TOUCHPAD, d.TOUCH)
    assert d.classify([usb], 0) == (d.MOUSE,)  # a desktop


def test_touch_needs_a_ready_touch_digitizer():
    assert d.TOUCH not in d.classify([], 0x01)  # not ready
    assert d.TOUCH not in d.classify([], 0x84)  # pen only
    assert d.TOUCH in d.classify([], 0x82)  # an external touch monitor
    assert d.classify(SURFACE[:1], 0) == ()  # only the virtual touch pad: nothing


def test_parent_groups_collections():
    a = r"\\?\HID#MSHW0238&Col05#3&868ecb2&0&0004#{x}"
    b = r"\\?\HID#MSHW0238&Col06#3&868ecb2&0&0005#{y}"
    assert d.parent(a) == d.parent(b) == "mshw0238#3&868ecb2&0"


def test_detect_never_raises():
    assert isinstance(d.detect(), tuple)
