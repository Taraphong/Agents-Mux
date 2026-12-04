"""Deep Sleep: scoring, promotion, the MEMORY.md entries and DREAMS.md.

MEMORY.md is the durable store: every entry carries a hidden marker with its
id, score, date, sources, content hash and pin, and every rewrite goes through
a temporary file so a crash never leaves a half-written vault behind.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

from core.config import DEFAULT_MEMORY_SETTINGS

from .config import (
    DREAMS_FILE,
    DREAMS_MAX_BYTES,
    MAX_CANDIDATES_PER_RUN,
    MEMORY_FILE,
    MEMORY_HEADING,
    _iso,
    _parse_dt,
    now_local,
)
from .index import _session, _unpack
from .runtime import _RUN_LOCK, log
from .text import _hash, _redact, compare_text, cosine, embed

__all__ = [
    "entries",
    "forget",
    "pin",
    "promote",
    "recent_dreams",
    "score_candidates",
    "write_dreams",
]

_EXPLICIT_RE = re.compile(
    r"(จำไว้|จำเอาไว้|อย่าลืม|ความจำ|remember (?:that|this)|note that|important[: ]|สำคัญ)",
    re.IGNORECASE,
)
_MEMORY_MARKER_RE = re.compile(
    r"<!-- mem:(?P<id>[0-9a-fA-F-]{36}) score=(?P<score>[0-9.]+) "
    r"date=(?P<date>[^ ]+) sources=(?P<sources>[^ ]*)"
    r"(?: hash=(?P<hash>[0-9a-f]{64}))?"
    r"(?: pin=(?P<pin>1))? -->\n"
    r"(?P<body>(?:(?!<!-- (?:mem:|/mem:)).)*)",
    re.DOTALL,
)


def _importance_of(
    row: sqlite3.Row, model_reply: dict[str, dict[str, Any]]
) -> tuple[float, str]:
    """Return the model's importance (or a local estimate) and the theme."""
    reply = model_reply.get(row["id"])
    if reply:
        return float(reply["importance"]) / 5.0, reply.get("theme") or ""
    text = row["text"]
    score = 2.0
    if _EXPLICIT_RE.search(text):
        score += 2.0
    if len(text) > 240:
        score += 0.5
    if re.search(r"\d", text):
        score += 0.5
    return min(5.0, score) / 5.0, ""


