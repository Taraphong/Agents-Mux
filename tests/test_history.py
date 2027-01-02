"""Conversation history storage in core.history."""

import json
import os
import stat
import threading
import uuid

import pytest

from core import history


@pytest.fixture(autouse=True)
def isolated_history(tmp_path, monkeypatch):
    root = tmp_path / "history"
    monkeypatch.setattr(history, "HISTORY_ROOT", root)
    monkeypatch.setattr(
        history, "HISTORY_ROOT_TEXT", os.path.normpath(os.path.realpath(str(root)))
    )
    monkeypatch.setattr(history, "HISTORY_LOCK_FILE", root / ".history.lock")
    monkeypatch.setattr(history, "_HISTORY_FILE_LOCK", None)
    monkeypatch.setattr(history, "HISTORY_LOCK", threading.Lock())
    published = []
    monkeypatch.setattr(
        history, "publish_live_change", lambda topic: published.append(topic)
    )
    yield published
    history._HISTORY_FILE_LOCK = None


def new_id() -> str:
    return str(uuid.uuid4())


def write_record_file(root, record, name=None):
    folder = root / "2026-01-01"
    folder.mkdir(parents=True, exist_ok=True)
    record_id = record.get("id") if isinstance(record, dict) else None
    filename = name or f"12-00-00_{record_id}.json"
    path = folder / filename
    if isinstance(record, str):
        path.write_text(record, encoding="utf-8")
    else:
        path.write_text(json.dumps(record), encoding="utf-8")
    return path


def test_find_history_file_validates_the_id_and_picks_the_newest_copy(tmp_path):
    assert history.find_history_file("not-a-uuid") is None
    assert history.find_history_file(None) is None

    record_id = new_id()
    assert history.find_history_file(record_id) is None

    older = write_record_file(
        history.HISTORY_ROOT, {"id": record_id}, name=f"10-00-00_{record_id}.json"
    )
    newer_dir = history.HISTORY_ROOT / "history" / "2026-01-02"
    newer_dir.mkdir(parents=True)
    newer = newer_dir / f"11-00-00_{record_id}.json"
    newer.write_text(json.dumps({"id": record_id}), encoding="utf-8")
    os.utime(older, (1_000_000, 1_000_000))
    os.utime(newer, (2_000_000, 2_000_000))

    assert history.find_history_file(record_id) == newer

    single = new_id()
    only = write_record_file(history.HISTORY_ROOT, {"id": single})
    assert history.find_history_file(single) == only


def test_find_history_file_treats_stat_errors_as_the_oldest(tmp_path, monkeypatch):
    record_id = new_id()
    first = write_record_file(
        history.HISTORY_ROOT, {"id": record_id}, name=f"10-00-00_{record_id}.json"
    )
    second = history.HISTORY_ROOT / "history"
    second.mkdir(parents=True)
    other = second / f"11-00-00_{record_id}.json"
    other.write_text(json.dumps({"id": record_id}), encoding="utf-8")

    real_stat = history.Path.stat

    def flaky_stat(self, *args, **kwargs):
        if self == first:
            raise OSError("unreadable")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(history.Path, "stat", flaky_stat)
    assert history.find_history_file(record_id) == other


def test_history_file_lock_is_created_once_and_released(tmp_path):
    first = history._get_history_file_lock()
    assert history._get_history_file_lock() is first
    assert first._path == history.HISTORY_LOCK_FILE

    with history.history_mutation_lock():
        assert history.HISTORY_LOCK.locked()
    assert not history.HISTORY_LOCK.locked()

    with pytest.raises(RuntimeError):
        with history.history_mutation_lock():
            raise RuntimeError("boom")
    assert not history.HISTORY_LOCK.locked()


def test_history_generation_reads_generation_then_created_at():
    assert (
        history.history_generation({"generation": "gen-1", "created_at": "old"})
        == "gen-1"
    )
    assert history.history_generation({"created_at": "2026-01-01"}) == "2026-01-01"
    assert history.history_generation({"generation": "", "created_at": ""}) is None
    assert history.history_generation({}) is None
    assert history.history_generation({"creation": 5}) is None


