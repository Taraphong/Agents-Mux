"""Targeted tests for small modules with a few uncovered branches."""

from datetime import datetime
from pathlib import Path

import pytest

from core.mcp import __getattr__ as mcp_getattr
from core.memory import config as memory_config
from core.memory import index as memory_index
from core.memory import llm as memory_llm
from core.memory import rem as memory_rem
from core.memory import retrieval as memory_retrieval
from core.memory import runtime as memory_runtime
from core.provider_clients import registry, sse
from core.provider_clients.base import BaseProvider


def test_base_provider_requires_complete():
    with pytest.raises(NotImplementedError):
        BaseProvider([], {}).complete()


def test_sse_parsing_handles_comments_blanks_and_unterminated_events():
    body = ": keep-alive\n\ndata: first\n\nevent: custom\ndata: second\ndata: third\n\ndata: tail"
    assert list(sse.iter_sse(body)) == [
        ("message", "first"),
        ("custom", "second\nthird"),
        ("message", "tail"),
    ]
    assert list(sse.iter_sse("event: lonely")) == []


def test_provider_registry_duplicates_and_helper_consumers(monkeypatch):
    monkeypatch.setattr(registry, "_PROVIDERS", {"demo": object})
    with pytest.raises(ValueError, match="already registered"):

        @registry.register_provider("demo")
        class Demo:
            pass

    monkeypatch.setattr(registry, "_PROVIDERS", {"openai": "openai-class"})
    assert registry.get_provider_class("missing") == "openai-class"

    seen = []
    monkeypatch.setattr(registry, "_HELPER_SOURCE", {"base": True})
    original = list(registry._HELPER_CONSUMERS)
    try:
        registry.register_helper_consumer(lambda source: seen.append(source))
        assert seen == [{"base": True}]
    finally:
        registry._HELPER_CONSUMERS[:] = original


def test_mcp_package_lazy_manager_and_attribute_error():
    from core.mcp.manager import mcp_manager

    assert mcp_getattr("mcp_manager") is mcp_manager
    with pytest.raises(AttributeError):
        mcp_getattr("missing")


def test_memory_runtime_activity_and_log_swallows_errors(monkeypatch):
    memory_runtime.touch_activity()
    assert memory_runtime.idle_seconds() >= 0.0

    monkeypatch.setattr(
        memory_runtime,
        "log_event",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("log broken")),
    )
    memory_runtime.log("event", "message")


def test_memory_config_parse_and_normalize(monkeypatch):
    assert memory_config._parse_dt(None) is None
    assert memory_config._parse_dt("bad") is None
    parsed = memory_config._parse_dt("2026-01-01T10:00:00")
    assert parsed.tzinfo is not None
    assert memory_config._iso(datetime(2026, 1, 1, 10, 0).astimezone()).startswith(
        "2026-01-01T10:00:00"
    )

    normalized = memory_config.normalize_settings(
        {
            "enabled": "yes",
            "lookback_days": "not-a-number",
            "threshold": "bad",
            "schedule": "0 3 * * *",
            "window_end": "99:99",
            "provider": " OpenAI ",
            "model": " m ",
        }
    )
    assert normalized["enabled"] is True
    assert normalized["lookback_days"] == 7
    assert normalized["threshold"] == 0.65
    assert normalized["window_end"] == "23:59"
    assert normalized["provider"] == "openai"
    assert normalized["model"] == "m"

    fallback = memory_config.normalize_settings({"window_end": "not-a-time"})
    assert fallback["window_end"] == memory_config.DEFAULT_MEMORY_SETTINGS["window_end"]

    class FakeSchedule:
        @staticmethod
        def validate_cron(schedule):
            raise ValueError("bad cron")

    monkeypatch.setitem(__import__("sys").modules, "core.schedule_store", FakeSchedule)
    with pytest.raises(ValueError, match="memory_schedule_invalid"):
        memory_config.normalize_settings({"schedule": "bad"})

    class BrokenSchedule:
        @staticmethod
        def validate_cron(schedule):
            raise RuntimeError("import cycle")

    monkeypatch.setitem(
        __import__("sys").modules, "core.schedule_store", BrokenSchedule
    )
    assert memory_config.normalize_settings({"schedule": "1 2 * * *"})["schedule"] == (
        "1 2 * * *"
    )

    assert memory_config.settings_from("not-a-dict") == dict(
        memory_config.DEFAULT_MEMORY_SETTINGS
    )
    assert (
        memory_config.settings_from({"memory": {"enabled": False}})["enabled"] is False
    )


class RemConnection:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        rows = self.rows if sql.lstrip().startswith("SELECT") else []

        class Cursor:
            def fetchall(self):
                return rows

        return Cursor()


