"""Extra coverage for index routes: history dedup, task queue and agent errors."""

import os
import time
import uuid
from types import SimpleNamespace

import pytest
import requests
from flask import Flask

import routes.index as index_routes
from core import history as history_module
from core import ratelimit
from core.config import TEMPLATES_ROOT
from core.providers import ProviderEmptyResponse, ProviderReply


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
    monkeypatch.setattr(index_routes, "APP_STARTED_AT", time.time() - 10)
    index_routes.ACTIVE_AGENT_TURNS.clear()
    index_routes._APPROVALS_CACHE["at"] = 0.0
    index_routes._APPROVALS_CACHE["items"] = []
    ratelimit.API_RATE_LIMITS.clear()
    app = Flask(__name__, template_folder=str(TEMPLATES_ROOT))
    app.jinja_env.globals["asset_url"] = lambda page, filename: (
        f"/templates/{page}/{filename}"
    )
    app.register_blueprint(index_routes.index_bp)
    yield app.test_client()
    ratelimit.API_RATE_LIMITS.clear()
    index_routes.ACTIVE_AGENT_TURNS.clear()


def _new_history(client, **overrides):
    record = {
        "id": str(uuid.uuid4()),
        "title": "Test chat",
        "messages": [],
    }
    record.update(overrides)
    return index_routes.save_history(record)


def test_history_list_dedups_and_skips_broken_files(route_client):
    root = index_routes.HISTORY_ROOT
    (root / "broken.json").write_text("{bad", encoding="utf-8")
    # Older copy first, newer copy second: the newer record replaces it.
    (root / "a-old.json").write_text(
        '{"id": "dup", "title": "old", "updated_at": "2026-01-01"}', encoding="utf-8"
    )
    (root / "b-new.json").write_text(
        '{"id": "dup", "title": "new", "updated_at": "2026-01-02"}', encoding="utf-8"
    )
    # Newer copy first, older copy second: the older one is skipped.
    (root / "a-newer.json").write_text(
        '{"id": "dup2", "title": "newer", "updated_at": "2026-02-02"}', encoding="utf-8"
    )
    (root / "b-older.json").write_text(
        '{"id": "dup2", "title": "older", "updated_at": "2026-02-01"}', encoding="utf-8"
    )
    response = route_client.get("/api/history")
    items = {item["id"]: item for item in response.get_json()["items"]}
    assert items["dup"]["title"] == "new"
    assert items["dup2"]["title"] == "newer"


def test_status_probe_rate_limit(route_client, monkeypatch):
    monkeypatch.setattr(
        index_routes, "rate_limit_response", lambda bucket: ("limited", 429)
    )
    response = route_client.get("/api/status?provider=openai")
    assert response.status_code == 429
    assert response.get_data(as_text=True) == "limited"


