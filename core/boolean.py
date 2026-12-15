"""Small, conservative boolean coercion helpers for external payloads."""

from typing import Any


def parse_bool(value: Any, default: bool = False) -> bool:
    """Parse booleans and explicit true/false strings; use default otherwise."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized == "true":
            return True
        if normalized == "false":
            return False
    return default
