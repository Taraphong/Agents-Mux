"""Retrieval: the bounded memory block injected into a chat system prompt."""

from __future__ import annotations

import threading
import unicodedata
from datetime import datetime
from typing import Any

from .config import (
    RETRIEVAL_HALF_LIFE_DAYS,
    RETRIEVAL_HEADER,
    RETRIEVAL_ITEM_CHARS,
    RETRIEVAL_MIN_SIMILARITY,
    now_local,
    settings_from,
)
from .deep import entries
from .runtime import log
from .text import _redact, compare_text, cosine, embed

__all__ = ["build_context"]

_CONTEXT_CACHE_LOCK = threading.Lock()
_CONTEXT_CACHE: dict[str, Any] = {"key": None, "items": []}


def _context_entries() -> list[dict[str, Any]]:
    """Promoted memories plus their vectors, cached until MEMORY.md changes."""
    from .config import MEMORY_FILE

    try:
        stat = MEMORY_FILE.stat()
    except OSError:
        with _CONTEXT_CACHE_LOCK:
            _CONTEXT_CACHE["key"] = None
            _CONTEXT_CACHE["items"] = []
        return []
    key = (stat.st_mtime_ns, stat.st_size)
    with _CONTEXT_CACHE_LOCK:
        if _CONTEXT_CACHE["key"] == key:
            return _CONTEXT_CACHE["items"]
        items: list[dict[str, Any]] = []
        for entry in entries():
            if not entry["text"].strip():
                continue
            # Keep the raw text here: redaction happens when the block is built,
            # so a key registered after this cache was filled is still masked.
            items.append({**entry, "vector": embed(entry["text"])})
        _CONTEXT_CACHE["key"] = key
        _CONTEXT_CACHE["items"] = items
        return items


def _context_age_days(date_text: Any) -> float | None:
    """Days since the entry was promoted, or None when the date is unusable."""
    try:
        day = datetime.strptime(str(date_text or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    return max(0.0, (now_local().date() - day).days)


def _context_truncate(text: str, limit: int) -> str:
    """One line of an entry, cut at the limit without splitting a combining mark."""
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    cut = value[:limit]
    combining = {"Mn", "Mc", "Me"}
    while (
        cut
        and len(cut) < len(value)
        and unicodedata.category(value[len(cut)]) in combining
    ):
        cut = cut[:-1]
    while cut and cut[-1] in {"\u200d", "\ufe0f"}:
        cut = cut[:-1]
    return cut.rstrip()


def _context_score(
    similarity: float, importance: float, age_days: float | None
) -> float:
    """Blend relevance, an entry's promotion score and its age."""
    days = 30.0 if age_days is None else age_days
    recency = 0.5 ** (days / RETRIEVAL_HALF_LIFE_DAYS)
    return 0.6 * similarity + 0.25 * importance + 0.15 * recency


def build_context(query: str, app_settings: Any) -> tuple[str, list[str]]:
    """Build a bounded memory block for the chat system prompt.

    Returns the block and the ids it contains. Any storage or settings problem
    yields an empty block: memory is an enhancement and must never stop a chat
    turn from being answered.
    """
    try:
        config = settings_from(app_settings)
        if not config.get("retrieval"):
            return "", []
        text = compare_text(query or "")
        if not text:
            return "", []
        candidates = _context_entries()
        if not candidates:
            return "", []

        query_vector = embed(text)
        scored: list[tuple[float, dict[str, Any]]] = []
        for item in candidates:
            similarity = max(0.0, cosine(query_vector, item["vector"]))
            if similarity < RETRIEVAL_MIN_SIMILARITY:
                continue
            try:
                importance = min(1.0, max(0.0, float(item.get("score") or 0.0)))
            except (TypeError, ValueError):
                importance = 0.0
            scored.append(
                (
                    _context_score(
                        similarity, importance, _context_age_days(item.get("date"))
                    ),
                    item,
                )
            )
        if not scored:
            return "", []
        scored.sort(
            key=lambda pair: (pair[0], str(pair[1].get("date") or ""), pair[1]["id"]),
            reverse=True,
        )

        budget = int(config["retrieval_chars"])
        limit = int(config["retrieval_items"])
        # The block is the header, a blank line, then the entries. Counting the
        # blank line up front keeps an exact-fit entry inside the budget.
        total = len(RETRIEVAL_HEADER) + 2
        if total >= budget:
            return "", []
        lines: list[str] = []
        ids: list[str] = []
        for _score, item in scored:
            if len(ids) >= limit:
                break
            body = _context_truncate(_redact(item["text"]), RETRIEVAL_ITEM_CHARS)
            if not body:
                continue
            line = "- ({}) {}".format(item.get("date") or "undated", body)
            cost = len(line) + (1 if lines else 0)
            if total + cost > budget:
                break
            lines.append(line)
            ids.append(item["id"])
            total += cost
        if not lines:
            return "", []
        block = RETRIEVAL_HEADER + "\n\n" + "\n".join(lines)
        log(
            "memory.context",
            "Attached memories to a chat prompt",
            count=len(ids),
            chars=len(block),
        )
        return block, ids
    except Exception as exc:
        log(
            "memory.context_failed",
            "Could not build the chat memory context",
            error=_redact(str(exc))[:200],
        )
        return "", []
