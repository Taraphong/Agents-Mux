"""Validation, check and runner edge cases for the eval engine."""

import threading
import time
from pathlib import Path

import pytest

from core.eval import checks, runner, schema
from core.eval.schema import EvalValidationError


def base_suite(**overrides):
    suite = {
        "name": "Basic suite",
        "cases": [
            {
                "id": "case-1",
                "messages": [{"role": "user", "content": "hello"}],
                "checks": [],
            }
        ],
    }
    suite.update(overrides)
    return suite


def test_schema_primitive_helpers():
    assert schema._is_int(3) is True
    assert schema._is_int(True) is False
    with pytest.raises(EvalValidationError, match="must be a string"):
        schema._text(5, "field")


def test_schema_rejects_bad_case_and_checks():
    with pytest.raises(EvalValidationError, match=r"cases\[0\] must be an object"):
        schema.normalize_suite(base_suite(cases=["bad"]))
    with pytest.raises(EvalValidationError, match="needs a value"):
        schema.normalize_suite(
            base_suite(
                cases=[
                    {
                        "id": "c1",
                        "messages": [{"role": "user", "content": "hi"}],
                        "checks": [{"type": "json_path_equals", "path": "a.b"}],
                    }
                ]
            )
        )
    with pytest.raises(EvalValidationError, match="not JSON data"):
        schema.normalize_suite(
            base_suite(
                cases=[
                    {
                        "id": "c1",
                        "messages": [{"role": "user", "content": "hi"}],
                        "checks": [
                            {
                                "type": "json_path_equals",
                                "path": "a",
                                "value": object(),
                            }
                        ],
                    }
                ]
            )
        )
    with pytest.raises(EvalValidationError, match="larger than allowed"):
        schema.normalize_suite(
            base_suite(
                cases=[
                    {
                        "id": "c1",
                        "messages": [{"role": "user", "content": "hi"}],
                        "checks": [
                            {
                                "type": "json_path_equals",
                                "path": "a",
                                "value": "x" * (schema.MAX_TEXT_CHARS + 1),
                            }
                        ],
                    }
                ]
            )
        )


def test_schema_overrides_validation():
    assert schema.normalize_suite(base_suite())["system_prompt"] == ""
    assert schema.normalize_suite(
        base_suite(settings_overrides={"top_p": 0.5, "thinking_level": "high"})
    )["settings_overrides"] == {"top_p": 0.5, "thinking_level": "high"}
    with pytest.raises(
        EvalValidationError, match="settings_overrides must be an object"
    ):
        schema.normalize_suite(base_suite(settings_overrides=[]))
    with pytest.raises(EvalValidationError, match="top_p override"):
        schema.normalize_suite(base_suite(settings_overrides={"top_p": 1.5}))
    with pytest.raises(EvalValidationError, match="max_tokens override"):
        schema.normalize_suite(base_suite(settings_overrides={"max_tokens": 0}))
    with pytest.raises(EvalValidationError, match="thinking_level"):
        schema.normalize_suite(base_suite(settings_overrides={"thinking_level": "max"}))


def test_schema_judge_and_source_validation():
    assert schema.normalize_suite(base_suite())["judge"] == {"enabled": False}
    with pytest.raises(EvalValidationError, match="source must be a JSON object"):
        schema.normalize_suite([], source="source")
    with pytest.raises(EvalValidationError, match="source id is not valid"):
        schema.normalize_suite(base_suite(id="Bad Id"), source="source")
    with pytest.raises(EvalValidationError, match="judge must be an object"):
        schema.normalize_suite(base_suite(judge="bad"))
    with pytest.raises(EvalValidationError, match="judge.enabled"):
        schema.normalize_suite(base_suite(judge={"enabled": "yes"}))
    with pytest.raises(EvalValidationError, match="pass_score"):
        schema.normalize_suite(base_suite(judge={"pass_score": 9}))


def test_schema_suite_directory_edge_cases(tmp_path, monkeypatch):
    (tmp_path / "folder.json").mkdir()
    assert schema._suite_entries(tmp_path) == {}

    real_glob = Path.glob

    def explode(self, pattern):
        if str(self) == str(tmp_path):
            raise OSError("cannot list")
        return real_glob(self, pattern)

    monkeypatch.setattr(Path, "glob", explode)
    assert schema._suite_entries(tmp_path) == {}
    monkeypatch.undo()

    with pytest.raises(EvalValidationError, match="suite name or path is required"):
        schema.suite_path(5, tmp_path)
    with pytest.raises(EvalValidationError, match="suite name or path is required"):
        schema.suite_path("  ", tmp_path)
    with pytest.raises(EvalValidationError, match="suite name or path is required"):
        schema.suite_path("bad\x00name", tmp_path)


def test_schema_load_suite_size_and_stat_errors(tmp_path, monkeypatch):
    suite_file = tmp_path / "small.json"
    suite_file.write_text('{"name": "x"}', encoding="utf-8")
    monkeypatch.setattr(schema, "suite_path", lambda ref, suites_dir=None: suite_file)

    def fail_stat(self, *args, **kwargs):
        raise OSError("gone")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", fail_stat)
        with pytest.raises(EvalValidationError, match="Could not read the suite"):
            schema.load_suite("small", tmp_path)

    class FakeStat:
        st_size = schema.MAX_SUITE_FILE_BYTES + 1

    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", lambda self, *a, **k: FakeStat())
        with pytest.raises(EvalValidationError, match="too large"):
            schema.load_suite("small", tmp_path)


