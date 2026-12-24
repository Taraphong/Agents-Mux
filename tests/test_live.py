"""The live change signal behind the page's instant refresh."""

import json

import core.live as live


def make_client():
    from flask import Flask

    from routes.index import index_bp

    app = Flask(__name__)
    app.register_blueprint(index_bp)
    return app.test_client()


def chunk_text(chunk: object) -> str:
    return chunk.decode() if isinstance(chunk, bytes) else str(chunk)


def test_publish_wakes_a_reader_with_the_changed_views():
    start = live.revision()
    live.publish("usage")
    revision, topics = live.wait_since(start, timeout=0)
    assert revision == start + 1
    assert topics == ("usage",)


def test_live_state_reports_a_running_turn():
    from routes import index as index_routes

    client = make_client()
    index_routes._register_agent_turn(
        "turn-live-state", resumable=True, conversation_id="c" * 36, kind="agent"
    )
    try:
        body = client.get("/api/live/state").get_json()
    finally:
        index_routes.ACTIVE_AGENT_TURNS.pop("turn-live-state", None)
    assert [turn["conversation_id"] for turn in body["turns"]] == ["c" * 36]
    assert body["approvals"] == []


def test_live_state_lists_a_waiting_approval(tmp_path, monkeypatch):
    import json
    import time

    from routes import index as index_routes

    record = {
        "id": "a" * 36,
        "title": "waiting",
        "messages": [
            {
                "role": "assistant",
                "tool_request": {"name": "run_command"},
                "approval_expires_at": time.time() + 300,
            }
        ],
    }
    (tmp_path / f"2026-01-01_{'a' * 36}.json").write_text(
        json.dumps(record), encoding="utf-8"
    )
    monkeypatch.setattr(index_routes, "HISTORY_ROOT", tmp_path)
    monkeypatch.setattr(
        index_routes, "_APPROVALS_CACHE", {"at": 0.0, "items": []}, raising=False
    )
    body = make_client().get("/api/live/state").get_json()
    assert [item["conversation_id"] for item in body["approvals"]] == ["a" * 36]
    assert body["approvals"][0]["tool"] == "run_command"


def test_deleting_a_conversation_clears_its_waiting_approval(tmp_path, monkeypatch):
    import time

    from core import history as history_module
    from core.tools import PENDING_TOOL_REQUESTS
    from routes import index as index_routes

    conversation_id = "b" * 36
    record = {
        "id": conversation_id,
        "title": "waiting",
        "messages": [
            {
                "role": "assistant",
                "tool_request": {"name": "run_command"},
                "approval_id": "approval-delete-test",
                "approval_expires_at": time.time() + 300,
            }
        ],
    }
    (tmp_path / f"2026-01-01_{conversation_id}.json").write_text(
        json.dumps(record), encoding="utf-8"
    )
    monkeypatch.setattr(index_routes, "HISTORY_ROOT", tmp_path)
    monkeypatch.setattr(history_module, "HISTORY_ROOT", tmp_path)
    monkeypatch.setattr(
        index_routes, "_APPROVALS_CACHE", {"at": 0.0, "items": []}, raising=False
    )
    monkeypatch.setitem(
        PENDING_TOOL_REQUESTS,
        "approval-delete-test",
        {"name": "run_command", "arguments": {}, "created_at": time.time()},
    )
    client = make_client()
    assert client.get("/api/live/state").get_json()["approvals"]
    revision = live.revision()

    response = client.delete(f"/api/history/{conversation_id}")

    assert response.status_code == 200
    assert client.get("/api/live/state").get_json()["approvals"] == []
    assert "approval-delete-test" not in PENDING_TOOL_REQUESTS
    _, topics = live.wait_since(revision, timeout=0)
    assert {"approvals", "history"} <= set(topics)


def test_memory_changes_are_a_known_view():
    start = live.revision()
    live.publish("memory")
    assert live.wait_since(start, timeout=0)[1] == ("memory",)


def test_only_known_view_names_are_published():
    start = live.revision()
    # An unknown name is dropped, so a caller cannot send arbitrary text to
    # every open page.
    live.publish("api-key=secret")
    live.publish("")
    assert live.revision() == start


