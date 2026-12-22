"""Settings storage, provider metadata and the secret list.

Settings are one JSON file, written atomically. A save also drops the model-id
cache, which has its own module so this one stays free of the provider layer.
"""

import json
import os
import re
import threading
import uuid
from copy import deepcopy
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from core.boolean import parse_bool
from core.config import (
    AGENT_TOOL_TIMEOUT_MAX,
    AGENT_TOOL_TIMEOUT_MIN,
    AGENT_TOOL_TIMEOUT_SECONDS,
    DEFAULT_MEMORY_SETTINGS,
    SENSITIVE_ENV_PARTS,
    SETTINGS_FILE,
    SETTINGS_KEY_FILE,
)
from core.mcp.config import mcp_secret_values, normalize_mcp_servers
from core.model_cache import forget_model_names
from core.provider_catalog import PROVIDERS

# Idle auto-update check: the server looks for a new version only after the app
# has sat unused for this many minutes, and never installs without the user.
DEFAULT_UPDATE_SETTINGS = {"auto_check": True, "idle_minutes": 30}

DEFAULT_SETTINGS = {
    "memory": DEFAULT_MEMORY_SETTINGS.copy(),
    "update": DEFAULT_UPDATE_SETTINGS.copy(),
    "agent_name": "Mux",
    "agent_role": "A versatile AI assistant",
    "response_language": "auto",
    "response_style": "Friendly, concise, and clear",
    "use_markdown": True,
    "ask_clarifying_questions": True,
    "provider": os.getenv("AI_PROVIDER", "openai"),
    "model": os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
    # Per-provider model ids shown in the chat model picker. A provider without
    # an entry is not restricted, so an existing install keeps every model.
    "visible_models": {},
    # Provider ids shown in the Connection provider picker. An empty list keeps
    # every provider, which is also the default for an existing install.
    "visible_providers": [],
    "base_url": os.getenv("AI_BASE_URL", ""),
    "system_prompt": "You are a polite, clear AI assistant who helps the user achieve their goals.",
    "agents_md_enabled": True,
    "temperature": 0.7,
    "max_tokens": 2048,
    "top_p": 1,
    "stream": False,
    "thinking_level": "off",
    "command_mode": "manual",
    "fallback_enabled": False,
    "fallback_provider": os.getenv("AI_FALLBACK_PROVIDER", "openai"),
    "fallback_model": os.getenv("AI_FALLBACK_MODEL", ""),
    "gemini_live_model": os.getenv("GEMINI_LIVE_MODEL", ""),
    "gemini_agent": os.getenv("GEMINI_AGENT", ""),
    "gemini_decision_model": os.getenv("GEMINI_DECISION_MODEL", ""),
    "discord_enabled": bool(os.getenv("DISCORD_BOT_TOKEN", "").strip()),
    "discord_prefix": os.getenv("DISCORD_BOT_PREFIX", "!ai"),
    "discord_allowed_users": [
        item.strip()
        for item in os.getenv("DISCORD_ALLOWED_USER_IDS", "").split(",")
        if item.strip()
    ],
    "discord_allowed_channels": [
        item.strip()
        for item in os.getenv("DISCORD_ALLOWED_CHANNEL_IDS", "").split(",")
        if item.strip()
    ],
    "machine_access": True,
    # Machine access remains available, but paths outside the project and
    # workspace must be explicitly allowlisted before a tool can use them.
    "machine_access_allowlist": [],
    "custom_api_keys": {},
    # Linked services: id -> {"token": str, "enabled": bool}. Tokens are
    # exported to tool commands as environment variables.
    "connectors": {},
    # Default deadline for one tool call, with optional per-tool overrides.
    "agent_tool_timeout": AGENT_TOOL_TIMEOUT_SECONDS,
    "agent_tool_timeouts": {},
    # Per-tool approval policies: tool name -> "always" | "never" | "default".
    # "always" requires user approval even in auto mode; "never" skips approval
    # even in manual mode; "default" (or missing) follows command_mode.
    "tool_approval_policies": {},
    # External MCP servers: id -> validated server configuration. Secrets in
    # env/headers are encrypted on disk and masked in API responses.
    "mcp_servers": {},
}
# The provider ids, labels, endpoints and environment variables live in
# core/provider_catalog.py; this module only needs the id list to normalize and
# store per-provider values.
SETTINGS_LOCK = threading.RLock()
ENCRYPTED_SECRET_PREFIX = "enc:v1:"
MACHINE_ACCESS_ALLOWLIST_LIMIT = 32