def test_list_suites_handles_missing_bad_and_log_failures(tmp_path, monkeypatch):
    assert schema.list_suites(tmp_path / "missing") == []
    (tmp_path / "not-a-file.json").mkdir()
    (tmp_path / "broken.json").write_text("{bad", encoding="utf-8")
    (tmp_path / "good.json").write_text(
        '{"name": "Good", "cases": [{"id": "c", "messages": [{"role": "user", "content": "hi"}]}]}',
        encoding="utf-8",
    )

    import core.log as log_module

    monkeypatch.setattr(
        log_module,
        "log_event",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("log down")),
    )
    items = schema.list_suites(tmp_path)
    ids = sorted(item["id"] for item in items)
    assert ids == ["broken", "good"]
    broken = [item for item in items if item["id"] == "broken"][0]
    assert broken["error"] == "suite could not be loaded"


def test_checks_helpers_and_json_path_misses():
    assert checks._safe("secret-value", ["secret-value"]) != "secret-value"
    assert checks._truncate("word " * 100, limit=10).endswith("…")
    assert checks._json_path({"a": [1, 2]}, "a.bad") is checks._MISSING
    assert checks._json_path({"a": [1]}, "a.5") is checks._MISSING
    assert checks._json_path({"a": 5}, "a.b") is checks._MISSING
    assert checks._json_equal({"a": 1}, {"b": 1}) is False


def test_run_check_unknown_type_and_execution_error():
    unknown = checks.run_check({"type": "nope"}, "answer")
    assert unknown["passed"] is False
    broken = checks.run_check({"type": "contains"}, "answer")
    assert broken["passed"] is False
    assert "check could not run" in broken["detail"]


def test_daemon_executor_shutdown_cancel_and_exception():
    executor = runner._DaemonExecutor(1)
    gate = threading.Event()

    def blocker():
        gate.wait(timeout=2)
        return "ok"

    first = executor.submit(blocker)
    cancelled = executor.submit(lambda: "never")
    assert cancelled.cancel() is True
    gate.set()
    assert first.result(timeout=2) == "ok"

    failed = executor.submit(lambda: (_ for _ in ()).throw(ValueError("boom")))
    with pytest.raises(ValueError, match="boom"):
        failed.result(timeout=2)

    executor._shutdown = True
    with pytest.raises(RuntimeError, match="shut down"):
        executor.submit(lambda: None)


def test_safe_text_truncates_and_merge_usage_skips_bad_values():
    assert runner._safe_text("abcdef", [], 4) == "abc…"
    assert runner._merge_usage(
        {},
        {
            "prompt_tokens": True,
            "completion_tokens": "text",
            "total_tokens": 3,
            "cached_tokens": 2,
            "other": 9,
        },
    ) == {"total_tokens": 3, "cached_tokens": 2}


def test_run_case_plain_string_reply():
    result = runner._run_case(
        {
            "id": "c1",
            "messages": [{"role": "user", "content": "hi"}],
            "checks": [],
        },
        {"provider": "openai", "model": "m"},
        call_provider_fn=lambda messages, settings: "plain answer",
        judge_call_provider_fn=lambda *a, **k: None,
        judge={"enabled": False},
        secrets=[],
    )
    assert result["answer"] == "plain answer"
    assert result["usage"] is None
    assert result["status"] == "passed"


def test_run_suite_prepare_settings_errors(monkeypatch):
    import core.eval.runner as runner_module

    monkeypatch.setattr(
        runner_module,
        "load_settings",
        lambda: (_ for _ in ()).throw(OSError("no settings")),
    )
    with pytest.raises(EvalValidationError, match="model must be a non-empty string"):
        runner.run_suite(
            base_suite(),
            provider="openai",
            model="   ",
            call_provider_fn=lambda *a, **k: "ok",
        )
    with pytest.raises(EvalValidationError, match="A model is required"):
        runner.run_suite(
            base_suite(),
            provider="openai",
            model=None,
            call_provider_fn=lambda *a, **k: "ok",
        )
    with pytest.raises(EvalValidationError, match="case_timeout"):
        runner.run_suite(base_suite(), provider="openai", model="m", case_timeout=0)
    with pytest.raises(EvalValidationError, match="max_workers"):
        runner.run_suite(base_suite(), provider="openai", model="m", max_workers=0)
    with pytest.raises(EvalValidationError, match="max_cases"):
        runner.run_suite(base_suite(), provider="openai", model="m", max_cases=0)


def test_run_suite_tolerates_secret_lookup_and_times_out(monkeypatch):
    monkeypatch.setattr(
        runner,
        "secret_values",
        lambda: (_ for _ in ()).throw(OSError("no secrets file")),
    )
    started = time.perf_counter()

    def slow(messages, settings):
        time.sleep(0.3)
        return "late"

    result = runner.run_suite(
        base_suite(
            cases=[
                {
                    "id": "slow-case",
                    "messages": [{"role": "user", "content": "hi"}],
                    "checks": [],
                }
            ]
        ),
        provider="openai",
        model="m",
        call_provider_fn=slow,
        case_timeout=0.01,
    )
    assert result["status"] == "error"
    assert result["results"][0]["status"] == "error"
    assert "timed out" in result["results"][0]["error"]
    assert time.perf_counter() - started < 2