def test_task_queue_routes_missing_and_error_paths(route_client, monkeypatch):
    missing = "missing-conversation"
    assert route_client.get(f"/api/history/{missing}/queue").status_code == 404
    assert (
        route_client.post(
            f"/api/history/{missing}/queue/items", json={"text": "x"}
        ).status_code
        == 404
    )
    assert route_client.put(f"/api/history/{missing}/queue", json={}).status_code == 404
    assert (
        route_client.patch(
            f"/api/history/{missing}/queue", json={"paused": True}
        ).status_code
        == 404
    )
    assert route_client.delete(f"/api/history/{missing}/queue").status_code == 404
    assert (
        route_client.delete(f"/api/history/{missing}/queue/items/1").status_code == 404
    )
    assert (
        route_client.post(
            f"/api/history/{missing}/queue/items/1/edit", json={"text": "x"}
        ).status_code
        == 404
    )
    assert (
        route_client.post(
            f"/api/history/{missing}/queue/items/1/move", json={"offset": 1}
        ).status_code
        == 404
    )
    assert (
        route_client.post(f"/api/history/{missing}/queue/items/1/retry").status_code
        == 404
    )
    assert (
        route_client.post(f"/api/history/{missing}/queue/running/stop").status_code
        == 404
    )
    assert (
        route_client.post(f"/api/history/{missing}/queue/running/bogus").status_code
        == 400
    )

    record = _new_history(route_client)
    cid = record["id"]
    monkeypatch.setattr(index_routes, "notify_task_queue_worker", lambda: None)

    monkeypatch.setattr(
        index_routes,
        "enqueue_task_queue_item",
        lambda *a, **k: (_ for _ in ()).throw(index_routes.TaskQueueFull()),
    )
    assert (
        route_client.post(
            f"/api/history/{cid}/queue/items", json={"text": "x"}
        ).status_code
        == 409
    )
    monkeypatch.setattr(
        index_routes,
        "enqueue_task_queue_item",
        lambda *a, **k: (_ for _ in ()).throw(ValueError("bad")),
    )
    assert (
        route_client.post(
            f"/api/history/{cid}/queue/items", json={"text": "x"}
        ).status_code
        == 400
    )

    monkeypatch.setattr(
        index_routes,
        "replace_task_queue_waiting",
        lambda *a, **k: (_ for _ in ()).throw(ValueError("bad")),
    )
    assert route_client.put(f"/api/history/{cid}/queue", json={}).status_code == 400

    assert route_client.patch(f"/api/history/{cid}/queue", json={}).status_code == 400

    monkeypatch.setattr(index_routes, "edit_task_queue_item", lambda *a, **k: None)
    assert (
        route_client.post(
            f"/api/history/{cid}/queue/items/{uuid.uuid4().hex}/edit",
            json={"text": "x"},
        ).status_code
        == 404
    )

    assert (
        route_client.post(
            f"/api/history/{cid}/queue/items/{uuid.uuid4().hex}/move",
            json={"offset": 0},
        ).status_code
        == 400
    )

    monkeypatch.setattr(index_routes, "retry_task_queue_item", lambda *a, **k: None)
    assert (
        route_client.post(
            f"/api/history/{cid}/queue/items/{uuid.uuid4().hex}/retry"
        ).status_code
        == 404
    )

    monkeypatch.setattr(index_routes, "request_cancel_running", lambda *a, **k: "")
    assert (
        route_client.post(f"/api/history/{cid}/queue/running/stop").status_code == 404
    )


def test_task_queue_worker_loop_and_start(monkeypatch):
    events: list[tuple] = []
    monkeypatch.setattr(
        index_routes, "log_event", lambda *args, **kwargs: events.append(args)
    )
    started: list[str] = []
    monkeypatch.setattr(
        index_routes,
        "_start_next_queued_task",
        lambda cid: started.append(cid),
    )
    calls: list[str] = []

    def list_ids():
        calls.append("ids")
        if len(calls) == 1:
            raise RuntimeError("scan failed")
        return ["conv-1"]

    monkeypatch.setattr(index_routes, "list_queue_conversation_ids", list_ids)

    class StopLoop(Exception):
        pass

    class FakeWake:
        def __init__(self):
            self.waits = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def wait(self, timeout=None):
            self.waits += 1
            if self.waits >= 2:
                raise StopLoop()

    wake = FakeWake()
    monkeypatch.setattr(index_routes, "TASK_QUEUE_WAKE", wake)
    with pytest.raises(StopLoop):
        index_routes._task_queue_worker_loop()
    assert started == ["conv-1"]
    assert any(item[0] == "queue.worker_error" for item in events)
    assert wake.waits == 2

    recovered: list[str] = []
    monkeypatch.setattr(
        index_routes, "recover_stale_running", lambda: recovered.append("ok")
    )
    threads: list[object] = []

    class FakeThread:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            threads.append(self)

        def start(self):
            threads.append("started")

    monkeypatch.setattr(index_routes.threading, "Thread", FakeThread)
    monkeypatch.setattr(index_routes, "_TASK_QUEUE_WORKER_STARTED", False)
    monkeypatch.setattr(index_routes, "_TASK_QUEUE_APP", None)
    index_routes.start_task_queue_worker("app-1")
    assert index_routes._TASK_QUEUE_APP == "app-1"
    assert recovered == ["ok"]
    assert threads[-1] == "started"
    assert index_routes._TASK_QUEUE_WORKER_STARTED is True
    index_routes.start_task_queue_worker("app-2")
    assert index_routes._TASK_QUEUE_APP == "app-2"
    assert recovered == ["ok"]
    assert len([item for item in threads if item == "started"]) == 1


