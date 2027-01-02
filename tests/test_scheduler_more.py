"""Edge-case tests for the cron scheduler helpers and lifecycle."""

import copy
import json
import types
from datetime import datetime, timedelta, timezone

import pytest

from core.providers import ProviderReply
from services import scheduler

TZ = timezone(timedelta(hours=7))
NOW = datetime(2026, 11, 25, 6, 1, tzinfo=TZ)
JOB = {
    "id": "615384c4-8c9b-4cac-8124-825685ff2200",
    "name": "Weather_MSU",
    "schedule": "0 6 * * *",
    "prompt": "รายงานสภาพอากาศ",
    "enabled": True,
}


def test_schedule_tool_requests_handles_native_edges_and_bad_text(monkeypatch):
    events = []
    monkeypatch.setattr(
        scheduler,
        "log_event",
        lambda event, message, **details: events.append((event, details)),
    )
    reply = ProviderReply(
        text="",
        usage={},
        tool_calls=[
            "not a dict",
            {"name": ""},
            {
                "name": "run_command",
                "arguments": json.dumps({"command": "echo hi"}),
                "id": "call_a",
            },
            {"name": "read_file", "arguments": "{not json"},
            {"name": "read_file", "arguments": ["not", "a", "dict"]},
        ],
    )
    requests, text_protocol = scheduler._schedule_tool_requests(
        reply, "", {"job": "j", "name": "n"}
    )
    assert text_protocol is False
    assert [request["name"] for request in requests] == [
        "run_command",
        "read_file",
        "read_file",
    ]
    assert requests[0]["arguments"] == {"command": "echo hi"}
    assert requests[0]["id"] == "call_a"
    assert requests[1]["arguments"] == {}
    assert requests[2]["arguments"] == {}
    assert requests[2]["id"].startswith("call_")

    requests, text_protocol = scheduler._schedule_tool_requests(
        ProviderReply(text="", usage={}),
        "<tool_call>not json</tool_call>",
        {"job": "j", "name": "n"},
    )
    assert requests == []
    assert text_protocol is True
    assert events and events[0][0] == "schedule.tool_parse_failed"


def test_run_schedule_turn_keeps_thinking_blocks_and_signed_parts(monkeypatch):
    replies = iter(
        [
            ProviderReply(
                text="",
                usage={},
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "run_command",
                        "arguments": {"command": "true"},
                    }
                ],
                thinking_blocks=[{"type": "thinking"}],
                signed_parts=[{"part": 1}],
            ),
            ProviderReply(text="done", usage={"total_tokens": 2}),
        ]
    )
    captured = []

    def fake_provider(messages, settings, tools=None):
        captured.append(copy.deepcopy(messages))
        return next(replies)

    monkeypatch.setattr(scheduler, "call_provider_reply", fake_provider)
    monkeypatch.setattr(
        scheduler,
        "run_local_tool",
        lambda name, arguments, approved=True: {"tool": name, "ok": True},
    )
    answer, usage = scheduler.run_schedule_turn(
        [{"role": "user", "content": "go"}],
        {"provider": "gemini"},
        {"id": "j", "name": "n"},
    )
    assistant = captured[1][-2]
    assert assistant["thinking_blocks"] == [{"type": "thinking"}]
    assert assistant["signed_parts"] == [{"part": 1}]
    assert answer == "done"
    assert usage == {"total_tokens": 2}


def test_execute_schedule_without_id_runs_and_updates(monkeypatch):
    updates = []
    monkeypatch.setattr(
        scheduler,
        "load_settings",
        lambda: {"provider": "gemini", "model": "test"},
    )
    monkeypatch.setattr(
        scheduler,
        "call_provider_reply",
        lambda messages, settings, tools=None: ProviderReply(
            text="report", usage={"total_tokens": 1}
        ),
    )
    monkeypatch.setattr(
        scheduler,
        "update_schedule",
        lambda job_id, **changes: updates.append((job_id, changes)),
    )
    monkeypatch.setattr(scheduler, "publish_live_change", lambda source: None)

    scheduler.execute_schedule({"id": "", "name": "NoId", "prompt": "hello"})

    assert updates[-1][0] == ""
    assert updates[-1][1]["last_status"] == "success"
    assert "" not in scheduler.SCHEDULE_RUNNING


