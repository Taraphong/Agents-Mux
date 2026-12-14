"""Token usage ledger.

Every provider answer carries a usage object with the tokens it consumed. This
module appends one JSON line per answered request to a small local file, so the
dashboard can report totals per day, provider and model without asking
the provider again.

The ledger is machine-specific user data: it is never committed, it is not
copied to Termux by the deploy step, and it is treated as a secret when machine
access is off. A write failure must never break a chat turn, so
:func:`record_usage` only logs and returns.
"""

import json
import os
import threading
from datetime import datetime, time, timedelta
from pathlib import Path
from typing import Any

from core.live import publish as publish_live_change
from core.log import log_event

USAGE_FILE = Path(os.getenv("AI_WEB_USAGE_FILE", ".app-usage.jsonl"))
# The dashboard offers exactly these windows; any other value falls back to a
# week instead of inventing a range the UI cannot show.
USAGE_RANGES = (1, 7, 14, 30)
DEFAULT_USAGE_RANGE = 7
USAGE_LOCK = threading.Lock()


def usage_file_path() -> Path:
    """Return the ledger path, honouring a test override set after import."""
    override = os.getenv("AI_WEB_USAGE_FILE", "").strip()
    return Path(override) if override else USAGE_FILE


def token_count(value: Any) -> int:
    """Read one token field, ignoring booleans and negative or text values."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int) and value > 0:
        return value
    return 0


def reasoning_inside_output(
    input_tokens: int,
    output_tokens: int,
    reasoning_tokens: int,
    total_tokens: int,
) -> bool:
    """Whether the provider already counted the reasoning tokens in its output.

    OpenAI-compatible APIs report ``completion_tokens`` that include
    ``reasoning_tokens``, so adding the two would count them twice. Gemini
    reports thoughts beside the answer and adds them to its total. The total the
    provider sent says which of the two happened.
    """
    if reasoning_tokens <= 0 or total_tokens <= 0:
        return False
    without = abs(total_tokens - (input_tokens + output_tokens))
    with_reasoning = abs(
        total_tokens - (input_tokens + output_tokens + reasoning_tokens)
    )
    return without < with_reasoning


def usage_entry(
    provider: Any, model: Any, usage: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Build one ledger entry, or None when the usage object has no tokens."""
    if not isinstance(usage, dict):
        return None
    input_tokens = token_count(usage.get("input_tokens"))
    output_tokens = token_count(usage.get("output_tokens"))
    reasoning_tokens = token_count(usage.get("reasoning_tokens"))
    total_tokens = token_count(usage.get("total_tokens"))
    if not total_tokens:
        total_tokens = input_tokens + output_tokens
    if not total_tokens:
        # A provider that reports nothing (or only a finish reason) must not
        # add an empty row that inflates the request count.
        return None
    entry = {
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "provider": str(provider or "unknown").strip().lower() or "unknown",
        "model": str(model or "").strip(),
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "reasoning_tokens": reasoning_tokens,
        "total_tokens": total_tokens,
    }
    if reasoning_inside_output(
        input_tokens, output_tokens, reasoning_tokens, total_tokens
    ):
        # Recorded so a reader never has to guess whether reasoning is part of
        # output for this line.
        entry["reasoning_in_output"] = True
    return entry


def record_usage(provider: Any, model: Any, usage: dict[str, Any] | None) -> None:
    """Append one answered request to the ledger; never raise at the caller."""
    entry = usage_entry(provider, model, usage)
    if entry is None:
        return
    line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
    try:
        with USAGE_LOCK:
            path = usage_file_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(f"{line}\n")
        # A dashboard on any device shows the new totals at once.
        publish_live_change("usage")
    except OSError as exc:
        log_event(
            "usage.write_failed",
            "Could not append to the usage ledger",
            error=str(exc)[:200],
        )


def _chart_bucket(**keys: Any) -> dict[str, Any]:
    """A day/hour row with the extra tally the usage chart needs.

    ``reasoning_in_output_tokens`` counts the reasoning a provider already
    included in its output, so the stacked bar can colour it without adding it
    to the height a second time.
    """
    return {**keys, "reasoning_in_output_tokens": 0, **_empty_totals()}


def _reasoning_already_in_output(entry: dict[str, Any]) -> int:
    """Reasoning tokens this ledger line already counts inside its output."""
    reasoning = token_count(entry.get("reasoning_tokens"))
    if reasoning <= 0:
        return 0
    flag = entry.get("reasoning_in_output")
    if isinstance(flag, bool):
        return reasoning if flag else 0
    # Lines written before the flag existed: infer it from the provider's total.
    if reasoning_inside_output(
        token_count(entry.get("input_tokens")),
        token_count(entry.get("output_tokens")),
        reasoning,
        token_count(entry.get("total_tokens")),
    ):
        return reasoning
    return 0


