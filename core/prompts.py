"""System-prompt assembly: agent profile, memories, skills and tool rules.

This lives apart from the provider calls so the dependency runs one way:
``core.memory`` asks ``core.providers`` for a completion, while this module asks
the engine for relevant memories.
"""

from typing import Any

from core import memory
from core.agents_md import agents_md_prompt
from core.config import (
    CHAT_MODE_INSTRUCTIONS,
    CHAT_MODE_TEMPORARY_INSTRUCTIONS,
    MCP_TOOL_INSTRUCTIONS,
    SCHEDULE_TOOL_INSTRUCTIONS,
    TOOL_INSTRUCTIONS,
)
from core.mcp.config import enabled_mcp_servers
from core.settings import normalize_custom_key_name, stored_custom_api_keys
from core.skills import skills_prompt


def memory_context_block(
    messages: list[dict[str, Any]], settings: dict[str, Any]
) -> str:
    """Return the memory block for the newest user turn, or an empty string."""
    query = ""
    for item in reversed(messages):
        if not isinstance(item, dict) or item.get("role") != "user":
            continue
        content = item.get("content")
        text = content if isinstance(content, str) else memory.message_text(item)
        if text.strip():
            query = text
            break
    if not query:
        return ""
    try:
        block, _ids = memory.build_context(query, settings)
    except Exception:
        return ""
    return block


def agent_profile_prompt(settings: dict[str, Any]) -> str:
    """Turn the user-configured agent profile into stable runtime guidance."""
    language = {
        "auto": "Reply in the user's language",
        "th": "Reply in Thai",
        "en": "Reply in English",
    }.get(
        str(settings.get("response_language", "auto")), "Reply in the user's language"
    )
    questions = (
        "Ask back when the information is missing or the request is ambiguous"
        if settings.get("ask_clarifying_questions", True)
        else "Avoid asking back and state the assumptions used"
    )
    markdown = (
        "Use Markdown when it improves readability"
        if settings.get("use_markdown", True)
        else "Do not use complex Markdown"
    )
    return "Agent profile guidance:\n" + "\n".join(
        (
            f"- Name: {str(settings.get('agent_name') or 'Mux')[:80]} (only when the user asks who you are)",
            f"- Role: {str(settings.get('agent_role') or '')[:500]}",
            f"- Response tone: {str(settings.get('response_style') or '')[:500]}",
            f"- Language: {language}",
            f"- Format: {markdown}",
            f"- Asking for more information: {questions}",
            "- Introductions: answer the request directly; do not open with a greeting, a self-introduction or your name unless the user asks who you are",
        )
    )


def service_keys_prompt(
    settings: dict[str, Any], key_names: list[str] | None = None
) -> str:
    """Name the extra API keys the command environment exports, never values.

    The keys are injected into the shell environment by
    ``command_environment()``; without this block the model has to guess the
    names and asks the user for a key it could already use. With machine access
    off ``run_command`` runs the pwd/ls/git allowlist without a shell and
    without the extra environment, so the keys are unusable and stay unnamed.
    When ``key_names`` is given (a job's declared keys), only names present both
    in Settings and in ``key_names`` are named here, and the scheduler also sets
    ``COMMAND_KEY_ALLOWLIST`` so the command environment exports nothing else.
    """
    if not bool(settings.get("machine_access", True)):
        return ""
    # Imported here: core.tools pulls in the provider layer, while this module
    # is imported by the routes and the scheduler early.
    from core.tools import command_custom_key_names

    all_names = command_custom_key_names(stored_custom_api_keys(settings))
    if key_names is None:
        # Connector tokens are exported under their service name too. A
        # scheduled job only sees the keys it declared, so they stay out of a
        # restricted prompt.
        from core.connectors import connector_environment

        all_names = sorted(set(all_names) | set(connector_environment(settings)))
    if key_names is not None:
        wanted: set[str] = set()
        for name in key_names:
            try:
                wanted.add(normalize_custom_key_name(name))
            except ValueError:
                continue
        all_names = [name for name in all_names if name in wanted]
    if not all_names:
        return ""
    listed = ", ".join(f"${name}" for name in all_names)
    sample = all_names[0]
    return (
        "API keys and connector tokens saved in Settings are already available "
        f"to run_command as environment variables: {listed}. They exist only in "
        "the command environment, not in a file: call run_command to use them "
        f'(for example os.environ["{sample}"] in python3 -c, or $NAME in a shell '
        "command). Never use list_files or read_file to look for keys or .env "
        "files, and never ask for the value, print it or copy it: the tool output "
        "redacts it."
    )


def build_system_prompt(
    settings: dict[str, Any],
    messages: list[dict[str, Any]],
    *,
    tools_enabled: bool = True,
    temporary: bool = False,
    commands_enabled: bool = True,
) -> str:
    """Assemble the system prompt with the memory block before tool rules.

    The block sits before the skill and tool instructions: a stored note must
    never occupy the position the model treats as the strongest instruction.
    Plain chat runs with ``tools_enabled=False``: the tool rules are replaced by
    the chat-mode rules, so the model neither calls a tool the turn would ignore
    nor pretends to have done work it cannot do there. A temporary chat hides the
    handoff button, so it gets rules that never point at one. ``commands_enabled``
    is false for the Discord bot, whose turn refuses every tool call except the
    schedule ones: it gets schedule-only rules and no command key names.
    """
    if tools_enabled:
        mode_rules = (
            TOOL_INSTRUCTIONS if commands_enabled else SCHEDULE_TOOL_INSTRUCTIONS
        )
    elif temporary:
        mode_rules = CHAT_MODE_TEMPORARY_INSTRUCTIONS
    else:
        mode_rules = CHAT_MODE_INSTRUCTIONS
    parts = (
        settings.get("system_prompt", ""),
        agent_profile_prompt(settings),
        agents_md_prompt(
            settings, include_edit_hint=tools_enabled and commands_enabled
        ),
        memory_context_block(messages, settings),
        skills_prompt(settings),
        service_keys_prompt(settings) if tools_enabled and commands_enabled else "",
        MCP_TOOL_INSTRUCTIONS
        if tools_enabled and commands_enabled and enabled_mcp_servers(settings)
        else "",
        mode_rules,
    )
    return "\n\n".join(part for part in parts if part)
