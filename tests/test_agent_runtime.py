"""Agent turn runtime: continuation, cancellation and tool deadlines.

An agent turn may run past its tool-call budget. Instead of failing the turn,
the route hands the transcript back with ``continue_needed`` so the page can
resume through ``/api/agent/continue``; the server keeps no checkpoint, so the
saved history is never rewritten. A turn can also be cancelled between tool
calls, and every tool call runs under a deadline.
"""

import sys
import threading
import time
from pathlib import Path

import pytest

from core.providers import ProviderReply
from core.tools import tool_timeout_seconds

ON_WINDOWS = sys.platform == "win32"


def chat_settings() -> dict:
    return {
        "provider": "openai",
        "model": "test-model",
        "base_url": "",
        "system_prompt": "",
        "machine_access": True,
        "command_mode": "auto",
        "agent_tool_timeout": 30,
    }


def patch_chat(monkeypatch, provider):
    import core.tools
    from routes import index as index_routes

    settings = chat_settings()
    calls = []

    def fake_tool(name, arguments, approved=False):
        calls.append({"name": name, "arguments": arguments, "approved": approved})
        return {"tool": name, "ok": True}

    monkeypatch.setattr(index_routes, "rate_limit_response", lambda *_a, **_k: None)
    monkeypatch.setattr(index_routes, "load_settings", lambda: settings)
    monkeypatch.setattr(index_routes, "build_system_prompt", lambda *_a, **_k: "system")
    monkeypatch.setattr(index_routes, "call_provider_reply", provider)
    monkeypatch.setattr(index_routes, "run_local_tool", fake_tool)
    monkeypatch.setattr(index_routes, "log_event", lambda *_a, **_k: None)
    monkeypatch.setattr(core.tools, "load_settings", lambda: settings)
    return settings, calls


def test_agent_mode_hands_back_a_continuation(engine, monkeypatch):
    import app as app_module

    def provider(_messages, _settings, tools=None):
        return ProviderReply(
            text="",
            usage={},
            tool_calls=[
                {"id": "", "name": "read_file", "arguments": {"path": "notes.md"}}
            ],
        )

    _settings, calls = patch_chat(monkeypatch, provider)
    from routes import index as index_routes

    with app_module.app.test_request_context(
        "/api/chat",
        method="POST",
        json={
            "messages": [{"role": "user", "content": "read it"}],
            "command_mode": "auto",
            "agent_mode": True,
            "turn_id": "turn-continue",
            "lang": "en",
        },
    ):
        response = index_routes.chat()
    body = response.get_json()

    assert response.status_code == 202
    assert body["continue_needed"] is True
    assert body["turn_id"] == "turn-continue"
    # Every bounded round ran, and the returned transcript ends with the
    # assistant turn whose calls the page will continue.
    assert len(calls) == 6
    assert body["new_messages"][-1]["role"] == "assistant"
    assert body["new_messages"][-1]["tool_calls"][0]["name"] == "read_file"
    # Only this turn's messages come back: the page owns the rest, so an
    # attachment's base64 is never echoed.
    assert "attachment" not in body["new_messages"]
    assert "messages" not in body


def test_plain_chat_ignores_model_tool_calls(engine, monkeypatch):
    import app as app_module

    offered_tools = []

    def provider(_messages, _settings, tools=None):
        offered_tools.append(tools)
        return ProviderReply(
            text="just talking",
            usage={},
            tool_calls=[
                {"id": "", "name": "read_file", "arguments": {"path": "notes.md"}}
            ],
        )

    _settings, calls = patch_chat(monkeypatch, provider)
    from routes import index as index_routes

    with app_module.app.test_request_context(
        "/api/chat",
        method="POST",
        json={
            "messages": [{"role": "user", "content": "read it"}],
            "command_mode": "auto",
            "lang": "en",
        },
    ):
        response = index_routes.chat()

    assert response.status_code == 200, response.get_json()
    assert response.get_json()["answer"] == "just talking"
    # Chat mode never offers or executes a tool, even when the model asks.
    assert offered_tools and not offered_tools[0]
    assert calls == []


def test_continue_runs_the_pending_calls_and_finishes(engine, monkeypatch):
    import app as app_module

    def provider(_messages, _settings, tools=None):
        return ProviderReply(text="all done", usage={})

    _settings, calls = patch_chat(monkeypatch, provider)
    from routes import index as index_routes

    with app_module.app.test_request_context(
        "/api/agent/continue",
        method="POST",
        json={
            "messages": [
                {"role": "user", "content": "read it"},
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "name": "read_file",
                            "arguments": {"path": "notes.md"},
                        }
                    ],
                },
            ],
            "command_mode": "auto",
            "agent_mode": True,
            "turn_id": "turn-finish",
            "lang": "en",
        },
    ):
        response = index_routes.agent_continue()
    body = response.get_json()

    assert response.status_code == 200
    assert body["answer"] == "all done"
    assert calls == [
        {"name": "read_file", "arguments": {"path": "notes.md"}, "approved": True}
    ]


