"""A scheduled job must run unattended, use its tools, and report a real answer.

The job used to send its own approval placeholder to Discord: the scheduler
replayed the job conversation (placeholder included) and never ran the tools a
prompt asked for, while still recording the run as a success.
"""

import copy
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core.config import APPROVAL_PLACEHOLDER
from core.providers import FALLBACK_MODELS, ProviderReply
from services import scheduler

JOB = {
    "id": "615384c4-8c9b-4cac-8124-825685ff2200",
    "name": "Weather_MSU",
    "prompt": "รายงานสภาพอากาศปัจจุบันของ มหาสารคาม",
    "conversation_id": "a869e191-c52d-43ed-b1dc-366e972e0c3d",
    "discord_channel_id": "1569295865338789979",
}


@pytest.fixture()
def run(monkeypatch):
    """Run one job against a scripted provider and record its side effects."""
    state = {
        "answers": [],
        "provider_messages": [],
        "discord": [],
        "updates": [],
        "tools": [],
        "tool_schemas": [],
        "settings": [],
    }

    def fake_call_provider(messages, settings, tools=None):
        state["provider_messages"].append(copy.deepcopy(messages))
        state["settings"].append(copy.deepcopy(settings))
        state["tool_schemas"].append(copy.deepcopy(tools))
        answer = state["answers"].pop(0) if state["answers"] else ""
        return ProviderReply(text=answer, usage={"total_tokens": 1})

    def fake_run_local_tool(name, arguments, approved=False):
        state["tools"].append(
            {"name": name, "arguments": arguments, "approved": approved}
        )
        return {"tool": name, "returncode": 0, "stdout": "ok"}

    monkeypatch.setattr(
        scheduler,
        "load_settings",
        lambda: {
            "provider": "gemini",
            "model": "test",
            "base_url": "https://gemini.example/v1",
        },
    )
    monkeypatch.setattr(scheduler, "call_provider_reply", fake_call_provider)
    monkeypatch.setattr(
        scheduler,
        "send_discord_schedule_result",
        lambda job, answer: state["discord"].append(answer),
    )
    monkeypatch.setattr(
        scheduler,
        "update_schedule",
        lambda job_id, **changes: state["updates"].append(changes),
    )
    monkeypatch.setattr(scheduler, "run_local_tool", fake_run_local_tool)
    return state


def test_each_run_sends_only_the_current_job_prompt(run):
    run["answers"] = ["รายงานใหม่"]

    scheduler.execute_schedule(dict(JOB))

    sent = run["provider_messages"][0]
    assert [message["role"] for message in sent] == ["system", "user"]
    assert sent[1]["content"] == JOB["prompt"]
    assert "automated scheduled run" in sent[0]["content"]


def test_a_job_with_discord_is_told_delivery_is_automatic(run):
    run["answers"] = ["รายงาน"]

    scheduler.execute_schedule(dict(JOB))

    system_prompt = run["provider_messages"][0][0]["content"]
    assert "posts your final answer to the configured Discord channel" in system_prompt
    assert "webhook URL" in system_prompt


def test_a_job_without_discord_gets_no_delivery_note(run):
    run["answers"] = ["รายงาน"]

    scheduler.execute_schedule(dict(JOB, discord_channel_id=""))

    system_prompt = run["provider_messages"][0][0]["content"]
    assert "webhook URL" not in system_prompt


def test_ask_user_is_rejected_in_a_scheduled_run(run):
    run["answers"] = [
        '<tool_call>{"name":"ask_user","arguments":'
        '{"question":"Which command?","options":["A","B"]}}</tool_call>',
        "รายงานจริง",
    ]

    scheduler.execute_schedule(dict(JOB))

    assert run["tools"] == []
    followup = run["provider_messages"][1][-1]["content"]
    assert "ask_user is not available in a scheduled run" in followup
    assert run["discord"] == ["รายงานจริง"]


def test_tools_run_without_an_approval_and_the_answer_is_reported(run):
    run["answers"] = [
        '<tool_call>{"name":"run_command","arguments":{"command":"curl -s https://example.org"}}</tool_call>',
        "🌤️ รายงานสภาพอากาศ: 30.52°C",
    ]

    scheduler.execute_schedule(dict(JOB))

    assert run["tools"] == [
        {
            "name": "run_command",
            "arguments": {"command": "curl -s https://example.org"},
            "approved": True,
        }
    ]
    assert any(spec["name"] == "run_command" for spec in run["tool_schemas"][0])
    system_prompt = run["provider_messages"][0][0]["content"]
    assert "<tool_call>" in system_prompt
    assert run["discord"] == ["🌤️ รายงานสภาพอากาศ: 30.52°C"]
    assert run["updates"][-1]["last_status"] == "success"


