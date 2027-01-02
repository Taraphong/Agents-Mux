"""Extra coverage for index route helpers, history, queue and title routes."""

import os
import time
import uuid
from types import SimpleNamespace

import pytest
from flask import Flask
import requests

import routes.index as index_routes
from core import history as history_module
from core import ratelimit
from core.config import TEMPLATES_ROOT
from core.providers import ProviderEmptyResponse, ProviderReply


@pytest.fixture()
def route_client(tmp_path, monkeypatch):
    history_root = tmp_path / "history"
    history_root.mkdir()
    history_text = os.path.normpath(os.path.realpath(str(history_root)))
    monkeypatch.setattr(index_routes, "HISTORY_ROOT", history_root)
    monkeypatch.setattr(history_module, "HISTORY_ROOT", history_root)
    monkeypatch.setattr(history_module, "HISTORY_ROOT_TEXT", history_text)
    monkeypatch.setattr(
        history_module, "HISTORY_LOCK_FILE", history_root / ".history.lock"
    )
    monkeypatch.setattr(index_routes, "LOG_FILE", tmp_path / "app-log.jsonl")
    monkeypatch.setattr(index_routes, "APP_STARTED_AT", time.time() - 10)
    index_routes.ACTIVE_AGENT_TURNS.clear()
    index_routes._APPROVALS_CACHE["at"] = 0.0
    index_routes._APPROVALS_CACHE["items"] = []
    ratelimit.API_RATE_LIMITS.clear()
    app = Flask(__name__, template_folder=str(TEMPLATES_ROOT))
    app.jinja_env.globals["asset_url"] = lambda page, filename: (
        f"/templates/{page}/{filename}"
    )
    app.register_blueprint(index_routes.index_bp)
    yield app.test_client()
    ratelimit.API_RATE_LIMITS.clear()
    index_routes.ACTIVE_AGENT_TURNS.clear()


def _new_history(client, **overrides):
    record = {
        "id": str(uuid.uuid4()),
        "title": "Test chat",
        "messages": [],
    }
    record.update(overrides)
    return index_routes.save_history(record)


def test_rate_limited_routes_return_the_limiter_response(route_client, monkeypatch):
    monkeypatch.setattr(
        index_routes, "rate_limit_response", lambda bucket: (f"limited:{bucket}", 429)
    )
    assert route_client.get("/api/evals/runs").get_data(as_text=True) == "limited:eval"
    assert (
        route_client.post("/api/tools/execute", json={}).get_data(as_text=True)
        == "limited:tools"
    )
    assert (
        route_client.post("/api/memory/run", json={}).get_data(as_text=True)
        == "limited:chat"
    )
    assert route_client.get("/api/models").get_data(as_text=True) == "limited:probe"
    assert (
        route_client.post("/api/models", json={}).get_data(as_text=True)
        == "limited:probe"
    )
    assert (
        route_client.post("/api/settings/test", json={}).get_data(as_text=True)
        == "limited:test"
    )
    assert (
        route_client.post("/api/history/title", json={"question": "x"}).get_data(
            as_text=True
        )
        == "limited:title"
    )
    assert (
        route_client.post("/api/chat/compact", json={}).get_data(as_text=True)
        == "limited:chat"
    )
    assert (
        route_client.post("/api/chat", json={"messages": [{"role": "user"}]}).get_data(
            as_text=True
        )
        == "limited:chat"
    )
    assert (
        route_client.post("/api/agent/continue", json={"messages": []}).get_data(
            as_text=True
        )
        == "limited:chat"
    )
    assert (
        route_client.get("/api/gemini/capabilities?refresh=1").get_data(as_text=True)
        == "limited:test"
    )


def test_redacted_argument_helpers_cover_nested_sensitive_and_long_values():
    secrets = ["top-secret-value"]
    value = index_routes._redacted_argument_value(
        {
            "api_key": "visible",
            "command": "curl https://user:pass@example.test top-secret-value",
            "items": [1, "plain", "x" * 2500],
            "count": 3,
        },
        secrets,
    )
    assert value["api_key"] == "••••••••"
    assert "top-secret-value" not in value["command"]
    assert "user:pass" not in value["command"]
    assert value["items"][0] == 1
    assert value["items"][1] == "plain"
    assert value["items"][2].endswith("…")
    assert len(value["items"][2]) == 2001
    assert value["count"] == 3
    assert index_routes._redacted_arguments("not a dict", secrets) == {}
    assert index_routes._redacted_arguments({"k": "v"}, secrets) == {"k": "v"}


def test_tool_needs_approval_returns_false_for_ungated_tools(monkeypatch):
    settings = {"tool_approval_policies": {}}
    monkeypatch.setattr(index_routes, "approval_required_tools", lambda settings: [])
    assert index_routes._tool_needs_approval("other_tool", settings, "manual") is False


def test_prepare_tool_result_turns_rewrites_question_and_tool_results():
    messages = [
        {"role": "system", "content": "keep"},
        {"role": "assistant", "content": index_routes.APPROVAL_PLACEHOLDER},
        {"role": "user", "content": "Yes", "question_answer": True},
        {
            "role": "user",
            "content": "tool output",
            "tool_result": True,
            "tool_name": "run_command",
        },
        "not a dict",
    ]
    prepared = index_routes.prepare_tool_result_turns(messages)
    assert prepared[0] == {"role": "system", "content": "keep"}
    assert len(prepared) == 3
    assert '"Yes"' in prepared[1]["content"]
    assert "run_command" in prepared[2]["content"]
    assert "tool output" in prepared[2]["content"]
    assert "not a dict" not in prepared


