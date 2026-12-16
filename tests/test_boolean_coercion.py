from core.boolean import parse_bool


def test_parse_bool_accepts_only_booleans_and_explicit_boolean_strings():
    assert parse_bool(True) is True
    assert parse_bool(False) is False
    assert parse_bool(" true ") is True
    assert parse_bool("FALSE") is False
    assert parse_bool("yes", True) is True
    assert parse_bool(0, True) is True
