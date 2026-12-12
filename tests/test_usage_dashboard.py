"""Token usage ledger and the dashboard endpoint.

The ledger is the only source for the Settings → Usage page, so these tests
cover the aggregation windows, provider/model grouping, damaged lines and the
reasoning-token details each provider returns.
"""

import json
from datetime import datetime, timedelta

import pytest
from flask import Flask

from core.provider_catalog import PROVIDER_LABELS
from core.providers import reasoning_token_count, with_reasoning_tokens
from core.usage import (
    normalize_usage_range,
    read_usage_entries,
    record_usage,
    summarize_usage,
    usage_cutoff,
    usage_entry,
)


@pytest.fixture(autouse=True)
def ledger_path(tmp_path, monkeypatch):
    path = tmp_path / "usage.jsonl"
    monkeypatch.setenv("AI_WEB_USAGE_FILE", str(path))
    return path


def stamp(days_ago=0, hours_ago=0):
    return (
        datetime.now().astimezone() - timedelta(days=days_ago, hours=hours_ago)
    ).isoformat(timespec="seconds")


def write_entries(path, entries):
    path.write_text(
        "".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8"
    )


def entry(provider="openai", model="gpt-4.1", **tokens):
    return {
        "ts": stamp(),
        "provider": provider,
        "model": model,
        "input_tokens": tokens.get("input_tokens", 10),
        "output_tokens": tokens.get("output_tokens", 5),
        "reasoning_tokens": tokens.get("reasoning_tokens", 0),
        "total_tokens": tokens.get("total_tokens", 15),
    }


def test_record_usage_writes_one_parseable_entry(ledger_path):
    record_usage(
        "openai",
        "gpt-4.1",
        {"input_tokens": 12, "output_tokens": 4, "total_tokens": 16},
    )

    entries = read_usage_entries()
    assert len(entries) == 1
    assert entries[0]["provider"] == "openai"
    assert entries[0]["model"] == "gpt-4.1"
    assert entries[0]["input_tokens"] == 12
    assert entries[0]["output_tokens"] == 4
    assert entries[0]["total_tokens"] == 16


def test_a_usage_without_tokens_is_not_recorded():
    record_usage("openai", "gpt-4.1", {"finish_reason": "STOP"})
    record_usage("openai", "gpt-4.1", None)
    assert read_usage_entries() == []


def test_totals_fall_back_to_input_plus_output():
    record_usage("gemini", "gemini-2.5-pro", {"input_tokens": 7, "output_tokens": 3})
    report = summarize_usage(1)
    assert report["totals"]["total_tokens"] == 10


def test_summarize_groups_by_provider_and_model(ledger_path):
    write_entries(
        ledger_path,
        [
            entry(
                "openai", "gpt-4.1", input_tokens=10, output_tokens=5, total_tokens=15
            ),
            entry(
                "openai", "gpt-4.1", input_tokens=20, output_tokens=10, total_tokens=30
            ),
            entry(
                "gemini",
                "gemini-2.5-pro",
                input_tokens=100,
                output_tokens=40,
                reasoning_tokens=8,
                total_tokens=148,
            ),
        ],
    )

    report = summarize_usage(7)

    assert report["days"] == 7
    assert report["totals"] == {
        "requests": 3,
        "input_tokens": 130,
        "output_tokens": 55,
        "reasoning_tokens": 8,
        "total_tokens": 193,
    }
    assert report["by_model"][0]["provider"] == "gemini"
    assert report["by_model"][0]["total_tokens"] == 148
    assert report["by_provider"][0]["provider"] == "gemini"
    assert {row["provider"] for row in report["by_provider"]} == {"openai", "gemini"}


def test_entries_outside_the_window_are_ignored(ledger_path):
    old = entry("openai", "gpt-4.1")
    old["ts"] = stamp(days_ago=10)
    write_entries(ledger_path, [old, entry("openai", "gpt-4.1")])

    assert summarize_usage(7)["totals"]["requests"] == 1
    assert summarize_usage(14)["totals"]["requests"] == 2
    assert summarize_usage(30)["totals"]["requests"] == 2


def test_daily_series_covers_every_day_and_has_no_gaps(ledger_path):
    write_entries(ledger_path, [entry("openai", "gpt-4.1")])
    report = summarize_usage(14)

    assert len(report["by_day"]) == 14
    assert report["by_day"][-1]["total_tokens"] == 15
    assert sum(day["requests"] for day in report["by_day"]) == 1


def test_single_day_window_is_split_into_24_hours(ledger_path):
    now = datetime.now().astimezone()
    write_entries(ledger_path, [entry("openai", "gpt-4.1"), entry("openai", "gpt-4.1")])

    report = summarize_usage(1)

    assert len(report["by_hour"]) == 24
    assert [row["hour"] for row in report["by_hour"]] == list(range(24))
    current_hour = report["by_hour"][now.hour]
    assert current_hour["requests"] == 2
    assert current_hour["total_tokens"] == 30
    assert sum(row["requests"] for row in report["by_hour"]) == 2

    # Longer windows keep the daily series and carry no hourly buckets.
    assert summarize_usage(7)["by_hour"] == []


