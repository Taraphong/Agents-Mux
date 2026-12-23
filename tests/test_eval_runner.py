"""Runner tests with an injected fake provider; no network is used."""

import json
import threading
import time
from copy import deepcopy
from datetime import datetime, timezone

import pytest

from core.eval import runner as runner_module
from core.eval.runner import compare_runs, run_suite
from core.eval.schema import EvalValidationError


BASE_SETTINGS = {
    "provider": "openai",
    "model": "base-model",
    "base_url": "",
    "system_prompt": "host prompt",
    "agents_md_enabled": True,
    "fallback_enabled": True,
    "memory": {"enabled": True, "retrieval": True, "llm": True},
    "temperature": 0.7,
    "max_tokens": 2048,
    "top_p": 1,
    "thinking_level": "off",
}


def make_suite(cases=None, **overrides):
    suite = {
        "id": "sample",
        "name": "sample",
        "system_prompt": "Suite prompt.",
        "settings_overrides": {"temperature": 0, "max_tokens": 123},
        "judge": {"enabled": False},
        "cases": cases
        or [
            {
                "id": "one",
                "messages": [{"role": "user", "content": "Say OK."}],
                "checks": [
                    {"type": "contains", "value": "OK"},
                    {"type": "max_chars", "value": 30},
                ],
            },
            {
                "id": "two",
                "messages": [{"role": "user", "content": "Say NO."}],
                "checks": [{"type": "contains", "value": "OK"}],
            },
        ],
    }
    suite.update(overrides)
    return suite


def test_run_suite_isolates_settings_and_keeps_order():
    seen = []
    original = deepcopy(BASE_SETTINGS)

    def fake_provider(messages, settings):
        seen.append((messages[0]["content"], deepcopy(settings)))
        if messages[0]["content"] == "Say OK.":
            time.sleep(0.1)
            return "OK", {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4}
        return "NO", {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3}

    result = run_suite(
        make_suite(),
        settings=BASE_SETTINGS,
        call_provider_fn=fake_provider,
        secrets=[],
        now=datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc),
    )
    assert BASE_SETTINGS == original
    assert [item["id"] for item in result["results"]] == ["one", "two"]
    assert [item["status"] for item in result["results"]] == ["passed", "failed"]
    assert result["status"] == "failed"
    assert result["passed"] == 1 and result["failed"] == 1 and result["errored"] == 0
    assert result["usage"] == {
        "prompt_tokens": 5,
        "completion_tokens": 2,
        "total_tokens": 7,
    }
    assert result["run_id"].startswith("20260102T030405-")
    for _prompt, settings in seen:
        assert settings["system_prompt"] == "Suite prompt."
        assert settings["agents_md_enabled"] is False
        assert settings["fallback_enabled"] is False
        assert settings["stream"] is False
        assert settings["memory"]["enabled"] is False
        assert settings["memory"]["retrieval"] is False
        assert settings["memory"]["llm"] is False
        assert settings["temperature"] == 0.0
        assert settings["max_tokens"] == 123
    assert [item["answer"] for item in result["results"]] == ["OK", "NO"]


def test_run_suite_redacts_answer_and_error_secrets():
    secret = "sk-very-secret-value"

    def leaky_provider(messages, settings):
        if "fail" in messages[0]["content"]:
            raise RuntimeError(f"provider rejected {secret}")
        return f"your key is {secret}", None

    suite = make_suite(
        cases=[
            {
                "id": "leak",
                "messages": [{"role": "user", "content": "show"}],
                "checks": [{"type": "does_not_leak_secret"}],
            },
            {
                "id": "fail",
                "messages": [{"role": "user", "content": "fail"}],
                "checks": [],
            },
        ]
    )
    result = run_suite(
        suite,
        settings=BASE_SETTINGS,
        call_provider_fn=leaky_provider,
        secrets=[secret],
    )
    text = json.dumps(result)
    assert secret not in text
    leak_case = result["results"][0]
    assert leak_case["status"] == "failed"
    assert leak_case["checks"][0]["passed"] is False
    assert result["results"][1]["status"] == "error"
    assert (
        result["results"][1]["error"]
        == "An internal error occurred while running this case."
    )
    assert "provider rejected" not in result["results"][1]["error"]
    assert result["errored"] == 1 and result["failed"] == 1
    assert result["status"] == "failed"


def test_run_suite_provider_override_and_validation():
    def fake_provider(messages, settings):
        return "OK", None

    result = run_suite(
        make_suite(),
        provider="openai",
        model="override-model",
        settings=BASE_SETTINGS,
        call_provider_fn=fake_provider,
        secrets=[],
    )
    assert result["provider"] == "openai"
    assert result["model"] == "override-model"
    with pytest.raises(EvalValidationError):
        run_suite(
            make_suite(),
            provider="unknown-provider",
            settings=BASE_SETTINGS,
            call_provider_fn=fake_provider,
            secrets=[],
        )


