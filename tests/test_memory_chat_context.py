"""Tests for wiring the memory block into a chat system prompt.

Both the web chat and the Discord agent call build_system_prompt(), so these
check the shared seam: the newest user turn is the query, the block sits before
the tool rules, and a broken memory store never breaks the prompt.
"""

import uuid

from core.providers import ProviderReply
from core.config import (
    CHAT_MODE_INSTRUCTIONS,
    CHAT_MODE_ANSWER_RULES,
    CHAT_MODE_TEMPORARY_INSTRUCTIONS,
    SCHEDULE_TOOL_INSTRUCTIONS,
    TOOL_INSTRUCTIONS,
)
from core.prompts import build_system_prompt, memory_context_block
from core.memory import deep as memory_deep
from core.memory import text as memory_text

CONVERSATION_ID = "11111111-1111-1111-1111-111111111111"


def chat_settings(**overrides):
    memory = {
        "retrieval": True,
        "retrieval_items": 4,
        "retrieval_chars": 800,
        "llm": False,
    }
    memory.update(overrides)
    return {
        "system_prompt": "You are a helpful assistant.",
        "skills": [],
        "memory": memory,
    }


def remember(text, *, score=0.8):
    item = {
        "id": str(uuid.uuid4()),
        "text": text,
        "score": score,
        "theme": "topic",
        "conversation_id": CONVERSATION_ID,
        "norm_hash": memory_text._hash(memory_text.compare_text(text).lower()),
    }
    assert memory_deep.promote([item], limit=10)
    return item["id"]


def test_the_newest_user_message_is_used_as_the_query(engine, monkeypatch):
    seen = []

    def fake_context(query, settings):
        seen.append(query)
        return "MEMORY BLOCK", ["id"]

    monkeypatch.setattr(engine, "build_context", fake_context)
    messages = [
        {"role": "user", "content": "an older question"},
        {"role": "assistant", "content": "an older answer"},
        {"role": "user", "content": "the newest question"},
    ]

    assert memory_context_block(messages, chat_settings()) == "MEMORY BLOCK"
    assert seen == ["the newest question"]


def test_a_turn_without_user_text_gets_no_block(engine):
    messages = [{"role": "assistant", "content": "a greeting"}]

    assert memory_context_block(messages, chat_settings()) == ""


def test_the_block_sits_before_the_tool_instructions(engine):
    remember("the deploy key lives in the safe")
    prompt = build_system_prompt(
        chat_settings(), [{"role": "user", "content": "where is the deploy key"}]
    )

    assert "the deploy key lives in the safe" in prompt
    assert prompt.index("the deploy key lives in the safe") < prompt.index(
        TOOL_INSTRUCTIONS
    )
    assert prompt.startswith("You are a helpful assistant.")


def test_chat_mode_replaces_the_tool_rules_with_the_work_question(engine):
    prompt = build_system_prompt(
        chat_settings(),
        [{"role": "user", "content": "create hello.py that prints hi"}],
        tools_enabled=False,
    )

    assert TOOL_INSTRUCTIONS not in prompt
    assert CHAT_MODE_INSTRUCTIONS in prompt
    # The page shows the question under the answer, so the answer says where the
    # work belongs and names no button: the question is the only decision.
    assert "continue in work mode" in prompt
    assert "question" in prompt
    assert 'press the "Continue in work mode" button' not in prompt
    assert "You are a helpful assistant." in prompt


def test_chat_mode_keeps_talking_after_the_work_offer_is_declined(engine):
    prompt = build_system_prompt(
        chat_settings(),
        [{"role": "user", "content": "create hello.py that prints hi"}],
        tools_enabled=False,
    )

    # Declining the offer must continue the topic like a normal chat, not end
    # the conversation on a work-mode sentence.
    assert "declines the work" in prompt
    assert "keep the conversation going" in prompt
    assert "never repeat the offer" in prompt


def test_a_temporary_chat_never_points_at_the_hidden_handoff(engine):
    prompt = build_system_prompt(
        chat_settings(),
        [{"role": "user", "content": "create hello.py that prints hi"}],
        tools_enabled=False,
        temporary=True,
    )

    assert CHAT_MODE_TEMPORARY_INSTRUCTIONS in prompt
    assert CHAT_MODE_INSTRUCTIONS not in prompt
    # A temporary chat offers no handoff, so the label is not offered.
    assert "Continue in work mode" not in prompt