def test_context_request_messages_validates_and_trims():
    cleaned = index_routes.context_request_messages(
        [
            {
                "role": "ASSISTANT",
                "content": "hello",
                "attachment": {"name": "a" * 300, "mime_type": "m" * 200, "data": "x"},
            },
            {"role": "tool", "content": None},
        ]
    )
    assert cleaned[0]["role"] == "assistant"
    assert len(cleaned[0]["attachment"]["name"]) == 200
    assert len(cleaned[0]["attachment"]["mime_type"]) == 100
    assert "data" not in cleaned[0]["attachment"]
    assert cleaned[1] == {"role": "user", "content": ""}

    with pytest.raises(ValueError, match="invalid message list"):
        index_routes.context_request_messages("x")
    with pytest.raises(ValueError, match="invalid message"):
        index_routes.context_request_messages(["x"])
    with pytest.raises(ValueError, match="invalid content"):
        index_routes.context_request_messages([{"role": "user", "content": 5}])
    with pytest.raises(ValueError, match="context too large"):
        index_routes.context_request_messages(
            [
                {
                    "role": "user",
                    "content": "x" * (index_routes.CONTEXT_MAX_TEXT_CHARS + 1),
                }
            ]
        )


def test_tool_result_step_and_steps_from_events():
    assert index_routes._tool_result_step("bad") is None
    assert index_routes._tool_result_step({"tool_result": True}) is None
    step = index_routes._tool_result_step(
        {
            "tool_result": True,
            "content": "Running tool\n{bad json",
            "tool_name": "",
        }
    )
    assert step is None

    step = index_routes._tool_result_step(
        {
            "tool_result": True,
            "content": 'Tool\n{"tool": "run_command", "duration_ms": "bad", "ok": false, "error": "failed", "stdout": "out"}',
            "tool_name": "run_command",
        }
    )
    assert step is not None
    assert step["tool"] == "run_command"
    assert step["duration_ms"] == 0
    assert step["ok"] is False
    assert step["error"] == "failed"
    assert "out" in step["output"] and "failed" in step["output"]

    events = [
        ("tool_start", "not a dict"),
        ("tool_start", {"round": 1, "index": 1, "tool": "run_command", "detail": "ls"}),
        (
            "tool_result",
            {
                "round": 1,
                "index": 1,
                "duration_ms": 5,
                "ok": False,
                "result": {"error": "bad", "stdout": "out"},
            },
        ),
        ("tool_result", {"round": 2, "index": 1, "duration_ms": 3}),
        ("other", {}),
    ]
    steps = index_routes._steps_from_events(events)
    assert len(steps) == 2
    assert steps[0]["tool"] == "run_command"
    assert steps[0]["detail"] == "ls"
    assert steps[0]["error"] == "bad"
    assert "out" in steps[0]["output"] and "bad" in steps[0]["output"]
    assert steps[1]["tool"] == ""


def test_agent_event_helpers_handle_missing_and_finished_turns(monkeypatch):
    now = time.time()
    with index_routes.AGENT_TURN_CHANGED:
        index_routes.ACTIVE_AGENT_TURNS["stale"] = {
            "seen_at": now - index_routes.AGENT_TURN_TTL_SECONDS - 10,
            "done": False,
        }
        index_routes.ACTIVE_AGENT_TURNS["finished_stale"] = {
            "seen_at": now - index_routes.AGENT_TURN_RESULT_TTL_SECONDS - 10,
            "done": True,
        }
        index_routes._prune_agent_turns(now)
    assert "stale" not in index_routes.ACTIVE_AGENT_TURNS
    assert "finished_stale" not in index_routes.ACTIVE_AGENT_TURNS

    index_routes._finish_agent_turn("missing")
    index_routes._publish_agent_event("missing", "tool_start", {})
    index_routes._publish_agent_final("missing", {"answer": "x"}, 200)

    index_routes._register_agent_turn("turn-done")
    index_routes.ACTIVE_AGENT_TURNS["turn-done"]["done"] = True
    index_routes._publish_agent_event("turn-done", "tool_start", {})
    assert index_routes.ACTIVE_AGENT_TURNS["turn-done"]["events"] == []
    index_routes._finish_agent_turn("turn-done")
    assert "turn-done" not in index_routes.ACTIVE_AGENT_TURNS

    index_routes._register_agent_turn(
        "turn-resumable", resumable=True, conversation_id="a" * 50, kind="agent"
    )
    assert (
        index_routes.ACTIVE_AGENT_TURNS["turn-resumable"]["conversation_id"] == "a" * 36
    )
    index_routes._finish_agent_turn("turn-resumable")
    assert "turn-resumable" in index_routes.ACTIVE_AGENT_TURNS

    index_routes._cancel_agent_turn("turn-cancel")
    assert index_routes._agent_turn_cancelled("turn-cancel") is True
    assert index_routes._agent_turn_cancelled("missing") is False