def test_a_cancelled_turn_stops_before_running_anything(engine, monkeypatch):
    import app as app_module

    def provider(_messages, _settings, tools=None):
        return ProviderReply(text="never asked", usage={})

    _settings, calls = patch_chat(monkeypatch, provider)
    from routes import index as index_routes

    with app_module.app.test_request_context(
        "/api/agent/cancel",
        method="POST",
        json={"turn_id": "turn-cancel", "lang": "en"},
    ):
        assert index_routes.agent_cancel().status_code == 200

    with app_module.app.test_request_context(
        "/api/chat",
        method="POST",
        json={
            "messages": [{"role": "user", "content": "do work"}],
            "turn_id": "turn-cancel",
            "lang": "en",
        },
    ):
        response = index_routes.chat()
    body = response.get_json()

    assert response.status_code == 409
    assert body["cancelled"] is True
    assert calls == []


def test_streaming_reports_each_tool_result_before_the_final_answer(
    engine, monkeypatch
):
    import app as app_module

    replies = [
        ProviderReply(
            text="",
            usage={},
            tool_calls=[
                {"id": "call_1", "name": "read_file", "arguments": {"path": "notes.md"}}
            ],
        ),
        ProviderReply(text="finished", usage={}),
    ]

    def provider(_messages, _settings, tools=None):
        return replies.pop(0)

    patch_chat(monkeypatch, provider)
    from routes import index as index_routes

    with app_module.app.test_request_context(
        "/api/chat",
        method="POST",
        json={
            "messages": [{"role": "user", "content": "read it"}],
            "command_mode": "auto",
            "agent_mode": True,
            "stream": True,
            "turn_id": "turn-stream",
            "lang": "en",
        },
    ):
        response = index_routes.chat()
        body = b"".join(
            part if isinstance(part, bytes) else part.encode("utf-8")
            for part in response.response
        ).decode("utf-8")

    assert response.mimetype == "text/event-stream"
    assert body.index("event: tool_result") < body.index("event: final")
    assert '"tool": "read_file"' in body
    assert '"answer": "finished"' in body
    # A stream that runs to the final event is not mistaken for a disconnect.
    assert index_routes._agent_turn_cancelled("turn-stream") is False


def test_closing_the_stream_cancels_the_running_turn(engine, monkeypatch):
    import app as app_module
    from routes import index as index_routes

    def slow_turn(body, emit=None, continuation=False):
        if emit:
            emit("tool_result", {"tool": "run_command", "ok": True})
        # Still running when the client closes the stream below.
        time.sleep(1.0)
        return {"answer": "late", "turn_id": body.get("turn_id")}, 200

    monkeypatch.setattr(index_routes, "_run_agent_turn", slow_turn)
    body = {
        "messages": [{"role": "user", "content": "go"}],
        "stream": True,
        "turn_id": "turn-disconnect",
    }
    with app_module.app.test_request_context("/api/chat", method="POST", json=body):
        response = index_routes._stream_agent_response(body)
        iterator = iter(response.response)
        first = next(iterator)
        assert "tool_result" in first
        # Closing the SSE iterator is what Werkzeug does when the tab goes away.
        iterator.close()

    assert index_routes._agent_turn_cancelled("turn-disconnect") is True
    index_routes.ACTIVE_AGENT_TURNS.pop("turn-disconnect", None)


def test_per_tool_timeout_overrides_the_default():
    settings = {"agent_tool_timeout": 120, "agent_tool_timeouts": {"run_command": 17}}
    assert tool_timeout_seconds("run_command", settings) == 17
    assert tool_timeout_seconds("read_file", settings) == 120
    # Out-of-range values are clamped, never used as-is.
    assert (
        tool_timeout_seconds(
            "run_command",
            {"agent_tool_timeout": 120, "agent_tool_timeouts": {"run_command": 9999}},
        )
        == 600
    )


@pytest.mark.skipif(ON_WINDOWS, reason="Uses Unix-only preexec_fn and sleep command")
def test_the_command_deadline_kills_the_process_group(monkeypatch):
    from core.tools import TOOL_DEADLINE, run_shell_process

    token = TOOL_DEADLINE.set(time.monotonic() + 1)
    started = time.monotonic()
    try:
        _code, _out, _err, timed_out, _cut, _duration, _secrets = run_shell_process(
            "sleep 5", Path.cwd()
        )
    finally:
        TOOL_DEADLINE.reset(token)

    assert timed_out is True
    assert time.monotonic() - started < 4


@pytest.mark.skipif(ON_WINDOWS, reason="Uses Unix-only preexec_fn and sleep command")
def test_a_cancelled_command_is_killed_before_its_deadline(monkeypatch):
    import core.tools as tools

    cancelled = {"value": False}
    monkeypatch.setattr(tools, "tool_cancel_requested", lambda: cancelled["value"])
    threading.Timer(0.2, lambda: cancelled.__setitem__("value", True)).start()
    started = time.monotonic()
    _code, _out, _err, _timed_out, _cut, _duration, _secrets = tools.run_shell_process(
        "sleep 5", Path.cwd()
    )

    assert time.monotonic() - started < 3