def _patch_chat(monkeypatch, provider, **settings_overrides):
    settings = {
        "provider": "openai",
        "model": "test-model",
        "base_url": "",
        "system_prompt": "",
        "machine_access": True,
        "command_mode": "auto",
        "agent_tool_timeout": 30,
    }
    settings.update(settings_overrides)
    logs: list[tuple] = []
    monkeypatch.setattr(index_routes, "load_settings", lambda: settings)
    monkeypatch.setattr(index_routes, "build_system_prompt", lambda *_a, **_k: "system")
    monkeypatch.setattr(index_routes, "call_provider_reply", provider)
    monkeypatch.setattr(
        index_routes,
        "run_local_tool",
        lambda name, arguments, approved=False: {"tool": name, "ok": True},
    )
    monkeypatch.setattr(
        index_routes, "log_event", lambda *args, **kwargs: logs.append(args)
    )
    return settings, logs


def test_agent_turn_fallback_provider_and_request_options(engine, monkeypatch):
    import app as app_module

    calls: list[dict] = []

    def provider(messages, settings, tools=None):
        calls.append(dict(settings))
        if len(calls) == 1:
            raise requests.HTTPError("down", response=SimpleNamespace(status_code=500))
        return ProviderReply(text="fallback answer", usage={})

    _patch_chat(
        monkeypatch,
        provider,
        base_url="https://old.example",
        fallback_enabled=True,
        fallback_provider="gemini",
        fallback_model="fb-model",
    )
    monkeypatch.setattr(
        index_routes, "list_skills", lambda: [{"name": "known"}, {"name": "other"}]
    )
    with app_module.app.test_request_context(
        "/api/chat",
        method="POST",
        json={
            "messages": [{"role": "user", "content": "hello"}],
            "turn_id": "turn-fallback",
            "lang": "en",
            "skills": ["known", "missing"],
            "thinking_level": "high",
            "model": " m2 ",
        },
    ):
        payload, status = index_routes._run_agent_turn(
            {
                "messages": [{"role": "user", "content": "hello"}],
                "turn_id": "turn-fallback",
                "lang": "en",
                "skills": ["known", "missing"],
                "thinking_level": "high",
                "model": " m2 ",
            }
        )
    assert status == 200
    assert payload["answer"] == "fallback answer"
    assert payload["fallback_used"] == "fb-model"
    assert payload["provider"] == "gemini"
    assert calls[0]["skills"] == ["known"]
    assert calls[0]["thinking_level"] == "high"
    assert calls[0]["model"] == "m2"
    assert calls[1]["provider"] == "gemini"
    assert calls[1]["base_url"] == ""
    assert calls[1]["model"] == "fb-model"


def test_agent_turn_error_handlers_and_validation(engine, monkeypatch):
    import app as app_module

    def run_turn(error=None, reply=None, body_overrides=None, continuation=False):
        def provider(messages, settings, tools=None):
            if error is not None:
                raise error
            return reply

        _patch_chat(monkeypatch, provider)
        body = {
            "messages": [{"role": "user", "content": "hello"}],
            "turn_id": uuid.uuid4().hex,
            "lang": "en",
        }
        body.update(body_overrides or {})
        with app_module.app.test_request_context("/api/chat", method="POST", json=body):
            return index_routes._run_agent_turn(body, continuation=continuation)

    rate_response = SimpleNamespace(status_code=429, text="slow down")
    payload, status = run_turn(error=requests.HTTPError("busy", response=rate_response))
    assert status == 503 and "error" in payload

    payload, status = run_turn(
        error=requests.HTTPError(
            "down", response=SimpleNamespace(status_code=500, text="x")
        )
    )
    assert status == 502 and "error" in payload

    payload, status = run_turn(error=requests.HTTPError("no response"))
    assert status == 502 and "error" in payload

    payload, status = run_turn(error=requests.Timeout("slow"))
    assert status == 504 and "error" in payload

    payload, status = run_turn(error=requests.ConnectionError("down"))
    assert status == 502 and "error" in payload

    payload, status = run_turn(error=index_routes.ProviderCancelled())
    assert status == 409

    payload, status = run_turn(error=ProviderEmptyResponse("empty", "STOP"))
    assert status == 502 and "error" in payload

    payload, status = run_turn(error=ProviderEmptyResponse("empty", "odd"))
    assert status == 502 and "error" in payload

    payload, status = run_turn(error=RuntimeError("boom"))
    assert status == 500 and "error" in payload

    payload, status = run_turn(body_overrides={"messages": "bad"}, continuation=True)
    assert status == 400

    payload, status = run_turn(body_overrides={"messages": []})
    assert status == 400

    payload, status = run_turn(reply=ProviderReply(text="ok", usage={}))
    assert status == 200

    # A tool result at the end seeds the next answer's step row.
    turn_id = uuid.uuid4().hex
    original_finish = index_routes._finish_agent_turn
    monkeypatch.setattr(index_routes, "_finish_agent_turn", lambda tid: None)
    try:
        with app_module.app.test_request_context("/api/chat", method="POST", json={}):
            payload, status = index_routes._run_agent_turn(
                {
                    "messages": [
                        {"role": "user", "content": "hi"},
                        {
                            "role": "tool",
                            "tool_name": "read_file",
                            "tool_result": True,
                            "content": 'Read file\n{"ok": true}',
                        },
                    ],
                    "turn_id": turn_id,
                    "lang": "en",
                }
            )
        assert status == 200
        state = index_routes.ACTIVE_AGENT_TURNS.get(turn_id) or {}
        assert state.get("seed_steps", [{}])[0].get("tool") == "read_file"
    finally:
        index_routes.ACTIVE_AGENT_TURNS.pop(turn_id, None)
        monkeypatch.setattr(index_routes, "_finish_agent_turn", original_finish)


