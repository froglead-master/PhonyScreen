"""Known issue #240: a connection that drops and can't come back. After RECONNECT_STUCK_AFTER of failed tries the
window shows why and Try again / Get help / Report an issue over the blurred picture ("Couldn't reconnect"); the
tries go on, and a connection back takes it away. Under that time nothing changes."""
import asyncio
import os
import threading
import time

os.environ["SDL_VIDEODRIVER"] = "dummy"

import pygame  # noqa: E402

from phonyscreen import config, connectproblem as cp, mirror, style, viewer  # noqa: E402
from tests.test_recovery import WindowMirror  # noqa: E402
from tests.windowloop import deadline, post_quit, wait_until  # noqa: E402


def test_the_rule():
    now = 1000.0
    assert not mirror.reconnect_stuck({}, now)
    base = {"reconnecting": "lost", "error": OSError(), "reconnect_since": now - mirror.RECONNECT_STUCK_AFTER}
    assert mirror.reconnect_stuck(dict(base), now)
    assert not mirror.reconnect_stuck(dict(base, reconnect_since=now - 29.0), now)  # under 30 s: nothing changes
    assert not mirror.reconnect_stuck({k: v for k, v in base.items() if k != "error"}, now)  # a try under way, no
    # failure yet: no reason to show
    assert not mirror.reconnect_stuck({k: v for k, v in base.items() if k != "reconnecting"}, now)  # first start:
    # the "Couldn't connect" screen does it


def test_the_screen_and_its_buttons():
    pygame.init()
    style.reset()  # fonts of an earlier test's window died with its pygame.quit()
    s = pygame.Surface((420, 1000), pygame.SRCALPHA)
    kept: list = []
    hits = viewer.draw_reconnect_failed(s, 40, 420, 912, "Couldn't connect: x", cp.NO_WIFI, retry_in=12.0, keep=kept)
    assert list(hits) == ["retry", "help", "report"]  # Try again is the way out
    assert kept and all(r.bottom <= hits["retry"].top for r in kept)  # the report card keeps clear of why
    hits = viewer.draw_reconnect_failed(s, 40, 420, 912, "", cp.NOT_TRUSTED, retry_in=3.0)
    assert list(hits) == ["setup", "retry", "help", "report"]  # setup is
    hits = viewer.draw_reconnect_failed(s, 40, 420, 912, "Looking for your iPhone again...", cp.NO_WIFI)
    assert list(hits) == ["help", "report"]  # a try is under way: no Try again
    assert all(s.get_rect().contains(r) for r in hits.values())
    small = viewer.draw_reconnect_failed(s, 40, 260, 560, "", cp.NO_WIFI, retry_in=5.0)
    assert all(r.right <= 260 and r.bottom <= 600 for r in small.values())
    # the first start's screen keeps its buttons
    hits = viewer.draw_connecting(s, 40, 420, 912, "", True, 0.0, problem=cp.NO_WIFI, retry_in=12.0)
    assert list(hits) == ["retry", "setup", "help"]


# -- the backend ----------------------------------------------------------------------------------------
class Link:
    """The launcher's Tunnels: the first open works, the ones after the drop fail until ``back`` is set."""

    def __init__(self):
        self.opens = 0
        self.back = threading.Event()
        self.open_times: list[float] = []

    def open(self, set_status):
        self.opens += 1
        self.open_times.append(time.perf_counter())
        if self.opens > 1 and not self.back.is_set():
            raise RuntimeError("Couldn't reach your iPhone over Wi-Fi at 192.168.1.20")
        return ("fd00::1", 1000 + self.opens)

    def close(self):
        pass

    def check(self):
        return None


def run_backend(monkeypatch, box, link, mirrors):
    class Rsd:
        def __init__(self, addr):
            pass

        async def connect(self):
            pass

        async def close(self):
            pass

    class FakeMirror:
        def __init__(self, rsd, target_h):
            self.lost = None
            self._phone_muted = False
            self.frame_seq = 0
            mirrors.append(self)

        async def run(self):
            self.frame_seq = 5  # pictures came
            if len(mirrors) == 1:  # the first connection drops
                await asyncio.sleep(0.05)
                self.lost = "the phone stopped answering (no answer within 5 s)"
                return
            while not box.get("quit"):  # the second one stays up until the window closes
                await asyncio.sleep(0.02)

    monkeypatch.setattr(mirror, "RemoteServiceDiscoveryService", Rsd)
    monkeypatch.setattr(mirror, "LeanMirror", FakeMirror)
    monkeypatch.setattr(config, "load_config", lambda: {})
    t = threading.Thread(target=mirror.run_backend, args=(box, 900, threading.Event(), None, link), daemon=True)
    t.start()
    return t


def watch(box, until, seen):
    """Polls the box like the window does, noting whether "Couldn't reconnect" would show."""
    end = time.monotonic() + 10
    while not until() and time.monotonic() < end:
        seen.append(mirror.reconnect_stuck(box, time.perf_counter()))
        time.sleep(0.01)
    assert until()


def test_back_within_30_s_shows_nothing(monkeypatch):
    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.05,))
    box, link, mirrors, seen = {"status": ""}, Link(), [], []
    t = run_backend(monkeypatch, box, link, mirrors)
    try:
        watch(box, lambda: link.opens >= 4, seen)  # three tries failed
        assert "reconnecting" in box and "error" in box and "reconnect_since" in box
        link.back.set()
        watch(box, lambda: len(mirrors) == 2 and box.get("mirror") is mirrors[1], seen)
        assert "reconnecting" not in box and "error" not in box
        assert not any(seen)  # never "Couldn't reconnect"
    finally:
        box["quit"] = True
        t.join(5)
    assert "reconnect_since" not in box  # the new connection showed pictures: a later drop counts afresh