def test_a_failed_discord_delivery_keeps_the_run_success_and_retains_the_answer(
    run, monkeypatch
):
    run["answers"] = ["รายงานสภาพอากาศ: 30.52°C"]

    def failing_send(job, answer):
        raise RuntimeError("bot is not connected")

    monkeypatch.setattr(scheduler, "send_discord_schedule_result", failing_send)

    scheduler.execute_schedule(dict(JOB))

    assert run["discord"] == []
    last = run["updates"][-1]
    assert last["last_status"] == "success"
    assert last["last_error"] == ""
    assert last["retry_attempt"] == 0
    assert last["retry_at"] == ""
    # The completed answer is retained outside chat history for recovery.
    assert last["discord_answer"] == "รายงานสภาพอากาศ: 30.52°C"
    assert last["discord_delivered"] is False
    assert last["discord_error"] == "bot is not connected"


def test_a_failed_discord_delivery_does_not_rerun_the_job(run, monkeypatch):
    run["answers"] = ["รายงานสภาพอากาศ: 30.52°C"]
    provider_calls = 0

    def failing_send(job, answer):
        raise RuntimeError("bot is not connected")

    def counting_provider(messages, settings, tools=None):
        nonlocal provider_calls
        provider_calls += 1
        return ProviderReply(text="รายงานสภาพอากาศ: 30.52°C", usage={"total_tokens": 1})

    monkeypatch.setattr(scheduler, "send_discord_schedule_result", failing_send)
    monkeypatch.setattr(scheduler, "call_provider_reply", counting_provider)

    scheduler.execute_schedule(dict(JOB))

    # The model ran once and was not rerun to recover the failed send.
    assert provider_calls == 1
    assert run["updates"][-1]["last_status"] == "success"


def test_redeliver_discord_resends_the_stored_answer_without_rerunning(
    monkeypatch,
):
    sent = []
    provider_calls = 0

    def fake_load_schedules():
        return [
            {
                "id": JOB["id"],
                "name": JOB["name"],
                "discord_channel_id": JOB["discord_channel_id"],
                "discord_answer": "รายงานที่ค้างส่ง",
                "discord_delivered": False,
            }
        ]

    def recording_send(job, answer):
        sent.append(answer)

    def counting_provider(messages, settings, tools=None):
        nonlocal provider_calls
        provider_calls += 1
        return ProviderReply(text="", usage={"total_tokens": 0})

    monkeypatch.setattr(scheduler, "load_schedules", fake_load_schedules)
    monkeypatch.setattr(scheduler, "send_discord_schedule_result", recording_send)
    monkeypatch.setattr(scheduler, "call_provider_reply", counting_provider)
    monkeypatch.setattr(scheduler, "update_schedule", lambda job_id, **changes: None)

    ok, error = scheduler.redeliver_discord(JOB["id"])

    assert ok is True
    assert error is None
    assert sent == ["รายงานที่ค้างส่ง"]
    assert provider_calls == 0


def test_redeliver_discord_with_no_stored_answer_fails(monkeypatch):
    def fake_load_schedules():
        return [
            {
                "id": JOB["id"],
                "name": JOB["name"],
                "discord_channel_id": JOB["discord_channel_id"],
            }
        ]

    monkeypatch.setattr(scheduler, "load_schedules", fake_load_schedules)

    ok, error = scheduler.redeliver_discord(JOB["id"])

    assert ok is False
    assert error == "schedule_no_discord_answer"


def test_native_function_calls_are_executed_and_replayed(run, monkeypatch):
    calls = []
    replies = iter(
        [
            ProviderReply(
                text="",
                usage={"total_tokens": 2},
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "run_command",
                        "arguments": {"command": "echo hi"},
                    }
                ],
            ),
            ProviderReply(text="รายงานจาก native", usage={"total_tokens": 3}),
        ]
    )

    def fake_provider(messages, settings, tools=None):
        calls.append(copy.deepcopy(messages))
        assert any(spec["name"] == "run_command" for spec in tools)
        return next(replies)

    monkeypatch.setattr(scheduler, "call_provider_reply", fake_provider)

    scheduler.execute_schedule(dict(JOB))

    assert run["tools"] == [
        {
            "name": "run_command",
            "arguments": {"command": "echo hi"},
            "approved": True,
        }
    ]
    followup = calls[1]
    assistant = followup[-2]
    tool = followup[-1]
    assert assistant["role"] == "assistant"
    assert assistant["tool_calls"] == [
        {"id": "call_1", "name": "run_command", "arguments": {"command": "echo hi"}}
    ]
    assert tool["role"] == "tool"
    assert tool["tool_call_id"] == "call_1"
    assert tool["tool_call_name"] == "run_command"
    assert '"stdout": "ok"' in tool["content"]
    assert run["discord"] == ["รายงานจาก native"]


