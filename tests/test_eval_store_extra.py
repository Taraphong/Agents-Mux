"""Storage, validation and retention edge cases in core.eval.store."""

import json

import pytest

from core.eval import store


def sample_result(run_id, suite_id="basic", created_at="2026-01-01T00:00:01+00:00"):
    return {
        "run_id": run_id,
        "created_at": created_at,
        "suite_id": suite_id,
        "suite_name": suite_id,
        "provider": "openai",
        "model": "m",
        "status": "passed",
        "cases_total": 1,
        "cases_run": 1,
        "passed": 1,
        "failed": 0,
        "errored": 0,
        "results": [],
    }


def test_run_path_rejects_an_escaping_path(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "validate_run_id", lambda _value: "../escape")
    with pytest.raises(ValueError, match="Invalid evaluation run path"):
        store.run_path("valid", tmp_path)


def test_atomic_write_cleans_up_temp_on_failure(tmp_path, monkeypatch):
    target = tmp_path / "run.json"
    monkeypatch.setattr(
        store.os, "replace", lambda *_args: (_ for _ in ()).throw(OSError("disk"))
    )
    with pytest.raises(OSError):
        store._atomic_write(target, {"a": 1})
    assert list(tmp_path.glob(".*.tmp")) == []


def test_read_index_rebuilds_from_run_files(tmp_path):
    assert store._rebuild_index(tmp_path / "missing") == []

    directory = tmp_path / "results"
    directory.mkdir()
    good = sample_result("run-1")
    (directory / "run-1.json").write_text(json.dumps(good), encoding="utf-8")
    (directory / "broken.json").write_text("{bad", encoding="utf-8")
    (directory / "mismatch.json").write_text(
        json.dumps(sample_result("other")), encoding="utf-8"
    )

    rebuilt = store.list_runs(directory)
    assert [row["run_id"] for row in rebuilt] == ["run-1"]

    (directory / store.INDEX_FILE_NAME).write_text("{broken", encoding="utf-8")
    assert [row["run_id"] for row in store.list_runs(directory)] == ["run-1"]

    (directory / store.INDEX_FILE_NAME).write_text('{"not": "list"}', encoding="utf-8")
    assert [row["run_id"] for row in store.list_runs(directory)] == ["run-1"]


def test_read_index_filters_malformed_rows(tmp_path):
    directory = tmp_path / "results"
    directory.mkdir()
    (directory / store.INDEX_FILE_NAME).write_text(
        json.dumps(
            [
                {"run_id": "good"},
                {"run_id": "bad id!"},
                {"run_id": 5},
                "junk",
            ]
        ),
        encoding="utf-8",
    )
    rows = store.list_runs(directory)
    assert rows == [{"run_id": "good"}]


def test_load_run_rejects_corrupt_and_mismatched_files(tmp_path):
    with pytest.raises(FileNotFoundError):
        store.load_run("missing", tmp_path)

    (tmp_path / "broken.json").write_text("{bad", encoding="utf-8")
    with pytest.raises(ValueError, match="Could not read the evaluation run"):
        store.load_run("broken", tmp_path)

    (tmp_path / "mismatch.json").write_text(
        json.dumps({"run_id": "other"}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="not valid"):
        store.load_run("mismatch", tmp_path)

    (tmp_path / "list.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid"):
        store.load_run("list", tmp_path)


def test_latest_run_skips_unreadable_entries(tmp_path):
    directory = tmp_path / "results"
    directory.mkdir()
    (directory / store.INDEX_FILE_NAME).write_text(
        json.dumps(
            [
                {"run_id": "missing", "suite_id": "basic", "created_at": "2026-01-02"},
                {"run_id": "other", "suite_id": "other", "created_at": "2026-01-01"},
            ]
        ),
        encoding="utf-8",
    )
    assert store.latest_run("basic", directory) is None

    good = sample_result("good", "basic", created_at="2026-01-03")
    (directory / "good.json").write_text(json.dumps(good), encoding="utf-8")
    (directory / store.INDEX_FILE_NAME).write_text(
        json.dumps(
            [
                {"run_id": "missing", "suite_id": "basic", "created_at": "2026-01-04"},
                {"run_id": "good", "suite_id": "basic", "created_at": "2026-01-03"},
            ]
        ),
        encoding="utf-8",
    )
    assert store.latest_run("basic", directory)["run_id"] == "good"


def test_save_run_validates_retention_and_enforces_it(tmp_path):
    with pytest.raises(ValueError, match="retention"):
        store.save_run(sample_result("run-1"), tmp_path, retention=0)
    with pytest.raises(ValueError, match="retention"):
        store.save_run(sample_result("run-1"), tmp_path, retention=True)

    store.save_run(sample_result("run-1"), tmp_path, retention=2)
    store.save_run(
        sample_result("run-2", created_at="2026-01-01T00:00:02+00:00"),
        tmp_path,
        retention=2,
    )
    store.save_run(
        sample_result("run-3", created_at="2026-01-01T00:00:03+00:00"),
        tmp_path,
        retention=2,
    )

    ids = [row["run_id"] for row in store.list_runs(tmp_path)]
    assert ids == ["run-3", "run-2"]
    assert not (tmp_path / "run-1.json").exists()


def test_save_run_tolerates_unlink_errors(tmp_path, monkeypatch):
    store.save_run(sample_result("old"), tmp_path, retention=1)
    store.save_run(
        sample_result("new", created_at="2026-01-02T00:00:00+00:00"),
        tmp_path,
        retention=1,
    )

    def fail_unlink(self, *args, **kwargs):
        raise OSError("busy")

    monkeypatch.setattr(store.Path, "unlink", fail_unlink)
    store.save_run(
        sample_result("newer", created_at="2026-01-03T00:00:00+00:00"),
        tmp_path,
        retention=1,
    )
    assert (tmp_path / "newer.json").exists()