def test_a_temporary_flag_changes_nothing_in_work_mode(engine):
    prompt = build_system_prompt(
        chat_settings(),
        [{"role": "user", "content": "create hello.py"}],
        temporary=True,
    )

    assert TOOL_INSTRUCTIONS in prompt
    assert CHAT_MODE_TEMPORARY_INSTRUCTIONS not in prompt


def test_work_mode_writes_files_instead_of_pasting_code(engine):
    prompt = build_system_prompt(
        chat_settings(),
        [{"role": "user", "content": "write a python countdown"}],
    )

    # Work mode must reach for write_file when the task is a file, not answer
    # with the code in the chat as a chat-mode reply would.
    assert TOOL_INSTRUCTIONS in prompt
    assert "write it with write_file" in prompt
    assert "instead of pasting the content into your answer" in prompt


def test_work_mode_is_told_the_names_of_the_saved_service_keys(engine):
    settings = chat_settings()
    settings["custom_api_keys"] = {"WEATHER_API_KEY": "weather-secret"}
    prompt = build_system_prompt(
        settings, [{"role": "user", "content": "what is the weather in Bangkok"}]
    )

    # The model should use the stored key through run_command instead of
    # asking the user, but the value itself must never enter the prompt.
    assert "$WEATHER_API_KEY" in prompt
    assert "weather-secret" not in prompt


def test_work_mode_points_at_run_command_for_saved_keys(engine):
    settings = chat_settings()
    settings["custom_api_keys"] = {"WEATHER_API_KEY": "weather-secret"}
    prompt = build_system_prompt(
        settings, [{"role": "user", "content": "what is the weather in Bangkok"}]
    )

    # A model that does not infer this from the name alone looks for a file
    # and gives up when list_files is blocked; the prompt names the way to use
    # the key directly in the command environment.
    assert "call run_command to use them" in prompt
    assert "Never use list_files or read_file" in prompt
    assert 'os.environ["WEATHER_API_KEY"]' in prompt
    assert "weather-secret" not in prompt


def test_chat_mode_does_not_list_the_saved_service_keys(engine):
    settings = chat_settings()
    settings["custom_api_keys"] = {"WEATHER_API_KEY": "weather-secret"}

    prompt = build_system_prompt(
        settings,
        [{"role": "user", "content": "what is the weather in Bangkok"}],
        tools_enabled=False,
    )

    assert "WEATHER_API_KEY" not in prompt


def test_service_keys_are_not_offered_without_machine_access(engine):
    settings = chat_settings()
    settings["custom_api_keys"] = {"WEATHER_API_KEY": "weather-secret"}
    settings["machine_access"] = False

    prompt = build_system_prompt(
        settings, [{"role": "user", "content": "what is the weather in Bangkok"}]
    )

    # run_command is the pwd/ls/git allowlist without a shell in this mode, so
    # neither $NAME expansion nor the injected environment is available.
    assert "$WEATHER_API_KEY" not in prompt
    assert TOOL_INSTRUCTIONS in prompt


def test_a_key_shadowed_by_an_inherited_variable_is_not_listed(engine, monkeypatch):
    monkeypatch.setenv("WEATHER", "inherited-value")
    settings = chat_settings()
    settings["custom_api_keys"] = {"WEATHER": "saved-value"}

    prompt = build_system_prompt(
        settings, [{"role": "user", "content": "what is the weather in Bangkok"}]
    )

    # command_environment() keeps the inherited value, so the saved key is not
    # usable under that name and must not be advertised.
    assert "$WEATHER" not in prompt


def test_the_discord_prompt_only_offers_the_schedule_tools(engine):
    settings = chat_settings()
    settings["custom_api_keys"] = {"WEATHER_API_KEY": "weather-secret"}

    prompt = build_system_prompt(
        settings,
        [{"role": "user", "content": "run a command on the server"}],
        commands_enabled=False,
    )

    assert SCHEDULE_TOOL_INSTRUCTIONS in prompt
    assert TOOL_INSTRUCTIONS not in prompt
    assert "run_command" not in prompt
    assert "WEATHER_API_KEY" not in prompt


