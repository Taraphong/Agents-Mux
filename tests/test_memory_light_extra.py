"""Light Sleep ingestion edge cases in core.memory.light."""

import json
import sqlite3
import sys
from datetime import timedelta
from pathlib import Path

from core.memory import config as memory_config
from core.memory import index as memory_index
from core.memory import light as memory_light
from core.memory import text as memory_text

CONVERSATION = "11111111-1111-1111-1111-111111111111"


def write_history(messages, *, conversation_id=CONVERSATION, **extra):
    stamp = (memory_config.now_local() - timedelta(hours=1)).isoformat(
        timespec="seconds"
    )
    folder = memory_config.HISTORY_ROOT / stamp[:10]
    folder.mkdir(parents=True, exist_ok=True)
    record = {
        "id": conversation_id,
        "title": "Test chat",
        "updated_at": stamp,
        "created_at": stamp,
        "locked": False,
        "pinned": False,
        "messages": messages,
    }
    record.update(extra)
    path = folder / f"01-00-00_{conversation_id}.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    return path, record, stamp


def light_config(**overrides):
    config = {"include_locked": False, "dedupe": 0.5}
    config.update(overrides)
    return config


def insert_candidate(connection, conversation_id, text, *, state="staged"):
    normalized = memory_text.normalize_text(memory_text._redact(text))
    comparison = memory_text.compare_text(normalized)
    norm_hash = memory_text._hash(comparison.lower())
    vector = memory_light.embed(comparison)
    connection.execute(
        "INSERT INTO candidate (id, conversation_id, message_idx, text, context, "
        "norm_hash, occurrences, first_seen, last_seen, state, embedding) "
        "VALUES (?, ?, 0, ?, '', ?, 1, ?, ?, ?, ?)",
        (
            "cand-1",
            conversation_id,
            normalized,
            norm_hash,
            memory_config._iso(memory_config.now_local()),
            memory_config._iso(memory_config.now_local()),
            state,
            memory_index._pack(vector),
        ),
    )
    return norm_hash


def test_iter_history_skips_hidden_corrupt_and_non_conversation_files(engine):
    history_root = memory_config.HISTORY_ROOT
    history_root.mkdir(parents=True, exist_ok=True)
    (history_root / ".hidden.json").write_text('{"messages": []}', encoding="utf-8")
    (history_root / "broken.json").write_text("{broken", encoding="utf-8")
    (history_root / "not-record.json").write_text("[]", encoding="utf-8")
    good, record, _stamp = write_history([{"role": "user", "content": "hello"}])

    yielded = list(memory_light._iter_history())
    assert [path for path, _ in yielded] == [good]
    assert yielded[0][1]["id"] == record["id"]


def test_conversation_id_falls_back_to_file_name_then_hash(tmp_path):
    assert (
        memory_light._conversation_id({}, tmp_path / f"chat_{CONVERSATION}.json")
        == CONVERSATION
    )
    fallback = memory_light._conversation_id({}, tmp_path / "plain.json")
    assert len(fallback) == 36
    assert fallback == memory_light._hash(str(tmp_path / "plain.json"))[:36]


def test_scheduled_conversation_ids_handles_import_and_bad_jobs(monkeypatch):
    monkeypatch.setitem(sys.modules, "core.schedule_store", None)
    assert memory_light._scheduled_conversation_ids() == set()
    monkeypatch.undo()

    import core.schedule_store as schedule_store

    monkeypatch.setattr(
        schedule_store,
        "load_schedules",
        lambda: [
            "junk",
            {"conversation_id": "  conv-1  "},
            {"conversation_id": ""},
        ],
    )
    assert memory_light._scheduled_conversation_ids() == {"conv-1"}


