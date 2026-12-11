"""The apps' icons for notifications, on disk (appicons.py, polish pass 2026-12-11): fetched over the
mirror's connection once per app (again after a day), saved small and rounded, never outside their folder."""

import asyncio
import io
import os
import threading
import time

import pytest
from PIL import Image

from phonyscreen import appicons


def square_png(size=180, color=(200, 30, 30, 255)):
    buf = io.BytesIO()
    Image.new("RGBA", (size, size), color).save(buf, "PNG")
    return buf.getvalue()


def test_file_names_stay_in_the_folder():
    assert appicons.file_name("com.apple.MobileSMS") == "com.apple.MobileSMS.png"
    assert appicons.file_name("../../evil") == "_.._evil.png"
    assert "/" not in appicons.file_name("a/b\\c:d") and "\\" not in appicons.file_name("a/b\\c:d")
    assert appicons.file_name("") is None and appicons.file_name("...") is None


def test_saved_icons_are_small_and_rounded():
    img = Image.open(io.BytesIO(appicons.rounded_png(square_png())))
    assert img.size == (appicons.SIZE, appicons.SIZE)
    assert img.getpixel((0, 0))[3] == 0  # the corner is cut
    assert img.getpixel((appicons.SIZE // 2, appicons.SIZE // 2))[3] == 255


class FakeSpringBoard:
    calls: list = []
    icons: dict = {}

    def __init__(self, rsd):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get_icon_pngdata(self, bundle):
        FakeSpringBoard.calls.append(bundle)
        png = FakeSpringBoard.icons.get(bundle)
        if png is None:
            raise RuntimeError("no such app")
        return png


@pytest.fixture
def phone(monkeypatch):
    import pymobiledevice3.services.springboard as sbmod

    monkeypatch.setattr(sbmod, "SpringBoardServicesService", FakeSpringBoard)
    FakeSpringBoard.calls, FakeSpringBoard.icons = [], {"com.x": square_png()}
    loop = asyncio.new_event_loop()
    th = threading.Thread(target=loop.run_forever, daemon=True)
    th.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    th.join(2)


def wait_for(cond, timeout=5.0):
    t = time.monotonic()
    while not cond():
        assert time.monotonic() - t < timeout
        time.sleep(0.01)


def test_fetched_once_saved_and_announced(tmp_path, phone):
    connected = {"on": False}
    arrived = []
    cache = appicons.IconCache(lambda: (phone, object()) if connected["on"] else None, tmp_path, arrived.append)
    assert cache.path("com.x") is None and cache.needs("com.x")
    cache.want("com.x")  # not connected: kept for later
    assert FakeSpringBoard.calls == []
    connected["on"] = True
    cache.retry()
    wait_for(lambda: arrived == ["com.x"])
    assert cache.path("com.x") == tmp_path / "com.x.png" and not cache.needs("com.x")
    cache.want("com.x")  # fresh: not fetched again
    time.sleep(0.05)
    assert FakeSpringBoard.calls == ["com.x"]
    old = time.time() - appicons.MAX_AGE - 10  # a day later it is fetched again
    os.utime(tmp_path / "com.x.png", (old, old))
    assert cache.needs("com.x")


def test_a_failed_fetch_waits_before_the_next_try(tmp_path, phone):
    cache = appicons.IconCache(lambda: (phone, object()), tmp_path)
    cache.want("com.missing")
    wait_for(lambda: "com.missing" in cache._failed)
    assert cache.path("com.missing") is None and not cache.needs("com.missing")
    assert list(tmp_path.iterdir()) == []


def test_surface_loads_the_file(tmp_path):
    import pygame

    pygame.init()
    (tmp_path / "com.x.png").write_bytes(appicons.rounded_png(square_png()))
    cache = appicons.IconCache(lambda: None, tmp_path)
    s = cache.surface("com.x", 40)
    assert s is not None and s.get_size() == (40, 40)
    assert cache.surface("com.none", 40) is None
