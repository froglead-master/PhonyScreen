"""The picture buffer (phonyscreen/pacing.py; Settings > About > Developer, on by default): the iPhone's own rhythm
back from pictures that arrive a little early or late, held no longer than needed and never over 50 ms."""

import threading
import time
import types

import pytest

from phonyscreen import mirror, pacing, panel, viewer

TICKS = 400  # of the RTP clock per picture, 60 a second


def feed(late, start_ts=1000, t0=100.0, hz=24000.0, ready=0.004):
    """Pictures sent every 60th of a second, arriving ``late[i]`` seconds later. [(sent, arrived, ready, due)]"""
    p, out = pacing.Pacer(), []
    for i, d in enumerate(late):
        sent = t0 + i / 60
        p.note(sent + d, (start_ts + round(i * hz / 60)) & 0xFFFFFFFF)
        out.append((sent, sent + d, sent + d + ready, p.due(sent + d + ready)))
    return out


def test_even_arrivals_are_never_held():
    assert all(due == ready for _, _, ready, due in feed([0.005 + 0.004 * (i % 3) for i in range(300)]))


def test_pairs_come_out_evenly():
    """Two at a time, the first of each pair 17 ms late: shown a 60th of a second apart again."""
    out = feed([0.0167 if i % 2 == 0 else 0.0 for i in range(300)])[60:]
    steps = [b[3] - a[3] for a, b in zip(out, out[1:])]
    assert min(steps) > 0.014 and max(steps) < 0.020
    assert max(due - ready for _, _, ready, due in out) < 0.025  # no longer than they need


def test_never_held_longer_than_the_cap():
    late = [0.0 if i % 10 else 0.4 for i in range(400)]
    late = [max(late[j] - (i - j) / 60 for j in range(max(0, i - 30), i + 1)) for i in range(400)]  # in order
    assert all(0 <= due - ready <= pacing.CAP + 1e-9 for _, _, ready, due in feed([max(0.0, x) for x in late]))


def test_holding_ends_once_the_arrivals_are_even_again():
    out = feed([0.0167 if i % 2 == 0 else 0.0 for i in range(200)] + [0.0] * 200)
    assert any(due > ready for _, _, ready, due in out[:200])
    assert all(due == ready for _, _, ready, due in out[200 + 130:])  # two seconds later


def test_timestamps_wrap_and_streams_restart():
    pairs = [0.0167 if i % 2 == 0 else 0.0 for i in range(200)]
    near_the_end = feed(pairs, start_ts=2**32 - 100 * TICKS)
    assert [round(x[3], 6) for x in near_the_end] == [round(x[3], 6) for x in feed(pairs)]
    p = pacing.Pacer()
    for i in range(100):
        p.note(10 + i / 60 + (i % 2) * 0.0167, 5000 + i * TICKS)
    assert p.delay
    p.note(12.0, 3_000_000_000)  # a new stream counts from anywhere
    assert p.due(12.01) == 12.01


def test_a_clock_we_dont_know_holds_nothing():
    """If a later iOS counts differently (90,000 a second is usual for video), pictures show as they come."""
    out = feed([0.0] * 300, hz=90000.0)
    assert all(due == ready for _, _, ready, due in out[60:])
    p = pacing.Pacer()
    p.note(1.0, None)
    assert p.due(1.5) == 1.5


# -- through the decoder's thread ---------------------------------------------------------------------------
class Plane(bytes):
    line_size = 12


class Frame:
    def __init__(self, n):
        self.n = n

    def reformat(self, **_):
        return types.SimpleNamespace(planes=[Plane(bytes([self.n % 256]) * 24)])


class Codec:
    def decode(self, packet):
        time.sleep(0.002)
        return [Frame(int(bytes(packet)))]


def decoder(buffer):
    got = []
    srv = types.SimpleNamespace(
        stats=mirror.Stats(), picture_buffer=buffer, frame_ts=0, target_height=2, recorder=None, last_av_frame=None,
        last_feed_t=0.0, feed_since=0.0, dirty_since=0.0, _on_decode_error_from_worker=lambda: None,
        deliver=lambda data, *a: got.append((data[0], time.perf_counter())))
    d = object.__new__(mirror.LeanDecoder)
    d._server, d._codec, d._planned_for, d._interp = srv, Codec(), 2, "AREA"
    d.out_w, d.out_h, d.view_w, d.view_h = 4, 2, 4, 2
    d._q, d._last_shown, d._stop = mirror.queue.Queue(), 0.0, threading.Event()
    d._pacer, d._shelf = pacing.Pacer(), None
    d._thread = threading.Thread(target=d._run, daemon=True)
    d._thread.start()
    return d, srv, got


