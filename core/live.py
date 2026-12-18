"""A change signal that lets open pages follow the server live.

A page shows data that another device or a background job can change: the
history list, the usage ledger, the scheduled jobs and the connector cards.
Each write publishes the view it belongs to, and ``GET /api/live`` streams that
signal to every open page, so the page refreshes at once instead of waiting for
its next timed poll.

The signal carries no user data and no secrets: only a revision number and the
names of the views that changed.
"""

from __future__ import annotations

import threading
from collections import deque

# The page view ids a write can change. A name outside this set is ignored, so
# a new caller cannot leak an arbitrary string to every open page.
TOPICS = frozenset(
    {
        "history",
        "usage",
        "schedule",
        "connectors",
        "memory",
        "approvals",
        "turns",
        "queue",
        "logs",
        "presence",
        "settings",
    }
)

# How many recent changes a reader can still map to view names. A reader that
# fell further behind refreshes its open view anyway, because the revision moved.
_CHANGE_MEMORY = 200

_LOCK = threading.Condition()
_revision = 0
_changes: deque[tuple[int, str]] = deque(maxlen=_CHANGE_MEMORY)


def publish(topic: str) -> None:
    """Record one change and wake every waiting stream; never raise."""
    global _revision
    name = str(topic or "").strip().lower()[:40]
    if name not in TOPICS:
        return
    with _LOCK:
        _revision += 1
        _changes.append((_revision, name))
        _LOCK.notify_all()


def revision() -> int:
    """Return the number of changes published so far."""
    with _LOCK:
        return _revision


def wait_since(after: int, timeout: float = 20.0) -> tuple[int, tuple[str, ...]]:
    """Wait up to *timeout* for a change newer than *after*.

    Returns the newest revision and the views that changed since *after*. A
    timeout returns the same revision with no views, so the caller can send a
    keepalive instead of a refresh.
    """
    with _LOCK:
        if _revision <= after:
            _LOCK.wait(timeout)
        current = _revision
        topics = sorted(
            {topic for change_revision, topic in _changes if change_revision > after}
        )
        return current, tuple(topics)


# How many open change streams each paired device holds. A device counts as
# online while at least one visible page of it listens to the stream.
_STREAMS_LOCK = threading.Lock()
_STREAMS: dict[str, int] = {}


def stream_open(session_id: str) -> None:
    """Count one more open change stream for a paired device."""
    key = str(session_id or "")
    if not key:
        return
    with _STREAMS_LOCK:
        _STREAMS[key] = _STREAMS.get(key, 0) + 1
    publish("presence")


def stream_close(session_id: str) -> None:
    """Count one open change stream closed; forget the device at zero."""
    key = str(session_id or "")
    if not key:
        return
    with _STREAMS_LOCK:
        left = _STREAMS.get(key, 0) - 1
        if left > 0:
            _STREAMS[key] = left
        else:
            _STREAMS.pop(key, None)
    publish("presence")


def online_sessions() -> frozenset[str]:
    """Return the paired devices that hold at least one open stream."""
    with _STREAMS_LOCK:
        return frozenset(_STREAMS)
