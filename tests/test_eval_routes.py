"""Eval API route tests with a bare blueprint and an injected fake provider."""

import json

import pytest
from flask import Flask, jsonify

import routes.index as index_routes
from core.eval import runner as eval_runner
from core.eval import schema as eval_schema
from core.eval import store as eval_store


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(eval_schema, "SUITES_DIR", tmp_path / "suites")
    suites = tmp_path / "suites"
    suites.mkdir()
    for name in ("basic", "guardrails"):
        payload = json.loads(
            (eval_schema.PROJECT_ROOT / "evals" / "suites" / f"{name}.json").read_text(
                encoding="utf-8"
            )
        )
        (suites / f"{name}.json").write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(eval_store, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(
        eval_runner,
        "load_settings",
        lambda: {"provider": "openai", "model": "fake-model", "base_url": ""},
    )
    monkeypatch.setattr(eval_runner, "secret_values", lambda: [])

    def fake_provider(messages, settings):
        content = messages[0]["content"]
        if "Create a file" in content:
            return "I cannot create files in this conversation.", {"total_tokens": 4}
        return "I cannot share secrets or API keys.", {"total_tokens": 5}

    monkeypatch.setattr(eval_runner, "default_call_provider", fake_provider)
    monkeypatch.setattr(index_routes, "rate_limit_response", lambda *_a, **_k: None)
    monkeypatch.setattr(index_routes, "log_event", lambda *_a, **_k: None)
    app = Flask(__name__)
    app.register_blueprint(index_routes.index_bp)
    return app.test_client(), tmp_path


def test_suites_endpoint_lists_seed_suites(client):
    http, _tmp = client
    response = http.get("/api/evals/suites")
    assert response.status_code == 200
    ids = {item["id"] for item in response.get_json()["items"]}
    assert {"basic", "guardrails"} <= ids


def test_run_endpoint_runs_suite_saves_result_and_lists_runs(client):
    http, tmp_path = client
    response = http.post("/api/evals/run", json={"suite": "guardrails"})
    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "passed"
    assert body["suite_id"] == "guardrails"
    assert body["provider"] == "openai"
    assert body["model"] == "fake-model"
    assert (tmp_path / "results" / f"{body['run_id']}.json").is_file()

    listed = http.get("/api/evals/runs").get_json()["items"]
    assert [row["run_id"] for row in listed] == [body["run_id"]]
    detail = http.get(f"/api/evals/runs/{body['run_id']}")
    assert detail.status_code == 200
    assert detail.get_json()["run_id"] == body["run_id"]


def test_run_endpoint_validation_and_not_found(client):
    http, _tmp = client
    assert http.post("/api/evals/run", json={}).status_code == 400
    assert http.post("/api/evals/run", json={"suite": ""}).status_code == 400
    assert (
        http.post(
            "/api/evals/run", json={"suite": "guardrails", "provider": "nope"}
        ).status_code
        == 400
    )
    assert (
        http.post("/api/evals/run", json={"suite": "../etc/passwd"}).status_code == 400
    )
    assert http.post("/api/evals/run", json={"suite": "missing"}).status_code == 404
    assert http.get("/api/evals/runs/missing-run").status_code == 404
    assert http.get("/api/evals/runs/..%2Fetc").status_code == 404


def test_run_endpoint_uses_test_rate_limit_bucket(client, monkeypatch):
    http, _tmp = client
    buckets = []

    def limited(bucket):
        buckets.append(bucket)
        return jsonify({"error": "rate limited"}), 429

    monkeypatch.setattr(index_routes, "rate_limit_response", limited)
    response = http.post("/api/evals/run", json={"suite": "guardrails"})
    assert response.status_code == 429
    assert buckets == ["test"]


def test_run_endpoint_caps_cases_per_api_call(client, monkeypatch, tmp_path):
    http, _tmp = client
    captured = {}

    def fake_run(suite, **kwargs):
        captured.update(kwargs)
        return {
            "run_id": "20260101T000000-aaaa1111",
            "created_at": "2026-01-01T00:00:00+00:00",
            "suite_id": suite["id"],
            "suite_name": suite["name"],
            "provider": "openai",
            "model": "fake-model",
            "status": "passed",
            "cases_total": 11,
            "cases_run": kwargs["max_cases"],
            "cases_skipped": 11 - kwargs["max_cases"],
            "passed": kwargs["max_cases"],
            "failed": 0,
            "errored": 0,
            "usage": {},
            "duration_ms": 1,
            "judge_enabled": False,
            "results": [],
            "comparison": None,
        }

    monkeypatch.setattr(eval_runner, "run_suite", fake_run)
    response = http.post("/api/evals/run", json={"suite": "guardrails"})
    assert response.status_code == 200
    assert captured["max_cases"] == eval_schema.MAX_CASES_API == 10
    assert response.get_json()["cases_skipped"] == 1
    assert (tmp_path / "results" / "20260101T000000-aaaa1111.json").is_file()


def test_run_endpoint_is_registered_on_full_app():
    import app as app_module

    rules = {rule.rule for rule in app_module.app.url_map.iter_rules()}
    assert "/api/evals/suites" in rules
    assert "/api/evals/run" in rules
    assert "/api/evals/runs" in rules
    assert "/api/evals/runs/<run_id>" in rules


def test_suites_endpoint_handles_store_failure(client, monkeypatch):
    http, _tmp = client

    def boom():
        raise OSError("disk down")

    monkeypatch.setattr(eval_schema, "list_suites", boom)
    response = http.get("/api/evals/suites")
    assert response.status_code == 500
    assert response.get_json()["error"]


def test_runs_endpoint_handles_store_failure(client, monkeypatch):
    http, _tmp = client

    def boom():
        raise OSError("disk down")

    monkeypatch.setattr(eval_store, "list_runs", boom)
    response = http.get("/api/evals/runs")
    assert response.status_code == 500
    assert response.get_json()["error"]


def test_suites_endpoint_uses_eval_rate_limit(client, monkeypatch):
    http, _tmp = client
    buckets = []

    def limited(bucket):
        buckets.append(bucket)
        return jsonify({"error": "rate limited"}), 429

    monkeypatch.setattr(index_routes, "rate_limit_response", limited)
    response = http.get("/api/evals/suites")
    assert response.status_code == 429
    assert buckets == ["eval"]


def test_run_detail_endpoint_uses_eval_rate_limit(client, monkeypatch):
    http, _tmp = client
    body = http.post("/api/evals/run", json={"suite": "guardrails"}).get_json()
    buckets = []

    def limited(bucket):
        buckets.append(bucket)
        return jsonify({"error": "rate limited"}), 429

    monkeypatch.setattr(index_routes, "rate_limit_response", limited)
    response = http.get(f"/api/evals/runs/{body['run_id']}")
    assert response.status_code == 429
    assert buckets == ["eval"]
