"""Edge cases for MCP configuration masking/validation and JSON-RPC normalization."""

import pytest

from core.mcp import config, protocol


def test_mcp_flag_and_secret_value_classification():
    assert config._flag_is_secret("") is False
    assert config._flag_is_secret("--token") is True
    assert config._flag_is_secret("-p") is True
    assert config._flag_is_secret("--help") is False
    assert config._flag_is_secret("myToken") is True

    assert config._looks_like_secret_value("") is False
    assert config._looks_like_secret_value("Bearer abc") is True
    assert config._looks_like_secret_value("https://user:pass@example.test") is True
    assert config._looks_like_secret_value("token=abc") is True
    assert config._looks_like_secret_value("short") is False
    assert config._looks_like_secret_value("Abcdefghijklmno1234567890") is True
    assert config._looks_like_secret_value("abcdefghijklmno1234567890") is False


def test_mcp_arg_secret_indexes_and_extraction():
    args = [
        "--token=abc",
        "--token=",
        "--token",
        "--help",
        "-pSECRET",
        "--foo=sk-abcdefgh123",
        "Abcdefghijklmno1234567890",
        "plain",
    ]
    indexes = config._arg_secret_indexes(args)
    assert indexes == {0, 4, 5, 6}

    assert config._arg_secret_value("--token=abc") == "abc"
    assert config._arg_secret_value("-pSECRET") == "SECRET"
    assert config._arg_secret_value("plain") == "plain"

    values = config._arg_secret_values("https://user:pass@example.test Bearer abc123")
    assert {"https://user:pass@example.test Bearer abc123", "pass", "abc123"} <= values


def test_mcp_arg_mask_restore_and_parse():
    assert config._parse_arg_mask("plain") is None
    assert config._parse_arg_mask("x••••••••#not") is None
    assert config._parse_arg_mask("--token=••••••••#3") == ("--token=", 3)

    restored = config._restore_masked_args(
        ["--token=••••••••#0", "plain"], {"args": ["--token=real", "x"]}
    )
    assert restored == ["--token=real", "plain"]
    with pytest.raises(config.McpConfigError, match="does not match"):
        config._restore_masked_args(["--other=••••••••#0"], {"args": ["--token=real"]})
    with pytest.raises(config.McpConfigError, match="does not match"):
        config._restore_masked_args(["••••••••#5"], {"args": ["--token=real"]})
    assert config._restore_masked_args(["plain"], "not a dict") == ["plain"]


def test_mcp_url_clean_text_and_collection_validation(monkeypatch):
    with pytest.raises(config.McpConfigError, match="NUL"):
        config._clean_text("bad\x00value", 10)
    with pytest.raises(config.McpConfigError, match="URL is invalid"):
        config.validate_mcp_url("http://[broken")
    with pytest.raises(config.McpConfigError, match="https"):
        config.validate_mcp_url("http://example.test/mcp")
    with pytest.raises(config.McpConfigError, match="credentials in headers"):
        config.validate_mcp_url("https://user:pass@example.test/mcp")
    assert config.validate_mcp_url("https://example.test/mcp") == (
        "https://example.test/mcp"
    )
    assert config.validate_mcp_url("http://localhost:3000/mcp") == (
        "http://localhost:3000/mcp"
    )
    assert config.validate_mcp_url("http://127.0.0.1:3000/mcp") == (
        "http://127.0.0.1:3000/mcp"
    )

    with pytest.raises(config.McpConfigError, match="must be an object"):
        config._normalize_string_map(
            [],
            key_pattern=config.ENV_NAME_PATTERN,
            max_items=2,
            label="env",
        )
    monkeypatch.setattr(config, "MAX_ENV", 1)
    with pytest.raises(config.McpConfigError, match="at most 1"):
        config._normalize_string_map(
            {"A": "1", "B": "2"},
            key_pattern=config.ENV_NAME_PATTERN,
            max_items=config.MAX_ENV,
            label="env",
        )
    with pytest.raises(config.McpConfigError, match="Invalid env name"):
        config._normalize_string_map(
            {"bad name": "1"},
            key_pattern=config.ENV_NAME_PATTERN,
            max_items=2,
            label="env",
        )
    with pytest.raises(config.McpConfigError, match="Invalid env value"):
        config._normalize_string_map(
            {"A": "line1\nline2"},
            key_pattern=config.ENV_NAME_PATTERN,
            max_items=2,
            label="env",
        )
    with pytest.raises(config.McpConfigError, match="Invalid header name"):
        config._normalize_string_map(
            {"X-Test:": "v"},
            key_pattern=config.HEADER_NAME_PATTERN,
            max_items=2,
            label="header",
            allow_colon=True,
        )

    with pytest.raises(config.McpConfigError, match="list of strings"):
        config._normalize_args("not-a-list")
    monkeypatch.setattr(config, "MAX_ARGS", 1)
    with pytest.raises(config.McpConfigError, match="at most 1"):
        config._normalize_args(["a", "b"])
    with pytest.raises(config.McpConfigError, match="list of strings"):
        config._normalize_args([1])
    with pytest.raises(config.McpConfigError, match="control characters"):
        config._normalize_args(["a\x00b"])
    monkeypatch.setattr(config, "MAX_ARGS", 64)

    with pytest.raises(config.McpConfigError, match="tool_allowlist must be a list"):
        config._normalize_allowlist("not-a-list")
    with pytest.raises(config.McpConfigError, match="Invalid MCP tool name"):
        config._normalize_allowlist(["bad\x00name"])
    monkeypatch.setattr(config, "MAX_ALLOWLIST", 1)
    assert config._normalize_allowlist(["", "one", "two"]) == ["one"]
    monkeypatch.setattr(config, "MAX_ALLOWLIST", 200)


