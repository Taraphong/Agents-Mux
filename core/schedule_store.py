"""Scheduled jobs and the cron matcher.

The job list is one JSON file guarded by a process lock; the cron helpers are
pure so the scheduler loop can ask them about any local time.
"""

import json
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from core.config import SCHEDULE_FILE
from core.filelock import file_lock
from core.live import publish as publish_live_change


class _ScheduleStoreLock:
    """Thread lock plus a cross-process flock around load-modify-write.

    ``os.replace`` in :func:`save_schedules` keeps readers from seeing torn
    JSON, but two processes sharing one schedule file could still load the
    same list and overwrite each other's changes. Every mutation path goes
    through this lock (re-entrant per thread) so the reload inside the lock
    always sees the other process's latest save. The lock file is separate
    from ``SCHEDULE_LOCK_FILE``, which the scheduler election holds for the
    process lifetime.
    """

    def __init__(self) -> None:
        self._thread_lock = threading.RLock()
        self._local = threading.local()

    def __enter__(self) -> "_ScheduleStoreLock":
        self._thread_lock.acquire()
        depth = getattr(self._local, "depth", 0)
        if depth == 0:
            lock_path = Path(f"{SCHEDULE_FILE}.store.lock")
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            self._local.context = file_lock(lock_path)
            self._local.context.__enter__()
        self._local.depth = depth + 1
        return self

    def __exit__(self, *exc: Any) -> None:
        depth = getattr(self._local, "depth", 1) - 1
        self._local.depth = depth
        if depth <= 0:
            context = getattr(self._local, "context", None)
            if context is not None:
                context.__exit__(*exc)
                self._local.context = None
        self._thread_lock.release()


SCHEDULE_LOCK = _ScheduleStoreLock()
_ERROR_KIND_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,60}")


def safe_error_kind(value: Any) -> str:
    """Reduce a stored failure to a category that is safe to return.

    ``last_error`` used to hold exception text, and the whole job list is
    returned by /api/schedules. Only a bare identifier survives, so old files
    that still contain a message report "error" instead of leaking it.
    """
    text = str(value or "").strip()
    if not text:
        return ""
    return text if _ERROR_KIND_RE.fullmatch(text) else "error"


def load_schedules() -> list[dict[str, Any]]:
    """Load the scheduled jobs list, tolerating a missing or broken file."""
    if not SCHEDULE_FILE.exists():
        return []
    try:
        data = json.loads(SCHEDULE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, list):
        return []
    for job in data:
        if isinstance(job, dict) and "last_error" in job:
            job["last_error"] = safe_error_kind(job["last_error"])
    return data


def save_schedules(jobs: list[dict[str, Any]]) -> None:
    """Write the scheduled jobs list to disk atomically.

    Writes to a temp file in the same directory, then os.replace()s it into
    place so a crash or power cut mid-write cannot leave broken JSON. Every
    other store in this project uses this atomic pattern; this one did not.
    """
    payload = json.dumps(jobs, ensure_ascii=False, indent=2)
    temp_path = SCHEDULE_FILE.with_name(f".{SCHEDULE_FILE.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp_path.write_text(payload, encoding="utf-8")
        os.replace(temp_path, SCHEDULE_FILE)
        try:
            dir_fd = os.open(os.path.dirname(str(SCHEDULE_FILE)) or ".", os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            # Directory fsync is not supported on every platform; the replace
            # itself still guarantees atomicity for readers.
            pass
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
    # A saved job or a finished run changes the schedule a page is showing.
    publish_live_change("schedule")


def cron_values(
    field: str, minimum: int, maximum: int, alias_max: int | None = None
) -> set[int]:
    """Expand one cron field into concrete values, rejecting malformed input."""
    upper = alias_max if alias_max is not None else maximum
    values: set[int] = set()
    for part in str(field).split(","):
        match = re.fullmatch(r"(\*|\d+(?:-\d+)?)(?:/(\d+))?", part.strip())
        if not match:
            raise ValueError(f"Invalid cron field: {part}")
        base, step_text = match.group(1), match.group(2)
        step = int(step_text) if step_text else 1
        if step < 1:
            raise ValueError("A cron step must be greater than 0")
        if base == "*":
            start, end = minimum, upper
        elif "-" in base:
            start_text, end_text = base.split("-", 1)
            start, end = int(start_text), int(end_text)
            if start > end:
                raise ValueError(
                    "Invalid cron range (the first value must not exceed the last)"
                )
        else:
            start = int(base)
            # "N/step" (e.g. 0/5) starts at N and repeats every step, while a
            # bare "N" is a single value. Treating both as N silently turned
            # "0/5" into "minute 0 only".
            end = upper if step_text else start
        if start > end:
            raise ValueError(
                "Invalid cron range (the first value must not exceed the last)"
            )
        if start < minimum or end > upper:
            raise ValueError(f"The cron value must be between {minimum} and {upper}")
        values.update(range(start, end + 1, step))
    if not values:
        raise ValueError("Empty cron value")
    if alias_max is not None:
        # Cron accepts both 0 and 7 for Sunday.
        values = {minimum if value == alias_max else value for value in values}
    if min(values) < minimum or max(values) > maximum:
        raise ValueError(f"The cron value must be between {minimum} and {maximum}")
    return values


def validate_cron(expression: str) -> str:
    """Validate a five-field cron expression and return it normalized."""
    aliases = {"@hourly": "0 * * * *", "@daily": "0 0 * * *", "@midnight": "0 0 * * *"}
    expression = aliases.get(str(expression).strip().lower(), str(expression).strip())
    fields = expression.split()
    if len(fields) != 5:
        raise ValueError(
            "A cron expression needs 5 fields, for example */5 * * * * or 0 9 * * 1-5"
        )
    for field, minimum, maximum, alias_max in zip(
        fields, (0, 0, 1, 1, 0), (59, 23, 31, 12, 6), (None, None, None, None, 7)
    ):
        cron_values(field, minimum, maximum, alias_max)
    return expression


def cron_matches(expression: str, now: datetime) -> bool:
    """Return whether a cron expression fires at the given local time."""
    minute, hour, day_of_month, month, day_of_week = validate_cron(expression).split()
    if now.minute not in cron_values(minute, 0, 59):
        return False
    if now.hour not in cron_values(hour, 0, 23):
        return False
    if now.month not in cron_values(month, 1, 12):
        return False
    dom_matches = now.day in cron_values(day_of_month, 1, 31)
    dow_matches = ((now.weekday() + 1) % 7) in cron_values(day_of_week, 0, 6, 7)
    # Standard cron ORs day-of-month and day-of-week when both are restricted.
    if day_of_month.strip() == "*" or day_of_week.strip() == "*":
        return dom_matches and dow_matches
    return dom_matches or dow_matches


def update_schedule(job_id: str, **changes: Any) -> None:
    """Apply field changes to one scheduled job and save the list."""
    with SCHEDULE_LOCK:
        jobs = load_schedules()
        for job in jobs:
            if job.get("id") == job_id:
                job.update(changes)
                break
        save_schedules(jobs)