def test_failing_for_30_s_shows_why_try_again_and_back(monkeypatch):
    monkeypatch.setattr(mirror, "RECONNECT_STUCK_AFTER", 0.3)
    monkeypatch.setattr(mirror, "RECONNECT_DELAYS", (0.05, 60.0))  # the second failed try waits a minute
    box, link, mirrors, seen = {"status": ""}, Link(), [], []
    t = run_backend(monkeypatch, box, link, mirrors)
    try:
        watch(box, lambda: mirror.reconnect_stuck(box, time.perf_counter()), seen)
        assert cp.explain(box["error"]) == cp.NO_WIFI  # why the latest try failed
        assert box["status"] == "Couldn't connect: " + cp.NO_WIFI.text
        watch(box, lambda: box.get("retry_at") is not None and link.opens == 3, seen)  # waiting the minute
        assert box["retry_at"] - time.perf_counter() > 30
        box["retry_now"] = True  # Try again
        t0 = time.perf_counter()
        watch(box, lambda: link.opens == 4, seen)
        assert link.open_times[-1] - t0 < 1.0  # at once, not in a minute
        assert mirror.reconnect_stuck(box, time.perf_counter())  # it failed again: the screen stays
        link.back.set()
        box["retry_now"] = True
        watch(box, lambda: box.get("mirror") is not None and len(mirrors) == 2, seen)
        assert not mirror.reconnect_stuck(box, time.perf_counter())  # connected: the screen is gone
        assert "reconnecting" not in box and "error" not in box
    finally:
        box["quit"] = True
        t.join(5)
    assert not t.is_alive()


# -- the window -------------------------------------------------------------------------------------------
def test_window_shows_why_and_its_buttons_then_the_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "load_config", lambda: {})
    monkeypatch.setattr(config, "update_config", lambda **kw: None)
    monkeypatch.setenv("PHONYSCREEN_NO_RAW_TOUCHPAD", "1")
    first, second = WindowMirror(90), WindowMirror(120)
    calls: dict = {"reconnecting": 0, "failed": 0}
    drawn: dict = {}
    real_failed, real_reconnecting = viewer.draw_reconnect_failed, viewer.draw_reconnecting

    def spy_failed(*a, **k):
        hits = real_failed(*a, **k)
        calls["failed"] += 1
        drawn.update(hits=hits, surf=a[0], problem=a[5])
        return hits

    def spy_reconnecting(*a, **k):
        calls["reconnecting"] += 1
        return real_reconnecting(*a, **k)

    monkeypatch.setattr(viewer, "draw_reconnect_failed", spy_failed)
    monkeypatch.setattr(viewer, "draw_reconnecting", spy_reconnecting)
    reports, opened = [], []

    def save_report(rows, snapshot):
        reports.append(rows)
        raise OSError("no Downloads folder in the test")  # (the card's own tests are in test_report.py)

    monkeypatch.setattr(viewer.problem_report, "save_report", save_report)
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    errors = []

    def click(key):
        r = drawn["hits"][key].move(*drawn["surf"].get_abs_offset())
        for t in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
            pygame.event.post(pygame.event.Event(t, pos=r.center, button=1, touch=False))

    def fake_backend(box, target_h, ready, rsd_addr, prepare):
        def nudge():
            pygame.event.post(pygame.event.Event(viewer.NEWFRAME))

        try:
            box["mirror"] = first
            ready.set()
            nudge()
            wait_until(lambda: first.display_map is not None, what="the first picture")
            # dropped, a try failed, under 30 s: the usual "Reconnecting" over the blurred picture
            box["reconnect_since"] = time.perf_counter()
            box["reconnecting"] = "the phone stopped answering"
            box["error"] = RuntimeError("Couldn't reach your iPhone over Wi-Fi at 192.168.1.20")
            box["status"] = "Couldn't connect: " + cp.NO_WIFI.text
            box["mirror"] = None
            box["retry_at"] = time.perf_counter() + 600
            nudge()
            wait_until(lambda: calls["reconnecting"] >= 3, what="Reconnecting")
            assert calls["failed"] == 0
            box["reconnect_since"] -= 31  # 30 s of failed tries
            wait_until(lambda: "retry" in drawn.get("hits", {}), what="Couldn't reconnect")
            assert drawn["problem"] == cp.NO_WIFI and list(drawn["hits"]) == ["retry", "help", "report"]
            click("retry")
            wait_until(lambda: box.get("retry_now"), what="Try again")
            click("help")
            wait_until(lambda: opened, what="the guide")
            click("report")
            wait_until(lambda: reports, what="the report")
            # a try works: the picture is back, the screen gone
            box.pop("retry_now", None)
            box.pop("retry_at", None)
            box.pop("error")
            box["mirror"] = second
            box.pop("reconnecting")
            nudge()
            wait_until(lambda: second.display_map is not None, what="the new picture")
            n = calls["failed"]
            time.sleep(0.3)
            assert calls["failed"] == n  # not drawn any more
        except Exception as e:  # pragma: no cover
            errors.append(e)
        finally:
            wait_until(post_quit, what="pygame to take the QUIT")

    monkeypatch.setattr(viewer, "run_backend", fake_backend)
    with deadline():
        assert viewer.main([]) == 0
    assert not errors, errors
    assert opened == [cp.guide_url(cp.NO_WIFI)]
    pygame.quit()