def test_rem_sleep_groups_similar_rows_and_uses_model_theme(monkeypatch):
    from core.memory import text as memory_text

    vector = memory_text.embed("hello world")
    rows = [
        {
            "id": "c1",
            "text": "hello world",
            "context": "ctx",
            "occurrences": 2,
            "embedding": memory_index._pack(vector),
        },
        {
            "id": "c2",
            "text": "hello world",
            "context": "ctx",
            "occurrences": 1,
            "embedding": memory_index._pack(vector),
        },
    ]
    monkeypatch.setattr(memory_rem, "_llm_available", lambda settings, config: False)
    stats = {}
    config = {"lookback_days": 7, "llm": False}
    clusters, replies = memory_rem.rem_sleep(
        RemConnection(rows), config, {}, "run-1", "en", stats
    )
    assert stats["clusters"] == 1
    assert len(clusters) == 1
    assert replies == {}
    cluster = next(iter(clusters.values()))
    assert cluster["size"] if "size" in cluster else len(cluster["rows"]) == 2

    monkeypatch.setattr(memory_rem, "_llm_available", lambda settings, config: True)
    monkeypatch.setattr(memory_rem, "MAX_LLM_ITEMS", 1)
    monkeypatch.setattr(
        memory_rem,
        "_ask_model",
        lambda settings, config, payload, language: (
            {"c1": {"theme": "Greetings", "importance": 4}},
            "",
        ),
    )
    stats = {}
    config = {"lookback_days": 7, "llm": True}
    clusters, replies = memory_rem.rem_sleep(
        RemConnection(rows), config, {}, "run-1", "en", stats
    )
    assert stats["llm_calls"] == 1
    assert replies["c1"]["theme"] == "Greetings"
    assert next(iter(clusters.values()))["theme"] == "Greetings"


def test_rem_sleep_marks_llm_skipped(monkeypatch):
    monkeypatch.setattr(memory_rem, "_llm_available", lambda settings, config: False)
    stats = {}
    memory_rem.rem_sleep(
        RemConnection([]), {"lookback_days": 7, "llm": True}, {}, "run", "en", stats
    )
    assert stats["llm_skipped"] is True


def test_retrieval_helpers_and_build_context(tmp_path, monkeypatch):
    assert memory_retrieval._context_age_days("not-a-date") is None
    assert memory_retrieval._context_age_days("2026-01-01") >= 0

    combining = "a" * 5 + "\u0301" + "z"
    assert memory_retrieval._context_truncate(combining, 5) == "aaaa"
    assert memory_retrieval._context_truncate("abc\u200ddef", 4) == "abc"

    assert memory_retrieval.build_context(
        "query", {"memory": {"retrieval": False}}
    ) == (
        "",
        [],
    )
    assert memory_retrieval.build_context("", {"memory": {"retrieval": True}}) == (
        "",
        [],
    )

    memory_file = tmp_path / "MEMORY.md"
    memory_file.write_text("content", encoding="utf-8")
    monkeypatch.setattr(memory_config, "MEMORY_FILE", memory_file)
    monkeypatch.setattr(memory_retrieval, "entries", lambda: [])
    assert memory_retrieval.build_context("query", {"memory": {"retrieval": True}}) == (
        "",
        [],
    )

    monkeypatch.setattr(
        memory_retrieval,
        "entries",
        lambda: [
            {"id": "e0", "text": "   ", "date": "2026-01-01", "score": 0.5},
            {"id": "e1", "text": "alpha beta", "date": "bad-date", "score": "bad"},
        ],
    )
    memory_retrieval._CONTEXT_CACHE["key"] = None
    memory_retrieval._CONTEXT_CACHE["items"] = []
    block, ids = memory_retrieval.build_context(
        "alpha beta", {"memory": {"retrieval": True, "retrieval_items": 4}}
    )
    assert ids == ["e1"]
    assert "alpha beta" in block

    # Header alone exceeds a very small budget.
    empty_block, empty_ids = memory_retrieval.build_context(
        "alpha beta",
        {"memory": {"retrieval": True, "retrieval_chars": 200}},
    )
    if len(memory_retrieval.RETRIEVAL_HEADER) + 2 >= 200:
        assert (empty_block, empty_ids) == ("", [])

    monkeypatch.setattr(memory_retrieval, "_redact", lambda value: "")
    assert memory_retrieval.build_context(
        "alpha beta", {"memory": {"retrieval": True}}
    ) == ("", [])


