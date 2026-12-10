"""QR codes in the phone's picture: what the chip says, what may be opened, finding a code in a real
decoded frame, and where its chip goes when the picture is turned."""

from __future__ import annotations

import av
import numpy as np
import pygame
import zxingcpp

from phonyscreen import qrscan


def test_only_web_links_open() -> None:
    assert qrscan.link_of("https://example.com/a?b=1") == "https://example.com/a?b=1"
    assert qrscan.link_of("  http://example.com  ") == "http://example.com"
    for bad in ("file:///C:/Windows/system32/calc.exe", "javascript:alert(1)", "ms-settings:", "example.com",
                "https://", "https://exa mple.com", "WIFI:S:Home;T:WPA;P:secret;;", r"\server\share"):
        assert qrscan.link_of(bad) is None, bad


def test_labels_say_where_a_link_goes() -> None:
    assert qrscan.label_of("https://www.example.com/very/long/path?x=1") == "example.com"
    assert qrscan.label_of("https://evil.example.net/@good.com") == "evil.example.net"
    assert qrscan.label_of("WIFI:S:Home Net;T:WPA;P:secret;;") == "Wi-Fi: Home Net"
    assert qrscan.label_of("a" * 50).endswith("…") and len(qrscan.label_of("a" * 50)) == 34


def _frame_with_code(text: str, at: tuple[int, int], size: tuple[int, int] = (1206, 2622)) -> av.VideoFrame:
    code = np.array(zxingcpp.create_barcode(text.encode(), zxingcpp.BarcodeFormat.QRCode).to_image(scale=8))
    rgb = np.full((size[1], size[0], 3), 250, np.uint8)
    x, y = at
    rgb[y:y + code.shape[0], x:x + code.shape[1]] = code[..., None]
    return av.VideoFrame.from_ndarray(rgb, format="rgb24").reformat(format="yuv420p")


def test_finds_a_code_in_a_decoded_frame() -> None:
    frame = _frame_with_code("https://example.com/hello", (300, 900))
    gray = qrscan.luma(frame, (1206, 2622))
    assert gray.shape == (1311, 603)
    codes = qrscan.scan(gray)
    assert [t for t, _ in codes] == ["https://example.com/hello"]
    (x0, y0) = codes[0][1][0]
    assert abs(x0 * 2 - 300) < 40 and abs(y0 * 2 - 900) < 40


def test_scanner_reports_and_forgets(monkeypatch) -> None:
    sc = qrscan.QrScanner()
    frame = _frame_with_code("hello there", (100, 100))
    sc.offer(frame, (1206, 2622), 1, 10.0)
    for _ in range(200):
        if not sc._busy:
            break
        pygame.time.wait(10)
    assert sc.found is not None and sc.found.text == "hello there" and sc.found.link is None
    sc.offer(frame, (1206, 2622), 1, 20.0)  # the same frame again: not scanned
    assert not sc._busy
    sc.tick(qrscan.time.monotonic() + 60)  # no new pictures (a still screen): the chip stays
    assert sc.found is not None
    blank = av.VideoFrame.from_ndarray(np.full((2622, 1206, 3), 250, np.uint8), format="rgb24").reformat(format="yuv420p")
    sc.offer(blank, (1206, 2622), 2, 30.0)
    for _ in range(200):
        if not sc._busy:
            break
        pygame.time.wait(10)
    sc.tick(qrscan.time.monotonic() + qrscan.KEEP + 0.1)  # a newer picture without it: gone after KEEP
    assert sc.found is None


def test_chip_box_follows_rotation() -> None:
    screen = pygame.Rect(10, 20, 603, 1311)  # the picture shown at half size
    corners = ((100, 200), (300, 200), (300, 400), (100, 400))
    r = qrscan.to_window(corners, (1206, 2622), 0, screen)
    assert (r.x, r.y, r.w, r.h) == (60, 120, 100, 100)
    land = pygame.Rect(10, 20, 1311, 603)
    r = qrscan.to_window(corners, (1206, 2622), 90, land)  # turned clockwise: the code moves to the top right
    assert r.x > 10 + 1311 // 2 and r.y < 20 + 603 // 2
