"""Scheduler decisions and loop handling in core.memory.scheduler."""

import threading
from datetime import datetime

import pytest

from core.log import APP_LOGS
from core.memory import index as memory_index
from core.memory import scheduler as memory_scheduler


def tick_settings(**memory_overrides):
    memory = {
        "enabled": True,
        "schedule": "0 3 * * *",
        "window_end": "06:00",
        "idle_minutes": 10,
        "llm": False,
    }
    memory.update(memory_overrides)
    return {"memory": memory, "response_language": "auto"}


@pytest.fixture()
def fake_threads(monkeypatch):
    """Capture scheduler threads instead of starting them."""
    started = []

    class FakeThread:
        def __init__(self, target=None, args=(), daemon=None, name=None):
            started.append(
                {"target": target, "args": args, "daemon": daemon, "name": name}
            )

        def start(self):
            return None

    monkeypatch.setattr(memory_scheduler.threading, "Thread", FakeThread)
    return started


def prepare_tick(monkeypatch, settings, now):
    import core.settings

    monkeypatch.setattr(core.settings, "load_settings", lambda: settings)
    monkeypatch.setattr(memory_scheduler, "now_local", lambda: now)


def test_cron_start_minutes_parses_plain_and_rejects_stepped_schedules():
    assert memory_scheduler._cron_start_minutes("0 3 * * *") == 180
    assert memory_scheduler._cron_start_minutes("*/30 3 * * *") == 0
    assert memory_scheduler._cron_start_minutes("bad") == 0
    assert memory_scheduler._cron_start_minutes("not a valid cron expression") == 0


def test_due_today_reads_meta_dates(engine):
    now = datetime(2026, 11, 23, 3, 0)
    with memory_index._session() as connection:
        assert memory_scheduler._due_today(connection, now) is False
        memory_index._set_meta(connection, "due_date", "2026-11-23")
        assert memory_scheduler._due_today(connection, now) is True
        memory_index._set_meta(connection, "last_run_date", "2026-11-23")
        assert memory_scheduler._due_today(connection, now) is False


def test_last_schedule_match_minutes_finds_today_and_handles_errors(monkeypatch):
    monday = datetime(2026, 11, 23, 3, 15)
    assert memory_scheduler._last_schedule_match_minutes(monday, "0 3 * * *") == 180
    assert memory_scheduler._last_schedule_match_minutes(monday, "0 5 * * *") == -1
    assert memory_scheduler._last_schedule_match_minutes(monday, "invalid") == -1

    import core.schedule_store

    def explode(*_args):
        raise RuntimeError("boom")

    monkeypatch.setattr(core.schedule_store, "cron_matches", explode)
    assert memory_scheduler._last_schedule_match_minutes(monday, "0 3 * * *") == -1


def test_scheduler_tick_starts_a_run_at_the_scheduled_minute(
    engine, monkeypatch, fake_threads
):
    engine.MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    now = datetime(2026, 11, 23, 3, 0)
    prepare_tick(monkeypatch, tick_settings(), now)
    monkeypatch.setattr(memory_scheduler, "idle_seconds", lambda: 99_999)
    monkeypatch.setattr(memory_scheduler, "is_running", lambda: False)

    memory_scheduler.scheduler_tick()

    with memory_index._session() as connection:
        assert memory_index._get_meta(connection, "due_key") == "2026-11-23 03:00"
        assert memory_index._get_meta(connection, "due_date") == ""
    assert any(entry.get("event") == "memory.due" for entry in APP_LOGS)
    assert len(fake_threads) == 1
    assert fake_threads[0]["target"] is memory_scheduler._run_from_scheduler
    assert fake_threads[0]["args"][1] == "th"
    assert fake_threads[0]["name"] == "memory-run"
    assert fake_threads[0]["daemon"] is True


def test_scheduler_tick_uses_thai_for_auto_language(engine, monkeypatch, fake_threads):
    engine.MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    settings = tick_settings()
    settings["response_language"] = "en"
    prepare_tick(monkeypatch, settings, datetime(2026, 11, 23, 3, 0))
    monkeypatch.setattr(memory_scheduler, "idle_seconds", lambda: 99_999)
    monkeypatch.setattr(memory_scheduler, "is_running", lambda: False)

    memory_scheduler.scheduler_tick()
    assert fake_threads[0]["args"][1] == "en"


def test_scheduler_tick_falls_back_to_end_of_day_for_a_bad_window(
    engine, monkeypatch, fake_threads
):
    engine.MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    now = datetime(2026, 11, 23, 3, 0)
    prepare_tick(monkeypatch, tick_settings(window_end="01:00"), now)
    monkeypatch.setattr(memory_scheduler, "idle_seconds", lambda: 99_999)
    monkeypatch.setattr(memory_scheduler, "is_running", lambda: False)

    memory_scheduler.scheduler_tick()
    assert len(fake_threads) == 1


