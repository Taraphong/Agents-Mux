"""Registry for pluggable chat provider implementations."""

from collections.abc import Callable, Mapping
from typing import Any

_PROVIDERS: dict[str, type[Any]] = {}
_HELPER_CONSUMERS: list[Callable[[Mapping[str, Any]], None]] = []
_HELPER_SOURCE: Mapping[str, Any] | None = None


def register_provider(name: str) -> Callable[[type[Any]], type[Any]]:
    """Register a provider class under its settings provider id."""

    def decorate(provider_type: type[Any]) -> type[Any]:
        if name in _PROVIDERS:
            raise ValueError(f"Provider {name!r} is already registered")
        _PROVIDERS[name] = provider_type
        return provider_type

    return decorate


def get_provider_class(name: str, fallback: str = "openai") -> type[Any]:
    """Return a registered provider class, falling back to OpenAI-compatible."""
    return _PROVIDERS.get(name) or _PROVIDERS[fallback]


def register_helper_consumer(
    configure: Callable[[Mapping[str, Any]], None],
) -> Callable[[Mapping[str, Any]], None]:
    """Register a provider module that consumes shared transport helpers."""
    _HELPER_CONSUMERS.append(configure)
    if _HELPER_SOURCE is not None:
        configure(_HELPER_SOURCE)
    return configure


def configure_provider_helpers(source: Mapping[str, Any]) -> None:
    """Provide common request helpers to every imported provider module."""
    global _HELPER_SOURCE
    _HELPER_SOURCE = source
    for configure in _HELPER_CONSUMERS:
        configure(source)
