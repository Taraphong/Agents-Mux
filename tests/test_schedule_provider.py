"""A scheduled job can store the provider and model chosen on the page."""

import pytest


@pytest.fixture()
def client(monkeypatch):
    import routes.index as index
    from flask import Flask

    jobs = []

    def load():
        return jobs

    def save(items):
        jobs[:] = items

    monkeypatch.setattr(index, "load_schedules", load)
    monkeypatch.setattr(index, "save_schedules", save)
    app = Flask(__name__)
    app.register_blueprint(index.index_bp)
    test_client = app.test_client()
    test_client.jobs = jobs
    return test_client


def test_create_stores_the_job_provider_and_model(client):
    response = client.post(
        "/api/schedules",
        json={
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "openai",
            "model": "gpt-4.1-mini",
        },
    )

    assert response.status_code == 201
    body = response.get_json()
    assert body["provider"] == "openai"
    assert body["model"] == "gpt-4.1-mini"


def test_create_rejects_a_provider_without_a_model(client):
    response = client.post(
        "/api/schedules",
        json={
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "nvidia",
        },
    )

    assert response.status_code == 400
    assert "model" in response.get_json()["error"].lower()


def test_create_rejects_an_unknown_provider(client):
    response = client.post(
        "/api/schedules",
        json={
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "not-a-provider",
        },
    )

    assert response.status_code == 400
    assert "provider" in response.get_json()["error"].lower()


def test_update_rejects_a_provider_change_without_a_model(client):
    client.jobs.append(
        {
            "id": "job-1",
            "conversation_id": "conversation-1",
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "discord_channel_id": "",
            "enabled": True,
        }
    )

    response = client.patch("/api/schedules/job-1", json={"provider": "nvidia"})

    assert response.status_code == 400
    assert "model" in response.get_json()["error"].lower()
    assert client.jobs[0]["provider"] == "openai"
    assert client.jobs[0]["model"] == "gpt-4.1-mini"


def test_patch_changes_the_provider_with_a_model(client):
    client.jobs.append(
        {
            "id": "job-1",
            "conversation_id": "conversation-1",
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "discord_channel_id": "",
            "enabled": True,
        }
    )

    response = client.patch(
        "/api/schedules/job-1",
        json={"provider": "nvidia", "model": "nvidia/nemotron-3.5-lightning-30b-a3b"},
    )

    assert response.status_code == 200
    body = response.get_json()
    assert body["provider"] == "nvidia"
    assert body["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert body["name"] == "Weather"
    assert client.jobs[0]["provider"] == "nvidia"
    assert client.jobs[0]["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b"


def test_patch_clears_the_provider_and_removes_the_old_model(client):
    client.jobs.append(
        {
            "id": "job-1",
            "conversation_id": "conversation-1",
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "discord_channel_id": "",
            "enabled": True,
        }
    )

    response = client.patch("/api/schedules/job-1", json={"provider": ""})

    assert response.status_code == 200
    body = response.get_json()
    assert body["provider"] == ""
    assert body["model"] == ""
    assert client.jobs[0]["provider"] == ""
    assert client.jobs[0]["model"] == ""


def test_patch_rejects_an_unknown_provider(client):
    client.jobs.append(
        {
            "id": "job-1",
            "conversation_id": "conversation-1",
            "name": "Weather",
            "schedule": "0 8 * * *",
            "prompt": "Report the weather",
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "discord_channel_id": "",
            "enabled": True,
        }
    )

    response = client.patch(
        "/api/schedules/job-1",
        json={"provider": "not-a-provider", "model": "some-model"},
    )

    assert response.status_code == 400
    assert "provider" in response.get_json()["error"].lower()
    assert client.jobs[0]["provider"] == "openai"
    assert client.jobs[0]["model"] == "gpt-4.1-mini"
