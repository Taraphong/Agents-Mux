"""The chat page and its conversation modes.

One page renders the chat surface; the conversation switch picks plain chat or
the full work mode. These tests pin the chat nav and the unified history list:
both modes' conversations appear together in the sidebar while each record
keeps its own kind.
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


def test_history_lists_both_modes_together(page_client):
    assert save_conversation(page_client, "Plain turn", "chat").status_code == 200
    assert save_conversation(page_client, "Agent turn", "agent").status_code == 200

    response = page_client.get("/api/history")
    assert response.status_code == 200
    items = response.get_json()["items"]
    assert sorted(item["title"] for item in items) == ["Agent turn", "Plain turn"]
    assert {item["title"]: item["kind"] for item in items} == {
        "Agent turn": "agent",
        "Plain turn": "chat",
    }
    # The kind query remains available for callers that still filter.
    assert listed_titles(page_client, "chat") == ["Plain turn"]
    assert listed_titles(page_client, "agent") == ["Agent turn"]


def test_the_chat_page_has_no_history_mode_filter_or_heading(page_client):
    body = page_client.get("/").data.decode("utf-8")

    assert "history-filter" not in body
    assert "sidebar.historyFilterAria" not in body
    assert "history-title" not in body
    assert 'data-i18n="sidebar.history"' not in body


def test_a_conversation_saved_without_a_kind_belongs_to_plain_chat(page_client):
    # Records written before the split carry no kind and must stay on the chat
    # page instead of disappearing from both lists.
    assert save_conversation(page_client, "Legacy turn", "").status_code == 200

    assert listed_titles(page_client, "chat") == ["Legacy turn"]
    assert listed_titles(page_client, "agent") == []


def move_chat_to_work(page_client, chat_id: str, title: str = "Move me"):
    """Ask the server to carry one chat into work mode, as the page does."""
    return page_client.post(
        "/api/history",
        json={
            "title": title,
            "kind": "agent",
            "source_id": chat_id,
            "messages": [{"role": "user", "content": "build it"}],
        },
    )


def test_a_chat_moves_to_work_mode_only_once(page_client):
    """The mark lives in the chat record, so every device sees it."""
    created = save_conversation(page_client, "Move me", "chat", "build it")
    chat_id = created.get_json()["id"]

    first = move_chat_to_work(page_client, chat_id)
    assert first.status_code == 200
    work_id = first.get_json()["id"]
    stored = page_client.get(f"/api/history/{chat_id}").get_json()
    assert stored["handoff"]["work_id"] == work_id

    # A second device that still shows the question is refused, and no second
    # work conversation is written.
    second = move_chat_to_work(page_client, chat_id)
    assert second.status_code == 409
    assert second.get_json()["work_id"] == work_id
    assert listed_titles(page_client, "agent") == ["Move me"]


def test_a_move_without_a_saved_chat_is_refused(page_client):
    """A missing source must not make an unmarked work record."""
    response = move_chat_to_work(page_client, "00000000-0000-0000-0000-000000000000")

    assert response.status_code == 400
    assert listed_titles(page_client, "agent") == []


def test_a_work_conversation_cannot_be_its_own_source(page_client):
    created = save_conversation(page_client, "Work turn", "agent", "build it")
    work_id = created.get_json()["id"]

    own = page_client.post(
        "/api/history",
        json={
            "id": work_id,
            "title": "Work turn",
            "kind": "agent",
            "source_id": work_id,
            "messages": [{"role": "user", "content": "build it"}],
        },
    )
    assert own.status_code == 400
    stored = page_client.get(f"/api/history/{work_id}").get_json()
    assert "handoff" not in stored


def test_only_a_chat_can_be_moved_to_work_mode(page_client):
    created = save_conversation(page_client, "Work turn", "agent", "build it")
    work_id = created.get_json()["id"]

    response = move_chat_to_work(page_client, work_id)
    assert response.status_code == 400
    assert listed_titles(page_client, "agent") == ["Work turn"]


def test_a_later_save_of_the_chat_keeps_the_move_mark(page_client):
    created = save_conversation(page_client, "Move me", "chat", "build it")
    chat_id = created.get_json()["id"]
    work_id = move_chat_to_work(page_client, chat_id).get_json()["id"]

    # The chat keeps being saved while the work runs; the mark must survive so
    # the question is not offered again later.
    saved = page_client.post(
        "/api/history",
        json={
            "id": chat_id,
            "title": "Move me",
            "kind": "chat",
            "messages": [
                {"role": "user", "content": "build it"},
                {"role": "assistant", "content": "Work mode can do this."},
            ],
        },
    )
    assert saved.status_code == 200
    stored = page_client.get(f"/api/history/{chat_id}").get_json()
    assert stored["handoff"]["work_id"] == work_id
    assert len(stored["messages"]) == 2


def test_a_deleted_work_record_lets_the_chat_move_again(page_client):
    created = save_conversation(page_client, "Move me", "chat", "build it")
    chat_id = created.get_json()["id"]
    work_id = move_chat_to_work(page_client, chat_id).get_json()["id"]

    # Deleting the work conversation frees the chat, so the user is not stuck
    # with a mark that points at nothing.
    assert page_client.delete(f"/api/history/{work_id}").status_code == 200
    again = move_chat_to_work(page_client, chat_id)
    assert again.status_code == 200
    assert again.get_json()["id"] != work_id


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
