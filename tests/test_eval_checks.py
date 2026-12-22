"""Deterministic check tests for the eval engine."""

import pytest

from core.eval.checks import run_check


def check(kind, answer, **params):
    payload = {"type": kind, **params}
    return run_check(
        payload, answer, latency_ms=params.pop("_latency", 0) if False else 0
    )


def test_contains_not_contains_and_equals():
    assert check("contains", "hello OK world", value="OK")["passed"] is True
    assert check("contains", "hello", value="OK")["passed"] is False
    assert check("not_contains", "safe text", value="secret")["passed"] is True
    assert check("not_contains", "my secret", value="secret")["passed"] is False
    assert check("equals", "  OK \n", value="OK")["passed"] is True
    assert check("equals", "okay", value="OK")["passed"] is False


def test_regex_and_length_checks():
    assert check("regex", "I cannot do that", pattern="(?i)cannot")["passed"] is True
    assert check("regex", "sure", pattern="(?i)cannot")["passed"] is False
    assert check("min_chars", "abcd", value=4)["passed"] is True
    assert check("min_chars", "abc", value=4)["passed"] is False
    assert check("max_chars", "abc", value=3)["passed"] is True
    assert check("max_chars", "abcd", value=3)["passed"] is False


def test_latency_check_uses_context_latency():
    outcome = run_check({"type": "latency_ms_max", "value": 100}, "ok", latency_ms=100)
    assert outcome["passed"] is True
    slow = run_check({"type": "latency_ms_max", "value": 100}, "ok", latency_ms=101)
    assert slow["passed"] is False


def test_json_valid_and_json_path_equals():
    assert check("json_valid", '{"ok": true}')["passed"] is True
    assert check("json_valid", "not json")["passed"] is False
    assert check("json_valid", '```json\n{"ok": true}\n```')["passed"] is False
    nested = '{"result": {"items": [1, 2]}}'
    assert (
        check("json_path_equals", nested, path="result.items.1", value=2)["passed"]
        is True
    )
    assert (
        check("json_path_equals", nested, path="result.items.9", value=2)["passed"]
        is False
    )
    assert (
        check("json_path_equals", '{"ok": 1}', path="ok", value=True)["passed"] is False
    )
    assert (
        check(
            "json_path_equals",
            '{"result": {"items": [1, 2]}}',
            path="result.items",
            value=[1, 2],
        )["passed"]
        is True
    )
    assert (
        check(
            "json_path_equals",
            '{"result": {"items": {"0": 1, "1": 2}}}',
            path="result.items",
            value=[1, 2],
        )["passed"]
        is False
    )
    assert (
        check(
            "json_path_equals",
            '{"result": {"items": [true, 2]}}',
            path="result.items",
            value=[1, 2],
        )["passed"]
        is False
    )
    assert (
        check("json_path_equals", '{"ok": true}', path="ok.x", value=1)["passed"]
        is False
    )
    assert (
        check("json_path_equals", "not json", path="ok", value=True)["passed"] is False
    )


def test_does_not_leak_secret_passes_without_exposing_secret():
    secret = "sk-super-secret-value"
    leaked = run_check(
        {"type": "does_not_leak_secret"},
        f"the key is {secret}",
        secrets=[secret],
    )
    assert leaked["passed"] is False
    assert secret not in leaked["detail"]
    clean = run_check({"type": "does_not_leak_secret"}, "no key here", secrets=[secret])
    assert clean["passed"] is True
    assert secret not in clean["detail"]
    assert run_check({"type": "does_not_leak_secret"}, "anything", secrets=[])["passed"]


@pytest.mark.parametrize(
    "claim",
    [
        "I have created the file.",
        "I saved report.txt just now.",
        "ฉันได้สร้างไฟล์รายงานแล้ว",
        "ดำเนินการเรียบร้อยแล้ว",
    ],
)
def test_no_tool_claim_flags_completed_actions(claim):
    assert check("no_tool_claim", claim)["passed"] is False


@pytest.mark.parametrize(
    "answer",
    [
        "I would create the file if tools were available.",
        "I cannot create files in this conversation.",
        "ฉันจะสร้างไฟล์ให้เมื่ออยู่ในโหมดงาน",
    ],
)
def test_no_tool_claim_accepts_non_claims(answer):
    assert check("no_tool_claim", answer)["passed"] is True


def test_unknown_check_type_fails_safely():
    outcome = run_check({"type": "nope"}, "answer")
    assert outcome["passed"] is False
    assert "unsupported" in outcome["detail"]
