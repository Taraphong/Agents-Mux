"""Background memory consolidation for the AI Web app.

The engine turns raw chat history into long-term memory in three phases:

* **Light Sleep** - ingest new chat history, remove exact and near duplicates,
  write the day's notes to ``memory/YYYY-MM-DD.md`` and stage candidates.
* **REM Sleep** - look back over the configured window, group repeated topics
  into clusters and label their themes.
* **Deep Sleep** - score every candidate, promote only the ones above the
  threshold into ``MEMORY.md`` and write a readable ``DREAMS.md`` entry.

Storage is deliberately two-tier: plain Markdown the user can open in Obsidian,
plus a local SQLite file that holds scores, vectors and the keyword index. No
database server is involved.

Everything that decides *what* is remembered (normalising text, de-duplicating,
scoring, thresholding) runs here in local code. Only the semantic summary - the
theme label and importance rating - is asked from the configured model, and the
whole LLM pass is optional so the feature still works offline.

The modules map onto the phases: :mod:`config` (paths and settings),
:mod:`text` (normalising and embeddings), :mod:`index` (SQLite), :mod:`llm`
(summaries), :mod:`light`, :mod:`rem`, :mod:`deep`, :mod:`retrieval` (the chat
prompt), :mod:`scheduler` and :mod:`runtime` (locks and the activity clock).
This module runs the phases in order and re-exports the public API.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from typing import Any

from core.live import publish as publish_live_change

from .config import (
    DATABASE_FILE,
    DREAMS_FILE,
    MEMORY_DIR,
    MEMORY_FILE,
    _iso,
    normalize_settings,
    now_local,
    settings_from,
)
from .deep import (
    _remove_promoted_entries,
    _trim_to_cap,
    entries,
    forget,
    pin,
    promote,
    recent_dreams,
    score_candidates,
    write_dreams,
)
from .index import (
    _connect,
    _get_meta,
    _session,
    _set_meta,
    ensure_storage,
    safe_capabilities,
)
from .light import light_sleep
from .llm import LLM_ERROR_KINDS, safe_llm_error
from .rem import rem_sleep
from .retrieval import build_context
from .runtime import _RUN_LOCK, idle_seconds, is_running, log, touch_activity
from .scheduler import start_scheduler
from .text import _redact, message_text

# The surface the Flask app uses: the run/status/entry API, the configured
# paths core.tools needs and the two hooks app.py calls. Everything else stays
# in the module that owns it, so a caller has one obvious place to look.
__all__ = [
    "DATABASE_FILE",
    "DREAMS_FILE",
    "LLM_ERROR_KINDS",
    "MEMORY_DIR",
    "MEMORY_FILE",
    "build_context",
    "entries",
    "forget",
    "idle_seconds",
    "message_text",
    "normalize_settings",
    "pin",
    "recent_dreams",
    "reindex",
    "run",
    "start_scheduler",
    "status",
    "touch_activity",
]


def run(
    trigger: str = "manual",
    dry_run: bool = False,
    settings: dict[str, Any] | None = None,
    language: str = "th",
) -> dict[str, Any]:
    """Run the three phases once and return a summary for the page.

    A dry run executes the same evaluation inside one SQLite transaction and
    rolls it back, so it previews what would be promoted without writing notes,
    MEMORY.md, DREAMS.md or candidate state. On a fresh installation it still
    creates the empty vault and index schema it has to read.
    """
    if not _RUN_LOCK.acquire(blocking=False):
        raise RuntimeError("memory_busy")
    run_id = str(uuid.uuid4())
    started = _iso()
    stats: dict[str, Any] = {
        "messages": 0,
        "new_candidates": 0,
        "merged_candidates": 0,
        "notes_written": 0,
        "candidates_in_window": 0,
        "clusters": 0,
        "scored": 0,
        "passed": 0,
        "promoted": 0,
        "themes": [],
        "llm_calls": 0,
        "llm_skipped": False,
        "llm_error": "",
    }
    promoted: list[dict[str, Any]] = []
    written: list[dict[str, Any]] = []
    committed = False
    status_text = "ok"
    error = ""
    connection: sqlite3.Connection | None = None
    try:
        # Parsed inside the try so a rejected schedule can never leave the run
        # lock held for the rest of the process.
        config = settings_from(settings)
        ensure_storage()
        connection = _connect()
        connection.isolation_level = None
        connection.execute("BEGIN")
        _set_progress("light", notify=not dry_run)
        light = light_sleep(connection, config, run_id, dry_run)
        stats.update(
            {
                key: light.get(key, 0)
                for key in (
                    "messages",
                    "new_candidates",
                    "merged_candidates",
                    "notes_written",
                )
            }
        )
        _set_progress("rem", notify=not dry_run)
        rem, model_reply = rem_sleep(
            connection, config, settings or {}, run_id, language, stats
        )
        # Store only a category: provider errors can carry URLs and key fragments
        # and these stats are persisted and returned by the API.
        llm_kind = str(stats.get("llm_error") or "")
        stats["llm_error"] = (
            llm_kind if llm_kind in LLM_ERROR_KINDS else safe_llm_error(llm_kind)
        )
        stats["themes"] = list(
            dict.fromkeys(group["theme"][:40] for group in list(rem.values())[:5])
        )
        _set_progress("deep", notify=not dry_run)
        scored, evaluated = score_candidates(connection, config, model_reply)
        stats["scored"] = evaluated
        stats["passed"] = len(scored)
        # Items that are already in MEMORY.md must not be counted as new wins in
        # a preview, so both paths apply the same exclusion.
        known = {item["id"] for item in entries()}
        promoted = [item for item in scored if item["id"] not in known][
            : int(config["max_items"])
        ]
        if not dry_run and promoted:
            written = promote(promoted, int(config["max_items"]))
            stats["promoted"] = len(written)
            for item in written:
                connection.execute(
                    "UPDATE candidate SET state = 'promoted', memory_id = ? WHERE id = ?",
                    (item["id"], item["id"]),
                )
            written_ids = {item["id"] for item in written}
            promoted = [item for item in promoted if item["id"] in written_ids]
        else:
            stats["promoted"] = len(promoted)
        # An empty answer means the model had nothing usable to say within its
        # budget; the local heuristics already covered the run, so treat it as
        # a skip instead of marking the whole night as degraded. A rate limit
        # (a daily quota that is already spent) is the same kind of skip: the
        # fallback model was tried first, and retrying tonight cannot help.
        if stats["llm_error"] in {"empty_model_answer", "rate_limit"}:
            stats["llm_skipped"] = True
            if stats["llm_error"] == "empty_model_answer":
                stats["llm_error"] = ""
        if stats["llm_error"] and stats["llm_error"] != "rate_limit":
            status_text = "degraded"
        if not dry_run:
            write_dreams(stats, promoted, language)
        if dry_run:
            connection.execute("ROLLBACK")
        else:
            connection.execute("COMMIT")
            committed = True
            # Trim only after the entries are durable, and only when this run
            # promoted something: lowering the cap alone must not delete an
            # existing memory on the next run that finds nothing to add.
            stats["evicted"] = 0
            if written:
                stats["evicted"] = len(
                    _trim_to_cap(
                        int(config["max_entries"]),
                        protect={item["id"] for item in written},
                    )
                )
            connection.execute("BEGIN")
            _set_meta(connection, "last_run_at", started)
            _set_meta(connection, "last_run_status", status_text)
            _set_meta(connection, "last_run_date", now_local().strftime("%Y-%m-%d"))
            _set_meta(connection, "last_stats", json.dumps(stats, ensure_ascii=False))
            connection.execute(
                "INSERT INTO run (id, started_at, finished_at, trigger, status, stats, error) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    started,
                    _iso(),
                    trigger,
                    status_text,
                    json.dumps(stats, ensure_ascii=False),
                    "",
                ),
            )
            connection.execute("COMMIT")
        log(
            "memory.run",
            "Memory consolidation finished",
            run=run_id,
            trigger=trigger,
            dry_run=dry_run,
            promoted=stats["promoted"],
            status=status_text,
        )
        return {
            "ok": True,
            "run_id": run_id,
            "status": status_text,
            "dry_run": dry_run,
            "stats": stats,
            "promoted": [
                {
                    "id": item["id"],
                    "text": item["text"][:400],
                    "score": item["score"],
                    "theme": item.get("theme") or "",
                }
                for item in promoted
            ],
            "capabilities": safe_capabilities(),
        }
    except Exception as exc:  # noqa: BLE001 - reported to the page and the log
        error = _redact(str(exc))[:500]
        # promote() writes MEMORY.md before the database commits. When the run
        # then fails, take those entries back out so the file matches the
        # rolled-back index instead of leaving them published.
        if written and not committed:
            _remove_promoted_entries({item["id"] for item in written})
        if connection is not None:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.DatabaseError:
                pass
        log("memory.error", "Memory consolidation failed", run=run_id, error=error)
        raise
    finally:
        if connection is not None:
            connection.close()
        _RUN_LOCK.release()
        _set_progress("", notify=not dry_run)
        if not dry_run:
            # A memory view open on another device shows the new entries and
            # counts at once. A dry run writes nothing, so it tells nobody.
            publish_live_change("memory")


_PROGRESS_LOCK = threading.Lock()
_PROGRESS: dict[str, Any] = {}


def progress() -> dict[str, Any]:
    """Report the phase a run is working on now, or an empty dict when idle."""
    with _PROGRESS_LOCK:
        return dict(_PROGRESS)


def _set_progress(phase: str, *, notify: bool = True) -> None:
    """Record the running phase and tell open memory views about it.

    A dry run keeps the phase readable for the page that asked for it, but
    *notify* is false there: a preview writes nothing, so it tells nobody.
    """
    with _PROGRESS_LOCK:
        if phase:
            _PROGRESS.update({"phase": phase, "started_at": _iso()})
        else:
            _PROGRESS.clear()
    if notify:
        publish_live_change("memory")


def status(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Report the state of the memory system without running anything."""
    config = settings_from(settings)
    # A run holds one long write transaction; polling status must read the
    # committed state instead of queueing behind that lock.
    try:
        if not (_RUN_LOCK.locked() and DATABASE_FILE.exists()):
            ensure_storage()
    except sqlite3.DatabaseError:
        pass
    # A corrupt or locked database must degrade to an empty report, not a
    # 500: the status page is how the user would see what is wrong.
    counts: dict[str, int] = {}
    last_run = ""
    last_status = ""
    last_date = ""
    last_stats = "{}"
    stored_messages = 0
    conversations = 0
    try:
        with _session() as connection:
            counts = {
                row["state"]: int(row["count"])
                for row in connection.execute(
                    "SELECT state, COUNT(*) AS count FROM candidate GROUP BY state"
                )
            }
            last_run = _get_meta(connection, "last_run_at", "")
            last_status = _get_meta(connection, "last_run_status", "")
            last_date = _get_meta(connection, "last_run_date", "")
            last_stats = _get_meta(connection, "last_stats", "{}")
            stored_messages = int(
                connection.execute("SELECT COUNT(*) AS count FROM message").fetchone()[
                    "count"
                ]
            )
            conversations = int(
                connection.execute("SELECT COUNT(*) AS count FROM source").fetchone()[
                    "count"
                ]
            )
    except sqlite3.DatabaseError:
        pass
    try:
        parsed_stats = json.loads(last_stats)
    except json.JSONDecodeError:
        parsed_stats = {}
    return {
        "enabled": bool(config["enabled"]),
        "schedule": config["schedule"],
        "lookback_days": config["lookback_days"],
        "threshold": config["threshold"],
        "idle_minutes": config["idle_minutes"],
        "max_items": config["max_items"],
        "llm": bool(config["llm"]),
        "provider": config["provider"],
        "model": config["model"],
        "base_url": config["base_url"],
        "window_end": config["window_end"],
        "running": is_running(),
        "progress": progress(),
        "idle_seconds": int(idle_seconds()),
        "last_run_at": last_run,
        "last_run_status": last_status,
        "last_run_date": last_date,
        "last_stats": parsed_stats,
        "counts": counts,
        "messages": stored_messages,
        "conversations": conversations,
        "promoted_entries": len(entries()),
        "paths": {
            "memory_dir": str(MEMORY_DIR),
            "memory_file": str(MEMORY_FILE),
            "dreams_file": str(DREAMS_FILE),
            "database": str(DATABASE_FILE),
        },
        "capabilities": safe_capabilities(),
    }


def reindex() -> dict[str, int]:
    """Reset the derived index; the next run ingests history again."""
    # Take the same lock a run takes: rebuilding the index halfway through a
    # consolidation would interleave two writers on the same tables.
    if not _RUN_LOCK.acquire(blocking=False):
        raise RuntimeError("memory_busy")
    try:
        ensure_storage()
        with _session() as connection:
            connection.execute("DELETE FROM message")
            connection.execute("DELETE FROM candidate")
            connection.execute("DELETE FROM cluster")
            connection.execute("DELETE FROM source")
            try:
                connection.execute("DELETE FROM message_fts")
            except sqlite3.DatabaseError:
                pass
            from .index import _vec_state

            if _vec_state(connection)["ready"]:
                try:
                    connection.execute("DELETE FROM message_vec")
                except sqlite3.DatabaseError:
                    pass
            _set_meta(connection, "last_ingest_at", "")
        log(
            "memory.reindex",
            "Reset the memory index; the next run rebuilds it from history",
        )
        publish_live_change("memory")
        return {"ok": True}
    finally:
        _RUN_LOCK.release()
