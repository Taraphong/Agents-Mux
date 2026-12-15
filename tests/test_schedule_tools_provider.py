"""The schedule tools must store a valid provider with an explicit model."""

import pytest

from core import tools


@pytest.fixture()
def job_store(monkeypatch):
    jobs = []

    def save(items):
        jobs[:] = items

    monkeypatch.setattr(tools, "load_schedules", lambda: jobs)
    monkeypatch.setattr(tools, "save_schedules", save)
    monkeypatch.setattr(tools, "log_event", lambda *args, **kwargs: None)
    return jobs


def test_create_schedule_stores_the_provider_and_model(job_store):
    result = tools._handle_create_schedule(
        {
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "nvidia",
            "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
        },
        True,
    )

    assert result["ok"] is True
    assert result["job"]["provider"] == "nvidia"
    assert result["job"]["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert job_store[0]["provider"] == "nvidia"
    assert job_store[0]["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"


def test_create_schedule_accepts_numeric_enabled_value(job_store):
    result = tools._handle_create_schedule(
        {
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "enabled": 1,
        },
        True,
    )

    assert result["job"]["enabled"] is True


def test_create_schedule_rejects_an_unknown_provider(job_store):
    with pytest.raises(ValueError, match="Unknown provider"):
        tools._handle_create_schedule(
            {
                "name": "Weather",
                "schedule": "0 8 * * *",
                "prompt": "Report the weather",
                "provider": "not-a-provider",
                "model": "some-model",
            },
            True,
        )

    assert job_store == []


def test_create_schedule_rejects_a_provider_without_a_model(job_store):
    with pytest.raises(ValueError, match="model"):
        tools._handle_create_schedule(
            {
                "name": "Weather",
                "schedule": "0 8 * * *",
                "prompt": "Report the weather",
                "provider": "nvidia",
            },
            True,
        )

    assert job_store == []


def test_update_schedule_changes_the_provider_and_model(job_store):
    job_store.append(
        {
            "id": "job-1",
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "openai",
            "model": "gpt-4.1-mini",
        }
    )

    result = tools._handle_update_schedule(
        {
            "job_id": "job-1",
            "provider": "deepseek",
            "model": "deepseek-chat",
        },
        True,
    )

    assert result["ok"] is True
    assert result["job"]["provider"] == "deepseek"
    assert result["job"]["model"] == "deepseek-chat"
    assert job_store[0]["provider"] == "deepseek"
    assert job_store[0]["model"] == "deepseek-chat"


def test_update_schedule_accepts_numeric_enabled_and_preserves_unknown(job_store):
    job_store.append(
        {
            "id": "job-1",
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "enabled": True,
        }
    )

    tools._handle_update_schedule({"job_id": "job-1", "enabled": 0}, True)
    assert job_store[0]["enabled"] is False

    job_store[0]["enabled"] = True
    tools._handle_update_schedule({"job_id": "job-1", "enabled": "yes"}, True)
    assert job_store[0]["enabled"] is True


def test_update_schedule_clears_the_provider_and_removes_the_old_model(job_store):
    job_store.append(
        {
            "id": "job-1",
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "openai",
            "model": "gpt-4.1-mini",
        }
    )

    result = tools._handle_update_schedule({"job_id": "job-1", "provider": ""}, True)

    assert result["ok"] is True
    assert result["job"]["provider"] == ""
    assert result["job"]["model"] == ""
    assert job_store[0]["provider"] == ""
    assert job_store[0]["model"] == ""


def test_update_schedule_rejects_an_unknown_provider(job_store):
    job_store.append(
        {
            "id": "job-1",
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "openai",
            "model": "gpt-4.1-mini",
        }
    )

    with pytest.raises(ValueError, match="Unknown provider"):
        tools._handle_update_schedule(
            {"job_id": "job-1", "provider": "not-a-provider", "model": "some-model"},
            True,
        )

    assert job_store[0]["provider"] == "openai"
    assert job_store[0]["model"] == "gpt-4.1-mini"


def test_update_schedule_rejects_a_provider_change_without_a_model(job_store):
    job_store.append(
        {
            "id": "job-1",
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "openai",
            "model": "gpt-4.1-mini",
        }
    )

    with pytest.raises(ValueError, match="model"):
        tools._handle_update_schedule({"job_id": "job-1", "provider": "nvidia"}, True)

    assert job_store[0]["provider"] == "openai"
    assert job_store[0]["model"] == "gpt-4.1-mini"


def test_update_schedule_tolerates_a_stored_job_without_a_name(job_store):
    job_store.append(
        {
            "id": "job-1",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
        }
    )

    result = tools._handle_update_schedule({"job_id": "job-1", "name": "  "}, True)

    assert result["ok"] is True
    assert result["job"]["name"] == ""
