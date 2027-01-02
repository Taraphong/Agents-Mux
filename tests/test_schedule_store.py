"""Scheduled-job storage and cron helpers in core.schedule_store."""

from datetime import datetime

import pytest

from core import schedule_store
from core.live import revision


@pytest.fixture(autouse=True)
def isolated_schedule_file(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule_store, "SCHEDULE_FILE", tmp_path / "jobs.json")
    yield


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", ""),
        (None, ""),
        ("   ", ""),
        ("ValueError", "ValueError"),
        ("a" * 62, "error"),
        ("a" * 61, "a" * 61),
        ("bad message with spaces", "error"),
        ("1starts_with_digit", "error"),
        ("http_error", "http_error"),
    ],
)
def test_safe_error_kind_only_keeps_bare_identifiers(value, expected):
    assert schedule_store.safe_error_kind(value) == expected


def test_load_schedules_tolerates_missing_broken_and_non_list_files():
    assert schedule_store.load_schedules() == []

    schedule_store.SCHEDULE_FILE.write_text("{broken", encoding="utf-8")
    assert schedule_store.load_schedules() == []

    schedule_store.SCHEDULE_FILE.write_text('{"not": "a list"}', encoding="utf-8")
    assert schedule_store.load_schedules() == []

    schedule_store.SCHEDULE_FILE = schedule_store.SCHEDULE_FILE.parent
    assert schedule_store.load_schedules() == []


def test_load_schedules_sanitizes_last_error():
    schedule_store.SCHEDULE_FILE.write_text(
        '[{"id": "a", "last_error": "ValueError: boom"}, {"id": "b"}, "junk"]',
        encoding="utf-8",
    )
    jobs = schedule_store.load_schedules()
    assert jobs[0]["last_error"] == "error"
    assert "last_error" not in jobs[1]
    assert jobs[2] == "junk"


def test_save_schedules_writes_json_atomically_and_publishes(tmp_path):
    before = revision()
    schedule_store.save_schedules([{"id": "job-1"}])

    assert schedule_store.SCHEDULE_FILE.read_text(encoding="utf-8") == (
        '[\n  {\n    "id": "job-1"\n  }\n]'
    )
    assert list(tmp_path.glob("*.tmp")) == []
    assert revision() > before


def test_save_schedules_survives_a_failed_directory_fsync(monkeypatch):
    def fail_fsync(_fd):
        raise OSError("unsupported")

    monkeypatch.setattr(schedule_store.os, "fsync", fail_fsync)
    schedule_store.save_schedules([{"id": "job-1"}])
    assert schedule_store.load_schedules() == [{"id": "job-1"}]


