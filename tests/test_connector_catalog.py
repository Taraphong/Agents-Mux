"""Every connector in the catalog is complete and has page text in both languages.

The settings cards look up each description by its runtime id, so a missing
translation leaves the card empty without failing the static i18n check.
"""

import re
from pathlib import Path

from core.connectors import CONNECTOR_CATALOG

DICTIONARY = (
    Path(__file__).resolve().parent.parent
    / "templates/index/modules/i18n-dictionary.js"
)


def test_catalog_ids_and_env_names_are_unique():
    ids = [spec.id for spec in CONNECTOR_CATALOG]
    env_keys = [spec.env_key for spec in CONNECTOR_CATALOG]

    assert len(ids) == len(set(ids))
    assert len(env_keys) == len(set(env_keys))
    assert all(re.fullmatch(r"[A-Z][A-Z0-9_]+", key) for key in env_keys)


def test_every_connector_has_a_description_in_both_languages():
    source = DICTIONARY.read_text(encoding="utf-8")
    for spec in CONNECTOR_CATALOG:
        key = f'"connectors.desc.{spec.id}"'
        assert source.count(key) == 2, spec.id
