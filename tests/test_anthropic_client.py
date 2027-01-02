"""Request building and response parsing in the Anthropic provider client."""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests

import core.providers  # noqa: F401 - registers provider helpers
from core.provider_clients import anthropic as client
from core.providers import ProviderEmptyResponse


def _sse(*events: str) -> str:
    return "".join(f"{event}\n\n" for event in events)


def _event(payload: Any) -> str:
    return f"data: {json.dumps(payload)}"


def _response(body: Any, content_type: str = "application/json") -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response.headers["Content-Type"] = content_type
    response._content = (
        body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode()
    )
    return response


def _settings(**overrides: Any) -> dict[str, Any]:
    settings = {
        "provider": "anthropic",
        "model": "claude-sonnet-4-5",
        "temperature": 0.5,
        "max_tokens": 256,
        "thinking_level": "off",
    }
    settings.update(overrides)
    return settings


def test_materialized_input_returns_empty_for_blank_text():
    assert client._materialized_input("  ", "end_turn") == {}
    assert client._materialized_input("", "") == {}


def test_materialized_input_parses_json_objects():
    assert client._materialized_input('{"path": "a.md"}', "tool_use") == {
        "path": "a.md"
    }


def test_materialized_input_rejects_invalid_json():
    with pytest.raises(ProviderEmptyResponse) as excinfo:
        client._materialized_input('{"path": "a', "max_tokens")
    assert "truncated or invalid" in str(excinfo.value)
    assert excinfo.value.finish_reason == "max_tokens"


def test_materialized_input_rejects_non_object_json():
    with pytest.raises(ProviderEmptyResponse) as excinfo:
        client._materialized_input("[1, 2]", "")
    assert "not a JSON object" in str(excinfo.value)
    assert "none" in str(excinfo.value)


def test_data_from_events_skips_bad_payloads_and_non_dicts():
    body = _sse(
        _event("not json"),
        _event([1, 2, 3]),
        _event({"type": "message_start", "message": "not-a-dict"}),
        _event({"type": "message_start", "message": {"usage": "not-a-dict"}}),
        _event({"type": "content_block_start", "index": "bad", "content_block": {}}),
        _event({"type": "content_block_start", "index": 0, "content_block": "bad"}),
        _event(
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {"type": "text", "text": ""},
            }
        ),
        _event(
            {"type": "content_block_delta", "index": 9, "delta": {"type": "text_delta"}}
        ),
        _event({"type": "content_block_delta", "index": 1, "delta": "bad"}),
        _event(
            {"type": "content_block_delta", "index": 1, "delta": {"type": "unknown"}}
        ),
        _event(
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "text_delta", "text": 5},
            }
        ),
        _event(
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "text_delta", "text": "hi"},
            }
        ),
    )
    data = client._data_from_events(body)
    assert data["content"] == [{"type": "text", "text": "hi"}]
    assert data["usage"] == {}
    assert data["stop_reason"] == ""


def test_data_from_events_collects_usage_and_ignores_bad_message_delta():
    body = _sse(
        "event: custom",
        _event({"message_start": True, "type": "message_start"}),
        _event(
            {
                "type": "message_start",
                "message": {"usage": {"input_tokens": 4, "output_tokens": 0}},
            }
        ),
        _event(
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": "start"},
            }
        ),
        _event(
            {
                "type": "message_delta",
                "delta": "not-a-dict",
                "usage": {"output_tokens": 3},
            }
        ),
        _event({"type": "message_delta", "delta": {"stop_reason": ""}}),
        _event({"type": "content_block_stop", "index": 0}),
    )
    data = client._data_from_events(body)
    assert data["usage"] == {"input_tokens": 4, "output_tokens": 3}
    assert data["content"][0]["text"] == "start"


def test_data_from_events_raises_on_error_events():
    with pytest.raises(RuntimeError, match="upstream broke"):
        client._data_from_events(
            _sse(_event({"type": "error", "error": {"message": "upstream broke"}}))
        )
    with pytest.raises(RuntimeError, match="Anthropic stream error: unknown"):
        client._data_from_events(_sse(_event({"type": "error", "error": "oops"})))


def test_anthropic_payload_reads_plain_json():
    answer = {"content": [{"type": "text", "text": "hi"}], "usage": {}}
    response = _response(answer)
    assert client._anthropic_payload(response) == answer