def send_pairs(d, srv, first, count):
    for i in range(first, first + count, 2):
        for n in (i, i + 1):  # both at once
            srv.frame_ts = n * TICKS
            d.feed(str(n).encode())
        time.sleep(2 / 60)


def settled(d):
    end = time.perf_counter() + 5
    while (not d._q.empty() or (d._shelf is not None and not d._shelf.empty)) and time.perf_counter() < end:
        time.sleep(0.005)
    time.sleep(0.05)


def test_off_shows_pictures_at_once_and_skips_as_before():
    d, srv, got = decoder(False)
    send_pairs(d, srv, 0, 40)
    settled(d)
    d.close()
    assert d._shelf is None and not srv.stats.held_ms
    assert srv.stats.skipped >= 15 and len(got) == 40 - srv.stats.skipped


def test_on_shows_every_picture_in_order():
    d, srv, got = decoder(True)
    send_pairs(d, srv, 0, 100)
    settled(d)
    d.close()
    shown = [n for n, _ in got]
    assert shown == sorted(shown) and len(shown) + srv.stats.skipped == 100
    assert srv.stats.skipped <= 10  # (none, unless the test PC itself stalls for 0.1 s; off, about half)
    assert 5 < max(srv.stats.held_ms) <= 1000 * pacing.CAP + 0.01  # the second of a pair waited for its turn


def test_turned_off_midway_keeps_the_order():
    d, srv, got = decoder(True)
    send_pairs(d, srv, 0, 40)
    srv.picture_buffer = False
    send_pairs(d, srv, 40, 20)
    srv.picture_buffer = True
    send_pairs(d, srv, 60, 20)
    settled(d)
    d.close()
    assert [n for n, _ in got] == sorted(n for n, _ in got) and got[-1][0] == 79


def test_closing_with_pictures_waiting_ends_the_thread():
    d, srv, _ = decoder(True)
    send_pairs(d, srv, 0, 40)
    d.close()
    assert not d._thread.is_alive() and not d._shelf._thread.is_alive()


# -- the switch ---------------------------------------------------------------------------------------------
def test_switch_is_in_the_developer_section_and_on():
    assert viewer.DEFAULT_SETTINGS["smooth_picture"] is True
    assert mirror.LeanMirror.picture_buffer is True
    open_rows = [r.key for r in panel.page_rows("About", {"open_folds": {"developer"}})]
    assert "smooth_picture" in open_rows
    assert "smooth_picture" not in [r.key for r in panel.page_rows("About", {})]


@pytest.mark.parametrize("saved, on", [
    ({}, True),  # a first start
    ({"scroll": 0.5, "stats": True}, True),  # settings saved by an earlier version
    ({"picture_buffer": False}, True),  # saved by the test build where it was off without being chosen
    ({"smooth_picture": False}, False),  # turned off: stays off
    ({"smooth_picture": True}, True),
])
def test_saved_settings_get_the_new_default_unless_turned_off(saved, on):
    """In the window's settings and for a new connection (it reads the saved ones itself)."""
    assert viewer.load_settings(saved)["smooth_picture"] is on
    assert mirror.smooth_picture(saved) is on


@pytest.mark.parametrize("packet, ts", [(bytes([0x80, 0xE0]) + bytes(2) + (123456).to_bytes(4, "big") + bytes(8), 123456),
                                        (bytes([0x80, 200]) + bytes(26), None)])
def test_the_iphones_timestamp_is_read_from_video_packets_only(packet, ts):
    import asyncio

    m = object.__new__(mirror.LeanMirror)
    seen = []

    class Transport:
        async def recv(self):
            if seen:
                raise asyncio.CancelledError
            seen.append(1)
            return packet

    async def base(self, transport):
        await transport.recv()

    real = mirror.vs.VncStreamServer._udp_recv_and_pipe
    mirror.vs.VncStreamServer._udp_recv_and_pipe = base
    try:
        asyncio.run(m._udp_recv_and_pipe(Transport()))
    finally:
        mirror.vs.VncStreamServer._udp_recv_and_pipe = real
    assert m.frame_ts == ts