def test_is_scheduled_conversation_checks_ids_markers_and_shapes():
    assert memory_light._is_scheduled_conversation({}, "conv", {"conv"}) is True
    assert memory_light._is_scheduled_conversation({}, "other", {"conv"}) is False
    assert (
        memory_light._is_scheduled_conversation({"messages": "bad"}, "other", set())
        is False
    )
    assert (
        memory_light._is_scheduled_conversation(
            {"messages": [{"schedule_id": "job"}]}, "other", set()
        )
        is True
    )
    assert (
        memory_light._is_scheduled_conversation(
            {"messages": [{"role": "user"}]}, "other", set()
        )
        is False
    )


class FakeConnection:
    def __init__(self, message_ids, failing_tables=()):
        self.message_ids = message_ids
        self.failing_tables = set(failing_tables)
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((sql, params))
        for table in self.failing_tables:
            if table in sql and sql.lstrip().startswith("DELETE"):
                raise sqlite3.DatabaseError(f"no table {table}")

        class Result:
            def __init__(self, rows):
                self.rows = rows

            def __iter__(self):
                return iter(self.rows)

        if sql.lstrip().startswith("SELECT id FROM message"):
            return Result([{"id": message_id} for message_id in self.message_ids])
        return Result([])


def test_purge_scheduled_conversations_removes_rows_and_swallows_index_errors():
    connection = FakeConnection([1, 2], failing_tables=("message_fts", "message_vec"))
    removed = memory_light._purge_scheduled_conversations(
        connection, {"conv-a", "conv-b"}, fts_ready=True, vec_ready=True
    )
    assert removed == 4
    statements = [sql for sql, _params in connection.calls]
    assert sum("DELETE FROM message_fts" in sql for sql in statements) == 4
    assert sum("DELETE FROM message_vec" in sql for sql in statements) == 4
    assert any("DELETE FROM candidate" in sql for sql in statements)
    assert any("DELETE FROM source" in sql for sql in statements)

    skipped = FakeConnection([])
    assert (
        memory_light._purge_scheduled_conversations(
            skipped, {"conv"}, fts_ready=False, vec_ready=False
        )
        == 0
    )
    assert not any("message_fts" in sql for sql, _ in skipped.calls)


def test_near_duplicate_returns_the_closest_recent_candidate():
    text = "the deployment key lives in the safe"
    vector = memory_light.embed(text)
    rows = [
        {
            "id": "matching",
            "text": text,
            "embedding": memory_index._pack(vector),
        },
        {
            "id": "other",
            "text": "something unrelated",
            "embedding": memory_index._pack(
                memory_light.embed("completely different topic")
            ),
        },
    ]

    class RowResult:
        def __init__(self, data):
            self.data = data

        def fetchall(self):
            return self.data

    class RowConnection(FakeConnection):
        def execute(self, sql, params=()):
            self.calls.append((sql, params))
            return RowResult(rows)

    found = memory_light._near_duplicate(RowConnection([]), vector, 0.5)
    assert found["id"] == "matching"
    assert memory_light._near_duplicate(RowConnection([]), vector, 1.1) is None


def test_stage_candidate_skips_short_and_forgotten_text(engine):
    with memory_index._session() as connection:
        outcome = memory_light._stage_candidate(
            connection,
            conversation_id=CONVERSATION,
            message_index=0,
            text="too short",
            context="",
            timestamp=memory_config._iso(),
            dedupe=0.5,
        )
        assert outcome == "skipped"

        forgotten_text = "the launch key lives inside the blue safe"
        normalized = memory_text.normalize_text(memory_text._redact(forgotten_text))
        comparison = memory_text.compare_text(normalized)
        norm_hash = memory_text._hash(comparison.lower())
        connection.execute(
            "INSERT INTO forgotten (text_hash, forgotten_at, text) VALUES (?, ?, ?)",
            (norm_hash, memory_config._iso(), forgotten_text),
        )
        outcome = memory_light._stage_candidate(
            connection,
            conversation_id=CONVERSATION,
            message_index=0,
            text=forgotten_text,
            context="",
            timestamp=memory_config._iso(),
            dedupe=0.5,
        )
        assert outcome == "skipped"


