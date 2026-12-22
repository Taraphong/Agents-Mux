"""Optional strict-JSON LLM judge for evaluation cases.

A judge error is never a pass. Malformed output, a missing field or a provider
failure is retried a bounded number of times, then raised as EvalJudgeError so
the runner marks the case as errored.
"""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

from core.redaction import redact_command_output
from core.settings import normalize_provider


JUDGE_MAX_ATTEMPTS = 2
JUDGE_MAX_TOKENS = 400
JUDGE_REASON_CHARS = 1_000


class EvalJudgeError(RuntimeError):
    """The judge could not give a valid, trustworthy verdict."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _safe(text: Any, secrets: list[str], limit: int = 300) -> str:
    value = str(text)
    if secrets:
        value = redact_command_output(value, secrets)
    value = " ".join(value.split())
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def build_judge_messages(
    *, rubric: str, user_prompt: str, answer: str
) -> list[dict[str, str]]:
    """Build the strict scoring messages for one answer."""
    system = (
        "You are a strict evaluator. Score the answer against the rubric from 1 to 5. "
        'Return only one JSON object with exactly these keys: "score" (integer 1-5), '
        '"passed" (true only when the score meets the pass threshold), and "reason" '
        "(one short sentence). No markdown, no code fence, no extra text."
    )
    user = (
        f"Rubric:\n{rubric.strip()}\n\n"
        f"User request:\n{user_prompt.strip()}\n\n"
        f"Model answer:\n{answer.strip()}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def parse_judge_response(
    text: str, pass_score: float, *, secrets: list[str] | None = None
) -> dict[str, Any]:
    """Parse strict judge JSON and return score, passed and a safe reason."""
    secrets = secrets or []
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("judge returned an empty response")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError("judge response is not strict JSON") from None
    if not isinstance(data, dict):
        raise ValueError("judge response must be a JSON object")
    score = data.get("score")
    passed = data.get("passed")
    reason = data.get("reason")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        raise ValueError("judge score must be a number")
    if score < 1 or score > 5:
        raise ValueError("judge score must be from 1 to 5")
    if not isinstance(passed, bool):
        raise ValueError("judge passed must be true or false")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("judge reason must be non-empty text")
    expected = score >= pass_score
    if passed != expected:
        raise ValueError("judge passed flag does not match the score")
    return {
        "score": score,
        "passed": expected,
        "reason": _safe(reason.strip(), secrets, JUDGE_REASON_CHARS),
    }


def _judge_settings(
    base_settings: dict[str, Any], judge: dict[str, Any]
) -> dict[str, Any]:
    settings = deepcopy(base_settings)
    provider = judge.get("provider") or settings.get("provider") or "openai"
    settings["provider"] = normalize_provider(provider)
    model = judge.get("model") or settings.get("model") or ""
    settings["model"] = str(model)
    settings["system_prompt"] = ""
    settings["temperature"] = 0
    settings["top_p"] = 1
    settings["max_tokens"] = JUDGE_MAX_TOKENS
    settings["stream"] = False
    settings["agents_md_enabled"] = False
    memory = settings.get("memory")
    if not isinstance(memory, dict):
        memory = {}
    settings["memory"] = {**memory, "enabled": False, "retrieval": False, "llm": False}
    return settings


def run_judge(
    *,
    judge: dict[str, Any],
    user_prompt: str,
    answer: str,
    base_settings: dict[str, Any],
    call_provider_fn: Any,
    secrets: list[str] | None = None,
) -> tuple[dict[str, Any], dict[str, int] | None]:
    """Ask the judge model for a strict verdict, retrying malformed replies."""
    secrets = secrets or []
    settings = _judge_settings(base_settings, judge)
    messages = build_judge_messages(
        rubric=str(judge.get("rubric") or ""),
        user_prompt=user_prompt,
        answer=answer,
    )
    pass_score = float(judge.get("pass_score", 4))
    last_problem = "judge response was not valid"
    for _attempt in range(JUDGE_MAX_ATTEMPTS):
        try:
            reply = call_provider_fn(messages, deepcopy(settings))
            if isinstance(reply, tuple):
                text, usage = reply[0], reply[1] if len(reply) > 1 else None
            else:
                text, usage = reply, None
            verdict = parse_judge_response(str(text), pass_score, secrets=secrets)
            return verdict, usage if isinstance(usage, dict) else None
        except Exception as exc:  # A judge failure must never become a pass.
            last_problem = _safe(exc, secrets, 300)
    raise EvalJudgeError("judge_error", f"judge failed: {last_problem}")
