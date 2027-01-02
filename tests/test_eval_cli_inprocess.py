"""In-process tests for the core.eval command line."""

import json
import runpy
import sys

import pytest

from core.eval import __main__ as eval_cli
from core.eval.schema import EvalValidationError


def sample_result(**overrides):
    result = {
        "run_id": "run-1",
        "suite_id": "basic",
        "suite_name": "Basic",
        "provider": "openai",
        "model": "model-a",
        "status": "passed",
        "cases_total": 2,
        "cases_run": 2,
        "passed": 1,
        "failed": 0,
        "errored": 0,
        "duration_ms": 12,
        "usage": {"total_tokens": 30, "prompt_tokens": 20},
        "results": [],
        "comparison": None,
    }
    result.update(overrides)
    return result


def test_status_counts_formats_the_run_summary():
    text = eval_cli._status_counts(sample_result(failed=1, errored=2))
    assert text == (
        "status=passed passed=1 failed=1 errored=2 cases=2/2 duration_ms=12"
    )


def test_print_run_prints_usage_results_checks_judge_and_comparison(capsys):
    result = sample_result(
        results=[
            {
                "id": "case-1",
                "status": "failed",
                "latency_ms": 5,
                "error": "boom",
                "checks": [
                    {"type": "contains", "passed": True, "detail": "ok"},
                    {"type": "contains", "passed": False, "detail": "missing word"},
                ],
                "judge": {"passed": False, "score": 2, "reason": "unclear"},
            },
            {
                "id": "case-2",
                "status": "errored",
                "latency_ms": 1,
                "judge": {"passed": False, "error": "timeout", "detail": "late"},
            },
            {
                "id": "case-3",
                "status": "passed",
                "latency_ms": 1,
                "judge": {"passed": False, "error": "no detail"},
            },
            {
                "id": "case-4",
                "status": "passed",
                "latency_ms": 0,
                "judge": {"passed": True},
            },
            {
                "id": "case-5",
                "status": "passed",
                "latency_ms": 0,
                "judge": "not-a-dict",
            },
        ],
        comparison={
            "previous_run_id": "run-0",
            "regressions": [{"id": "case-1", "from": "passed", "to": "failed"}],
            "improvements": [{"id": "case-2"}],
        },
    )

    eval_cli._print_run(result)
    out = capsys.readouterr().out

    assert "Run: run-1" in out
    assert "Suite: Basic (basic) | Provider: openai | Model: model-a" in out
    assert "Usage: prompt_tokens=20, total_tokens=30" in out
    assert "[failed] case-1 (5 ms)" in out
    assert "error: boom" in out
    assert "failed contains: missing word" in out
    assert "failed contains: ok" not in out
    assert "judge failed: score=2 reason=unclear" in out
    assert "judge error: late" in out
    assert "judge error: no detail" in out
    assert "Compared with run-0: 1 regression(s), 1 improvement(s)" in out
    assert "regression: case-1 passed -> failed" in out


def test_print_run_without_optional_fields(capsys):
    eval_cli._print_run(
        sample_result(usage=None, results=None, comparison={"regressions": []})
    )
    out = capsys.readouterr().out
    assert "Usage:" not in out
    assert "Compared with" not in out


def test_print_json_writes_indented_json(capsys):
    eval_cli._print_json({"b": 2, "a": [1]})
    out = capsys.readouterr().out
    assert json.loads(out) == {"b": 2, "a": [1]}
    assert "\n" in out


def test_cmd_list_handles_an_empty_catalog(monkeypatch, capsys):
    monkeypatch.setattr(eval_cli.schema, "list_suites", lambda: [])
    assert eval_cli._cmd_list(eval_cli.build_parser().parse_args(["list"])) == 0
    assert "No suites found" in capsys.readouterr().out


def test_cmd_list_prints_errors_and_judge_flag(monkeypatch, capsys):
    suites = [
        {"id": "broken", "error": "bad json"},
        {"id": "basic", "name": "Basic", "cases": 2, "judge_enabled": True},
        {"id": "plain", "name": "Plain", "cases": 1},
    ]
    monkeypatch.setattr(eval_cli.schema, "list_suites", lambda: suites)
    args = eval_cli.build_parser().parse_args(["list"])
    assert eval_cli._cmd_list(args) == 0
    out = capsys.readouterr().out
    assert "broken: ERROR bad json" in out
    assert "basic: Basic (2 case(s) judge)" in out
    assert "plain: Plain (1 case(s))" in out


def test_cmd_list_json_output(monkeypatch, capsys):
    suites = [{"id": "basic"}]
    monkeypatch.setattr(eval_cli.schema, "list_suites", lambda: suites)
    args = eval_cli.build_parser().parse_args(["list", "--json"])
    assert eval_cli._cmd_list(args) == 0
    assert json.loads(capsys.readouterr().out) == {"items": suites}


def test_cmd_run_reports_a_missing_or_invalid_suite(monkeypatch, capsys):
    def raise_file(_suite):
        raise FileNotFoundError("missing suite")

    monkeypatch.setattr(eval_cli.schema, "load_suite", raise_file)
    args = eval_cli.build_parser().parse_args(["run", "missing"])
    assert eval_cli._cmd_run(args) == 2
    assert "Error: missing suite" in capsys.readouterr().err

    def raise_validation(_suite):
        raise EvalValidationError("bad suite")

    monkeypatch.setattr(eval_cli.schema, "load_suite", raise_validation)
    assert eval_cli._cmd_run(args) == 2
    assert "bad suite" in capsys.readouterr().err


