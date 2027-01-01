"""Text helpers for the local memory engine in core.memory.text."""

from core.memory import text as memory_text


def test_redact_survives_a_redaction_failure(monkeypatch):
    def explode(_value):
        raise RuntimeError("redactor broken")

    monkeypatch.setattr(memory_text, "redact_secrets", explode)
    result = memory_text._redact("key sk-abcdefghijklmnopqrstuvwxyz")
    assert "[redacted]" in result
    assert "sk-abcdefghijklmnopqrstuvwxyz" not in result


def test_redact_masks_known_secret_shapes():
    cases = [
        "sk-abcdefghijklmnopqrstuvwx",
        "ghp_abcdefghijklmnopqrstuvwx",
        "xoxb-1234567890-abcdef",
        "AIza" + "A" * 25,
        "AKIAABCDEFGHIJKLMNOP",
        "Bearer " + "a" * 25,
    ]
    for value in cases:
        redacted = memory_text._redact(value)
        assert "[redacted]" in redacted, value

    pem = memory_text._redact(
        "-----BEGIN RSA PRIVATE KEY-----\nsecret\n-----END RSA PRIVATE KEY-----"
    )
    assert "secret" not in pem
    assert "hidden" in pem or "[redacted]" in pem


def test_normalize_text_cleans_timestamps_whitespace_and_zero_width():
    raw = "[00:01]  hello\u200b\tworld  \n\n\n\nend"
    assert memory_text.normalize_text(raw) == "hello world \n\nend"


def test_compare_text_collapses_whitespace():
    assert memory_text.compare_text("a\n  b\t c") == "a b c"


def test_link_targets_lowercase_and_strip_trailing_punctuation():
    text = "See HTTPS://Example.com/Path, and https://example.com/other)."
    assert memory_text._link_targets(text) == frozenset(
        {"https://example.com/path", "https://example.com/other"}
    )
    assert memory_text._link_targets(None) == frozenset()


def test_message_text_handles_strings_lists_dicts_and_other_shapes():
    assert memory_text.message_text("not a dict") == ""
    assert memory_text.message_text({"content": "plain"}) == "plain"
    assert (
        memory_text.message_text(
            {
                "content": [
                    "first",
                    {"text": "second"},
                    {"content": "third"},
                    {"text": 5},
                    {"other": "ignored"},
                    7,
                ]
            }
        )
        == "first\nsecond\nthird"
    )
    assert memory_text.message_text({"content": {"text": "structured"}}) == "structured"
    assert memory_text.message_text({"content": {"text": 5}}) == ""
    assert memory_text.message_text({"content": 42}) == ""


def test_tokens_split_thai_runs_and_drop_stopwords():
    thai = "ภาษาไทย"
    trigrams = [thai[index : index + 3] for index in range(0, len(thai) - 2)]
    tokens = memory_text._tokens("hello the ภาษาไทย abc")
    assert tokens == ["hello", *trigrams, "abc"]


def test_short_thai_runs_stay_whole():
    assert memory_text._tokens("abc ไทย") == ["abc", "ไทย"]


def test_embed_is_deterministic_and_zero_for_empty_text():
    first = memory_text.embed("hello world")
    assert first == memory_text.embed("hello world")
    assert any(value != 0 for value in first)
    assert memory_text.embed("") == [0.0] * len(first)


def test_cosine_handles_empty_mismatched_and_clamps():
    assert memory_text.cosine([], [1.0]) == 0.0
    assert memory_text.cosine([1.0], [1.0, 0.0]) == 0.0
    assert memory_text.cosine([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert memory_text.cosine([-2.0, 0.0], [1.0, 0.0]) == -1.0
    assert memory_text.cosine([2.0, 0.0], [1.0, 0.0]) == 1.0


def test_keywords_ranks_repeated_long_tokens():
    text = "alpha beta alpha gamma alpha delta epsilon"
    keywords = memory_text.keywords(text, limit=2)
    assert keywords[0] == "alpha"
    assert len(keywords) == 2
    assert all(len(token) > 2 for token in memory_text.keywords(text, limit=10))
