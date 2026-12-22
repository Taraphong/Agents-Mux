"""Validation, normalization and masking for MCP server configuration.

This module stays free of Flask, logging and settings imports so
``core.settings`` can use it without creating an import cycle.
"""

import hashlib
import ipaddress
import json
import re
from typing import Any
from urllib.parse import urlsplit

from core.boolean import parse_bool

MCP_SECRET_MASK = "••••••••"
MCP_TRANSPORTS = {"stdio", "http"}

SERVER_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
ENV_NAME_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
HEADER_NAME_PATTERN = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]{1,128}$")

MAX_SERVERS = 32
MAX_LABEL_CHARS = 100
MAX_COMMAND_CHARS = 500
MAX_ARGS = 64
MAX_ARG_CHARS = 2000
MAX_ENV = 64
MAX_HEADERS = 32
MAX_SECRET_VALUE_CHARS = 8192
MAX_ALLOWLIST = 200
MAX_TOOL_LIST = 200
MAX_TOOL_DESCRIPTION_CHARS = 2000
MAX_TOOL_SCHEMA_CHARS = 20000
MAX_OUTPUT_BYTES = 100000
MIN_TIMEOUT_SECONDS = 5
MAX_TIMEOUT_SECONDS = 600
DEFAULT_TIMEOUT_SECONDS = 30
# Provider function-calling limits are tightest on OpenAI (64 characters).
MAX_PUBLIC_TOOL_NAME_CHARS = 64


class McpConfigError(ValueError):
    """One server configuration entry is invalid."""