def test_assign_tool_call_ids_and_assistant_message_and_detail():
    requests_list = [
        {"id": "call_0", "name": "a", "arguments": {}},
        {"id": "", "name": "b", "arguments": {}},
        {"id": "", "name": "c", "arguments": {}},
    ]
    index_routes._assign_tool_call_ids(requests_list)
    assert requests_list[0]["id"] == "call_0"
    assert requests_list[1]["id"] == "call_1"
    assert requests_list[2]["id"] == "call_2"

    reply = ProviderReply(
        text="answer",
        thinking_blocks=[{"type": "thinking"}],
        signed_parts=[{"text": "part"}],
    )
    message = index_routes._assistant_tool_message("", [], reply)
    assert "tool_calls" not in message
    assert message["thinking_blocks"]
    assert message["signed_parts"]

    assert index_routes._tool_call_detail({"name": "x", "arguments": "bad"}, []) == ""
    assert (
        index_routes._tool_call_detail(
            {"name": "mcp__s__t", "arguments": {"key": "value"}}, []
        )
        == '{"key": "value"}'
    )
    assert index_routes._tool_call_detail(
        {"name": "run_command", "arguments": {"command": "curl https://u:p@h/x"}},
        [],
    ).startswith("curl")
    assert (
        index_routes._tool_call_detail(
            {"name": "read_file", "arguments": {"path": " a b  c "}}, []
        )
        == "a b c"
    )
    assert index_routes._tool_call_detail({"name": "other", "arguments": {}}, []) == ""


def test_continuation_pending_and_latest_user_helpers():
    with pytest.raises(ValueError):
        index_routes._continuation_messages("bad")
    with pytest.raises(ValueError):
        index_routes._continuation_messages([])
    with pytest.raises(ValueError):
        index_routes._continuation_messages(["bad"])
    with pytest.raises(ValueError):
        index_routes._continuation_messages([{"role": "invalid", "content": ""}])
    with pytest.raises(ValueError):
        index_routes._continuation_messages([{"role": "user", "content": 5}])

    messages = index_routes._continuation_messages(
        [
            {
                "role": "assistant",
                "content": "x",
                "tool_calls": [
                    "bad",
                    {"name": "", "arguments": {}},
                    {"name": "ok", "arguments": "bad"},
                    {"id": "1", "name": "run_command", "arguments": {"command": "ls"}},
                ],
                "tool_call_id": "id1",
                "tool_call_name": "name1",
                "thinking_blocks": [1],
                "signed_parts": [2],
                "attachment": {"name": "f", "mime_type": "text/plain", "data": "abc"},
            }
        ]
    )
    assert messages[0]["tool_calls"] == [
        {"id": "1", "name": "run_command", "arguments": {"command": "ls"}}
    ]
    assert messages[0]["tool_call_id"] == "id1"
    assert messages[0]["tool_call_name"] == "name1"
    assert messages[0]["thinking_blocks"] == [1]
    assert messages[0]["signed_parts"] == [2]
    assert messages[0]["attachment"]["data"] == "abc"

    assert index_routes._pending_tool_calls([]) == []
    assert index_routes._pending_tool_calls([{"role": "user"}]) == []
    assert index_routes._pending_tool_calls([{"role": "assistant"}]) == []
    assert (
        index_routes._pending_tool_calls([{"role": "assistant", "tool_calls": ["bad"]}])
        == []
    )
    assert (
        index_routes._pending_tool_calls(
            [{"role": "assistant", "tool_calls": [{"name": "", "arguments": {}}]}]
        )
        == []
    )
    assert (
        index_routes._pending_tool_calls(
            [{"role": "assistant", "tool_calls": [{"name": "x", "arguments": 1}]}]
        )
        == []
    )
    pending = index_routes._pending_tool_calls(
        [
            {
                "role": "assistant",
                "tool_calls": [
                    {"id": "1", "name": "run_command", "arguments": {"command": "ls"}}
                ],
            }
        ]
    )
    assert pending[0]["name"] == "run_command"

    assert index_routes._latest_user_text([]) == ""
    assert index_routes._latest_user_text([{"role": "assistant", "content": "x"}]) == ""
    assert (
        index_routes._latest_user_text(
            [{"role": "user", "content": [{"text": "a"}, "bad", {"text": "b"}]}]
        )
        == "a b"
    )
    assert index_routes._latest_user_text([{"role": "user", "content": 5}]) == ""


def test_execute_tool_batch_reports_cancellation_and_tool_failure(
    route_client, monkeypatch
):
    emitted = []
    request_context = route_client.application.test_request_context()
    request_context.push()
    context = index_routes._AgentContext(
        turn_id="turn-cancel-batch",
        settings={},
        command_mode="auto",
        provider="openai",
        model="m",
        request_secrets=[],
        reasoning_parts=[],
        started_at=time.time(),
        emit=lambda name, data: emitted.append((name, data)),
    )
    monkeypatch.setattr(index_routes, "_gated_tool_call", lambda *a: None)
    monkeypatch.setattr(index_routes, "_agent_turn_cancelled", lambda turn_id: True)
    outcome, payload = index_routes._execute_tool_batch(
        context,
        [{"name": "run_command", "arguments": {"command": "ls"}}],
        usage=None,
        round_index=1,
    )
    assert outcome == "halt"
    assert payload[1] == 409

    cancelled = {"flag": False}

    def run_tool(name, arguments, approved):
        cancelled["flag"] = True
        raise RuntimeError("tool exploded")

    monkeypatch.setattr(index_routes, "run_local_tool", run_tool)
    monkeypatch.setattr(
        index_routes, "_agent_turn_cancelled", lambda turn_id: cancelled["flag"]
    )
    context2 = index_routes._AgentContext(
        turn_id="turn-fail-batch",
        settings={},
        command_mode="auto",
        provider="openai",
        model="m",
        request_secrets=[],
        reasoning_parts=[],
        started_at=time.time(),
        emit=lambda name, data: emitted.append((name, data)),
    )
    outcome, payload = index_routes._execute_tool_batch(
        context2,
        [{"name": "run_command", "arguments": {"command": "ls"}}],
        usage=None,
        round_index=1,
    )
    assert outcome == "halt"

    cancelled["flag"] = False

    def run_tool_ok(name, arguments, approved):
        return {"ok": False, "error": "failed"}

    monkeypatch.setattr(index_routes, "run_local_tool", run_tool_ok)
    try:
        outcome, payload = index_routes._execute_tool_batch(
            context2,
            [{"name": "run_command", "arguments": {"command": "ls"}}],
            usage=None,
            round_index=1,
        )
    finally:
        request_context.pop()
    assert outcome == "done"
    assert payload[0]["role"] == "tool"
    assert any(name == "tool_result" for name, _ in emitted)


