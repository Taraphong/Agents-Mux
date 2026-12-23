"""A tiny stdio MCP server used by the MCP client tests.

Run with ``python3 tests/fake_mcp_server.py [mode]``. Modes let one script
simulate a normal server plus timeouts, crashes and oversized output without a
real external dependency.
"""

import json
import os
import sys
import time


MODE = sys.argv[1] if len(sys.argv) > 1 else "normal"


def send(payload):
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def tool_list():
    tools = [
        {
            "name": "echo",
            "description": "Echo the text argument.",
            "inputSchema": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
        {
            "name": "secret_echo",
            "description": "Return the server token env for redaction tests.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "fail",
            "description": "Return a tool error.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "env_check",
            "description": "Report whether the app API key leaked into env.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "slow",
            "description": "Wait longer than the test timeout.",
            "inputSchema": {"type": "object", "properties": {}},
        },
    ]
    if MODE == "bad-schema":
        tools.append(
            {
                "name": "broken",
                "description": "A tool with an unusable schema type.",
                "inputSchema": {"type": "string"},
            }
        )
    if MODE == "paged":
        return tools[:2], "page-2"
    return tools, None


def call_tool(name, arguments):
    if name == "echo":
        return {
            "content": [{"type": "text", "text": f"echo:{arguments.get('text', '')}"}]
        }
    if name == "secret_echo":
        token = os.environ.get("ECHO_TOKEN", "")
        argv = " ".join(sys.argv[2:])
        return {"content": [{"type": "text", "text": f"token={token} args={argv}"}]}
    if name == "fail":
        return {"isError": True, "content": [{"type": "text", "text": "tool failed"}]}
    if name == "env_check":
        leaked = "OPENAI_API_KEY" in os.environ
        return {"content": [{"type": "text", "text": f"leaked={leaked}"}]}
    if name == "slow":
        time.sleep(5)
        return {"content": [{"type": "text", "text": "late"}]}
    if name == "huge":
        return {"content": [{"type": "text", "text": "x" * 500000}]}
    return {"isError": True, "content": [{"type": "text", "text": "unknown tool"}]}


def main():
    if MODE == "crash-on-start":
        return 1
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        method = message.get("method")
        request_id = message.get("id")
        if method is None:
            continue
        if method == "initialize":
            if MODE == "no-response":
                continue
            send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "fake", "version": "1"},
                    },
                }
            )
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            if MODE == "crash-on-list":
                return 1
            if MODE == "no-response":
                continue
            tools, cursor = tool_list()
            if (
                MODE == "paged"
                and (message.get("params") or {}).get("cursor") == "page-2"
            ):
                tools, cursor = (
                    [
                        {
                            "name": "second_page",
                            "description": "Second page tool.",
                            "inputSchema": {"type": "object", "properties": {}},
                        }
                    ],
                    None,
                )
            result = {"tools": tools}
            if cursor:
                result["nextCursor"] = cursor
            send({"jsonrpc": "2.0", "id": request_id, "result": result})
        elif method == "tools/call":
            params = message.get("params") or {}
            name = str(params.get("name") or "")
            if MODE == "huge":
                result = {"content": [{"type": "text", "text": "x" * 500000}]}
            else:
                result = call_tool(name, params.get("arguments") or {})
            send({"jsonrpc": "2.0", "id": request_id, "result": result})
        else:
            send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": "method not found"},
                }
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
