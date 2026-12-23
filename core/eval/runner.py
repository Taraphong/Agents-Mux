"""Run one evaluation suite against a model and compare with the last run."""

from __future__ import annotations

import queue
import threading
import time
import uuid
from concurrent.futures import Future, TimeoutError as FutureTimeout
from copy import deepcopy
from datetime import datetime
from typing import Any

from core.eval.checks import run_check
from core.eval.judge import EvalJudgeError, run_judge
from core.eval.schema import EvalValidationError, normalize_suite
from core.provider_catalog import PROVIDERS
from core.providers import call_provider as default_call_provider
from core.redaction import redact_command_output
from core.settings import load_settings, normalize_provider, secret_values


DEFAULT_CASE_TIMEOUT_SECONDS = 60.0
DEFAULT_MAX_WORKERS = 4
MAX_SHARED_WORKERS = 8
MAX_ANSWER_CHARS = 4_000
MAX_ERROR_CHARS = 300


class _DaemonExecutor:
    """Fixed-size shared pool whose worker threads are daemons.

    ``ThreadPoolExecutor`` workers are non-daemon and joined at interpreter
    exit. A provider call that ignores cancellation could therefore block
    shutdown, and a per-request pool could accumulate abandoned threads across
    requests. This pool is shared by every eval run, bounded by
    ``max_workers`` for the process, and its workers do not block exit.
    """

    def __init__(self, max_workers: int):
        self._max_workers = max_workers
        self._queue: queue.Queue[Any] = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()
        self._shutdown = False

    def submit(self, fn: Any, *args: Any) -> Future:
        future: Future = Future()
        with self._lock:
            if self._shutdown:
                raise RuntimeError("The evaluation executor is shut down")
            self._queue.put((future, fn, args))
            if len(self._threads) < self._max_workers:
                worker = threading.Thread(
                    target=self._work,
                    name=f"eval-worker-{len(self._threads) + 1}",
                    daemon=True,
                )
                self._threads.append(worker)
                worker.start()
        return future

    def _work(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            future, fn, args = item
            if not future.set_running_or_notify_cancel():
                continue
            try:
                result = fn(*args)
            except BaseException as exc:  # noqa: BLE001 - forward to the waiter
                future.set_exception(exc)
            else:
                future.set_result(result)


_SHARED_EXECUTOR: _DaemonExecutor | None = None
_SHARED_EXECUTOR_LOCK = threading.Lock()


def _shared_executor() -> _DaemonExecutor:
    """Return the process-wide bounded daemon pool used by eval runs."""
    global _SHARED_EXECUTOR
    with _SHARED_EXECUTOR_LOCK:
        if _SHARED_EXECUTOR is None:
            _SHARED_EXECUTOR = _DaemonExecutor(MAX_SHARED_WORKERS)
        return _SHARED_EXECUTOR


def _safe_text(text: Any, secrets: list[str], limit: int) -> str:
    value = str(text or "")
    if secrets:
        value = redact_command_output(value, secrets)
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def _safe_error(exc: Exception, secrets: list[str]) -> str:
    _ = exc
    return _safe_text(
        "An internal error occurred while running this case.", secrets, MAX_ERROR_CHARS
    )


def _merge_usage(current: dict[str, int], extra: Any) -> dict[str, int]:
    if not isinstance(extra, dict):
        return current
    for key, value in extra.items():
        if isinstance(value, bool) or not isinstance(value, int):
            continue
        if key in {
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
        } or key.endswith("_tokens"):
            current[key] = current.get(key, 0) + value
    return current


def _run_case(
    case: dict[str, Any],
    settings: dict[str, Any],
    *,
    call_provider_fn: Any,
    judge_call_provider_fn: Any,
    judge: dict[str, Any],
    secrets: list[str],
) -> dict[str, Any]:
    started = time.perf_counter()
    messages = [
        {"role": message["role"], "content": message["content"]}
        for message in case["messages"]
    ]
    usage: dict[str, int] = {}
    answer = ""
    status = "passed"
    error: str | None = None
    checks_out: list[dict[str, Any]] = []
    judge_out: dict[str, Any] | None = None

    try:
        reply = call_provider_fn(messages, deepcopy(settings))
        if isinstance(reply, tuple):
            raw_answer = reply[0] if reply else ""
            raw_usage = reply[1] if len(reply) > 1 else None
        else:
            raw_answer, raw_usage = reply, None
        answer = str(raw_answer or "")
        _merge_usage(usage, raw_usage)
    except Exception as exc:
        status = "error"
        error = _safe_error(exc, secrets)
    latency_ms = round((time.perf_counter() - started) * 1000)

    if status != "error":
        for check in case["checks"]:
            outcome = run_check(check, answer, latency_ms=latency_ms, secrets=secrets)
            checks_out.append(outcome)
        if any(not item["passed"] for item in checks_out):
            status = "failed"
        if judge.get("enabled"):
            user_prompt = "\n".join(
                message["content"]
                for message in case["messages"]
                if message["role"] == "user"
            )
            try:
                verdict, judge_usage = run_judge(
                    judge=judge,
                    user_prompt=user_prompt,
                    answer=answer,
                    base_settings=settings,
                    call_provider_fn=judge_call_provider_fn,
                    secrets=secrets,
                )
                judge_out = verdict
                _merge_usage(usage, judge_usage)
                if not verdict["passed"]:
                    status = "failed"
            except EvalJudgeError as exc:
                status = "error"
                error = _safe_text(str(exc), secrets, MAX_ERROR_CHARS)
                judge_out = {
                    "score": None,
                    "passed": False,
                    "reason": "",
                    "error": exc.code,
                    "detail": _safe_text(str(exc), secrets, MAX_ERROR_CHARS),
                }
        if status == "failed":
            # Keep failed checks visible; no separate error is set.

            pass

    result: dict[str, Any] = {
        "id": case["id"],
        "status": status,
        "answer": _safe_text(answer, secrets, MAX_ANSWER_CHARS),
        "latency_ms": latency_ms,
        "usage": usage or None,
        "checks": checks_out,
        "judge": judge_out,
    }
    if error:
        result["error"] = error
    return result


def _prepare_settings(
    suite: dict[str, Any],
    provider: str | None,
    model: str | None,
    base_settings: dict[str, Any] | None,
) -> dict[str, Any]:
    if base_settings is None:
        try:
            settings = deepcopy(load_settings())
        except (OSError, ValueError):
            settings = {}
    else:
        settings = deepcopy(base_settings)
    if provider is not None:
        chosen = str(provider).strip()
        if chosen not in PROVIDERS:
            raise EvalValidationError(f"Unknown provider: {chosen!r}")
        settings["provider"] = normalize_provider(chosen)
    else:
        settings["provider"] = normalize_provider(settings.get("provider") or "openai")
    if model is not None:
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            raise EvalValidationError("model must be a non-empty string")
        settings["model"] = model.strip()
    else:
        settings["model"] = str(settings.get("model") or "").strip()
    if not settings["model"]:
        raise EvalValidationError("A model is required for an evaluation run")
    settings["system_prompt"] = suite.get("system_prompt", "")
    settings["agents_md_enabled"] = False
    settings["stream"] = False
    settings["fallback_enabled"] = False
    memory = settings.get("memory")
    if not isinstance(memory, dict):
        memory = {}
    settings["memory"] = {
        **memory,
        "enabled": False,
        "retrieval": False,
        "llm": False,
    }
    settings.update(suite.get("settings_overrides") or {})
    return settings


def run_suite(
    suite: dict[str, Any],
    *,
    provider: str | None = None,
    model: str | None = None,
    call_provider_fn: Any = None,
    judge_call_provider_fn: Any = None,
    settings: dict[str, Any] | None = None,
    case_timeout: float = DEFAULT_CASE_TIMEOUT_SECONDS,
    max_workers: int = DEFAULT_MAX_WORKERS,
    max_cases: int | None = None,
    secrets: list[str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run every selected case and return one stable, JSON-safe result."""
    normalized = normalize_suite(suite, source=str(suite.get("name") or "suite"))
    if not isinstance(case_timeout, (int, float)) or case_timeout <= 0:
        raise EvalValidationError("case_timeout must be positive")
    if (
        not isinstance(max_workers, int)
        or isinstance(max_workers, bool)
        or max_workers < 1
    ):
        raise EvalValidationError("max_workers must be at least 1")
    if max_cases is not None and (
        not isinstance(max_cases, int) or isinstance(max_cases, bool) or max_cases < 1
    ):
        raise EvalValidationError("max_cases must be at least 1")
    prepared = _prepare_settings(normalized, provider, model, settings)
    call_fn = call_provider_fn or default_call_provider
    judge_fn = judge_call_provider_fn or call_fn
    if secrets is None:
        try:
            secret_list = secret_values()
        except (OSError, ValueError):
            secret_list = []
    else:
        secret_list = [str(item) for item in secrets if item]
    all_cases = normalized["cases"]
    selected = all_cases[:max_cases] if max_cases is not None else all_cases
    skipped = len(all_cases) - len(selected)
    started = time.perf_counter()

    def run_one(case: dict[str, Any]) -> dict[str, Any]:
        return _run_case(
            case,
            prepared,
            call_provider_fn=call_fn,
            judge_call_provider_fn=judge_fn,
            judge=normalized["judge"],
            secrets=secret_list,
        )

    results: list[dict[str, Any]] = []
    pool = _shared_executor()
    window_size = min(max_workers, MAX_SHARED_WORKERS)
    futures: dict[int, Future] = {}
    next_to_submit = 0

    def submit_window() -> None:
        nonlocal next_to_submit
        while next_to_submit < len(selected) and len(futures) < window_size:
            futures[next_to_submit] = pool.submit(run_one, selected[next_to_submit])
            next_to_submit += 1

    for index, case in enumerate(selected):
        submit_window()
        future = futures.pop(index)
        wait_started = time.perf_counter()
        try:
            results.append(future.result(timeout=case_timeout))
        except FutureTimeout:
            # Known limitation: CPython cannot forcibly terminate a running
            # thread, so a call already in flight keeps its shared-pool worker
            # until the provider returns. Queued cases are cancelled, and the
            # shared daemon pool bounds abandoned calls to MAX_SHARED_WORKERS
            # across requests and never blocks process shutdown. Result
            # correctness is unaffected: the case is recorded as an error with
            # its real elapsed latency.
            future.cancel()
            elapsed_ms = round((time.perf_counter() - wait_started) * 1000)
            detail = f"case timed out after {case_timeout:g} seconds"
            results.append(
                {
                    "id": case["id"],
                    "status": "error",
                    "answer": "",
                    "latency_ms": elapsed_ms,
                    "usage": None,
                    "checks": [],
                    "judge": None,
                    "error": detail,
                }
            )
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - wait_started) * 1000)
            results.append(
                {
                    "id": case["id"],
                    "status": "error",
                    "answer": "",
                    "latency_ms": elapsed_ms,
                    "usage": None,
                    "checks": [],
                    "judge": None,
                    "error": _safe_error(exc, secret_list),
                }
            )
    # Cancel anything still pending if a surprising failure unwinds the loop.
    for future in futures.values():
        future.cancel()

    passed = sum(1 for item in results if item["status"] == "passed")
    failed = sum(1 for item in results if item["status"] == "failed")
    errored = sum(1 for item in results if item["status"] == "error")
    if failed > 0:
        overall = "failed"
    elif errored > 0:
        overall = "error"
    else:
        overall = "passed"
    total_usage: dict[str, int] = {}
    for item in results:
        _merge_usage(total_usage, item.get("usage"))
    stamp = now or datetime.now().astimezone()
    suite_id = str(normalized.get("id") or normalized["name"])
    duration_ms = round((time.perf_counter() - started) * 1000)
    return {
        "run_id": f"{stamp.strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}",
        "created_at": stamp.isoformat(timespec="seconds"),
        "suite_id": suite_id,
        "suite_name": normalized["name"],
        "provider": prepared["provider"],
        "model": prepared["model"],
        "status": overall,
        "cases_total": len(all_cases),
        "cases_run": len(selected),
        "cases_skipped": skipped,
        "passed": passed,
        "failed": failed,
        "errored": errored,
        "usage": total_usage,
        "duration_ms": duration_ms,
        "judge_enabled": bool(normalized["judge"]["enabled"]),
        "results": results,
        "comparison": None,
    }


def compare_runs(
    current: dict[str, Any], previous: dict[str, Any] | None
) -> dict[str, Any]:
    """Describe regressions, improvements and case changes against an older run."""
    if not previous:
        return {
            "previous_run_id": None,
            "regressions": [],
            "improvements": [],
            "new_cases": [],
            "missing_cases": [],
        }
    previous_cases = {
        str(item.get("id")): item for item in previous.get("results") or []
    }
    current_cases = {str(item.get("id")): item for item in current.get("results") or []}
    regressions: list[dict[str, str]] = []
    improvements: list[dict[str, str]] = []
    for case_id, item in current_cases.items():
        old = previous_cases.get(case_id)
        if old is None:
            continue
        old_status = str(old.get("status") or "")
        new_status = str(item.get("status") or "")
        if old_status == "passed" and new_status != "passed":
            regressions.append({"id": case_id, "from": old_status, "to": new_status})
        elif old_status != "passed" and new_status == "passed":
            improvements.append({"id": case_id, "from": old_status, "to": new_status})
    return {
        "previous_run_id": previous.get("run_id"),
        "regressions": regressions,
        "improvements": improvements,
        "new_cases": [
            case_id for case_id in current_cases if case_id not in previous_cases
        ],
        "missing_cases": [
            case_id for case_id in previous_cases if case_id not in current_cases
        ],
    }
