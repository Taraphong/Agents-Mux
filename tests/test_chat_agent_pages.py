"""The chat page and its conversation modes.

One page renders the chat surface; the conversation switch picks plain chat or
the full work mode. These tests pin the chat nav and the history kind that
keeps the two modes' sidebars apart: a conversation saved in one mode must
never appear in the other mode's list.
"""

import os

import pytest
from flask import Flask

import routes.index as index_routes
from core import history as history_module
from core.config import TEMPLATES_ROOT


@pytest.fixture()
def page_client(tmp_path, monkeypatch):
    """Serve both pages from a temporary history folder with no web auth.

    The route that lists conversations and the store that writes them each keep
    their own binding of the folder, so both are pointed at the same temporary
    one; the real history folder is never read or written.
    """
    history_root = tmp_path / "history"
    history_root.mkdir()
    history_text = os.path.normpath(os.path.realpath(str(history_root)))
    monkeypatch.setattr(index_routes, "HISTORY_ROOT", history_root)
    monkeypatch.setattr(history_module, "HISTORY_ROOT", history_root)
    monkeypatch.setattr(history_module, "HISTORY_ROOT_TEXT", history_text)
    monkeypatch.setattr(
        history_module, "HISTORY_LOCK_FILE", history_root / ".history.lock"
    )

    app = Flask(__name__, template_folder=str(TEMPLATES_ROOT))
    # A real server injects this helper; the page only needs a URL for its CSS.
    app.jinja_env.globals["asset_url"] = lambda page, filename: (
        f"/templates/{page}/{filename}"
    )
    app.register_blueprint(index_routes.index_bp)
    return app.test_client()


def save_conversation(page_client, title: str, kind: str, content: str = "hello"):
    """Store one conversation the way a page does when its first turn is saved."""
    return page_client.post(
        "/api/history",
        json={
            "title": title,
            "kind": kind,
            "messages": [{"role": "user", "content": content}],
        },
    )


def listed_titles(page_client, kind: str) -> list[str]:
    """Return the conversation titles one page's sidebar would render."""
    response = page_client.get(f"/api/history?kind={kind}")
    assert response.status_code == 200
    return [item["title"] for item in response.get_json()["items"]]


def test_the_chat_page_renders_only_the_chat_nav(page_client):
    response = page_client.get("/")
    body = response.data.decode("utf-8")

    assert response.status_code == 200
    assert 'data-view="chat"' in body
    assert 'data-view="agent"' not in body
    # The retired page mode is gone from the markup as well as the URL.
    assert "data-page-mode" not in body


def test_the_retired_agents_url_redirects_to_the_chat_page(page_client):
    response = page_client.get("/agents")

    assert response.status_code == 302
    assert response.headers["Location"] == "/"


def test_the_chat_page_offers_both_modes(page_client):
    body = page_client.get("/").data.decode("utf-8")

    assert 'data-chat-mode="chat"' in body
    assert 'data-chat-mode="agent"' in body


def test_the_chat_page_has_no_floating_handoff_pill(page_client):
    body = page_client.get("/").data.decode("utf-8")

    # The handoff is offered only by the question card under a reply, so the
    # page carries no always-visible pill above the messages.
    assert 'id="chat-handoff"' not in body
    assert "chat.handoffButton" not in body


def test_each_page_lists_only_its_own_conversations(page_client):
    assert save_conversation(page_client, "Plain turn", "chat").status_code == 200
    assert save_conversation(page_client, "Agent turn", "agent").status_code == 200

    assert listed_titles(page_client, "chat") == ["Plain turn"]
    assert listed_titles(page_client, "agent") == ["Agent turn"]


def test_a_conversation_saved_without_a_kind_belongs_to_plain_chat(page_client):
    # Records written before the split carry no kind and must stay on the chat
    # page instead of disappearing from both lists.
    assert save_conversation(page_client, "Legacy turn", "").status_code == 200

    assert listed_titles(page_client, "chat") == ["Legacy turn"]
    assert listed_titles(page_client, "agent") == []


def test_an_automatic_turn_stays_hidden_in_history(page_client):
    """The continuation after the work offer is stored but never drawn."""
    created = page_client.post(
        "/api/history",
        json={
            "title": "Hidden turn",
            "kind": "chat",
            "messages": [
                {"role": "user", "content": "build it"},
                {
                    "role": "user",
                    "content": "continue",
                    "message_id": "auto-turn",
                    "hidden": True,
                },
                {"role": "assistant", "content": "plan"},
            ],
        },
    )
    assert created.status_code == 200
    conversation_id = created.get_json()["id"]

    stored = page_client.get(f"/api/history/{conversation_id}").get_json()
    assert [message.get("hidden") for message in stored["messages"]] == [
        None,
        True,
        None,
    ]

    # A prompt edit must not make the automatic turn visible again.
    edited = page_client.patch(
        f"/api/history/{conversation_id}", json={"messages": stored["messages"]}
    )
    assert edited.status_code == 200
    kept = page_client.get(f"/api/history/{conversation_id}").get_json()
    assert [message.get("hidden") for message in kept["messages"]] == [
        None,
        True,
        None,
    ]
