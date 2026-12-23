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

# A masked stdio argument carries the index of the stored argument it
# represents, so deleting or reordering other lines cannot restore the wrong
# secret. The prefix (for example "--token=") stays visible.
_ARG_PREFIX_PATTERN = re.compile(
    r"^(?P<prefix>--?[A-Za-z0-9_-]+=|[A-Za-z_][A-Za-z0-9_]*=)"
)
_SECRET_WORD_PARTS = {
    "auth",
    "authorization",
    "cookie",
    "cookies",
    "credential",
    "credentials",
    "header",
    "headers",
    "key",
    "pass",
    "passphrase",
    "passwd",
    "password",
    "secret",
    "secrets",
    "session",
    "token",
}
_NON_SECRET_FLAGS = {"-h", "--help", "-v", "--version", "--verbose"}
_SHORT_SECRET_FLAGS = {"p"}
_SECRET_JOINED_SUFFIXES = (
    "token",
    "secret",
    "password",
    "passwd",
    "passphrase",
    "apikey",
    "accesskey",
    "privatekey",
    "credential",
    "credentials",
    "authorization",
    "cookie",
)
_SECRET_VALUE_PATTERNS = (
    re.compile(r"(?i)^(?:bearer|basic)\s+\S+$"),
    re.compile(r"^(?:sk|pk|rk|glpat)-[A-Za-z0-9_-]{8,}$"),
    re.compile(r"^(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{10,}$"),
    re.compile(r"^github_pat_[A-Za-z0-9_]{10,}$"),
    re.compile(r"^(?:xox[abprs])-[A-Za-z0-9-]{10,}$"),
    re.compile(r"^AIza[0-9A-Za-z_-]{10,}$"),
    re.compile(r"^AKIA[0-9A-Z]{16}$"),
    re.compile(r"^ya29\.[A-Za-z0-9_-]{10,}$"),
    re.compile(r"^[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}$"),
)
_URL_CREDENTIAL_PATTERN = re.compile(r"://[^/\s:@]+:([^/\s@]+)@")
_BEARER_VALUE_PATTERN = re.compile(r"(?i)\b(?:bearer|basic)\s+(\S+)")


def _flag_is_secret(flag: str) -> bool:
    """Whether a CLI flag or KEY name looks like it carries a credential."""
    name = str(flag or "").strip().lstrip("-").lower()
    if not name:
        return False
    if name in _SHORT_SECRET_FLAGS:
        return True
    parts = [part for part in re.split(r"[-_.]+", name) if part]
    if any(part in _SECRET_WORD_PARTS for part in parts):
        return True
    joined = "".join(parts)
    return joined.endswith(_SECRET_JOINED_SUFFIXES)


def _looks_like_secret_value(value: Any) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    if any(pattern.match(text) for pattern in _SECRET_VALUE_PATTERNS):
        return True
    if _URL_CREDENTIAL_PATTERN.search(text):
        return True
    if "=" in text:
        key, _, item = text.partition("=")
        if item.strip() and _flag_is_secret(key):
            return True
    if len(text) >= 24 and re.fullmatch(r"[A-Za-z0-9_+=-]+", text):
        has_lower = any("a" <= char <= "z" for char in text)
        has_upper = any("A" <= char <= "Z" for char in text)
        has_digit = any("0" <= char <= "9" for char in text)
        if sum((has_lower, has_upper, has_digit)) >= 3:
            return True
    return False


def _arg_secret_prefix(arg: str) -> str:
    match = _ARG_PREFIX_PATTERN.match(arg)
    return match.group("prefix") if match else ""


def _is_attached_short_secret(arg: str) -> bool:
    """Whether ``arg`` is a short flag with its value attached (``-pSECRET``)."""
    return (
        len(arg) > 2
        and arg[0] == "-"
        and arg[1] != "-"
        and "=" not in arg
        and _flag_is_secret(arg[:2])
    )


def _arg_secret_indexes(args: list[str]) -> set[int]:
    """Return indexes of stdio args that look like credential values."""
    secret: set[int] = set()
    expect_secret = False
    for index, raw in enumerate(args):
        arg = str(raw)
        if expect_secret:
            expect_secret = False
            # After a secret flag the next argument is its value even when it
            # starts with "-" (for example ``--token -abc123``). Known
            # non-secret switches such as ``--help`` stay flags instead.
            if arg not in _NON_SECRET_FLAGS:
                secret.add(index)
                continue
        if arg.startswith("-"):
            if arg in _NON_SECRET_FLAGS:
                continue
            if _is_attached_short_secret(arg):
                secret.add(index)
                continue
            flag, separator, value = arg.partition("=")
            if _flag_is_secret(flag):
                if separator:
                    if value:
                        secret.add(index)
                else:
                    expect_secret = True
                continue
            if separator and _looks_like_secret_value(value):
                secret.add(index)
            continue
        if _looks_like_secret_value(arg):
            secret.add(index)
    return secret


