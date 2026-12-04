"""Regression tests for CodeQL py/stack-trace-exposure (#93 and #94).

Both alerts started from the sqlite-vec probe: ``_vec_state()`` returned the raw
sqlite error text as ``vector_error``, which ``capabilities()`` then carried into
``/api/memory/status`` and ``/api/memory/run``. The exception text must stay in
the diagnostic log while the API only reports a generic reason.
"""

import pytest

from core.memory import config as memory_config
from core.memory import index as memory_index
from core.memory import llm as memory_llm

MARKER = "internal-detail-marker-98765"


@pytest.fixture()
def client(monkeypatch, tmp_path):
    """A Flask client with only the index blueprint, so pairing auth is out."""
    monkeypatch.setenv("AI_WEB_ENABLE_SCHEDULER", "0")
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")

    import core.log

    monkeypatch.setattr(core.log, "LOG_FILE", tmp_path / "app.log")

    from flask import Flask

    from routes.index import index_bp

    app = Flask(__name__)
    app.register_blueprint(index_bp)
    return app.test_client()


def test_vector_probe_keeps_the_sqlite_error_out_of_capabilities(
    engine, tmp_path, monkeypatch
):
    import core.log
    from core.log import APP_LOGS

    monkeypatch.setattr(core.log, "LOG_FILE", tmp_path / "app.log")
    broken = tmp_path / "broken-vec0.so"
    broken.write_bytes(b"this is not a shared library")
    monkeypatch.setattr(memory_index, "VEC_EXTENSION_FILE", broken)
    memory_index._VEC_STATE.update({"checked": False, "ready": False, "error": ""})

    caps = memory_index.capabilities()

    assert caps["vector"] == "python-blob"
    assert caps["vector_error"] == memory_index.VECTOR_LOAD_ERROR
    assert str(broken) not in str(caps)

    logged = [entry for entry in APP_LOGS if entry.get("event") == "memory.vector"]
    assert any(
        "broken-vec0.so" in str(entry.get("details", {}).get("error", ""))
        for entry in logged
    )


def test_vector_table_failure_logs_the_sqlite_error(engine, tmp_path, monkeypatch):
    import core.log
    from core.log import APP_LOGS

    monkeypatch.setattr(core.log, "LOG_FILE", tmp_path / "app.log")
    # Pretend the extension loaded so ensure_storage() tries the vec0 table;
    # this test machine has no vec0 module, which raises a DatabaseError.
    monkeypatch.setattr(
        memory_index,
        "_vec_state",
        lambda _connection: {"checked": True, "ready": True, "error": ""},
    )
    # The fixture already built the schema; drop it so ensure_storage() runs the
    # CREATE VIRTUAL TABLE branch that touches vec0 again.
    memory_index.DATABASE_FILE.unlink(missing_ok=True)
    memory_index._VEC_STATE.update({"checked": False, "ready": False, "error": ""})

    memory_index.ensure_storage()

    assert memory_index._VEC_STATE["ready"] is False
    assert memory_index._VEC_STATE["error"] == memory_index.VECTOR_LOAD_ERROR
    logged = [
        entry
        for entry in APP_LOGS
        if entry.get("event") == "memory.vector"
        and "sqlite-vec table" in str(entry.get("message", ""))
    ]
    assert logged and "vec0" in str(logged[-1].get("details", {}).get("error", ""))


def test_model_summary_failure_returns_a_category_and_logs_the_detail(
    engine, tmp_path, monkeypatch
):
    import core.log
    from core.log import APP_LOGS

    monkeypatch.setattr(core.log, "LOG_FILE", tmp_path / "app.log")

    def explode(*_args, **_kwargs):
        raise RuntimeError(f"provider rejected the request: {MARKER}")

    monkeypatch.setattr(memory_llm, "call_provider", explode)

    result, error = memory_llm._ask_model(
        {"provider": "openai", "model": "m", "api_keys": {"openai": "k"}},
        memory_config.normalize_settings({}),
        [{"id": "1", "text": "candidate", "context": "", "seen": 1}],
        "en",
    )

    assert result == {}
    assert error in memory_llm.LLM_ERROR_KINDS
    assert MARKER not in error

    logged = [entry for entry in APP_LOGS if entry.get("event") == "memory.llm"]
    assert any(
        MARKER in str(entry.get("details", {}).get("error", "")) for entry in logged
    )


