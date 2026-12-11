"""Connectors between the Agent and outside services.

Each connector is one service the user can link with a token. The token is
stored in ``settings.json`` under ``connectors`` and exported to tool commands
as an environment variable, the same way custom API keys are. This module keeps
the id, label, environment name and token page in one place, so the settings
page and the tool environment cannot disagree.

Tokens never leave the server: the page receives ``connected``/``enabled``
flags only, and the settings snapshot shows names without values.
"""

import re
import threading
from dataclasses import dataclass
from typing import Any

from core.settings import (
    CONNECTOR_TOKEN_LIMIT,
    SETTINGS_LOCK,
    load_settings,
    normalize_connectors,
    save_settings,
)


@dataclass(frozen=True)
class ConnectorSpec:
    """One external service the Agent can reach with a saved token.

    ``aliases`` holds other names a user may type for the same token, so the
    chat guard covers them without a second list.
    """

    id: str
    label: str
    env_key: str
    docs_url: str = ""
    aliases: tuple[str, ...] = ()


CONNECTOR_CATALOG: tuple[ConnectorSpec, ...] = (
    ConnectorSpec(
        "github",
        "GitHub",
        "GITHUB_TOKEN",
        "https://github.com/settings/tokens",
    ),
    ConnectorSpec(
        "notion",
        "Notion",
        "NOTION_TOKEN",
        "https://www.notion.so/my-integrations",
    ),
    ConnectorSpec(
        "slack",
        "Slack",
        "SLACK_BOT_TOKEN",
        "https://api.slack.com/apps",
    ),
    ConnectorSpec(
        "telegram",
        "Telegram",
        "TELEGRAM_BOT_TOKEN",
        "https://core.telegram.org/bots#botfather",
    ),
    ConnectorSpec(
        "google",
        "Google Workspace",
        "GOOGLE_ACCESS_TOKEN",
        "https://developers.google.com/oauthplayground",
        aliases=("Gmail", "Google Drive", "Google Calendar"),
    ),
    ConnectorSpec(
        "linear",
        "Linear",
        "LINEAR_API_KEY",
        "https://linear.app/settings/api",
    ),
    ConnectorSpec(
        "jira",
        "Jira",
        "JIRA_API_TOKEN",
        "https://id.atlassian.com/manage-profile/security/api-tokens",
    ),
    ConnectorSpec(
        "airtable",
        "Airtable",
        "AIRTABLE_API_KEY",
        "https://airtable.com/create/tokens",
    ),
)

CONNECTOR_IDS = {spec.id for spec in CONNECTOR_CATALOG}

# A connector has no tool of its own: the Agent reaches a service by running a
# command with the token in the environment. A command that names the service
# is therefore the only sign of which token the Agent tried to use, so a failed
# one marks that service in memory for the page. Values stay out of this: only
# the service id is kept, and a restart clears it.
_CONNECTOR_STATE_LOCK = threading.Lock()
_failed_connectors: set[str] = set()


def _service_pattern(spec: ConnectorSpec) -> re.Pattern[str]:
    """Return one whole-word pattern for a service label, alias and env name."""
    names = sorted(
        (spec.label, *spec.aliases, spec.env_key), key=len, reverse=True
    )
    return re.compile(
        "|".join(
            r"(?<!\w)"
            + r"\s+".join(re.escape(part) for part in name.split())
            + r"(?!\w)"
            for name in names
        ),
        re.IGNORECASE,
    )


_CONNECTOR_PATTERNS = {
    spec.id: _service_pattern(spec) for spec in CONNECTOR_CATALOG
}


def record_command_result(command: str, ok: bool) -> None:
    """Mark, or clear, each connector that a finished command named.

    A successful command clears the service it names, so the red frame goes
    away once the Agent reaches it again.
    """
    text = command or ""
    if not text:
        return
    with _CONNECTOR_STATE_LOCK:
        for service_id, pattern in _CONNECTOR_PATTERNS.items():
            if not pattern.search(text):
                continue
            if ok:
                _failed_connectors.discard(service_id)
            else:
                _failed_connectors.add(service_id)


def _clear_failure(service_id: str) -> None:
    """Forget a stored failure, because the user changed the connector."""
    with _CONNECTOR_STATE_LOCK:
        _failed_connectors.discard(service_id)


def stored_connectors(
    settings: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return the saved connectors from settings, dropping malformed entries."""
    settings = load_settings() if settings is None else settings
    return normalize_connectors(settings.get("connectors"))


def connector_payload(settings: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return the catalog plus each service's connection state, without tokens."""
    stored = stored_connectors(settings)
    items: list[dict[str, Any]] = []
    for spec in CONNECTOR_CATALOG:
        item = stored.get(spec.id)
        items.append(
            {
                "id": spec.id,
                "label": spec.label,
                "env_key": spec.env_key,
                "docs_url": spec.docs_url,
                "connected": item is not None,
                "enabled": bool(item and item.get("enabled", True)),
                "failed": spec.id in _failed_connectors,
            }
        )
    return items


def connector_environment(
    settings: dict[str, Any] | None = None,
) -> dict[str, str]:
    """Return env name -> token for every connected connector that is enabled."""
    stored = stored_connectors(settings)
    env: dict[str, str] = {}
    for spec in CONNECTOR_CATALOG:
        item = stored.get(spec.id)
        if item and item.get("enabled", True):
            env[spec.env_key] = item["token"]
    return env


def save_connector(
    service_id: str,
    *,
    token: str | None = None,
    enabled: bool | None = None,
) -> dict[str, Any]:
    """Save a connector token, or update its enable flag.

    An empty *token* keeps the stored one, which lets the page toggle a
    connector without asking the user to paste the token again. Raises
    ``LookupError`` for an unknown service and ``ValueError`` with a localizable
    key when there is nothing safe to store.
    """
    if service_id not in CONNECTOR_IDS:
        raise LookupError(service_id)
    with SETTINGS_LOCK:
        current = load_settings()
        stored = stored_connectors(current)
        previous = stored.get(service_id) or {}
        new_token = str(token or "").strip()
        if "\x00" in new_token:
            raise ValueError("connector_token_invalid")
        if len(new_token) > CONNECTOR_TOKEN_LIMIT:
            raise ValueError("connector_token_invalid")
        if not new_token:
            new_token = str(previous.get("token") or "")
        if not new_token:
            raise ValueError("connector_token_required")
        stored[service_id] = {
            "token": new_token,
            "enabled": bool(
                previous.get("enabled", True) if enabled is None else enabled
            ),
        }
        current["connectors"] = stored
        save_settings(current)
    _clear_failure(service_id)
    return next(item for item in connector_payload() if item["id"] == service_id)


def remove_connector(service_id: str) -> None:
    """Disconnect one service and forget its token."""
    if service_id not in CONNECTOR_IDS:
        raise LookupError(service_id)
    with SETTINGS_LOCK:
        current = load_settings()
        stored = stored_connectors(current)
        if service_id in stored:
            stored.pop(service_id)
            current["connectors"] = stored
            save_settings(current)
    _clear_failure(service_id)
