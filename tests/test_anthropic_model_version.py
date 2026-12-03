from core.provider_clients.anthropic import anthropic_model_version


def test_dated_claude_40_id_does_not_become_a_minor_version():
    assert anthropic_model_version("claude-sonnet-4-20250514") == (4, 0)


def test_minor_version_is_kept_before_a_release_date():
    assert anthropic_model_version("claude-sonnet-4-5-20250929") == (4, 5)
    assert anthropic_model_version("claude-3-7-sonnet-20250219") == (3, 7)
