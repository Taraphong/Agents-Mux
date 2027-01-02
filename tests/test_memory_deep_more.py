"""More edge cases for core.memory.deep: scoring, file errors and markers."""

import uuid
from types import SimpleNamespace

import pytest

from core.memory import deep as memory_deep
from core.memory import index as memory_index

CONVERSATION_ID = "11111111-1111-1111-1111-111111111111"


def promoted_entry(text, *, score=0.5, theme="topic"):
    return {
        "id": str(uuid.uuid4()),
        "text": text,
        "score": score,
        "theme": theme,
        "conversation_id": CONVERSATION_ID,
        "norm_hash": "a" * 64,
    }


def test_importance_of_uses_model_reply_and_local_signals():
    weight, theme = memory_deep._importance_of(
        {"id": "a", "text": "anything"},
        {"a": {"importance": 4, "theme": "Topic"}},
    )
    assert (weight, theme) == (0.8, "Topic")

    weight, theme = memory_deep._importance_of(
        {"id": "a", "text": "anything"}, {"a": {"importance": 5}}
    )
    assert (weight, theme) == (1.0, "")

    text = "remember that " + "x" * 250 + " 123"
    weight, theme = memory_deep._importance_of({"id": "b", "text": text}, {})
    assert weight == 1.0
    assert theme == ""


def test_score_candidates_skips_near_duplicates_in_one_batch(engine):
    config = engine.normalize_settings({"llm": False})
    config["threshold"] = 0.0
    now = memory_deep._iso()
    with memory_index._session() as connection:
        for name in ("c1", "c2"):
            connection.execute(
                "INSERT INTO candidate (id, conversation_id, message_idx, text, "
                "norm_hash, occurrences, first_seen, last_seen, state) "
                "VALUES (?, ?, 0, ?, ?, 3, ?, ?, 'staged')",
                (
                    name,
                    CONVERSATION_ID,
                    "remember that the backup password is 12345",
                    f"hash-{name}",
                    now,
                    now,
                ),
            )
        unique, total = memory_deep.score_candidates(connection, config, {})
    assert total == 2
    assert len(unique) == 1


def test_ensure_heading_ignores_chmod_failure(tmp_path, monkeypatch):
    target = tmp_path / "nested" / "MEMORY.md"
    monkeypatch.setattr(
        memory_deep.os, "chmod", lambda *a, **k: (_ for _ in ()).throw(OSError("no"))
    )
    memory_deep._ensure_heading(target, "## Long-term memory", "# MEMORY")
    assert target.read_text(encoding="utf-8") == "# MEMORY\n\n## Long-term memory\n"


def test_promote_handles_unreadable_memory_file(tmp_path, monkeypatch):
    captured: list[str] = []
    monkeypatch.setattr(
        memory_deep, "_atomic_write_memory", lambda text: captured.append(text)
    )
    monkeypatch.setattr(memory_deep, "MEMORY_FILE", tmp_path)
    item = promoted_entry("a readable memory")
    written = memory_deep.promote([item], limit=10)
    assert written == [item]
    assert captured
    assert memory_deep.MEMORY_HEADING in captured[0]
    assert f"<!-- mem:{item['id']}" in captured[0]


def test_trim_dreams_and_atomic_write_errors(tmp_path, monkeypatch):
    monkeypatch.setattr(
        memory_deep,
        "DREAMS_FILE",
        SimpleNamespace(
            stat=lambda: (_ for _ in ()).throw(OSError("stat failed")),
        ),
    )
    memory_deep._trim_dreams()

    monkeypatch.setattr(memory_deep, "DREAMS_FILE", tmp_path / "DREAMS.md")
    monkeypatch.setattr(
        memory_deep.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("no"))
    )
    monkeypatch.setattr(
        memory_deep.os, "unlink", lambda *a, **k: (_ for _ in ()).throw(OSError("no"))
    )
    with pytest.raises(OSError, match="no"):
        memory_deep._atomic_write_text(tmp_path / "out.txt", "data")


