"""Agent turn runtime: continuation, cancellation and tool deadlines.

An agent turn may run past its tool-call budget. Instead of failing the turn,
the route hands the transcript back with ``continue_needed`` so the page can
resume through ``/api/agent/continue``; the server keeps no checkpoint, so the
saved history is never rewritten. A turn can also be cancelled between tool
calls, and every tool call runs under a deadline.
"""

import json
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


def sse_events(body: str) -> list[tuple[str, dict]]:
    """Split an SSE body into its (event name, JSON payload) pairs in order."""
    events: list[tuple[str, dict]] = []
    for chunk in body.split("\n\n"):
        name = ""
        data = ""
        for line in chunk.splitlines():
            if line.startswith("event:"):
                name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                data += line[len("data:") :].lstrip()
        if name and data:
            events.append((name, json.loads(data)))
    return events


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


def test_an_approved_tool_result_keeps_its_row_on_the_next_answer():
    from routes import index as index_routes

    message = {
        "role": "user",
        "tool_result": True,
        "tool_name": "run_command",
        "content": 'ผลลัพธ์ของ tool:\n{"tool": "run_command", "ok": true, '
        '"command": "git status", "stdout": "clean", "duration_ms": 120}',
    }

    assert index_routes._tool_result_step(message) == {
        "tool": "run_command",
        "detail": "git status",
        "duration_ms": 120,
        "ok": True,
        "output": "clean",
    }
    assert index_routes._tool_result_step({"role": "user", "content": "hi"}) is None


def test_the_final_payload_keeps_the_approved_tool_row():
    from routes import index as index_routes

    turn_id = "turn-seed-step"
    index_routes._register_agent_turn(turn_id, resumable=True)
    index_routes.ACTIVE_AGENT_TURNS[turn_id]["seed_steps"] = [
        {"tool": "run_command", "detail": "git status", "duration_ms": 120, "ok": True}
    ]

    payload = {"answer": "ok"}
    index_routes._publish_agent_final(turn_id, payload, 200)

    assert payload["steps"][0]["tool"] == "run_command"
    index_routes.ACTIVE_AGENT_TURNS.pop(turn_id, None)


def test_approval_display_masks_the_command_without_touching_the_request():
    from routes import index as index_routes

    arguments = {"command": "git clone https://user:tok@example.com/x"}
    display = index_routes._redacted_arguments(arguments, [])

    # The card shows the masked copy; the request the approve button sends back
    # must still hold the real command.
    assert "tok" not in display["command"]
    assert arguments["command"] == "git clone https://user:tok@example.com/x"


def test_streaming_names_the_tool_and_its_detail_before_the_result(engine, monkeypatch):
    import app as app_module

    replies = [
        ProviderReply(
            text="",
            usage={},
            tool_calls=[
                {
                    "id": "call_1",
                    "name": "run_command",
                    "arguments": {"command": "git status"},
                }
            ],
        ),
        ProviderReply(text="done", usage={}),
    ]

    def provider(_messages, _settings, tools=None):
        return replies.pop(0)

    patch_chat(monkeypatch, provider)
    from routes import index as index_routes

    with app_module.app.test_request_context(
        "/api/chat",
        method="POST",
        json={
            "messages": [{"role": "user", "content": "check the repo"}],
            "command_mode": "auto",
            "agent_mode": True,
            "stream": True,
            "turn_id": "turn-tool-start",
            "lang": "en",
        },
    ):
        response = index_routes.chat()
        raw = b"".join(
            part if isinstance(part, bytes) else part.encode("utf-8")
            for part in response.response
        ).decode("utf-8")

    events = sse_events(raw)
    names = [name for name, _payload in events]
    # The card draws a row when the call starts, so the start must arrive first.
    assert names.index("tool_start") < names.index("tool_result")
    assert names.index("tool_result") < names.index("final")

    start = events[names.index("tool_start")][1]
    assert start["tool"] == "run_command"
    assert start["detail"] == "git status"
    assert start["call_id"] == "call_1"

    result = events[names.index("tool_result")][1]
    assert result["tool"] == "run_command"
    # The result repeats the detail and adds the time the call took, so the row
    # can settle without waiting for another event.
    assert result["detail"] == "git status"
    assert isinstance(result["duration_ms"], int)
    assert result["duration_ms"] >= 0
    index_routes.ACTIVE_AGENT_TURNS.pop("turn-tool-start", None)


