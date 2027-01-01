"""Server-side task queues for chat conversations.

Each conversation keeps its waiting tasks and the one task that is running in
one JSON file, so a queue survives a page reload and keeps draining after the
browser is closed. Every mutation is atomic under a process lock and a file
lock, and publishes the ``queue`` live topic so open pages refresh.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from core.config import TASK_QUEUE_FILE
from core.filelock import file_lock
from core.live import publish as publish_live_change

TASK_QUEUE_LIMIT = 20
TASK_QUEUE_TEXT_LIMIT = 20_000
# An approved tool has a short window to send its continuation turn. Holding
# the queue for this window stops the worker starting the next task between
# the approval being cleared from history and the continuation turn starting.
APPROVAL_HOLD_SECONDS = 120.0
_CONVERSATION_RE = re.compile(r"^[a-f0-9-]{36}$")

_LOCK = threading.RLock()


class TaskQueueFull(ValueError):
    """Raised when a conversation queue already holds its maximum tasks."""


def valid_conversation_id(conversation_id: Any) -> bool:
    return isinstance(conversation_id, str) and bool(
        _CONVERSATION_RE.fullmatch(conversation_id)
    )


@contextmanager
def _store_lock() -> Iterator[None]:
    with _LOCK:
        lock_path = Path(f"{TASK_QUEUE_FILE}.lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with file_lock(lock_path):
            yield


def _clean_attachment(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict) or not value:
        return None
    try:
        encoded = json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return None
    if len(encoded) > 12_000_000:
        return None
    return json.loads(encoded)


def _clean_skills(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    names: list[str] = []
    for item in value:
        name = str(item or "").strip()[:100]
        if name and name not in names:
            names.append(name)
    return names


def _clean_task(task: Any) -> dict[str, Any] | None:
    if not isinstance(task, dict):
        return None
    text = str(task.get("text") or "")[:TASK_QUEUE_TEXT_LIMIT]
    attachment = _clean_attachment(task.get("attachment"))
    if not text.strip() and not attachment:
        return None
    skills = _clean_skills(task.get("skills"))
    cleaned: dict[str, Any] = {
        "id": str(task.get("id") or uuid.uuid4().hex),
        "text": text,
        "attachment": attachment,
        "skills": skills or None,
    }
    if task.get("failed") is True:
        cleaned["failed"] = True
    return cleaned


def _clean_running(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    turn_id = str(value.get("turn_id") or "").strip()[:100]
    task = _clean_task(value)
    if not turn_id or task is None:
        return None
    task.pop("failed", None)
    task["turn_id"] = turn_id
    started = value.get("started_at")
    task["started_at"] = float(started) if isinstance(started, (int, float)) else 0.0
    action = value.get("cancel_action")
    if action in {"stop", "skip"}:
        task["cancel_action"] = action
    return task


def _load_unlocked() -> dict[str, dict[str, Any]]:
    if not Path(TASK_QUEUE_FILE).exists():
        return {}
    try:
        raw = json.loads(Path(TASK_QUEUE_FILE).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    kept: dict[str, dict[str, Any]] = {}
    for conversation_id, entry in raw.items():
        if not valid_conversation_id(conversation_id) or not isinstance(entry, dict):
            continue
        items = []
        raw_items = entry.get("items")
        if isinstance(raw_items, list):
            for item in raw_items[:TASK_QUEUE_LIMIT]:
                cleaned = _clean_task(item)
                if cleaned:
                    items.append(cleaned)
        running = _clean_running(entry.get("running"))
        paused = bool(entry.get("paused") and (items or running))
        try:
            hold_until = float(entry.get("approval_hold_until") or 0)
        except (TypeError, ValueError):
            hold_until = 0.0
        try:
            updated_at = float(entry.get("updated_at") or 0)
        except (TypeError, ValueError):
            updated_at = 0.0
        if items or running:
            kept[conversation_id] = {
                "items": items,
                "paused": paused,
                "running": running,
                "approval_hold_until": hold_until,
                "updated_at": updated_at,
            }
    return kept


def _write_unlocked(queues: dict[str, dict[str, Any]]) -> None:
    path = Path(TASK_QUEUE_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    cleaned: dict[str, dict[str, Any]] = {}
    for conversation_id, entry in queues.items():
        items = entry.get("items") if isinstance(entry.get("items"), list) else []
        running = entry.get("running")
        paused = bool(entry.get("paused") and (items or running))
        if not items and not running:
            continue
        saved_entry = {
            "items": items,
            "paused": paused,
            "running": running,
            "updated_at": entry.get("updated_at") or 0,
        }
        hold_until = float(entry.get("approval_hold_until") or 0)
        if hold_until > 0:
            saved_entry["approval_hold_until"] = hold_until
        cleaned[conversation_id] = saved_entry
    payload = json.dumps(cleaned, ensure_ascii=False, indent=2)
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp_path.write_text(payload, encoding="utf-8")
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
    publish_live_change("queue")


def _state(entry: dict[str, Any] | None) -> dict[str, Any]:
    if not entry:
        return {"items": [], "paused": False, "running": None}
    items = [dict(item) for item in entry.get("items") or []]
    running = dict(entry["running"]) if entry.get("running") else None
    return {
        "items": items,
        "paused": bool(entry.get("paused") and (items or running)),
        "running": running,
    }


def _entry_for(
    queues: dict[str, dict[str, Any]], conversation_id: str
) -> dict[str, Any]:
    entry = queues.get(conversation_id)
    if not entry:
        entry = {
            "items": [],
            "paused": False,
            "running": None,
            "approval_hold_until": 0.0,
            "updated_at": 0.0,
        }
        queues[conversation_id] = entry
    return entry


def _touch(entry: dict[str, Any], now: float | None = None) -> None:
    entry["updated_at"] = float(now if now is not None else time.time())


def task_queue_state(conversation_id: str) -> dict[str, Any]:
    if not valid_conversation_id(conversation_id):
        return _state(None)
    with _store_lock():
        return _state(_load_unlocked().get(conversation_id))


def list_queue_conversation_ids() -> list[str]:
    with _store_lock():
        queues = _load_unlocked()
        return [
            conversation_id
            for conversation_id, entry in queues.items()
            if entry.get("running") or (entry.get("items") and not entry.get("paused"))
        ]


def enqueue_task(
    conversation_id: str, task: Any, now: float | None = None
) -> dict[str, Any]:
    if not valid_conversation_id(conversation_id):
        raise ValueError("invalid conversation")
    cleaned = _clean_task(task)
    if cleaned is None:
        raise ValueError("invalid task")
    cleaned.pop("failed", None)
    cleaned["id"] = uuid.uuid4().hex
    with _store_lock():
        queues = _load_unlocked()
        entry = _entry_for(queues, conversation_id)
        items = entry.setdefault("items", [])
        if len(items) >= TASK_QUEUE_LIMIT:
            raise TaskQueueFull("task queue is full")
        items.append(cleaned)
        _touch(entry, now)
        _write_unlocked(queues)
        return _state(entry)


def edit_task(conversation_id: str, item_id: str, text: Any) -> dict[str, Any] | None:
    trimmed = str(text or "").strip()[:TASK_QUEUE_TEXT_LIMIT]
    if not trimmed:
        return None
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        if not entry:
            return None
        for item in entry.get("items") or []:
            if item.get("id") == item_id:
                item["text"] = trimmed
                _touch(entry)
                _write_unlocked(queues)
                return _state(entry)
        return None


def move_task(conversation_id: str, item_id: str, offset: int) -> dict[str, Any] | None:
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        if not entry:
            return None
        items = entry.get("items") or []
        index = next(
            (i for i, item in enumerate(items) if item.get("id") == item_id), -1
        )
        if index < 0:
            return None
        target = index + offset
        # Moving past either end keeps the order as it is instead of failing,
        # so a keyboard user at the edge gets no error notice.
        if target < 0 or target >= len(items):
            return _state(entry)
        items[index], items[target] = items[target], items[index]
        _touch(entry)
        _write_unlocked(queues)
        return _state(entry)


def move_task_to_index(
    conversation_id: str, item_id: str, index: int
) -> dict[str, Any] | None:
    """Move one waiting task to a zero-based position among waiting tasks."""
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        raise ValueError("invalid queue index")
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        if not entry:
            return None
        items = entry.get("items") or []
        current = next(
            (i for i, item in enumerate(items) if item.get("id") == item_id), -1
        )
        if current < 0:
            return None
        if index >= len(items):
            raise ValueError("invalid queue index")
        if current != index:
            item = items.pop(current)
            items.insert(index, item)
            entry["items"] = items
            _touch(entry)
            _write_unlocked(queues)
        return _state(entry)


def remove_task(conversation_id: str, item_id: str) -> dict[str, Any] | None:
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        if not entry:
            return None
        items = entry.get("items") or []
        kept = [item for item in items if item.get("id") != item_id]
        if len(kept) == len(items):
            return None
        entry["items"] = kept
        if not kept and not entry.get("running"):
            entry["paused"] = False
        _touch(entry)
        _write_unlocked(queues)
        return _state(entry)


def retry_task(conversation_id: str, item_id: str) -> dict[str, Any] | None:
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        if not entry:
            return None
        items = entry.get("items") or []
        index = next(
            (i for i, item in enumerate(items) if item.get("id") == item_id), -1
        )
        if index < 0 or not items[index].get("failed"):
            return None
        item = items.pop(index)
        item.pop("failed", None)
        item["id"] = uuid.uuid4().hex
        items.insert(0, item)
        entry["items"] = items
        _touch(entry)
        _write_unlocked(queues)
        return _state(entry)


def set_paused(
    conversation_id: str, paused: bool, now: float | None = None
) -> dict[str, Any]:
    with _store_lock():
        queues = _load_unlocked()
        entry = _entry_for(queues, conversation_id)
        has_work = bool(entry.get("items") or entry.get("running"))
        entry["paused"] = bool(paused and has_work)
        _touch(entry, now)
        _write_unlocked(queues)
        return _state(entry)


def replace_waiting(
    conversation_id: str, tasks: Any, paused: bool, now: float | None = None
) -> dict[str, Any]:
    if not valid_conversation_id(conversation_id):
        raise ValueError("invalid conversation")
    if not isinstance(tasks, list):
        raise ValueError("invalid tasks")
    cleaned_items: list[dict[str, Any]] = []
    for raw in tasks:
        cleaned = _clean_task(raw)
        if cleaned is None:
            continue
        cleaned["id"] = uuid.uuid4().hex
        cleaned_items.append(cleaned)
        if len(cleaned_items) >= TASK_QUEUE_LIMIT:
            break
    with _store_lock():
        queues = _load_unlocked()
        entry = _entry_for(queues, conversation_id)
        entry["items"] = cleaned_items
        running = entry.get("running")
        entry["paused"] = bool(paused and (cleaned_items or running))
        _touch(entry, now)
        _write_unlocked(queues)
        return _state(entry)


def approval_hold_active(conversation_id: str, now: float | None = None) -> bool:
    """Whether an approved tool still expects its continuation turn."""
    now_value = float(now if now is not None else time.time())
    with _store_lock():
        entry = _load_unlocked().get(conversation_id)
        if not entry or not entry.get("items"):
            return False
        return float(entry.get("approval_hold_until") or 0) > now_value


def set_approval_hold(
    conversation_id: str,
    now: float | None = None,
    seconds: float = APPROVAL_HOLD_SECONDS,
) -> bool:
    """Block the queue until the approved tool's continuation turn starts."""
    if not valid_conversation_id(conversation_id):
        return False
    now_value = float(now if now is not None else time.time())
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        if not entry or not entry.get("items"):
            return False
        entry["approval_hold_until"] = now_value + max(1.0, float(seconds))
        _touch(entry, now_value)
        _write_unlocked(queues)
        return True


