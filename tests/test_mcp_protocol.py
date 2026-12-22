"""JSON-RPC envelopes, schema caps, output normalization and SSE parsing."""

import json

import pytest

from core.mcp.config import MAX_OUTPUT_BYTES, MAX_TOOL_SCHEMA_CHARS
from core.mcp.protocol import (
    McpError,
    extract_sse_response,
    jsonrpc_notification,
    jsonrpc_request,
    normalize_tool_result,
    normalize_tool_schema,
    normalize_tools_list,
    parse_jsonrpc_message,
    response_error,
)


def test_request_and_notification_envelopes():
    assert jsonrpc_request(1, "tools/list", {}) == {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/list",
        "params": {},
    }
    assert jsonrpc_notification("notifications/initialized") == {
        "jsonrpc": "2.0",
        "method": "notifications/initialized",
    }


def test_parse_ignores_bad_json_and_keeps_objects():
    assert parse_jsonrpc_message("not json") is None
    assert parse_jsonrpc_message("[]") is None
    assert parse_jsonrpc_message('{"jsonrpc":"2.0","id":1}')["id"] == 1
    assert parse_jsonrpc_message(b'{"id":2}')["id"] == 2


def test_error_responses_map_to_categories():
    assert response_error({"jsonrpc": "2.0", "id": 1, "result": {}}) is None
    auth = response_error({"error": {"code": 403, "message": "no"}})
    assert isinstance(auth, McpError) and auth.category == "auth"
    limited = response_error({"error": {"code": 429, "message": "slow down"}})
    assert limited is not None and limited.category == "rate_limit"
    other = response_error({"error": {"code": -32601, "message": "missing"}})
    assert other is not None and other.category == "protocol"


def test_valid_tool_schema_is_kept_and_defaults_fill_in():
    schema = normalize_tool_schema(
        {"name": "echo", "description": "  Echo   text ", "inputSchema": {}}
    )
    assert schema is not None
    assert schema["description"] == "Echo text"
    assert schema["inputSchema"] == {"type": "object", "properties": {}}
    assert normalize_tool_schema({"name": ""}) is None
    assert normalize_tool_schema("nope") is None


def test_invalid_or_oversized_tool_schemas_are_rejected():
    assert (
        normalize_tool_schema({"name": "bad", "inputSchema": {"type": "string"}})
        is None
    )
    huge = {
        "type": "object",
        "properties": {"x": {"description": "a" * MAX_TOOL_SCHEMA_CHARS}},
    }
    assert normalize_tool_schema({"name": "huge", "inputSchema": huge}) is None
    tools = normalize_tools_list(
        {
            "tools": [
                {"name": "ok", "inputSchema": {"type": "object", "properties": {}}},
                {"name": "bad", "inputSchema": {"type": "string"}},
            ]
        }
    )
    assert [tool["name"] for tool in tools] == ["ok"]


def test_tools_list_requires_a_tools_array():
    with pytest.raises(McpError):
        normalize_tools_list({"nope": []})
    with pytest.raises(McpError):
        normalize_tools_list([])


def test_tool_result_joins_text_and_names_other_content():
    result = normalize_tool_result(
        {
            "content": [
                {"type": "text", "text": "hello"},
                {"type": "image", "mimeType": "image/png"},
                {"type": "text", "text": "world"},
            ]
        }
    )
    assert result["ok"] is True
    assert result["content"] == "hello\n[image: image/png]\nworld"


def test_tool_result_error_flag_and_structured_content():
    error = normalize_tool_result(
        {"isError": True, "content": [{"type": "text", "text": "no"}]}
    )
    assert error["ok"] is False and error["is_error"] is True
    structured = normalize_tool_result({"structuredContent": {"answer": 42}})
    assert json.loads(structured["content"]) == {"answer": 42}


def test_large_tool_output_is_truncated_with_a_marker():
    result = normalize_tool_result(
        {"content": [{"type": "text", "text": "x" * (MAX_OUTPUT_BYTES * 2)}]}
    )
    assert result["truncated"] is True
    assert len(result["content"].encode("utf-8")) <= MAX_OUTPUT_BYTES + 100
    assert "truncated" in result["content"]


def test_sse_extracts_matching_response_and_ignores_other_events():
    body = (
        "event: message\n"
        'data: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n'
        "\n"
        'data: {"jsonrpc":"2.0","id": 7, "result": {"tools": []}}\n'
        "\n"
    )
    message = extract_sse_response(body, 7)
    assert message["result"] == {"tools": []}
    with pytest.raises(McpError):
        extract_sse_response(": comment only\n\n", 7)
