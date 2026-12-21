"""Server-side task queue: storage, endpoints and the background worker."""

import json
import time

import core.history as history_module
import core.task_queue_store as queue_store
import pytest


def make_client():
    from flask import Flask

    from routes.index import index_bp

    app = Flask(__name__)
    app.register_blueprint(index_bp)
    return app.test_client()


def setup_history(tmp_path, monkeypatch, conversation_id, messages=None, **extra):
    from routes import index as index_routes

    root = tmp_path / "history"
    root.mkdir(exist_ok=True)
    record = {
        "id": conversation_id,
        "title": "Queue test",
        "kind": "chat",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
        "generation": "gen-1",
        "messages": list(messages or []),
    }
    record.update(extra)
    path = root / f"2026-01-01_{conversation_id}.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(index_routes, "HISTORY_ROOT", root)
    monkeypatch.setattr(history_module, "HISTORY_ROOT", root)
    monkeypatch.setattr(history_module, "HISTORY_ROOT_TEXT", str(root))
    return root, path


def read_record(path):
    return json.loads(path.read_text(encoding="utf-8"))


def wait_until(predicate, timeout=3.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


@pytest.fixture()
def queue_file(tmp_path, monkeypatch):
    path = tmp_path / "task-queues.json"
    monkeypatch.setattr(queue_store, "TASK_QUEUE_FILE", path)
    return path


def test_store_actions_persist_order_and_failed_state(
    tmp_path, monkeypatch, queue_file
):
    cid = "a" * 36
    state = queue_store.enqueue_task(cid, {"text": " first "})
    first_id = state["items"][0]["id"]
    state = queue_store.enqueue_task(
        cid, {"text": "second", "skills": ["s1", "s1"], "attachment": {"name": "a.txt"}}
    )
    second_id = state["items"][1]["id"]
    assert isinstance(first_id, str) and first_id != second_id
    assert state["items"][1]["skills"] == ["s1"]
    assert state["items"][1]["attachment"] == {"name": "a.txt"}

    assert (
        queue_store.edit_task(cid, second_id, " edited ")["items"][1]["text"]
        == "edited"
    )
    moved = queue_store.move_task(cid, second_id, -1)
    assert [item["text"] for item in moved["items"]] == ["edited", " first "]
    assert queue_store.set_paused(cid, True)["paused"] is True
    assert queue_store.list_queue_conversation_ids() == []
    assert queue_store.set_paused(cid, False)["paused"] is False
    assert queue_store.list_queue_conversation_ids() == [cid]

    running = queue_store.pop_next_task(cid, "turn-1", 100.0)
    assert running["text"] == "edited"
    assert running["turn_id"] == "turn-1"
    assert queue_store.pop_next_task(cid, "turn-x", 101.0) is None
    assert queue_store.request_cancel_running(cid, "skip") == "turn-1"
    assert queue_store.cancel_action_for_running(cid, "turn-1") == "skip"

    failed = queue_store.fail_running(cid, "turn-1")
    assert failed["running"] is None
    assert failed["items"][0]["failed"] is True
    assert failed["items"][0]["text"] == "edited"
    retry_id = failed["items"][0]["id"]
    retried = queue_store.retry_task(cid, retry_id)
    assert retried["items"][0].get("failed") is None
    assert retried["items"][0]["id"] != retry_id
    persisted = queue_store.task_queue_state(cid)
    assert [item["text"] for item in persisted["items"]] == ["edited", " first "]

    assert (
        queue_store.remove_task(cid, persisted["items"][1]["id"])["items"][0]["text"]
        == "edited"
    )
    assert queue_store.set_approval_hold(cid, now=100.0, seconds=10) is True
    assert queue_store.approval_hold_active(cid, now=105.0) is True
    assert queue_store.approval_hold_active(cid, now=111.0) is False
    assert queue_store.clear_approval_hold(cid) is True
    assert queue_store.clear_waiting(cid)["items"] == []
    assert queue_store.task_queue_state(cid)["items"] == []


def test_store_recover_stale_running_marks_failed(tmp_path, monkeypatch, queue_file):
    cid = "b" * 36
    queue_store.enqueue_task(cid, {"text": "one"})
    queue_store.pop_next_task(cid, "turn-stale", 1.0)
    queue_store.recover_stale_running()
    state = queue_store.task_queue_state(cid)
    assert state["running"] is None
    assert state["items"][0]["text"] == "one"
    assert state["items"][0]["failed"] is True


def test_queue_endpoints_require_history_and_mutate_server_state(
    tmp_path, monkeypatch, queue_file
):
    cid = "c" * 36
    setup_history(tmp_path, monkeypatch, cid)
    client = make_client()

    assert client.get(f"/api/history/{'d' * 36}/queue").status_code == 404
    assert client.get(f"/api/history/{cid}/queue").get_json() == {
        "items": [],
        "paused": False,
        "running": None,
    }

    response = client.post(
        f"/api/history/{cid}/queue/items",
        json={"text": "one", "skills": ["s"]},
    )
    assert response.status_code == 200
    first_id = response.get_json()["items"][0]["id"]
    assert isinstance(first_id, str)
    response = client.post(f"/api/history/{cid}/queue/items", json={"text": "two"})
    second_id = response.get_json()["items"][1]["id"]

    assert (
        client.post(
            f"/api/history/{cid}/queue/items/{first_id}/edit", json={"text": " "}
        ).status_code
        == 400
    )
    response = client.post(
        f"/api/history/{cid}/queue/items/{first_id}/edit", json={"text": "edited"}
    )
    assert response.get_json()["items"][0]["text"] == "edited"
    response = client.post(
        f"/api/history/{cid}/queue/items/{second_id}/move", json={"offset": -1}
    )
    assert [item["text"] for item in response.get_json()["items"]] == ["two", "edited"]
    assert (
        client.patch(f"/api/history/{cid}/queue", json={"paused": True}).get_json()[
            "paused"
        ]
        is True
    )
    assert (
        client.patch(f"/api/history/{cid}/queue", json={"paused": False}).get_json()[
            "paused"
        ]
        is False
    )
    response = client.delete(f"/api/history/{cid}/queue/items/{first_id}")
    assert response.status_code == 200
    assert [item["text"] for item in response.get_json()["items"]] == ["two"]
    assert client.delete(f"/api/history/{cid}/queue/items/missing").status_code == 404
    assert client.delete(f"/api/history/{cid}/queue").get_json()["items"] == []

    # Replacing imports a local temporary queue when a chat is first saved.
    response = client.put(
        f"/api/history/{cid}/queue",
        json={"items": [{"text": "local"}], "paused": False},
    )
    assert [item["text"] for item in response.get_json()["items"]] == ["local"]
    # Reordering a resumed answer through PATCH keeps its durable metadata.
    response = client.patch(
        f"/api/history/{cid}",
        json={
            "messages": [
                {
                    "role": "assistant",
                    "content": "resumed",
                    "message_id": "m-resumed",
                    "model": "test-model",
                    "queued": True,
                    "approval_deadline": 123,
                }
            ]
        },
    )
    stored = response.get_json()["messages"][0]
    assert stored["model"] == "test-model"
    assert stored["queued"] is True
    assert "approval_deadline" not in stored
    assert client.delete(f"/api/history/{cid}").status_code == 200
    assert queue_store.task_queue_state(cid)["items"] == []


def test_worker_runs_queued_tasks_to_history_without_a_page(
    tmp_path, monkeypatch, queue_file
):
    from routes import index as index_routes

    cid = "e" * 36
    _, path = setup_history(
        tmp_path,
        monkeypatch,
        cid,
        messages=[
            {"role": "user", "content": "old question", "message_id": "u-old"},
            {"role": "assistant", "content": "old answer", "message_id": "a-old"},
        ],
    )
    queue_store.enqueue_task(cid, {"text": "first queued"})
    queue_store.enqueue_task(cid, {"text": "second queued"})
    seen = []

    def fake_turn(body, continuation, language):
        seen.append((body, continuation, language))
        last = body["messages"][-1]
        assert last["message_id"]
        return {
            "answer": f"answer to {last['content']}",
            "model": "test-model",
            "usage": {"total_tokens": 3},
        }, 200

    monkeypatch.setattr(index_routes, "_run_queued_turn", fake_turn)
    # Each finished task wakes the loop; point that wake at the starter so the
    # test drains two tasks without starting the global background thread.
    monkeypatch.setattr(
        index_routes,
        "notify_task_queue_worker",
        lambda: index_routes._start_next_queued_task(cid),
    )
    index_routes._start_next_queued_task(cid)
    assert wait_until(
        lambda: (
            queue_store.task_queue_state(cid)
            == {"items": [], "paused": False, "running": None}
        )
    )
    assert wait_until(lambda: len(read_record(path)["messages"]) == 6)
    record = read_record(path)
    assert [item["content"] for item in record["messages"][2:]] == [
        "first queued",
        "answer to first queued",
        "second queued",
        "answer to second queued",
    ]
    assert record["messages"][3]["model"] == "test-model"
    assert record["messages"][3]["message_id"]
    assert record["messages"][2]["queued"] is True
    assert record["messages"][3]["queued"] is True
    assert [item[0]["messages"][-1]["content"] for item in seen] == [
        "first queued",
        "second queued",
    ]
    assert seen[0][2] == "en"


def test_worker_failure_rolls_back_prompt_and_marks_task_failed(
    tmp_path, monkeypatch, queue_file
):
    from routes import index as index_routes

    cid = "f" * 36
    original = [
        {"role": "user", "content": "old question", "message_id": "u-old"},
        {"role": "assistant", "content": "old answer", "message_id": "a-old"},
    ]
    _, path = setup_history(tmp_path, monkeypatch, cid, messages=original)
    item_id = queue_store.enqueue_task(cid, {"text": "will fail"})["items"][0]["id"]
    monkeypatch.setattr(
        index_routes,
        "_run_queued_turn",
        lambda body, continuation, language: ({"error": "boom"}, 500),
    )
    monkeypatch.setattr(index_routes, "notify_task_queue_worker", lambda: None)
    index_routes._start_next_queued_task(cid)
    assert wait_until(
        lambda: (
            queue_store.task_queue_state(cid)["running"] is None
            and queue_store.task_queue_state(cid)["items"]
        )
    )
    state = queue_store.task_queue_state(cid)
    assert state["items"][0]["failed"] is True
    assert state["items"][0]["id"] != item_id
    assert [item["content"] for item in read_record(path)["messages"]] == [
        "old question",
        "old answer",
    ]


def test_worker_stop_restores_failed_and_skip_moves_on(
    tmp_path, monkeypatch, queue_file
):
    import threading

    from routes import index as index_routes

    cid = "1" * 36
    original = [{"role": "user", "content": "old", "message_id": "u-old"}]
    _, path = setup_history(tmp_path, monkeypatch, cid, messages=original)
    queue_store.enqueue_task(cid, {"text": "running task"})
    queue_store.enqueue_task(cid, {"text": "next task"})
    client = make_client()

    started = threading.Event()
    release = threading.Event()

    def fake_turn(body, continuation, language):
        started.set()
        assert release.wait(3)
        return {"cancelled": True}, 409

    monkeypatch.setattr(index_routes, "_run_queued_turn", fake_turn)
    monkeypatch.setattr(index_routes, "notify_task_queue_worker", lambda: None)

    # Stop: the task becomes the failed head, and the next task waits for Retry
    # or Skip; the appended prompt is removed from history.
    index_routes._start_next_queued_task(cid)
    assert started.wait(2)
    assert wait_until(lambda: queue_store.task_queue_state(cid)["running"])
    turn_id = queue_store.task_queue_state(cid)["running"]["turn_id"]
    response = client.post(f"/api/history/{cid}/queue/running/stop")
    assert response.status_code == 200
    assert queue_store.cancel_action_for_running(cid, turn_id) == "stop"
    release.set()
    assert wait_until(lambda: queue_store.task_queue_state(cid)["running"] is None)
    state = queue_store.task_queue_state(cid)
    assert state["items"][0]["text"] == "running task"
    assert state["items"][0]["failed"] is True
    assert [item["content"] for item in read_record(path)["messages"]] == ["old"]

    # Skip: after Retry starts the failed task again, skipping drops it and
    # leaves the next waiting task at the head without restoring the prompt.
    retry_id = state["items"][0]["id"]
    client.post(f"/api/history/{cid}/queue/items/{retry_id}/retry")
    started.clear()
    release.clear()
    index_routes._start_next_queued_task(cid)
    assert started.wait(2)
    assert wait_until(lambda: queue_store.task_queue_state(cid)["running"])
    turn_id = queue_store.task_queue_state(cid)["running"]["turn_id"]
    response = client.post(f"/api/history/{cid}/queue/running/skip")
    assert response.status_code == 200
    assert queue_store.cancel_action_for_running(cid, turn_id) == "skip"
    release.set()
    assert wait_until(lambda: queue_store.task_queue_state(cid)["running"] is None)
    state = queue_store.task_queue_state(cid)
    assert state["items"][0]["text"] == "next task"
    assert state["items"][0].get("failed") is None
    assert [item["content"] for item in read_record(path)["messages"]] == ["old"]


def test_approval_hold_closes_gap_until_continuation_turn_starts(
    tmp_path, monkeypatch, queue_file
):
    import threading

    import core.tools
    from flask import Response

    from routes import index as index_routes

    cid = "3" * 36
    setup_history(
        tmp_path,
        monkeypatch,
        cid,
        messages=[
            {
                "role": "assistant",
                "content": "waiting for approval",
                "message_id": "approval-message",
                "tool_request": {
                    "name": "run_command",
                    "arguments": {"command": "echo hi"},
                },
                "approval_id": "stored-approval",
                "approval_expires_at": time.time() + 300,
            }
        ],
    )
    queue_store.enqueue_task(cid, {"text": "next queued task"})
    client = make_client()
    monkeypatch.setattr(index_routes, "load_settings", lambda: {"machine_access": True})
    monkeypatch.setattr(index_routes, "_tool_needs_approval", lambda *_a, **_k: True)
    monkeypatch.setattr(
        index_routes,
        "run_local_tool",
        lambda name, arguments, approved=False: {"ok": True},
    )
    approval_id, _expires = core.tools.request_tool_approval(
        "run_command", {"command": "echo hi"}
    )
    response = client.post(
        "/api/tools/execute",
        json={
            "name": "run_command",
            "arguments": {"command": "echo hi"},
            "approval_id": approval_id,
            "conversation_id": cid,
        },
    )
    assert response.status_code == 200
    assert response.get_json()["ok"] is True
    assert queue_store.approval_hold_active(cid) is True

    # The page clears the stored card before it posts the continuation turn.
    # The hold must keep the worker from starting the next task in that gap.
    response = client.post(
        f"/api/history/{cid}/approvals/clear",
        json={"message_id": "approval-message"},
    )
    assert response.status_code == 200
    calls = []
    monkeypatch.setattr(index_routes, "notify_task_queue_worker", lambda: None)
    monkeypatch.setattr(
        index_routes,
        "_run_queued_turn",
        lambda body, continuation, language: (
            calls.append(body) or ({"answer": "later"}, 200)
        ),
    )
    index_routes._start_next_queued_task(cid)
    time.sleep(0.05)
    assert queue_store.task_queue_state(cid)["running"] is None
    assert calls == []

    # The streaming continuation turn clears the hold only after its active
    # turn is visible; the worker still waits for that turn to finish.
    started = threading.Event()
    release = threading.Event()

    def fake_turn(body, emit=None, continuation=False):
        started.set()
        assert release.wait(3)
        return {"answer": "continued"}, 200

    monkeypatch.setattr(index_routes, "_run_agent_turn", fake_turn)
    monkeypatch.setattr(
        index_routes,
        "_turn_event_response",
        lambda turn_id, after=0: Response("ok"),
    )
    response = client.post(
        "/api/chat",
        json={
            "stream": True,
            "conversation_id": cid,
            "turn_id": "queue-approval-continuation",
            "messages": [{"role": "user", "content": "tool result"}],
        },
    )
    assert response.status_code == 200
    assert started.wait(2)
    assert queue_store.approval_hold_active(cid) is False
    index_routes._start_next_queued_task(cid)
    time.sleep(0.05)
    assert calls == []
    release.set()
    assert wait_until(lambda: not index_routes._conversation_has_active_turn(cid))
    monkeypatch.setattr(
        index_routes,
        "notify_task_queue_worker",
        lambda: index_routes._start_next_queued_task(cid),
    )
    index_routes._start_next_queued_task(cid)
    assert wait_until(lambda: len(calls) == 1)
    assert wait_until(
        lambda: (
            queue_store.task_queue_state(cid)
            == {"items": [], "paused": False, "running": None}
        )
    )


def test_worker_waits_for_an_active_turn_or_a_pending_approval(
    tmp_path, monkeypatch, queue_file
):
    from routes import index as index_routes

    cid = "2" * 36
    setup_history(tmp_path, monkeypatch, cid, messages=[])
    queue_store.enqueue_task(cid, {"text": "waiting"})
    monkeypatch.setattr(index_routes, "notify_task_queue_worker", lambda: None)
    calls = []
    monkeypatch.setattr(
        index_routes,
        "_run_queued_turn",
        lambda body, continuation, language: (
            calls.append(body) or ({"answer": "ok"}, 200)
        ),
    )

    turn_id = "active-turn-test"
    index_routes._register_agent_turn(
        turn_id, resumable=True, conversation_id=cid, kind="chat"
    )
    try:
        index_routes._start_next_queued_task(cid)
        time.sleep(0.05)
        assert queue_store.task_queue_state(cid)["running"] is None
        assert [
            item["text"] for item in queue_store.task_queue_state(cid)["items"]
        ] == ["waiting"]
    finally:
        index_routes._publish_agent_final(turn_id, {"answer": "done"}, 200)

    # A pending approval in history also holds the queue.
    _, path = setup_history(
        tmp_path,
        monkeypatch,
        cid,
        messages=[
            {
                "role": "assistant",
                "content": "waiting for approval",
                "tool_request": {"name": "run_command"},
                "approval_expires_at": time.time() + 300,
            }
        ],
    )
    index_routes._start_next_queued_task(cid)
    time.sleep(0.05)
    assert queue_store.task_queue_state(cid)["running"] is None
    assert calls == []

    # After the approval expires the waiting task can start.
    record = read_record(path)
    record["messages"][0]["approval_expires_at"] = time.time() - 1
    path.write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(
        index_routes,
        "notify_task_queue_worker",
        lambda: index_routes._start_next_queued_task(cid),
    )
    index_routes._start_next_queued_task(cid)
    assert wait_until(lambda: len(calls) == 1)
    assert wait_until(
        lambda: (
            queue_store.task_queue_state(cid)
            == {"items": [], "paused": False, "running": None}
        )
    )


def test_queue_items_reorder_to_an_absolute_target_index(
    tmp_path, monkeypatch, queue_file
):
    cid = "9" * 36
    setup_history(tmp_path, monkeypatch, cid)
    client = make_client()

    ids = [
        queue_store.enqueue_task(cid, {"text": text})["items"][-1]["id"]
        for text in ("one", "two", "three")
    ]
    moved = queue_store.move_task_to_index(cid, ids[2], 0)
    assert [item["text"] for item in moved["items"]] == ["three", "one", "two"]
    with pytest.raises(ValueError):
        queue_store.move_task_to_index(cid, ids[0], 3)
    with pytest.raises(ValueError):
        queue_store.move_task_to_index(cid, ids[0], -1)

    response = client.post(
        f"/api/history/{cid}/queue/items/{ids[0]}/move", json={"index": 2}
    )
    assert response.status_code == 200
    assert [item["text"] for item in response.get_json()["items"]] == [
        "three",
        "two",
        "one",
    ]
    assert (
        client.post(
            f"/api/history/{cid}/queue/items/{ids[0]}/move", json={"index": 3}
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/history/{cid}/queue/items/{ids[0]}/move", json={"index": True}
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/history/{cid}/queue/items/missing/move", json={"index": 0}
        ).status_code
        == 404
    )
    # The existing one-step buttons still swap by offset.
    response = client.post(
        f"/api/history/{cid}/queue/items/{ids[0]}/move", json={"offset": -1}
    )
    assert [item["text"] for item in response.get_json()["items"]] == [
        "three",
        "one",
        "two",
    ]
    # Moving past either end leaves the order unchanged and is not an error,
    # both in the store and through the route.
    before = queue_store.task_queue_state(cid)
    for item_id, offset in ((ids[2], -1), (ids[1], 1)):
        assert queue_store.move_task(cid, item_id, offset) == before
        response = client.post(
            f"/api/history/{cid}/queue/items/{item_id}/move",
            json={"offset": offset},
        )
        assert response.status_code == 200
        assert response.get_json() == before
    # A missing item is still reported as not found.
    assert queue_store.move_task(cid, "missing", 1) is None
    assert (
        client.post(
            f"/api/history/{cid}/queue/items/missing/move", json={"offset": 1}
        ).status_code
        == 404
    )
    response = client.post(
        f"/api/history/{cid}/queue/items/{ids[0]}/move", json={"offset": 1}
    )
    assert response.status_code == 200
    assert [item["text"] for item in response.get_json()["items"]] == [
        "three",
        "two",
        "one",
    ]
