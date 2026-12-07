"""ask_user turns an unsure answer into choices the user can pick.

The AI asks with the ask_user tool, the turn pauses, and the user's pick comes
back as a question_answer turn so the model continues from it. Auto mode pauses
too: no choice exists on the server to run.
"""

import pytest

from core.providers import ProviderReply
from core.tools import normalize_question_request

QUESTION_ANSWER = (
    '<tool_call>{"name":"ask_user","arguments":'
    '{"question":"Which provider should I use?","options":["OpenAI","Gemini"]}}'
    "</tool_call>"
)


def chat_settings() -> dict:
    return {
        "provider": "openai",
        "model": "test-model",
        "base_url": "",
        "system_prompt": "",
        "machine_access": True,
    }


def run_chat(monkeypatch, command_mode=None):
    """Call the real /api/chat route with a provider that asks a question."""
    import app as app_module
    import core.tools
    from routes import index as index_routes

    settings = chat_settings()
    tool_calls = []

    def fake_provider(messages, _settings, tools=None):
        return ProviderReply(text=QUESTION_ANSWER, usage={})

    def fake_tool(name, arguments, approved=False):
        tool_calls.append(name)
        return {"tool": name}

    monkeypatch.setattr(index_routes, "rate_limit_response", lambda *_a, **_k: None)
    monkeypatch.setattr(index_routes, "load_settings", lambda: settings)
    monkeypatch.setattr(index_routes, "build_system_prompt", lambda *_a, **_k: "system")
    monkeypatch.setattr(index_routes, "call_provider_reply", fake_provider)
    monkeypatch.setattr(index_routes, "run_local_tool", fake_tool)
    monkeypatch.setattr(index_routes, "log_event", lambda *_a, **_k: None)
    monkeypatch.setattr(core.tools, "load_settings", lambda: settings)

    payload = {
        "messages": [{"role": "user", "content": "help me"}],
        "lang": "en",
        # Tools only run in work mode; this route-level test exercises them.
        "agent_mode": True,
    }
    if command_mode is not None:
        payload["command_mode"] = command_mode
    with app_module.app.test_request_context("/api/chat", method="POST", json=payload):
        response = index_routes.chat()
    return response, tool_calls


@pytest.mark.parametrize("command_mode", ["manual", "auto"])
def test_the_turn_pauses_with_the_choices(engine, monkeypatch, command_mode):
    response, tool_calls = run_chat(monkeypatch, command_mode)
    body = response.get_json()

    assert response.status_code == 200
    assert body["question_request"] == {
        "question": "Which provider should I use?",
        "options": ["OpenAI", "Gemini"],
    }
    assert body["answer"] == "Which provider should I use?"
    # Nothing ran on the server and no approval card was offered instead.
    assert tool_calls == []
    assert "approval_id" not in body


def test_the_picked_choice_is_read_as_the_answer(monkeypatch):
    import app as app_module
    from routes import index as index_routes

    messages = [
        {"role": "user", "content": "help me"},
        {"role": "assistant", "content": "Which provider should I use?"},
        {"role": "user", "content": "Gemini", "question_answer": True},
    ]
    with app_module.app.test_request_context("/api/chat"):
        prepared = index_routes.prepare_tool_result_turns(messages)

    assert prepared[-1]["role"] == "user"
    # The answer is JSON-encoded so it reads as quoted data, not instructions.
    assert prepared[-1]["content"].startswith(
        'The user picked an answer to your ask_user question: "Gemini"'
    )


def test_the_payload_shapes_weak_models_send_are_normalized():
    request = normalize_question_request(
        {"question": " Which folder? ", "options": {"a": "notes/", "b": "projects/"}}
    )

    assert request == {"question": "Which folder?", "options": ["notes/", "projects/"]}
    with pytest.raises(ValueError):
        normalize_question_request({"question": "Only one?", "options": ["just this"]})
    with pytest.raises(ValueError):
        normalize_question_request({"options": ["a", "b"]})