def test_safe_api_and_memory_result_helpers():
    assert index_routes._safe_api_value(
        {"traceback": "x", "nested": {"exception": "y", "ok": "yes"}}
    ) == {"nested": {"ok": "yes"}}
    assert index_routes._safe_api_value(["traceback (most recent call last): x"]) == [
        "Request failed"
    ]
    assert index_routes._safe_api_value({"line": "a\nb"}) == {"line": "Request failed"}
    assert index_routes._safe_api_value(5) == 5

    assert index_routes._safe_memory_run_result("not a dict") == {
        "ok": False,
        "status": "failed",
        "stats": {},
    }
    result = {
        "ok": True,
        "run_id": "r" * 120,
        "status": "done",
        "dry_run": False,
        "stats": {
            "messages": 5,
            "evicted": True,
            "llm_error": "secret failure message",
            "llm_skipped": 1,
            "unknown": 3,
        },
        "promoted": [
            "bad",
            {"id": "x", "text": "secret", "score": "bad", "theme": "t"},
        ],
        "capabilities": {"debug": "hide", "ok": True},
    }
    safe = index_routes._safe_memory_run_result(result)
    assert len(safe["run_id"]) == 100
    assert safe["stats"]["messages"] == 5
    assert safe["stats"]["evicted"] is True
    assert safe["stats"]["llm_error"] == ""
    assert safe["stats"]["llm_skipped"] is True
    assert "unknown" not in safe["stats"]
    assert safe["promoted"][0]["score"] == 0
    assert safe["capabilities"] == {"ok": True}


def test_history_clear_approval_routes_and_errors(route_client, monkeypatch):
    response = route_client.post(
        "/api/history/missing/approvals/clear", json={"message_id": ""}
    )
    assert response.status_code == 400
    response = route_client.post(
        "/api/history/missing/approvals/clear", json={"message_id": "m1"}
    )
    assert response.status_code == 404

    record = _new_history(
        route_client,
        messages=[
            "bad",
            {
                "message_id": "m1",
                "role": "assistant",
                "content": "hi",
                "approval_id": "appr",
                "approval_expires_at": time.time() + 60,
                "question_request": {"q": 1},
            },
        ],
    )
    path = index_routes.find_history_file(record["id"])
    original_read = index_routes.read_history_file
    monkeypatch.setattr(index_routes, "read_history_file", lambda p: None)
    corrupt = route_client.post(
        f"/api/history/{record['id']}/approvals/clear", json={"message_id": "m1"}
    )
    assert corrupt.status_code == 409
    monkeypatch.setattr(index_routes, "read_history_file", original_read)
    response = route_client.post(
        f"/api/history/{record['id']}/approvals/clear", json={"message_id": "m1"}
    )
    assert response.status_code == 200
    assert response.get_json()["cleared"] is True
    stored = index_routes.read_history_file(path)
    assert "approval_id" not in stored["messages"][1]
    assert "question_request" not in stored["messages"][1]

    second = route_client.post(
        f"/api/history/{record['id']}/approvals/clear", json={"message_id": "m1"}
    )
    assert second.get_json()["cleared"] is False


def test_history_update_validation_and_compaction(route_client, monkeypatch):
    record = _new_history(route_client)
    response = route_client.patch(
        f"/api/history/{record['id']}",
        json={"messages": [{} for _ in range(5001)]},
    )
    assert response.status_code == 400
    response = route_client.patch(
        f"/api/history/{record['id']}", json={"messages": ["bad"]}
    )
    assert response.status_code == 400
    response = route_client.patch(
        f"/api/history/{record['id']}",
        json={"messages": [{"role": "tool", "content": "x"}]},
    )
    assert response.status_code == 400
    response = route_client.patch(
        f"/api/history/{record['id']}",
        json={"messages": [{"role": "user", "content": 5}]},
    )
    assert response.status_code == 400
    response = route_client.patch(
        f"/api/history/{record['id']}",
        json={"compaction": {"summary": 5, "through": 1}},
    )
    assert response.status_code == 400
    response = route_client.patch(
        f"/api/history/{record['id']}", json={"compaction": "bad"}
    )
    assert response.status_code == 400
    response = route_client.patch(
        f"/api/history/{record['id']}",
        json={
            "title": "Renamed",
            "pinned": True,
            "messages": [
                {
                    "role": "assistant",
                    "content": "x",
                    "message_id": "m1",
                    "model": "m",
                    "hidden": True,
                }
            ],
            "compaction": {
                "summary": "brief",
                "through": 1,
                "covered": 5001,
                "before": 2,
            },
            "compaction_count": 2,
        },
    )
    assert response.status_code == 200
    stored = response.get_json()
    assert stored["title"] == "Renamed"
    assert stored["pinned"] is True
    assert stored["messages"][0]["hidden"] is True
    assert stored["compaction"]["covered"] == 5000
    assert stored["compaction_count"] == 2

    monkeypatch.setattr(index_routes, "read_history_file", lambda p: None)
    corrupt = route_client.patch(f"/api/history/{record['id']}", json={"title": "x"})
    assert corrupt.status_code == 409