def normalize_machine_access_allowlist(value: Any) -> list[str]:
    """Normalize explicit host paths permitted by machine-scoped tools."""
    if not isinstance(value, (list, tuple, set)):
        return []
    paths: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if not text or "\x00" in text:
            continue
        path = os.path.realpath(os.path.abspath(os.path.expanduser(text)))
        if path not in paths:
            paths.append(path)
        if len(paths) >= MACHINE_ACCESS_ALLOWLIST_LIMIT:
            break
    return paths


def _settings_fernet() -> Fernet:
    """Load or create the local key used to encrypt persisted secrets."""
    configured = os.getenv("AI_WEB_SETTINGS_KEY", "").strip()
    if configured:
        return Fernet(configured.encode("ascii"))
    SETTINGS_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    try:
        key = SETTINGS_KEY_FILE.read_bytes().strip()
    except FileNotFoundError:
        key = Fernet.generate_key()
        descriptor = os.open(
            SETTINGS_KEY_FILE,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(key + b"\n")
        except BaseException:
            try:
                SETTINGS_KEY_FILE.unlink(missing_ok=True)
            finally:
                raise
    if len(key) != 44:
        raise ValueError("The settings encryption key is invalid")
    return Fernet(key)


def _decrypt_secret(value: Any, fernet: Fernet) -> tuple[str, bool]:
    """Return the plaintext and whether it still needs encryption on disk."""
    text = str(value or "")
    if not text.startswith(ENCRYPTED_SECRET_PREFIX):
        return text, bool(text)
    try:
        plain = fernet.decrypt(text[len(ENCRYPTED_SECRET_PREFIX) :].encode()).decode()
    except (InvalidToken, UnicodeDecodeError, ValueError):
        # Do not overwrite ciphertext that belongs to a different key. The
        # provider sees an empty value until the correct key is restored.
        return "", False
    return plain, False


def _decrypt_persisted_secrets(settings: dict[str, Any], fernet: Fernet) -> bool:
    """Decrypt supported secret fields from an older or encrypted settings file."""
    changed = False
    if "discord_token" in settings:
        plain, needs_encryption = _decrypt_secret(settings.get("discord_token"), fernet)
        settings["discord_token"] = plain
        changed = changed or needs_encryption
    api_keys = settings.get("api_keys")
    if isinstance(api_keys, dict):
        for name, value in list(api_keys.items()):
            plain, needs_encryption = _decrypt_secret(value, fernet)
            api_keys[name] = plain
            changed = changed or needs_encryption
    custom_keys = settings.get("custom_api_keys")
    if isinstance(custom_keys, dict):
        for name, value in list(custom_keys.items()):
            plain, needs_encryption = _decrypt_secret(value, fernet)
            custom_keys[name] = plain
            changed = changed or needs_encryption
    connectors = settings.get("connectors")
    if isinstance(connectors, dict):
        for item in connectors.values():
            if isinstance(item, dict) and "token" in item:
                plain, needs_encryption = _decrypt_secret(item.get("token"), fernet)
                item["token"] = plain
                changed = changed or needs_encryption
    mcp_servers = settings.get("mcp_servers")
    if isinstance(mcp_servers, dict):
        for item in mcp_servers.values():
            if not isinstance(item, dict):
                continue
            for field in ("env", "headers"):
                mapping = item.get(field)
                if not isinstance(mapping, dict):
                    continue
                for name, value in list(mapping.items()):
                    plain, needs_encryption = _decrypt_secret(value, fernet)
                    mapping[name] = plain
                    changed = changed or needs_encryption
            command = item.get("command")
            if isinstance(command, str) and command:
                plain, needs_encryption = _decrypt_secret(command, fernet)
                item["command"] = plain
                changed = changed or needs_encryption
            args = item.get("args")
            if isinstance(args, list):
                decrypted_args: list[Any] = []
                for value in args:
                    if isinstance(value, str) and value:
                        plain, needs_encryption = _decrypt_secret(value, fernet)
                        decrypted_args.append(plain)
                        changed = changed or needs_encryption
                    else:
                        decrypted_args.append(value)
                item["args"] = decrypted_args
    return changed


def _encrypt_persisted_secrets(settings: dict[str, Any], fernet: Fernet) -> None:
    """Encrypt secret fields in a copy prepared for disk storage."""

    def encrypt(value: Any) -> str:
        text = str(value or "")
        if not text or text.startswith(ENCRYPTED_SECRET_PREFIX):
            return text
        token = fernet.encrypt(text.encode()).decode()
        return ENCRYPTED_SECRET_PREFIX + token

    if "discord_token" in settings:
        settings["discord_token"] = encrypt(settings.get("discord_token"))

    api_keys = settings.get("api_keys")
    if isinstance(api_keys, dict):
        settings["api_keys"] = {
            name: encrypt(value) for name, value in api_keys.items()
        }
    custom_keys = settings.get("custom_api_keys")
    if isinstance(custom_keys, dict):
        settings["custom_api_keys"] = {
            name: encrypt(value) for name, value in custom_keys.items()
        }
    connectors = settings.get("connectors")
    if isinstance(connectors, dict):
        for item in connectors.values():
            if isinstance(item, dict) and "token" in item:
                item["token"] = encrypt(item.get("token"))
    mcp_servers = settings.get("mcp_servers")
    if isinstance(mcp_servers, dict):
        for item in mcp_servers.values():
            if not isinstance(item, dict):
                continue
            for field in ("env", "headers"):
                mapping = item.get(field)
                if isinstance(mapping, dict):
                    item[field] = {
                        name: encrypt(value) for name, value in mapping.items()
                    }
            if isinstance(item.get("command"), str):
                item["command"] = encrypt(item.get("command"))
            if isinstance(item.get("args"), list):
                item["args"] = [encrypt(value) for value in item["args"]]


def normalize_update_settings(value: Any) -> dict[str, Any]:
    """Clamp the idle auto-check settings into their supported range."""
    current = value if isinstance(value, dict) else {}
    try:
        minutes = int(
            current.get("idle_minutes", DEFAULT_UPDATE_SETTINGS["idle_minutes"])
        )
    except (TypeError, ValueError):
        minutes = DEFAULT_UPDATE_SETTINGS["idle_minutes"]
    return {
        "auto_check": bool(
            current.get("auto_check", DEFAULT_UPDATE_SETTINGS["auto_check"])
        ),
        "idle_minutes": max(5, min(1440, minutes)),
    }


def normalize_tool_timeout(value: Any, fallback: int | None = None) -> int:
    """Clamp one tool timeout into its supported range, in whole seconds."""
    default = AGENT_TOOL_TIMEOUT_SECONDS if fallback is None else fallback
    try:
        seconds = int(float(value))
    except (TypeError, ValueError, OverflowError):
        return default
    return max(AGENT_TOOL_TIMEOUT_MIN, min(AGENT_TOOL_TIMEOUT_MAX, seconds))


TOOL_TIMEOUT_NAME_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def normalize_tool_timeouts(value: Any) -> dict[str, int]:
    """Keep only well-formed per-tool timeout overrides, clamped like the default."""
    raw = value if isinstance(value, dict) else {}
    cleaned: dict[str, int] = {}
    for name, seconds in raw.items():
        if not isinstance(name, str) or not TOOL_TIMEOUT_NAME_PATTERN.fullmatch(name):
            continue
        try:
            number = float(seconds)
        except (TypeError, ValueError, OverflowError):
            continue
        if number != number:  # NaN
            continue
        cleaned[name] = normalize_tool_timeout(number)
    return cleaned


def normalize_provider(value: Any) -> str:
    """Clamp an unknown provider name to a supported provider id."""
    provider = str(value or "openai").strip().lower()
    return provider if provider in PROVIDERS else "openai"


VISIBLE_MODELS_LIMIT = 300


def normalize_visible_models(value: Any) -> dict[str, list[str]]:
    """Keep the saved model shortlist: known providers, unique bounded ids.

    An empty list is a real choice ("show no models from this provider"), so a
    provider whose value is a list is kept even when it is empty. Only a
    missing or non-list value leaves the provider unrestricted.
    """
    raw = value if isinstance(value, dict) else {}
    normalized: dict[str, list[str]] = {}
    for provider in PROVIDERS:
        items = raw.get(provider)
        if not isinstance(items, (list, tuple, set)):
            continue
        ids: list[str] = []
        for item in items:
            name = str(item or "").strip()[:200]
            if name and name not in ids:
                ids.append(name)
            if len(ids) >= VISIBLE_MODELS_LIMIT:
                break
        normalized[provider] = ids
    return normalized


def normalize_visible_providers(value: Any) -> list[str]:
    """Keep the provider ids chosen for the Connection provider picker.

    An empty list means "show every provider", which is also what a missing or
    invalid value falls back to, so a restriction starts only when the user
    hides one. Choosing every provider is stored as the empty default so the
    saved value stays canonical.
    """
    if not isinstance(value, (list, tuple, set)):
        return []
    chosen: list[str] = []
    for item in value:
        provider = str(item or "").strip().lower()
        if provider in PROVIDERS and provider not in chosen:
            chosen.append(provider)
    return [] if len(chosen) == len(PROVIDERS) else chosen


def parse_discord_ids(value: Any, limit: int = 100) -> tuple[list[str], list[str]]:
    """Split a Discord allowlist input into unique numeric IDs and bad entries.

    Accepts a comma/space separated string or a list, because the settings API
    accepts both the web form input and a JSON array. Invalid entries are
    reported instead of dropped so a typo cannot silently empty the allowlist.
    """
    if isinstance(value, str):
        raw_items: list[Any] = re.split(r"[\s,;]+", value)
    elif isinstance(value, (list, tuple, set)):
        raw_items = list(value)
    else:
        raw_items = []
    ids: list[str] = []
    invalid: list[str] = []
    for item in raw_items:
        item = str(item).strip()
        if not item:
            continue
        if not item.isdigit():
            invalid.append(item[:40])
            continue
        if item not in ids and len(ids) < limit:
            ids.append(item)
    return ids, invalid


def normalize_discord_ids(value: Any, limit: int = 100) -> list[str]:
    """Normalize a stored Discord allowlist into unique numeric IDs."""
    return parse_discord_ids(value, limit)[0]


def discord_access_allowed(
    settings: dict[str, Any], channel_id: Any, user_id: Any
) -> bool:
    """Return whether a Discord channel/user pair passes the allowlists.

    An empty allowlist means "no restriction", so existing installs keep
    working after the upgrade.
    """
    allowed_channels = normalize_discord_ids(settings.get("discord_allowed_channels"))
    allowed_users = normalize_discord_ids(settings.get("discord_allowed_users"))
    if allowed_channels and str(channel_id) not in allowed_channels:
        return False
    if allowed_users and str(user_id) not in allowed_users:
        return False
    return True


def stored_api_keys(settings: dict[str, Any]) -> dict[str, str]:
    """Return the per-provider API key map from settings."""
    raw = settings.get("api_keys")
    keys = raw if isinstance(raw, dict) else {}
    return {provider: str(keys.get(provider) or "").strip() for provider in PROVIDERS}


CUSTOM_KEY_NAME_PATTERN = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")


def normalize_custom_key_name(value: Any) -> str:
    """Validate a user-chosen name for an extra API key (used as an env var)."""
    name = re.sub(r"[\s-]+", "_", str(value or "").strip()).upper()
    if not CUSTOM_KEY_NAME_PATTERN.fullmatch(name):
        raise ValueError(
            "The key name must start with A-Z and use only A-Z, 0-9 and _ (64 characters max)"
        )
    return name


CONNECTOR_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
CONNECTOR_TOKEN_LIMIT = 4096


def normalize_connectors(value: Any) -> dict[str, dict[str, Any]]:
    """Keep only well-formed connectors: a known-shape id and a usable token."""
    raw = value if isinstance(value, dict) else {}
    cleaned: dict[str, dict[str, Any]] = {}
    for name, item in raw.items():
        if not isinstance(name, str) or not CONNECTOR_ID_PATTERN.fullmatch(name):
            continue
        if not isinstance(item, dict):
            continue
        token = str(item.get("token") or "").strip()[:CONNECTOR_TOKEN_LIMIT]
        if not token or "\x00" in token:
            continue
        cleaned[name] = {
            "token": token,
            "enabled": bool(item.get("enabled", True)),
        }
    return cleaned


def stored_custom_api_keys(settings: dict[str, Any]) -> dict[str, str]:
    """Return the extra named API keys, dropping invalid or empty entries."""
    raw = settings.get("custom_api_keys")
    if not isinstance(raw, dict):
        return {}
    keys: dict[str, str] = {}
    for name, value in raw.items():
        try:
            valid_name = normalize_custom_key_name(name)
        except ValueError:
            continue
        text = str(value or "").strip()
        if text:
            keys[valid_name] = text
    return keys


def migrate_legacy_api_key(settings: dict[str, Any]) -> bool:
    """Move the old single api_key slot into the per-provider map, once.

    Returns True when a legacy key was migrated so the caller can persist the
    settings after normalizing them; writing here would store raw custom keys
    and an unclamped update block.
    """
    api_keys = settings.get("api_keys")
    provider = normalize_provider(settings.get("provider"))
    existing = ""
    if isinstance(api_keys, dict):
        existing = str(api_keys.get(provider) or "").strip()
    legacy = str(settings.get("api_key") or "").strip()
    settings.pop("api_key", None)
    if existing:
        # The current provider already has its own key: it wins over the
        # legacy one. Keys for other providers do not block the migration,
        # and a blank slot is filled rather than kept blank.
        return False
    if not isinstance(api_keys, dict):
        api_keys = {}
    settings["api_keys"] = api_keys
    if not legacy:
        return False
    api_keys[provider] = legacy
    return True


def load_settings() -> dict[str, Any]:
    """Load settings from disk, falling back to defaults on error.

    The read and the one-time legacy migration share SETTINGS_LOCK with
    ``save_settings()``. Without it a migration that read the file before
    another request replaced it would write its stale snapshot back over that
    save, losing the user's change.
    """
    with SETTINGS_LOCK:
        fernet = _settings_fernet()
        settings = DEFAULT_SETTINGS.copy()
        secrets_changed = False
        if SETTINGS_FILE.exists():
            try:
                settings.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                pass
        secrets_changed = _decrypt_persisted_secrets(settings, fernet)
        migrated = migrate_legacy_api_key(settings)
        settings.pop("terminal_enabled", None)
        # The round cap is the AGENT_MAX_ROUNDS constant, so an old key written
        # by an earlier build is dropped instead of carried into the next save.
        settings.pop("agent_max_rounds", None)
        # Agent mode is chosen by the page now, so a switch stored by an earlier
        # build is dropped instead of carried into the next save.
        settings.pop("agent_mode", None)
        settings["agent_tool_timeout"] = normalize_tool_timeout(
            settings.get("agent_tool_timeout")
        )
        settings["agent_tool_timeouts"] = normalize_tool_timeouts(
            settings.get("agent_tool_timeouts")
        )
        settings["agents_md_enabled"] = parse_bool(
            settings.get("agents_md_enabled", True), True
        )
        settings["custom_api_keys"] = stored_custom_api_keys(settings)
        settings["connectors"] = normalize_connectors(settings.get("connectors"))
        settings["machine_access_allowlist"] = normalize_machine_access_allowlist(
            settings.get("machine_access_allowlist")
        )
        settings["visible_models"] = normalize_visible_models(
            settings.get("visible_models")
        )
        settings["visible_providers"] = normalize_visible_providers(
            settings.get("visible_providers")
        )
        settings["update"] = normalize_update_settings(settings.get("update"))
        settings["mcp_servers"] = normalize_mcp_servers(settings.get("mcp_servers"))
        # Validate tool_approval_policies on load: must be a mapping of tool name -> policy.
        raw_policies = settings.get("tool_approval_policies")
        if not isinstance(raw_policies, dict):
            settings["tool_approval_policies"] = {}
        else:
            valid_policies = {"always", "never", "default"}
            cleaned_policies: dict[str, str] = {}
            for tool_name, policy in raw_policies.items():
                if (
                    isinstance(tool_name, str)
                    and isinstance(policy, str)
                    and policy in valid_policies
                ):
                    cleaned_policies[tool_name] = policy
            settings["tool_approval_policies"] = cleaned_policies
        if migrated or secrets_changed:
            # Persist the migrated key only now that the rest is normalized.
            try:
                save_settings(settings)
            except OSError:
                pass
        return settings


def save_settings(settings: dict[str, Any]) -> None:
    """Write the current settings atomically so readers never see a partial file."""
    with SETTINGS_LOCK:
        stored = deepcopy(settings)
        _encrypt_persisted_secrets(stored, _settings_fernet())
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp_path = SETTINGS_FILE.with_name(
            f".{SETTINGS_FILE.name}.{uuid.uuid4().hex}.tmp"
        )
        try:
            payload = json.dumps(stored, ensure_ascii=False, indent=2).encode("utf-8")
            descriptor = os.open(
                temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
            )
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(payload)
            os.replace(temp_path, SETTINGS_FILE)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
    # A changed API key or base URL can change the model list, so drop the cached
    # ids Discord autocomplete answers from.
    forget_model_names()


def get_discord_token(settings: dict[str, Any] | None = None) -> str:
    """Return the Discord bot token from settings or the environment."""
    settings = settings if settings is not None else load_settings()
    configured = str(settings.get("discord_token") or "").strip()
    return configured or os.getenv("DISCORD_BOT_TOKEN", "").strip()


def secret_values(extra: list[str] | None = None) -> list[str]:
    """Collect secret values that command output and logs must never expose."""
    settings = load_settings()
    values = {value for value in stored_api_keys(settings).values() if value}
    values.update(stored_custom_api_keys(settings).values())
    values.update(
        item["token"]
        for item in normalize_connectors(settings.get("connectors")).values()
    )
    values.update(mcp_secret_values(settings))
    if extra:
        values.update(value for value in extra if value)
    discord_token = get_discord_token(settings)
    if discord_token:
        values.add(discord_token)
    for name, value in os.environ.items():
        if (
            value
            and len(value) >= 8
            and any(part in name.upper() for part in SENSITIVE_ENV_PARTS)
        ):
            values.add(value)
    return sorted(values, key=len, reverse=True)