def test_entries_handles_bad_score_and_missing_file(engine, tmp_path, monkeypatch):
    memory_id = str(uuid.uuid4())
    engine.MEMORY_FILE.write_text(
        f"<!-- mem:{memory_id} score=... date=2026-01-01 sources=a,b -->\n"
        f"- hello\n<!-- /mem:{memory_id} -->\n",
        encoding="utf-8",
    )
    items = memory_deep.entries()
    assert len(items) == 1
    assert items[0]["score"] == 0.0
    assert items[0]["text"] == "hello"
    assert items[0]["sources"] == ["a", "b"]

    monkeypatch.setattr(memory_deep, "MEMORY_FILE", tmp_path)
    assert memory_deep.entries() == []


def test_memory_entry_bounds_without_end_marker():
    memory_id = str(uuid.uuid4())
    prefix = f"<!-- mem:{memory_id} score=0.5 date=2026-01-01 sources= -->\n"

    text = prefix + "- one\n<!-- mem:other -->\n- two\n"
    start, end = memory_deep._memory_entry_bounds(text, memory_id)
    assert text[start:end].endswith("- one\n")
    assert end == text.find("<!-- mem:other")

    text = prefix + "- one\n\nmy note\n"
    start, end = memory_deep._memory_entry_bounds(text, memory_id)
    assert text[end:] == "\nmy note\n"

    text = prefix + "- one"
    start, end = memory_deep._memory_entry_bounds(text, memory_id)
    assert end == len(text)


def test_remove_promoted_entries_edges(engine, tmp_path, monkeypatch):
    memory_deep._remove_promoted_entries({str(uuid.uuid4())})

    engine.MEMORY_FILE.write_text("plain notes", encoding="utf-8")
    memory_deep._remove_promoted_entries({str(uuid.uuid4())})
    assert engine.MEMORY_FILE.read_text(encoding="utf-8") == "plain notes"

    monkeypatch.setattr(memory_deep, "MEMORY_FILE", tmp_path)
    memory_deep._remove_promoted_entries({str(uuid.uuid4())})


def test_pin_and_forget_io_and_marker_edges(engine, tmp_path, monkeypatch):
    memory_id = str(uuid.uuid4())
    engine.MEMORY_FILE.write_text(
        f"<!-- mem:{memory_id} score=0.5 date=2026-01-01 sources=x\n- body\n",
        encoding="utf-8",
    )
    assert memory_deep.pin(memory_id, True) is False

    monkeypatch.setattr(memory_deep, "MEMORY_FILE", tmp_path)
    assert memory_deep.pin(memory_id, True) is False

    assert memory_deep.forget("not-a-uuid") is False
    assert memory_deep.forget(memory_id) is False


def test_trim_to_cap_errors_and_missing_bounds(tmp_path, monkeypatch):
    items = [
        {"id": "a", "pinned": False, "score": 0.5, "date": "2026-01-01"},
        {"id": "b", "pinned": False, "score": 0.4, "date": "2026-01-01"},
    ]
    monkeypatch.setattr(memory_deep, "entries", lambda: items)
    assert memory_deep._trim_to_cap("bad") == []

    monkeypatch.setattr(memory_deep, "MEMORY_FILE", tmp_path)
    assert memory_deep._trim_to_cap(1) == []

    text_file = tmp_path / "MEMORY.md"
    text_file.write_text("text", encoding="utf-8")
    monkeypatch.setattr(memory_deep, "MEMORY_FILE", text_file)
    monkeypatch.setattr(
        memory_deep, "_memory_entry_bounds", lambda text, memory_id: (-1, -1)
    )
    assert memory_deep._trim_to_cap(1) == []


def test_recent_dreams_missing_file(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_deep, "DREAMS_FILE", tmp_path)
    assert memory_deep.recent_dreams() == ""

    monkeypatch.setattr(memory_deep, "DREAMS_FILE", tmp_path / "DREAMS.md")
    (tmp_path / "DREAMS.md").write_text("hello dreams", encoding="utf-8")
    assert memory_deep.recent_dreams(10) == "hello dreams"
