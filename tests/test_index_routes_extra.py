"""API error paths and state changes for the chat page's main routes."""

import os

import pytest
from flask import Flask

import routes.index as index_routes
from core import history as history_module
from core import ratelimit
from core.config import TEMPLATES_ROOT
from core.eval.schema import EvalValidationError


@pytest.fixture()
def route_client(tmp_path, monkeypatch):
    history_root = tmp_path / "history"
    history_root.mkdir()
    history_text = os.path.normpath(os.path.realpath(str(history_root)))
    monkeypatch.setattr(index_routes, "HISTORY_ROOT", history_root)
    monkeypatch.setattr(history_module, "HISTORY_ROOT", history_root)
    monkeypatch.setattr(history_module, "HISTORY_ROOT_TEXT", history_text)
    monkeypatch.setattr(
        history_module, "HISTORY_LOCK_FILE", history_root / ".history.lock"
    )
    monkeypatch.setattr(index_routes, "LOG_FILE", tmp_path / "app-log.jsonl")
    ratelimit.API_RATE_LIMITS.clear()

    app = Flask(__name__, template_folder=str(TEMPLATES_ROOT))
    app.jinja_env.globals["asset_url"] = lambda page, filename: (
        f"/templates/{page}/{filename}"
    )
    app.register_blueprint(index_routes.index_bp)
    yield app.test_client()
    ratelimit.API_RATE_LIMITS.clear()


def test_eval_routes_error_paths(route_client, monkeypatch):
    monkeypatch.setattr(
        index_routes.eval_schema,
        "list_suites",
        lambda: (_ for _ in ()).throw(OSError("no folder")),
    )
    assert route_client.get("/api/evals/suites").status_code == 500

    monkeypatch.setattr(
        index_routes.eval_store,
        "list_runs",
        lambda: (_ for _ in ()).throw(OSError("no folder")),
    )
    assert route_client.get("/api/evals/runs").status_code == 500

    monkeypatch.setattr(
        index_routes.eval_store,
        "load_run",
        lambda run_id: (_ for _ in ()).throw(FileNotFoundError(run_id)),
    )
    assert route_client.get("/api/evals/runs/missing").status_code == 404
    monkeypatch.setattr(
        index_routes.eval_store,
        "load_run",
        lambda run_id: (_ for _ in ()).throw(OSError("disk")),
    )
    assert route_client.get("/api/evals/runs/broken").status_code == 500

    def post(payload):
        return route_client.post("/api/evals/run", json=payload)

    assert (
        route_client.post(
            "/api/evals/run", data="[]", content_type="application/json"
        ).status_code
        == 400
    )
    assert post({}).status_code == 400
    assert post({"suite": "basic", "provider": "bogus"}).status_code == 400
    assert post({"suite": "basic", "model": "x" * 201}).status_code == 400

    monkeypatch.setattr(
        index_routes.eval_schema,
        "load_suite",
        lambda ref: (_ for _ in ()).throw(FileNotFoundError(ref)),
    )
    assert post({"suite": "missing"}).status_code == 404

    monkeypatch.setattr(
        index_routes.eval_schema,
        "load_suite",
        lambda ref: (_ for _ in ()).throw(EvalValidationError("bad suite")),
    )
    assert post({"suite": "bad"}).status_code == 400

    monkeypatch.setattr(index_routes.eval_schema, "load_suite", lambda ref: {"id": ref})
    monkeypatch.setattr(
        index_routes.eval_runner,
        "run_suite",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("provider down")),
    )
    assert post({"suite": "basic"}).status_code == 500

    result = {
        "run_id": "r1",
        "suite_id": "basic",
        "status": "error",
        "results": [
            {"id": "c1", "status": "error", "error": "secret detail"},
            "not-a-dict",
        ],
    }
    monkeypatch.setattr(
        index_routes.eval_runner, "run_suite", lambda *a, **k: dict(result)
    )
    monkeypatch.setattr(index_routes.eval_store, "save_run", lambda value: value)
    response = post({"suite": "basic", "provider": "openai", "model": "m"})
    assert response.status_code == 200
    body = response.get_json()
    assert body["results"][0]["error"] != "secret detail"
    assert body["results"][1] == "not-a-dict"


def test_tools_routes_listing_and_approval(route_client, monkeypatch):
    monkeypatch.setattr(
        index_routes, "load_settings", lambda: {"command_mode": "manual"}
    )
    monkeypatch.setattr(
        index_routes, "approval_required_tools", lambda settings: ["write_file"]
    )
    monkeypatch.setattr(index_routes, "machine_access_enabled", lambda settings: False)
    monkeypatch.setattr(
        index_routes.mcp_manager,
        "tool_definitions",
        lambda settings: [{"name": "mcp__demo__ping"}, {"name": ""}],
    )
    response = route_client.get("/api/tools")
    assert response.status_code == 200
    names = [row["name"] for row in response.get_json()["tools"]]
    assert "mcp__demo__ping" in names
    assert response.get_json()["scope"] == str(index_routes.PROJECT_ROOT)

    monkeypatch.setattr(
        index_routes.mcp_manager,
        "tool_definitions",
        lambda settings: (_ for _ in ()).throw(RuntimeError("mcp down")),
    )
    assert route_client.get("/api/tools?mode=auto").status_code == 200

    assert (
        route_client.post(
            "/api/tools/execute", json={"name": 5, "arguments": {}}
        ).status_code
        == 400
    )

    monkeypatch.setattr(index_routes, "consume_tool_approval", lambda *a: False)
    denied = route_client.post(
        "/api/tools/execute", json={"name": "write_file", "arguments": {}}
    )
    assert denied.status_code == 403

    monkeypatch.setattr(index_routes, "consume_tool_approval", lambda *a: True)
    monkeypatch.setattr(
        index_routes,
        "run_local_tool",
        lambda name, arguments, approved=False: {"written": True},
    )
    ok = route_client.post(
        "/api/tools/execute", json={"name": "write_file", "arguments": {}}
    )
    assert ok.status_code == 200
    assert ok.get_json()["result"] == {"written": True}

    monkeypatch.setattr(
        index_routes,
        "run_local_tool",
        lambda name, arguments, approved=False: (_ for _ in ()).throw(
            ValueError("bad")
        ),
    )
    failed = route_client.post(
        "/api/tools/execute", json={"name": "write_file", "arguments": {}}
    )
    assert failed.status_code == 400
    assert failed.get_json()["approval_consumed"] is True


def test_logs_routes_delete_success_and_failure(route_client, monkeypatch, tmp_path):
    route_client.get("/api/logs")
    assert route_client.get("/api/logs?after=nope").status_code == 200

    directory = tmp_path / "log-dir"
    directory.mkdir()
    monkeypatch.setattr(index_routes, "LOG_FILE", directory)
    assert route_client.delete("/api/logs").status_code == 500

    log_file = tmp_path / "delete-me.jsonl"
    log_file.write_text('{"event": "x"}\n', encoding="utf-8")
    monkeypatch.setattr(index_routes, "LOG_FILE", log_file)
    response = route_client.delete("/api/logs")
    assert response.status_code == 200
    assert response.get_json()["ok"] is True
    assert not log_file.exists()