def test_mcp_normalize_server_masking_and_validate_map(monkeypatch):
    with pytest.raises(config.McpConfigError, match="lowercase letters"):
        config.normalize_mcp_server("BAD ID", {})
    with pytest.raises(config.McpConfigError, match="must be an object"):
        config.normalize_mcp_server("srv", "x")
    with pytest.raises(config.McpConfigError, match="unknown transport"):
        config.normalize_mcp_server("srv", {"transport": "ws"})
    with pytest.raises(config.McpConfigError, match="needs a command"):
        config.normalize_mcp_server("srv", {"transport": "stdio"})

    previous = {
        "transport": "stdio",
        "command": "real-command",
        "args": ["--token=real", "plain"],
        "env": {"SECRET": "real-secret"},
        "headers": {"Authorization": "Bearer real"},
    }
    server = config.normalize_mcp_server(
        "srv",
        {
            "transport": "stdio",
            "command": "••••",
            "args": ["--token=••••••••#0", "plain"],
            "env": {"SECRET": "••••••••", "MISSING": "••••••••"},
            "headers": {"Authorization": "••••••••"},
            "timeout_seconds": "bad",
        },
        fallback=previous,
    )
    assert server["command"] == "real-command"
    assert server["args"] == ["--token=real", "plain"]
    assert server["env"] == {"SECRET": "real-secret"}
    assert server["timeout_seconds"] == config.DEFAULT_TIMEOUT_SECONDS

    cleared = config.normalize_mcp_server(
        "srv",
        {"command": "••••", "args": [], "env": {"A": "••••"}},
        fallback={},
    )
    assert cleared["command"] == ""
    assert cleared["env"] == {}

    clamped = config.normalize_mcp_server(
        "http-srv",
        {
            "transport": "http",
            "url": "https://example.test/mcp",
            "headers": {"Authorization": "••••••••"},
            "timeout_seconds": 9999,
        },
        fallback=previous,
    )
    assert clamped["transport"] == "http"
    assert clamped["headers"] == {"Authorization": "Bearer real"}
    assert clamped["timeout_seconds"] == config.MAX_TIMEOUT_SECONDS

    assert config.validate_mcp_servers(None) == {}
    with pytest.raises(config.McpConfigError, match="mcp_servers must be an object"):
        config.validate_mcp_servers([])
    monkeypatch.setattr(config, "MAX_SERVERS", 1)
    with pytest.raises(config.McpConfigError, match="at most 1"):
        config.validate_mcp_servers({"a": {}, "b": {}})
    monkeypatch.setattr(config, "MAX_SERVERS", 32)
    assert config.normalize_mcp_servers("bad") == {}
    assert config.normalize_mcp_servers({"bad id": {}}) == {}


