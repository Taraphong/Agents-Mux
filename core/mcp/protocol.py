"""JSON-RPC 2.0 envelopes and MCP result normalization.

Every external payload is treated as untrusted: schemas are validated and
capped, tool output is bounded, and errors carry a category with a short safe
message instead of raw response bodies that may echo credentials.
"""

import json
from typing import Any

from core.mcp.config import (
    MAX_OUTPUT_BYTES,
    MAX_TOOL_DESCRIPTION_CHARS,
    MAX_TOOL_SCHEMA_CHARS,
)

MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_CLIENT_NAME = "ai-web"
MCP_CLIENT_VERSION = "1.0"

ERROR_CATEGORIES = {
    "config",
    "disabled",
    "protocol",
    "timeout",
    "auth",
    "tool_error",
    "rate_limit",
}


class McpError(RuntimeError):
    """One MCP failure with a category that is safe to log and show."""

    def __init__(self, category: str, message: str):
        super().__init__(message)
        self.category = category if category in ERROR_CATEGORIES else "protocol"
        self.message = message[:300]


def jsonrpc_request(request_id: int, method: str, params: dict[str, Any] | None = None):
    """Build one JSON-RPC 2.0 request envelope."""
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        payload["params"] = params
    return payload


def jsonrpc_notification(method: str, params: dict[str, Any] | None = None):
    """Build one JSON-RPC 2.0 notification envelope (no id, no response)."""
    payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        payload["params"] = params
    return payload


def parse_jsonrpc_message(raw: Any) -> dict[str, Any] | None:
    """Parse one JSON-RPC message from text or a decoded object."""
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            raw = json.loads(text)
        except (ValueError, TypeError):
            return None
    if not isinstance(raw, dict):
        return None
    return raw


def response_error(message: dict[str, Any]) -> McpError | None:
    """Turn a JSON-RPC error response into a categorized McpError."""
    error = message.get("error")
    if error is None:
        return None
    if isinstance(error, dict):
        code = error.get("code")
        detail = str(error.get("message") or "").strip()[:200]
    else:
        code = None
        detail = str(error)[:200]
    if code in {401, 403} or "unauthorized" in detail.lower():
        category = "auth"
    elif code == 429 or "rate limit" in detail.lower():
        category = "rate_limit"
    else:
        category = "protocol"
    return McpError(category, detail or "MCP server error")


def initialize_params() -> dict[str, Any]:
    """Return the params for the MCP initialize request."""
    return {
        "protocolVersion": MCP_PROTOCOL_VERSION,
        "capabilities": {},
        "clientInfo": {"name": MCP_CLIENT_NAME, "version": MCP_CLIENT_VERSION},
    }


def normalize_tool_schema(tool: Any) -> dict[str, Any] | None:
    """Validate and cap one server tool declaration; None when unusable."""
    if not isinstance(tool, dict):
        return None
    name = str(tool.get("name") or "").strip()
    if not name or len(name) > 128 or "\x00" in name:
        return None
    description = " ".join(str(tool.get("description") or "").split())
    description = description[:MAX_TOOL_DESCRIPTION_CHARS]
    schema = tool.get("inputSchema")
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}}
    # The schema must serialize within its cap and stay a JSON object schema.
    try:
        encoded = json.dumps(schema, ensure_ascii=False)
    except (TypeError, ValueError):
        return None
    if len(encoded) > MAX_TOOL_SCHEMA_CHARS:
        return None
    if schema.get("type") not in {None, "object"}:
        return None
    normalized_schema = dict(schema)
    normalized_schema.setdefault("type", "object")
    normalized_schema.setdefault("properties", {})
    if not isinstance(normalized_schema.get("properties"), dict):
        normalized_schema["properties"] = {}
    return {"name": name, "description": description, "inputSchema": normalized_schema}


def normalize_tools_list(result: Any) -> list[dict[str, Any]]:
    """Validate a ``tools/list`` result into normalized tool declarations."""
    if not isinstance(result, dict):
        raise McpError("protocol", "MCP tools/list result is not an object")
    tools = result.get("tools")
    if not isinstance(tools, list):
        raise McpError("protocol", "MCP tools/list result has no tools list")
    normalized: list[dict[str, Any]] = []
    for item in tools:
        schema = normalize_tool_schema(item)
        if schema is not None:
            normalized.append(schema)
    return normalized


def truncate_text(text: str, limit: int = MAX_OUTPUT_BYTES) -> tuple[str, bool]:
    """Keep at most *limit* UTF-8 bytes, appending a marker when cut."""
    if not text:
        return "", False
    data = text.encode("utf-8", errors="replace")
    if len(data) <= limit:
        return text, False
    marker = "\n… (MCP output truncated)\n"
    keep = max(0, limit - len(marker.encode("utf-8")))
    return data[:keep].decode("utf-8", errors="replace") + marker, True


def normalize_tool_result(result: Any) -> dict[str, Any]:
    """Flatten an MCP ``tools/call`` result into bounded text.

    Text content parts are joined in order. Other content types are named so
    the model knows something non-text was returned instead of seeing raw
    binary data, and ``structuredContent`` is used when no content parts exist.
    """
    if not isinstance(result, dict):
        raise McpError("protocol", "MCP tools/call result is not an object")
    is_error = bool(result.get("isError"))
    chunks: list[str] = []
    content = result.get("content")
    if isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                continue
            kind = str(part.get("type") or "").strip()
            if kind == "text" and isinstance(part.get("text"), str):
                chunks.append(part["text"])
            elif kind in {"image", "audio"}:
                mime = str(part.get("mimeType") or kind)
                chunks.append(f"[{kind}: {mime}]")
            elif kind == "resource":
                resource = part.get("resource")
                if isinstance(resource, dict) and isinstance(resource.get("text"), str):
                    chunks.append(resource["text"])
                else:
                    chunks.append("[resource]")
            elif kind:
                chunks.append(f"[{kind}]")
    if not chunks and "structuredContent" in result:
        try:
            chunks.append(json.dumps(result["structuredContent"], ensure_ascii=False))
        except (TypeError, ValueError):
            chunks.append(str(result["structuredContent"]))
    text = "\n".join(chunks)
    text, truncated = truncate_text(text)
    return {
        "ok": not is_error,
        "is_error": is_error,
        "content": text,
        "truncated": truncated,
    }


def extract_sse_response(text: str, request_id: int | None = None) -> dict[str, Any]:
    """Read one JSON-RPC answer from a Streamable HTTP SSE body."""
    events: list[str] = []
    buffer: list[str] = []
    for raw_line in str(text or "").splitlines():
        line = raw_line.rstrip("\r")
        if not line:
            if buffer:
                events.append("\n".join(buffer))
                buffer = []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            value = line[5:]
            if value.startswith(" "):
                value = value[1:]
            buffer.append(value)
    if buffer:
        events.append("\n".join(buffer))
    fallback: dict[str, Any] | None = None
    for event in events:
        parsed = parse_jsonrpc_message(event)
        if parsed is None:
            continue
        if request_id is not None and parsed.get("id") == request_id:
            return parsed
        if "result" in parsed or "error" in parsed:
            fallback = parsed
    if fallback is not None:
        return fallback
    raise McpError("protocol", "MCP server sent no readable SSE response")
