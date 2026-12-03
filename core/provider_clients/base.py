from typing import Any


class BaseProvider:
    """One provider request with its normalized message and settings data."""

    def __init__(self, messages, settings, tools=None):
        self.messages = messages
        self.settings = settings
        self.tools = tools

    def complete(self) -> Any:
        raise NotImplementedError