def _arg_secret_value(arg: str) -> str:
    """Extract the secret part of one classified argument."""
    prefix = _arg_secret_prefix(arg)
    if prefix and len(arg) > len(prefix):
        return arg[len(prefix) :]
    if _is_attached_short_secret(arg):
        return arg[2:]
    return arg


def _arg_secret_values(arg: str) -> set[str]:
    """Collect concrete secret strings from one classified argument."""
    value = _arg_secret_value(arg)
    values: set[str] = set()
    if value:
        values.add(value)
    url_match = _URL_CREDENTIAL_PATTERN.search(value)
    if url_match and url_match.group(1):
        values.add(url_match.group(1))
    bearer_match = _BEARER_VALUE_PATTERN.search(value)
    if bearer_match and bearer_match.group(1):
        values.add(bearer_match.group(1))
    return values


def _mask_arg(arg: str, index: int) -> str:
    return f"{_arg_secret_prefix(arg)}{MCP_SECRET_MASK}#{index}"


def _parse_arg_mask(text: str) -> tuple[str, int] | None:
    """Split ``prefix + mask + #index`` without a backtracking regex."""
    marker = f"{MCP_SECRET_MASK}#"
    at = text.rfind(marker)
    if at < 0:
        return None
    suffix = text[at + len(marker) :]
    if not suffix.isascii() or not suffix.isdigit():
        return None
    return text[:at], int(suffix)


def _restore_masked_args(args: list[str], previous: Any) -> list[str]:
    """Resolve masked args against the stored argument each one names.

    Every stdio argument is masked, so any stored index can be restored. A
    mask that points past the stored list or to a different flag shape is
    rejected instead of silently deleting the argument.
    """
    previous_args = previous.get("args") if isinstance(previous, dict) else None
    if not isinstance(previous_args, list):
        previous_args = []
    restored: list[str] = []
    for text in args:
        parsed = _parse_arg_mask(text)
        if parsed is None:
            restored.append(text)
            continue
        prefix, index = parsed
        if (
            index >= len(previous_args)
            or not isinstance(previous_args[index], str)
            # Keep the mask bound to the original flag shape: moving a mask to
            # a different option must not inject the stored value into it.
            or prefix != _arg_secret_prefix(previous_args[index])
        ):
            raise McpConfigError(
                "A masked MCP argument does not match the saved server; reload settings and try again"
            )
        previous_arg = previous_args[index]
        if prefix:
            restored.append(f"{prefix}{_arg_secret_value(previous_arg)}")
        else:
            restored.append(previous_arg)
    return restored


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
    if command.startswith("••"):
        previous_command = previous.get("command")
        if (
            isinstance(previous_command, str)
            and previous_command
            and not previous_command.startswith("••")
        ):
            command = _clean_text(previous_command, MAX_COMMAND_CHARS)
        else:
            command = ""
    # Args are restored by the index encoded in each mask, so deleting or
    # reordering other lines cannot restore the wrong secret.
    args = _restore_masked_args(args, previous)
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
    """Return the server map with secret values masked.

    Env/header values are always masked. For stdio, every argument and the
    command are masked because a credential can hide in any argv position
    (for example ``--pass value``, ``-pSECRET`` or a positional token). A
    masked argument includes the stored index that :func:`normalize_mcp_server`
    uses to restore the exact value on save.
    """
    servers = normalize_mcp_servers((settings or {}).get("mcp_servers"))
    masked: dict[str, dict[str, Any]] = {}
    for server_id, item in servers.items():
        entry = dict(item)
        if item.get("transport") == "stdio":
            args = [str(value) for value in (item.get("args") or [])]
            entry["args"] = [_mask_arg(arg, index) for index, arg in enumerate(args)]
            command = str(item.get("command") or "")
            entry["command"] = MCP_SECRET_MASK if command else command
        else:
            entry["args"] = []
            entry["command"] = ""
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
    """Collect every configured MCP credential value for redaction.

    Stdio args and the command are included in full because any argv position
    can carry a secret; every configured value is redacted from tool output.
    """
    values: set[str] = set()
    for item in normalize_mcp_servers((settings or {}).get("mcp_servers")).values():
        for mapping in (item.get("env"), item.get("headers")):
            if isinstance(mapping, dict):
                values.update(
                    value
                    for value in mapping.values()
                    if isinstance(value, str) and value
                )
        command = str(item.get("command") or "")
        if command:
            values.update(_arg_secret_values(command))
        for arg in item.get("args") or []:
            values.update(_arg_secret_values(str(arg)))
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
