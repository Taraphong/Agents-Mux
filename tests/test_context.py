"""Context-window accounting and the compaction endpoint.

The meter is only useful if it answers with the same numbers the endpoint
reports, so these tests pin the estimate rules and the route shape. The
summariser is tested with a fake provider: no network call is involved.
"""

from flask import Flask

import routes.index as index_routes
from core.context import (
    DEFAULT_CONTEXT_LIMIT,
    compaction_transcript,
    context_limit,
    context_report,
    estimate_messages_tokens,
    estimate_tokens,
)
from routes.index import index_bp


def make_client():
    app = Flask(__name__)
    app.register_blueprint(index_bp)
    return app.test_client()


def test_context_limit_reads_the_model_family():
    assert context_limit("openai", "gpt-4.1-mini") >= 1_000_000
    assert context_limit("openai", "gpt-4o-mini") == 128_000
    assert context_limit("anthropic", "claude-3-5-sonnet") == 200_000
    assert context_limit("gemini", "gemini-2.5-flash") == 1_048_576
    assert context_limit("openai", "some-local-model") == 128_000
    assert context_limit("made-up", "") == DEFAULT_CONTEXT_LIMIT


def test_estimate_tokens_counts_dense_scripts_per_character():
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("a" * 400) == 100
    # Thai text tokenizes denser than ASCII, so it must not be divided by four.
    assert estimate_tokens("สวัสดี") == 6


def test_estimate_messages_tokens_adds_role_and_attachment_overhead():
    messages = [
        {"role": "user", "content": "a" * 40},
        {"role": "assistant", "content": "b" * 40},
        {"role": "user", "content": "x", "attachment": {"name": "a.png"}},
    ]
    total = estimate_messages_tokens(messages)
    assert total > estimate_tokens("a" * 40) + estimate_tokens("b" * 40)


def test_context_report_uses_the_model_window():
    report = context_report(
        [{"role": "user", "content": "a" * 4_000}],
        "openai",
        "gpt-4o-mini",
    )
    assert report["limit"] == 128_000
    assert report["used"] > 1_000
    assert 0 < report["percent"] < 100
    assert report["remaining"] == report["limit"] - report["used"]
    assert report["windows"] == round(report["used"] / report["limit"], 2)


def test_compaction_transcript_merges_the_previous_summary_and_truncates():
    transcript = compaction_transcript(
        [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "a" * 20_000},
        ],
        previous_summary="earlier briefing",
    )
    assert "earlier briefing" in transcript
    assert "User: hello" in transcript
    assert "[…truncated…]" in transcript