def _clean_text(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    if "\x00" in text:
        raise McpConfigError("MCP configuration must not contain NUL characters")
    return text[:limit]


def _is_loopback_host(host: str) -> bool:
    lowered = host.strip().lower()
    if lowered == "localhost":
        return True
    try:
        return ipaddress.ip_address(lowered).is_loopback
    except ValueError:
        return False


def validate_mcp_url(value: Any) -> str:
    """Validate an MCP HTTP endpoint: HTTPS, or plain HTTP only on loopback."""
    url = _clean_text(value, 2000)
    if not url:
        raise McpConfigError("An HTTP MCP server needs a URL")
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise McpConfigError("The MCP server URL is invalid") from exc
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").strip()
    if scheme not in {"http", "https"} or not host:
        raise McpConfigError("The MCP server URL must be a valid http or https URL")
    if parsed.username or parsed.password:
        raise McpConfigError("Put MCP credentials in headers, not in the URL")
    if scheme == "http" and not _is_loopback_host(host):
        raise McpConfigError(
            "An MCP server URL must use https unless it points at this machine"
        )
    return url


def _normalize_string_map(
    value: Any,
    *,
    key_pattern: re.Pattern[str],
    max_items: int,
    label: str,
    allow_colon: bool = False,
) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise McpConfigError(f"{label} must be an object of names to values")
    cleaned: dict[str, str] = {}
    for raw_name, raw_value in value.items():
        if len(cleaned) >= max_items:
            raise McpConfigError(f"{label} allows at most {max_items} entries")
        name = str(raw_name or "").strip()
        if not key_pattern.fullmatch(name):
            raise McpConfigError(f"Invalid {label} name: {name[:40]}")
        text = str(raw_value if raw_value is not None else "")
        if "\r" in text or "\n" in text or "\x00" in text:
            raise McpConfigError(f"Invalid {label} value for {name}")
        if allow_colon and ":" in name:
            raise McpConfigError(f"Invalid {label} name: {name[:40]}")
        text = text.strip()[:MAX_SECRET_VALUE_CHARS]
        if text:
            cleaned[name] = text
    return cleaned


def _normalize_args(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise McpConfigError("stdio args must be a list of strings")
    if len(value) > MAX_ARGS:
        raise McpConfigError(f"stdio args allow at most {MAX_ARGS} entries")
    args: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise McpConfigError("stdio args must be a list of strings")
        if "\x00" in item or "\r" in item or "\n" in item:
            raise McpConfigError("stdio args must not contain control characters")
        args.append(item[:MAX_ARG_CHARS])
    return args


def _normalize_allowlist(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise McpConfigError("tool_allowlist must be a list of tool names")
    names: list[str] = []
    for item in value:
        name = str(item or "").strip()
        if not name:
            continue
        if "\x00" in name or len(name) > 128:
            raise McpConfigError("Invalid MCP tool name in tool_allowlist")
        if name not in names:
            names.append(name)
        if len(names) >= MAX_ALLOWLIST:
            break
    return names


def normalize_mcp_server(
    server_id: str, value: Any, *, fallback: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Validate and normalize one server entry, raising on bad fields.

    ``fallback`` supplies the previous stored values for masked secrets that the
    settings page sent back unchanged.
    """
    if not isinstance(server_id, str) or not SERVER_ID_PATTERN.fullmatch(server_id):
        raise McpConfigError(
            "MCP server id must use lowercase letters, digits, _ or - (32 characters max)"
        )
    if not isinstance(value, dict):
        raise McpConfigError(f"MCP server {server_id} must be an object")
    transport = str(value.get("transport") or "stdio").strip().lower()
    if transport not in MCP_TRANSPORTS:
        raise McpConfigError(f"MCP server {server_id} has an unknown transport")
    label = _clean_text(value.get("label") or server_id, MAX_LABEL_CHARS)
    previous = fallback if isinstance(fallback, dict) else {}
    command = _clean_text(value.get("command"), MAX_COMMAND_CHARS)
    args = _normalize_args(value.get("args"))
    env = _normalize_string_map(
        value.get("env"),
        key_pattern=ENV_NAME_PATTERN,
        max_items=MAX_ENV,
        label="env",
    )
    url = _clean_text(value.get("url"), 2000)
    headers = _normalize_string_map(
        value.get("headers"),
        key_pattern=HEADER_NAME_PATTERN,
        max_items=MAX_HEADERS,
        label="header",
    )
    if transport == "stdio":
        if not command:
            raise McpConfigError(f"MCP server {server_id} needs a command")
        url = ""
        headers = {}
    else:
        url = validate_mcp_url(url)
        command = ""
        args = []
        env = {}
    # A masked value means "keep the stored secret for this key".
    for field, current in (("env", env), ("headers", headers)):
        previous_map = previous.get(field) if isinstance(previous, dict) else {}
        if not isinstance(previous_map, dict):
            previous_map = {}
        for name, text in list(current.items()):
            if text.startswith("••"):
                stored = previous_map.get(name)
                if isinstance(stored, str) and stored and not stored.startswith("••"):
                    current[name] = stored
                else:
                    current.pop(name, None)
    # Args are positional: a masked argument means "keep the stored argument at
    # that position", so saving the masked settings view does not erase real
    # configured arguments.
    if isinstance(args, list) and isinstance(previous, dict):
        previous_args = previous.get("args")
        if isinstance(previous_args, list):
            for index, text in list(enumerate(args)):
                if text == MCP_SECRET_MASK and index < len(previous_args):
                    args[index] = previous_args[index]
    timeout_raw = value.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    try:
        timeout = int(float(timeout_raw))
    except (TypeError, ValueError, OverflowError):
        timeout = DEFAULT_TIMEOUT_SECONDS
    timeout = max(MIN_TIMEOUT_SECONDS, min(MAX_TIMEOUT_SECONDS, timeout))
    return {
        "label": label,
        "transport": transport,
        "command": command,
        "args": args,
        "env": env,
        "url": url,
        "headers": headers,
        "enabled": parse_bool(value.get("enabled", True), True),
        "tool_allowlist": _normalize_allowlist(value.get("tool_allowlist")),
        "timeout_seconds": timeout,
    }


def validate_mcp_servers(
    value: Any, previous: dict[str, Any] | None = None
) -> dict[str, dict[str, Any]]:
    """Validate a full ``mcp_servers`` map, raising on any invalid server."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise McpConfigError("mcp_servers must be an object of server ids")
    if len(value) > MAX_SERVERS:
        raise McpConfigError(f"mcp_servers allows at most {MAX_SERVERS} servers")
    previous_map = previous if isinstance(previous, dict) else {}
    cleaned: dict[str, dict[str, Any]] = {}
    for server_id, item in value.items():
        fallback = previous_map.get(str(server_id))
        cleaned[str(server_id)] = normalize_mcp_server(
            str(server_id),
            item,
            fallback=fallback if isinstance(fallback, dict) else None,
        )
    return cleaned


def normalize_mcp_servers(value: Any) -> dict[str, dict[str, Any]]:
    """Lenient normalization for loading settings: drop entries that are invalid."""
    if not isinstance(value, dict):
        return {}
    cleaned: dict[str, dict[str, Any]] = {}
    for server_id, item in list(value.items())[:MAX_SERVERS]:
        try:
            cleaned[str(server_id)] = normalize_mcp_server(str(server_id), item)
        except McpConfigError:
            continue
    return cleaned


def masked_mcp_servers(settings: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Return the server map with every secret value masked.

    Env/header values and stdio ``args`` are replaced with the mask placeholder,
    so the masked view (used by ``/api/settings`` and snapshots) never leaks
    configured credentials. Stored values are preserved on save through the
    keep-stored logic in :func:`normalize_mcp_server`.
    """
    servers = normalize_mcp_servers((settings or {}).get("mcp_servers"))
    masked: dict[str, dict[str, Any]] = {}
    for server_id, item in servers.items():
        entry = dict(item)
        entry["args"] = [MCP_SECRET_MASK for _ in (item.get("args") or [])]
        entry["tool_allowlist"] = list(item.get("tool_allowlist") or [])
        entry["env"] = {
            name: MCP_SECRET_MASK for name in (item.get("env") or {}) if name
        }
        entry["headers"] = {
            name: MCP_SECRET_MASK for name in (item.get("headers") or {}) if name
        }
        entry["has_env"] = bool(item.get("env"))
        entry["has_headers"] = bool(item.get("headers"))
        masked[server_id] = entry
    return masked


def mcp_secret_values(settings: dict[str, Any] | None) -> list[str]:
    """Collect every configured MCP env and header value for redaction."""
    values: set[str] = set()
    for item in normalize_mcp_servers((settings or {}).get("mcp_servers")).values():
        for mapping in (item.get("env"), item.get("headers")):
            if isinstance(mapping, dict):
                values.update(
                    value
                    for value in mapping.values()
                    if isinstance(value, str) and value
                )
    return sorted(values)


def mcp_config_hash(server: dict[str, Any]) -> str:
    """Return a stable fingerprint of one server config, including secrets."""
    payload = json.dumps(
        server, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def sanitize_tool_segment(name: str) -> str:
    """Map an external tool name into the characters providers accept."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", str(name or "").strip()).strip("_")
    return cleaned or "tool"


def mcp_public_tool_name(server_id: str, tool_name: str) -> str:
    """Build the public agent tool name for one MCP tool.

    OpenAI caps function names at 64 characters. A name that fits keeps the
    readable ``mcp__server__tool`` shape; one that does not gets a short hash of
    the real pair so two long names cannot collide.
    """
    segment = sanitize_tool_segment(tool_name)
    candidate = f"mcp__{server_id}__{segment}"
    if len(candidate) <= MAX_PUBLIC_TOOL_NAME_CHARS:
        return candidate
    digest = hashlib.sha1(f"{server_id}\0{tool_name}".encode("utf-8")).hexdigest()[:8]
    prefix = candidate[: MAX_PUBLIC_TOOL_NAME_CHARS - 9]
    return f"{prefix}_{digest}"


def mcp_tool_allowlisted(server: dict[str, Any], tool_name: str) -> bool:
    """Whether a tool passes the server's allowlist (empty means all tools)."""
    allowlist = server.get("tool_allowlist") or []
    return not allowlist or tool_name in allowlist


def enabled_mcp_servers(settings: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Return enabled, normalized MCP servers from settings."""
    servers = normalize_mcp_servers((settings or {}).get("mcp_servers"))
    return {key: value for key, value in servers.items() if value.get("enabled", True)}
