"""Edge cases for small shared helpers."""

import json
from datetime import datetime, timedelta

import pytest
from flask import Flask, request

from core import (
    agents_md,
    context,
    env,
    live,
    log,
    model_cache,
    paths,
    ratelimit,
    redaction,
    usage,
)
from core.messages import request_language


def test_env_int_clamps_and_defaults(monkeypatch):
    monkeypatch.setenv("TEST_ENV_INT", "not-a-number")
    assert env.env_int("TEST_ENV_INT", 7, 1) == 7
    monkeypatch.setenv("TEST_ENV_INT", "0")
    assert env.env_int("TEST_ENV_INT", 7, 3) == 3
    monkeypatch.delenv("TEST_ENV_INT", raising=False)
    assert env.env_int("TEST_ENV_INT", 7, 1) == 7


def test_normalized_path_under_rejects_empty_and_escape(tmp_path):
    with pytest.raises(ValueError, match="bad"):
        paths.normalized_path_under("   ", tmp_path, "bad")
    with pytest.raises(ValueError, match="bad"):
        paths.normalized_path_under("../outside", tmp_path, "bad")
    assert (
        paths.normalized_path_under("child.txt", tmp_path, "bad")
        == (tmp_path / "child.txt").resolve()
    )


def test_model_cache_ignores_empty_names_and_normalizes_provider(monkeypatch):
    model_cache.forget_model_names()
    model_cache.remember_model_names("openai", ["", None])
    assert model_cache.MODEL_LIST_CACHE == {}
    model_cache.remember_model_names("or", ["m1", "", "m2"])
    assert list(model_cache.MODEL_LIST_CACHE) == ["or"]
    assert model_cache.MODEL_LIST_CACHE["or"][1] == ["m1", "m2"]
    model_cache.forget_model_names()
    assert model_cache.MODEL_LIST_CACHE == {}


def test_log_record_time_handles_bad_lines():
    assert log._record_time("{bad") is None
    assert log._record_time("[]") is None
    assert log._record_time('{"time": 5}') is None
    assert log._record_time('{"time": "not-a-date"}') is None
    naive = log._record_time('{"time": "2026-01-01T00:00:00"}')
    assert naive.tzinfo is not None
    aware = log._record_time('{"time": "2026-01-01T00:00:00+00:00"}')
    assert aware == datetime.fromisoformat("2026-01-01T00:00:00+00:00")


def test_prune_old_logs_removes_old_records_and_keeps_undated(tmp_path, monkeypatch):
    log_file = tmp_path / "app-log.jsonl"
    monkeypatch.setattr(log, "LOG_FILE", log_file)
    monkeypatch.setattr(log, "LOG_RETENTION_DAYS", 30)
    old = {
        "time": (datetime.now().astimezone() - timedelta(days=60)).isoformat(
            timespec="seconds"
        )
    }
    fresh = {"time": datetime.now().astimezone().isoformat(timespec="seconds")}
    log_file.write_text(
        json.dumps(old) + "\nnot-json\n" + json.dumps(fresh) + "\nno-newline",
        encoding="utf-8",
    )

    removed = log.prune_old_logs()

    assert removed == 1
    content = log_file.read_text(encoding="utf-8")
    assert "not-json" in content
    assert "no-newline\n" in content
    assert json.dumps(old) not in content


def test_prune_old_logs_skips_when_disabled_or_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(log, "LOG_FILE", tmp_path / "missing.jsonl")
    assert log.prune_old_logs() == 0

    monkeypatch.setattr(log, "LOG_RETENTION_DAYS", 0)
    assert log.prune_old_logs() == 0


def test_prune_old_logs_reports_write_errors(tmp_path, monkeypatch):
    target = tmp_path / "dir-log"
    target.mkdir()
    monkeypatch.setattr(log, "LOG_FILE", target)
    monkeypatch.setattr(log, "LOG_RETENTION_DAYS", 30)
    assert log.prune_old_logs() == 0


def test_load_persisted_logs_skips_bad_lines_and_reports_errors(tmp_path, monkeypatch):
    log_file = tmp_path / "app-log.jsonl"
    log_file.write_text('{"event": "good"}\n\n{bad\n[1, 2]\n', encoding="utf-8")
    monkeypatch.setattr(log, "LOG_FILE", log_file)
    monkeypatch.setattr(log, "LOG_RETENTION_DAYS", 0)
    saved = list(log.APP_LOGS)
    log.APP_LOGS.clear()
    try:
        log.load_persisted_logs()
        assert list(log.APP_LOGS) == [{"event": "good"}]

        directory = tmp_path / "log-dir"
        directory.mkdir()
        monkeypatch.setattr(log, "LOG_FILE", directory)
        log.load_persisted_logs()
    finally:
        log.APP_LOGS.clear()
        log.APP_LOGS.extend(saved)