def test_schedules_crud_and_validation(route_client, monkeypatch):
    jobs = []
    monkeypatch.setattr(
        index_routes, "load_schedules", lambda: [dict(job) for job in jobs]
    )

    def save_jobs(items):
        jobs[:] = [dict(item) for item in items]

    monkeypatch.setattr(index_routes, "save_schedules", save_jobs)

    assert route_client.post("/api/schedules", json={}).status_code == 400
    assert (
        route_client.post(
            "/api/schedules", json={"name": "n", "prompt": "p", "schedule": "bad"}
        ).status_code
        == 400
    )
    assert (
        route_client.post(
            "/api/schedules",
            json={
                "name": "n",
                "prompt": "p",
                "schedule": "0 3 * * *",
                "provider": "bad",
            },
        ).status_code
        == 400
    )
    assert (
        route_client.post(
            "/api/schedules",
            json={
                "name": "n",
                "prompt": "p",
                "schedule": "0 3 * * *",
                "provider": "openai",
            },
        ).status_code
        == 400
    )
    assert (
        route_client.post(
            "/api/schedules",
            json={
                "name": "n",
                "prompt": "p",
                "schedule": "0 3 * * *",
                "discord_channel_id": "abc",
            },
        ).status_code
        == 400
    )

    created = route_client.post(
        "/api/schedules",
        json={
            "name": "Daily",
            "prompt": "Summarize",
            "schedule": "0 3 * * *",
            "discord_channel_id": "12345",
            "key_names": "one, two",
            "enabled": False,
        },
    )
    assert created.status_code == 201
    job = created.get_json()
    job_id = job["id"]
    assert jobs and jobs[0]["id"] == job_id
    assert job["enabled"] is False

    assert (
        route_client.patch("/api/schedules/missing", json={"name": "x"}).status_code
        == 404
    )
    assert (
        route_client.patch(
            f"/api/schedules/{job_id}", json={"schedule": "bad"}
        ).status_code
        == 400
    )
    assert (
        route_client.patch(
            f"/api/schedules/{job_id}", json={"provider": "bad"}
        ).status_code
        == 400
    )
    assert (
        route_client.patch(
            f"/api/schedules/{job_id}", json={"provider": "anthropic"}
        ).status_code
        == 400
    )
    assert (
        route_client.patch(
            f"/api/schedules/{job_id}", json={"discord_channel_id": "abc"}
        ).status_code
        == 400
    )

    updated = route_client.patch(
        f"/api/schedules/{job_id}",
        json={
            "name": "Updated",
            "prompt": "New prompt",
            "provider": "anthropic",
            "model": "claude",
            "discord_channel_id": "",
            "key_names": ["alpha"],
            "enabled": True,
        },
    )
    assert updated.status_code == 200
    assert updated.get_json()["model"] == "claude"
    assert updated.get_json()["name"] == "Updated"

    assert route_client.post("/api/schedules/missing/run").status_code == 404
    with index_routes.SCHEDULE_RUNNING_LOCK:
        index_routes.SCHEDULE_RUNNING.add(job_id)
    try:
        assert route_client.post(f"/api/schedules/{job_id}/run").status_code == 409
    finally:
        with index_routes.SCHEDULE_RUNNING_LOCK:
            index_routes.SCHEDULE_RUNNING.discard(job_id)

    started = []

    class FakeThread:
        def __init__(self, target=None, args=(), daemon=False):
            self.target = target
            self.args = args

        def start(self):
            started.append(self.args)

    monkeypatch.setattr(index_routes.threading, "Thread", FakeThread)
    run = route_client.post(f"/api/schedules/{job_id}/run")
    assert run.status_code == 202
    assert started and started[0][0]["id"] == job_id
    with index_routes.SCHEDULE_RUNNING_LOCK:
        index_routes.SCHEDULE_RUNNING.discard(job_id)

    class BrokenThread(FakeThread):
        def start(self):
            raise RuntimeError("cannot start")

    monkeypatch.setattr(index_routes.threading, "Thread", BrokenThread)
    assert route_client.post(f"/api/schedules/{job_id}/run").status_code == 500
    with index_routes.SCHEDULE_RUNNING_LOCK:
        assert job_id not in index_routes.SCHEDULE_RUNNING

    assert route_client.delete("/api/schedules/missing").status_code == 404
    assert route_client.delete(f"/api/schedules/{job_id}").status_code == 200
    assert jobs == []

    monkeypatch.setattr(
        index_routes, "redeliver_discord", lambda job_id: (False, "schedule_not_found")
    )
    assert (
        route_client.post(f"/api/schedules/{job_id}/discord/redeliver").status_code
        == 404
    )
    monkeypatch.setattr(
        index_routes, "redeliver_discord", lambda job_id: (False, "not_failed")
    )
    assert (
        route_client.post(f"/api/schedules/{job_id}/discord/redeliver").status_code
        == 400
    )
    monkeypatch.setattr(index_routes, "redeliver_discord", lambda job_id: (True, ""))
    assert (
        route_client.post(f"/api/schedules/{job_id}/discord/redeliver").status_code
        == 200
    )