def test_save_history_creates_a_record_with_defaults(isolated_history):
    record = history.save_history({"messages": [{"role": "user", "content": "hi"}]})

    assert record["title"] == "New conversation"
    assert record["kind"] == "chat"
    assert record["locked"] is False
    assert record["pinned"] is False
    assert record["messages"] == [{"role": "user", "content": "hi"}]
    assert record["generation"]
    path = history.find_history_file(record["id"])
    assert path is not None
    assert path.parent == history.HISTORY_ROOT / path.parent.name
    assert json.loads(path.read_text(encoding="utf-8")) == record
    assert isolated_history == ["history"]
    assert stat.S_IMODE(path.stat().st_mode) & 0o600


def test_save_history_generates_an_id_for_an_invalid_one():
    record = history.save_history({"id": "bad-id", "messages": []})
    assert len(record["id"]) == 36
    assert history.find_history_file(record["id"]) is not None


def test_save_history_replaces_corrupt_existing_records(tmp_path):
    conversation_id = new_id()
    path = write_record_file(
        history.HISTORY_ROOT, "{broken", name=f"bad_{conversation_id}.json"
    )
    assert path.exists()

    record = history.save_history(
        {
            "id": conversation_id,
            "messages": [{"role": "user", "content": "hi"}],
            "title": "Fresh",
        }
    )
    assert record["title"] == "Fresh"
    assert json.loads(path.read_text(encoding="utf-8"))["messages"] == [
        {"role": "user", "content": "hi"}
    ]


def test_save_history_rejects_locked_records():
    record = history.save_history({"messages": []})
    path = history.find_history_file(record["id"])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["locked"] = True
    path.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(history.HistoryLocked):
        history.save_history({"id": record["id"], "messages": []})


def test_save_history_keeps_locked_pinned_generation_kind_and_title():
    record = history.save_history(
        {
            "messages": [],
            "title": "First title",
            "kind": "agent",
            "created_at": "2026-01-01T00:00:00+00:00",
        }
    )
    path = history.find_history_file(record["id"])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["pinned"] = True
    data["handoff"] = {"work_id": "abc", "at": "2026-01-02T00:00:00+00:00"}
    path.write_text(json.dumps(data), encoding="utf-8")

    updated = history.save_history({"id": record["id"], "messages": [{"a": 1}]})

    assert updated["pinned"] is True
    assert updated["locked"] is False
    assert updated["title"] == "First title"
    assert updated["kind"] == "agent"
    assert updated["created_at"] == "2026-01-01T00:00:00+00:00"
    assert updated["generation"] == record["generation"]
    assert updated["handoff"] == {
        "work_id": "abc",
        "at": "2026-01-02T00:00:00+00:00",
    }


def test_save_history_ignores_an_empty_handoff_and_message_kind():
    record = history.save_history({"messages": [], "kind": "other", "title": "   "})
    assert record["kind"] == "chat"
    assert record["title"] == "New conversation"

    path = history.find_history_file(record["id"])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["handoff"] = {"work_id": "", "at": "x"}
    path.write_text(json.dumps(data), encoding="utf-8")
    updated = history.save_history({"id": record["id"], "messages": []})
    assert "handoff" not in updated


def test_save_history_truncates_long_titles():
    record = history.save_history({"messages": [], "title": "  " + "T" * 150})
    assert len(record["title"]) == 100


def test_save_history_base_message_count_merges_concurrent_appends():
    record = history.save_history(
        {
            "messages": [
                {"message_id": "m1", "content": "one"},
                {"message_id": "m2", "content": "two"},
            ]
        }
    )
    path = history.find_history_file(record["id"])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["messages"].append({"message_id": "m3", "content": "three"})
    data["messages"].append({"message_id": "m4", "content": "four"})
    data["messages"].append("non-dict")
    data["messages"].append({"content": "no id"})
    path.write_text(json.dumps(data), encoding="utf-8")

    updated = history.save_history(
        {
            "id": record["id"],
            "base_message_count": 2,
            "messages": [
                {"message_id": "m1", "content": "one"},
                {"message_id": "m2", "content": "two"},
                {"message_id": "m3", "content": "three"},
                {"message_id": "mine", "content": "appended"},
            ],
        }
    )

    ids = [
        msg.get("message_id") if isinstance(msg, dict) else msg
        for msg in updated["messages"]
    ]
    assert "m3" in ids
    assert "m4" in ids
    assert "mine" in ids
    assert ids.count("m3") == 1
    assert "non-dict" in updated["messages"]
    assert any("no id" in str(msg) for msg in updated["messages"])


