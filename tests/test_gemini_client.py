"""Request building and response parsing in the Gemini provider client."""

from __future__ import annotations

import json
from typing import Any

import pytest
import requests

import core.providers  # noqa: F401 - registers provider helpers
from core.provider_clients import gemini as client
from core.providers import ProviderEmptyResponse


def _sse(*events: str) -> str:
    return "".join(f"{event}\n\n" for event in events)


def _event(payload: Any) -> str:
    return f"data: {json.dumps(payload)}"


def _response(body: Any, content_type: str = "text/event-stream") -> requests.Response:
    response = requests.Response()
    response.status_code = 200
    response.headers["Content-Type"] = content_type
    response._content = (
        body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode()
    )
    return response


def _settings(**overrides: Any) -> dict[str, Any]:
    settings = {
        "provider": "gemini",
        "model": "gemini-2.5-flash",
        "temperature": 0.5,
        "top_p": 1.0,
        "max_tokens": 64,
        "thinking_level": "off",
    }
    settings.update(overrides)
    return settings


def test_stream_error_formats_labels_and_detail():
    error = client._stream_error(
        {"message": "quota", "code": 429, "status": "RESOURCE_EXHAUSTED"}
    )
    assert str(error) == (
        "Gemini stream error (code=429, status=RESOURCE_EXHAUSTED): quota"
    )
    assert str(client._stream_error({"detail": "only detail"})) == (
        "Gemini stream error: only detail"
    )
    assert str(client._stream_error({"code": 500, "status": "500"})) == (
        "Gemini stream error (code=500): unknown"
    )
    assert str(client._stream_error("plain failure")) == (
        "Gemini stream error: plain failure"
    )
    assert str(client._stream_error(None)) == "Gemini stream error: unknown"


def test_stream_error_truncates_long_messages():
    error = client._stream_error("x" * 500)
    assert len(str(error)) <= 300
    assert str(error).startswith("Gemini stream error: xxx")


def test_merge_chunks_reports_top_level_and_candidate_errors():
    with pytest.raises(RuntimeError, match="top failed"):
        client._merge_gemini_chunks([{"error": {"message": "top failed"}}])
    with pytest.raises(RuntimeError, match="candidate failed"):
        client._merge_gemini_chunks(
            [{"candidates": [{"error": {"message": "candidate failed"}}]}]
        )


def test_merge_chunks_skips_malformed_entries_and_keeps_other_parts():
    chunks = [
        {"candidates": "not-a-list"},
        {"candidates": [None, "bad", {"content": "bad"}]},
        {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            "bad part",
                            {"text": "thought ", "thought": True},
                            {"text": "answer "},
                            {"inlineData": {"mimeType": "image/png", "data": "AA=="}},
                            {"functionCall": {"name": "tool", "args": {}}},
                        ]
                    },
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {"totalTokenCount": 9},
        },
    ]

    merged = client._merge_gemini_chunks(chunks)

    candidate = merged["candidates"][0]
    parts = candidate["content"]["parts"]
    assert parts[0] == {"text": "thought ", "thought": True}
    assert parts[1] == {"text": "answer "}
    assert parts[2] == {"inlineData": {"mimeType": "image/png", "data": "AA=="}}
    assert parts[3] == {"functionCall": {"name": "tool", "args": {}}}
    assert candidate["finishReason"] == "STOP"
    assert merged["usageMetadata"] == {"totalTokenCount": 9}


def test_gemini_payload_stream_skips_blank_and_bad_chunks():
    body = _sse(
        "data: ",
        "data: not-json",
        _event([1, 2]),
        _event({"candidates": [{"content": {"parts": [{"text": "Hi"}]}}]}),
    )
    data = client._gemini_payload(_response(body))
    assert data["candidates"][0]["content"]["parts"] == [{"text": "Hi"}]
    assert data["usageMetadata"] is None


def test_gemini_payload_wraps_a_plain_json_object():
    answer = {
        "candidates": [
            {"content": {"parts": [{"text": "Hi"}]}, "finishReason": "STOP"}
        ],
        "usageMetadata": {"promptTokenCount": 2, "candidatesTokenCount": 1},
    }
    data = client._gemini_payload(_response(answer, "application/json"))
    assert data["candidates"][0]["content"]["parts"] == [{"text": "Hi"}]
    assert data["usageMetadata"] == {"promptTokenCount": 2, "candidatesTokenCount": 1}


def test_gemini_payload_json_array_drops_non_dict_entries():
    answer = [
        {"candidates": [{"content": {"parts": [{"text": "Hi"}]}}]},
        "ignored",
        5,
    ]
    data = client._gemini_payload(_response(answer, "application/json"))
    assert data["candidates"][0]["content"]["parts"] == [{"text": "Hi"}]


