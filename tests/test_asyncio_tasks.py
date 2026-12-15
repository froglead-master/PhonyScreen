"""Background asyncio tasks (2026-12-15): "Task was destroyed but it is pending!" in the owner's log named no
task, so the handler names it now (logsetup.describe_task), and work started without a kept reference is
held until it ends (keep.py), so the garbage collector can't end it mid-way."""

import asyncio
import gc
import logging
import threading

import pytest

from phonyscreen import appicons, keep, logsetup


def destroyed_records(caplog):
    return [r for r in caplog.records if "Task was destroyed" in r.getMessage()]


async def stuck_somewhere():
    await asyncio.get_running_loop().create_future()  # a future only this coroutine holds: never done


async def outer_waits():
    await stuck_somewhere()


def test_a_destroyed_task_is_named_without_paths(caplog):
    loop = asyncio.new_event_loop()
    loop.set_exception_handler(logsetup.asyncio_exception_handler)

    async def start():
        asyncio.ensure_future(outer_waits()).set_name("icon-fetch")  # dropped at once
        await asyncio.sleep(0.01)

    try:
        with caplog.at_level(logging.ERROR, logger="phonyscreen"):
            loop.run_until_complete(start())
            gc.collect()
    finally:
        loop.close()
    recs = destroyed_records(caplog)
    assert len(recs) == 1
    msg = recs[0].getMessage()
    assert "'icon-fetch'" in msg and "outer_waits" in msg and "test_asyncio_tasks.py" in msg
    assert "\\" not in msg and "/" not in msg  # file names only, never a path (the user's home folder)


def test_a_live_task_says_where_it_waits():
    loop = asyncio.new_event_loop()
    try:
        async def check():
            t = asyncio.ensure_future(outer_waits())
            t.set_name("restart")
            await asyncio.sleep(0.01)
            text = logsetup.describe_task(t)
            t.cancel()
            return text

        text = loop.run_until_complete(check())
    finally:
        loop.close()
    assert text.startswith("task 'restart': outer_waits at test_asyncio_tasks.py:")
    assert "waiting in stuck_somewhere at test_asyncio_tasks.py:" in text


def test_a_plain_future_and_a_missing_task_are_fine(caplog):
    loop = asyncio.new_event_loop()
    try:
        fut = loop.create_future()
        assert logsetup.describe_task(fut) == "Future"
        with caplog.at_level(logging.ERROR, logger="phonyscreen"):
            logsetup.asyncio_exception_handler(loop, {"message": "something"})
        assert caplog.records[-1].getMessage() == "asyncio: something"
    finally:
        loop.close()


@pytest.fixture
def running_loop():
    loop = asyncio.new_event_loop()
    loop.set_exception_handler(logsetup.asyncio_exception_handler)
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    yield loop
    for task in asyncio.all_tasks(loop):
        loop.call_soon_threadsafe(task.cancel)
    loop.call_soon_threadsafe(loop.stop)
    t.join(5)
    loop.close()


def settle(loop):
    asyncio.run_coroutine_threadsafe(asyncio.sleep(0.05), loop).result(5)


def test_without_keep_a_dropped_threadsafe_task_is_destroyed(running_loop, caplog):
    """Why keep.py exists: the same start as the app icons' fetch before 2026-12-15, the future dropped."""
    with caplog.at_level(logging.ERROR, logger="phonyscreen"):
        asyncio.run_coroutine_threadsafe(outer_waits(), running_loop).add_done_callback(lambda f: None)
        settle(running_loop)
        gc.collect()
        settle(running_loop)
    assert len(destroyed_records(caplog)) == 1


def test_keep_holds_it_until_it_ends(running_loop, caplog):
    before = keep.held()
    with caplog.at_level(logging.ERROR, logger="phonyscreen"):
        fut = keep.keep(asyncio.run_coroutine_threadsafe(outer_waits(), running_loop))
        del fut
        settle(running_loop)
        gc.collect()
        settle(running_loop)
    assert destroyed_records(caplog) == []
    assert keep.held() == before + 1
    for task in asyncio.all_tasks(running_loop):
        running_loop.call_soon_threadsafe(task.cancel)
    settle(running_loop)
    assert keep.held() == before  # let go once done


def test_app_icon_fetch_survives_the_garbage_collector(running_loop, caplog, tmp_path, monkeypatch):
    """The owner's log: the error came 0.3 s after a notification arrived (an icon fetch starts then)."""
    async def fetch(self, rsd):
        await outer_waits()

    monkeypatch.setattr(appicons.IconCache, "_fetch", fetch)
    cache = appicons.IconCache(lambda: (running_loop, object()), folder=tmp_path)
    with caplog.at_level(logging.ERROR, logger="phonyscreen"):
        cache.want("com.example.app")
        settle(running_loop)
        gc.collect()
        settle(running_loop)
    assert destroyed_records(caplog) == []