def test_every_chat_mode_forbids_claiming_the_work_is_done(engine):
    for temporary in (False, True):
        prompt = build_system_prompt(
            chat_settings(),
            [{"role": "user", "content": "create hello.py that prints hi"}],
            tools_enabled=False,
            temporary=temporary,
        )

        assert CHAT_MODE_ANSWER_RULES in prompt
        # The rule fixes the answer shape, so the model never reports the work
        # as finished instead of describing what it would do.
        assert '"I would"' in prompt
        assert "past tense" in prompt


def test_chat_mode_names_only_the_controls_on_screen(engine):
    saved = build_system_prompt(
        chat_settings(),
        [{"role": "user", "content": "create hello.py"}],
        tools_enabled=False,
    )
    temporary = build_system_prompt(
        chat_settings(),
        [{"role": "user", "content": "create hello.py"}],
        tools_enabled=False,
        temporary=True,
    )

    # No invented shortcut, button or screen: only the labels the page shows.
    assert "invent a keyboard shortcut" in saved.lower()
    # A saved chat names no button: its question under the answer decides.
    assert '"Continue in work mode"' not in saved
    assert "question under your answer" in saved
    assert '"New chat"' in temporary
    assert '"Work"' in temporary
    # A temporary chat offers no handoff, so its rules never name it.
    assert "Continue in work mode" not in temporary


def test_work_mode_does_not_carry_the_chat_mode_rules(engine):
    prompt = build_system_prompt(
        chat_settings(), [{"role": "user", "content": "create hello.py"}]
    )

    assert CHAT_MODE_INSTRUCTIONS not in prompt
    assert TOOL_INSTRUCTIONS in prompt


def test_retrieval_off_leaves_the_prompt_clean(engine):
    remember("the deploy key lives in the safe")
    prompt = build_system_prompt(
        chat_settings(retrieval=False),
        [{"role": "user", "content": "where is the deploy key"}],
    )

    assert "the deploy key lives in the safe" not in prompt
    assert "Long-term memory" not in prompt
    assert "You are a helpful assistant." in prompt


def chat_route_system_prompt(monkeypatch, payload):
    """Call the real /api/chat route and return the system prompt it sent."""
    import app as app_module
    from routes import index as index_routes

    sent = {}

    def fake_provider(messages, settings, tools=None):
        sent["messages"] = messages
        return ProviderReply(text="hello", usage={})

    settings = chat_settings()
    settings.update({"provider": "openai", "model": "test-model", "base_url": ""})
    monkeypatch.setattr(
        index_routes, "rate_limit_response", lambda *_args, **_kwargs: None
    )
    monkeypatch.setattr(index_routes, "load_settings", lambda: settings)
    monkeypatch.setattr(index_routes, "call_provider_reply", fake_provider)
    monkeypatch.setattr(index_routes, "log_event", lambda *_args, **_kwargs: None)

    with app_module.app.test_request_context("/api/chat", method="POST", json=payload):
        response = index_routes.chat()

    assert response.status_code == 200
    system = sent["messages"][0]
    assert system["role"] == "system"
    return system["content"]


def test_the_chat_route_sends_memories_to_the_provider(engine, monkeypatch):
    remember("the deploy key lives in the safe")
    system = chat_route_system_prompt(
        monkeypatch,
        {"messages": [{"role": "user", "content": "where is the deploy key"}]},
    )

    assert "the deploy key lives in the safe" in system
    # The page's plain chat route has no tools, so its prompt offers the handoff.
    assert CHAT_MODE_INSTRUCTIONS in system


def test_the_chat_route_drops_the_handoff_for_a_temporary_chat(engine, monkeypatch):
    system = chat_route_system_prompt(
        monkeypatch,
        {
            "messages": [{"role": "user", "content": "create hello.py"}],
            "temporary": True,
        },
    )

    assert CHAT_MODE_TEMPORARY_INSTRUCTIONS in system
    assert CHAT_MODE_INSTRUCTIONS not in system


def test_a_broken_memory_store_still_builds_a_prompt(engine, monkeypatch):
    def broken(*_args, **_kwargs):
        raise OSError("disk gone")

    monkeypatch.setattr(engine, "build_context", broken)

    prompt = build_system_prompt(
        chat_settings(), [{"role": "user", "content": "where is the deploy key"}]
    )

    assert "You are a helpful assistant." in prompt
    assert TOOL_INSTRUCTIONS in prompt