def test_log_event_prunes_skips_sensitive_keys_and_survives_write_errors(
    tmp_path, monkeypatch
):
    log_file = tmp_path / "app-log.jsonl"
    monkeypatch.setattr(log, "LOG_FILE", log_file)
    monkeypatch.setattr(log, "LOG_RETENTION_DAYS", 30)
    monkeypatch.setattr(log, "_last_prune_at", 0.0)

    log.log_event(
        "test.event",
        "message",
        api_key="secret-value",
        token="hidden",
        content="never logged",
        safe="visible",
    )

    records = [item for item in log.APP_LOGS if item.get("event") == "test.event"]
    assert records
    assert "api_key" not in records[-1]["details"]
    assert "token" not in records[-1]["details"]
    assert "content" not in records[-1]["details"]
    assert records[-1]["details"]["safe"] == "visible"

    directory = tmp_path / "log-dir"
    directory.mkdir()
    monkeypatch.setattr(log, "LOG_FILE", directory)
    log.log_event("test.write_failure", "still recorded", value="x")
    fallback = [
        item for item in log.APP_LOGS if item.get("event") == "test.write_failure"
    ]
    assert fallback and fallback[-1]["details"]["value"] == "x"


def test_log_event_throttles_the_live_signal(monkeypatch, tmp_path):
    monkeypatch.setattr(log, "LOG_FILE", tmp_path / "app-log.jsonl")
    monkeypatch.setattr(log, "LOG_RETENTION_DAYS", 0)
    signals = []
    monkeypatch.setattr(log, "publish_live_change", lambda topic: signals.append(topic))
    moments = iter([100.0, 101.0, 200.0])
    monkeypatch.setattr(log.time, "monotonic", lambda: next(moments))
    monkeypatch.setattr(log, "_last_log_signal", 0.0)

    log.log_event("test.throttle", "one")
    log.log_event("test.throttle", "two")
    log.log_event("test.throttle", "three")

    assert signals == ["logs", "logs"]


def test_rate_limit_table_is_cleaned_and_evicts_others(monkeypatch):
    ratelimit.API_RATE_LIMITS.clear()
    now = 10_000.0
    monkeypatch.setattr(ratelimit.time, "time", lambda: now)
    stale = now - 1000
    for index in range(2001):
        ratelimit.API_RATE_LIMITS[f"other|{index}"] = [stale]
    assert ratelimit.api_rate_limited("chat", "client", 5, window=60) is False
    assert len(ratelimit.API_RATE_LIMITS) == 1

    ratelimit.API_RATE_LIMITS.clear()
    for index in range(2001):
        ratelimit.API_RATE_LIMITS[f"other|{index}"] = [now]
    assert ratelimit.api_rate_limited("chat", "client", 5, window=60) is False
    assert len(ratelimit.API_RATE_LIMITS) <= 2001
    ratelimit.API_RATE_LIMITS.clear()


def test_rate_limit_response_returns_429_when_budget_is_spent(monkeypatch):
    ratelimit.API_RATE_LIMITS.clear()
    monkeypatch.setattr(ratelimit, "API_RATE_BUDGETS", {"test": 1})
    app = Flask(__name__)
    with app.test_request_context("/api/test"):
        assert ratelimit.rate_limit_response("test") is None
        response, status = ratelimit.rate_limit_response("test")
    assert status == 429
    assert response.get_json()["ok"] is False
    assert any(
        entry.get("event") == "security.rate_limited"
        for entry in __import__("core.log", fromlist=["APP_LOGS"]).APP_LOGS
    )
    ratelimit.API_RATE_LIMITS.clear()


def test_mask_unterminated_pem_handles_end_first_and_unclosed_marker():
    result = redaction.mask_unterminated_pem("prefix -----END PRIVATE KEY----- suffix")
    assert "END PRIVATE KEY" not in result

    unclosed = redaction.mask_unterminated_pem(
        "start -----BEGIN RSA PRIVATE KEY-----\nsecret"
    )
    assert "secret" not in unclosed


def test_mask_url_credentials_ignores_non_scheme_prefixes():
    text = "123://host/path and ok"
    assert redaction.mask_url_credentials(text) == "host/path and ok"


def test_redact_secrets_replaces_api_key_and_tolerates_secret_errors(monkeypatch):
    assert redaction.redact_secrets("value abc", api_key="abc") == "value ••••••••"

    def explode():
        raise OSError("cannot read settings")

    monkeypatch.setattr(redaction, "secret_values", explode)
    assert redaction.redact_secrets("plain text") == "plain text"


def test_request_language_tolerates_a_body_parse_failure(monkeypatch):
    app = Flask(__name__)
    with app.test_request_context("/", method="POST"):

        def explode(*_args, **_kwargs):
            raise RuntimeError("broken body")

        monkeypatch.setattr(request.__class__, "get_json", explode)
        assert request_language() == "en"


