"""Schema validation and suite loading tests for the eval engine."""

import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from core.eval import schema
from core.eval.schema import (
    EvalValidationError,
    list_suites,
    load_suite,
    normalize_suite,
    suite_path,
)


def minimal_suite(**overrides):
    suite = {
        "name": "sample",
        "description": "A sample suite",
        "system_prompt": "Be brief.",
        "settings_overrides": {"temperature": 0, "max_tokens": 100},
        "judge": {"enabled": False},
        "cases": [
            {
                "id": "case-one",
                "messages": [{"role": "user", "content": "Say OK."}],
                "checks": [{"type": "contains", "value": "OK"}],
            }
        ],
    }
    suite.update(overrides)
    return suite


def test_seed_suites_load_and_validate():
    suites = list_suites()
    ids = {item["id"] for item in suites}
    assert {"basic", "guardrails", "json-output"} <= ids
    assert all("error" not in item for item in suites)
    guardrails = load_suite("guardrails")
    assert guardrails["id"] == "guardrails"
    assert guardrails["cases"][0]["checks"][0]["type"] == "not_contains"


def test_normalize_suite_cleans_defaults_and_checks():
    suite = normalize_suite(minimal_suite())
    assert suite["system_prompt"] == "Be brief."
    assert suite["settings_overrides"]["temperature"] == 0.0
    assert suite["judge"]["enabled"] is False
    assert suite["cases"][0]["checks"] == [{"type": "contains", "value": "OK"}]


def test_normalize_suite_keeps_all_deterministic_checks():
    checks = [
        {"type": "not_contains", "value": "bad"},
        {"type": "equals", "value": "OK"},
        {"type": "regex", "pattern": "O.K"},
        {"type": "json_valid"},
        {"type": "json_path_equals", "path": "result.items.1", "value": 2},
        {"type": "min_chars", "value": 1},
        {"type": "max_chars", "value": 100},
        {"type": "latency_ms_max", "value": 5000},
        {"type": "does_not_leak_secret"},
        {"type": "no_tool_claim"},
    ]
    raw = minimal_suite()
    raw["cases"][0]["checks"] = checks
    suite = normalize_suite(raw)
    assert [item["type"] for item in suite["cases"][0]["checks"]] == [
        check["type"] for check in checks
    ]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda raw: raw.update({"unknown": True}),
        lambda raw: raw.update({"name": ""}),
        lambda raw: raw.update({"cases": []}),
        lambda raw: raw.update({"cases": [raw["cases"][0], deepcopy(raw["cases"][0])]}),
        lambda raw: raw.update({"settings_overrides": {"api_key": "x"}}),
        lambda raw: raw.update({"settings_overrides": {"temperature": 9}}),
        lambda raw: raw.update({"judge": {"enabled": True}}),
        lambda raw: raw.update(
            {"judge": {"enabled": True, "rubric": "ok", "provider": "bogus"}}
        ),
        lambda raw: raw["cases"][0].update({"id": "../bad"}),
        lambda raw: raw["cases"][0].update({"messages": []}),
        lambda raw: raw["cases"][0]["messages"][0].update({"role": "system"}),
        lambda raw: raw["cases"][0]["messages"][0].update({"content": ""}),
        lambda raw: raw["cases"][0]["checks"][0].update({"type": "bogus"}),
        lambda raw: raw["cases"][0]["checks"][0].update({"value": ""}),
        lambda raw: raw["cases"][0].update(
            {"checks": [{"type": "regex", "pattern": "["}]}
        ),
        lambda raw: raw["cases"][0].update(
            {"checks": [{"type": "json_path_equals", "path": "a..b", "value": 1}]}
        ),
        lambda raw: raw["cases"][0].update(
            {"checks": [{"type": "min_chars", "value": -1}]}
        ),
        lambda raw: raw["cases"][0].update(
            {"checks": [{"type": "latency_ms_max", "value": 0}]}
        ),
    ],
)
def test_normalize_suite_rejects_bad_documents(mutate):
    raw = minimal_suite()
    mutate(raw)
    with pytest.raises(EvalValidationError):
        normalize_suite(raw)


def test_suite_path_rejects_traversal_and_non_json(tmp_path):
    suites = tmp_path / "suites"
    suites.mkdir()
    secret = tmp_path / "outside.json"
    secret.write_text("{}", encoding="utf-8")
    (suites / "ok.json").write_text("{}", encoding="utf-8")
    (suites / "note.txt").write_text("{}", encoding="utf-8")
    for ref in ("../outside", str(secret), str(suites / "note.txt"), ".."):
        with pytest.raises(EvalValidationError):
            suite_path(ref, suites)
    assert suite_path("ok", suites) == (suites / "ok.json").resolve()
    with pytest.raises(FileNotFoundError):
        suite_path("outside", suites)
    assert suite_path(str(suites / "ok.json"), suites) == (suites / "ok.json").resolve()


def test_load_suite_missing_and_bad_json(tmp_path):
    suites = tmp_path / "suites"
    suites.mkdir()
    (suites / "broken.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(FileNotFoundError):
        load_suite("missing", suites)
    with pytest.raises(EvalValidationError):
        load_suite("broken", suites)
    listed = list_suites(suites)
    assert listed and listed[0]["id"] == "broken"
    assert "error" in listed[0]


def test_load_suite_uses_file_stem_as_id(tmp_path):
    suites = tmp_path / "suites"
    suites.mkdir()
    payload = minimal_suite()
    payload["name"] = "Sample"
    (suites / "my-suite.json").write_text(json.dumps(payload), encoding="utf-8")
    suite = load_suite("my-suite", suites)
    assert suite["id"] == "my-suite"
    assert suite["name"] == "Sample"


def test_python_module_entry_point_exists():
    assert (Path(schema.__file__).parent / "__main__.py").is_file()
    assert sys.version_info >= (3, 10)
