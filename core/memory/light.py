"""Light Sleep: ingest history, de-duplicate, stage candidates and note the day.

Ingesting is the only phase that reads ``history/``. Everything it writes is
either a daily Markdown note the owner can edit or a row in the candidate table
that the later phases read, so a later run can append only what is missing
without rewriting the parts the owner changed.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any, Iterable

from .config import (
    EMBED_DIM,
    HISTORY_ROOT,
    MAX_DAILY_MESSAGES,
    MAX_MESSAGE_CHARS,
    MEMORY_DIR,
    _iso,
    now_local,
)
from .index import _get_meta, _pack, _set_meta, _unpack, _vec_state
from .runtime import log
from .text import (
    _hash,
    _link_targets,
    _redact,
    _SLASH_RE,
    compare_text,
    cosine,
    embed,
    message_text,
    normalize_text,
)

__all__ = ["light_sleep"]


def _iter_history() -> Iterable[tuple[Path, dict[str, Any]]]:
    """Yield every readable conversation record under the history folder."""
    if not HISTORY_ROOT.exists():
        return
    for path in sorted(HISTORY_ROOT.rglob("*.json")):
        if path.name.startswith("."):
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            continue
        if isinstance(record, dict) and isinstance(record.get("messages"), list):
            yield path, record


def _conversation_id(record: dict[str, Any], path: Path) -> str:
    """Return the conversation id, falling back to the file name."""
    value = record.get("id")
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F-]{36}", value):
        return value
    match = re.search(r"([0-9a-fA-F-]{36})\.json$", path.name)
    return match.group(1) if match else _hash(str(path))[:36]


def _scheduled_conversation_ids() -> set[str]:
    """Conversation ids stored on the scheduled jobs.

    Memory keeps what the owner said, not what a cron job reported, so these
    conversations are never ingested.
    """
    try:
        from core.schedule_store import load_schedules
    except ImportError:
        return set()
    conversation_ids: set[str] = set()
    for job in load_schedules():
        if not isinstance(job, dict):
            continue
        conversation_id = str(job.get("conversation_id") or "").strip()
        if conversation_id:
            conversation_ids.add(conversation_id)
    return conversation_ids


def _is_scheduled_conversation(
    record: dict[str, Any], conversation_id: str, schedule_ids: set[str]
) -> bool:
    """Whether one history record was written by a scheduled job.

    The scheduler stamps every message it saves with ``schedule_id`` and keeps
    the conversation id on the job; either marker is enough, so renaming the
    title or deleting the job cannot turn a cron run into a memory.
    """
    if conversation_id in schedule_ids:
        return True
    messages = record.get("messages")
    if not isinstance(messages, list):
        return False
    return any(
        isinstance(message, dict) and message.get("schedule_id") for message in messages
    )


def _purge_scheduled_conversations(
    connection: sqlite3.Connection,
    conversation_ids: set[str],
    *,
    fts_ready: bool,
    vec_ready: bool,
) -> int:
    """Drop rows an older build indexed from scheduled-job conversations.

    REM and Deep Sleep read the candidate table, not the history files, so
    skipping the file alone would let cron output keep scoring every night.
    Promoted entries in MEMORY.md stay: those are already the owner's memory.
    """
    removed = 0
    for conversation_id in sorted(conversation_ids):
        message_ids = [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM message WHERE conversation_id = ?", (conversation_id,)
            )
        ]
        removed += len(message_ids)
        connection.execute(
            "DELETE FROM message WHERE conversation_id = ?", (conversation_id,)
        )
        for message_id in message_ids:
            if fts_ready:
                try:
                    connection.execute(
                        "DELETE FROM message_fts WHERE rowid = ?", (message_id,)
                    )
                except sqlite3.DatabaseError:
                    pass
            if vec_ready:
                try:
                    connection.execute(
                        "DELETE FROM message_vec WHERE rowid = ?", (message_id,)
                    )
                except sqlite3.DatabaseError:
                    pass
        connection.execute(
            "DELETE FROM candidate WHERE conversation_id = ?", (conversation_id,)
        )
        connection.execute(
            "DELETE FROM source WHERE conversation_id = ?", (conversation_id,)
        )
    return removed


def _find_candidate(
    connection: sqlite3.Connection, norm_hash: str
) -> sqlite3.Row | None:
    """Find a staged candidate with the same normalised text."""
    return connection.execute(
        "SELECT * FROM candidate WHERE norm_hash = ?", (norm_hash,)
    ).fetchone()


def _merge_candidate(
    connection: sqlite3.Connection, row: sqlite3.Row, timestamp: str
) -> None:
    """Record another sighting of an already known candidate.

    A promoted entry must stay promoted and a forgotten one must stay forgotten:
    setting every sighting back to ``staged`` made the same sentence get scored
    (and skipped by the marker check) on every run for ever.
    """
    connection.execute(
        "UPDATE candidate SET occurrences = occurrences + 1, last_seen = ?, "
        "state = CASE WHEN state IN ('promoted', 'forgotten') THEN state ELSE 'staged' END "
        "WHERE id = ?",
        (timestamp, row["id"]),
    )


def _near_duplicate(
    connection: sqlite3.Connection, vector: list[float], threshold: float
) -> sqlite3.Row | None:
    """Return the closest recent candidate if it is a near duplicate."""
    # Comparing against a bounded, recent window keeps a first run over a long
    # history linear instead of quadratic on a phone.
    rows = connection.execute(
        "SELECT id, text, embedding FROM candidate "
        "WHERE state IN ('staged', 'rejected') AND embedding IS NOT NULL "
        "AND last_seen >= ? ORDER BY last_seen DESC LIMIT 300",
        (_iso(now_local() - timedelta(days=14)),),
    ).fetchall()
    best: sqlite3.Row | None = None
    best_score = threshold
    for row in rows:
        score = cosine(vector, _unpack(row["embedding"]))
        if score >= best_score:
            best_score = score
            best = row
    return best


def _stage_candidate(
    connection: sqlite3.Connection,
    *,
    conversation_id: str,
    message_index: int,
    text: str,
    context: str,
    timestamp: str,
    dedupe: float,
) -> str:
    """Stage a memory candidate, merging exact and near duplicates.

    Returns ``"new"``, ``"merged"`` or ``"skipped"`` for the run statistics.
    """
    normalized = normalize_text(_redact(text))
    comparison = compare_text(normalized)
    if len(comparison) < 20:
        return "skipped"
    norm_hash = _hash(comparison.lower())
    # A forgotten memory must stay forgotten even after the index is rebuilt.
    if connection.execute(
        "SELECT 1 FROM forgotten WHERE text_hash = ?", (norm_hash,)
    ).fetchone():
        return "skipped"
    existing = _find_candidate(connection, norm_hash)
    if existing is not None:
        _merge_candidate(connection, existing, timestamp)
        return "merged"
    vector = embed(comparison)
    near = _near_duplicate(connection, vector, dedupe)
    if near is not None and _link_targets(near["text"]) != _link_targets(normalized):
        # Different links are different memories even when the prose matches;
        # merging them would silently drop the second target.
        near = None
    if near is not None:
        _merge_candidate(connection, near, timestamp)
        return "merged"
    connection.execute(
        "INSERT INTO candidate (id, conversation_id, message_idx, text, context, norm_hash, "
        "occurrences, first_seen, last_seen, state, embedding) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?, 'staged', ?)",
        (
            str(uuid.uuid4()),
            conversation_id,
            message_index,
            normalized[:MAX_MESSAGE_CHARS],
            _redact(context)[:600],
            norm_hash,
            timestamp,
            timestamp,
            _pack(vector),
        ),
    )
    return "new"


def _is_slash_command(text: str) -> bool:
    """Slash commands are commands, not things worth remembering."""
    return bool(_SLASH_RE.match(text.strip()))


def _is_tool_result(message: Any) -> bool:
    """Whether a stored user turn carries machine output from an approved tool.

    The page marks the turn it submits with a tool result, so the filter reads
    that marker instead of guessing from the first words: a user who writes
    "Tool output should be archived" must still be indexed and remembered.
    """
    return isinstance(message, dict) and bool(message.get("tool_result"))


def _day_note_path(date_text: str | None) -> Path:
    """Return the daily note path for an ISO date."""
    stamp = (
        date_text
        if date_text and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_text)
        else now_local().strftime("%Y-%m-%d")
    )
    return MEMORY_DIR / f"{stamp}.md"


def _append_daily_note(
    conversation_id: str,
    title: str,
    date_text: str,
    updates: list[tuple[int, str, str]],
) -> bool:
    """Append the new turns of one conversation to its day note, once each.

    The conversation block is guarded by a marker, and every bullet carries a
    hidden message marker. A later run therefore appends only the turns that
    are not in the note yet, without duplicating bullets or rewriting the parts
    the owner may have edited in Obsidian.
    """
    if not updates:
        return False
    path = _day_note_path(date_text)
    marker = f"<!-- conv:{conversation_id} -->"
    try:
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
    except OSError:
        return False
    block_start = existing.find(marker)
    block = ""
    if block_start != -1:
        block_end = existing.find("\n## ", block_start)
        block = existing[block_start : block_end if block_end != -1 else len(existing)]
    fresh = [
        (index, role, text)
        for index, role, text in updates[-MAX_DAILY_MESSAGES:]
        if f"<!-- msg:{index} -->" not in block
    ]
    if not fresh:
        return False
    lines = []
    for index, role, text in fresh:
        snippet = normalize_text(text).replace("\n", " ")
        lines.append(f"- **{role}:** {snippet[:220]} <!-- msg:{index} -->")
    path.parent.mkdir(parents=True, exist_ok=True)
    if block_start == -1:
        prefix = "" if existing else f"# Notes for {date_text}\n\n"
        block_text = f"## {title[:80]}\n{marker}\n" + "\n".join(lines) + "\n"
        addition = (
            ("\n" if existing and not existing.endswith("\n") else "")
            + prefix
            + block_text
        )
        with path.open("a", encoding="utf-8") as handle:
            handle.write(addition)
    else:
        block_end = existing.find("\n## ", block_start)
        if block_end == -1:
            block_end = len(existing)
        head = existing[:block_end].rstrip("\n")
        path.write_text(
            f"{head}\n" + "\n".join(lines) + "\n" + existing[block_end:],
            encoding="utf-8",
        )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return True


def light_sleep(
    connection: sqlite3.Connection,
    config: dict[str, Any],
    run_id: str,
    dry_run: bool,
) -> dict[str, int]:
    """Ingest new messages, de-duplicate them, stage candidates and note the day."""
    stats = {
        "conversations": 0,
        "messages": 0,
        "new_candidates": 0,
        "merged_candidates": 0,
        "notes_written": 0,
    }
    now = now_local()
    fts_ready = _get_meta(connection, "fts5_ready", "0") == "1"
    vec_ready = _vec_state(connection)["ready"]
    schedule_ids = _scheduled_conversation_ids()
    scheduled_conversations: set[str] = set()
    for path, record in _iter_history():
        conversation_id = _conversation_id(record, path)
        if _is_scheduled_conversation(record, conversation_id, schedule_ids):
            # A cron run is machine output, not something the owner typed, so it
            # must not reach the notes, the candidates or a long-term memory.
            scheduled_conversations.add(conversation_id)
            continue
        title = str(record.get("title") or "Conversation")
        updated = str(record.get("updated_at") or record.get("created_at") or _iso(now))
        if record.get("locked") and not config["include_locked"]:
            continue
        source = connection.execute(
            "SELECT message_count, updated_at FROM source WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        messages = record["messages"]
        if (
            source is not None
            and str(source["updated_at"] or "") == updated
            and int(source["message_count"] or 0) >= len(messages)
        ):
            continue
        stats["conversations"] += 1
        context_after: dict[int, str] = {}
        for index, message in enumerate(messages):
            if isinstance(message, dict) and message.get("role") == "assistant":
                context_after[index - 1] = message_text(message)[:600]
        notes: list[tuple[int, str, str]] = []
        note_texts: set[str] = set()
        for index, message in enumerate(messages):
            if not isinstance(message, dict):
                continue
            role = str(message.get("role") or "")
            if role not in {"user", "assistant"}:
                continue
            # A key pasted into a chat must never reach the index, the nightly
            # prompt or a Markdown file, so redaction happens before storage.
            text = _redact(normalize_text(message_text(message)))
            if len(text) < 8:
                continue
            if role == "user" and _is_slash_command(text):
                continue
            if role == "user" and _is_tool_result(message):
                continue
            message_hash = _hash(f"{conversation_id}:{index}:{compare_text(text)}")
            cursor = connection.execute(
                "INSERT OR IGNORE INTO message (conversation_id, idx, role, text, norm_hash, ts) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    conversation_id,
                    index,
                    role,
                    text[:MAX_MESSAGE_CHARS],
                    message_hash,
                    updated,
                ),
            )
            inserted = cursor.rowcount > 0
            if inserted:
                stats["messages"] += 1
                vector = embed(compare_text(text))
                message_id = cursor.lastrowid
                connection.execute(
                    "UPDATE message SET embedding = ? WHERE id = ?",
                    (_pack(vector), message_id),
                )
                if fts_ready:
                    try:
                        connection.execute(
                            "INSERT INTO message_fts(rowid, text) VALUES (?, ?)",
                            (message_id, text),
                        )
                    except sqlite3.DatabaseError:
                        pass
                if vec_ready:
                    try:
                        connection.execute(
                            "INSERT INTO message_vec(rowid, embedding) VALUES (?, ?)",
                            (message_id, json.dumps(vector[:EMBED_DIM])),
                        )
                    except sqlite3.DatabaseError:
                        pass
                if role == "user":
                    outcome = _stage_candidate(
                        connection,
                        conversation_id=conversation_id,
                        message_index=index,
                        text=text,
                        context=context_after.get(index, ""),
                        timestamp=updated,
                        dedupe=float(config["dedupe"]),
                    )
                    if outcome == "new":
                        stats["new_candidates"] += 1
                    elif outcome == "merged":
                        stats["merged_candidates"] += 1
            # The note keeps one bullet per distinct message: a repeated prompt
            # should not fill the day's note with copies of itself.
            if role == "user":
                if text not in note_texts:
                    note_texts.add(text)
                    notes.append((index, "You", text))
            elif notes and text not in note_texts:
                note_texts.add(text)
                notes.append((index, "Assistant", text[:300]))
        if not dry_run and _append_daily_note(
            conversation_id, title, updated[:10], notes[-MAX_DAILY_MESSAGES:]
        ):
            stats["notes_written"] += 1
        connection.execute(
            "INSERT INTO source (conversation_id, title, path, updated_at, message_count, ingested_at) "
            "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(conversation_id) DO UPDATE SET "
            "title = excluded.title, path = excluded.path, updated_at = excluded.updated_at, "
            "message_count = excluded.message_count, ingested_at = excluded.ingested_at",
            (
                conversation_id,
                title[:120],
                str(path),
                updated,
                len(messages),
                _iso(now),
            ),
        )
    if not dry_run and (scheduled_conversations or schedule_ids):
        purged = _purge_scheduled_conversations(
            connection,
            scheduled_conversations | schedule_ids,
            fts_ready=fts_ready,
            vec_ready=vec_ready,
        )
        if purged:
            log(
                "memory.schedule",
                "Removed scheduled-job conversations from the memory index",
                messages=purged,
            )
    _set_meta(connection, "last_ingest_at", _iso(now))
    return stats