def test_save_history_base_message_count_retry_does_not_duplicate_tail():
    record = history.save_history(
        {"messages": [{"message_id": "m1"}, {"message_id": "m2"}]}
    )

    updated = history.save_history(
        {
            "id": record["id"],
            "base_message_count": 1,
            "messages": [{"message_id": "m1"}, {"message_id": "m2"}],
        }
    )
    assert updated["messages"] == [{"message_id": "m1"}, {"message_id": "m2"}]


def test_save_history_ignores_invalid_base_message_counts():
    record = history.save_history({"messages": [{"message_id": "m1"}]})
    for bad in (True, -1, 5, "2"):
        updated = history.save_history(
            {
                "id": record["id"],
                "base_message_count": bad,
                "messages": [{"message_id": "other"}],
            }
        )
        assert updated["messages"] == [{"message_id": "other"}]


def test_history_record_path_rejects_paths_outside_the_root(tmp_path):
    inside = history.history_record_path(history.HISTORY_ROOT / "a.json")
    assert inside == history.HISTORY_ROOT / "a.json"
    with pytest.raises(ValueError, match="Invalid history path"):
        history.history_record_path(tmp_path / "outside.json")
    with pytest.raises(ValueError, match="Invalid history path"):
        history.history_record_path("")


def test_write_history_record_rechecks_the_root_and_cleans_temp():
    target = history.HISTORY_ROOT / "2026-01-01" / "x.json"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(history, "HISTORY_ROOT_TEXT", "/nowhere")
        with pytest.raises(ValueError, match="Invalid history path"):
            history._write_history_record(target, {})