def test_anthropic_payload_rebuilds_an_sse_response():
    body = _sse(
        "data: {not valid json",
        _event(
            {
                "type": "message_start",
                "message": {"usage": {"input_tokens": 9}},
            }
        ),
        _event(
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "thinking", "thinking": ""},
            }
        ),
        _event(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "thinking_delta", "thinking": "plan"},
            }
        ),
        _event(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "signature_delta", "signature": "sig"},
            }
        ),
        _event(
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "read_file",
                    "input": {},
                },
            }
        ),
        _event(
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '{"path":'},
            }
        ),
        _event(
            {
                "type": "content_block_delta",
                "index": 1,
                "delta": {"type": "input_json_delta", "partial_json": '"a.md"}'},
            }
        ),
        _event({"type": "content_block_stop", "index": 1}),
        _event(
            {
                "type": "message_delta",
                "delta": {"stop_reason": "tool_use"},
                "usage": {"output_tokens": 4},
            }
        ),
    )
    data = client._anthropic_payload(_response(body, "text/event-stream"))

    thinking, tool_use = data["content"]
    assert thinking == {
        "type": "thinking",
        "thinking": "plan",
        "signature": "sig",
    }
    assert tool_use["input"] == {"path": "a.md"}
    assert data["usage"] == {"input_tokens": 9, "output_tokens": 4}
    assert data["stop_reason"] == "tool_use"


def test_call_anthropic_parses_an_sse_stream(monkeypatch):
    calls: list[dict[str, Any]] = []
    body = _sse(
        _event(
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            }
        ),
        _event(
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Hello"},
            }
        ),
        _event(
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn"},
                "usage": {"output_tokens": 2},
            }
        ),
    )
    _patch_transport(monkeypatch, _response(body, "text/event-stream"), calls)
    reply = client._call_anthropic_impl(
        [{"role": "user", "content": "hi"}], _settings()
    )
    assert reply.text == "Hello"
    assert reply.usage == {
        "output_tokens": 2,
        "total_tokens": 2,
        "finish_reason": "end_turn",
    }


def test_model_version_and_thinking_support_matrix():
    assert client.anthropic_model_version("not-claude") is None
    assert client.anthropic_model_version("") is None
    assert client.anthropic_model_version("claude-opus-4-7-20260101") == (4, 7)
    assert client.anthropic_adaptive_thinking_supported("claude-opus-4-7")
    assert not client.anthropic_adaptive_thinking_supported("claude-sonnet-4-5")
    assert not client.anthropic_adaptive_thinking_supported("mystery-model")
    assert client.anthropic_thinking_supported("claude-sonnet-4-5")
    assert client.anthropic_thinking_supported("claude-3-7-sonnet-20250219")
    assert not client.anthropic_thinking_supported("claude-opus-4-7")
    assert not client.anthropic_thinking_supported("claude-sonnet-3-5")
    assert not client.anthropic_thinking_supported("mystery-model")


def _patch_transport(monkeypatch, response, calls):
    def fake_post(url, *, headers, json, timeout):
        calls.append({"url": url, "headers": headers, "json": json, "timeout": timeout})
        return response

    monkeypatch.setattr(client, "get_api_key", lambda *_a, **_k: "secret-key")
    monkeypatch.setattr(client, "get_base_url", lambda *_a, **_k: "https://api.example")
    monkeypatch.setattr(
        client,
        "ensure_secure_model_endpoint",
        lambda url: calls.append({"secured": url}),
    )
    monkeypatch.setattr(client, "provider_post", fake_post)


def test_call_anthropic_requires_a_key(monkeypatch):
    monkeypatch.setattr(client, "get_api_key", lambda *_a, **_k: "")
    with pytest.raises(RuntimeError, match="No Anthropic API key"):
        client._call_anthropic_impl([{"role": "user", "content": "hi"}], _settings())


