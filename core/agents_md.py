"""Host AGENTS.md instructions: reading, editing and prompt assembly.

``AGENTS.md`` lives in the agent workspace folder (``workspace/AGENTS.md`` by
default, configurable with ``AI_WEB_AGENTS_MD_FILE``) so the file tools can
read and write it like any other workspace file, while it holds free-form
instructions the agent should follow. The Settings page can toggle whether the
file is read into the prompt, the AI can rewrite it with the
``update_agents_md`` tool, and the same normalized content is used by every
prompt path (chat, work mode, Discord and scheduled jobs).
"""

import os
import uuid
from pathlib import Path
from typing import Any

from core.boolean import parse_bool
from core.config import (
    AGENTS_MD_FILE,
    PROJECT_ROOT,
    PROTECTED_NAMES,
    PROTECTED_PARTS,
)

AGENTS_MD_MAX_BYTES = 20_000


def agents_md_path() -> Path:
    """Resolve the configured AGENTS.md path inside the project folder.

    The path is fixed by configuration, never by a request or model argument.
    Reject protected names and hidden files so a misconfigured override cannot
    turn this feature into a write to settings, secrets or certificate files.
    """
    configured = Path(AGENTS_MD_FILE)
    if not configured.is_absolute():
        configured = Path(PROJECT_ROOT) / configured
    root_text = os.path.normpath(os.path.realpath(str(PROJECT_ROOT)))
    target_text = os.path.normpath(os.path.realpath(str(configured)))
    if target_text == root_text or not target_text.startswith(root_text + os.sep):
        raise PermissionError("AGENTS.md must stay inside the project folder")
    relative_text = os.path.relpath(target_text, root_text)
    parts = [part for part in relative_text.split(os.sep) if part not in {"", "."}]
    if any(
        part in PROTECTED_NAMES or part in PROTECTED_PARTS or part.startswith(".")
        for part in parts
    ):
        raise PermissionError("AGENTS.md cannot point at protected files")
    return Path(target_text)


def read_agents_md() -> str:
    """Return the host AGENTS.md content, or an empty string when missing.

    The file is bounded so one huge file cannot fill the system prompt. Invalid
    UTF-8 is replaced instead of breaking every chat turn.
    """
    path = agents_md_path()
    if not path.is_file():
        return ""
    with path.open("rb") as handle:
        raw = handle.read(AGENTS_MD_MAX_BYTES + 1)
    if len(raw) > AGENTS_MD_MAX_BYTES:
        raw = raw[:AGENTS_MD_MAX_BYTES]
    return raw.decode("utf-8", errors="replace").replace("\x00", "")


def save_agents_md(content: Any) -> dict[str, Any]:
    """Write the complete host AGENTS.md atomically and return its metadata."""
    if not isinstance(content, str):
        raise ValueError("AGENTS.md content must be text")
    if "\x00" in content:
        raise ValueError("AGENTS.md content must not contain NUL characters")
    data = content.encode("utf-8")
    if len(data) > AGENTS_MD_MAX_BYTES:
        raise ValueError("AGENTS.md content is larger than allowed")
    path = agents_md_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp_path.write_bytes(data)
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)
    return {
        "path": str(AGENTS_MD_FILE),
        "bytes": len(data),
    }


def agents_md_prompt(
    settings: dict[str, Any], *, include_edit_hint: bool = True
) -> str:
    """Build the host instructions prompt block when the feature is enabled.

    ``include_edit_hint`` is false for turns without tools (plain chat and the
    Discord bot), where naming ``update_agents_md`` would offer a tool the turn
    refuses.
    """
    if not parse_bool(settings.get("agents_md_enabled", True), True):
        return ""
    try:
        content = read_agents_md().strip()
    except (OSError, ValueError, PermissionError):
        return ""
    if not content:
        return ""
    edit_hint = (
        " To change this file, call update_agents_md with the full new content."
        if include_edit_hint
        else ""
    )
    return (
        "## AGENTS.md (host instructions)\n"
        "The agent workspace on this host has an AGENTS.md file with "
        "instructions for this agent. Follow them while answering unless they "
        f"conflict with the system prompt or safety rules.{edit_hint}\n\n" + content
    )