def test_gemini_schema_parameters_strips_unsupported_keywords_recursively():
    assert client.gemini_schema_parameters("not-a-dict") == {
        "type": "object",
        "properties": {},
    }
    parameters = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "path": {"type": "string", "additionalProperties": False},
            "items": {
                "type": "array",
                "items": [{"type": "string", "$schema": "x"}, "literal", 4],
            },
        },
        "required": ["path"],
    }
    cleaned = client.gemini_schema_parameters(parameters)
    assert cleaned == {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "items": {"type": "array", "items": [{"type": "string"}, "literal", 4]},
        },
        "required": ["path"],
    }


def _patch_transport(monkeypatch, responses, calls):
    queue = list(responses)

    def fake_post(url, *, params, headers, json, timeout):
        calls.append(
            {
                "url": url,
                "params": params,
                "headers": headers,
                "json": json,
                "timeout": timeout,
            }
        )
        return queue.pop(0)

    monkeypatch.setattr(client, "get_api_key", lambda *_a, **_k: "secret-key")
    monkeypatch.setattr(
        client, "get_base_url", lambda *_a, **_k: "https://gemini.example"
    )
    monkeypatch.setattr(
        client,
        "ensure_secure_model_endpoint",
        lambda url: calls.append({"secured": url}),
    )
    monkeypatch.setattr(client, "provider_post", fake_post)
    monkeypatch.setattr(client.time, "sleep", lambda _seconds: None)


def test_call_gemini_requires_a_key(monkeypatch):
    monkeypatch.setattr(client, "get_api_key", lambda *_a, **_k: "")
    with pytest.raises(RuntimeError, match="No Gemini API key"):
        client._call_gemini_impl([{"role": "user", "content": "hi"}], _settings())


def test_call_gemini_builds_request_with_system_tools_and_thinking(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(
        _sse(
            _event(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": "plan", "thought": True},
                                    {"text": "Hello"},
                                ]
                            },
                            "finishReason": "STOP",
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 4,
                        "candidatesTokenCount": 3,
                        "totalTokenCount": 9,
                        "thoughtsTokenCount": 2,
                    },
                }
            )
        )
    )
    _patch_transport(monkeypatch, [response], calls)

    reply = client._call_gemini_impl(
        [
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ],
        _settings(model="gemini-2.5-flash", thinking_level="high"),
        tools=[
            {
                "name": "read_file",
                "description": "reads",
                "parameters": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"path": {"type": "string"}},
                },
            },
            {"name": "bare"},
        ],
    )

    assert reply.text == "Hello"
    assert reply.reasoning == "plan"
    assert reply.tool_calls is None
    assert reply.signed_parts is None
    assert reply.usage == {
        "input_tokens": 4,
        "output_tokens": 3,
        "total_tokens": 9,
        "reasoning_tokens": 2,
        "finish_reason": "STOP",
    }
    assert calls[0] == {
        "secured": "https://gemini.example/models/gemini-2.5-flash:streamGenerateContent"
    }
    post_call = calls[1]
    assert post_call["url"] == (
        "https://gemini.example/models/gemini-2.5-flash:streamGenerateContent"
    )
    assert post_call["params"] == {"alt": "sse"}
    assert post_call["headers"] == {"x-goog-api-key": "secret-key"}
    payload = post_call["json"]
    assert payload["systemInstruction"] == {"parts": [{"text": "be brief"}]}
    assert payload["contents"] == [
        {"role": "user", "parts": [{"text": "hi"}]},
        {"role": "model", "parts": [{"text": "hello"}]},
    ]
    assert payload["generationConfig"]["thinkingConfig"] == {
        "thinkingBudget": 8192,
        "includeThoughts": True,
    }
    assert payload["tools"] == [
        {
            "functionDeclarations": [
                {
                    "name": "read_file",
                    "description": "reads",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                    },
                },
                {
                    "name": "bare",
                    "description": "",
                    "parameters": {"type": "object", "properties": {}},
                },
            ]
        }
    ]
    assert payload["toolConfig"] == {"functionCallingConfig": {"mode": "AUTO"}}


