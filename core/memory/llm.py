"""Optional model summarisation: theme labels and importance ratings.

The whole LLM pass is optional. Every failure is non-fatal and reduced to a
category before it is stored or returned, because provider errors carry URLs,
request ids and key fragments; the full message goes to the log only.
"""

from __future__ import annotations

import json
from typing import Any

from core.providers import (
    call_provider,
    endpoint_is_loopback,
    get_base_url,
    key_is_configured,
    normalize_provider,
)

from .config import MEMORY_LLM_MAX_TOKENS
from .runtime import log
from .text import _redact

LLM_ERROR_KINDS = frozenset(
    {
        "empty_model_answer",
        "auth",
        "rate_limit",
        "timeout",
        "connection",
        "model_missing",
        "missing_key",
        "model_error",
    }
)


def _llm_settings(settings: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """Build the settings for the summarisation call.

    The user's configured provider is the default; a memory-specific provider
    and model can override it, which is how a local llama-server or Ollama is
    selected without touching the chat settings.
    """
    result = dict(settings or {})
    chat_provider = str(result.get("provider") or "").strip().lower()
    result.setdefault("provider", "openai")
    if config.get("provider"):
        provider = str(config["provider"]).strip().lower()
        result["provider"] = provider
        if not config.get("base_url") and provider != chat_provider:
            # A chat Base URL belongs to the chat provider. Inheriting it for a
            # different summary provider would send that provider's key to the
            # chat endpoint, so fall back to the provider's own default URL.
            result.pop("base_url", None)
    if config.get("model"):
        result["model"] = config["model"]
    if config.get("base_url"):
        result["base_url"] = config["base_url"]
    result["temperature"] = 0.2
    result["max_tokens"] = max(
        MEMORY_LLM_MAX_TOKENS, int(result.get("max_tokens") or 0)
    )
    result["thinking_level"] = "off"
    result["stream"] = False
    return result


def _parse_llm_json(answer: str) -> list[dict[str, Any]]:
    """Extract the JSON array from a model answer, tolerating fences and prose."""
    text = str(answer or "")
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end <= start:
        return []
    try:
        parsed = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, dict)]


def _llm_available(settings: dict[str, Any], config: dict[str, Any]) -> bool:
    """Whether a summary model can actually be reached right now.

    Asking for a model with no key (or with no key and a remote endpoint) would
    mark every nightly run as degraded, so the engine simply runs offline in
    that case. A loopback endpoint such as llama-server or Ollama is usable
    without a key.
    """
    try:
        llm = _llm_settings(settings, config)
        provider = normalize_provider(llm.get("provider"))
        if key_is_configured(provider, llm):
            return True
        return endpoint_is_loopback(get_base_url(provider, llm))
    except Exception:
        return False


def _summary_attempts(
    settings: dict[str, Any], config: dict[str, Any]
) -> list[dict[str, Any]]:
    """Return the summary settings to try, primary first, then the fallback.

    Only the model changes: a free tier's 429 is a per-model daily quota, so
    another model on the same key and endpoint usually still answers.
    """
    primary = _llm_settings(settings, config)
    attempts = [primary]
    fallback = str(config.get("fallback_model") or "").strip()
    if fallback and fallback != str(primary.get("model") or "").strip():
        attempts.append({**primary, "model": fallback})
    return attempts


def _ask_model(
    settings: dict[str, Any],
    config: dict[str, Any],
    items: list[dict[str, Any]],
    language: str,
) -> tuple[dict[str, dict[str, Any]], str]:
    """Ask the configured model for theme and importance per candidate.

    Returns the mapping keyed by candidate id plus an error string. Any failure
    is non-fatal: the engine falls back to its local heuristics. A rate limit
    is retried once on the configured fallback model before giving up.
    """
    if not items:
        return {}, ""
    language_name = "Thai" if language == "th" else "English"
    system = (
        "You consolidate long-term memory for one user. For each item decide how much it "
        "deserves to be remembered for months: 5 = durable preference, identity, project fact "
        "or decision; 1 = small talk. Give every item a short topic theme (2-4 words). "
        f"Write themes and summaries in {language_name}. "
        'Answer with a JSON array only: [{"id":"...","importance":1-5,"theme":"..."}]'
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(items, ensure_ascii=False)},
    ]
    attempts = _summary_attempts(settings, config)
    error = ""
    for index, attempt in enumerate(attempts):
        try:
            answer, _usage = call_provider(messages, attempt)
        except Exception as exc:  # noqa: BLE001 - the run must survive a bad model
            message = _redact(str(exc))[:300]
            log(
                "memory.llm",
                "Model summary failed",
                error=message,
                model=str(attempt.get("model") or ""),
            )
            # Gemini and Anthropic raise on an answer with no text. That is the
            # same outcome as the OpenAI empty answer: the local heuristics
            # covered the run, so it is a skip, not a degraded night.
            if "contained no text" in message:
                return {}, "empty_model_answer"
            # Only a category travels back: these stats are stored in the index
            # and returned by /api/memory/run.
            error = safe_llm_error(message)
            # A spent quota belongs to one model, so the fallback may still
            # answer; any other failure would repeat there unchanged.
            if error == "rate_limit" and index + 1 < len(attempts):
                continue
            return {}, error
        result: dict[str, dict[str, Any]] = {}
        for item in _parse_llm_json(answer):
            item_id = str(item.get("id") or "")
            if not item_id:
                continue
            try:
                importance = int(item.get("importance"))
            except (TypeError, ValueError):
                importance = 3
            result[item_id] = {
                "importance": max(1, min(5, importance)),
                "theme": str(item.get("theme") or "").strip()[:60],
            }
        return result, "" if result else "empty_model_answer"
    return {}, error


def safe_llm_error(error: str) -> str:
    """Reduce a model failure to a category that is safe to store and return.

    Provider errors can carry URLs, request ids and key fragments, and the run
    statistics are stored in the index and returned by the API. The page only
    needs to know which kind of failure stopped the summary.
    """
    text = str(error or "").strip().lower()
    if not text:
        return ""
    if text == "empty_model_answer":
        return text
    if any(
        marker in text
        for marker in (
            "401",
            "403",
            "unauthorized",
            "invalid api key",
            "invalid_key",
            "permission",
        )
    ):
        return "auth"
    # A 402 or an out-of-credit answer is the same kind of refusal as a 429:
    # the allowance for this model is gone, so the night is a skip rather than
    # a failure. "quota" covers Gemini's RESOURCE_EXHAUSTED description.
    if any(
        marker in text
        for marker in (
            "429",
            "402",
            "rate limit",
            "quota",
            "payment required",
            "insufficient_quota",
        )
    ):
        return "rate_limit"
    if "timeout" in text or "timed out" in text:
        return "timeout"
    if any(
        marker in text for marker in ("connection", "network", "dns", "name or service")
    ):
        return "connection"
    if any(marker in text for marker in ("404", "not found", "model_missing")):
        return "model_missing"
    if any(marker in text for marker in ("no api key", "not configured")):
        return "missing_key"
    return "model_error"