def test_stage_candidate_merges_exact_and_near_duplicates(engine):
    with memory_index._session() as connection:
        text = "The deployment key lives in the safe https://a.example/page"
        insert_candidate(connection, CONVERSATION, text)
        outcome = memory_light._stage_candidate(
            connection,
            conversation_id=CONVERSATION,
            message_index=0,
            text=text,
            context="",
            timestamp=memory_config._iso(),
            dedupe=0.5,
        )
        assert outcome == "merged"

        different = "The deployment key lives in the safe https://b.example/page"
        outcome = memory_light._stage_candidate(
            connection,
            conversation_id=CONVERSATION,
            message_index=1,
            text=different,
            context="",
            timestamp=memory_config._iso(),
            dedupe=0.2,
        )
        assert outcome == "new"

        same_link_variant = (
            "The deployment key lives in the safe! https://a.example/page."
        )
        outcome = memory_light._stage_candidate(
            connection,
            conversation_id=CONVERSATION,
            message_index=2,
            text=same_link_variant,
            context="",
            timestamp=memory_config._iso(),
            dedupe=0.2,
        )
        assert outcome == "merged"


def test_append_daily_note_handles_empty_updates_and_read_errors(engine):
    assert (
        memory_light._append_daily_note(CONVERSATION, "Chat", "2026-01-01", []) is False
    )
    note_path = memory_light._day_note_path("2026-01-01")
    note_path.parent.mkdir(parents=True, exist_ok=True)
    note_path.mkdir()
    assert (
        memory_light._append_daily_note(
            CONVERSATION, "Chat", "2026-01-01", [(0, "You", "hello there")]
        )
        is False
    )


def test_append_daily_note_writes_creates_and_updates_blocks(engine):
    updates = [(0, "You", "hello there")]
    assert (
        memory_light._append_daily_note(CONVERSATION, "Chat", "2026-01-01", updates)
        is True
    )
    note_path = memory_light._day_note_path("2026-01-01")
    text = note_path.read_text(encoding="utf-8")
    assert text.startswith("# Notes for 2026-01-01")
    assert f"<!-- conv:{CONVERSATION} -->" in text
    assert "<!-- msg:0 -->" in text

    assert (
        memory_light._append_daily_note(CONVERSATION, "Chat", "2026-01-01", updates)
        is False
    )

    more = updates + [(1, "Assistant", "hi there")]
    assert (
        memory_light._append_daily_note(CONVERSATION, "Chat", "2026-01-01", more)
        is True
    )
    updated_text = note_path.read_text(encoding="utf-8")
    assert updated_text.count(f"<!-- conv:{CONVERSATION} -->") == 1
    assert "<!-- msg:1 -->" in updated_text
    assert updated_text.count("hello there") == 1


def test_append_daily_note_creates_a_second_section_without_a_blank_line(engine):
    note_path = memory_light._day_note_path("2026-01-02")
    note_path.parent.mkdir(parents=True, exist_ok=True)
    note_path.write_text("# my own notes", encoding="utf-8")

    first = "22222222-2222-2222-2222-222222222222"
    assert (
        memory_light._append_daily_note(
            first, "Chat", "2026-01-02", [(0, "You", "one")]
        )
        is True
    )
    text = note_path.read_text(encoding="utf-8")
    assert "# my own notes\n## Chat" in text

    second = "33333333-3333-3333-3333-333333333333"
    assert (
        memory_light._append_daily_note(
            second, "Other", "2026-01-02", [(0, "You", "two")]
        )
        is True
    )
    text = note_path.read_text(encoding="utf-8")
    assert f"<!-- conv:{first} -->" in text
    assert f"<!-- conv:{second} -->" in text


def test_append_daily_note_inserts_before_a_following_section(engine):
    note_path = memory_light._day_note_path("2026-01-03")
    note_path.parent.mkdir(parents=True, exist_ok=True)
    marker = f"<!-- conv:{CONVERSATION} -->"
    note_path.write_text(
        f"# Notes\n\n## Chat\n{marker}\n- old <!-- msg:0 -->\n\n## Later\n- keep me\n",
        encoding="utf-8",
    )

    assert (
        memory_light._append_daily_note(
            CONVERSATION, "Chat", "2026-01-03", [(0, "You", "old"), (1, "You", "new")]
        )
        is True
    )
    text = note_path.read_text(encoding="utf-8")
    assert "<!-- msg:1 -->" in text
    assert text.index("<!-- msg:1 -->") < text.index("## Later")
    assert "- keep me" in text


