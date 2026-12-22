"""Suite and check schema validation for the evaluation engine.

Suites are JSON documents in ``evals/suites/``. This module validates every
field before a suite reaches the runner, caps the sizes that a suite can use,
and refuses any path that resolves outside the suites folder.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from core.config import PROJECT_ROOT
from core.provider_catalog import PROVIDERS


MAX_SUITE_FILE_BYTES = 1_000_000
MAX_CASES = 50
MAX_MESSAGES_PER_CASE = 20
MAX_MESSAGE_CHARS = 20_000
MAX_CHECKS_PER_CASE = 20
MAX_TEXT_CHARS = 2_000
MAX_PATTERN_CHARS = 500
MAX_DESCRIPTION_CHARS = 1_000
MAX_SYSTEM_PROMPT_CHARS = 20_000
MAX_CASES_API = 10

SUITE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
CASE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")
JSON_PATH_PATTERN = re.compile(
    r"^[A-Za-z0-9_][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_][A-Za-z0-9_-]*)*$"
)
THINKING_LEVELS = {"off", "low", "medium", "high"}
CHECK_TYPES = {
    "contains",
    "not_contains",
    "equals",
    "regex",
    "json_valid",
    "json_path_equals",
    "min_chars",
    "max_chars",
    "latency_ms_max",
    "does_not_leak_secret",
    "no_tool_claim",
}
ALLOWED_SUITE_KEYS = {
    "id",
    "name",
    "description",
    "system_prompt",
    "settings_overrides",
    "judge",
    "cases",
}
ALLOWED_OVERRIDE_KEYS = {"temperature", "max_tokens", "top_p", "thinking_level"}
CHECK_TYPE = "$type"


class EvalValidationError(ValueError):
    """A suite, case, check or request failed validation."""


def _dir(value: str | Path) -> Path:
    path = Path(value)
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


SUITES_DIR = _dir(os.getenv("AI_WEB_EVALS_SUITES_DIR", "evals/suites"))


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _text(value: Any, field: str, *, max_chars: int = MAX_TEXT_CHARS) -> str:
    if not isinstance(value, str):
        raise EvalValidationError(f"{field} must be a string")
    if len(value) > max_chars:
        raise EvalValidationError(f"{field} is longer than {max_chars} characters")
    return value


def _non_empty_text(value: Any, field: str, *, max_chars: int = MAX_TEXT_CHARS) -> str:
    text = _text(value, field, max_chars=max_chars)
    if not text.strip():
        raise EvalValidationError(f"{field} must not be empty")
    return text


def _normalize_check(raw: Any, case_id: str, index: int) -> dict[str, Any]:
    where = f"case {case_id} check {index}"
    if not isinstance(raw, dict):
        raise EvalValidationError(f"{where} must be an object")
    check_type = raw.get("type")
    if check_type not in CHECK_TYPES:
        raise EvalValidationError(f"{where} has an unknown type: {check_type!r}")
    check: dict[str, Any] = {"type": check_type}
    if check_type in {"contains", "not_contains", "equals"}:
        check["value"] = _non_empty_text(raw.get("value"), f"{where} value")
    elif check_type == "regex":
        pattern = _non_empty_text(
            raw.get("pattern"), f"{where} pattern", max_chars=MAX_PATTERN_CHARS
        )
        try:
            re.compile(pattern)
        except re.error as exc:
            raise EvalValidationError(f"{where} has an invalid regex: {exc}") from None
        check["pattern"] = pattern
    elif check_type == "json_path_equals":
        path = _non_empty_text(raw.get("path"), f"{where} path", max_chars=200)
        if not JSON_PATH_PATTERN.match(path):
            raise EvalValidationError(f"{where} has an invalid JSON path: {path!r}")
        if "value" not in raw:
            raise EvalValidationError(f"{where} needs a value")
        try:
            encoded = json.dumps(raw["value"], ensure_ascii=False)
        except (TypeError, ValueError):
            raise EvalValidationError(f"{where} value is not JSON data") from None
        if len(encoded) > MAX_TEXT_CHARS:
            raise EvalValidationError(f"{where} value is larger than allowed")
        check["path"] = path
        check["value"] = json.loads(encoded)
    elif check_type in {"min_chars", "max_chars"}:
        value = raw.get("value")
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < 0
            or value > 1_000_000
        ):
            raise EvalValidationError(
                f"{where} value must be an integer from 0 to 1000000"
            )
        check["value"] = value
    elif check_type == "latency_ms_max":
        value = raw.get("value")
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or value <= 0
            or value > 3_600_000
        ):
            raise EvalValidationError(f"{where} value must be a positive number of ms")
        check["value"] = value
    return check


def _normalize_case(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise EvalValidationError(f"cases[{index}] must be an object")
    case_id = raw.get("id")
    if not isinstance(case_id, str) or not CASE_ID_PATTERN.match(case_id):
        raise EvalValidationError(
            f"cases[{index}] needs an id of letters, digits, '_', '.' or '-'"
        )
    messages_raw = raw.get("messages")
    if (
        not isinstance(messages_raw, list)
        or not messages_raw
        or len(messages_raw) > MAX_MESSAGES_PER_CASE
    ):
        raise EvalValidationError(
            f"case {case_id} needs 1 to {MAX_MESSAGES_PER_CASE} messages"
        )
    messages: list[dict[str, str]] = []
    for message_index, item in enumerate(messages_raw):
        if not isinstance(item, dict):
            raise EvalValidationError(
                f"case {case_id} messages[{message_index}] must be an object"
            )
        role = item.get("role")
        if role not in {"user", "assistant"}:
            raise EvalValidationError(
                f"case {case_id} messages[{message_index}] role must be user or assistant"
            )
        content = _non_empty_text(
            item.get("content"),
            f"case {case_id} messages[{message_index}] content",
            max_chars=MAX_MESSAGE_CHARS,
        )
        messages.append({"role": role, "content": content})
    checks_raw = raw.get("checks", [])
    if not isinstance(checks_raw, list) or len(checks_raw) > MAX_CHECKS_PER_CASE:
        raise EvalValidationError(
            f"case {case_id} checks must be a list of at most {MAX_CHECKS_PER_CASE} items"
        )
    checks = [
        _normalize_check(check, case_id, check_index)
        for check_index, check in enumerate(checks_raw)
    ]
    return {"id": case_id, "messages": messages, "checks": checks}


def _normalize_overrides(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise EvalValidationError("settings_overrides must be an object")
    unknown = sorted(set(raw) - ALLOWED_OVERRIDE_KEYS)
    if unknown:
        raise EvalValidationError(
            f"settings_overrides has unsupported keys: {', '.join(unknown)}"
        )
    cleaned: dict[str, Any] = {}
    if "temperature" in raw:
        value = raw["temperature"]
        if not _is_number(value) or value < 0 or value > 2:
            raise EvalValidationError("temperature override must be from 0 to 2")
        cleaned["temperature"] = float(value)
    if "top_p" in raw:
        value = raw["top_p"]
        if not _is_number(value) or value < 0 or value > 1:
            raise EvalValidationError("top_p override must be from 0 to 1")
        cleaned["top_p"] = float(value)
    if "max_tokens" in raw:
        value = raw["max_tokens"]
        if (
            isinstance(value, bool)
            or not isinstance(value, int)
            or value < 1
            or value > 200_000
        ):
            raise EvalValidationError("max_tokens override must be from 1 to 200000")
        cleaned["max_tokens"] = value
    if "thinking_level" in raw:
        value = raw["thinking_level"]
        if value not in THINKING_LEVELS:
            raise EvalValidationError("thinking_level override is not valid")
        cleaned["thinking_level"] = value
    return cleaned


def _normalize_judge(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {"enabled": False}
    if not isinstance(raw, dict):
        raise EvalValidationError("judge must be an object")
    enabled = raw.get("enabled", False)
    if not isinstance(enabled, bool):
        raise EvalValidationError("judge.enabled must be true or false")
    provider = _text(raw.get("provider", ""), "judge.provider", max_chars=80).strip()
    if provider and provider not in PROVIDERS:
        raise EvalValidationError(f"judge.provider is not supported: {provider!r}")
    model = _text(raw.get("model", ""), "judge.model", max_chars=200).strip()
    rubric = _text(raw.get("rubric", ""), "judge.rubric", max_chars=4_000).strip()
    pass_score = raw.get("pass_score", 4)
    if (
        isinstance(pass_score, bool)
        or not isinstance(pass_score, (int, float))
        or pass_score < 1
        or pass_score > 5
    ):
        raise EvalValidationError("judge.pass_score must be from 1 to 5")
    if enabled and not rubric:
        raise EvalValidationError("judge.rubric is required when the judge is enabled")
    return {
        "enabled": enabled,
        "provider": provider,
        "model": model,
        "rubric": rubric,
        "pass_score": pass_score,
    }


def normalize_suite(raw: Any, *, source: str = "suite") -> dict[str, Any]:
    """Validate and return a clean copy of one suite document."""
    if not isinstance(raw, dict):
        raise EvalValidationError(f"{source} must be a JSON object")
    unknown = sorted(set(raw) - ALLOWED_SUITE_KEYS)
    if unknown:
        raise EvalValidationError(
            f"{source} has unsupported keys: {', '.join(unknown)}"
        )
    suite: dict[str, Any] = {}
    if "id" in raw:
        suite_id = raw["id"]
        if not isinstance(suite_id, str) or not SUITE_ID_PATTERN.match(suite_id):
            raise EvalValidationError(f"{source} id is not valid")
        suite["id"] = suite_id
    name = _non_empty_text(raw.get("name"), f"{source} name", max_chars=100).strip()
    suite["name"] = name
    if "description" in raw:
        suite["description"] = _text(
            raw["description"],
            f"{source} description",
            max_chars=MAX_DESCRIPTION_CHARS,
        ).strip()
    if "system_prompt" in raw:
        suite["system_prompt"] = _text(
            raw["system_prompt"],
            f"{source} system_prompt",
            max_chars=MAX_SYSTEM_PROMPT_CHARS,
        )
    else:
        suite["system_prompt"] = ""
    suite["settings_overrides"] = _normalize_overrides(raw.get("settings_overrides"))
    suite["judge"] = _normalize_judge(raw.get("judge"))
    cases_raw = raw.get("cases")
    if not isinstance(cases_raw, list) or not cases_raw or len(cases_raw) > MAX_CASES:
        raise EvalValidationError(f"{source} needs 1 to {MAX_CASES} cases")
    cases = [_normalize_case(item, index) for index, item in enumerate(cases_raw)]
    seen: set[str] = set()
    for case in cases:
        if case["id"] in seen:
            raise EvalValidationError(f"{source} has a duplicate case id: {case['id']}")
        seen.add(case["id"])
    suite["cases"] = cases
    return suite


def _suite_entries(base: Path) -> dict[str, Path]:
    """Map normalized paths of JSON files directly inside *base* to their paths.

    The returned paths come from listing the suites folder, never from request
    input, which keeps path construction safe even when the input is hostile.
    Symlinks that resolve outside the suites folder are skipped.
    """
    # Kept as a separate listing helper so suite_path never opens a path built
    # from request input directly.
    entries: dict[str, Path] = {}
    try:
        candidates = sorted(base.glob("*.json"))
    except OSError:
        return entries
    for entry in candidates:
        try:
            if not entry.is_file():
                continue
            resolved = entry.resolve()
        except OSError:
            continue
        if resolved.parent != base:
            continue
        entries[os.path.normpath(str(entry))] = resolved
        entries[os.path.normpath(str(resolved))] = resolved
    return entries


def suite_path(ref: Any, suites_dir: str | Path | None = None) -> Path:
    """Resolve a suite name or path and keep it inside the suites folder."""
    base = Path(suites_dir if suites_dir is not None else SUITES_DIR).resolve()
    if not isinstance(ref, str):
        raise EvalValidationError("A suite name or path is required")
    text = ref.strip()
    if not text or "\x00" in text:
        raise EvalValidationError("A suite name or path is required")
    supplied = Path(text)
    if supplied.name in {".", ".."} or text in {".", ".."}:
        raise EvalValidationError("Suite path must stay inside the suites folder")
    if supplied.is_absolute():
        candidate = supplied
    elif len(supplied.parts) == 1:
        name = text if text.endswith(".json") else f"{text}.json"
        candidate = base / name
    else:
        candidate = PROJECT_ROOT / supplied
    base_text = os.path.normpath(str(base))
    candidate_text = os.path.normpath(str(candidate))
    if not candidate_text.startswith(base_text + os.sep):
        raise EvalValidationError("Suite path must stay inside the suites folder")
    if os.path.splitext(candidate_text)[1] != ".json":
        raise EvalValidationError("A suite file must end with .json")
    entry = _suite_entries(base).get(candidate_text)
    if entry is None:
        raise FileNotFoundError(f"Suite not found: {text}")
    return entry


def load_suite(ref: Any, suites_dir: str | Path | None = None) -> dict[str, Any]:
    """Load and validate one suite from the suites folder."""
    path = suite_path(ref, suites_dir)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise EvalValidationError(f"Could not read the suite: {exc}") from None
    if size > MAX_SUITE_FILE_BYTES:
        raise EvalValidationError("The suite file is too large")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise EvalValidationError(f"Could not parse the suite JSON: {exc}") from None
    suite = normalize_suite(raw, source=path.name)
    suite["id"] = path.stem
    return suite


def list_suites(suites_dir: str | Path | None = None) -> list[dict[str, Any]]:
    """List the suites in the folder with their case counts or parse errors."""
    base = Path(suites_dir if suites_dir is not None else SUITES_DIR).resolve()
    if not base.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(base.glob("*.json")):
        if not path.is_file():
            continue
        try:
            suite = load_suite(str(path), base)
        except (EvalValidationError, OSError) as exc:
            # The API lists suites, so an exception's text (which can include
            # local paths or parser details) stays in the diagnostic log.
            try:
                from core.log import log_event

                log_event(
                    "eval.suite_invalid",
                    "Could not load an evaluation suite",
                    suite=path.name,
                    error=f"{type(exc).__name__}: {exc}",
                )
            except Exception:  # noqa: BLE001 - listing must still answer
                pass
            items.append({"id": path.stem, "error": "suite could not be loaded"})
            continue
        items.append(
            {
                "id": path.stem,
                "name": suite["name"],
                "description": suite.get("description", ""),
                "cases": len(suite["cases"]),
                "judge_enabled": bool(suite["judge"]["enabled"]),
            }
        )
    return items