def test_reasoning_inside_output_is_flagged_on_the_entry():
    inside = usage_entry(
        "openai",
        "gpt-4.1",
        {
            "input_tokens": 100,
            "output_tokens": 50,
            "reasoning_tokens": 20,
            "total_tokens": 150,
        },
    )
    separate = usage_entry(
        "gemini",
        "gemini-2.5-pro",
        {
            "input_tokens": 100,
            "output_tokens": 50,
            "reasoning_tokens": 20,
            "total_tokens": 170,
        },
    )

    assert inside["reasoning_in_output"] is True
    assert "reasoning_in_output" not in separate


def test_daily_row_marks_reasoning_already_counted_in_output(ledger_path):
    write_entries(
        ledger_path,
        [
            entry(
                "openai",
                "gpt-4.1",
                input_tokens=100,
                output_tokens=50,
                reasoning_tokens=20,
                total_tokens=150,
            ),
            entry(
                "gemini",
                "gemini-2.5-pro",
                input_tokens=100,
                output_tokens=50,
                reasoning_tokens=20,
                total_tokens=170,
            ),
        ],
    )

    report = summarize_usage(1)
    row = report["by_day"][-1]

    assert row["input_tokens"] == 200
    assert row["output_tokens"] == 100
    assert row["reasoning_tokens"] == 40
    assert row["reasoning_in_output_tokens"] == 20
    # What the chart stacks: reasoning counted once, and the height matches the
    # totals the providers reported.
    stacked = (
        row["input_tokens"]
        + row["output_tokens"]
        + row["reasoning_tokens"]
        - row["reasoning_in_output_tokens"]
    )
    assert stacked == row["total_tokens"] == 320
    hour_row = report["by_hour"][datetime.now().astimezone().hour]
    assert hour_row["reasoning_in_output_tokens"] == 20


def test_ledger_lines_without_the_flag_are_inferred(ledger_path):
    legacy = entry(
        "openai",
        "gpt-4.1",
        input_tokens=100,
        output_tokens=50,
        reasoning_tokens=20,
        total_tokens=150,
    )
    assert "reasoning_in_output" not in legacy
    write_entries(ledger_path, [legacy])

    assert summarize_usage(1)["by_day"][-1]["reasoning_in_output_tokens"] == 20


def test_damaged_lines_are_skipped(ledger_path):
    ledger_path.write_text(
        'not json\n{"ts": "nope", "total_tokens": 99}\n\n'
        + json.dumps(entry("openai", "gpt-4.1"))
        + "\n",
        encoding="utf-8",
    )
    assert summarize_usage(7)["totals"]["requests"] == 1


def test_days_are_clamped_to_the_four_offered_windows():
    assert normalize_usage_range(1) == 1
    assert normalize_usage_range("30") == 30
    assert normalize_usage_range(0) == 7
    assert normalize_usage_range(365) == 7
    assert summarize_usage("bad")["days"] == 7


def test_usage_cutoff_is_the_first_moment_of_the_oldest_day():
    now = datetime(2026, 12, 12, 15, 30).astimezone()
    assert usage_cutoff(1, now) == now.replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    assert usage_cutoff(7, now) == usage_cutoff(1, now) - timedelta(days=6)
    # An unknown range falls back to the same week the other panels use.
    assert usage_cutoff(365, now) == usage_cutoff(7, now)


def test_reasoning_details_are_read_from_each_provider_path():
    openai_usage = {"completion_tokens_details": {"reasoning_tokens": 21}}
    assert (
        reasoning_token_count(
            openai_usage, ("completion_tokens_details", "reasoning_tokens")
        )
        == 21
    )

    gemini_usage = {"thoughtsTokenCount": 9}
    assert reasoning_token_count(gemini_usage, ("thoughtsTokenCount",)) == 9

    assert reasoning_token_count({}, ("thoughtsTokenCount",)) is None
    assert (
        reasoning_token_count({"reasoning_tokens": True}, ("reasoning_tokens",)) is None
    )


def test_reasoning_detail_does_not_mutate_the_original_usage():
    usage = {"input_tokens": 1, "output_tokens": 2, "total_tokens": 3}
    result = with_reasoning_tokens(usage, 7)
    assert result["reasoning_tokens"] == 7
    assert "reasoning_tokens" not in usage


def test_usage_route_returns_labels_and_clamped_days(ledger_path):
    import routes.index as index_routes

    write_entries(ledger_path, [entry("gemini", "gemini-2.5-pro")])
    app = Flask(__name__)
    app.register_blueprint(index_routes.index_bp)
    client = app.test_client()

    body = client.get("/api/usage?days=99").get_json()

    assert body["days"] == 7
    assert body["by_model"][0]["provider_label"] == PROVIDER_LABELS["gemini"]
    assert body["by_model"][0]["total_tokens"] == 15