def test_execute_schedule_keeps_main_base_url_for_same_provider(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        scheduler,
        "load_settings",
        lambda: {
            "provider": "gemini",
            "model": "main-model",
            "base_url": "https://gemini.example/v1",
        },
    )

    def fake_provider(messages, settings, tools=None):
        captured.update(settings)
        return ProviderReply(text="ok", usage={"total_tokens": 1})

    monkeypatch.setattr(scheduler, "call_provider_reply", fake_provider)
    monkeypatch.setattr(scheduler, "update_schedule", lambda *a, **k: None)
    monkeypatch.setattr(scheduler, "publish_live_change", lambda source: None)
    job = dict(
        JOB,
        provider="gemini",
        model="gemini-custom",
        discord_channel_id="",
    )
    scheduler.execute_schedule(job)
    assert captured["provider"] == "gemini"
    assert captured["base_url"] == "https://gemini.example/v1"
    assert captured["model"] == "gemini-custom"


def test_redeliver_discord_reports_missing_job_and_channel(monkeypatch):
    monkeypatch.setattr(scheduler, "load_schedules", lambda: [])
    assert scheduler.redeliver_discord("missing") == (False, "schedule_not_found")

    monkeypatch.setattr(
        scheduler,
        "load_schedules",
        lambda: [{"id": "j", "discord_answer": "a", "discord_channel_id": ""}],
    )
    assert scheduler.redeliver_discord("j") == (False, "schedule_no_discord_channel")


def test_redeliver_discord_records_a_send_failure(monkeypatch):
    updates = []
    events = []
    monkeypatch.setattr(
        scheduler,
        "load_schedules",
        lambda: [
            {
                "id": "j",
                "name": "Job",
                "discord_answer": "a",
                "discord_channel_id": "123",
            }
        ],
    )
    monkeypatch.setattr(
        scheduler,
        "send_discord_schedule_result",
        lambda job, answer: (_ for _ in ()).throw(RuntimeError("send broke")),
    )
    monkeypatch.setattr(
        scheduler,
        "update_schedule",
        lambda job_id, **changes: updates.append((job_id, changes)),
    )
    monkeypatch.setattr(
        scheduler,
        "log_event",
        lambda event, message, **details: events.append(event),
    )

    ok, error = scheduler.redeliver_discord("j")

    assert ok is False
    assert error == "schedule_discord_redeliver_failed"
    assert events == ["schedule.discord_redeliver_error"]
    changes = updates[-1][1]
    assert changes["discord_delivered"] is False
    assert "send broke" in changes["discord_error"]


def test_missed_occurrence_ignores_broken_and_naive_timestamps():
    expected = datetime(2026, 11, 25, 6, 0, tzinfo=TZ)
    assert (
        scheduler._missed_occurrence(
            {
                "schedule": "0 6 * * *",
                "created_at": "not-a-date",
                "last_run_key": "not-a-key",
            },
            NOW,
        )
        == expected
    )
    assert (
        scheduler._missed_occurrence(
            {"schedule": "0 6 * * *", "created_at": "2026-11-25T05:00:00"},
            NOW,
        )
        == expected
    )


def test_missed_occurrence_returns_none_for_broken_cron_or_no_match():
    assert scheduler._missed_occurrence({"schedule": "not a cron"}, NOW) is None
    assert scheduler._missed_occurrence({"schedule": "0 0 1 1 *"}, NOW) is None