def test_llm_json_parsing_and_settings(monkeypatch):
    assert memory_llm._parse_llm_json("no json") == []
    assert memory_llm._parse_llm_json("[not json]") == []
    assert memory_llm._parse_llm_json("[1, 2]") == []
    assert memory_llm._parse_llm_json('[{"id": "a"}]') == [{"id": "a"}]

    settings = memory_llm._llm_settings(
        {"provider": "openai", "base_url": "https://chat.example", "max_tokens": 9999},
        {"provider": "anthropic", "model": "claude", "base_url": "http://local"},
    )
    assert settings["provider"] == "anthropic"
    assert settings["base_url"] == "http://local"
    assert settings["model"] == "claude"
    assert settings["max_tokens"] == 9999

    settings = memory_llm._llm_settings(
        {"provider": "openai", "base_url": "https://chat.example"},
        {"provider": "anthropic"},
    )
    assert "base_url" not in settings

    monkeypatch.setattr(memory_llm, "key_is_configured", lambda provider, llm: False)
    monkeypatch.setattr(
        memory_llm, "get_base_url", lambda provider, llm: "http://127.0.0.1:8080"
    )
    monkeypatch.setattr(memory_llm, "endpoint_is_loopback", lambda url: True)
    assert memory_llm._llm_available({}, {}) is True
    monkeypatch.setattr(
        memory_llm,
        "endpoint_is_loopback",
        lambda url: (_ for _ in ()).throw(RuntimeError("bad url")),
    )
    assert memory_llm._llm_available({}, {}) is False


def test_ask_model_empty_errors_and_fallbacks(monkeypatch):
    assert memory_llm._ask_model({}, {}, [], "en") == ({}, "")

    monkeypatch.setattr(
        memory_llm,
        "call_provider",
        lambda messages, attempt: (_ for _ in ()).throw(
            RuntimeError("response contained no text")
        ),
    )
    assert memory_llm._ask_model({}, {}, [{"id": "a"}], "en") == (
        {},
        "empty_model_answer",
    )

    calls = []

    def rate_limited(messages, attempt):
        calls.append(attempt.get("model"))
        raise RuntimeError("429 rate limit")

    monkeypatch.setattr(memory_llm, "call_provider", rate_limited)
    config = {"model": "primary", "fallback_model": "secondary"}
    result, error = memory_llm._ask_model({}, config, [{"id": "a"}], "en")
    assert result == {}
    assert error == "rate_limit"
    assert calls == ["primary", "secondary"]

    monkeypatch.setattr(
        memory_llm,
        "call_provider",
        lambda messages, attempt: (
            '[{"id": "", "importance": 2}, {"id": "x", "importance": "bad", "theme": " T "}]',
            None,
        ),
    )
    result, error = memory_llm._ask_model({}, {"model": "m"}, [{"id": "a"}], "th")
    assert error == ""
    assert result["x"] == {"importance": 3, "theme": "T"}
    assert "" not in result


def test_index_vec_errors_and_unpack(monkeypatch):
    monkeypatch.setattr(memory_index, "VEC_EXTENSION_FILE", Path("/tmp/vec0.so"))
    detail = memory_index._vec_error_detail(RuntimeError("boom"))
    assert "/tmp/vec0.so" in detail
    blank = memory_index._vec_error_detail(RuntimeError(""))
    assert blank == "/tmp/vec0.so"

    assert memory_index._unpack(None) == []
    assert memory_index._unpack(b"") == []
    assert memory_index._unpack("text") == []

    monkeypatch.setattr(
        memory_index, "capabilities", lambda: (_ for _ in ()).throw(OSError("x"))
    )
    fallback = memory_index.safe_capabilities()
    assert fallback["vector"] == "unknown"


def test_index_connect_tolerates_chmod_and_vec_probe(monkeypatch, tmp_path):
    db = tmp_path / "idx.db"
    monkeypatch.setattr(memory_index, "DATABASE_FILE", db)
    monkeypatch.setattr(
        memory_index.os,
        "chmod",
        lambda *a, **k: (_ for _ in ()).throw(OSError("no chmod")),
    )
    connection = memory_index._connect()
    connection.close()

    monkeypatch.setattr(
        memory_index, "_VEC_STATE", {"checked": False, "ready": False, "error": ""}
    )
    ext = tmp_path / "vec0.so"
    ext.write_bytes(b"")
    monkeypatch.setattr(memory_index, "VEC_EXTENSION_FILE", ext)

    class FakeConnection:
        def __init__(self, load_ok=True, disable_ok=True):
            self.load_ok = load_ok
            self.disable_ok = disable_ok
            self.enabled = []

        def enable_load_extension(self, flag):
            self.enabled.append(flag)
            if not flag and not self.disable_ok:
                raise RuntimeError("cannot disable")

        def load_extension(self, path):
            if not self.load_ok:
                raise RuntimeError("cannot load")

    ready = memory_index._vec_state(FakeConnection())
    assert ready["ready"] is True

    monkeypatch.setattr(
        memory_index, "_VEC_STATE", {"checked": False, "ready": False, "error": ""}
    )
    failed = memory_index._vec_state(FakeConnection(load_ok=False, disable_ok=False))
    assert failed["ready"] is False
    assert failed["error"] == memory_index.VECTOR_LOAD_ERROR

    monkeypatch.setattr(
        memory_index, "_VEC_STATE", {"checked": True, "ready": True, "error": ""}
    )
    ready_again = memory_index._vec_state(FakeConnection(load_ok=True))
    assert ready_again["ready"] is True