def test_a_closed_stream_leaves_the_turn_running(engine, monkeypatch):
    import app as app_module
    from routes import index as index_routes

    def slow_turn(body, emit=None, continuation=False):
        if emit:
            emit("tool_result", {"tool": "run_command", "ok": True})
        # Still running when the client closes the stream below.
        time.sleep(0.5)
        return {"answer": "late", "turn_id": body.get("turn_id")}, 200

    monkeypatch.setattr(index_routes, "_run_agent_turn", slow_turn)
    body = {
        "messages": [{"role": "user", "content": "go"}],
        "stream": True,
        "agent_mode": True,
        "conversation_id": "conversation-open",
        "turn_id": "turn-disconnect",
    }
    with app_module.app.test_request_context("/api/chat", method="POST", json=body):
        response = index_routes._stream_agent_response(body)
        iterator = iter(response.response)
        first = next(iterator)
        while "tool_result" not in first:
            first = next(iterator)
        # Closing the SSE iterator is what Werkzeug does when the tab goes away.
        # A reload must not cancel the turn: it keeps running and a new reader
        # collects the same events and the final answer.
        iterator.close()
        assert index_routes._agent_turn_cancelled("turn-disconnect") is False
        deadline = time.time() + 5
        while time.time() < deadline:
            with index_routes.ACTIVE_AGENT_TURNS_LOCK:
                state = index_routes.ACTIVE_AGENT_TURNS.get("turn-disconnect")
            if state and state.get("done"):
                break
            time.sleep(0.02)
        resumed = index_routes._turn_event_response("turn-disconnect")
        text = b"".join(
            part if isinstance(part, bytes) else part.encode("utf-8")
            for part in resumed.response
        ).decode("utf-8")

    assert "event: final" in text
    assert '"answer": "late"' in text
    # The reload replays the buffered tool result instead of running the turn
    # again.
    assert text.count("event: tool_result") == 1
    index_routes.ACTIVE_AGENT_TURNS.pop("turn-disconnect", None)


def test_a_stream_finishes_its_continuation_without_the_page(engine, monkeypatch):
    import app as app_module
    from routes import index as index_routes

    calls = []

    def continuing_turn(body, emit=None, continuation=False):
        calls.append(continuation)
        if len(calls) == 1:
            return {
                "answer": "",
                "continue_needed": True,
                "new_messages": [
                    {"role": "assistant", "tool_calls": [{"name": "read_file"}]},
                    {"role": "tool", "tool_call_id": "call_0", "content": "ok"},
                ],
            }, 202
        return {"answer": "done", "turn_id": body.get("turn_id")}, 200

    monkeypatch.setattr(index_routes, "_run_agent_turn", continuing_turn)
    body = {
        "messages": [{"role": "user", "content": "go"}],
        "stream": True,
        "agent_mode": True,
        "turn_id": "turn-continuation",
    }
    with app_module.app.test_request_context("/api/chat", method="POST", json=body):
        text = b"".join(
            part if isinstance(part, bytes) else part.encode("utf-8")
            for part in index_routes._stream_agent_response(body).response
        ).decode("utf-8")

    assert calls == [False, True]
    assert text.count("event: final") == 1
    assert '"answer": "done"' in text
    index_routes.ACTIVE_AGENT_TURNS.pop("turn-continuation", None)


def test_an_unknown_turn_cannot_be_resumed(engine):
    import app as app_module
    from routes import index as index_routes

    with app_module.app.test_request_context("/api/chat/turn/missing"):
        response = index_routes.chat_turn_stream("missing")

    assert response.status_code == 404


def test_a_cancel_before_the_turn_starts_keeps_a_readable_state(engine):
    import app as app_module
    from routes import index as index_routes

    # Stop can reach the server before the request that starts the turn. The
    # state it creates must still have the buffer a stream reader expects,
    # instead of raising a KeyError once the worker registers itself.
    index_routes._cancel_agent_turn("turn-early-cancel")
    with app_module.app.test_request_context("/api/chat/turn/turn-early-cancel"):
        response = index_routes.chat_turn_stream("turn-early-cancel")
    assert response.status_code == 200

    with index_routes.AGENT_TURN_CHANGED:
        state = index_routes.ACTIVE_AGENT_TURNS["turn-early-cancel"]
        assert state["cancelled"] is True
        assert state["events"] == []
        assert state["final"] is None
    index_routes.ACTIVE_AGENT_TURNS.pop("turn-early-cancel", None)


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