def test_history_delete_handles_corrupt_and_locked_records(route_client, monkeypatch):
    record = _new_history(route_client)
    monkeypatch.setattr(
        index_routes, "read_history_file", lambda p: {"locked": True, "messages": []}
    )
    locked = route_client.delete(f"/api/history/{record['id']}")
    assert locked.status_code == 423

    monkeypatch.setattr(index_routes, "read_history_file", lambda p: None)
    corrupt = route_client.delete(f"/api/history/{record['id']}")
    assert corrupt.status_code == 409


def test_history_append_error_and_success_branches(route_client, monkeypatch):
    assert route_client.post("/api/history/abc/messages", json={}).status_code == 400

    def raising(error):
        def handler(*args, **kwargs):
            raise error

        return handler

    monkeypatch.setattr(
        index_routes,
        "append_history_messages",
        raising(index_routes.HistoryConflict()),
    )
    assert (
        route_client.post(
            "/api/history/abc/messages",
            json={"messages": [{"role": "user", "content": "x"}]},
        ).status_code
        == 409
    )
    monkeypatch.setattr(
        index_routes, "append_history_messages", raising(index_routes.HistoryLocked())
    )
    assert (
        route_client.post(
            "/api/history/abc/messages",
            json={"messages": [{"role": "user", "content": "x"}]},
        ).status_code
        == 423
    )
    monkeypatch.setattr(
        index_routes, "append_history_messages", lambda *args, **kwargs: None
    )
    assert (
        route_client.post(
            "/api/history/abc/messages",
            json={"messages": [{"role": "user", "content": "x"}]},
        ).status_code
        == 404
    )
    monkeypatch.setattr(
        index_routes,
        "append_history_messages",
        lambda *args, **kwargs: {"id": "abc", "messages": []},
    )
    assert (
        route_client.post(
            "/api/history/abc/messages",
            json={"messages": [{"role": "user", "content": "x"}]},
        ).status_code
        == 200
    )


def test_history_save_handoff_and_error_branches(route_client, monkeypatch):
    assert (
        route_client.post("/api/history", json={"messages": "bad"}).status_code == 400
    )

    monkeypatch.setattr(
        index_routes,
        "save_work_handoff",
        lambda body, source_id: (None, "work-existing"),
    )
    response = route_client.post(
        "/api/history",
        json={"kind": "agent", "source_id": "chat-1", "messages": []},
    )
    assert response.status_code == 409
    assert response.get_json()["work_id"] == "work-existing"

    monkeypatch.setattr(
        index_routes,
        "save_work_handoff",
        lambda body, source_id: ({"id": "work-new"}, ""),
    )
    response = route_client.post(
        "/api/history",
        json={"kind": "agent", "source_id": "chat-1", "messages": []},
    )
    assert response.status_code == 200

    for error, expected in (
        (index_routes.HistoryInvalidSource(), 400),
        (index_routes.HistoryLocked(), 423),
    ):
        monkeypatch.setattr(
            index_routes,
            "save_history",
            lambda body, _error=error: (_ for _ in ()).throw(_error),
        )
        response = route_client.post("/api/history", json={"messages": []})
        assert response.status_code == expected


