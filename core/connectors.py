"""Connectors between the Agent and outside services.

Each connector is one service the user can link with a token. The token is
stored in ``settings.json`` under ``connectors`` and exported to tool commands
as an environment variable, the same way custom API keys are. This module keeps
the id, label, environment name and token page in one place, so the settings
page and the tool environment cannot disagree.

Tokens never leave the server: the page receives ``connected``/``enabled`` and
``failed`` flags only, and the settings snapshot shows names without values.
"""

import re
import threading
from dataclasses import dataclass
from typing import Any

from core.live import publish as publish_live_change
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
    chat guard covers them without a second list. ``commands`` holds the
    executables of the service, so a failed command is credited to the right
    card without guessing from any mention of the name.
    """

    id: str
    label: str
    env_key: str
    docs_url: str = ""
    aliases: tuple[str, ...] = ()
    commands: tuple[str, ...] = ()


CONNECTOR_CATALOG: tuple[ConnectorSpec, ...] = (
    ConnectorSpec(
        "github",
        "GitHub",
        "GITHUB_TOKEN",
        "https://github.com/settings/tokens",
        commands=("gh", "github"),
    ),
    ConnectorSpec(
        "notion",
        "Notion",
        "NOTION_TOKEN",
        "https://www.notion.so/my-integrations",
        commands=("notion",),
    ),
    ConnectorSpec(
        "slack",
        "Slack",
        "SLACK_BOT_TOKEN",
        "https://api.slack.com/apps",
        commands=("slack",),
    ),
    ConnectorSpec(
        "telegram",
        "Telegram",
        "TELEGRAM_BOT_TOKEN",
        "https://core.telegram.org/bots#botfather",
        commands=("telegram",),
    ),
    ConnectorSpec(
        "google",
        "Google Workspace",
        "GOOGLE_ACCESS_TOKEN",
        "https://developers.google.com/oauthplayground",
        aliases=("Gmail", "Google Drive", "Google Calendar"),
        commands=("gmail", "gdrive"),
    ),
    ConnectorSpec(
        "linear",
        "Linear",
        "LINEAR_API_KEY",
        "https://linear.app/settings/api",
        commands=("linear",),
    ),
    ConnectorSpec(
        "jira",
        "Jira",
        "JIRA_API_TOKEN",
        "https://id.atlassian.com/manage-profile/security/api-tokens",
        commands=("jira",),
    ),
    ConnectorSpec(
        "airtable",
        "Airtable",
        "AIRTABLE_API_KEY",
        "https://airtable.com/create/tokens",
        commands=("airtable",),
    ),
    ConnectorSpec(
        "gitlab",
        "GitLab",
        "GITLAB_TOKEN",
        "https://gitlab.com/-/user_settings/personal_access_tokens",
        commands=("glab", "gitlab"),
    ),
    ConnectorSpec(
        "microsoft",
        "Microsoft 365",
        "MICROSOFT_ACCESS_TOKEN",
        "https://developer.microsoft.com/en-us/graph/graph-explorer",
        aliases=("Outlook", "OneDrive", "Microsoft Teams"),
        commands=("m365", "outlook", "onedrive"),
    ),
    ConnectorSpec(
        "dropbox",
        "Dropbox",
        "DROPBOX_ACCESS_TOKEN",
        "https://www.dropbox.com/developers/apps",
        commands=("dropbox",),
    ),
    ConnectorSpec(
        "figma",
        "Figma",
        "FIGMA_ACCESS_TOKEN",
        "https://www.figma.com/developers/api#access-tokens",
        commands=("figma",),
    ),
    ConnectorSpec(
        "asana",
        "Asana",
        "ASANA_ACCESS_TOKEN",
        "https://app.asana.com/0/developer-console",
        commands=("asana",),
    ),
    ConnectorSpec(
        "clickup",
        "ClickUp",
        "CLICKUP_API_TOKEN",
        "https://app.clickup.com/settings/apps",
        commands=("clickup",),
    ),
    ConnectorSpec(
        "todoist",
        "Todoist",
        "TODOIST_API_TOKEN",
        "https://todoist.com/app/settings/integrations/developer",
        commands=("todoist",),
    ),
    ConnectorSpec(
        "stripe",
        "Stripe",
        "STRIPE_API_KEY",
        "https://dashboard.stripe.com/apikeys",
        commands=("stripe",),
    ),
    ConnectorSpec(
        "supabase",
        "Supabase",
        "SUPABASE_ACCESS_TOKEN",
        "https://supabase.com/dashboard/account/tokens",
        commands=("supabase",),
    ),
    ConnectorSpec(
        "vercel",
        "Vercel",
        "VERCEL_TOKEN",
        "https://vercel.com/account/tokens",
        commands=("vercel",),
    ),
    ConnectorSpec(
        "netlify",
        "Netlify",
        "NETLIFY_AUTH_TOKEN",
        "https://app.netlify.com/user/applications#personal-access-tokens",
        commands=("netlify",),
    ),
    ConnectorSpec(
        "cloudflare",
        "Cloudflare",
        "CLOUDFLARE_API_TOKEN",
        "https://dash.cloudflare.com/profile/api-tokens",
        commands=("wrangler", "cloudflare"),
    ),
    ConnectorSpec(
        "sentry",
        "Sentry",
        "SENTRY_AUTH_TOKEN",
        "https://sentry.io/settings/account/api/auth-tokens/",
        commands=("sentry-cli", "sentry"),
    ),
    ConnectorSpec(
        "huggingface",
        "Hugging Face",
        "HF_TOKEN",
        "https://huggingface.co/settings/tokens",
        aliases=("HuggingFace",),
        commands=("huggingface-cli", "hf"),
    ),
    ConnectorSpec(
        "hubspot",
        "HubSpot",
        "HUBSPOT_ACCESS_TOKEN",
        "https://app.hubspot.com/private-apps",
        commands=("hs", "hubspot"),
    ),
    ConnectorSpec(
        "mailchimp",
        "Mailchimp",
        "MAILCHIMP_API_KEY",
        "https://admin.mailchimp.com/account/api/",
        commands=("mailchimp",),
    ),
    ConnectorSpec(
        "pypi",
        "PyPI",
        "PYPI_TOKEN",
        "https://pypi.org/manage/account/token/",
        commands=("twine",),
    ),
)

CONNECTOR_IDS = {spec.id for spec in CONNECTOR_CATALOG}

# A connector has no tool of its own: the Agent reaches a service by running a
# command with the token in the environment. Only two signs show that a command
# really used one service: it reads that service's token variable, or it runs
# that service's own command. A bare mention of the name is not enough, because
# a general command that fails would mark cards the Agent never touched.
_CONNECTOR_STATE_LOCK = threading.Lock()
_failed_connectors: set[str] = set()


def _use_pattern(spec: ConnectorSpec) -> re.Pattern[str]:
    """Return one pattern for a token read and for the service's own command."""
    env = re.escape(spec.env_key)
    # "$NAME" and "${NAME}" are the two ways the shell reads a token.
    parts = [rf"\$\{{?{env}\}}?"]
    if spec.commands:
        # The name must start a command: at the start of the text, after a
        # separator such as ";" or "&&", or after a prefix like "sudo". A
        # mention later in the line is an argument, not a call.
        names = "|".join(
            re.escape(name) for name in sorted(spec.commands, key=len, reverse=True)
        )
        parts.append(
            rf"(?:^|[;&|(\n`]|\$\()\s*"
            rf"(?:sudo\s+|env\s+|time\s+|command\s+|nohup\s+)*"
            rf"(?:[\w.~+/\-]*/)*{names}(?![\w])"
        )
        # A shell wrapper runs the command inside a quoted string, so
        # "bash -c 'slack-cli post'" starts the command after the quote, not
        # after a separator. Any -c flag counts, as in "sh -lc". The wrapper
        # itself must start a command, so a line that only talks about one,
        # like 'git commit -m "bash -c \'slack-cli post\'"', is not a call.
        parts.append(
            rf"(?:^|[;&|(\n`]|\$\()\s*"
            rf"(?:sudo\s+|env\s+|time\s+|command\s+|nohup\s+)*"
            rf"(?:ba|da|z|k)?sh\s+-[A-Za-z]*c[A-Za-z]*\s+[\"']\s*"
            rf"(?:sudo\s+|env\s+)*"
            rf"(?:[\w.~+/\-]*/)*{names}(?![\w])"
        )
    return re.compile("|".join(parts), re.IGNORECASE)


_CONNECTOR_USE_PATTERNS = {spec.id: _use_pattern(spec) for spec in CONNECTOR_CATALOG}


def record_command_result(command: str, ok: bool) -> None:
    """Mark, or clear, each connector that a finished command used.

    A successful command clears the service it used, so the red frame goes
    away once the Agent reaches it again.
    """
    text = command or ""
    if not text:
        return
    with _CONNECTOR_STATE_LOCK:
        for service_id, pattern in _CONNECTOR_USE_PATTERNS.items():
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
    publish_live_change("connectors")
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
    publish_live_change("connectors")