def test_scheduler_tick_clears_a_stale_due_date_after_the_window(
    engine, monkeypatch, fake_threads
):
    engine.MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    with memory_index._session() as connection:
        memory_index._set_meta(connection, "due_date", "2026-11-23")
    prepare_tick(monkeypatch, tick_settings(), datetime(2026, 11, 23, 7, 0))
    monkeypatch.setattr(memory_scheduler, "idle_seconds", lambda: 99_999)
    monkeypatch.setattr(memory_scheduler, "is_running", lambda: False)

    memory_scheduler.scheduler_tick()

    with memory_index._session() as connection:
        assert memory_index._get_meta(connection, "due_date") == ""
    assert fake_threads == []


def test_scheduler_tick_waits_for_idle_time(engine, monkeypatch, fake_threads):
    engine.MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    with memory_index._session() as connection:
        memory_index._set_meta(connection, "due_date", "2026-11-23")
    prepare_tick(monkeypatch, tick_settings(), datetime(2026, 11, 23, 3, 10))
    monkeypatch.setattr(memory_scheduler, "idle_seconds", lambda: 60)
    monkeypatch.setattr(memory_scheduler, "is_running", lambda: False)

    memory_scheduler.scheduler_tick()

    with memory_index._session() as connection:
        assert memory_index._get_meta(connection, "due_date") == "2026-11-23"
    assert fake_threads == []


def test_scheduler_tick_catches_up_inside_the_window(engine, monkeypatch, fake_threads):
    engine.MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    prepare_tick(monkeypatch, tick_settings(), datetime(2026, 11, 23, 5, 0))
    monkeypatch.setattr(memory_scheduler, "idle_seconds", lambda: 0)
    monkeypatch.setattr(memory_scheduler, "is_running", lambda: False)

    memory_scheduler.scheduler_tick()

    with memory_index._session() as connection:
        assert memory_index._get_meta(connection, "due_date") == "2026-11-23"
    assert any(
        entry.get("message") == "Memory consolidation became due (catch-up)"
        for entry in APP_LOGS
    )
    assert fake_threads == []


def test_scheduler_tick_skips_while_a_run_is_active(engine, monkeypatch, fake_threads):
    engine.MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    prepare_tick(monkeypatch, tick_settings(), datetime(2026, 11, 23, 3, 0))
    monkeypatch.setattr(memory_scheduler, "is_running", lambda: True)
    monkeypatch.setattr(memory_scheduler, "idle_seconds", lambda: 99_999)

    memory_scheduler.scheduler_tick()
    assert fake_threads == []


def test_scheduler_tick_logs_redacted_errors(engine, monkeypatch):
    monkeypatch.setattr(
        memory_scheduler,
        "_cron_start_minutes",
        lambda _schedule: (_ for _ in ()).throw(
            RuntimeError("failed with ?api_key=super-secret-value")
        ),
    )

    import core.settings

    monkeypatch.setattr(core.settings, "load_settings", lambda: tick_settings())
    memory_scheduler.scheduler_tick()

    entry = next(
        item
        for item in reversed(APP_LOGS)
        if item.get("event") == "memory.scheduler_error"
    )
    assert "super-secret-value" not in entry["details"]["error"]
    assert "api_key=••••••••" in entry["details"]["error"]


def test_run_from_scheduler_runs_and_swallows_errors(engine, monkeypatch):
    calls = []
    monkeypatch.setattr(engine, "run", lambda **kwargs: calls.append(kwargs))
    memory_scheduler._run_from_scheduler({"memory": {}}, "en")
    assert calls == [
        {"trigger": "schedule", "settings": {"memory": {}}, "language": "en"}
    ]

    def fail(**_kwargs):
        raise RuntimeError("run failed")

    monkeypatch.setattr(engine, "run", fail)
    memory_scheduler._run_from_scheduler({"memory": {}}, "en")


def test_start_scheduler_is_idempotent_and_runs_the_loop(engine, monkeypatch):
    engine.MEMORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(memory_scheduler, "_SCHEDULER_STARTED", False)
    monkeypatch.setattr(memory_scheduler, "_SCHEDULER_LOCK", threading.Lock())
    threads = []

    class FakeThread:
        def __init__(self, target=None, daemon=None, name=None):
            threads.append({"target": target, "daemon": daemon, "name": name})

        def start(self):
            return None

    monkeypatch.setattr(memory_scheduler.threading, "Thread", FakeThread)

    memory_scheduler.start_scheduler()
    memory_scheduler.start_scheduler()

    assert len(threads) == 1
    assert threads[0]["name"] == "memory-scheduler"
    assert threads[0]["daemon"] is True
    assert any(entry.get("event") == "memory.scheduler" for entry in APP_LOGS)

    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if "tick" in sleeps:
            raise StopIteration

    def failing_tick():
        sleeps.append("tick")
        raise RuntimeError("tick failed")

    monkeypatch.setattr(memory_scheduler.time, "sleep", fake_sleep)
    monkeypatch.setattr(memory_scheduler, "scheduler_tick", failing_tick)

    with pytest.raises(StopIteration):
        threads[0]["target"]()

    assert sleeps[0] == 5
    assert "tick" in sleeps
    assert sleeps[-1] == 20