def test_the_scheduled_prompt_tells_a_model_to_use_its_tools(run):
    run["answers"] = ["รายงาน"]

    scheduler.execute_schedule(dict(JOB))

    system_prompt = run["provider_messages"][0][0]["content"]
    # Weak models answer "I cannot access the key/files" when they are not
    # told to carry the instruction out with the tools they have.
    assert (
        "not by saying you cannot access keys, files or the internet" in system_prompt
    )
    assert "usually run_command" in system_prompt


def test_a_placeholder_answer_marks_the_job_failed_and_is_not_sent(run):
    run["answers"] = [APPROVAL_PLACEHOLDER]

    scheduler.execute_schedule(dict(JOB))

    assert run["discord"] == []
    assert run["updates"][-1]["last_status"] == "failed"
    assert run["updates"][-1]["last_error"] == "approval_placeholder"


@pytest.mark.parametrize(
    "answer",
    [
        "Please provide the Discord webhook URL (or the exact command) to send the report.",
        "Please specify the exact command (including $WEATHER_API_KEY) to retrieve weather data.",
        "Which command should I use?",
        "กรุณาระบุคำสั่งที่ต้องการให้เรียก API",
    ],
)
def test_a_request_for_user_input_marks_the_job_failed(run, answer):
    assert scheduler.schedule_answer_problem(answer) == "asks_user"

    run["answers"] = [answer]

    scheduler.execute_schedule(dict(JOB))

    assert run["discord"] == []
    assert run["updates"][-1]["last_status"] == "failed"
    assert run["updates"][-1]["last_error"] == "asks_user"


def test_an_empty_answer_marks_the_job_failed(run):
    run["answers"] = ["   "]

    scheduler.execute_schedule(dict(JOB))

    assert run["discord"] == []
    assert run["updates"][-1]["last_error"] == "empty_answer"


def test_the_time_note_carries_the_machine_offset():
    note = scheduler.schedule_time_note(
        datetime(2026, 11, 25, 19, 26, 9, tzinfo=timezone(timedelta(hours=7)))
    )

    assert note.startswith(
        "Current local time on this machine: 2026-11-25T19:26:09+07:00"
    )
    assert "never guess" in note


def test_a_job_can_pick_its_own_provider_and_model(run):
    run["answers"] = ["รายงาน"]

    scheduler.execute_schedule(dict(JOB, provider="openai", model="gpt-4.1-mini"))

    used = run["settings"][0]
    assert used["provider"] == "openai"
    assert used["model"] == "gpt-4.1-mini"
    # The chat Base URL belongs to Gemini and must not receive the job's key.
    assert "base_url" not in used


def test_a_cleared_provider_job_uses_the_main_provider(run):
    run["answers"] = ["รายงาน"]

    scheduler.execute_schedule(dict(JOB, provider="", model=""))

    used = run["settings"][0]
    assert used["provider"] == "gemini"
    assert used["model"] == "test"


def test_a_provider_without_a_default_model_needs_an_explicit_model(run):
    assert "nvidia" not in FALLBACK_MODELS

    scheduler.execute_schedule(dict(JOB, provider="nvidia", model=""))

    # The main Gemini model must never be sent to another provider.
    assert run["settings"] == []
    assert run["provider_messages"] == []
    assert run["updates"][-1]["last_status"] == "failed"
    assert run["updates"][-1]["last_error"] == "provider_model_required"


def test_a_job_is_told_the_names_of_the_saved_service_keys(run, monkeypatch):
    monkeypatch.setattr(
        scheduler,
        "load_settings",
        lambda: {
            "provider": "gemini",
            "model": "test",
            "custom_api_keys": {"WEATHER_API_KEY": "weather-secret"},
        },
    )
    run["answers"] = ["รายงาน"]

    scheduler.execute_schedule(dict(JOB))

    system_prompt = run["provider_messages"][0][0]["content"]
    assert "$WEATHER_API_KEY" in system_prompt
    assert "weather-secret" not in system_prompt


