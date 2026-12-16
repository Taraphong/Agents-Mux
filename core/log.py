"""The in-memory and on-disk diagnostic event log.

The rolling window keeps long-running servers off the heap, and every record is
redacted before it is stored.
"""

import json
import logging
import os
import re
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from typing import Any

from flask import g, has_request_context

from core.config import LOG_FILE
from core.env import env_int
from core.live import publish as publish_live_change
from core.redaction import redact_secrets

# The in-memory log is a rolling window: a server that runs for weeks on Termux
# must not keep every event in RAM, so only the newest entries are retained.
APP_LOGS: deque[dict[str, Any]] = deque(
    maxlen=env_int("AI_WEB_LOG_MAX_ENTRIES", 1000, 50)
)
APP_LOG_LOCK = threading.Lock()
LOGGER = logging.getLogger("ai-web")
# The persistent file is trimmed by age so a long-running server does not grow
# it forever. 0 keeps every record, matching the old behaviour.
LOG_RETENTION_DAYS = env_int("AI_WEB_LOG_RETENTION_DAYS", 30, 0)
# Trimming rewrites the whole file, so a busy server checks at most once an hour
# instead of on every event.
LOG_PRUNE_INTERVAL_SECONDS = 3600
_last_prune_at = 0.0
# Each new record carries a number that only grows, so an open page can ask
# for the records after the last one it has instead of the whole list.
_seq = 0
_SEQ_LOCK = threading.Lock()
# Logs are written for many small events; the page is told at most this often.
LOG_SIGNAL_SECONDS = 2.0
_last_log_signal = 0.0
SENSITIVE_LOG_KEY_PATTERN = re.compile(
    r"(?:api[_-]?key|authorization|token|secret|password|passwd|credential|content|prompt|command|stdout|stderr)",
    re.IGNORECASE,
)


def _next_seq() -> int:
    """Return the next record number."""
    global _seq
    with _SEQ_LOCK:
        _seq += 1
        return _seq


def last_seq() -> int:
    """Return the number of the newest record, or 0 before the first one."""
    with _SEQ_LOCK:
        return _seq


def _record_time(line: str) -> datetime | None:
    """Read one stored record's ISO timestamp, or None when it has none."""
    try:
        record = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(record, dict) or not isinstance(record.get("time"), str):
        return None
    try:
        stamp = datetime.fromisoformat(record["time"])
    except ValueError:
        return None
    return stamp if stamp.tzinfo is not None else stamp.astimezone()


def prune_old_logs(now: datetime | None = None) -> int:
    """Drop persisted records older than the retention window and report how many."""
    global _last_prune_at
    _last_prune_at = time.monotonic()
    if LOG_RETENTION_DAYS <= 0 or not LOG_FILE.exists():
        return 0
    cutoff = (now or datetime.now().astimezone()) - timedelta(days=LOG_RETENTION_DAYS)
    kept: list[str] = []
    removed = 0
    try:
        with APP_LOG_LOCK:
            with LOG_FILE.open("r", encoding="utf-8") as handle:
                for line in handle:
                    # A line that cannot be dated is kept: deleting it would lose
                    # the only copy to save nothing in return.
                    stamp = _record_time(line)
                    if stamp is not None and stamp < cutoff:
                        removed += 1
                        continue
                    kept.append(line if line.endswith("\n") else line + "\n")
            if removed:
                # Replace atomically so a crash mid-write cannot truncate the log.
                temp = LOG_FILE.with_name(LOG_FILE.name + ".tmp")
                temp.write_text("".join(kept), encoding="utf-8")
                os.replace(temp, LOG_FILE)
    except OSError as exc:
        LOGGER.warning("Could not prune the persisted log file: %s", exc)
        return 0
    return removed


def load_persisted_logs() -> None:
    """Restore the append-only diagnostic trail after a server restart."""
    prune_old_logs()
    if not LOG_FILE.exists():
        return
    try:
        with LOG_FILE.open("r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict):
                    APP_LOGS.append(record)
    except OSError as exc:
        LOGGER.warning("Could not read the persisted log file: %s", exc)


def log_event(event: str, message: str, **details: Any) -> None:
    """Append a UI-readable diagnostic record without storing secrets."""
    if has_request_context():
        request_id = getattr(g, "request_id", None)
        if request_id:
            details.setdefault("request_id", request_id)
    if (
        LOG_RETENTION_DAYS > 0
        and time.monotonic() - _last_prune_at >= LOG_PRUNE_INTERVAL_SECONDS
    ):
        prune_old_logs()
    safe_details = {}
    for key, value in details.items():
        if SENSITIVE_LOG_KEY_PATTERN.search(str(key)):
            continue
        safe_details[key] = redact_secrets(str(value))[:500]
    record = {
        "seq": _next_seq(),
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "event": str(event)[:60],
        "message": redact_secrets(str(message))[:500],
        "details": safe_details,
    }
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(record, ensure_ascii=False) + "\n"
        with APP_LOG_LOCK:
            with LOG_FILE.open("a", encoding="utf-8") as handle:
                handle.write(serialized)
            APP_LOGS.append(record)
    except OSError as exc:
        LOGGER.warning("Could not write the persisted log: %s", exc)
        with APP_LOG_LOCK:
            APP_LOGS.append(record)
    # Only the event name reaches the plain-text console log. The message and its
    # details stay in APP_LOGS/log file below, where redaction has run, so a
    # credential can never be written here as clear text.
    LOGGER.info("%s", event)
    # Tell open pages that new lines exist, but not for every single line: a
    # burst of events must not wake the stream once per line.
    global _last_log_signal
    now = time.monotonic()
    if now - _last_log_signal >= LOG_SIGNAL_SECONDS:
        _last_log_signal = now
        publish_live_change("logs")