def score_candidates(
    connection: sqlite3.Connection,
    config: dict[str, Any],
    model_reply: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Score every candidate and return the passing ones plus the count."""
    now = now_local()
    lookback = max(1, int(config["lookback_days"]))
    existing = entries()
    promoted_vectors = [
        (item["text"], embed(compare_text(item["text"]))) for item in existing
    ]
    cluster_themes = {
        row["id"]: str(row["theme"] or row["label"] or "")
        for row in connection.execute("SELECT id, theme, label FROM cluster")
    }
    rows = connection.execute(
        "SELECT * FROM candidate WHERE state IN ('staged', 'rejected') ORDER BY last_seen DESC LIMIT ?",
        (MAX_CANDIDATES_PER_RUN,),
    ).fetchall()
    results: list[dict[str, Any]] = []
    for row in rows:
        vector = _unpack(row["embedding"]) or embed(compare_text(row["text"]))
        last_seen = _parse_dt(row["last_seen"]) or now
        age_days = max(0.0, (now - last_seen).total_seconds() / 86400)
        recency = max(0.0, 1.0 - age_days / lookback)
        frequency = min(1.0, int(row["occurrences"] or 1) / 3.0)
        importance, theme = _importance_of(row, model_reply)
        if not theme:
            theme = cluster_themes.get(row["cluster_id"], "")
        similarity = max(
            (cosine(vector, other) for _text, other in promoted_vectors), default=0.0
        )
        novelty = max(0.0, 1.0 - similarity)
        explicit = 1.0 if _EXPLICIT_RE.search(row["text"]) else 0.0
        duplicate_penalty = 1.0 if similarity >= 0.90 else 0.0
        score = (
            0.30 * recency
            + 0.25 * frequency
            + 0.25 * importance
            + 0.10 * novelty
            + 0.10 * explicit
            - 0.20 * duplicate_penalty
        )
        score = round(max(0.0, min(1.0, score)), 3)
        # A memory that already exists must not be promoted again just because
        # the index was rebuilt and gave the candidate a new id; 0.95 on the
        # lexical embedding means the same sentence.
        already_remembered = similarity >= 0.95
        passes = (
            not already_remembered
            and score >= float(config["threshold"])
            and (importance >= 0.6 or int(row["occurrences"] or 1) >= 2 or explicit > 0)
        )
        breakdown = {
            "recency": round(recency, 3),
            "frequency": round(frequency, 3),
            "importance": round(importance, 3),
            "novelty": round(novelty, 3),
            "explicit": explicit,
            "duplicate_penalty": duplicate_penalty,
        }
        connection.execute(
            "UPDATE candidate SET score = ?, breakdown = ?, state = ?, cluster_id = COALESCE(cluster_id, ?) "
            "WHERE id = ?",
            (
                score,
                json.dumps(breakdown),
                "staged",
                row["cluster_id"],
                row["id"],
            ),
        )
        if passes:
            results.append(
                {
                    "id": row["id"],
                    "text": row["text"],
                    "score": score,
                    "theme": theme,
                    "context": row["context"] or "",
                    "conversation_id": row["conversation_id"],
                    "norm_hash": row["norm_hash"],
                    "occurrences": int(row["occurrences"] or 1),
                    "explicit": explicit > 0,
                    "breakdown": breakdown,
                }
            )
    results.sort(key=lambda item: item["score"], reverse=True)
    # Two near-identical notes can reach the threshold in the same night; only
    # the first one becomes a memory, the other stays staged.
    unique: list[dict[str, Any]] = []
    accepted: list[list[float]] = []
    for item in results:
        vector = embed(compare_text(item["text"]))
        if any(cosine(vector, other) >= 0.90 for other in accepted):
            continue
        accepted.append(vector)
        unique.append(item)
    return unique, len(rows)


def _ensure_heading(path: Path, heading: str, header: str) -> None:
    """Create a Markdown file with a heading once, never rewriting user edits."""
    if path.exists():
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{header}\n\n{heading}\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def promote(entries_to_add: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """Append accepted memories to MEMORY.md under hidden markers."""
    _ensure_heading(
        MEMORY_FILE,
        MEMORY_HEADING,
        "# MEMORY\n\nLong-term memory promoted from conversations. "
        "Each entry carries a hidden marker so the engine can update or forget it.",
    )
    today = now_local().strftime("%Y-%m-%d")
    written: list[dict[str, Any]] = []
    try:
        text = MEMORY_FILE.read_text(encoding="utf-8")
    except OSError:
        text = ""
    if MEMORY_HEADING not in text:
        text = text.rstrip() + f"\n\n{MEMORY_HEADING}\n"
    for item in entries_to_add[:limit]:
        if f"<!-- mem:{item['id']}" in text:
            continue
        theme = str(item.get("theme") or "").strip()
        body = item["text"].strip()[:600]
        # Without a model the label is just the start of the sentence; do not
        # print it twice when it adds nothing.
        if theme and not body.startswith(theme):
            line = f"- **{theme}** — {body}\n"
        else:
            line = f"- {body}\n"
        # The hash of the full text is written with the entry so Forget still
        # suppresses it after a reindex removed the candidate row.
        norm_hash = str(item.get("norm_hash") or "").strip()
        hash_field = (
            f" hash={norm_hash}" if re.fullmatch(r"[0-9a-fA-F]{64}", norm_hash) else ""
        )
        block = (
            f"\n<!-- mem:{item['id']} score={item['score']:.3f} date={today} "
            f"sources={str(item.get('conversation_id') or '')[:36]}{hash_field} -->\n"
            + line
            + f"<!-- /mem:{item['id']} -->\n"
        )
        text += block
        written.append(item)
    _atomic_write_memory(text)
    return written


def write_dreams(
    stats: dict[str, Any], promoted: list[dict[str, Any]], language: str
) -> None:
    """Append the readable nightly summary to DREAMS.md."""
    DREAMS_FILE.parent.mkdir(parents=True, exist_ok=True)
    if DREAMS_FILE.exists():
        existing = DREAMS_FILE.read_text(encoding="utf-8")
    else:
        existing = "# DREAMS\n\nNightly notes from the memory filter.\n"
    stamp = now_local().strftime("%Y-%m-%d %H:%M")
    themes = ", ".join(stats.get("themes") or []) or "-"
    lines = [
        "",
        f"## {stamp}",
        f"- สแกน {stats.get('messages', 0)} ข้อความใหม่ · ผู้สมัคร {stats.get('candidates_in_window', 0)} รายการ · ผ่านเกณฑ์ {len(promoted)}"
        if language == "th"
        else f"- Scanned {stats.get('messages', 0)} new messages · {stats.get('candidates_in_window', 0)} candidates · {len(promoted)} promoted",
        f"- ธีม: {themes}" if language == "th" else f"- Themes: {themes}",
    ]
    for item in promoted[:8]:
        lines.append(f"- ⭐ **{item.get('theme') or 'Note'}** — {item['text'][:160]}")
    if not promoted:
        lines.append(
            "- ไม่มีอะไรผ่านเกณฑ์คืนนี้"
            if language == "th"
            else "- Nothing passed the threshold tonight"
        )
    # Write through the atomic helper: a crash mid-write must not leave a
    # half-written section in the file. Read-modify-write is safe because the
    # only caller, run(), already holds the run lock.
    _atomic_write_text(DREAMS_FILE, existing + "\n".join(lines) + "\n")
    _trim_dreams()


def _trim_dreams() -> None:
    """Keep DREAMS.md from growing without bound."""
    try:
        if DREAMS_FILE.stat().st_size <= DREAMS_MAX_BYTES:
            return
        text = DREAMS_FILE.read_text(encoding="utf-8")
    except OSError:
        return
    sections = text.split("\n## ")
    header, body = sections[0], sections[1:]
    kept: list[str] = []
    size = len(header)
    for section in reversed(body):
        size += len(section) + 4
        if size > DREAMS_MAX_BYTES // 2:
            break
        kept.append(section)
    _atomic_write_text(
        DREAMS_FILE, header + "".join("\n## " + item for item in reversed(kept))
    )


def entries() -> list[dict[str, Any]]:
    """Read the promoted memories back out of MEMORY.md."""
    try:
        text = MEMORY_FILE.read_text(encoding="utf-8")
    except OSError:
        return []
    items: list[dict[str, Any]] = []
    for match in _MEMORY_MARKER_RE.finditer(text):
        body = match.group("body").strip()
        if body.startswith("- "):
            body = body[2:]
        try:
            score_value = float(match.group("score"))
        except ValueError:
            # A hand-edited marker must not break the whole list.
            score_value = 0.0
        items.append(
            {
                "id": match.group("id"),
                "score": score_value,
                "date": match.group("date"),
                "sources": [part for part in match.group("sources").split(",") if part],
                "text": body.strip(),
                "pinned": match.group("pin") == "1",
            }
        )
    items.sort(key=lambda item: (item["date"], item["score"]), reverse=True)
    return items


def _memory_entry_bounds(text: str, memory_id: str) -> tuple[int, int]:
    """Return the start and end offsets of one promoted entry in MEMORY.md."""
    marker = f"<!-- mem:{memory_id}"
    start = text.find(marker)
    if start == -1:
        return -1, -1
    end_marker = f"<!-- /mem:{memory_id} -->"
    end = text.find(end_marker, start)
    if end != -1:
        end += len(end_marker)
        if end < len(text) and text[end] == "\n":
            end += 1
    else:
        # Entries written before the end marker ran to the next entry or to the
        # end of the file. A blank line separates the last entry from notes the
        # owner added afterwards, so that is the safest end for an old entry.
        following = text.find("<!-- mem:", start + len(marker))
        if following != -1:
            end = following
        else:
            blank = text.find("\n\n", start)
            end = blank + 1 if blank != -1 else len(text)
    # The writer puts one blank line in front of each entry.
    if start > 0 and text[start - 1] == "\n":
        start -= 1
    return start, end


def _remove_promoted_entries(memory_ids: set[str]) -> None:
    """Take entries a failed run just wrote back out of MEMORY.md."""
    try:
        text = MEMORY_FILE.read_text(encoding="utf-8")
    except OSError:
        return
    updated = text
    for memory_id in memory_ids:
        start, end = _memory_entry_bounds(updated, memory_id)
        if start != -1:
            updated = updated[:start] + updated[end:]
    if updated == text:
        return
    try:
        _atomic_write_memory(updated)
    except OSError:
        pass


def pin(memory_id: str, pinned: bool) -> bool:
    """Set or clear the pin on one promoted memory.

    A pinned entry is kept when MEMORY.md is trimmed to its entry cap.
    """
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", str(memory_id or "")):
        return False
    # The pin edits MEMORY.md, so it must not interleave with a run's rewrite.
    if not _RUN_LOCK.acquire(blocking=False):
        raise RuntimeError("memory_busy")
    try:
        try:
            text = MEMORY_FILE.read_text(encoding="utf-8")
        except OSError:
            return False
        start = text.find(f"<!-- mem:{memory_id} ")
        if start == -1:
            return False
        end = text.find(" -->", start)
        if end == -1:
            return False
        line = text[start : end + len(" -->")]
        if pinned and " pin=1" not in line:
            updated_line = line[: -len(" -->")].rstrip() + " pin=1 -->"
        elif not pinned and " pin=1" in line:
            updated_line = line.replace(" pin=1", "", 1)
        else:
            return True
        # A write failure is a server error, not a missing entry: let the
        # caller report memory_pin_failed. Writing through the atomic helper
        # keeps the old file intact when the replacement cannot be completed.
        _atomic_write_memory(text[:start] + updated_line + text[end + len(" -->") :])
        return True
    finally:
        _RUN_LOCK.release()


def _atomic_write_text(path: Path, text: str) -> None:
    """Replace a text file only after the complete new text is on disk."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def _atomic_write_memory(text: str) -> None:
    """Replace MEMORY.md only after the complete new text is on disk."""
    _atomic_write_text(MEMORY_FILE, text)


def _trim_to_cap(max_total: int, protect: set[str] | None = None) -> list[str]:
    """Drop the oldest unpinned entries beyond the cap and return their ids.

    Called while a run holds the run lock, so it never takes the lock itself.
    Pinned entries are never evicted, so the cap can be exceeded when more
    entries are pinned than the cap allows.
    """
    try:
        max_total = max(1, int(max_total))
    except (TypeError, ValueError):
        max_total = int(DEFAULT_MEMORY_SETTINGS["max_entries"])
    items = entries()
    excess = len(items) - max_total
    if excess <= 0:
        return []
    protected = protect or set()
    if protected:
        # New entries may fill only the room the pinned entries leave; beyond
        # that the lowest-scoring new entries are evictable like any other.
        capacity = max(0, max_total - sum(1 for item in items if item["pinned"]))
        ranked = sorted(
            (item for item in items if item["id"] in protected),
            key=lambda item: (item["score"], item["date"], item["id"]),
            reverse=True,
        )
        protected = {item["id"] for item in ranked[:capacity]}
    candidates = sorted(
        (item for item in items if not item["pinned"] and item["id"] not in protected),
        key=lambda item: (item["date"], item["score"], item["id"]),
    )
    if not candidates:
        return []
    try:
        text = MEMORY_FILE.read_text(encoding="utf-8")
    except OSError:
        return []
    removed: list[str] = []
    for item in candidates[:excess]:
        start, end = _memory_entry_bounds(text, item["id"])
        if start == -1:
            continue
        text = text[:start] + text[end:]
        removed.append(item["id"])
    if removed:
        try:
            _atomic_write_memory(text)
        except OSError:
            # The old file is untouched, so nothing was evicted after all.
            return []
    return removed


def forget(memory_id: str) -> bool:
    """Remove one promoted memory from MEMORY.md and mark it forgotten."""
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", str(memory_id or "")):
        return False
    # Serialise with run(): promote() rewrites the whole file, so a forget that
    # wrote in between could be undone by the run's older snapshot.
    if not _RUN_LOCK.acquire(blocking=False):
        raise RuntimeError("memory_busy")
    try:
        try:
            text = MEMORY_FILE.read_text(encoding="utf-8")
        except OSError:
            return False
        start, end = _memory_entry_bounds(text, memory_id)
        if start == -1:
            return False
        updated = text[:start] + text[end:]
        # Remember the text itself, not only the index row: after a rebuild the
        # candidate may be gone, and the entry would otherwise come straight
        # back. The marker keeps the hash of the untruncated original text.
        remembered = ""
        stored_hash = ""
        for match in _MEMORY_MARKER_RE.finditer(text):
            if match.group("id") == memory_id:
                remembered = match.group("body").strip()
                stored_hash = match.group("hash") or ""
                break
        plain = re.sub(
            r"^(?:- )?(?:\*\*[^*]{1,80}\*\*\s*—\s*)?", "", remembered
        ).strip()
        hashes = []
        if stored_hash:
            hashes.append((stored_hash, (plain or remembered)[:500]))
        if plain:
            hashes.append((_hash(compare_text(plain).lower()), plain[:500]))
        # The tombstone is what keeps the text out of the index after a rebuild,
        # so it is committed before the entry disappears from MEMORY.md. A
        # failed write leaves the marker in place and the user can retry.
        try:
            with _session() as connection:
                row = connection.execute(
                    "SELECT norm_hash, text FROM candidate WHERE memory_id = ? OR id = ?",
                    (memory_id, memory_id),
                ).fetchone()
                if row is not None:
                    hashes.append((row["norm_hash"], str(row["text"])[:500]))
                for text_hash, body in hashes:
                    connection.execute(
                        "INSERT OR REPLACE INTO forgotten(text_hash, forgotten_at, text) VALUES (?, ?, ?)",
                        (text_hash, _iso(), body),
                    )
                # Drop the vector too: a forgotten memory must not keep
                # influencing novelty checks through a stale embedding.
                connection.execute(
                    "UPDATE candidate SET state = 'forgotten', memory_id = NULL, embedding = NULL "
                    "WHERE memory_id = ? OR id = ?",
                    (memory_id, memory_id),
                )
        except sqlite3.DatabaseError as exc:
            log(
                "memory.error",
                "Could not record a forgotten memory",
                memory=memory_id,
                error=_redact(str(exc))[:200],
            )
            raise RuntimeError("memory_forget_failed") from None
        _atomic_write_memory(updated)
        log("memory.forget", "Removed a promoted memory", memory=memory_id)
        return True
    finally:
        _RUN_LOCK.release()


def recent_dreams(limit: int = 120) -> str:
    """Return the newest part of DREAMS.md for the page."""
    try:
        text = DREAMS_FILE.read_text(encoding="utf-8")
    except OSError:
        return ""
    return text[-limit * 120 :]
