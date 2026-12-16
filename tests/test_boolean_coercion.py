from core.boolean import parse_bool
from core.settings import DEFAULT_SETTINGS
from core.settings_update import apply_settings_payload


def test_parse_bool_accepts_explicit_boolean_values():
    assert parse_bool(True) is True
    assert parse_bool(False) is False
    assert parse_bool(" true ") is True
    assert parse_bool("FALSE") is False
    assert parse_bool("yes", True) is True
    assert parse_bool(0, True) is False
    assert parse_bool(1) is True
    assert parse_bool(0.0, True) is False
    assert parse_bool(1.0) is True
    assert parse_bool("1") is True
    assert parse_bool("0", True) is False
    assert parse_bool("yes", False) is False
    assert parse_bool(None, True) is True


def test_settings_payload_normalizes_numeric_machine_access_off():
    updated = apply_settings_payload(dict(DEFAULT_SETTINGS), {"machine_access": 0})

    assert updated["machine_access"] is False