def test_context_helpers_skip_malformed_messages():
    assert context.estimate_message_tokens("not a dict") == 0
    transcript = context.compaction_transcript(
        [
            "not a dict",
            {"role": "user", "content": "   "},
            {"role": "user", "content": "hello"},
            {
                "role": "assistant",
                "content": "x" * (context.COMPACT_TRANSCRIPT_MESSAGE_CHARS + 10),
            },
        ],
        previous_summary="earlier briefing",
    )
    assert "earlier briefing" in transcript
    assert "User: hello" in transcript
    assert "[…truncated…]" in transcript


def test_live_stream_helpers_ignore_empty_session_ids():
    before = live.online_sessions()
    live.stream_open("")
    live.stream_close("")
    assert live.online_sessions() == before

    live.stream_open("session-a")
    live.stream_open("session-a")
    try:
        assert "session-a" in live.online_sessions()
        live.stream_close("session-a")
        assert "session-a" in live.online_sessions()
        live.stream_close("session-a")
        assert "session-a" not in live.online_sessions()
    finally:
        live.stream_close("session-a")


def test_agents_md_save_cleans_up_temp_on_replace_failure(tmp_path, monkeypatch):
    target = tmp_path / "workspace" / "AGENTS.md"
    monkeypatch.setattr(agents_md, "AGENTS_MD_FILE", target)
    monkeypatch.setattr(agents_md, "PROJECT_ROOT", tmp_path)

    monkeypatch.setattr(
        agents_md.os, "replace", lambda *_args: (_ for _ in ()).throw(OSError("disk"))
    )
    with pytest.raises(OSError):
        agents_md.save_agents_md("new instructions")
    assert list(target.parent.glob(".*.tmp")) == []


def test_agents_md_prompt_returns_empty_when_the_file_cannot_be_read(monkeypatch):
    monkeypatch.setattr(
        agents_md,
        "read_agents_md",
        lambda: (_ for _ in ()).throw(OSError("denied")),
    )
    assert agents_md.agents_md_prompt({"agents_md_enabled": True}) == ""


def test_usage_token_count_and_entry_edge_cases():
    assert usage.token_count(True) == 0
    assert usage.token_count(-5) == 0
    assert usage.token_count("10") == 0
    assert usage.token_count(10) == 10
    assert usage.usage_entry("openai", "m", None) is None
    assert usage.usage_entry("openai", "m", {"total_tokens": 0}) is None
    assert (
        usage._reasoning_already_in_output(
            {"reasoning_tokens": 5, "reasoning_in_output": True}
        )
        == 5
    )
    assert (
        usage._reasoning_already_in_output(
            {"reasoning_tokens": 5, "reasoning_in_output": False}
        )
        == 0
    )


def test_usage_entry_time_and_read_errors(tmp_path, monkeypatch):
    assert usage._entry_time(None) is None
    assert usage._entry_time("") is None
    assert usage._entry_time("bad") is None
    naive = usage._entry_time("2026-01-01T00:00:00")
    assert naive.tzinfo is not None

    directory = tmp_path / "usage-dir"
    directory.mkdir()
    monkeypatch.setenv("AI_WEB_USAGE_FILE", str(directory))
    assert usage.read_usage_entries() == []
    assert any(
        entry.get("event") == "usage.read_failed"
        for entry in __import__("core.log", fromlist=["APP_LOGS"]).APP_LOGS
    )


def test_record_usage_logs_write_errors(tmp_path, monkeypatch):
    directory = tmp_path / "usage-dir"
    directory.mkdir()
    monkeypatch.setenv("AI_WEB_USAGE_FILE", str(directory))
    usage.record_usage("openai", "m", {"input_tokens": 1, "output_tokens": 2})
    assert any(
        entry.get("event") == "usage.write_failed"
        for entry in __import__("core.log", fromlist=["APP_LOGS"]).APP_LOGS
    )


def test_summarize_usage_skips_unreadable_entries_and_builds_hourly(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("AI_WEB_USAGE_FILE", str(tmp_path / "usage.jsonl"))
    monkeypatch.setattr(
        usage,
        "read_usage_entries",
        lambda cutoff=None: [
            {"ts": "not-a-date", "provider": "openai", "total_tokens": 5},
            {
                "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
                "provider": "openai",
                "model": "m",
                "input_tokens": 2,
                "output_tokens": 3,
                "total_tokens": 0,
                "reasoning_tokens": 1,
                "reasoning_in_output": True,
            },
        ],
    )
    summary = usage.summarize_usage(1)
    assert summary["days"] == 1
    assert len(summary["by_hour"]) == 24
    assert summary["totals"]["total_tokens"] == 5
    assert summary["totals"]["reasoning_tokens"] == 1
    assert summary["by_day"][0]["reasoning_in_output_tokens"] == 1


def test_usage_range_helpers():
    assert usage.normalize_usage_range("7") == 7
    assert usage.normalize_usage_range("bad") == usage.DEFAULT_USAGE_RANGE
    assert usage.normalize_usage_range(99) == usage.DEFAULT_USAGE_RANGE
    cutoff = usage.usage_cutoff(7, datetime(2026, 1, 10, 12, tzinfo=None).astimezone())
    assert cutoff.day == 4
