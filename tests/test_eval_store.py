"""Local eval result store tests: atomic writes, retention and history."""

import json
import os
import stat

import pytest

from core.eval import store


def make_result(
    run_id, suite_id="basic", status="passed", created_at=None, results=None
):
    return {
        "run_id": run_id,
        "created_at": created_at or f"2026-01-01T00:00:{run_id[-2:].zfill(2)}+00:00",
        "suite_id": suite_id,
        "suite_name": suite_id,
        "provider": "openai",
        "model": "model",
        "status": status,
        "cases_total": 1,
        "cases_run": 1,
        "cases_skipped": 0,
        "passed": 1 if status == "passed" else 0,
        "failed": 1 if status == "failed" else 0,
        "errored": 1 if status == "error" else 0,
        "usage": {"total_tokens": 3},
        "duration_ms": 10,
        "judge_enabled": False,
        "results": results
        or [{"id": "case", "status": status, "answer": "safe", "checks": []}],
        "comparison": None,
    }


def test_save_load_and_list_round_trip(tmp_path):
    result = store.save_run(
        make_result("20260101T000001-aaaa1111", created_at="2026-01-01T00:00:01+00:00"),
        tmp_path,
    )
    path = tmp_path / f"{result['run_id']}.json"
    assert path.is_file()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert not list(tmp_path.glob("*.tmp"))
    loaded = store.load_run(result["run_id"], tmp_path)
    assert loaded["run_id"] == result["run_id"]
    assert loaded["comparison"]["previous_run_id"] is None
    rows = store.list_runs(tmp_path)
    assert [row["run_id"] for row in rows] == [result["run_id"]]
    index = json.loads((tmp_path / "index.json").read_text(encoding="utf-8"))
    assert index[0]["run_id"] == result["run_id"]


def test_list_is_newest_first_and_comparison_links_previous_run(tmp_path):
    first = store.save_run(
        make_result(
            "20260101T000001-aaaa1111",
            created_at="2026-01-01T00:00:01+00:00",
            results=[{"id": "case", "status": "passed"}],
        ),
        tmp_path,
    )
    second = store.save_run(
        make_result(
            "20260101T000002-bbbb2222",
            created_at="2026-01-01T00:00:02+00:00",
            results=[{"id": "case", "status": "failed"}],
        ),
        tmp_path,
    )
    assert second["comparison"]["previous_run_id"] == first["run_id"]
    assert second["comparison"]["regressions"] == [
        {"id": "case", "from": "passed", "to": "failed"}
    ]
    rows = store.list_runs(tmp_path)
    assert [row["run_id"] for row in rows] == [
        "20260101T000002-bbbb2222",
        "20260101T000001-aaaa1111",
    ]


def test_retention_removes_oldest_files(tmp_path):
    ids = []
    for index in range(5):
        run_id = f"20260101T00000{index}-cccc000{index}"
        ids.append(run_id)
        store.save_run(
            make_result(
                run_id,
                created_at=f"2026-01-01T00:00:0{index}+00:00",
            ),
            tmp_path,
            retention=3,
        )
    rows = store.list_runs(tmp_path)
    assert [row["run_id"] for row in rows] == list(reversed(ids[-3:]))
    for old in ids[:2]:
        assert not (tmp_path / f"{old}.json").exists()
    for kept in ids[-3:]:
        assert (tmp_path / f"{kept}.json").exists()


def test_load_run_rejects_bad_ids_and_missing_files(tmp_path):
    for bad in ("../x", "a/b", "", "bad id", "x" * 81):
        with pytest.raises(ValueError):
            store.load_run(bad, tmp_path)
    with pytest.raises(FileNotFoundError):
        store.load_run("20260101T000001-aaaa1111", tmp_path)


def test_corrupt_index_is_rebuilt_from_run_files(tmp_path):
    result = store.save_run(make_result("20260101T000001-aaaa1111"), tmp_path)
    (tmp_path / "index.json").write_text("not json", encoding="utf-8")
    rows = store.list_runs(tmp_path)
    assert [row["run_id"] for row in rows] == [result["run_id"]]


def test_stored_run_has_no_secret_and_valid_json(tmp_path):
    result = make_result("20260101T000001-aaaa1111")
    result["results"][0]["answer"] = "redacted"
    store.save_run(result, tmp_path)
    raw = (tmp_path / f"{result['run_id']}.json").read_text(encoding="utf-8")
    assert "sk-" not in raw
    assert json.loads(raw)["run_id"] == result["run_id"]