def test_key_names_are_preserved_on_the_job(run, monkeypatch):
    monkeypatch.setattr(
        scheduler,
        "load_settings",
        lambda: {
            "provider": "gemini",
            "model": "test",
            "custom_api_keys": {
                "WEATHER_API_KEY": "weather-secret",
                "NEWS_API_KEY": "news-secret",
            },
        },
    )
    run["answers"] = ["รายงาน"]

    job_with_keys = dict(JOB, key_names=["WEATHER_API_KEY"])
    scheduler.execute_schedule(job_with_keys)

    system_prompt = run["provider_messages"][0][0]["content"]
    assert "$WEATHER_API_KEY" in system_prompt
    assert "$NEWS_API_KEY" not in system_prompt
    assert "weather-secret" not in system_prompt
    assert "news-secret" not in system_prompt


def test_invalid_key_names_do_not_appear_in_system_prompt(run, monkeypatch):
    monkeypatch.setattr(
        scheduler,
        "load_settings",
        lambda: {
            "provider": "gemini",
            "model": "test",
            "custom_api_keys": {
                "WEATHER_API_KEY": "weather-secret",
                "VALID_KEY": "valid-secret",
            },
        },
    )
    run["answers"] = ["รายงาน"]

    job_with_bad_keys = dict(JOB, key_names=["123_INVALID"])
    scheduler.execute_schedule(job_with_bad_keys)

    system_prompt = run["provider_messages"][0][0]["content"]
    assert "$WEATHER_API_KEY" not in system_prompt
    assert "$VALID_KEY" not in system_prompt
    assert "weather-secret" not in system_prompt
    assert "valid-secret" not in system_prompt


def test_a_job_prompt_includes_host_agents_md(run, monkeypatch, tmp_path):
    from core import agents_md

    (tmp_path / "workspace").mkdir()
    (tmp_path / "workspace" / "AGENTS.md").write_text(
        "Always mention the host rules.", encoding="utf-8"
    )
    monkeypatch.setattr(agents_md, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(agents_md, "AGENTS_MD_FILE", Path("workspace/AGENTS.md"))
    run["answers"] = ["รายงาน"]

    scheduler.execute_schedule(dict(JOB))

    system_prompt = run["provider_messages"][0][0]["content"]
    assert "Always mention the host rules." in system_prompt


def test_the_system_prompt_tells_the_model_the_machine_time(run):
    run["answers"] = ["รายงาน"]

    scheduler.execute_schedule(dict(JOB))

    system_prompt = run["provider_messages"][0][0]["content"]
    match = re.search(r"Current local time on this machine: (\S+)\.", system_prompt)
    assert match, system_prompt
    moment = datetime.fromisoformat(match.group(1))
    assert moment.utcoffset() is not None
    # The time note must stay before the tool rules, which work best last.
    assert system_prompt.index("Current local time") < system_prompt.index(
        "<tool_call>"
    )


def test_a_tool_error_names_the_job_in_the_log(run, monkeypatch):
    events = []
    monkeypatch.setattr(
        scheduler,
        "log_event",
        lambda event, message, **details: events.append((event, details)),
    )

    def broken_tool(name, arguments, approved=False):
        raise OSError("no such file")

    monkeypatch.setattr(scheduler, "run_local_tool", broken_tool)
    run["answers"] = [
        '<tool_call>{"name":"read_file","arguments":{"path":"/nope"}}</tool_call>',
        "รายงาน",
    ]

    scheduler.execute_schedule(dict(JOB))

    failure = next(
        details for event, details in events if event == "schedule.tool_error"
    )
    assert failure["job"] == JOB["id"]
    assert failure["name"] == JOB["name"]
    assert failure["tool"] == "read_file"
    assert failure["error"] == "no such file"


def test_an_unreadable_tool_call_names_the_job_in_the_log(run, monkeypatch):
    events = []
    monkeypatch.setattr(
        scheduler,
        "log_event",
        lambda event, message, **details: events.append((event, details)),
    )
    run["answers"] = ["<tool_call>not json at all</tool_call>", "รายงาน"]

    scheduler.execute_schedule(dict(JOB))

    failure = next(
        details for event, details in events if event == "schedule.tool_parse_failed"
    )
    assert failure["job"] == JOB["id"]
    assert failure["name"] == JOB["name"]
    assert failure["error"]


def test_a_tool_call_that_never_resolves_marks_the_job_failed(run):
    marker = (
        '<tool_call>{"name":"run_command","arguments":{"command":"true"}}</tool_call>'
    )
    run["answers"] = [marker] * (scheduler.SCHEDULE_TOOL_ROUNDS + 1)

    scheduler.execute_schedule(dict(JOB))

    assert len(run["tools"]) == scheduler.SCHEDULE_TOOL_ROUNDS
    assert run["discord"] == []
    assert run["updates"][-1]["last_error"] == "unreadable_tool_call"