def test_save_schedules_cleans_up_when_replace_fails(tmp_path, monkeypatch):
    def fail_replace(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(schedule_store.os, "replace", fail_replace)
    with pytest.raises(OSError):
        schedule_store.save_schedules([{"id": "job-1"}])
    assert not schedule_store.SCHEDULE_FILE.exists()
    assert list(tmp_path.glob("*.tmp")) == []


def test_cron_values_expands_ranges_steps_and_lists():
    assert schedule_store.cron_values("*", 0, 5) == {0, 1, 2, 3, 4, 5}
    assert schedule_store.cron_values("1-3", 0, 10) == {1, 2, 3}
    assert schedule_store.cron_values("*/5", 0, 59) == set(range(0, 60, 5))
    assert schedule_store.cron_values("0/15", 0, 59) == {0, 15, 30, 45}
    assert schedule_store.cron_values("7", 0, 59) == {7}
    assert schedule_store.cron_values("1,3,5-6", 0, 10) == {1, 3, 5, 6}


@pytest.mark.parametrize(
    ("field", "minimum", "maximum", "message"),
    [
        ("abc", 0, 59, "Invalid cron field"),
        ("*/0", 0, 59, "step must be greater than 0"),
        ("5-1", 0, 59, "first value must not exceed the last"),
        ("60", 0, 59, "must be between 0 and 59"),
        ("-1", 0, 59, "Invalid cron field"),
    ],
)
def test_cron_values_rejects_malformed_fields(field, minimum, maximum, message):
    with pytest.raises(ValueError, match=message):
        schedule_store.cron_values(field, minimum, maximum)


def test_cron_values_maps_sunday_alias_seven_to_zero():
    assert schedule_store.cron_values("7", 0, 6, 7) == {0}
    assert schedule_store.cron_values("0-7", 0, 6, 7) == {0, 1, 2, 3, 4, 5, 6}
    with pytest.raises(ValueError, match="between 0 and 5"):
        schedule_store.cron_values("1-7", 0, 5, 7)


def test_validate_cron_normalizes_aliases_and_rejects_bad_expressions():
    assert schedule_store.validate_cron("@daily") == "0 0 * * *"
    assert schedule_store.validate_cron(" @hourly ") == "0 * * * *"
    assert schedule_store.validate_cron("@MIDNIGHT") == "0 0 * * *"
    assert schedule_store.validate_cron("*/5 * * * *") == "*/5 * * * *"

    with pytest.raises(ValueError, match="needs 5 fields"):
        schedule_store.validate_cron("* * * *")
    with pytest.raises(ValueError, match="Invalid cron field"):
        schedule_store.validate_cron("bad * * * *")


def test_cron_matches_checks_each_field():
    moment = datetime(2026, 11, 23, 3, 15)  # Monday
    assert schedule_store.cron_matches("15 3 23 11 *", moment) is True
    assert schedule_store.cron_matches("16 3 23 11 *", moment) is False
    assert schedule_store.cron_matches("15 4 23 11 *", moment) is False
    assert schedule_store.cron_matches("15 3 23 12 *", moment) is False


def test_cron_matches_ors_day_of_month_and_day_of_week_when_both_restricted():
    moment = datetime(2026, 11, 23, 3, 15)  # Monday, day 23
    assert schedule_store.cron_matches("15 3 23 11 2", moment) is True
    assert schedule_store.cron_matches("15 3 1 11 1", moment) is True
    assert schedule_store.cron_matches("15 3 1 11 2", moment) is False
    assert schedule_store.cron_matches("15 3 23 11 1", moment) is True
    assert schedule_store.cron_matches("15 3 * 11 1", moment) is True
    assert schedule_store.cron_matches("15 3 23 11 *", moment) is True


def test_cron_matches_maps_sunday_alias():
    sunday = datetime(2026, 11, 22, 0, 0)
    assert sunday.weekday() == 6
    assert schedule_store.cron_matches("0 0 * * 0", sunday) is True
    assert schedule_store.cron_matches("0 0 * * 7", sunday) is True


def test_update_schedule_changes_one_job_and_saves():
    schedule_store.save_schedules(
        [{"id": "a", "name": "one"}, {"id": "b", "name": "two"}]
    )

    schedule_store.update_schedule("b", name="changed", enabled=False)

    jobs = schedule_store.load_schedules()
    assert jobs[0] == {"id": "a", "name": "one"}
    assert jobs[1] == {"id": "b", "name": "changed", "enabled": False}


def test_update_schedule_with_an_unknown_id_still_saves():
    schedule_store.save_schedules([{"id": "a"}])
    schedule_store.update_schedule("missing", name="x")
    assert schedule_store.load_schedules() == [{"id": "a"}]


def test_schedule_lock_is_reentrant_and_releases_on_errors(tmp_path):
    with schedule_store.SCHEDULE_LOCK:
        schedule_store.update_schedule("a", name="nested")
        with pytest.raises(RuntimeError):
            with schedule_store.SCHEDULE_LOCK:
                raise RuntimeError("boom")
    assert (tmp_path / "jobs.json.store.lock").exists()
    assert schedule_store.update_schedule("b", name="after") is None