def clear_approval_hold(conversation_id: str) -> bool:
    """Release an approval hold once the continuation turn has registered."""
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        if not entry or float(entry.get("approval_hold_until") or 0) <= 0:
            return False
        entry["approval_hold_until"] = 0.0
        _touch(entry)
        _write_unlocked(queues)
        return True


def clear_waiting(conversation_id: str) -> dict[str, Any]:
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        if not entry:
            return _state(None)
        entry["items"] = []
        entry["paused"] = False
        entry["approval_hold_until"] = 0.0
        _touch(entry)
        _write_unlocked(queues)
        return _state(entry)


def clear_conversation(conversation_id: str) -> None:
    with _store_lock():
        queues = _load_unlocked()
        if conversation_id in queues:
            queues.pop(conversation_id, None)
            _write_unlocked(queues)


def pop_next_task(
    conversation_id: str, turn_id: str, now: float
) -> dict[str, Any] | None:
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        if not entry or entry.get("paused") or entry.get("running"):
            return None
        items = entry.get("items") or []
        if not items or items[0].get("failed"):
            return None
        item = items.pop(0)
        running = {
            **item,
            "turn_id": turn_id,
            "started_at": float(now),
        }
        running.pop("failed", None)
        entry["items"] = items
        entry["running"] = running
        _touch(entry, now)
        _write_unlocked(queues)
        return dict(running)


