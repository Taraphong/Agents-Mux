"""The running Discord bot follows the provider and model saved on the page."""

import asyncio

import services.discord_bot as discord_bot


def test_reload_uses_the_saved_provider_and_model(monkeypatch):
    calls = []
    monkeypatch.setattr(
        discord_bot,
        "load_settings",
        lambda: {"provider": "gemini", "model": "gemini-2.5-flash"},
    )
    monkeypatch.setattr(
        discord_bot,
        "schedule_model_list_refresh",
        lambda provider, settings: calls.append((provider, settings["model"])),
    )
    monkeypatch.setattr(discord_bot, "log_event", lambda *args, **kwargs: None)

    discord_bot.reload_discord_settings()

    assert calls == [("gemini", "gemini-2.5-flash")]


def test_denied_autocomplete_answers_with_an_autocomplete_result():
    """Discord expects response type 8, not a normal message, for autocomplete."""

    class Response:
        def __init__(self):
            self.autocomplete_calls = []
            self.message_calls = []

        async def autocomplete(self, choices):
            self.autocomplete_calls.append(choices)

        async def send_message(self, content, ephemeral=False):
            self.message_calls.append((content, ephemeral))

    class Interaction:
        type = "autocomplete"

        def __init__(self):
            self.response = Response()

    interaction = Interaction()
    asyncio.run(discord_bot.deny_discord_interaction(interaction, "autocomplete"))

    assert interaction.response.autocomplete_calls == [[]]
    assert interaction.response.message_calls == []


def test_denied_command_still_sends_a_private_message():
    class Response:
        def __init__(self):
            self.autocomplete_calls = []
            self.message_calls = []

        async def autocomplete(self, choices):
            self.autocomplete_calls.append(choices)

        async def send_message(self, content, ephemeral=False):
            self.message_calls.append((content, ephemeral))

    class Interaction:
        type = "application_command"

        def __init__(self):
            self.response = Response()

    interaction = Interaction()
    asyncio.run(discord_bot.deny_discord_interaction(interaction, "autocomplete"))

    assert interaction.response.autocomplete_calls == []
    assert interaction.response.message_calls == [
        ("This bot is limited to specific users or channels.", True)
    ]