def test_agent_turn_tool_marker_repair_and_unreadable(engine, monkeypatch):
    import app as app_module

    replies = iter(
        [
            ProviderReply(text="<tool_call>{bad json}</tool_call>", usage={}),
            ProviderReply(text="done", usage={}),
        ]
    )
    logs: list[tuple] = []

    def provider_once(messages, settings, tools=None):
        return next(replies)

    _settings, logs = _patch_chat(monkeypatch, provider_once)
    body = {
        "messages": [{"role": "user", "content": "work"}],
        "turn_id": "turn-repair",
        "lang": "en",
        "agent_mode": True,
    }
    with app_module.app.test_request_context("/api/chat", method="POST", json=body):
        payload, status = index_routes._run_agent_turn(body)
    assert status == 200
    assert payload["answer"] == "done"
    assert any(item[0] == "tool.parse_failed" for item in logs)
    assert any(item[0] == "tool.repair_requested" for item in logs)

    _settings, logs = _patch_chat(
        monkeypatch,
        lambda messages, settings, tools=None: ProviderReply(
            text="<tool_call>{bad}</tool_call>", usage={}
        ),
    )
    body = {
        "messages": [{"role": "user", "content": "work"}],
        "turn_id": "turn-unreadable",
        "lang": "en",
        "agent_mode": True,
    }
    with app_module.app.test_request_context("/api/chat", method="POST", json=body):
        payload, status = index_routes._run_agent_turn(body)
    assert status == 502
    assert "error" in payload
    assert any(item[0] == "tool.unreadable" for item in logs)

    _settings, logs = _patch_chat(
        monkeypatch,
        lambda messages, settings, tools=None: ProviderReply(
            text="",
            usage={},
            tool_calls=[{"id": "1", "name": "ask_user", "arguments": "bad"}],
        ),
    )
    body = {
        "messages": [{"role": "user", "content": "work"}],
        "turn_id": "turn-question-invalid",
        "lang": "en",
        "agent_mode": True,
    }
    with app_module.app.test_request_context("/api/chat", method="POST", json=body):
        payload, status = index_routes._run_agent_turn(body)
    assert status == 202
    assert any(item[0] == "tool.question_invalid" for item in logs)

    _settings, logs = _patch_chat(
        monkeypatch,
        lambda messages, settings, tools=None: ProviderReply(
            text="partial", usage={"finish_reason": "length"}
        ),
    )
    body = {
        "messages": [{"role": "user", "content": "hello"}],
        "turn_id": "turn-cut",
        "lang": "en",
    }
    with app_module.app.test_request_context("/api/chat", method="POST", json=body):
        payload, status = index_routes._run_agent_turn(body)
    assert status == 200
    assert payload["answer"].startswith("partial")
    assert len(payload["answer"]) > len("partial")
    assert any(item[0] == "chat.reply_cut" for item in logs)