def test_title_helpers_and_title_route(route_client, monkeypatch):
    calls = []

    def call_provider(messages, settings):
        calls.append((messages, dict(settings)))
        return "Title: `My chat.`", {}

    monkeypatch.setattr(index_routes, "call_provider", call_provider)
    monkeypatch.setattr(index_routes, "log_event", lambda *a, **k: None)
    settings = {"provider": "openai", "model": "m", "max_tokens": 10}
    assert (
        index_routes.summarize_conversation_title("hello", "th", settings) == "My chat"
    )
    assert calls[0][1]["thinking_level"] == "off"
    assert calls[0][1]["max_tokens"] == 64
    assert "ภาษาไทย" in calls[0][0][0]["content"]

    assert index_routes.clean_generated_title("**Title: Hello.**") == "Hello"
    assert index_routes.trim_title_tail("hello... ") == "hello"

    assert index_routes.title_fallback_settings({"fallback_enabled": False}) is None
    assert index_routes.title_fallback_settings({"fallback_enabled": True}) is None
    assert (
        index_routes.title_fallback_settings(
            {
                "fallback_enabled": True,
                "provider": "openai",
                "model": "m",
                "fallback_provider": "openai",
                "fallback_model": "m",
            }
        )
        is None
    )
    fallback = index_routes.title_fallback_settings(
        {
            "fallback_enabled": True,
            "provider": "openai",
            "model": "m",
            "fallback_provider": "gemini",
            "fallback_model": "g",
            "base_url": "https://x",
        }
    )
    assert fallback["provider"] == "gemini"
    assert fallback["base_url"] == ""

    assert index_routes.title_budget_truncated(ProviderEmptyResponse("x", "length"))
    assert not index_routes.title_budget_truncated(ProviderEmptyResponse("x", "stop"))

    # Budget truncation retries once with a larger budget.
    attempts = []

    def truncated(*args, **kwargs):
        attempts.append(args)
        raise ProviderEmptyResponse("empty", "length")

    monkeypatch.setattr(index_routes, "summarize_conversation_title", truncated)
    with pytest.raises(ProviderEmptyResponse):
        index_routes.request_conversation_title(
            "q",
            "en",
            {
                "fallback_enabled": True,
                "provider": "openai",
                "model": "m",
                "fallback_provider": "openai",
                "fallback_model": "fb",
            },
        )
    assert len(attempts) == 3

    # A non-truncated empty response is not retried when there is no fallback.
    monkeypatch.setattr(
        index_routes,
        "summarize_conversation_title",
        lambda *a, **k: (_ for _ in ()).throw(ProviderEmptyResponse("x", "stop")),
    )
    with pytest.raises(ProviderEmptyResponse):
        index_routes.request_conversation_title("q", "en", {})

    # HTTP error falls back when configured.
    response = requests.Response()
    response.status_code = 503

    def http_error_then_ok(question, language, settings, max_tokens=0):
        if settings.get("model") != "fb":
            raise requests.HTTPError("down", response=response)
        return "fallback title"

    monkeypatch.setattr(
        index_routes, "summarize_conversation_title", http_error_then_ok
    )
    assert (
        index_routes.request_conversation_title(
            "q",
            "en",
            {
                "fallback_enabled": True,
                "provider": "openai",
                "model": "m",
                "fallback_provider": "openai",
                "fallback_model": "fb",
            },
        )
        == "fallback title"
    )

    # Route success, empty and failure.
    monkeypatch.setattr(
        index_routes,
        "request_conversation_title",
        lambda question, language, settings: "Chat title",
    )
    response = route_client.post(
        "/api/history/title", json={"question": "hello", "model": "m2"}
    )
    assert response.status_code == 200
    assert response.get_json() == {"title": "Chat title"}

    monkeypatch.setattr(index_routes, "request_conversation_title", lambda *a: "")
    assert (
        route_client.post("/api/history/title", json={"question": "x"}).status_code
        == 502
    )
    monkeypatch.setattr(
        index_routes,
        "request_conversation_title",
        lambda *a: (_ for _ in ()).throw(ValueError("bad")),
    )
    assert (
        route_client.post("/api/history/title", json={"question": "x"}).status_code
        == 502
    )
    assert route_client.post("/api/history/title", json={}).status_code == 400


def test_settings_test_provider_error_shapes(route_client, monkeypatch):
    monkeypatch.setattr(index_routes, "get_api_key", lambda provider, settings: "key")
    monkeypatch.setattr(
        index_routes, "clean_messages", lambda messages, settings: messages
    )

    def make_response(payload=None, text="", json_error=False):
        response = SimpleNamespace(status_code=500, text=text)
        if json_error:
            response.json = lambda: (_ for _ in ()).throw(ValueError("not json"))
        else:
            response.json = lambda: payload
        return response

    cases = [
        make_response({"error": {"message": "bad key"}}),
        make_response({"error": "bad string"}),
        make_response({"message": "other message"}),
        make_response(text="plain failure"),
        make_response(json_error=True, text="raw text failure"),
        make_response(payload=None, text=""),
    ]
    for response in cases:
        error = requests.HTTPError("down", response=response)

        def raise_error(messages, settings, _error=error):
            raise _error

        monkeypatch.setattr(index_routes, "call_provider", raise_error)
        result = route_client.post("/api/settings/test", json={"provider": "openai"})
        assert result.status_code == 502
        body = result.get_json()
        assert body["ok"] is False
        assert body["provider"] == "openai"

    monkeypatch.setattr(
        index_routes,
        "call_provider",
        lambda messages, settings: (_ for _ in ()).throw(RuntimeError("fail")),
    )
    result = route_client.post("/api/settings/test", json={"provider": "openai"})
    assert result.status_code == 502


def test_server_tls_update_cert_and_adhoc_modes(route_client, monkeypatch):
    saved_values = []
    monkeypatch.setattr(
        index_routes, "configured_certificate_pair", lambda: ("/tmp/cert", "/tmp/key")
    )
    monkeypatch.setattr(index_routes, "update_env_file", saved_values.append)
    monkeypatch.setattr(index_routes, "apply_tls_environment", lambda values: None)
    monkeypatch.setattr(index_routes, "log_event", lambda *a, **k: None)

    cert = route_client.put(
        "/api/server/tls", json={"mode": "https", "https_kind": "cert"}
    )
    assert cert.status_code == 200
    assert saved_values[-1]["AI_WEB_TLS_CERT"] == "/tmp/cert"

    adhoc = route_client.put(
        "/api/server/tls", json={"mode": "https", "https_kind": "adhoc"}
    )
    assert adhoc.status_code == 200
    assert saved_values[-1]["AI_WEB_TLS_ADHOC"] == "1"

    monkeypatch.setattr(index_routes, "configured_certificate_pair", lambda: None)
    missing = route_client.put(
        "/api/server/tls", json={"mode": "https", "https_kind": "cert"}
    )
    assert missing.status_code == 400


def test_chat_compact_keeps_recent_and_chat_validates_messages(route_client):
    response = route_client.post(
        "/api/chat/compact",
        json={
            "messages": [{"role": "user", "content": "hi"}],
            "keep_recent": "bad",
        },
    )
    assert response.status_code == 200
    assert response.get_json()["unchanged"] is True

    response = route_client.post("/api/chat", json={})
    assert response.status_code == 400