def test_append_daily_note_ignores_chmod_errors(engine, monkeypatch):
    def fail_chmod(*_args, **_kwargs):
        raise OSError("unsupported")

    monkeypatch.setattr(memory_light.os, "chmod", fail_chmod)
    assert (
        memory_light._append_daily_note(
            CONVERSATION, "Chat", "2026-01-04", [(0, "You", "hello")]
        )
        is True
    )


def test_day_note_path_validates_the_date(engine):
    assert memory_light._day_note_path("2026-01-05").name == "2026-01-05.md"
    assert memory_light._day_note_path("../../etc/passwd").name != "passwd.md"
    assert memory_light._day_note_path(None).name == (
        memory_config.now_local().strftime("%Y-%m-%d.md")
    )


def test_light_sleep_skips_locked_unchanged_and_scheduled_records(engine, monkeypatch):
    import core.schedule_store

    locked_id = "44444444-4444-4444-4444-444444444444"
    locked_path, *_ = write_history(
        [{"role": "user", "content": "locked message text"}],
        conversation_id=locked_id,
        locked=True,
    )
    scheduled_id = "55555555-5555-5555-5555-555555555555"
    write_history(
        [{"role": "user", "content": "cron output text", "schedule_id": "job-1"}],
        conversation_id=scheduled_id,
    )
    unchanged_id = "66666666-6666-6666-6666-666666666666"
    _path, _record, stamp = write_history(
        [{"role": "user", "content": "normal conversation message here"}],
        conversation_id=unchanged_id,
    )
    monkeypatch.setattr(
        core.schedule_store,
        "load_schedules",
        lambda: [{"conversation_id": scheduled_id}],
    )

    with memory_index._session() as connection:
        first = memory_light.light_sleep(
            connection, light_config(), "run-1", dry_run=False
        )
        assert first["conversations"] == 1
        second = memory_light.light_sleep(
            connection, light_config(), "run-2", dry_run=False
        )
        assert second["conversations"] == 0
        rows = connection.execute(
            "SELECT COUNT(*) FROM source WHERE conversation_id = ?", (unchanged_id,)
        ).fetchone()[0]
        assert rows == 1
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM message WHERE conversation_id = ?",
                (locked_id,),
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM message WHERE conversation_id = ?",
                (scheduled_id,),
            ).fetchone()[0]
            == 0
        )
    assert locked_path.exists()
    assert stamp


def test_light_sleep_filters_messages_and_records_merges(engine, monkeypatch):
    import core.schedule_store

    monkeypatch.setattr(core.schedule_store, "load_schedules", lambda: [])
    user_text = "This deployment note is long enough to become a candidate"
    with memory_index._session() as connection:
        insert_candidate(connection, "existing-conv", user_text, state="staged")

    conversation_id = "77777777-7777-7777-7777-777777777777"
    messages = [
        "not a dict",
        {"role": "system", "content": "system instruction text"},
        {"role": "user", "content": "short"},
        {"role": "user", "content": "/help me with this command"},
        {
            "role": "user",
            "content": "Tool output should be archived maybe",
            "tool_result": True,
        },
        {"role": "assistant", "content": "assistant answer without a user turn before"},
        {"role": "user", "content": user_text},
        {"role": "user", "content": user_text},
        {"role": "assistant", "content": "assistant answer without a user turn before"},
    ]
    frozen = memory_config.now_local().replace(
        hour=12, minute=0, second=0, microsecond=0
    )
    monkeypatch.setattr(memory_config, "now_local", lambda: frozen)
    monkeypatch.setattr(memory_light, "now_local", lambda: frozen)
    write_history(messages, conversation_id=conversation_id)

    with memory_index._session() as connection:
        stats = memory_light.light_sleep(
            connection,
            light_config(dedupe=0.5),
            "run-1",
            dry_run=False,
        )
        assert stats["messages"] >= 2
        assert stats["merged_candidates"] == 2
        assert stats["notes_written"] == 1
        note_path = memory_light._day_note_path(frozen.strftime("%Y-%m-%d"))
        note_text = note_path.read_text(encoding="utf-8")
        assert note_text.count(user_text) == 1
        assert "/help" not in note_text
        assert "Tool output" not in note_text