def test_protocol_envelopes_schema_and_errors(monkeypatch):
    assert protocol.jsonrpc_request(1, "ping") == {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "ping",
    }
    assert protocol.jsonrpc_request(1, "ping", {"a": 1})["params"] == {"a": 1}
    assert protocol.jsonrpc_notification("notify", {"x": 1})["params"] == {"x": 1}
    assert protocol.parse_jsonrpc_message(b'{"id": 1}') == {"id": 1}
    assert protocol.parse_jsonrpc_message("  ") is None
    assert protocol.parse_jsonrpc_message("{bad") is None
    assert protocol.parse_jsonrpc_message([1, 2]) is None
    parsed = {"id": 2}
    assert protocol.parse_jsonrpc_message(parsed) is parsed

    assert protocol.response_error({"result": 1}) is None
    string_error = protocol.response_error({"error": "boom"})
    assert string_error.category == "protocol"
    assert string_error.message == "boom"
    assert protocol.response_error({"error": "Unauthorized"}).category == "auth"
    assert protocol.response_error(
        {"error": {"code": 429, "message": "slow"}}
    ).category == ("rate_limit")

    assert protocol.normalize_tool_schema("bad") is None
    assert protocol.normalize_tool_schema({"name": ""}) is None
    schema = protocol.normalize_tool_schema(
        {"name": "tool", "description": "  hi   there  ", "inputSchema": {}}
    )
    assert schema["description"] == "hi there"
    assert schema["inputSchema"] == {"type": "object", "properties": {}}
    assert (
        protocol.normalize_tool_schema(
            {"name": "tool", "inputSchema": {"type": "string"}}
        )
        is None
    )
    assert (
        protocol.normalize_tool_schema(
            {"name": "tool", "inputSchema": {"type": "object", "properties": []}}
        )["inputSchema"]["properties"]
        == {}
    )
    assert (
        protocol.normalize_tool_schema(
            {"name": "tool", "inputSchema": {"type": "object", "bad": object()}}
        )
        is None
    )
    monkeypatch.setattr(protocol, "MAX_TOOL_SCHEMA_CHARS", 5)
    assert (
        protocol.normalize_tool_schema(
            {
                "name": "tool",
                "inputSchema": {
                    "type": "object",
                    "properties": {"a": {"type": "string"}},
                },
            }
        )
        is None
    )
    monkeypatch.setattr(protocol, "MAX_TOOL_SCHEMA_CHARS", 20000)

    assert protocol.truncate_text("") == ("", False)


def test_protocol_tool_result_and_sse():
    with pytest.raises(protocol.McpError):
        protocol.normalize_tool_result([])

    result = protocol.normalize_tool_result(
        {
            "isError": True,
            "content": [
                "junk",
                {"type": "text", "text": "hello"},
                {"type": "image"},
                {"type": "audio", "mimeType": "audio/wav"},
                {"type": "resource", "resource": {"text": "doc"}},
                {"type": "resource", "resource": {}},
                {"type": "custom"},
            ],
        }
    )
    assert result["ok"] is False
    assert result["is_error"] is True
    assert "[image: image]" in result["content"]
    assert "[audio: audio/wav]" in result["content"]
    assert "doc" in result["content"]
    assert "[resource]" in result["content"]
    assert "[custom]" in result["content"]

    structured = protocol.normalize_tool_result({"structuredContent": {"a": 1}})
    assert structured["content"] == '{"a": 1}'

    class Unserializable:
        def __str__(self):
            return "value"

    fallback = protocol.normalize_tool_result(
        {"structuredContent": {"bad": Unserializable()}}
    )
    assert "Unserializable" in fallback["content"]

    sse = (
        ": comment\n"
        "data: {bad}\n\n"
        'data: {"jsonrpc": "2.0", "id": 2, "result": {"ok": true}}\n\n'
        'data: {"jsonrpc": "2.0", "result": {"fallback": true}}'
    )
    matched = protocol.extract_sse_response(sse, request_id=1)
    assert matched["result"] == {"fallback": True}

    tail = 'data:{"jsonrpc":"2.0","id":5,"result":{}}\n'
    assert protocol.extract_sse_response(tail, request_id=5)["id"] == 5
    with pytest.raises(protocol.McpError, match="no readable SSE response"):
        protocol.extract_sse_response("data: {bad}\n\n", request_id=1)