def test_write_history_record_removes_the_temp_file_on_replace_failure(monkeypatch):
    target = history.HISTORY_ROOT / "2026-01-01" / "x.json"

    def fail_replace(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(history.os, "replace", fail_replace)
    with pytest.raises(OSError):
        history._write_history_record(target, {"id": "x"})
    assert list(target.parent.glob(".*.tmp")) == []


def test_save_work_handoff_marks_the_chat_and_stores_the_work():
    source = history.save_history({"messages": [{"role": "user", "content": "chat"}]})

    record, conflict = history.save_work_handoff({"messages": []}, source["id"])

    assert conflict == ""
    assert record is not None
    assert record["id"] != source["id"]
    updated_source = history.load_history_record(source["id"])
    assert updated_source["handoff"]["work_id"] == record["id"]
    assert updated_source["handoff"]["at"]

    blocked, existing = history.save_work_handoff({"messages": []}, source["id"])
    assert blocked is None
    assert existing == record["id"]


def test_save_work_handoff_uses_a_generated_id_for_bad_payloads():
    source = history.save_history({"messages": []})
    record, conflict = history.save_work_handoff(
        {"id": "bad", "messages": []}, source["id"]
    )
    assert conflict == ""
    assert record is not None
    assert len(record["id"]) == 36


def test_save_work_handoff_rejects_invalid_sources():
    with pytest.raises(history.HistoryInvalidSource):
        history.save_work_handoff({"messages": []}, new_id())

    agent = history.save_history({"messages": [], "kind": "agent"})
    with pytest.raises(history.HistoryInvalidSource):
        history.save_work_handoff({"messages": []}, agent["id"])

    chat_id = new_id()
    with pytest.raises(history.HistoryInvalidSource):
        history.save_work_handoff({"id": chat_id, "messages": []}, chat_id)

    with pytest.raises(history.HistoryInvalidSource):
        history.save_work_handoff({"messages": []}, "")


def test_save_work_handoff_can_remark_a_chat_with_a_missing_work_record():
    source = history.save_history({"messages": []})
    path = history.find_history_file(source["id"])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["handoff"] = {"work_id": new_id(), "at": "x"}
    path.write_text(json.dumps(data), encoding="utf-8")

    record, conflict = history.save_work_handoff({"messages": []}, source["id"])
    assert conflict == ""
    assert record["id"] != data["handoff"]["work_id"]


def test_save_work_handoff_rolls_back_the_mark_when_saving_fails(monkeypatch):
    source = history.save_history({"messages": []})

    def fail(_payload):
        raise OSError("disk full")

    monkeypatch.setattr(history, "_save_history_unlocked", fail)
    with pytest.raises(OSError):
        history.save_work_handoff({"messages": []}, source["id"])
    assert "handoff" not in history.load_history_record(source["id"])


def test_save_work_handoff_restores_the_previous_handoff_on_failure(monkeypatch):
    source = history.save_history({"messages": []})
    path = history.find_history_file(source["id"])
    data = json.loads(path.read_text(encoding="utf-8"))
    previous = {"work_id": new_id(), "at": "old"}
    data["handoff"] = previous
    path.write_text(json.dumps(data), encoding="utf-8")

    def fail(_payload):
        raise OSError("disk full")

    monkeypatch.setattr(history, "_save_history_unlocked", fail)
    with pytest.raises(OSError):
        history.save_work_handoff({"messages": []}, source["id"])
    assert history.load_history_record(source["id"])["handoff"] == previous


def test_append_history_messages_validates_inputs_and_record():
    assert history.append_history_messages("bad", [{"content": "x"}]) is None
    assert history.append_history_messages(new_id(), [{"content": "x"}]) is None

    conversation_id = new_id()
    path = write_record_file(
        history.HISTORY_ROOT, "{broken", name=f"bad_{conversation_id}.json"
    )
    assert history.append_history_messages(conversation_id, [{"content": "x"}]) is None

    non_dict = write_record_file(
        history.HISTORY_ROOT, "[]", name=f"list_{conversation_id}.json"
    )
    path.unlink()
    assert history.append_history_messages(conversation_id, [{"content": "x"}]) is None
    non_dict.unlink()


def test_append_history_messages_rejects_locked_and_wrong_generation():
    record = history.save_history({"messages": [{"content": "first"}]})
    with pytest.raises(history.HistoryConflict):
        history.append_history_messages(
            record["id"], [{"content": "x"}], generation="wrong"
        )

    path = history.find_history_file(record["id"])
    data = json.loads(path.read_text(encoding="utf-8"))
    data["locked"] = True
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(history.HistoryLocked):
        history.append_history_messages(record["id"], [{"content": "x"}])


def test_append_history_messages_is_idempotent_and_ignores_bad_items():
    record = history.save_history(
        {"messages": [{"message_id": "m1", "content": "one"}]}
    )

    updated = history.append_history_messages(
        record["id"],
        [
            {"message_id": "m1", "content": "duplicate"},
            "not-a-dict",
            {"message_id": "m2", "content": "two"},
            {"content": "no id"},
        ],
        generation=record["generation"],
    )
    contents = [msg["content"] for msg in updated["messages"]]
    assert contents == ["one", "two", "no id"]

    unchanged = history.append_history_messages(
        record["id"], [{"message_id": "m2", "content": "again"}]
    )
    assert [msg["content"] for msg in unchanged["messages"]] == [
        "one",
        "two",
        "no id",
    ]


def test_append_history_messages_handles_a_record_without_messages():
    conversation_id = new_id()
    write_record_file(history.HISTORY_ROOT, {"id": conversation_id})

    updated = history.append_history_messages(conversation_id, [{"content": "first"}])
    assert updated["messages"] == [{"content": "first"}]


def test_remove_history_message_validates_and_removes():
    assert history.remove_history_message("bad", "m1") is None
    assert history.remove_history_message(new_id(), "") is None
    assert history.remove_history_message(new_id(), "m1") is None

    conversation_id = new_id()
    path = write_record_file(
        history.HISTORY_ROOT, "{broken", name=f"bad_{conversation_id}.json"
    )
    assert history.remove_history_message(conversation_id, "m1") is None
    path.write_text("[]", encoding="utf-8")
    assert history.remove_history_message(conversation_id, "m1") is None
    path.unlink()

    record = history.save_history(
        {
            "messages": [
                {"message_id": "m1", "content": "one"},
                "non-dict",
                {"message_id": "m2", "content": "two"},
            ]
        }
    )
    record_path = history.find_history_file(record["id"])
    data = json.loads(record_path.read_text(encoding="utf-8"))
    data["locked"] = True
    record_path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(history.HistoryLocked):
        history.remove_history_message(record["id"], "m1")

    data["locked"] = False
    data["messages"] = "not-a-list"
    record_path.write_text(json.dumps(data), encoding="utf-8")
    assert (
        history.remove_history_message(record["id"], "m1")["messages"] == "not-a-list"
    )

    data["messages"] = [
        {"message_id": "m1", "content": "one"},
        "non-dict",
        {"message_id": "m2", "content": "two"},
    ]
    record_path.write_text(json.dumps(data), encoding="utf-8")
    updated = history.remove_history_message(record["id"], "m1")
    assert updated["messages"] == ["non-dict", {"message_id": "m2", "content": "two"}]

    unchanged = history.remove_history_message(record["id"], "missing")
    assert len(unchanged["messages"]) == 2


def test_save_discord_turn_skips_empty_turns():
    assert (
        history.save_discord_turn(
            new_id(), "chat", [{"role": "system", "content": "s"}]
        )
        is None
    )


def test_save_discord_turn_appends_to_an_existing_conversation():
    conversation_id = new_id()
    history.save_history(
        {
            "id": conversation_id,
            "title": "Discord chat",
            "messages": [{"role": "user", "content": "old"}],
        }
    )

    history.save_discord_turn(
        conversation_id,
        "Discord chat",
        [
            {"role": "assistant", "content": "previous answer"},
            {"role": "user", "content": "new question"},
            {"role": "assistant", "content": "new answer"},
        ],
    )

    messages = history.load_history_record(conversation_id)["messages"]
    assert [msg["content"] for msg in messages] == [
        "old",
        "new question",
        "new answer",
    ]


def test_save_discord_turn_logs_a_locked_conversation():
    from core.log import APP_LOGS

    conversation_id = new_id()
    history.save_history(
        {
            "id": conversation_id,
            "messages": [{"role": "user", "content": "old"}],
        }
    )
    path = history.find_history_file(conversation_id)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["locked"] = True
    path.write_text(json.dumps(data), encoding="utf-8")

    history.save_discord_turn(
        conversation_id, "title", [{"role": "user", "content": "new"}]
    )
    assert any(entry.get("event") == "discord.locked" for entry in APP_LOGS)
    assert history.load_history_record(conversation_id)["messages"] == [
        {"role": "user", "content": "old"}
    ]


def test_save_discord_turn_creates_a_new_conversation():
    conversation_id = new_id()
    history.save_discord_turn(
        conversation_id,
        "New Discord chat",
        [
            {"role": "system", "content": "system prompt"},
            {"role": "user", "content": "hello"},
        ],
    )
    record = history.load_history_record(conversation_id)
    assert record["title"] == "New Discord chat"
    assert [msg["role"] for msg in record["messages"]] == ["system", "user"]


def test_load_history_record_handles_missing_and_corrupt_files():
    assert history.load_history_record(new_id()) == {}
    assert history.load_history_record("bad") == {}

    conversation_id = new_id()
    write_record_file(
        history.HISTORY_ROOT, "{broken", name=f"bad_{conversation_id}.json"
    )
    assert history.load_history_record(conversation_id) == {}


def test_read_history_file_returns_none_for_bad_files(tmp_path):
    corrupt = tmp_path / "bad.json"
    corrupt.write_text("{broken", encoding="utf-8")
    assert history.read_history_file(corrupt) is None

    non_dict = tmp_path / "list.json"
    non_dict.write_text("[]", encoding="utf-8")
    assert history.read_history_file(non_dict) is None

    binary = tmp_path / "binary.json"
    binary.write_bytes(b"\xff\xfe\x00")
    assert history.read_history_file(binary) is None

    missing = tmp_path / "missing.json"
    assert history.read_history_file(missing) is None

    good = tmp_path / "good.json"
    good.write_text(json.dumps({"id": "x"}), encoding="utf-8")
    assert history.read_history_file(good) == {"id": "x"}