def test_run_due_jobs_skips_jobs_without_an_id(monkeypatch):
    monkeypatch.setattr(
        scheduler,
        "load_schedules",
        lambda: [{"schedule": "* * * * *", "enabled": True}],
    )
    monkeypatch.setattr(
        scheduler, "update_schedule", lambda *args, **kwargs: pytest.fail("no update")
    )
    monkeypatch.setattr(scheduler, "log_event", lambda *args, **kwargs: None)
    scheduler.SCHEDULE_RUNNING.clear()
    try:
        scheduler.run_due_jobs(datetime(2026, 11, 25, 6, 0, tzinfo=TZ))
        assert scheduler.SCHEDULE_RUNNING == set()
    finally:
        scheduler.SCHEDULE_RUNNING.clear()


def test_run_due_jobs_clears_running_when_dispatch_fails(monkeypatch):
    monkeypatch.setattr(
        scheduler,
        "load_schedules",
        lambda: [{"id": "j1", "name": "Job", "schedule": "* * * * *", "enabled": True}],
    )
    monkeypatch.setattr(scheduler, "update_schedule", lambda *args, **kwargs: None)
    monkeypatch.setattr(scheduler, "log_event", lambda *args, **kwargs: None)

    def broken_start(job):
        raise RuntimeError("thread start failed")

    monkeypatch.setattr(scheduler, "start_job", broken_start)
    scheduler.SCHEDULE_RUNNING.clear()
    try:
        with pytest.raises(RuntimeError, match="thread start failed"):
            scheduler.run_due_jobs(datetime(2026, 11, 25, 6, 0, tzinfo=TZ))
        assert "j1" not in scheduler.SCHEDULE_RUNNING
    finally:
        scheduler.SCHEDULE_RUNNING.clear()


def test_start_scheduler_returns_when_already_started(monkeypatch):
    monkeypatch.setattr(scheduler, "_SCHEDULER_STARTED", True)

    class FakeThread:
        def __init__(self, *args, **kwargs):
            raise AssertionError("must not start a second thread")

    monkeypatch.setattr(
        scheduler, "threading", types.SimpleNamespace(Thread=FakeThread)
    )

    scheduler.start_scheduler()


def test_start_scheduler_logs_when_lock_is_held(monkeypatch):
    events = []
    monkeypatch.setattr(scheduler, "_SCHEDULER_STARTED", False)

    class BusyLock:
        def __init__(self, path):
            self.path = path

        def acquire(self, blocking=False):
            raise BlockingIOError("busy")

    monkeypatch.setattr(scheduler, "FileLock", BusyLock)
    monkeypatch.setattr(
        scheduler,
        "log_event",
        lambda event, message, **details: events.append((event, details)),
    )

    scheduler.start_scheduler()

    assert scheduler._SCHEDULER_STARTED is False
    assert events and events[0][0] == "schedule.error"


def test_start_scheduler_starts_the_loop_thread(monkeypatch):
    started = []

    class FakeLock:
        def __init__(self, path):
            self.path = path
            self.blocking = None

        def acquire(self, blocking=False):
            self.blocking = blocking

    class FakeThread:
        def __init__(self, target=None, name=None, daemon=None):
            started.append(
                {
                    "target": target,
                    "name": name,
                    "daemon": daemon,
                    "started": False,
                }
            )

        def start(self):
            started[-1]["started"] = True

    monkeypatch.setattr(scheduler, "FileLock", FakeLock)
    monkeypatch.setattr(
        scheduler, "threading", types.SimpleNamespace(Thread=FakeThread)
    )
    monkeypatch.setattr(scheduler, "_SCHEDULER_STARTED", False)
    monkeypatch.setattr(scheduler, "_SCHEDULER_LOCK", None)

    scheduler.start_scheduler()

    assert scheduler._SCHEDULER_STARTED is True
    assert started and started[0]["name"] == "scheduled-ai-jobs"
    assert started[0]["daemon"] is True
    assert started[0]["started"] is True
