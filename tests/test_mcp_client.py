"""Stdio and Streamable HTTP MCP clients against local fake servers."""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.mcp.client import HttpMcpClient, StdioMcpClient, child_environment
from core.mcp.protocol import McpError

FAKE_SERVER = str(Path(__file__).with_name("fake_mcp_server.py"))


def stdio_client(mode="normal", timeout=10, env=None):
    return StdioMcpClient(
        {
            "command": sys.executable,
            "args": [FAKE_SERVER, mode],
            "env": env or {},
            "timeout_seconds": timeout,
        }
    )


def test_stdio_handshake_lists_tools_and_calls_one():
    client = stdio_client()
    try:
        client.initialize()
        tools = client.list_tools()
        names = [tool["name"] for tool in tools]
        assert {"echo", "secret_echo", "env_check"} <= set(names)
        result = client.call_tool("echo", {"text": "hi"})
        assert result["content"] == "echo:hi"
    finally:
        client.close()


def test_stdio_pagination_is_followed_and_capped():
    client = stdio_client("paged")
    try:
        client.initialize()
        names = [tool["name"] for tool in client.list_tools()]
        assert "second_page" in names
        assert "echo" in names
    finally:
        client.close()


def test_stdio_bad_schema_tool_is_skipped():
    client = stdio_client("bad-schema")
    try:
        client.initialize()
        names = [tool["name"] for tool in client.list_tools()]
        assert "broken" not in names
    finally:
        client.close()


def test_stdio_timeout_kills_the_child_and_reports_timeout():
    client = stdio_client("no-response", timeout=0.4)
    try:
        with pytest.raises(McpError) as caught:
            client.initialize()
        assert caught.value.category == "timeout"
    finally:
        client.close()


def test_stdio_crash_reports_protocol_error():
    client = stdio_client("crash-on-start")
    with pytest.raises(McpError) as caught:
        client.initialize()
    assert caught.value.category == "protocol"
    client.close()


def test_stdio_child_environment_never_inherits_app_secrets(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    monkeypatch.setenv("SAFE_TEST_VALUE", "x")
    env = child_environment({"ECHO_TOKEN": "configured"})
    assert "OPENAI_API_KEY" not in env
    assert "SAFE_TEST_VALUE" not in env
    assert env["ECHO_TOKEN"] == "configured"


def test_stdio_env_check_tool_sees_no_leaked_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    client = stdio_client()
    try:
        client.initialize()
        result = client.call_tool("env_check", {})
        assert result["content"] == "leaked=False"
    finally:
        client.close()


class FakeHttpHandler(BaseHTTPRequestHandler):
    session_seen = []
    server_version = "FakeMCP/1"

    def log_message(self, format, *args):
        return

    def _send(
        self, status, payload=None, headers=None, content_type="application/json"
    ):
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_DELETE(self):
        self.session_seen.append(self.headers.get("Mcp-Session-Id"))
        self._send(204)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/redirect":
            self._send(302, headers={"Location": "https://other.example/mcp"})
            return
        if self.path == "/auth":
            self._send(401, {"error": "unauthorized"})
            return
        if self.path == "/limit":
            self._send(429, {"error": "slow down"})
            return
        if self.path == "/bad-type":
            body = b"<html>not json</html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/huge":
            body = b"x" * 200000
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        method = payload.get("method")
        request_id = payload.get("id")
        if method == "initialize":
            self._send(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"protocolVersion": "2025-03-26"},
                },
                headers={"Mcp-Session-Id": "sess-123"},
            )
            return
        if method == "notifications/initialized":
            self._send(202)
            return
        if method == "tools/list":
            FakeHttpHandler.session_seen.append(self.headers.get("Mcp-Session-Id"))
            tools = {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echo",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
                ]
            }
            if self.path == "/sse":
                line = json.dumps({"jsonrpc": "2.0", "id": request_id, "result": tools})
                body = f"data: {line}\n\n".encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self._send(200, {"jsonrpc": "2.0", "id": request_id, "result": tools})
            return
        if method == "tools/call":
            self._send(
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"content": [{"type": "text", "text": "ok"}]},
                },
            )
            return
        self._send(
            200,
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": "no"},
            },
        )


@pytest.fixture()
def http_server_url():
    FakeHttpHandler.session_seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeHttpHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_http_client_handshakes_and_keeps_the_session_header(http_server_url):
    client = HttpMcpClient(
        {
            "url": f"{http_server_url}/mcp",
            "headers": {"Authorization": "Bearer x"},
            "timeout_seconds": 5,
        }
    )
    client.initialize()
    assert client.session_id == "sess-123"
    tools = client.list_tools()
    assert [tool["name"] for tool in tools] == ["echo"]
    assert "sess-123" in FakeHttpHandler.session_seen
    result = client.call_tool("echo", {"text": "hi"})
    assert result["content"] == "ok"
    client.close()


def test_http_client_reads_sse_responses(http_server_url):
    client = HttpMcpClient({"url": f"{http_server_url}/sse", "timeout_seconds": 5})
    client.initialize()
    assert [tool["name"] for tool in client.list_tools()] == ["echo"]
    client.close()


def test_http_client_refuses_redirects(http_server_url):
    client = HttpMcpClient({"url": f"{http_server_url}/redirect", "timeout_seconds": 5})
    with pytest.raises(McpError) as caught:
        client.initialize()
    assert caught.value.category == "protocol"
    assert "redirect" in caught.value.message.lower()


def test_http_client_classifies_auth_rate_limit_and_bad_body(http_server_url):
    for path, category in (
        ("/auth", "auth"),
        ("/limit", "rate_limit"),
        ("/bad-type", "protocol"),
    ):
        client = HttpMcpClient(
            {"url": f"{http_server_url}{path}", "timeout_seconds": 5}
        )
        with pytest.raises(McpError) as caught:
            client.initialize()
        assert caught.value.category == category


def test_stdio_write_converts_json_type_error_to_protocol_error():
    client = StdioMcpClient({"command": "python3", "args": [], "timeout_seconds": 5})
    client._process = SimpleNamespace(stdin=SimpleNamespace())
    try:
        with pytest.raises(McpError) as caught:
            # ``object()`` is not JSON serializable: json.dumps raises TypeError.
            client._write({"unserializable": object()})
        assert caught.value.category == "protocol"
    finally:
        client._process = None


def test_http_client_caps_response_body_size(http_server_url):
    client = HttpMcpClient({"url": f"{http_server_url}/huge", "timeout_seconds": 5})
    try:
        with pytest.raises(McpError) as caught:
            client.initialize()
        assert caught.value.category == "protocol"
        assert "too large" in caught.value.message
    finally:
        client.close()