def _matching_running(entry: dict[str, Any], turn_id: str) -> dict[str, Any] | None:
    running = entry.get("running")
    if not isinstance(running, dict) or running.get("turn_id") != turn_id:
        return None
    return running


def complete_running(conversation_id: str, turn_id: str) -> dict[str, Any]:
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        if not entry or _matching_running(entry, turn_id) is None:
            return _state(entry)
        entry["running"] = None
        if not entry.get("items"):
            entry["paused"] = False
        _touch(entry)
        _write_unlocked(queues)
        return _state(entry)


def fail_running(conversation_id: str, turn_id: str) -> dict[str, Any]:
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        running = _matching_running(entry, turn_id) if entry else None
        if not entry or running is None:
            return _state(entry)
        task = _clean_task(running)
        entry["running"] = None
        if task is not None:
            task.pop("failed", None)
            task["id"] = uuid.uuid4().hex
            task["failed"] = True
            items = entry.setdefault("items", [])
            if len(items) >= TASK_QUEUE_LIMIT:
                items = items[: TASK_QUEUE_LIMIT - 1]
                entry["items"] = items
            items.insert(0, task)
        _touch(entry)
        _write_unlocked(queues)
        return _state(entry)


def request_cancel_running(conversation_id: str, action: str) -> str:
    if action not in {"stop", "skip"}:
        return ""
    with _store_lock():
        queues = _load_unlocked()
        entry = queues.get(conversation_id)
        running = entry.get("running") if entry else None
        if not isinstance(running, dict) or not running.get("turn_id"):
            return ""
        running["cancel_action"] = action
        _touch(entry)
        _write_unlocked(queues)
        return str(running.get("turn_id") or "")


def cancel_action_for_running(conversation_id: str, turn_id: str) -> str:
    with _store_lock():
        entry = _load_unlocked().get(conversation_id)
        running = _matching_running(entry, turn_id) if entry else None
        if running is None:
            return ""
        action = str(running.get("cancel_action") or "")
        return action if action in {"stop", "skip"} else ""


def recover_stale_running() -> None:
    """Restore tasks left as running by a crash or server restart as failed."""
    with _store_lock():
        queues = _load_unlocked()
        changed = False
        for entry in queues.values():
            running = entry.get("running")
            if not isinstance(running, dict):
                continue
            task = _clean_task(running)
            entry["running"] = None
            if task is not None:
                task.pop("failed", None)
                task["id"] = uuid.uuid4().hex
                task["failed"] = True
                items = entry.setdefault("items", [])
                items.insert(0, task)
                entry["items"] = items[:TASK_QUEUE_LIMIT]
            changed = True
        if changed:
            _write_unlocked(queues)