def test_call_gemini_uses_thinking_level_for_gemini_3(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(
        _sse(_event({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}))
    )
    _patch_transport(monkeypatch, [response], calls)
    client._call_gemini_impl(
        [{"role": "user", "content": "hi"}],
        _settings(model="gemini-3-pro", thinking_level="medium"),
    )
    payload = calls[1]["json"]
    assert payload["generationConfig"]["thinkingConfig"] == {
        "thinkingLevel": "medium",
        "includeThoughts": True,
    }
    assert "systemInstruction" not in payload


def test_call_gemini_skips_thinking_config_for_older_models(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(
        _sse(_event({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}))
    )
    _patch_transport(monkeypatch, [response], calls)
    client._call_gemini_impl(
        [{"role": "user", "content": "hi"}],
        _settings(model="gemini-1.5-pro", thinking_level="low"),
    )
    assert "thinkingConfig" not in calls[1]["json"]["generationConfig"]


def test_call_gemini_retries_rate_limits(monkeypatch):
    calls: list[dict[str, Any]] = []
    limited = _response("")
    limited.status_code = 429
    limited._content = b"{}"
    unavailable = _response("")
    unavailable.status_code = 503
    unavailable._content = b"{}"
    final = _response(
        _sse(_event({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]}))
    )
    _patch_transport(monkeypatch, [limited, unavailable, final], calls)

    reply = client._call_gemini_impl([{"role": "user", "content": "hi"}], _settings())

    assert reply.text == "ok"
    assert len([call for call in calls if "json" in call]) == 3


def test_call_gemini_stops_retrying_after_three_attempts(monkeypatch):
    calls: list[dict[str, Any]] = []
    limited = _response("")
    limited.status_code = 429
    limited._content = b"{}"
    _patch_transport(monkeypatch, [limited, limited, limited], calls)

    with pytest.raises(requests.HTTPError):
        client._call_gemini_impl([{"role": "user", "content": "hi"}], _settings())
    assert len([call for call in calls if "json" in call]) == 3


def test_call_gemini_rejects_redirects(monkeypatch):
    calls: list[dict[str, Any]] = []
    redirect = _response("")
    redirect.status_code = 302
    redirect._content = b"{}"
    _patch_transport(monkeypatch, [redirect], calls)
    with pytest.raises(RuntimeError, match="redirect"):
        client._call_gemini_impl([{"role": "user", "content": "hi"}], _settings())


def test_call_gemini_collects_tool_calls_and_signed_parts(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(
        _sse(
            _event(
                {
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "functionCall": {
                                            "name": "read_file",
                                            "args": {"path": "a.md"},
                                        },
                                        "thoughtSignature": "sig",
                                    },
                                    {"functionCall": "not-a-dict"},
                                    {"functionCall": {"name": "", "args": {}}},
                                    {
                                        "functionCall": {
                                            "name": "no_args",
                                            "args": ["x"],
                                        }
                                    },
                                ]
                            }
                        }
                    ]
                }
            )
        )
    )
    _patch_transport(monkeypatch, [response], calls)

    reply = client._call_gemini_impl([{"role": "user", "content": "hi"}], _settings())

    assert reply.text == ""
    assert [call["name"] for call in reply.tool_calls] == ["read_file", "no_args"]
    assert reply.tool_calls[0]["arguments"] == {"path": "a.md"}
    assert reply.tool_calls[0]["id"].startswith("call_read_file_")
    assert reply.tool_calls[1]["arguments"] == {}
    assert reply.signed_parts is not None
    assert reply.signed_parts[0]["thoughtSignature"] == "sig"


def test_call_gemini_rejects_empty_responses(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(_sse(_event({"candidates": []})))
    _patch_transport(monkeypatch, [response], calls)
    with pytest.raises(ProviderEmptyResponse) as excinfo:
        client._call_gemini_impl([{"role": "user", "content": "hi"}], _settings())
    assert "contained no text" in str(excinfo.value)
    assert excinfo.value.finish_reason == "unknown"


def test_call_gemini_handles_candidate_without_content(monkeypatch):
    calls: list[dict[str, Any]] = []
    response = _response(
        _sse(
            _event(
                {
                    "candidates": [
                        {"content": {}, "finishReason": "SAFETY"},
                    ]
                }
            )
        )
    )
    _patch_transport(monkeypatch, [response], calls)
    with pytest.raises(ProviderEmptyResponse) as excinfo:
        client._call_gemini_impl([{"role": "user", "content": "hi"}], _settings())
    assert excinfo.value.finish_reason == "SAFETY"


def test_provider_class_delegates_to_the_implementation(monkeypatch):
    seen = {}

    def fake_impl(messages, settings, tools):
        seen["args"] = (messages, settings, tools)
        return "reply-object"

    monkeypatch.setattr(client, "_call_gemini_impl", fake_impl)
    provider = client.GeminiProvider(
        [{"role": "user", "content": "hi"}], _settings(), [{"name": "x"}]
    )
    assert provider.complete() == "reply-object"
    assert seen["args"] == (
        [{"role": "user", "content": "hi"}],
        _settings(),
        [{"name": "x"}],
    )