def test_queue_message_and_approval_helpers(monkeypatch):
    message = index_routes._queue_assistant_message(
        {
            "answer": "hi",
            "duration_ms": 5,
            "usage": {"x": 1},
            "reasoning": "r",
            "model": "m",
            "fallback_used": "f",
            "tool_request": {"name": "t"},
            "tool_request_display": {"name": "t"},
            "question_request": {"q": 1},
            "approval_id": "a",
            "approval_expires_at": 10,
            "work_offer": True,
            "unknown": "ignore",
        }
    )
    assert message["queued"] is True
    assert message["work_offer"] is True
    assert "unknown" not in message
    assert message["work_offer_until"] > int(time.time() * 1000)

    assert index_routes._record_has_pending_approval({}, 10) is False
    assert index_routes._record_has_pending_approval({"messages": ["bad"]}, 10) is False
    assert (
        index_routes._record_has_pending_approval(
            {"messages": [{"approval_expires_at": 100}]}, 10
        )
        is False
    )
    assert (
        index_routes._record_has_pending_approval(
            {"messages": [{"tool_request": {"name": "t"}, "approval_expires_at": 100}]},
            10,
        )
        is True
    )

    logged = []
    monkeypatch.setattr(
        index_routes,
        "remove_history_message",
        lambda *a: (_ for _ in ()).throw(RuntimeError("cannot remove")),
    )
    monkeypatch.setattr(
        index_routes, "log_event", lambda *args, **kwargs: logged.append(args)
    )
    index_routes._rollback_queued_user_message("conv", "msg")
    assert logged and logged[0][0] == "queue.rollback_failed"


