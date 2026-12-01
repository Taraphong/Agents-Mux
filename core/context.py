"""Context-window accounting and conversation compaction helpers.

Provider model lists do not report how much context a model accepts, so a
pattern table answers for the families this app ships with and a default covers
everything else. Token counts are deliberately cheap estimates: the app has no
tokenizer and must not add a dependency just to paint a meter. ASCII text is
counted at roughly four characters per token, while other scripts (Thai,
Chinese, Japanese) are counted per character because they usually tokenize
denser.
"""

import re

# Sizes follow the public context windows of each family. A model id that no
# pattern matches falls back to its provider default.
DEFAULT_CONTEXT_LIMIT = 131_072
MODEL_CONTEXT_LIMITS: tuple[tuple[str, int], ...] = (
    (r"gpt-5", 400_000),
    (r"gpt-4\.1", 1_047_576),
    (r"gpt-4o|chatgpt-4o", 128_000),
    (r"gpt-4\.5", 128_000),
    (r"gpt-4-32k", 32_768),
    (r"gpt-4", 8_192),
    (r"gpt-3\.5", 16_385),
    (r"^o[1-4](-|$)", 200_000),
    (r"claude", 200_000),
    (r"gemini", 1_048_576),
    (r"deepseek", 131_072),
    (r"qwen", 131_072),
    (r"llama", 131_072),
    (r"mistral|mixtral", 32_768),
    (r"grok", 256_000),
    (r"kimi|moonshot", 256_000),
    (r"glm", 131_072),
    (r"command[- ]?r", 131_072),
)
PROVIDER_CONTEXT_LIMITS = {
    "openai": 128_000,
    "gemini": 1_048_576,
    "anthropic": 200_000,
    "groq": 131_072,
    "or": 131_072,
    "hf": 131_072,
}

# A turn marker and role tokens cost a few tokens on their own.
MESSAGE_OVERHEAD_TOKENS = 4
# An inline image is billed by the provider roughly in this range; the exact
# size depends on the image and the provider, so one conservative value keeps
# the estimate from pretending the bytes are free.
ATTACHMENT_TOKEN_ESTIMATE = 900

# Compaction keeps the newest messages verbatim and summarises the rest, so the
# model still sees the exact wording of what is being discussed right now.
COMPACT_KEEP_RECENT = 6
COMPACT_THRESHOLD_PERCENT = 90
COMPACT_SUMMARY_MAX_TOKENS = 1_200
COMPACT_SUMMARY_MAX_CHARS = 12_000
COMPACT_TRANSCRIPT_MESSAGE_CHARS = 6_000
COMPACT_PREVIOUS_SUMMARY_MAX_CHARS = 8_000

COMPACT_SYSTEM_PROMPT = """You compress a long conversation into a briefing that lets the chat continue without the earlier messages.

Rules:
- Write in the language the conversation uses.
- Keep every fact needed to continue: goals, decisions, constraints, names, numbers, dates, file paths, code identifiers, commands already run, results, open tasks, and user preferences.
- When an earlier briefing is provided, merge it with the new messages instead of starting over.
- Keep unresolved questions and the current state of the work.
- Do not invent facts, do not give advice, do not mention that this is a summary.
- Use compact Markdown bullet points under short headings and stay under 500 words.
- Output only the briefing."""


def context_limit(provider: str, model: str) -> int:
    """Return the context window of a model id, falling back to its provider."""
    name = str(model or "").strip().lower()
    if name:
        for pattern, limit in MODEL_CONTEXT_LIMITS:
            if re.search(pattern, name):
                return limit
    provider_name = str(provider or "").strip().lower()
    return PROVIDER_CONTEXT_LIMITS.get(provider_name, DEFAULT_CONTEXT_LIMIT)


def estimate_tokens(text: str) -> int:
    """Estimate the tokens of one piece of text without a tokenizer."""
    if not text:
        return 0
    ascii_chars = 0
    other_chars = 0
    for char in text:
        if char < "\x80":
            ascii_chars += 1
        else:
            other_chars += 1
    return (ascii_chars + 3) // 4 + other_chars


def estimate_message_tokens(message: dict) -> int:
    """Estimate one chat message, including its attachment and role overhead."""
    if not isinstance(message, dict):
        return 0
    total = MESSAGE_OVERHEAD_TOKENS + estimate_tokens(str(message.get("content") or ""))
    if isinstance(message.get("attachment"), dict):
        total += ATTACHMENT_TOKEN_ESTIMATE
    return total


def estimate_messages_tokens(messages: list[dict]) -> int:
    """Estimate the whole context the model receives for one request."""
    return sum(estimate_message_tokens(message) for message in messages)


def context_report(messages: list[dict], provider: str, model: str) -> dict:
    """Describe how much of the model's context window the messages occupy."""
    limit = context_limit(provider, model)
    used = estimate_messages_tokens(messages)
    percent = round(used * 100 / limit, 1) if limit else 0.0
    windows = round(used / limit, 2) if limit else 0.0
    return {
        "limit": limit,
        "used": used,
        "remaining": max(limit - used, 0),
        "percent": percent,
        "windows": windows,
        "estimated": True,
    }


def compaction_transcript(messages: list[dict], previous_summary: str = "") -> str:
    """Render the messages that will be replaced by one briefing.

    Long messages are truncated: the briefing needs the shape of the
    conversation, not another copy of a pasted file or a tool dump.
    """
    parts: list[str] = []
    summary = str(previous_summary or "").strip()
    if summary:
        parts.append(
            "Briefing from the earlier conversation (already compressed):\n"
            + summary[:COMPACT_PREVIOUS_SUMMARY_MAX_CHARS]
        )
    lines: list[str] = []
    for message in messages:
        if not isinstance(message, dict):
            continue
        content = str(message.get("content") or "").strip()
        if not content:
            continue
        if len(content) > COMPACT_TRANSCRIPT_MESSAGE_CHARS:
            content = content[:COMPACT_TRANSCRIPT_MESSAGE_CHARS] + "\n[…truncated…]"
        speaker = "User" if message.get("role") == "user" else "Assistant"
        lines.append(f"{speaker}: {content}")
    if lines:
        parts.append("Conversation to compress:\n" + "\n\n".join(lines))
    return "\n\n".join(parts)
