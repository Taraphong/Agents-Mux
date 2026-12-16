import re


def test_http_responses_include_unique_server_request_ids(engine):
    import app

    client = app.app.test_client()
    first = client.get("/pair").headers.get("X-Request-ID")
    second = client.get("/pair").headers.get("X-Request-ID")

    assert first and re.fullmatch(r"[0-9a-f]{32}", first)
    assert second and re.fullmatch(r"[0-9a-f]{32}", second)
    assert first != second


def test_log_events_carry_the_current_request_id(tmp_path, monkeypatch):
    import app
    import core.log

    monkeypatch.setattr(core.log, "LOG_FILE", tmp_path / "app.log")
    with app.app.test_request_context("/api/test"):
        app.assign_request_id()
        request_id = app.g.request_id
        core.log.log_event("test.request", "Test request")

    with core.log.APP_LOG_LOCK:
        record = next(
            item
            for item in reversed(core.log.APP_LOGS)
            if item["event"] == "test.request"
        )
    assert record["details"]["request_id"] == request_id


def test_log_events_drop_sensitive_detail_fields(tmp_path, monkeypatch):
    import core.log

    monkeypatch.setattr(core.log, "LOG_FILE", tmp_path / "app.log")
    core.log.log_event(
        "test.secret",
        "safe message",
        token="ghp-secret",
        prompt="private prompt",
        outcome="success",
    )

    record = next(
        item for item in reversed(core.log.APP_LOGS) if item["event"] == "test.secret"
    )
    assert "token" not in record["details"]
    assert "prompt" not in record["details"]
    assert record["details"]["outcome"] == "success"


def test_provider_request_logs_latency_and_outcome(monkeypatch):
    import core.providers

    events = []

    class FakeProvider:
        def __init__(self, _messages, _settings, _tools):
            pass

        def complete(self):
            return core.providers.ProviderReply(text="ok", usage={})

    monkeypatch.setattr(
        core.providers, "get_provider_class", lambda _provider: FakeProvider
    )
    monkeypatch.setattr(core.providers, "record_usage", lambda *_args: None)
    monkeypatch.setattr(
        core.providers,
        "log_event",
        lambda event, message, **details: events.append((event, message, details)),
    )

    reply = core.providers.call_provider_reply(
        [{"role": "user", "content": "hello"}],
        {"provider": "openai", "model": "test-model"},
    )

    assert reply.text == "ok"
    metric = next(
        details for event, _message, details in events if event == "provider.request"
    )
    assert metric["provider"] == "openai"
    assert metric["model"] == "test-model"
    assert metric["outcome"] == "success"
    assert metric["latency_ms"] >= 0