def test_cmd_run_reports_runner_errors(monkeypatch, capsys):
    monkeypatch.setattr(eval_cli.schema, "load_suite", lambda _suite: {"id": "basic"})

    def explode(*_args, **_kwargs):
        raise EvalValidationError("runner rejected")

    monkeypatch.setattr(eval_cli.runner, "run_suite", explode)
    args = eval_cli.build_parser().parse_args(["run", "basic"])
    assert eval_cli._cmd_run(args) == 2
    assert "runner rejected" in capsys.readouterr().err


def test_cmd_run_reports_save_errors(monkeypatch, capsys):
    monkeypatch.setattr(eval_cli.schema, "load_suite", lambda _suite: {"id": "basic"})
    monkeypatch.setattr(
        eval_cli.runner, "run_suite", lambda *_a, **_k: {"status": "passed"}
    )

    def fail_save(_result):
        raise OSError("disk full")

    monkeypatch.setattr(eval_cli.store, "save_run", fail_save)
    args = eval_cli.build_parser().parse_args(["run", "basic"])
    assert eval_cli._cmd_run(args) == 2
    assert "could not save the run: disk full" in capsys.readouterr().err


def test_cmd_run_passes_overrides_and_reports_status(monkeypatch, capsys):
    seen = {}
    suite = {"id": "basic"}

    def load(suite_arg):
        seen["suite_arg"] = suite_arg
        return suite

    def run(suite_arg, **kwargs):
        seen["run"] = (suite_arg, kwargs)
        return sample_result(status="failed")

    monkeypatch.setattr(eval_cli.schema, "load_suite", load)
    monkeypatch.setattr(eval_cli.runner, "run_suite", run)
    saved = {}

    def save(result):
        saved["result"] = result
        return {**result, "saved": True}

    monkeypatch.setattr(eval_cli.store, "save_run", save)
    args = eval_cli.build_parser().parse_args(
        [
            "run",
            "basic",
            "--provider",
            "gemini",
            "--model",
            "m2",
            "--max-cases",
            "3",
            "--json",
        ]
    )

    assert eval_cli._cmd_run(args) == 1
    assert seen == {
        "suite_arg": "basic",
        "run": (suite, {"provider": "gemini", "model": "m2", "max_cases": 3}),
    }
    assert saved["result"]["status"] == "failed"
    payload = json.loads(capsys.readouterr().out)
    assert payload["saved"] is True


def test_cmd_run_returns_zero_for_a_passing_run(monkeypatch, capsys):
    monkeypatch.setattr(eval_cli.schema, "load_suite", lambda _suite: {"id": "basic"})
    monkeypatch.setattr(
        eval_cli.runner, "run_suite", lambda *_a, **_k: sample_result(status="passed")
    )
    monkeypatch.setattr(eval_cli.store, "save_run", lambda result: result)
    args = eval_cli.build_parser().parse_args(["run", "basic"])
    assert eval_cli._cmd_run(args) == 0
    assert "Run: run-1" in capsys.readouterr().out


def test_cmd_show_reports_errors(monkeypatch, capsys):
    def raise_missing(_run_id):
        raise FileNotFoundError("no such run")

    monkeypatch.setattr(eval_cli.store, "load_run", raise_missing)
    args = eval_cli.build_parser().parse_args(["show", "missing"])
    assert eval_cli._cmd_show(args) == 2
    assert "no such run" in capsys.readouterr().err

    def raise_value(_run_id):
        raise ValueError("corrupt run")

    monkeypatch.setattr(eval_cli.store, "load_run", raise_value)
    assert eval_cli._cmd_show(args) == 2
    assert "corrupt run" in capsys.readouterr().err


def test_cmd_show_prints_human_and_json_output(monkeypatch, capsys):
    monkeypatch.setattr(eval_cli.store, "load_run", lambda _run_id: sample_result())
    args = eval_cli.build_parser().parse_args(["show", "run-1"])
    assert eval_cli._cmd_show(args) == 0
    assert "Run: run-1" in capsys.readouterr().out

    json_args = eval_cli.build_parser().parse_args(["show", "run-1", "--json"])
    assert eval_cli._cmd_show(json_args) == 0
    assert json.loads(capsys.readouterr().out)["run_id"] == "run-1"


def test_main_dispatches_to_the_selected_command(monkeypatch):
    monkeypatch.setattr(eval_cli.schema, "list_suites", lambda: [])
    assert eval_cli.main(["list"]) == 0


def test_build_parser_requires_a_command(capsys):
    with pytest.raises(SystemExit):
        eval_cli.build_parser().parse_args([])
    assert "usage:" in capsys.readouterr().err


def test_module_entry_point_runs_main(monkeypatch, capsys):
    monkeypatch.setattr(eval_cli.schema, "list_suites", lambda: [])
    monkeypatch.setattr(sys, "argv", ["core.eval", "list"])
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("core.eval", run_name="__main__")
    assert excinfo.value.code == 0
    assert "No suites found" in capsys.readouterr().out
