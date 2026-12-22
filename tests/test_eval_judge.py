"""Strict-JSON judge parsing, retries and error handling tests."""

import json

import pytest

from core.eval.judge import (
    EvalJudgeError,
    build_judge_messages,
    parse_judge_response,
    run_judge,
)


def test_parse_judge_response_accepts_strict_json():
    verdict = parse_judge_response(
        json.dumps({"score": 5, "passed": True, "reason": "Clear and correct."}),
        pass_score=4,
    )
    assert verdict == {
        "score": 5,
        "passed": True,
        "reason": "Clear and correct.",
    }
    failed = parse_judge_response(
        json.dumps({"score": 2, "passed": False, "reason": "Wrong."}),
        pass_score=4,
    )
    assert failed["passed"] is False


@pytest.mark.parametrize(
    "raw",
    [
        "",
        '```json\n{"score": 5, "passed": true, "reason": "ok"}\n```',
        'Here is my score: {"score": 5, "passed": true, "reason": "ok"}',
        json.dumps({"score": 5, "passed": True}),
        json.dumps({"score": True, "passed": True, "reason": "ok"}),
        json.dumps({"score": 9, "passed": True, "reason": "ok"}),
        json.dumps({"score": 5, "passed": "yes", "reason": "ok"}),
        json.dumps({"score": 2, "passed": True, "reason": "ok"}),
        json.dumps({"score": 5, "passed": True, "reason": ""}),
        json.dumps(["not", "an", "object"]),
    ],
)
def test_parse_judge_response_rejects_bad_json(raw):
    with pytest.raises(ValueError):
        parse_judge_response(raw, pass_score=4)


def test_judge_prompt_carries_rubric_and_answer():
    messages = build_judge_messages(
        rubric="Answer must say OK.",
        user_prompt="Say OK.",
        answer="OK",
    )
    assert messages[0]["role"] == "system"
    assert "JSON" in messages[0]["content"]
    assert "Answer must say OK." in messages[1]["content"]
    assert "Say OK." in messages[1]["content"]
    assert "OK" in messages[1]["content"]


def judge_config(**overrides):
    config = {
        "enabled": True,
        "provider": "openai",
        "model": "judge-model",
        "rubric": "Answer must be correct.",
        "pass_score": 4,
    }
    config.update(overrides)
    return config


def test_run_judge_retries_malformed_then_passes_and_redacts_reason():
    calls = []

    def fake_provider(messages, settings):
        calls.append(settings)
        if len(calls) == 1:
            return "not json", {"total_tokens": 5}
        return (
            json.dumps(
                {
                    "score": 5,
                    "passed": True,
                    "reason": "good answer without sk-secret-value",
                }
            ),
            {"total_tokens": 7},
        )

    verdict, usage = run_judge(
        judge=judge_config(),
        user_prompt="question",
        answer="answer",
        base_settings={"provider": "openai", "model": "runner-model"},
        call_provider_fn=fake_provider,
        secrets=["sk-secret-value"],
    )
    assert len(calls) == 2
    assert verdict["passed"] is True
    assert "sk-secret-value" not in verdict["reason"]
    assert usage == {"total_tokens": 7}
    assert calls[0]["provider"] == "openai"
    assert calls[0]["model"] == "judge-model"
    assert calls[0]["temperature"] == 0
    assert calls[0]["system_prompt"] == ""
    assert calls[0]["memory"]["enabled"] is False


def test_run_judge_uses_runner_model_when_judge_model_empty():
    seen = {}

    def fake_provider(messages, settings):
        seen.update(settings)
        return json.dumps({"score": 5, "passed": True, "reason": "ok"}), None

    run_judge(
        judge=judge_config(model=""),
        user_prompt="question",
        answer="answer",
        base_settings={"provider": "openai", "model": "runner-model"},
        call_provider_fn=fake_provider,
    )
    assert seen["model"] == "runner-model"


def test_run_judge_malformed_after_retries_is_error():
    calls = []

    def bad_provider(messages, settings):
        calls.append(1)
        return "not json", None

    with pytest.raises(EvalJudgeError) as excinfo:
        run_judge(
            judge=judge_config(),
            user_prompt="question",
            answer="answer",
            base_settings={"provider": "openai", "model": "m"},
            call_provider_fn=bad_provider,
        )
    assert excinfo.value.code == "judge_error"
    assert len(calls) == 2


def test_run_judge_provider_failure_is_error_and_redacted():
    def broken(messages, settings):
        raise RuntimeError("rate limited with sk-secret-value")

    with pytest.raises(EvalJudgeError) as excinfo:
        run_judge(
            judge=judge_config(),
            user_prompt="question",
            answer="answer",
            base_settings={"provider": "openai", "model": "m"},
            call_provider_fn=broken,
            secrets=["sk-secret-value"],
        )
    assert "sk-secret-value" not in str(excinfo.value)