def _item():
    return {"id": "1", "text": "candidate", "context": "", "seen": 1}


def test_a_rate_limited_summary_is_retried_on_the_fallback_model(engine, monkeypatch):
    calls = []

    def answer(_messages, settings):
        calls.append(settings["model"])
        if settings["model"] == "primary":
            raise RuntimeError("HTTP 429 rate limit")
        return '[{"id":"1","importance":4,"theme":"weekly plan"}]', {}

    monkeypatch.setattr(memory_llm, "call_provider", answer)

    result, error = memory_llm._ask_model(
        {"provider": "openai", "model": "primary", "api_keys": {"openai": "k"}},
        memory_config.normalize_settings(
            {"model": "primary", "fallback_model": "backup"}
        ),
        [_item()],
        "en",
    )

    assert calls == ["primary", "backup"]
    assert error == ""
    assert result["1"]["importance"] == 4


def test_a_failed_fallback_keeps_the_rate_limit_category(engine, monkeypatch):
    calls = []

    def explode(_messages, settings):
        calls.append(settings["model"])
        raise RuntimeError("HTTP 429 rate limit")

    monkeypatch.setattr(memory_llm, "call_provider", explode)

    result, error = memory_llm._ask_model(
        {"provider": "openai", "model": "primary", "api_keys": {"openai": "k"}},
        memory_config.normalize_settings(
            {"model": "primary", "fallback_model": "backup"}
        ),
        [_item()],
        "en",
    )

    assert calls == ["primary", "backup"]
    assert result == {}
    assert error == "rate_limit"


def test_a_connection_failure_is_not_retried_on_the_fallback(engine, monkeypatch):
    calls = []

    def explode(_messages, settings):
        calls.append(settings["model"])
        raise RuntimeError("connection reset")

    monkeypatch.setattr(memory_llm, "call_provider", explode)

    _result, error = memory_llm._ask_model(
        {"provider": "openai", "model": "primary", "api_keys": {"openai": "k"}},
        memory_config.normalize_settings(
            {"model": "primary", "fallback_model": "backup"}
        ),
        [_item()],
        "en",
    )

    assert calls == ["primary"]
    assert error == "connection"


@pytest.mark.parametrize(
    ("message", "kind"),
    [("request timed out", "timeout"), ("HTTP 429 rate limit", "rate_limit")],
)
def test_model_summary_failure_keeps_its_category(engine, monkeypatch, message, kind):
    def explode(*_args, **_kwargs):
        raise RuntimeError(message)

    monkeypatch.setattr(memory_llm, "call_provider", explode)

    _result, error = memory_llm._ask_model(
        {"provider": "openai", "model": "m", "api_keys": {"openai": "k"}},
        memory_config.normalize_settings({}),
        [{"id": "1", "text": "candidate", "context": "", "seen": 1}],
        "en",
    )

    assert error == kind


def test_memory_run_failure_returns_a_generic_message(client, monkeypatch):
    from core.log import APP_LOGS

    from core import memory

    def explode(*_args, **_kwargs):
        raise RuntimeError(f"provider rejected the request: {MARKER}")

    monkeypatch.setattr(memory, "run", explode)

    response = client.post("/api/memory/run", json={})
    body = response.get_json()

    assert response.status_code == 500
    assert MARKER not in response.get_data(as_text=True)
    assert "memory run failed" in body["error"].lower()

    logged = [entry for entry in APP_LOGS if entry.get("event") == "memory.error"]
    assert any(
        MARKER in str(entry.get("details", {}).get("error", "")) for entry in logged
    )


def test_memory_run_busy_stays_a_conflict(client, monkeypatch):
    from core import memory

    def busy(*_args, **_kwargs):
        raise RuntimeError("memory_busy")

    monkeypatch.setattr(memory, "run", busy)

    response = client.post("/api/memory/run", json={})

    assert response.status_code == 409
