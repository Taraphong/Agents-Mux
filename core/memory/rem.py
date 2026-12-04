"""REM Sleep: group recurring candidates into clusters and label their themes."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import timedelta
from typing import Any

from .config import MAX_CANDIDATES_PER_RUN, MAX_LLM_ITEMS, _iso, now_local
from .index import _unpack
from .llm import _ask_model, _llm_available
from .text import compare_text, cosine, embed, keywords, normalize_text

__all__ = ["rem_sleep"]


def rem_sleep(
    connection: sqlite3.Connection,
    config: dict[str, Any],
    settings: dict[str, Any],
    run_id: str,
    language: str,
    stats: dict[str, Any],
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Group recurring candidates into themes and label them.

    Returns the clusters keyed by id and the model's per-candidate reply, which
    the scoring phase reuses so the run never calls the model twice.
    """
    now = now_local()
    window_start = now - timedelta(days=int(config["lookback_days"]))
    # Clusters are rebuilt every run, so old ones are only noise: keep the last
    # couple of windows for context and drop the rest.
    connection.execute(
        "DELETE FROM cluster WHERE created_at < ?",
        (_iso(now - timedelta(days=max(14, int(config["lookback_days"]) * 2))),),
    )
    rows = connection.execute(
        "SELECT * FROM candidate WHERE state IN ('staged', 'rejected') AND last_seen >= ? "
        "ORDER BY occurrences DESC, last_seen DESC LIMIT ?",
        (_iso(window_start), MAX_CANDIDATES_PER_RUN),
    ).fetchall()
    stats["candidates_in_window"] = len(rows)
    groups: list[dict[str, Any]] = []
    for row in rows:
        vector = _unpack(row["embedding"]) or embed(compare_text(row["text"]))
        placed = False
        for group in groups:
            if cosine(vector, group["centroid"]) >= 0.80:
                group["rows"].append((row, vector))
                size = len(group["rows"])
                group["centroid"] = [
                    (total * (size - 1) + value) / size
                    for total, value in zip(group["centroid"], vector)
                ]
                placed = True
                break
        if not placed:
            groups.append({"centroid": vector, "rows": [(row, vector)]})

    model_reply: dict[str, dict[str, Any]] = {}
    stats["llm_skipped"] = bool(config["llm"]) and not _llm_available(settings, config)
    if config["llm"] and not stats["llm_skipped"]:
        # The prompt is capped by size as well as by count: a small local model
        # has a 2-4k context, and a 25-item prompt would silently truncate.
        payload: list[dict[str, Any]] = []
        budget = 9_000
        for row in rows:
            item = {
                "id": row["id"],
                "text": row["text"][:600],
                "context": (row["context"] or "")[:300],
                "seen": row["occurrences"],
            }
            size = len(item["text"]) + len(item["context"])
            if len(payload) >= MAX_LLM_ITEMS or size > budget:
                break
            payload.append(item)
            budget -= size
        model_reply, error = _ask_model(settings, config, payload, language)
        stats["llm_calls"] = 1 if payload else 0
        stats["llm_error"] = error

    for group in groups:
        cluster_id = str(uuid.uuid4())
        combined = " ".join(row["text"] for row, _vector in group["rows"])
        label = next(
            (
                model_reply[row["id"]]["theme"]
                for row, _vector in group["rows"]
                if row["id"] in model_reply and model_reply[row["id"]]["theme"]
            ),
            "",
        )
        if not label:
            # Without a model, the most repeated candidate reads far better than
            # a bag of Thai character trigrams.
            label = normalize_text(group["rows"][0][0]["text"])[:40]
        theme_label = label[:80]
        connection.execute(
            "INSERT INTO cluster (id, label, theme, keywords, size, window_start, window_end, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                cluster_id,
                theme_label,
                theme_label,
                json.dumps(keywords(combined, 8), ensure_ascii=False),
                len(group["rows"]),
                _iso(window_start),
                _iso(now),
                _iso(now),
            ),
        )
        for row, _vector in group["rows"]:
            connection.execute(
                "UPDATE candidate SET cluster_id = ? WHERE id = ?",
                (cluster_id, row["id"]),
            )
        group["id"] = cluster_id
        group["theme"] = theme_label
        group["keywords"] = keywords(combined, 6)
    stats["clusters"] = len(groups)
    return {group["id"]: group for group in groups}, model_reply