def test_settings_changes_are_not_a_live_topic():
    start = live.revision()
    live.publish("settings")
    assert live.revision() == start


def test_a_wait_without_a_change_keeps_the_revision():
    current = live.revision()
    revision, topics = live.wait_since(current, timeout=0.01)
    assert revision == current
    assert topics == ()


def test_the_live_endpoint_streams_one_change_event():
    client = make_client()
    response = client.get("/api/live")
    assert response.status_code == 200
    assert response.mimetype == "text/event-stream"
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Accel-Buffering"] == "no"
    stream = response.response
    # The stream opens at the current revision, so only later changes arrive.
    assert chunk_text(next(stream)) == "retry: 3000\n\n"
    assert chunk_text(next(stream)) == ": connected\n\n"
    live.publish("usage")
    event = chunk_text(next(stream))
    assert event.startswith("event: change\n")
    payload = json.loads(event.split("data: ", 1)[1])
    assert payload["topics"] == ["usage"]
    # The event names the changed view only; no conversation data travels on it.
    assert set(payload) == {"revision", "topics"}
    stream.close()


def test_logs_after_returns_only_newer_records(monkeypatch, tmp_path):
    import core.log as log_module

    monkeypatch.setattr(log_module, "LOG_FILE", tmp_path / "app.log")
    client = make_client()
    full = client.get("/api/logs").get_json()
    assert isinstance(full["last_seq"], int)
    marker = "after-marker-1"
    log_module.log_event("live-test", marker)
    tail = client.get(f"/api/logs?after={full['last_seq']}").get_json()
    # A background thread may log at the same time, so keep this record only.
    assert all(int(item.get("seq") or 0) > full["last_seq"] for item in tail["items"])
    items = [item for item in tail["items"] if item.get("event") == "live-test"]
    assert len(items) == 1
    assert items[0]["message"] == marker
    assert items[0]["seq"] > 0
    assert tail["last_seq"] >= items[0]["seq"]


def test_logs_endpoint_skips_records_with_invalid_sequence_numbers(monkeypatch):
    from routes import index as index_routes

    monkeypatch.setattr(
        index_routes,
        "APP_LOGS",
        __import__("collections").deque(
            [{"seq": "oops", "event": "bad"}, {"seq": 2, "event": "ok"}]
        ),
    )
    response = make_client().get("/api/logs?after=1")
    assert response.status_code == 200
    assert [item["event"] for item in response.get_json()["items"]] == ["ok"]


def test_an_open_stream_marks_its_device_online():
    start = live.revision()
    live.stream_open("device-1")
    try:
        assert "device-1" in live.online_sessions()
        assert live.wait_since(start, timeout=0)[1] == ("presence",)
    finally:
        live.stream_close("device-1")
    assert "device-1" not in live.online_sessions()


def test_a_device_stays_online_while_any_stream_is_open():
    live.stream_open("device-2")
    live.stream_open("device-2")
    live.stream_close("device-2")
    try:
        assert "device-2" in live.online_sessions()
    finally:
        live.stream_close("device-2")
    assert "device-2" not in live.online_sessions()


def test_memory_progress_names_the_working_phase():
    from core import memory

    memory._set_progress("rem")
    try:
        assert memory.progress()["phase"] == "rem"
    finally:
        memory._set_progress("")
    assert memory.progress() == {}


def test_schedules_get_marks_a_running_job(monkeypatch):
    from routes import index as index_routes

    monkeypatch.setattr(
        index_routes,
        "load_schedules",
        lambda: [{"id": "job-a", "name": "a"}, {"id": "job-b", "name": "b"}],
    )
    index_routes.SCHEDULE_RUNNING.add("job-a")
    try:
        body = make_client().get("/api/schedules").get_json()
    finally:
        index_routes.SCHEDULE_RUNNING.discard("job-a")
    running = {item["id"]: item["running"] for item in body["items"]}
    assert running == {"job-a": True, "job-b": False}


def test_one_reader_does_not_consume_another_readers_topics():
    start = live.revision()
    live.publish("schedule")
    assert live.wait_since(start, timeout=0)[1] == ("schedule",)
    # A second page that reads the same window still learns what changed.
    assert live.wait_since(start, timeout=0)[1] == ("schedule",)
