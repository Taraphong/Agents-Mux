"""Shared runtime state for the memory engine.

The run lock serialises everything that rewrites MEMORY.md or the index, the
activity clock lets the night run wait until the user is away, and the scheduler
flag keeps its loop single. They live in one module so every phase takes the
same lock instead of keeping its own.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from core.log import log_event

_RUN_LOCK = threading.Lock()
_ACTIVITY_LOCK = threading.Lock()
_LAST_ACTIVITY = time.time()
_SCHEDULER_STARTED = False
_SCHEDULER_LOCK = threading.Lock()


def touch_activity() -> None:
    """Record that the user is using the app, so the night run waits."""
    global _LAST_ACTIVITY
    with _ACTIVITY_LOCK:
        _LAST_ACTIVITY = time.time()


def idle_seconds() -> float:
    """Seconds since the last recorded user activity."""
    with _ACTIVITY_LOCK:
        return max(0.0, time.time() - _LAST_ACTIVITY)


def is_running() -> bool:
    """Whether a consolidation run holds the engine lock right now."""
    return _RUN_LOCK.locked()


def log(event: str, message: str, **details: Any) -> None:
    """Write to the app log; a logging failure must never stop the engine."""
    try:
        log_event(event, message, **details)
    except Exception:
        pass