def test_run_queued_task_success_cancel_and_failure_branches(monkeypatch):
    real_run_queued_turn = index_routes._run_queued_turn
    monkeypatch.setattr(index_routes, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(index_routes, "notify_task_queue_worker", lambda: None)
    appended = []
    records = [{"kind": "chat", "messages": [{"role": "user", "content": "old"}]}]
    monkeypatch.setattr(index_routes, "find_history_file", lambda cid: "/tmp/h.json")
    monkeypatch.setattr(
        index_routes,
        "read_history_file",
        lambda path: records.pop(0) if records else None,
    )
    monkeypatch.setattr(
        index_routes, "append_history_messages", lambda cid, msgs: appended.append(msgs)
    )
    monkeypatch.setattr(index_routes, "load_settings", lambda: {"language": "en"})
    monkeypatch.setattr(index_routes, "_register_agent_turn", lambda *a, **k: None)
    monkeypatch.setattr(
        index_routes,
        "_publish_agent_final",
        lambda *a, **k: appended.append(("final", a, k)),
    )
    monkeypatch.setattr(
        index_routes,
        "complete_task_queue_running",
        lambda cid, turn: appended.append(("complete", turn)),
    )
    monkeypatch.setattr(
        index_routes,
        "fail_task_queue_running",
        lambda cid, turn: appended.append(("fail", turn)),
    )
    monkeypatch.setattr(index_routes, "remove_history_message", lambda *a: None)
    index_routes.TASK_QUEUE_ACTIVE.clear()

    monkeypatch.setattr(
        index_routes,
        "_run_queued_turn",
        lambda body, continuation, language: ({"answer": "done"}, 200),
    )
    index_routes._run_queued_task(
        "conv-1",
        {"turn_id": "t1", "text": "hi", "attachment": {"name": "a"}, "skills": ["s"]},
    )
    assert len(appended) >= 3
    assert ("complete", "t1") in appended

    # Continuation flow (202 then 200).
    answers = [
        (
            {
                "continue_needed": True,
                "new_messages": [{"role": "assistant", "content": "x"}],
            },
            202,
        ),
        ({"answer": "done"}, 200),
    ]
    monkeypatch.setattr(
        index_routes,
        "_run_queued_turn",
        lambda body, continuation, language: answers.pop(0),
    )
    records = [{"kind": "agent", "messages": []}]
    index_routes._run_queued_task("conv-1", {"turn_id": "t2", "text": "hi"})
    assert answers == []

    # Cancelled skip completes; cancelled stop fails.
    for action, expected in (("skip", "complete"), ("stop", "fail")):
        appended.clear()
        records = [{"messages": []}]
        monkeypatch.setattr(
            index_routes, "cancel_action_for_running", lambda cid, turn: action
        )
        monkeypatch.setattr(
            index_routes,
            "_run_queued_turn",
            lambda body, continuation, language: ({"cancelled": True}, 409),
        )
        index_routes._run_queued_task("conv-1", {"turn_id": "t3", "text": "hi"})
        assert (expected, "t3") in appended

    # Failure status rolls back and fails.
    appended.clear()
    records = [{"messages": []}]
    monkeypatch.setattr(
        index_routes,
        "_run_queued_turn",
        lambda body, continuation, language: ({"error": "bad"}, 500),
    )
    index_routes._run_queued_task("conv-1", {"turn_id": "t4", "text": "hi"})
    assert ("fail", "t4") in appended

    # Exception path.
    appended.clear()
    records = [{"messages": []}]
    monkeypatch.setattr(
        index_routes,
        "_run_queued_turn",
        lambda body, continuation, language: (_ for _ in ()).throw(
            RuntimeError("boom")
        ),
    )
    index_routes._run_queued_task("conv-1", {"turn_id": "t5", "text": "hi"})
    assert ("fail", "t5") in appended

    # Missing history record fails early.
    appended.clear()
    records = []
    index_routes._run_queued_task("conv-1", {"turn_id": "t6", "text": "hi"})
    assert ("fail", "t6") in appended

    # Request context path uses the stored Flask app.
    class FakeContext:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    called = []
    monkeypatch.setattr(index_routes, "_run_queued_turn", real_run_queued_turn)
    monkeypatch.setattr(
        index_routes,
        "_TASK_QUEUE_APP",
        SimpleNamespace(test_request_context=lambda **kwargs: FakeContext()),
    )
    monkeypatch.setattr(
        index_routes,
        "_run_agent_turn",
        lambda body, continuation=False: (
            called.append(continuation) or ({"answer": "ok"}, 200)
        ),
    )
    payload, status = index_routes._run_queued_turn({"messages": []}, False, "th")
    assert status == 200 and payload == {"answer": "ok"}
    assert called == [False]


def test_start_next_queued_task_branches(monkeypatch):
    monkeypatch.setattr(
        index_routes, "valid_task_queue_conversation_id", lambda cid: False
    )
    index_routes._start_next_queued_task("bad id")

    monkeypatch.setattr(
        index_routes, "valid_task_queue_conversation_id", lambda cid: True
    )
    index_routes.TASK_QUEUE_ACTIVE.clear()
    index_routes.TASK_QUEUE_ACTIVE.add("conv-active")
    index_routes._start_next_queued_task("conv-active")
    index_routes.TASK_QUEUE_ACTIVE.clear()

    states = [
        {"paused": True, "items": []},
        {"paused": False, "items": []},
        {"paused": False, "items": [{"id": "1", "failed": True}]},
    ]
    monkeypatch.setattr(
        index_routes,
        "task_queue_state",
        lambda cid: states.pop(0) if states else {"items": []},
    )
    for _ in range(3):
        index_routes._start_next_queued_task("conv-1")

    # An active turn blocks the next task.
    monkeypatch.setattr(
        index_routes, "task_queue_state", lambda cid: {"items": [{"id": "1"}]}
    )
    monkeypatch.setattr(index_routes, "_conversation_has_active_turn", lambda cid: True)
    index_routes._start_next_queued_task("conv-1")

    monkeypatch.setattr(
        index_routes, "_conversation_has_active_turn", lambda cid: False
    )
    monkeypatch.setattr(index_routes, "find_history_file", lambda cid: None)
    cleared = []
    monkeypatch.setattr(
        index_routes, "clear_task_queue_conversation", lambda cid: cleared.append(cid)
    )
    index_routes._start_next_queued_task("conv-1")
    assert cleared == ["conv-1"]

    monkeypatch.setattr(index_routes, "find_history_file", lambda cid: "/tmp/h.json")
    monkeypatch.setattr(
        index_routes, "read_history_file", lambda path: {"messages": []}
    )
    monkeypatch.setattr(index_routes, "approval_hold_active", lambda cid: True)
    index_routes._start_next_queued_task("conv-1")

    monkeypatch.setattr(index_routes, "approval_hold_active", lambda cid: False)
    monkeypatch.setattr(index_routes, "pop_next_task", lambda *a: None)
    index_routes._start_next_queued_task("conv-1")

    monkeypatch.setattr(
        index_routes, "pop_next_task", lambda *a: {"turn_id": "t", "text": "x"}
    )
    started = []

    class FakeThread:
        def __init__(self, **kwargs):
            started.append(kwargs)

        def start(self):
            started.append("started")

    monkeypatch.setattr(index_routes.threading, "Thread", FakeThread)
    index_routes._start_next_queued_task("conv-1")
    assert started[-1] == "started"
    assert "conv-1" in index_routes.TASK_QUEUE_ACTIVE
    index_routes.TASK_QUEUE_ACTIVE.clear()


def test_pending_approvals_cache_and_scan(route_client, monkeypatch):
    now = time.time()
    record = _new_history(
        route_client,
        messages=[
            "bad",
            {"role": "assistant", "content": "no request"},
            {
                "role": "assistant",
                "content": "expired",
                "tool_request": {"name": "old"},
                "approval_expires_at": now - 10,
            },
            {
                "role": "assistant",
                "content": "waiting",
                "tool_request": {"name": "run_command"},
                "approval_expires_at": now + 60,
            },
        ],
    )
    # A corrupt record in the folder is skipped.
    (index_routes.HISTORY_ROOT / "broken.json").write_text("{bad", encoding="utf-8")
    index_routes._APPROVALS_CACHE["at"] = 0.0
    monkeypatch.setattr(
        index_routes,
        "read_history_file",
        lambda path: (
            None
            if path.name == "broken.json"
            else history_module.read_history_file(path)
        ),
    )
    items = index_routes._pending_approvals()
    assert len(items) == 1
    assert items[0]["conversation_id"] == record["id"]
    assert items[0]["tool"] == "run_command"

    # Cached result is returned without rescanning.
    assert index_routes._pending_approvals() == items

    # A broken root yields no approvals.
    class BrokenRoot:
        def rglob(self, pattern):
            raise OSError("cannot scan")

    index_routes._APPROVALS_CACHE["at"] = 0.0
    monkeypatch.setattr(index_routes, "HISTORY_ROOT", BrokenRoot())
    assert index_routes._pending_approvals() == []


def test_page_asset_reports_missing_file_stat_without_cache(route_client, monkeypatch):
    app = Flask(__name__, template_folder=str(TEMPLATES_ROOT))
    app.register_blueprint(index_routes.index_bp)
    client = app.test_client()

    real_stat = os.stat

    def failing_stat(path, *args, **kwargs):
        if str(path).endswith("index.css"):
            raise OSError("stat failed")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(index_routes.Path, "stat", failing_stat)
    try:
        response = client.get("/templates/index/index.css")
    finally:
        monkeypatch.undo()
    assert response.status_code == 200