def test_memory_routes_errors_and_state(route_client, monkeypatch):
    monkeypatch.setattr(index_routes, "load_settings", lambda: {"memory": {}})
    monkeypatch.setattr(
        index_routes.memory,
        "status",
        lambda settings: {"base_url": "https://user:pass@example.test/api"},
    )
    status = route_client.get("/api/memory/status")
    assert status.status_code == 200
    assert "pass@" not in status.get_json()["base_url"]

    monkeypatch.setattr(index_routes.memory, "entries", lambda: [{"id": "1"}])
    monkeypatch.setattr(index_routes.memory, "recent_dreams", lambda: "dream")
    entries = route_client.get("/api/memory/entries")
    assert entries.get_json() == {"items": [{"id": "1"}], "dreams": "dream"}

    monkeypatch.setattr(
        index_routes.memory,
        "run",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("memory_busy")),
    )
    assert route_client.post("/api/memory/run", json={}).status_code == 409
    monkeypatch.setattr(
        index_routes.memory,
        "run",
        lambda **kwargs: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    assert (
        route_client.post(
            "/api/memory/run", data="[1]", content_type="application/json"
        ).status_code
        == 500
    )
    monkeypatch.setattr(
        index_routes.memory,
        "run",
        lambda **kwargs: (_ for _ in ()).throw(ValueError("boom")),
    )
    assert (
        route_client.post("/api/memory/run", json={"dry_run": True}).status_code == 500
    )
    monkeypatch.setattr(index_routes, "load_settings", lambda: {"memory": {}})
    monkeypatch.setattr(
        index_routes.memory,
        "run",
        lambda **kwargs: {"ok": True, "raw": True},
    )
    monkeypatch.setattr(
        index_routes, "_safe_memory_run_result", lambda result: {"safe": True}
    )
    assert route_client.post("/api/memory/run", json={}).get_json() == {"safe": True}

    monkeypatch.setattr(
        index_routes.memory,
        "forget",
        lambda memory_id: (_ for _ in ()).throw(RuntimeError("memory_busy")),
    )
    assert route_client.delete("/api/memory/entries/1").status_code == 409
    monkeypatch.setattr(
        index_routes.memory,
        "forget",
        lambda memory_id: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    assert route_client.delete("/api/memory/entries/1").status_code == 500
    monkeypatch.setattr(
        index_routes.memory,
        "forget",
        lambda memory_id: (_ for _ in ()).throw(OSError("disk")),
    )
    assert route_client.delete("/api/memory/entries/1").status_code == 500
    monkeypatch.setattr(index_routes.memory, "forget", lambda memory_id: False)
    assert route_client.delete("/api/memory/entries/1").status_code == 404
    published = []
    monkeypatch.setattr(
        index_routes.live, "publish", lambda topic: published.append(topic)
    )
    monkeypatch.setattr(index_routes.memory, "forget", lambda memory_id: True)
    assert route_client.delete("/api/memory/entries/1").status_code == 200
    assert published == ["memory"]

    assert route_client.put("/api/memory/entries/1/pin", json=[]).status_code == 400
    assert (
        route_client.put(
            "/api/memory/entries/1/pin", json={"pinned": "yes"}
        ).status_code
        == 400
    )
    monkeypatch.setattr(
        index_routes.memory,
        "pin",
        lambda memory_id, pinned: (_ for _ in ()).throw(RuntimeError("memory_busy")),
    )
    assert (
        route_client.put("/api/memory/entries/1/pin", json={"pinned": True}).status_code
        == 409
    )
    monkeypatch.setattr(
        index_routes.memory,
        "pin",
        lambda memory_id, pinned: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    assert (
        route_client.put("/api/memory/entries/1/pin", json={"pinned": True}).status_code
        == 500
    )
    monkeypatch.setattr(
        index_routes.memory,
        "pin",
        lambda memory_id, pinned: (_ for _ in ()).throw(OSError("disk")),
    )
    assert (
        route_client.put("/api/memory/entries/1/pin", json={"pinned": True}).status_code
        == 500
    )
    monkeypatch.setattr(index_routes.memory, "pin", lambda memory_id, pinned: False)
    assert (
        route_client.put("/api/memory/entries/1/pin", json={"pinned": True}).status_code
        == 404
    )
    monkeypatch.setattr(index_routes.memory, "pin", lambda memory_id, pinned: True)
    pinned = route_client.put("/api/memory/entries/1/pin", json={"pinned": True})
    assert pinned.status_code == 200
    assert pinned.get_json() == {"ok": True, "pinned": True}

    monkeypatch.setattr(
        index_routes.memory,
        "reindex",
        lambda: (_ for _ in ()).throw(RuntimeError("busy")),
    )
    assert route_client.post("/api/memory/reindex").status_code == 409
    monkeypatch.setattr(
        index_routes.memory,
        "reindex",
        lambda: (_ for _ in ()).throw(ValueError("bad")),
    )
    assert route_client.post("/api/memory/reindex").status_code == 500
    monkeypatch.setattr(index_routes.memory, "reindex", lambda: {"ok": True})
    assert route_client.post("/api/memory/reindex").get_json() == {"ok": True}


def test_page_asset_rejects_unknown_and_sets_cache_headers(
    route_client, monkeypatch, tmp_path
):
    assert route_client.get("/templates/unknown/app.css").status_code == 404
    assert route_client.get("/templates/chat/../secret.txt").status_code == 404
    assert route_client.get("/templates/chat/app.txt").status_code == 404

    asset_root = tmp_path / "templates"
    asset_dir = asset_root / "chat"
    asset_dir.mkdir(parents=True)
    asset = asset_dir / "app.css"
    asset.write_text("body { color: red; }", encoding="utf-8")
    monkeypatch.setattr(index_routes, "TEMPLATES_ROOT", asset_root)
    monkeypatch.setattr(index_routes, "PAGE_ASSETS", {"chat"})

    plain = route_client.get("/templates/chat/app.css")
    assert plain.status_code == 200
    assert plain.headers["Cache-Control"] == "no-cache"

    version = asset.stat().st_mtime_ns
    cached = route_client.get(f"/templates/chat/app.css?v={version}")
    assert cached.status_code == 200
    assert cached.headers["Cache-Control"] == index_routes.ASSET_CACHE_CONTROL


def test_connectors_and_mcp_routes(route_client, monkeypatch):
    monkeypatch.setattr(index_routes, "connector_payload", lambda: [{"id": "github"}])
    assert route_client.get("/api/connectors").get_json() == {
        "items": [{"id": "github"}]
    }

    assert (
        route_client.put("/api/connectors/github", json={"token": 5}).status_code == 400
    )
    assert (
        route_client.put("/api/connectors/github", json={"enabled": "yes"}).status_code
        == 400
    )

    monkeypatch.setattr(
        index_routes,
        "save_connector",
        lambda service_id, token=None, enabled=None: (_ for _ in ()).throw(
            LookupError("missing")
        ),
    )
    assert route_client.put("/api/connectors/nope", json={}).status_code == 404
    monkeypatch.setattr(
        index_routes,
        "save_connector",
        lambda service_id, token=None, enabled=None: (_ for _ in ()).throw(
            ValueError("bad")
        ),
    )
    assert route_client.put("/api/connectors/github", json={}).status_code == 400
    monkeypatch.setattr(
        index_routes,
        "save_connector",
        lambda service_id, token=None, enabled=None: {
            "id": service_id,
            "enabled": enabled,
        },
    )
    saved = route_client.put("/api/connectors/github", json={"enabled": True})
    assert saved.status_code == 200
    assert saved.get_json()["item"] == {"id": "github", "enabled": True}

    monkeypatch.setattr(
        index_routes,
        "remove_connector",
        lambda service_id: (_ for _ in ()).throw(LookupError("missing")),
    )
    assert route_client.delete("/api/connectors/nope").status_code == 404
    monkeypatch.setattr(index_routes, "remove_connector", lambda service_id: None)
    assert route_client.delete("/api/connectors/github").get_json() == {"ok": True}

    monkeypatch.setattr(index_routes, "load_settings", lambda: {"mcp_servers": []})
    monkeypatch.setattr(
        index_routes.mcp_manager, "status", lambda settings: {"servers": []}
    )
    assert route_client.get("/api/mcp/status").get_json() == {"servers": []}

    monkeypatch.setattr(index_routes, "normalize_mcp_servers", lambda raw: {"srv": {}})
    assert route_client.post("/api/mcp/missing/test").status_code == 404
    assert route_client.post("/api/mcp/missing/refresh").status_code == 404

    error = index_routes.McpError("protocol", "connection failed")
    monkeypatch.setattr(
        index_routes.mcp_manager,
        "test_server",
        lambda server_id, settings: (_ for _ in ()).throw(error),
    )
    failed = route_client.post("/api/mcp/srv/test")
    assert failed.status_code == 502
    assert failed.get_json()["ok"] is False
    monkeypatch.setattr(
        index_routes.mcp_manager,
        "test_server",
        lambda server_id, settings: {"tools": []},
    )
    ok = route_client.post("/api/mcp/srv/test")
    assert ok.status_code == 200
    assert ok.get_json()["server"] == {"tools": []}

    monkeypatch.setattr(
        index_routes.mcp_manager,
        "refresh_server",
        lambda server_id, settings: (_ for _ in ()).throw(error),
    )
    assert route_client.post("/api/mcp/srv/refresh").status_code == 502
    monkeypatch.setattr(
        index_routes.mcp_manager,
        "refresh_server",
        lambda server_id, settings: {"tools": ["t"]},
    )
    refreshed = route_client.post("/api/mcp/srv/refresh")
    assert refreshed.status_code == 200
    assert refreshed.get_json()["server"] == {"tools": ["t"]}


def test_usage_get_summarises_tool_activity(route_client, monkeypatch):
    from datetime import datetime, timedelta

    now = datetime.now().astimezone()
    old = (now - timedelta(days=30)).isoformat(timespec="seconds")
    recent = now.isoformat(timespec="seconds")
    records = [
        "not-a-dict",
        {"event": "tool.call", "time": "bad-time", "details": {"tool": "read_file"}},
        {"event": "tool.call", "time": old, "details": {"tool": "read_file"}},
        {"event": "tool.call", "time": recent, "details": "not-a-dict"},
        {"event": "tool.call", "time": recent, "details": {"tool": ""}},
        {
            "event": "tool.call",
            "time": recent,
            "details": {"tool": "read_file", "ok": "false", "duration_ms": "bad"},
        },
        {
            "event": "tool.call",
            "time": recent,
            "details": {"tool": "read_file", "ok": "true", "duration_ms": "120"},
        },
        {
            "event": "tool.call",
            "time": recent,
            "details": {"tool": "run_command", "ok": "true", "duration_ms": "40"},
        },
    ]
    monkeypatch.setattr(index_routes, "APP_LOGS", records)
    monkeypatch.setattr(
        index_routes,
        "summarize_usage",
        lambda days: {
            "by_model": [{"provider": "openai", "model": "m"}],
            "by_provider": [{"provider": "unknown-provider"}],
        },
    )
    response = route_client.get("/api/usage?days=7")
    assert response.status_code == 200
    report = response.get_json()
    assert report["by_model"][0]["provider_label"]
    assert report["by_provider"][0]["provider_label"] == "unknown-provider"
    tools = {row["tool"]: row for row in report["tools"]}
    assert tools["read_file"]["calls"] == 2
    assert tools["read_file"]["failures"] == 1
    assert tools["read_file"]["max_ms"] == 120
    assert tools["read_file"]["avg_ms"] == 60
    assert tools["run_command"]["calls"] == 1


def test_skills_routes_errors_and_success(route_client, monkeypatch, tmp_path):
    monkeypatch.setattr(index_routes, "list_skills", lambda: [{"name": "demo"}])
    assert route_client.get("/api/skills").get_json() == {"items": [{"name": "demo"}]}

    monkeypatch.setattr(
        index_routes,
        "read_skill",
        lambda name: (_ for _ in ()).throw(FileNotFoundError(name)),
    )
    assert route_client.get("/api/skills/missing").status_code == 404
    monkeypatch.setattr(
        index_routes,
        "read_skill",
        lambda name: (_ for _ in ()).throw(ValueError("bad")),
    )
    assert route_client.get("/api/skills/bad").status_code == 400
    monkeypatch.setattr(
        index_routes, "read_skill", lambda name: {"name": name, "content": "x"}
    )
    assert route_client.get("/api/skills/demo").get_json()["content"] == "x"

    monkeypatch.setattr(
        index_routes,
        "run_local_tool",
        lambda name, arguments, approved=False: (_ for _ in ()).throw(
            ValueError("bad")
        ),
    )
    assert route_client.post("/api/skills", json={}).status_code == 400
    monkeypatch.setattr(
        index_routes,
        "run_local_tool",
        lambda name, arguments, approved=False: {"name": arguments["name"]},
    )
    created = route_client.post("/api/skills", json={"name": "demo"})
    assert created.status_code == 201
    assert created.get_json() == {"name": "demo"}

    assert route_client.put("/api/skills/demo", json={"content": 5}).status_code == 400
    assert (
        route_client.put("/api/skills/demo", json={"content": "   "}).status_code == 400
    )
    assert (
        route_client.put(
            "/api/skills/demo",
            json={"content": "x" * (index_routes.TOOL_MAX_WRITE_BYTES + 1)},
        ).status_code
        == 400
    )

    skill_file = tmp_path / "demo" / "SKILL.md"
    monkeypatch.setattr(
        index_routes, "skill_path", lambda name: tmp_path / "absent" / "SKILL.md"
    )
    assert (
        route_client.put("/api/skills/missing", json={"content": "hello"}).status_code
        == 404
    )

    skill_file.parent.mkdir(parents=True)
    skill_file.write_text("old", encoding="utf-8")
    monkeypatch.setattr(index_routes, "skill_path", lambda name: skill_file)
    monkeypatch.setattr(
        index_routes,
        "save_skill",
        lambda name, description="", content="": (_ for _ in ()).throw(OSError("disk")),
    )
    assert (
        route_client.put("/api/skills/demo", json={"content": "hello"}).status_code
        == 400
    )
    monkeypatch.setattr(
        index_routes,
        "save_skill",
        lambda name, description="", content="": {
            "name": name,
            "description": "described",
            "content": content,
        },
    )
    saved = route_client.put(
        "/api/skills/demo", json={"content": "hello", "description": "d"}
    )
    assert saved.status_code == 200
    assert saved.get_json() == {"ok": True, "name": "demo", "description": "described"}

    monkeypatch.setattr(
        index_routes, "skill_path", lambda name: tmp_path / "absent" / "SKILL.md"
    )
    assert route_client.delete("/api/skills/missing").status_code == 404

    monkeypatch.setattr(index_routes, "skill_path", lambda name: skill_file)
    deleted = route_client.delete("/api/skills/demo")
    assert deleted.status_code == 200
    assert deleted.get_json() == {"ok": True, "name": "demo"}
    assert not skill_file.parent.exists()

    other = tmp_path / "other" / "SKILL.md"
    other.parent.mkdir(parents=True)
    other.write_text("x", encoding="utf-8")
    monkeypatch.setattr(index_routes, "skill_path", lambda name: other)
    monkeypatch.setattr(
        index_routes.shutil,
        "rmtree",
        lambda path: (_ for _ in ()).throw(OSError("busy")),
    )
    assert route_client.delete("/api/skills/other").status_code == 400


def test_agents_md_routes_errors_and_success(route_client, monkeypatch):
    monkeypatch.setattr(
        index_routes,
        "read_agents_md",
        lambda: (_ for _ in ()).throw(PermissionError("denied")),
    )
    assert route_client.get("/api/agents-md").status_code == 400
    monkeypatch.setattr(index_routes, "read_agents_md", lambda: "instructions")
    read = route_client.get("/api/agents-md")
    assert read.status_code == 200
    assert read.get_json()["content"] == "instructions"
    assert read.get_json()["max_bytes"] == index_routes.AGENTS_MD_MAX_BYTES

    for payload in ([], {"content": 5}):
        assert route_client.put("/api/agents-md", json=payload).status_code == 400
    monkeypatch.setattr(
        index_routes,
        "save_agents_md",
        lambda content: (_ for _ in ()).throw(ValueError("bad")),
    )
    assert route_client.put("/api/agents-md", json={"content": "x"}).status_code == 400
    monkeypatch.setattr(
        index_routes,
        "save_agents_md",
        lambda content: (_ for _ in ()).throw(OSError("disk")),
    )
    assert route_client.put("/api/agents-md", json={"content": "x"}).status_code == 400
    monkeypatch.setattr(
        index_routes,
        "save_agents_md",
        lambda content: {"path": "workspace/AGENTS.md", "bytes": len(content)},
    )
    saved = route_client.put("/api/agents-md", json={"content": "hello"})
    assert saved.status_code == 200
    assert saved.get_json() == {"ok": True, "path": "workspace/AGENTS.md", "bytes": 5}


def test_models_and_settings_test_routes(route_client, monkeypatch):
    import requests

    settings = {"provider": "openai", "model": "m", "base_url": "https://real.example"}
    monkeypatch.setattr(index_routes, "load_settings", lambda: dict(settings))
    captured = {}

    def fake_models_response(provider, effective):
        captured["provider"] = provider
        captured["settings"] = dict(effective)
        return index_routes.jsonify({"models": [provider]})

    monkeypatch.setattr(index_routes, "models_response", fake_models_response)
    response = route_client.post(
        "/api/models",
        json={
            "provider": "anthropic",
            "base_url": "https://••••:••••@masked",
            "api_key": "••••••••",
        },
    )
    assert response.status_code == 200
    assert captured["provider"] == "anthropic"
    assert captured["settings"]["base_url"] == "https://real.example"

    response = route_client.post(
        "/api/models",
        json={"provider": "anthropic", "base_url": "", "api_key": "new-key"},
    )
    assert response.status_code == 200
    assert captured["settings"]["base_url"] == ""
    assert captured["settings"]["api_keys"]["anthropic"] == "new-key"

    mock_calls = []

    def fake_call_provider(messages, effective):
        mock_calls.append(dict(effective))
        return "OK", None

    monkeypatch.setattr(index_routes, "call_provider", fake_call_provider)
    monkeypatch.setattr(index_routes, "clean_messages", lambda messages, s: messages)
    monkeypatch.setattr(index_routes, "get_api_key", lambda provider, s: "key")
    ok = route_client.post(
        "/api/settings/test",
        json={
            "provider": "openai",
            "base_url": "https://••••:••••@masked",
            "api_key": "submitted-key",
        },
    )
    assert ok.status_code == 200
    assert ok.get_json()["ok"] is True
    assert mock_calls[0]["base_url"] == "https://real.example"
    assert mock_calls[0]["api_keys"]["openai"] == "submitted-key"

    class FakeResponse:
        def __init__(self, payload=None, text=""):
            self.payload = payload
            self.text = text

        def json(self):
            if isinstance(self.payload, Exception):
                raise self.payload
            return self.payload

    def fail_http(response):
        def raiser(messages, effective):
            raise requests.HTTPError("failed", response=response)

        monkeypatch.setattr(index_routes, "call_provider", raiser)

    fail_http(FakeResponse({"error": {"message": "bad key key"}}))
    failed = route_client.post("/api/settings/test", json={"provider": "openai"})
    assert failed.status_code == 502
    assert failed.get_json()["ok"] is False

    fail_http(FakeResponse({"error": "string error"}))
    assert (
        route_client.post("/api/settings/test", json={"provider": "openai"}).status_code
        == 502
    )

    fail_http(FakeResponse(ValueError("no json"), text="plain failure"))
    assert (
        route_client.post("/api/settings/test", json={"provider": "openai"}).status_code
        == 502
    )

    fail_http(None)
    no_response = route_client.post("/api/settings/test", json={"provider": "openai"})
    assert no_response.status_code == 502

    monkeypatch.setattr(
        index_routes,
        "call_provider",
        lambda messages, effective: (_ for _ in ()).throw(
            requests.ConnectionError("down")
        ),
    )
    assert (
        route_client.post("/api/settings/test", json={"provider": "openai"}).status_code
        == 502
    )


def test_gemini_capabilities_and_settings_put(route_client, monkeypatch):
    monkeypatch.setattr(index_routes, "load_settings", lambda: {"provider": "gemini"})
    monkeypatch.setattr(
        index_routes,
        "gemini_capabilities",
        lambda settings, language, force=False: {
            "groups": [],
            "language": language,
            "force": force,
        },
    )
    assert route_client.get("/api/gemini/capabilities?lang=th").status_code == 200
    forced = route_client.get("/api/gemini/capabilities?refresh=1")
    assert forced.status_code == 200
    assert forced.get_json()["force"] is True

    monkeypatch.setattr(
        index_routes,
        "apply_settings_update",
        lambda: (index_routes.jsonify({"ok": True}), 200),
    )
    assert route_client.put("/api/settings", json={}).status_code == 200


def test_history_update_validation_and_sanitizing(route_client):
    created = route_client.post(
        "/api/history",
        json={
            "title": "Original",
            "kind": "chat",
            "messages": [
                {"role": "user", "content": "hello", "message_id": "m1"},
                {"role": "assistant", "content": "hi"},
            ],
        },
    )
    assert created.status_code == 200
    conversation_id = created.get_json().get("id") or created.get_json().get("run_id")
    if not conversation_id:
        listed = route_client.get("/api/history").get_json()["items"]
        conversation_id = listed[0]["id"]

    assert (
        route_client.patch("/api/history/missing", json={"title": "x"}).status_code
        == 404
    )

    assert (
        route_client.patch(
            f"/api/history/{conversation_id}", json={"messages": "bad"}
        ).status_code
        == 400
    )
    assert (
        route_client.patch(
            f"/api/history/{conversation_id}", json={"messages": [None]}
        ).status_code
        == 400
    )
    assert (
        route_client.patch(
            f"/api/history/{conversation_id}",
            json={"messages": [{"role": "system", "content": "nope"}]},
        ).status_code
        == 400
    )
    assert (
        route_client.patch(
            f"/api/history/{conversation_id}",
            json={"messages": [{"role": "user", "content": 5}]},
        ).status_code
        == 400
    )

    updated = route_client.patch(
        f"/api/history/{conversation_id}",
        json={
            "title": "  New title  ",
            "pinned": True,
            "messages": [
                {
                    "role": "user",
                    "content": "edited",
                    "message_id": "m1",
                    "hidden": True,
                },
                {"role": "assistant", "content": "fresh", "model": "m"},
                {"role": "divider", "content": "stop"},
            ],
            "compaction": {
                "summary": "brief",
                "through": 1,
                "at": "2026-01-01",
                "covered": 1,
                "before": 2,
            },
            "compaction_count": 3,
        },
    )
    assert updated.status_code == 200
    body = updated.get_json()
    assert body["title"] == "New title"
    assert body["pinned"] is True
    assert body["messages"][0]["content"] == "edited"
    assert body["messages"][0]["hidden"] is True
    assert body["messages"][1]["model"] == "m"
    assert body["compaction"]["summary"] == "brief"
    assert body["compaction_count"] == 3

    assert (
        route_client.patch(
            f"/api/history/{conversation_id}",
            json={"compaction": {"summary": 5, "through": 1}},
        ).status_code
        == 400
    )
    assert (
        route_client.patch(
            f"/api/history/{conversation_id}", json={"compaction": "bad"}
        ).status_code
        == 400
    )
    cleared = route_client.patch(
        f"/api/history/{conversation_id}",
        json={"compaction": None, "compaction_count": -1},
    )
    assert cleared.status_code == 200
    assert "compaction" not in cleared.get_json()

    locked = route_client.patch(
        f"/api/history/{conversation_id}", json={"locked": True}
    )
    assert locked.status_code == 200
    assert (
        route_client.patch(
            f"/api/history/{conversation_id}", json={"title": "blocked"}
        ).status_code
        == 423
    )


def test_server_status_tls_and_action_routes(route_client, monkeypatch, tmp_path):
    status = route_client.get("/api/server/status")
    assert status.status_code == 200
    assert status.get_json()["running"] is True

    monkeypatch.setattr(
        index_routes, "configured_certificate_pair", lambda: ("cert.pem", "key.pem")
    )
    env_updates = []
    monkeypatch.setattr(
        index_routes, "update_env_file", lambda values: env_updates.append(dict(values))
    )
    monkeypatch.setattr(index_routes, "apply_tls_environment", lambda values: None)
    assert (
        route_client.put("/api/server/tls", json={"mode": "bogus"}).status_code == 400
    )

    http = route_client.put("/api/server/tls", json={"mode": "http"})
    assert http.status_code == 200
    assert http.get_json()["https_kind"] == "none"
    assert env_updates[-1]["AI_WEB_TLS_ADHOC"] == ""

    https = route_client.put(
        "/api/server/tls", json={"mode": "https", "https_kind": "adhoc"}
    )
    assert https.status_code == 200
    assert https.get_json()["https_kind"] == "adhoc"
    assert env_updates[-1]["AI_WEB_TLS_CERT"] == "cert.pem"
    assert env_updates[-1]["AI_WEB_TLS_ADHOC"] == "1"

    monkeypatch.setattr(index_routes, "configured_certificate_pair", lambda: None)
    assert (
        route_client.put(
            "/api/server/tls", json={"mode": "https", "https_kind": "cert"}
        ).status_code
        == 400
    )
    adhoc = route_client.put(
        "/api/server/tls", json={"mode": "https", "https_kind": "adhoc"}
    )
    assert adhoc.status_code == 200
    assert env_updates[-1]["AI_WEB_TLS_CERT"] == ""

    monkeypatch.setattr(index_routes, "configured_certificate_pair", lambda: ("c", "k"))
    monkeypatch.setattr(
        index_routes,
        "update_env_file",
        lambda values: (_ for _ in ()).throw(OSError("read only")),
    )
    assert route_client.put("/api/server/tls", json={"mode": "http"}).status_code == 500
    monkeypatch.setattr(index_routes, "update_env_file", lambda values: None)

    assert (
        route_client.post("/api/server/action", json={"action": "bogus"}).status_code
        == 400
    )
    monkeypatch.setattr(index_routes, "SERVER_SCRIPT", tmp_path / "missing.sh")
    assert (
        route_client.post("/api/server/action", json={"action": "start"}).status_code
        == 400
    )

    script = tmp_path / "start_web.sh"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(index_routes, "SERVER_SCRIPT", script)
    monkeypatch.setattr(
        index_routes, "SERVER_CONTROL_LOG", tmp_path / "server-control.log"
    )

    class AliveProcess:
        pid = 1234

        def poll(self):
            return None

    started_job = {"process": AliveProcess(), "action": "start"}
    monkeypatch.setattr(index_routes, "SERVER_JOB", started_job)
    assert (
        route_client.post("/api/server/action", json={"action": "start"}).status_code
        == 409
    )

    def failing_popen(*args, **kwargs):
        raise OSError("cannot spawn")

    started_job.pop("process", None)
    monkeypatch.setattr(index_routes.subprocess, "Popen", failing_popen)
    assert (
        route_client.post("/api/server/action", json={"action": "stop"}).status_code
        == 500
    )

    class FakeProcess:
        pid = 4321

    monkeypatch.setattr(index_routes.subprocess, "Popen", lambda *a, **k: FakeProcess())
    started = route_client.post("/api/server/action", json={"action": "restart"})
    assert started.status_code == 202
    assert started.get_json() == {"ok": True, "action": "restart", "pid": 4321}
    monkeypatch.setattr(index_routes, "SERVER_JOB", {})


def test_settings_reset_and_update_routes(route_client, monkeypatch, tmp_path):
    settings_file = tmp_path / "settings.json"
    settings_file.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(index_routes, "SETTINGS_FILE", settings_file)
    changed = []
    monkeypatch.setattr(
        index_routes.mcp_manager,
        "settings_changed",
        lambda settings: changed.append(settings),
    )
    monkeypatch.setattr(index_routes, "forget_model_names", lambda: None)
    reset = route_client.post("/api/settings/reset")
    assert reset.status_code == 200
    assert not settings_file.exists()
    assert changed == [{}]

    monkeypatch.setattr(index_routes, "update_log_tail", lambda: ("tail", False))
    monkeypatch.setattr(index_routes, "update_job_snapshot", lambda: {"running": False})
    monkeypatch.setattr(index_routes, "update_build_info", lambda: {"version": "1"})
    monkeypatch.setattr(index_routes, "update_script_ready", lambda: True)
    monkeypatch.setattr(
        index_routes, "update_check_state", lambda snapshot, log: {"available": False}
    )
    monkeypatch.setattr(index_routes, "update_auto_state", lambda: {"enabled": False})
    state = route_client.get("/api/update")
    assert state.status_code == 200
    assert state.get_json()["version"] == "1"

    monkeypatch.setattr(
        index_routes,
        "normalize_update_target",
        lambda source, value: {"source": "branch", "value": "main"},
    )
    for kind, expected in [
        ("invalid_mode", 400),
        ("invalid_target", 400),
        ("missing", 400),
        ("busy", 409),
        ("start_failed", 500),
    ]:
        monkeypatch.setattr(
            index_routes,
            "start_update_job",
            lambda mode, target=None, kind=kind: (_ for _ in ()).throw(
                index_routes.UpdateJobError(kind)
            ),
        )
        assert (
            route_client.post("/api/update/run", json={"mode": "apply"}).status_code
            == expected
        )

    class FakeProcess:
        pid = 999

    started = []
    monkeypatch.setattr(
        index_routes,
        "start_update_job",
        lambda mode, target=None: (started.append((mode, target)), FakeProcess())[1],
    )
    ok = route_client.post("/api/update/run", json={"mode": "check"})
    assert ok.status_code == 202
    assert ok.get_json() == {"ok": True, "mode": "check", "pid": 999}
    assert started[0][0] == "check"


def test_context_and_chat_compaction_routes(route_client, monkeypatch):
    import requests
    from types import SimpleNamespace

    monkeypatch.setattr(
        index_routes,
        "context_request_messages",
        lambda raw: (_ for _ in ()).throw(ValueError("bad")),
    )
    assert route_client.post("/api/context", json={}).status_code == 400
    assert route_client.post("/api/chat/compact", json={}).status_code == 400

    monkeypatch.setattr(
        index_routes,
        "context_request_messages",
        lambda raw: [{"role": "user", "content": "hi"}],
    )
    monkeypatch.setattr(
        index_routes, "load_settings", lambda: {"provider": "openai", "model": "m"}
    )
    monkeypatch.setattr(
        index_routes, "context_report", lambda *a: {"used": 5, "limit": 100}
    )
    meter = route_client.post(
        "/api/context", json={"provider": "anthropic", "model": "c"}
    )
    assert meter.status_code == 200
    assert meter.get_json()["used"] == 5
    assert meter.get_json()["provider"] == "anthropic"
    assert meter.get_json()["model"] == "c"

    unchanged = route_client.post(
        "/api/chat/compact", json={"messages": [1], "keep_recent": 5}
    )
    assert unchanged.status_code == 200
    assert unchanged.get_json()["unchanged"] is True

    monkeypatch.setattr(index_routes, "compaction_transcript", lambda *a: "   ")
    assert (
        route_client.post(
            "/api/chat/compact", json={"messages": [1], "keep_recent": 0}
        ).status_code
        == 400
    )

    monkeypatch.setattr(index_routes, "compaction_transcript", lambda *a: "transcript")
    monkeypatch.setattr(index_routes, "_agent_turn_cancelled", lambda turn_id: True)
    assert (
        route_client.post(
            "/api/chat/compact",
            json={"messages": [1], "keep_recent": 0, "turn_id": "t1"},
        ).status_code
        == 409
    )
    monkeypatch.setattr(index_routes, "_agent_turn_cancelled", lambda turn_id: False)

    monkeypatch.setattr(index_routes, "secret_values", lambda: [])
    calls = []

    def fake_reply(messages, settings):
        calls.append(dict(settings))
        return SimpleNamespace(text=" summary ", usage={"total_tokens": 2})

    monkeypatch.setattr(index_routes, "call_provider_reply", fake_reply)
    ok = route_client.post(
        "/api/chat/compact",
        json={
            "messages": [1],
            "keep_recent": 0,
            "model": "chosen",
            "previous_summary": "old",
        },
    )
    assert ok.status_code == 200
    body = ok.get_json()
    assert body["summary"] == "summary"
    assert body["model"] == "chosen"
    assert body["covered"] == 1
    assert calls[0]["system_prompt"] == index_routes.COMPACT_SYSTEM_PROMPT
    assert calls[0]["max_tokens"] == index_routes.COMPACT_SUMMARY_MAX_TOKENS

    def raise_compact(error):
        monkeypatch.setattr(
            index_routes,
            "call_provider_reply",
            lambda messages, settings: (_ for _ in ()).throw(error),
        )

    raise_compact(index_routes.ProviderCancelled())
    assert (
        route_client.post(
            "/api/chat/compact", json={"messages": [1], "keep_recent": 0}
        ).status_code
        == 409
    )

    raise_compact(index_routes.ProviderEmptyResponse("empty"))
    assert (
        route_client.post(
            "/api/chat/compact", json={"messages": [1], "keep_recent": 0}
        ).status_code
        == 502
    )

    class FakeResponse:
        status_code = 500
        text = "provider failed"

    raise_compact(requests.HTTPError("failed", response=FakeResponse()))
    assert (
        route_client.post(
            "/api/chat/compact", json={"messages": [1], "keep_recent": 0}
        ).status_code
        == 502
    )
    raise_compact(requests.HTTPError("failed"))
    assert (
        route_client.post(
            "/api/chat/compact", json={"messages": [1], "keep_recent": 0}
        ).status_code
        == 502
    )

    raise_compact(requests.Timeout("slow"))
    assert (
        route_client.post(
            "/api/chat/compact", json={"messages": [1], "keep_recent": 0}
        ).status_code
        == 504
    )
    raise_compact(requests.ConnectionError("down"))
    assert (
        route_client.post(
            "/api/chat/compact", json={"messages": [1], "keep_recent": 0}
        ).status_code
        == 502
    )
    raise_compact(RuntimeError("bad"))
    assert (
        route_client.post(
            "/api/chat/compact", json={"messages": [1], "keep_recent": 0}
        ).status_code
        == 500
    )

    monkeypatch.setattr(
        index_routes,
        "call_provider_reply",
        lambda messages, settings: SimpleNamespace(text="   ", usage=None),
    )
    assert (
        route_client.post(
            "/api/chat/compact", json={"messages": [1], "keep_recent": 0}
        ).status_code
        == 502
    )


def test_live_state_and_agent_cancel_continue_routes(route_client, monkeypatch):
    state = route_client.get("/api/live/state")
    assert state.status_code == 200
    assert "turns" in state.get_json()
    assert "approvals" in state.get_json()

    assert (
        route_client.post("/api/agent/cancel", json={"turn_id": ""}).status_code == 400
    )
    cancelled = []
    monkeypatch.setattr(
        index_routes, "_cancel_agent_turn", lambda turn_id: cancelled.append(turn_id)
    )
    ok = route_client.post("/api/agent/cancel", json={"turn_id": " t1 "})
    assert ok.status_code == 200
    assert ok.get_json() == {"ok": True, "turn_id": "t1", "cancelled": True}
    assert cancelled == ["t1"]

    assert (
        route_client.post("/api/agent/continue", json={"messages": []}).status_code
        == 400
    )
    monkeypatch.setattr(index_routes, "_wants_stream", lambda body: False)
    monkeypatch.setattr(
        index_routes,
        "_run_agent_turn",
        lambda body, continuation=False: ({"ok": True}, 200),
    )
    continued = route_client.post(
        "/api/agent/continue", json={"messages": [{"role": "user", "content": "hi"}]}
    )
    assert continued.status_code == 200
    assert continued.get_json() == {"ok": True}

    monkeypatch.setattr(index_routes, "_wants_stream", lambda body: True)
    monkeypatch.setattr(
        index_routes,
        "_stream_agent_response",
        lambda body, continuation=False: (index_routes.jsonify({"stream": True}), 200),
    )
    streamed = route_client.post(
        "/api/agent/continue", json={"messages": [{"role": "user", "content": "hi"}]}
    )
    assert streamed.status_code == 200
    assert streamed.get_json() == {"stream": True}


def test_gemini_decisions_route_validation_and_errors(route_client, monkeypatch):
    import requests

    monkeypatch.setattr(index_routes, "load_settings", lambda: {"model": "m"})
    monkeypatch.setattr(index_routes, "get_api_key", lambda provider, settings: "key")

    assert (
        route_client.post(
            "/api/gemini/decisions", data="[]", content_type="application/json"
        ).status_code
        == 400
    )

    monkeypatch.setattr(index_routes, "get_api_key", lambda provider, settings: None)
    assert route_client.post("/api/gemini/decisions", json={}).status_code == 400
    monkeypatch.setattr(index_routes, "get_api_key", lambda provider, settings: "key")

    assert (
        route_client.post("/api/gemini/decisions", json={"questions": {}}).status_code
        == 400
    )
    assert (
        route_client.post(
            "/api/gemini/decisions",
            json={"input": "x" * 32001, "questions": {"q": {}}},
        ).status_code
        == 400
    )

    def decision(payload):
        body = {"input": "decide this", "questions": {"q1": payload}}
        return route_client.post("/api/gemini/decisions", json=body)

    base = {
        "type": "noul",
        "instructions": "choose",
        "criteria": {"true_description": "yes", "false_description": "no"},
    }

    assert (
        route_client.post(
            "/api/gemini/decisions",
            json={"input": "x", "questions": {"bad id": base}},
        ).status_code
        == 400
    )
    assert decision({"type": "bogus", "instructions": "x"}).status_code == 400
    assert decision({"type": "noul", "instructions": "  "}).status_code == 400
    assert (
        decision(
            {"type": "choice", "instructions": "choose", "criteria": {"only": "one"}}
        ).status_code
        == 400
    )
    assert (
        decision(
            {"type": "score", "instructions": "score", "criteria": ["one"]}
        ).status_code
        == 400
    )
    assert (
        decision(
            {"type": "noul", "instructions": "choose", "criteria": "bad"}
        ).status_code
        == 400
    )
    assert (
        decision(
            {
                "type": "noul",
                "instructions": "choose",
                "criteria": {"true_description": 5},
            }
        ).status_code
        == 400
    )

    captured = {}

    class FakeResponse:
        def json(self):
            return {"answers": {"q1": True}, "usage": {"total": 1}}

    def fake_post(path, settings, key, payload, timeout=0):
        captured["path"] = path
        captured["payload"] = payload
        return FakeResponse()

    monkeypatch.setattr(index_routes, "gemini_post", fake_post)
    response = decision(
        {
            "type": "choice",
            "instructions": "choose",
            "criteria": {"a": "first", "b": "second"},
        }
    )
    assert response.status_code == 200
    assert response.get_json()["answers"] == {"q1": True}
    assert captured["payload"]["questions"]["q1"]["criteria"]["a"] == "first"

    list_input = route_client.post(
        "/api/gemini/decisions",
        json={
            "input": [{"text": "part one"}, "skip", {"text": "part two"}],
            "questions": {
                "q1": {
                    "type": "score",
                    "instructions": "score this",
                    "criteria": ["good", "bad"],
                }
            },
        },
    )
    assert list_input.status_code == 200
    assert captured["payload"]["input"] == "part one\npart two"
    assert captured["payload"]["questions"]["q1"]["criteria"] == ["good", "bad"]

    plain = route_client.post(
        "/api/gemini/decisions",
        json={"input": "decide", "questions": {"q1": base}},
    )
    assert plain.status_code == 200
    assert captured["payload"]["questions"]["q1"]["criteria"] == {
        "true_description": "yes",
        "false_description": "no",
    }

    def post_raises(error):
        monkeypatch.setattr(
            index_routes,
            "gemini_post",
            lambda *a, **k: (_ for _ in ()).throw(error),
        )

    monkeypatch.setattr(
        index_routes, "gemini_error_detail", lambda response, key: "provider detail"
    )
    post_raises(requests.HTTPError("failed"))
    assert decision(base).status_code == 502
    post_raises(requests.ConnectionError("down"))
    assert decision(base).status_code == 502
    post_raises(RuntimeError("runtime failure"))
    assert decision(base).status_code == 502


def test_gemini_agents_and_live_token_routes(route_client, monkeypatch):
    import requests

    monkeypatch.setattr(
        index_routes,
        "load_settings",
        lambda: {"model": "m", "gemini_live_model": "saved-live"},
    )
    monkeypatch.setattr(index_routes, "get_api_key", lambda provider, settings: "key")
    monkeypatch.setattr(index_routes, "normalize_language", lambda value: "en")

    assert (
        route_client.post(
            "/api/gemini/agents", data="[]", content_type="application/json"
        ).status_code
        == 400
    )
    monkeypatch.setattr(index_routes, "get_api_key", lambda provider, settings: None)
    assert (
        route_client.post("/api/gemini/agents", json={"input": "hi"}).status_code == 400
    )
    assert route_client.post("/api/gemini/live-token", json={}).status_code == 400
    monkeypatch.setattr(index_routes, "get_api_key", lambda provider, settings: "key")

    assert (
        route_client.post(
            "/api/gemini/agents", json={"agent": "bad agent!", "input": "hi"}
        ).status_code
        == 400
    )
    assert (
        route_client.post(
            "/api/gemini/agents", json={"agent": "agent-1", "input": " "}
        ).status_code
        == 400
    )
    assert (
        route_client.post(
            "/api/gemini/agents", json={"agent": "agent-1", "input": "x" * 20001}
        ).status_code
        == 400
    )

    captured = {}

    class FakeResponse:
        def __init__(self, data):
            self.data = data

        def json(self):
            return self.data

    def fake_post(path, settings, key, payload, timeout=0):
        captured["path"] = path
        captured["payload"] = payload
        if path == "/interactions":
            return FakeResponse({"id": "int-1", "output_text": "hello", "steps": []})
        return FakeResponse({"name": "live-token-123"})

    monkeypatch.setattr(index_routes, "gemini_post", fake_post)
    monkeypatch.setattr(
        index_routes, "gemini_agent_answer", lambda steps: "agent answer"
    )
    agent = route_client.post(
        "/api/gemini/agents",
        json={
            "agent": "agent-1",
            "input": "hi",
            "environment": "local",
            "previous_interaction_id": " prev ",
        },
    )
    assert agent.status_code == 200
    body = agent.get_json()
    assert body["answer"] == "agent answer"
    assert body["interaction_id"] == "int-1"
    assert captured["path"] == "/interactions"
    assert captured["payload"]["environment"] == "local"
    assert captured["payload"]["previous_interaction_id"] == "prev"

    def post_raises(error):
        monkeypatch.setattr(
            index_routes,
            "gemini_post",
            lambda *a, **k: (_ for _ in ()).throw(error),
        )

    monkeypatch.setattr(
        index_routes, "gemini_error_detail", lambda response, key: "provider detail"
    )
    post_raises(requests.HTTPError("failed"))
    assert (
        route_client.post(
            "/api/gemini/agents", json={"agent": "agent-1", "input": "hi"}
        ).status_code
        == 502
    )
    assert route_client.post("/api/gemini/live-token", json={}).status_code == 502
    post_raises(requests.ConnectionError("down"))
    assert (
        route_client.post(
            "/api/gemini/agents", json={"agent": "agent-1", "input": "hi"}
        ).status_code
        == 502
    )
    assert route_client.post("/api/gemini/live-token", json={}).status_code == 502
    post_raises(RuntimeError("runtime failure"))
    assert (
        route_client.post(
            "/api/gemini/agents", json={"agent": "agent-1", "input": "hi"}
        ).status_code
        == 502
    )
    assert route_client.post("/api/gemini/live-token", json={}).status_code == 502

    monkeypatch.setattr(index_routes, "gemini_post", lambda *a, **k: FakeResponse([]))
    assert (
        route_client.post(
            "/api/gemini/agents", json={"agent": "agent-1", "input": "hi"}
        ).status_code
        == 502
    )
    assert route_client.post("/api/gemini/live-token", json={}).status_code == 502

    monkeypatch.setattr(index_routes, "gemini_post", fake_post)
    live = route_client.post("/api/gemini/live-token", json={"model": "live-model"})
    assert live.status_code == 200
    assert captured["payload"]["uses"] == 1
    assert live.get_json().get("model") == "live-model"

    live_empty = route_client.post("/api/gemini/live-token", json={"model": ""})
    assert live_empty.status_code == 200

    monkeypatch.setattr(
        index_routes,
        "gemini_capabilities",
        lambda settings, language: {"live_default": "discovered-live"},
    )
    discovered = route_client.post("/api/gemini/live-token", json={})
    assert discovered.status_code == 200
    assert discovered.get_json().get("model") in {"discovered-live", "saved-live"}

    monkeypatch.setattr(
        index_routes,
        "gemini_capabilities",
        lambda settings, language: (_ for _ in ()).throw(ValueError("no caps")),
    )
    fallback = route_client.post("/api/gemini/live-token", json={"model": ""})
    assert fallback.status_code == 200
