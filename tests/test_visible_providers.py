"""The Connection provider picker stores only known, unique provider ids.

An empty list means "show every provider", so the default and a value with
unknown ids keep the full selector instead of hiding the whole catalog.
"""

from core.provider_catalog import PROVIDERS
from core.settings import normalize_visible_providers


def test_keeps_known_ids_in_order_and_dedupes():
    assert normalize_visible_providers(["gemini", "gemini", "openai", "unknown"]) == [
        "gemini",
        "openai",
    ]


def test_empty_or_invalid_value_shows_every_provider():
    assert normalize_visible_providers([]) == []
    assert normalize_visible_providers(None) == []
    assert normalize_visible_providers("gemini") == []
    assert normalize_visible_providers(["unknown"]) == []


def test_all_providers_collapse_to_the_unrestricted_default():
    assert normalize_visible_providers(list(PROVIDERS)) == []