def test_context_route_returns_a_report(monkeypatch):
    monkeypatch.setattr(
        index_routes,
        "load_settings",
        lambda: {"provider": "openai", "model": "gpt-4o-mini"},
    )
    client = make_client()
    response = client.post(
        "/api/context",
        json={
            "messages": [{"role": "user", "content": "สวัสดี"}],
            "provider": "openai",
            "model": "gpt-4o-mini",
        },
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["limit"] == 128_000
    assert data["used"] > 0
    assert data["estimated"] is True


def test_context_route_rejects_an_invalid_payload(monkeypatch):
    monkeypatch.setattr(
        index_routes,
        "load_settings",
        lambda: {"provider": "openai", "model": "gpt-4o-mini"},
    )
    client = make_client()
    assert client.post("/api/context", json={"messages": "no"}).status_code == 400
    assert (
        client.post(
            "/api/context",
            json={"messages": [{"role": "user", "content": 5}]},
        ).status_code
        == 400
    )


def test_compaction_summarises_all_but_the_newest_messages(monkeypatch):
    seen = {}

    class Reply:
        text = "briefing"
        usage = {"input_tokens": 10, "output_tokens": 2}
        reasoning = ""

    def fake_reply(messages, settings, tools=None):
        seen["messages"] = messages
        seen["settings"] = settings
        return Reply()

    monkeypatch.setattr(
        index_routes,
        "load_settings",
        lambda: {"provider": "openai", "model": "gpt-4o-mini", "max_tokens": 2048},
    )
    monkeypatch.setattr(index_routes, "call_provider_reply", fake_reply)
    monkeypatch.setattr(index_routes, "secret_values", lambda: [])
    client = make_client()
    response = client.post(
        "/api/chat/compact",
        json={
            "messages": [
                {"role": "user", "content": f"message {index}"} for index in range(8)
            ],
            "previous_summary": "older briefing",
            "keep_recent": 2,
            "model": "gpt-4o-mini",
        },
    )
    assert response.status_code == 200
    data = response.get_json()
    assert data["covered"] == 6
    assert data["summary"] == "briefing"
    assert "older briefing" in seen["messages"][0]["content"]
    assert "message 5" in seen["messages"][0]["content"]
    assert "message 6" not in seen["messages"][0]["content"]
    assert seen["settings"]["max_tokens"] == index_routes.COMPACT_SUMMARY_MAX_TOKENS


def _compact_request(turn_id: str | None = None) -> dict:
    body: dict = {
        "messages": [
            {"role": "user", "content": f"message {index}"} for index in range(8)
        ],
        "keep_recent": 2,
    }
    if turn_id:
        body["turn_id"] = turn_id
    return body


def test_compaction_of_a_stopped_turn_answers_409_without_calling_the_provider(
    monkeypatch,
):
    calls = {"count": 0}

    def fake_reply(*_args, **_kwargs):
        calls["count"] += 1
        raise AssertionError("a stopped turn must not start a compaction request")

    monkeypatch.setattr(
        index_routes,
        "load_settings",
        lambda: {"provider": "openai", "model": "gpt-4o-mini", "max_tokens": 2048},
    )
    monkeypatch.setattr(index_routes, "call_provider_reply", fake_reply)
    index_routes._cancel_agent_turn("turn-stopped")
    try:
        response = make_client().post(
            "/api/chat/compact", json=_compact_request("turn-stopped")
        )
    finally:
        index_routes.ACTIVE_AGENT_TURNS.pop("turn-stopped", None)

    body = response.get_json()
    assert response.status_code == 409
    assert body["cancelled"] is True
    assert calls["count"] == 0


def test_compaction_follows_the_turn_cancel(monkeypatch):
    import core.providers as provider_module

    bound = {}

    def fake_reply(*_args, **_kwargs):
        index_routes._cancel_agent_turn("turn-live")
        bound["cancel_check"] = provider_module.provider_cancel_requested()
        raise index_routes.ProviderCancelled("stopped")

    monkeypatch.setattr(
        index_routes,
        "load_settings",
        lambda: {"provider": "openai", "model": "gpt-4o-mini", "max_tokens": 2048},
    )
    monkeypatch.setattr(index_routes, "call_provider_reply", fake_reply)
    try:
        response = make_client().post(
            "/api/chat/compact", json=_compact_request("turn-live")
        )
    finally:
        index_routes.ACTIVE_AGENT_TURNS.pop("turn-live", None)

    assert response.status_code == 409
    # The provider call saw the turn's cancel check, so a Stop reaches it.
    assert bound["cancel_check"] is True
    # The binding is released for the next request on this worker.
    assert provider_module.PROVIDER_CANCEL.get() is None


def test_a_manual_compaction_carries_no_turn_cancel(monkeypatch):
    """`/compact` on its own must not inherit another turn's cancel check."""
    import core.providers as provider_module

    seen = {}

    class Reply:
        text = "briefing"
        usage = {}
        reasoning = ""

    def fake_reply(*_args, **_kwargs):
        seen["bound"] = provider_module.provider_cancel_requested()
        return Reply()

    monkeypatch.setattr(
        index_routes,
        "load_settings",
        lambda: {"provider": "openai", "model": "gpt-4o-mini", "max_tokens": 2048},
    )
    monkeypatch.setattr(index_routes, "call_provider_reply", fake_reply)
    monkeypatch.setattr(index_routes, "secret_values", lambda: [])
    response = make_client().post("/api/chat/compact", json=_compact_request())

    assert response.status_code == 200
    assert seen["bound"] is False


def test_compaction_does_nothing_when_there_is_nothing_to_cover(monkeypatch):
    monkeypatch.setattr(
        index_routes,
        "load_settings",
        lambda: {"provider": "openai", "model": "gpt-4o-mini"},
    )
    client = make_client()
    response = client.post(
        "/api/chat/compact",
        json={
            "messages": [{"role": "user", "content": "only one"}],
            "keep_recent": 6,
        },
    )
    assert response.status_code == 200
    assert response.get_json()["covered"] == 0