def _entry_time(value: Any) -> datetime | None:
    """Parse a ledger timestamp, or None when the line is unreadable."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def read_usage_entries(cutoff: datetime | None = None) -> list[dict[str, Any]]:
    """Read valid ledger entries, skipping blank or damaged lines.

    If *cutoff* is provided, entries with a timestamp before the cutoff are
    skipped. This avoids parsing and retaining entries outside the requested
    window when the ledger grows large.
    """
    path = usage_file_path()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            # Iterate line by line instead of reading all into memory
            entries: list[dict[str, Any]] = []
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(item, dict):
                    continue
                timestamp = _entry_time(item.get("ts"))
                if timestamp is None:
                    continue
                if cutoff is not None and timestamp < cutoff:
                    continue
                entries.append(item)
            return entries
    except FileNotFoundError:
        return []
    except OSError as exc:
        log_event(
            "usage.read_failed", "Could not read the usage ledger", error=str(exc)[:200]
        )
        return []


def _empty_totals() -> dict[str, int]:
    return {
        "requests": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "total_tokens": 0,
    }


def _add_tokens(target: dict[str, int], entry: dict[str, Any]) -> None:
    target["requests"] += 1
    target["input_tokens"] += token_count(entry.get("input_tokens"))
    target["output_tokens"] += token_count(entry.get("output_tokens"))
    target["reasoning_tokens"] += token_count(entry.get("reasoning_tokens"))
    total = token_count(entry.get("total_tokens"))
    if not total:
        total = token_count(entry.get("input_tokens")) + token_count(
            entry.get("output_tokens")
        )
    target["total_tokens"] += total


def normalize_usage_range(days: Any) -> int:
    """Return one of the offered windows, defaulting to a week."""
    try:
        value = int(days)
    except (TypeError, ValueError):
        return DEFAULT_USAGE_RANGE
    return value if value in USAGE_RANGES else DEFAULT_USAGE_RANGE


def usage_cutoff(days: Any, now: datetime | None = None) -> datetime:
    """The first moment of the oldest day in the range.

    Every dashboard panel measures the same window, so the tool table and the
    token chart never disagree about which days they cover.
    """
    current = now or datetime.now().astimezone()
    first_day = current.date() - timedelta(days=normalize_usage_range(days) - 1)
    return datetime.combine(first_day, time.min).replace(tzinfo=current.tzinfo)


def summarize_usage(days: Any = DEFAULT_USAGE_RANGE) -> dict[str, Any]:
    """Aggregate the ledger over the last *days* calendar days.

    The result is shaped for the dashboard: overall totals, one row per
    provider and model, one row per provider, and a per-day series that always
    covers every day in the window so the chart has no gaps.
    """
    window = normalize_usage_range(days)
    now = datetime.now().astimezone()
    cutoff = usage_cutoff(days, now)
    first_day = cutoff.date()

    totals = _empty_totals()
    by_model: dict[tuple[str, str], dict[str, Any]] = {}
    by_provider: dict[str, dict[str, Any]] = {}
    by_day: dict[str, dict[str, Any]] = {}
    # A one-day window is charted hour by hour, so the hourly buckets are only
    # built when they will be used.
    by_hour: dict[int, dict[str, Any]] = {}

    for entry in read_usage_entries(cutoff=cutoff):
        timestamp = _entry_time(entry.get("ts"))
        if timestamp is None or timestamp < cutoff:
            continue
        provider = str(entry.get("provider") or "unknown").strip().lower() or "unknown"
        model = str(entry.get("model") or "").strip()
        day = timestamp.date().isoformat()

        _add_tokens(totals, entry)

        model_row = by_model.setdefault(
            (provider, model),
            {"provider": provider, "model": model, **_empty_totals()},
        )
        _add_tokens(model_row, entry)

        provider_row = by_provider.setdefault(
            provider, {"provider": provider, **_empty_totals()}
        )
        _add_tokens(provider_row, entry)

        day_row = by_day.setdefault(day, _chart_bucket(date=day))
        _add_tokens(day_row, entry)
        day_row["reasoning_in_output_tokens"] += _reasoning_already_in_output(entry)

        if window == 1:
            hour_row = by_hour.setdefault(
                timestamp.hour, _chart_bucket(hour=timestamp.hour)
            )
            _add_tokens(hour_row, entry)
            hour_row["reasoning_in_output_tokens"] += _reasoning_already_in_output(
                entry
            )

    daily = []
    for offset in range(window):
        day = (first_day + timedelta(days=offset)).isoformat()
        daily.append(by_day.get(day) or _chart_bucket(date=day))

    hourly = (
        [by_hour.get(hour) or _chart_bucket(hour=hour) for hour in range(24)]
        if window == 1
        else []
    )

    return {
        "days": window,
        "start": first_day.isoformat(),
        "end": now.date().isoformat(),
        "totals": totals,
        "by_model": sorted(
            by_model.values(),
            key=lambda row: (-row["total_tokens"], row["provider"], row["model"]),
        ),
        "by_provider": sorted(
            by_provider.values(),
            key=lambda row: -row["total_tokens"],
        ),
        "by_day": daily,
        # Empty unless the window is a single day; the chart then draws 24 bars.
        "by_hour": hourly,
    }