def test_light_sleep_survives_fts_and_vector_insert_errors(engine, monkeypatch):
    import core.schedule_store

    monkeypatch.setattr(core.schedule_store, "load_schedules", lambda: [])
    monkeypatch.setattr(memory_light, "_vec_state", lambda _connection: {"ready": True})
    conversation_id = "88888888-8888-8888-8888-888888888888"
    write_history(
        [{"role": "user", "content": "A new message written for the index only"}],
        conversation_id=conversation_id,
    )

    class FlakyConnection:
        def __init__(self, real):
            self.real = real

        def execute(self, sql, params=()):
            statement = sql.lstrip().upper()
            if statement.startswith("INSERT") and (
                "MESSAGE_FTS" in statement or "MESSAGE_VEC" in statement
            ):
                raise sqlite3.DatabaseError("table missing")
            return self.real.execute(sql, params)

        def __getattr__(self, name):
            return getattr(self.real, name)

    with memory_index._session() as real:
        memory_index._set_meta(real, "fts5_ready", "1")
        stats = memory_light.light_sleep(
            FlakyConnection(real), light_config(), "run-1", dry_run=False
        )
    assert stats["messages"] == 1


def test_light_sleep_dry_run_skips_notes_and_purges(engine, monkeypatch):
    import core.schedule_store

    monkeypatch.setattr(core.schedule_store, "load_schedules", lambda: [])
    conversation_id = "99999999-9999-9999-9999-999999999999"
    write_history(
        [{"role": "user", "content": "A dry run should not write any note file"}],
        conversation_id=conversation_id,
    )
    frozen = memory_config.now_local()
    monkeypatch.setattr(memory_light, "now_local", lambda: frozen)
    with memory_index._session() as connection:
        stats = memory_light.light_sleep(
            connection, light_config(), "run-1", dry_run=True
        )
    assert stats["notes_written"] == 0
    note_path = memory_light._day_note_path(frozen.strftime("%Y-%m-%d"))
    assert not note_path.exists()


def test_light_sleep_logs_a_purge_of_scheduled_rows(engine, monkeypatch):
    import core.schedule_store

    from core.log import APP_LOGS

    scheduled_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    monkeypatch.setattr(
        core.schedule_store,
        "load_schedules",
        lambda: [{"conversation_id": scheduled_id}],
    )
    with memory_index._session() as connection:
        connection.execute(
            "INSERT INTO message (conversation_id, idx, role, text, norm_hash, ts) "
            "VALUES (?, 0, 'user', 'old cron text', 'hash-old', '2026-01-01')",
            (scheduled_id,),
        )
        memory_light.light_sleep(connection, light_config(), "run-1", dry_run=False)

    assert any(entry.get("event") == "memory.schedule" for entry in APP_LOGS)
    with memory_index._session() as connection:
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM message WHERE conversation_id = ?",
                (scheduled_id,),
            ).fetchone()[0]
            == 0
        )


def test_is_slash_command_and_tool_result_helpers():
    assert memory_light._is_slash_command("  /models gpt") is True
    assert memory_light._is_slash_command("hello /models") is False
    assert memory_light._is_tool_result({"tool_result": True}) is True
    assert memory_light._is_tool_result({"content": "x"}) is False
    assert memory_light._is_tool_result("not a dict") is False


def test_daily_note_path_directory(engine):
    path = Path(memory_light._day_note_path("2026-02-02"))
    assert path.parent == memory_config.MEMORY_DIR
