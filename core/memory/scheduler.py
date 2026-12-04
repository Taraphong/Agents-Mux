"""Scheduler: decide when the nightly consolidation is due and start it."""

from __future__ import annotations

import threading
import time
from datetime import datetime
from typing import Any

from .config import now_local, settings_from
from .index import _get_meta, _session, _set_meta, ensure_storage
from .runtime import (
    _SCHEDULER_LOCK,
    _SCHEDULER_STARTED,
    idle_seconds,
    is_running,
    log,
)
from .text import _redact

__all__ = ["scheduler_tick", "start_scheduler"]


def _minutes(text: str) -> int:
    """Convert an ``HH:MM`` string to minutes after midnight."""
    hour, minute = text.split(":")
    return int(hour) * 60 + int(minute)


def _cron_start_minutes(schedule: str) -> int:
    """Minute-of-day of a cron schedule, or 0 when the fields are not plain.

    ``*/30 3 * * *`` is a valid expression whose minute field is not a number;
    reading it with int() used to raise on every scheduler tick.
    """
    fields = str(schedule).split()
    if len(fields) != 5:
        return 0
    try:
        return int(fields[1]) * 60 + int(fields[0])
    except ValueError:
        return 0


def _due_today(connection: Any, now: datetime) -> bool:
    """Whether the nightly run is due today but has not happened yet."""
    last_date = _get_meta(connection, "last_run_date")
    if last_date == now.strftime("%Y-%m-%d"):
        return False
    return _get_meta(connection, "due_date") == now.strftime("%Y-%m-%d")


def _last_schedule_match_minutes(now: datetime, schedule: str) -> int:
    """Minute-of-day of the schedule's latest occurrence today, or -1.

    Walking backwards from the current minute respects restricted weekday
    fields and stepped minute fields such as ``*/30``, which reading the hour
    and minute with ``int()`` cannot. The scan is bounded by the current time,
    so a schedule that only fires on Mondays never catches up on a Tuesday.
    """
    try:
        from core.schedule_store import cron_matches

        for minute in range(now.hour * 60 + now.minute, -1, -1):
            moment = now.replace(
                hour=minute // 60, minute=minute % 60, second=0, microsecond=0
            )
            if cron_matches(schedule, moment):
                return minute
    except Exception:
        return -1
    return -1


def scheduler_tick() -> None:
    """Run one scheduler decision; separated so it can be tested directly."""
    try:
        # Lazy imports keep this module importable before the core package.
        from core.schedule_store import cron_matches
        from core.settings import load_settings

        settings = load_settings()
        config = settings_from(settings)
        if not config["enabled"]:
            return
        # A fresh installation has no database yet. Create it here so the meta
        # reads below do not fail on every tick until someone opens the page.
        ensure_storage()
        now = now_local()
        minute_key = now.strftime("%Y-%m-%d %H:%M")
        today_text = now.strftime("%Y-%m-%d")
        start_minutes = _cron_start_minutes(config["schedule"])
        end_minutes = _minutes(config["window_end"])
        if end_minutes <= start_minutes:
            end_minutes = 23 * 60 + 59
        now_minutes = now.hour * 60 + now.minute
        with _session() as connection:
            if (
                cron_matches(config["schedule"], now)
                and _get_meta(connection, "due_key") != minute_key
            ):
                _set_meta(connection, "due_key", minute_key)
                _set_meta(connection, "due_date", today_text)
                log(
                    "memory.due",
                    "Memory consolidation became due",
                    schedule=config["schedule"],
                )
            # Catch-up: a phone asleep at the scheduled minute (or a server
            # started inside the window) still consolidates once it is awake.
            if (
                _get_meta(connection, "due_date") != today_text
                and _get_meta(connection, "last_run_date") != today_text
                and now_minutes <= end_minutes
                and _last_schedule_match_minutes(now, config["schedule"]) != -1
            ):
                _set_meta(connection, "due_date", today_text)
                log(
                    "memory.due",
                    "Memory consolidation became due (catch-up)",
                    schedule=config["schedule"],
                )
            if not _due_today(connection, now) or is_running():
                return
            if now_minutes > end_minutes:
                _set_meta(connection, "due_date", "")
                return
            if idle_seconds() < int(config["idle_minutes"]) * 60:
                return
            _set_meta(connection, "due_date", "")
        language = str(settings.get("response_language") or "auto")
        if language == "auto":
            language = "th"
        threading.Thread(
            target=_run_from_scheduler,
            args=(settings, language),
            daemon=True,
            name="memory-run",
        ).start()
    except Exception as exc:  # noqa: BLE001 - a tick must never kill the loop
        log(
            "memory.scheduler_error",
            "The memory scheduler tick failed",
            error=_redact(str(exc))[:300],
        )


def _run_from_scheduler(settings: dict[str, Any], language: str) -> None:
    """Execute a scheduled run outside the scheduler thread."""
    from . import run

    try:
        run(trigger="schedule", settings=settings, language=language)
    except Exception:
        pass


def start_scheduler() -> None:
    """Start the memory scheduler loop once per process."""
    global _SCHEDULER_STARTED
    with _SCHEDULER_LOCK:
        if _SCHEDULER_STARTED:
            return
        _SCHEDULER_STARTED = True

    def loop() -> None:
        time.sleep(5)
        while True:
            try:
                scheduler_tick()
            except Exception:
                pass
            time.sleep(20)

    threading.Thread(target=loop, daemon=True, name="memory-scheduler").start()
    log("memory.scheduler", "Memory scheduler started")