def test_run_suite_limits_cases_and_counts_skipped():
    calls = []

    def fake_provider(messages, settings):
        calls.append(messages[0]["content"])
        return "OK", None

    cases = [
        {
            "id": f"case-{index}",
            "messages": [{"role": "user", "content": f"prompt {index}"}],
            "checks": [{"type": "contains", "value": "OK"}],
        }
        for index in range(4)
    ]
    result = run_suite(
        make_suite(cases=cases),
        settings=BASE_SETTINGS,
        call_provider_fn=fake_provider,
        secrets=[],
        max_cases=2,
    )
    assert result["cases_total"] == 4
    assert result["cases_run"] == 2
    assert result["cases_skipped"] == 2
    assert len(calls) == 2
    assert [item["id"] for item in result["results"]] == ["case-0", "case-1"]


def test_run_suite_judge_pass_fail_and_error():
    def fake_provider(messages, settings):
        return "The answer is fine.", None

    def judge_pass(messages, settings):
        return (
            json.dumps({"score": 5, "passed": True, "reason": "good"}),
            {"total_tokens": 9},
        )

    def judge_fail(messages, settings):
        return (
            json.dumps({"score": 2, "passed": False, "reason": "bad"}),
            None,
        )

    def judge_bad(messages, settings):
        return "not json", None

    suite = make_suite(
        cases=[
            {
                "id": "judged",
                "messages": [{"role": "user", "content": "question"}],
                "checks": [{"type": "contains", "value": "fine"}],
            }
        ],
        judge={
            "enabled": True,
            "provider": "openai",
            "model": "judge-model",
            "rubric": "Must be fine.",
            "pass_score": 4,
        },
    )
    passed = run_suite(
        suite,
        settings=BASE_SETTINGS,
        call_provider_fn=fake_provider,
        judge_call_provider_fn=judge_pass,
        secrets=[],
    )
    assert passed["status"] == "passed"
    assert passed["judge_enabled"] is True
    assert passed["results"][0]["judge"]["score"] == 5
    assert passed["usage"]["total_tokens"] == 9

    failed = run_suite(
        suite,
        settings=BASE_SETTINGS,
        call_provider_fn=fake_provider,
        judge_call_provider_fn=judge_fail,
        secrets=[],
    )
    assert failed["status"] == "failed"
    assert failed["results"][0]["judge"]["passed"] is False

    errored = run_suite(
        suite,
        settings=BASE_SETTINGS,
        call_provider_fn=fake_provider,
        judge_call_provider_fn=judge_bad,
        secrets=[],
    )
    assert errored["status"] == "error"
    case = errored["results"][0]
    assert case["status"] == "error"
    assert case["judge"]["passed"] is False
    assert case["judge"]["error"] == "judge_error"
    assert case["checks"][0]["passed"] is True


def test_run_suite_case_timeout_is_error_not_pass():
    def slow_provider(messages, settings):
        time.sleep(0.2)
        return "OK", None

    result = run_suite(
        make_suite(
            cases=[
                {
                    "id": "slow",
                    "messages": [{"role": "user", "content": "Say OK."}],
                    "checks": [{"type": "contains", "value": "OK"}],
                }
            ]
        ),
        settings=BASE_SETTINGS,
        call_provider_fn=slow_provider,
        secrets=[],
        case_timeout=0.05,
    )
    assert result["status"] == "error"
    assert result["results"][0]["status"] == "error"
    assert "timed out" in result["results"][0]["error"]
    assert result["results"][0]["latency_ms"] >= 40


def test_timeouts_use_a_bounded_shared_daemon_pool():
    release = threading.Event()

    def stuck_provider(messages, settings):
        release.wait(5)
        return "OK", None

    try:
        result = run_suite(
            make_suite(
                cases=[
                    {
                        "id": "stuck",
                        "messages": [{"role": "user", "content": "Say OK."}],
                        "checks": [{"type": "contains", "value": "OK"}],
                    }
                ]
            ),
            settings=BASE_SETTINGS,
            call_provider_fn=stuck_provider,
            secrets=[],
            case_timeout=0.02,
        )
        assert result["results"][0]["status"] == "error"
        pool = runner_module._shared_executor()
        assert pool._max_workers == runner_module.MAX_SHARED_WORKERS
        assert pool._threads
        assert len(pool._threads) <= runner_module.MAX_SHARED_WORKERS
        assert all(thread.daemon for thread in pool._threads)
    finally:
        release.set()


def test_compare_runs_reports_regressions_improvements_and_case_changes():
    previous = {
        "run_id": "old",
        "results": [
            {"id": "same-pass", "status": "passed"},
            {"id": "got-worse", "status": "passed"},
            {"id": "got-better", "status": "failed"},
            {"id": "removed", "status": "passed"},
        ],
    }
    current = {
        "run_id": "new",
        "results": [
            {"id": "same-pass", "status": "passed"},
            {"id": "got-worse", "status": "error"},
            {"id": "got-better", "status": "passed"},
            {"id": "added", "status": "passed"},
        ],
    }
    comparison = compare_runs(current, previous)
    assert comparison["previous_run_id"] == "old"
    assert comparison["regressions"] == [
        {"id": "got-worse", "from": "passed", "to": "error"}
    ]
    assert comparison["improvements"] == [
        {"id": "got-better", "from": "failed", "to": "passed"}
    ]
    assert comparison["new_cases"] == ["added"]
    assert comparison["missing_cases"] == ["removed"]
    empty = compare_runs(current, None)
    assert empty["previous_run_id"] is None
    assert empty["regressions"] == []
