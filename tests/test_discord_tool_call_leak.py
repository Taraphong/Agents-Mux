"""Discord replies must never leak a raw tool_call block to the user.

``ask_agent`` only executes create/update_schedule requests. A model that
answers with any other tool call (or keeps asking after the schedule rounds
run out) used to have that raw JSON saved to history, kept in the channel
context, and sent to Discord verbatim. These tests drive the real command
through a fake ``discord`` module so the nested handlers stay covered.
"""

import asyncio
import sys
import threading
import types

import pytest

import services.discord_bot as discord_bot


class _FakeIntents:
    @staticmethod
    def default():
        return _FakeIntents()


class _FakeChoice:
    def __init__(self, name=None, value=None):
        self.name = name
        self.value = value


def _fake_discord_module(commands, clients):
    class FakeCommandTree:
        def __init__(self, client=None):
            self.client = client

        def command(self, **kwargs):
            def decorator(fn):
                commands[kwargs.get("name")] = fn
                return fn

            return decorator

        async def sync(self, **kwargs):
            return []

    class FakeClient:
        def __init__(self, intents=None):
            self.guilds = []
            self.user = types.SimpleNamespace(id=999)
            clients.append(self)

        async def start(self, token):
            return None

    def autocomplete(*args, **kwargs):
        def decorator(fn):
            return fn

        return decorator

    module = types.ModuleType("discord")
    module.Intents = _FakeIntents
    module.Client = FakeClient
    module.app_commands = types.SimpleNamespace(
        CommandTree=FakeCommandTree, Choice=_FakeChoice, autocomplete=autocomplete
    )
    module.InteractionType = types.SimpleNamespace(autocomplete="autocomplete")
    module.Permissions = dict
    module.ChannelType = types.SimpleNamespace(public_thread=1)
    module.utils = types.SimpleNamespace(oauth_url=lambda *a, **k: "http://x")
    return module


@pytest.fixture()
def bot_env(monkeypatch):
    """Start the bot against a fake discord module and capture its commands."""
    commands = {}
    clients = []
    saved_turns = []
    monkeypatch.setitem(sys.modules, "discord", _fake_discord_module(commands, clients))
    monkeypatch.setattr(
        discord_bot,
        "load_settings",
        lambda: {
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "discord_enabled": True,
            "discord_prefix": "!ai",
        },
    )
    monkeypatch.setattr(discord_bot, "get_discord_token", lambda settings=None: "tok")
    monkeypatch.setattr(
        discord_bot,
        "build_system_prompt",
        lambda settings, messages, commands_enabled=False: "sys",
    )
    monkeypatch.setattr(
        discord_bot, "clean_messages", lambda messages, settings: messages
    )
    monkeypatch.setattr(
        discord_bot,
        "save_discord_turn",
        lambda cid, title, messages: saved_turns.append(messages),
    )
    monkeypatch.setattr(discord_bot, "log_event", lambda *a, **k: None)
    monkeypatch.setattr(
        discord_bot, "schedule_model_list_refresh", lambda *a, **k: None
    )
    monkeypatch.setattr(discord_bot, "DISCORD_CONTEXTS", {})
    monkeypatch.setattr(discord_bot, "DISCORD_CONVERSATION_IDS", {})
    monkeypatch.setattr(discord_bot, "DISCORD_PENDING_SKILLS", {})
    discord_bot.start_discord_bot()
    return {
        "client": clients[-1],
        "commands": commands,
        "saved_turns": saved_turns,
    }


class _FakeMessage:
    def __init__(self, content):
        self.author = types.SimpleNamespace(
            id=7,
            bot=False,
            guild_permissions=types.SimpleNamespace(administrator=True),
        )
        self.content = content
        self.mentions = []
        self.guild = None
        self.channel = types.SimpleNamespace(id="42", name="general")
        self.replies = []

    async def reply(self, content, mention_author=False):
        self.replies.append(content)


def test_a_non_schedule_tool_call_is_not_sent_saved_or_kept(bot_env, monkeypatch):
    monkeypatch.setattr(
        discord_bot,
        "call_provider",
        lambda messages, settings: (
            '<tool_call>{"name":"run_command","arguments":{"command":"whoami"}}</tool_call>',
            {},
        ),
    )
    message = _FakeMessage("run whoami")

    asyncio.run(bot_env["client"].on_message(message))

    sent = "\n".join(message.replies)
    assert "<tool_call>" not in sent
    assert "Sorry, I could not reply in plain text" in sent
    context = [entry.get("content", "") for entry in discord_bot.DISCORD_CONTEXTS["42"]]
    assert all("<tool_call>" not in str(entry) for entry in context)
    saved_text = str(bot_env["saved_turns"][0])
    assert "<tool_call>" not in saved_text


def test_text_around_a_tool_call_survives_the_strip(bot_env, monkeypatch):
    monkeypatch.setattr(
        discord_bot,
        "call_provider",
        lambda messages, settings: (
            'Let me check.\n<tool_call>{"name":"read_file","arguments":{}}</tool_call>',
            {},
        ),
    )
    message = _FakeMessage("check it")

    asyncio.run(bot_env["client"].on_message(message))

    sent = "\n".join(message.replies)
    assert "<tool_call>" not in sent
    assert "Let me check." in sent


def test_a_schedule_result_sends_even_when_the_job_has_no_name(monkeypatch):
    sent = []

    class FakeChannel:
        async def send(self, content):
            sent.append(content)

    class FakeBot:
        def get_channel(self, channel_id):
            return FakeChannel()

    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(discord_bot, "DISCORD_BOT", FakeBot())
    monkeypatch.setattr(discord_bot, "DISCORD_LOOP", loop)
    try:
        discord_bot.send_discord_schedule_result(
            {"id": "job-1", "discord_channel_id": "123"}, "done"
        )
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)

    assert sent and sent[0].startswith("⏰ job-1")


def test_split_prefers_newline_breaks_over_hard_cuts():
    text = "a" * 100 + "\n" + "b" * 3000

    chunks = discord_bot.split_discord_message(text)

    assert chunks[0] == "a" * 100 + "\n"
    assert all(len(chunk) <= 2000 for chunk in chunks)
    assert "".join(chunks) == text


def test_split_falls_back_to_a_hard_cut_for_one_long_line():
    chunks = discord_bot.split_discord_message("x" * 4500)

    assert [len(chunk) for chunk in chunks] == [2000, 2000, 500]


@pytest.mark.parametrize(
    "text,limit",
    [
        ("a" * 5 + "\nrest", 5),
        ("a" * 4 + "\nrest", 5),
        ("\n" + "a" * 6, 5),
        ("a\nb\nc\nd\ne\nf\ng\nh", 3),
        ("x\ny", 1),
    ],
)
def test_split_chunks_never_exceed_limit_and_preserves_text(text, limit):
    chunks = discord_bot.split_discord_message(text, limit=limit)

    assert all(len(chunk) <= limit for chunk in chunks)
    assert "".join(chunks) == text


def test_split_keeps_short_text_and_answers_empty_text():
    assert discord_bot.split_discord_message("hello") == ["hello"]
    assert discord_bot.split_discord_message("") == ["(No response text)"]
    assert discord_bot.split_discord_message("ab", limit=0) == ["a", "b"]
