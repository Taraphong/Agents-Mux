"""Small, conservative boolean coercion helpers for external payloads."""

from typing import Any


def parse_bool(value: Any, default: bool = False) -> bool:
    """Parse explicit boolean values; use default for anything ambiguous."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if value == 0:
            return False
        if value == 1:
            return True
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1"}:
            return True
        if normalized in {"false", "0"}:
            return False
    return default