def test_call_anthropic_builds_the_request_and_parses_text(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(
        {
            "content": [
                {"type": "thinking", "thinking": "plan", "signature": "sig"},
                {"type": "redacted_thinking", "data": "enc"},
                {"type": "text", "text": "Hel"},
                {"type": "text", "text": "lo"},
            ],
            "usage": {"input_tokens": 5, "output_tokens": 7},
            "stop_reason": "end_turn",
        }
    )
    _patch_transport(monkeypatch, response, calls)

    reply = client._call_anthropic_impl(
        [
            {"role": "system", "content": "be helpful"},
            {"role": "user", "content": "hi"},
        ],
        _settings(),
    )

    assert reply.text == "Hello"
    assert reply.reasoning == "plan"
    assert reply.usage == {
        "input_tokens": 5,
        "output_tokens": 7,
        "total_tokens": 12,
        "finish_reason": "end_turn",
    }
    assert reply.tool_calls is None
    assert reply.thinking_blocks is None
    post_call = next(item for item in calls if "json" in item)
    assert post_call["url"] == "https://api.example/messages"
    assert post_call["headers"] == {
        "x-api-key": "secret-key",
        "anthropic-version": "2023-06-01",
    }
    assert post_call["json"]["system"] == "be helpful"
    assert post_call["json"]["messages"] == [{"role": "user", "content": "hi"}]
    assert post_call["json"]["stream"] is True
    assert post_call["timeout"] == 90


def test_call_anthropic_sends_tools_with_auto_choice(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(
        {
            "content": [{"type": "text", "text": "ok"}],
            "usage": {},
            "stop_reason": "end_turn",
        }
    )
    _patch_transport(monkeypatch, response, calls)

    client._call_anthropic_impl(
        [{"role": "user", "content": "hi"}],
        _settings(),
        tools=[
            {
                "name": "read_file",
                "description": "reads",
                "parameters": {"type": "object"},
            },
            {"name": "bare"},
        ],
    )

    payload = next(item for item in calls if "json" in item)["json"]
    assert payload["tools"] == [
        {
            "name": "read_file",
            "description": "reads",
            "input_schema": {"type": "object"},
        },
        {
            "name": "bare",
            "description": "",
            "input_schema": {"type": "object", "properties": {}},
        },
    ]
    assert payload["tool_choice"] == {"type": "auto"}


@pytest.mark.parametrize(
    ("model", "level", "expected_thinking", "expected_effort"),
    [
        ("claude-opus-4-7", "high", {"type": "adaptive"}, "high"),
        ("claude-sonnet-4-5", "low", {"type": "enabled", "budget_tokens": 1024}, None),
        ("claude-sonnet-3-5", "high", None, None),
    ],
)
def test_call_anthropic_maps_thinking_levels(
    monkeypatch, model, level, expected_thinking, expected_effort
):
    calls: list[dict[str, Any]] = []
    response = _response(
        {
            "content": [{"type": "text", "text": "ok"}],
            "usage": {},
            "stop_reason": "end_turn",
        }
    )
    _patch_transport(monkeypatch, response, calls)

    client._call_anthropic_impl(
        [{"role": "user", "content": "hi"}],
        _settings(model=model, thinking_level=level, max_tokens=100),
    )

    payload = next(item for item in calls if "json" in item)["json"]
    assert payload.get("thinking") == expected_thinking
    if expected_effort:
        assert payload["output_config"] == {"effort": expected_effort}
    if expected_thinking:
        assert "temperature" not in payload
    else:
        assert payload["temperature"] == 0.5
    if expected_thinking and expected_thinking["type"] == "enabled":
        assert payload["max_tokens"] == 1024 + 1024


def test_call_anthropic_ignores_unknown_thinking_levels(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(
        {
            "content": [{"type": "text", "text": "ok"}],
            "usage": {},
            "stop_reason": "end_turn",
        }
    )
    _patch_transport(monkeypatch, response, calls)
    client._call_anthropic_impl(
        [{"role": "user", "content": "hi"}],
        _settings(thinking_level="extreme"),
    )
    payload = next(item for item in calls if "json" in item)["json"]
    assert "thinking" not in payload


def test_call_anthropic_rejects_redirects(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response({})
    response.status_code = 302
    _patch_transport(monkeypatch, response, calls)
    with pytest.raises(RuntimeError, match="redirect"):
        client._call_anthropic_impl([{"role": "user", "content": "hi"}], _settings())


def test_call_anthropic_raises_on_http_errors(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response({"error": {"message": "bad request"}})
    response.status_code = 400
    _patch_transport(monkeypatch, response, calls)
    with pytest.raises(requests.HTTPError):
        client._call_anthropic_impl([{"role": "user", "content": "hi"}], _settings())


def test_call_anthropic_parses_tool_calls_and_replay_blocks(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(
        {
            "content": [
                {"type": "thinking", "thinking": "plan", "signature": "sig"},
                {"type": "redacted_thinking", "data": "enc"},
                {"type": "text", "text": "checking"},
                {
                    "type": "tool_use",
                    "id": "toolu_1",
                    "name": "read_file",
                    "input": {"path": "a.md"},
                },
                {
                    "type": "tool_use",
                    "id": "toolu_2",
                    "name": "list_files",
                    "input": None,
                },
                {
                    "type": "tool_use",
                    "id": "toolu_3",
                    "name": "run_command",
                    "input": ' {"command": "ls"} ',
                },
                {"type": "tool_use", "id": "toolu_4", "name": "", "input": {}},
                {"type": "tool_use", "id": "toolu_5", "name": "blank", "input": "   "},
            ],
            "usage": {"input_tokens": 1, "output_tokens": 2},
            "stop_reason": "tool_use",
        }
    )
    _patch_transport(monkeypatch, response, calls)

    reply = client._call_anthropic_impl(
        [{"role": "user", "content": "hi"}], _settings()
    )

    assert reply.text == "checking"
    assert [call["id"] for call in reply.tool_calls] == [
        "toolu_1",
        "toolu_2",
        "toolu_3",
        "toolu_5",
    ]
    assert reply.tool_calls[0]["arguments"] == {"path": "a.md"}
    assert reply.tool_calls[1]["arguments"] == {}
    assert reply.tool_calls[2]["arguments"] == {"command": "ls"}
    assert reply.tool_calls[3]["arguments"] == {}
    assert reply.thinking_blocks == [
        {"type": "thinking", "thinking": "plan", "signature": "sig"},
        {"type": "redacted_thinking", "data": "enc"},
    ]
    assert reply.reasoning == "plan"


def test_call_anthropic_rejects_bad_tool_input_types(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(
        {
            "content": [
                {"type": "tool_use", "id": "t", "name": "read_file", "input": [1, 2]},
            ],
            "usage": {},
            "stop_reason": "tool_use",
        }
    )
    _patch_transport(monkeypatch, response, calls)
    with pytest.raises(ProviderEmptyResponse) as excinfo:
        client._call_anthropic_impl([{"role": "user", "content": "hi"}], _settings())
    assert excinfo.value.finish_reason == "tool_use"


def test_call_anthropic_rejects_invalid_string_tool_input(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(
        {
            "content": [
                {"type": "tool_use", "id": "t", "name": "read_file", "input": "{bad"},
            ],
            "usage": {},
            "stop_reason": "tool_use",
        }
    )
    _patch_transport(monkeypatch, response, calls)
    with pytest.raises(ProviderEmptyResponse):
        client._call_anthropic_impl([{"role": "user", "content": "hi"}], _settings())


def test_call_anthropic_rejects_empty_responses(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response({"content": [], "usage": {}, "stop_reason": "end_turn"})
    _patch_transport(monkeypatch, response, calls)
    with pytest.raises(ProviderEmptyResponse) as excinfo:
        client._call_anthropic_impl([{"role": "user", "content": "hi"}], _settings())
    assert "no text block" in str(excinfo.value)
    assert excinfo.value.finish_reason == "end_turn"


def test_call_anthropic_handles_missing_stop_reason(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response({"content": [], "usage": {}})
    _patch_transport(monkeypatch, response, calls)
    with pytest.raises(ProviderEmptyResponse) as excinfo:
        client._call_anthropic_impl([{"role": "user", "content": "hi"}], _settings())
    assert excinfo.value.finish_reason == "unknown"


def test_provider_class_delegates_to_the_implementation(monkeypatch):
    seen = {}

    def fake_impl(messages, settings, tools):
        seen["args"] = (messages, settings, tools)
        return "reply-object"

    monkeypatch.setattr(client, "_call_anthropic_impl", fake_impl)
    provider = client.AnthropicProvider(
        [{"role": "user", "content": "hi"}], _settings(), [{"name": "x"}]
    )
    assert provider.complete() == "reply-object"
    assert seen["args"] == (
        [{"role": "user", "content": "hi"}],
        _settings(),
        [{"name": "x"}],
    )
