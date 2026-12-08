"""Tests for the server-side chat answer guard.

The prompt asks the model not to claim finished work or invent a shortcut; these
tests cover the check that runs on the finished answer, so a model that ignores
the prompt cannot pass a false claim to the page.
"""

import app as app_module

from core.chat_guard import (
    answer_issues,
    chat_answer_repair_instruction,
    mentions_work_mode,
    names_control,
    safe_chat_answer,
)
from core.providers import ProviderReply
from routes import index as index_routes


def chat_settings():
    return {
        "system_prompt": "You are a helpful assistant.",
        "skills": [],
        "memory": {
            "retrieval": False,
            "retrieval_items": 4,
            "retrieval_chars": 800,
            "llm": False,
        },
        "provider": "openai",
        "model": "test-model",
        "base_url": "",
    }


def post_chat(monkeypatch, replies, payload):
    """Call /api/chat with a provider that returns the given answers in order."""
    calls = []
    queue = list(replies)

    def fake_provider(messages, settings, tools=None):
        calls.append([dict(item) for item in messages])
        return ProviderReply(text=queue.pop(0), usage={"total_tokens": 1})

    monkeypatch.setattr(index_routes, "rate_limit_response", lambda *_a, **_k: None)
    monkeypatch.setattr(index_routes, "load_settings", chat_settings)
    monkeypatch.setattr(index_routes, "call_provider_reply", fake_provider)
    monkeypatch.setattr(index_routes, "log_event", lambda *_a, **_k: None)

    with app_module.app.test_request_context("/api/chat", method="POST", json=payload):
        response = index_routes.chat()

    assert response.status_code == 200
    return response.get_json(), calls


def call_chat(monkeypatch, replies, payload):
    """Post one chat turn and return its answer text and the provider calls."""
    body, calls = post_chat(monkeypatch, replies, payload)
    return body["answer"], calls


def test_a_claim_of_finished_work_is_detected():
    assert answer_issues("สร้างไฟล์ hello.py แล้วบันทึกไว้") == ["completion_claim"]
    assert answer_issues("I created the file.") == ["completion_claim"]
    assert answer_issues("The file has been saved") == ["completion_claim"]


def test_an_invented_shortcut_is_detected():
    assert answer_issues("Press Ctrl+Enter to continue") == ["invented_shortcut"]
    assert answer_issues("กด Enter เพื่อเริ่มแชตใหม่") == ["invented_shortcut"]
    assert answer_issues("ใช้คีย์ลัดนี้") == ["invented_shortcut"]


def test_a_denial_is_not_a_claim():
    assert answer_issues("ยังไม่ได้สร้างไฟล์ใด ๆ") == []
    assert answer_issues("I have not created anything yet.") == []


def test_a_plain_plan_passes():
    assert answer_issues("I would create hello.py that prints hi.") == []


def test_the_work_mode_wording_is_recognised_in_both_spellings():
    assert mentions_work_mode("คุณจะสร้างไฟล์นั้นในโหมดทำงาน")
    assert mentions_work_mode("คุณต้องทำงานในโหมดงานต่อไป")
    assert mentions_work_mode("This work belongs in work mode.")
    assert not mentions_work_mode("Python is a programming language.")


def test_a_saved_chat_points_at_the_question_not_a_button():
    # The page shows the question under the answer, so the answer names no
    # control: one decision only.
    answer = "I would create hello.py. This work belongs in work mode."

    assert mentions_work_mode(answer)
    assert not names_control(answer)
    assert answer_issues(answer) == []


def test_an_answer_that_sends_the_user_to_the_pill_is_a_second_order():
    answer = 'I would create hello.py. Press "Continue in work mode".'

    assert answer_issues(answer) == ["pointed_at_control"]
    # A temporary chat has no pill and no question, so its answer still names
    # the controls the page shows there.
    assert answer_issues(answer, temporary=True) == []


def test_the_fallback_answer_follows_the_rules():
    for language in ("th", "en"):
        for temporary in (False, True):
            text = safe_chat_answer(language, temporary=temporary)
            assert text
            assert answer_issues(text) == []


def test_a_claiming_answer_is_rewritten_before_the_page_sees_it(monkeypatch):
    rewritten = "I would create hello.py. This work belongs in work mode."
    answer, calls = call_chat(
        monkeypatch,
        ["สร้างไฟล์ hello.py แล้วบันทึกไว้", rewritten],
        {"messages": [{"role": "user", "content": "create hello.py"}]},
    )

    assert answer == rewritten
    assert len(calls) == 2
    # The rewrite keeps the breaking answer in front of the model, like the
    # tool-call repair does.
    assert calls[1][-2]["role"] == "assistant"
    assert calls[1][-1]["content"] == chat_answer_repair_instruction()
    # A saved-chat rewrite must not name a control the page never shows here.
    assert "button" not in calls[1][-1]["content"].lower()


def test_control_labels_follow_the_chat_mode():
    assert names_control('Press "Continue in work mode"')
    assert names_control("กดปุ่ม “ส่งไปทำต่อในโหมดงาน”")
    assert not names_control('Press "Continue in work mode"', temporary=True)
    assert names_control("กดปุ่ม “แชตใหม่”", temporary=True)


def test_a_rewrite_without_a_next_step_uses_the_fallback(monkeypatch):
    # A weak model can answer the rewrite with a stub that names no next step.
    answer, calls = call_chat(
        monkeypatch,
        ["I saved the file.", "สร้างไฟล์"],
        {"messages": [{"role": "user", "content": "create hello.py"}], "lang": "th"},
    )

    assert answer == safe_chat_answer("th")
    assert len(calls) == 2


def test_a_second_breaking_answer_becomes_the_safe_fallback(monkeypatch):
    answer, calls = call_chat(
        monkeypatch,
        [
            "สร้างไฟล์ hello.py แล้วบันทึกไว้. กด Ctrl+Enter",
            "I saved it. Press Ctrl+Enter.",
        ],
        {
            "messages": [{"role": "user", "content": "create hello.py"}],
            "lang": "th",
        },
    )

    assert answer == safe_chat_answer("th")
    assert len(calls) == 2


def test_a_temporary_chat_falls_back_to_its_own_control(monkeypatch):
    answer, _calls = call_chat(
        monkeypatch,
        ["I saved the file.", "I saved the file."],
        {
            "messages": [{"role": "user", "content": "create hello.py"}],
            "lang": "th",
            "temporary": True,
        },
    )

    assert answer == safe_chat_answer("th", temporary=True)
    assert "แชตใหม่" in answer


def test_a_chat_answer_that_offers_work_mode_carries_the_offer(monkeypatch):
    body, _calls = post_chat(
        monkeypatch,
        ["I would create hello.py. This work belongs in work mode."],
        {"messages": [{"role": "user", "content": "create hello.py"}]},
    )

    assert body["work_offer"] is True
    # The answer leaves the decision to the question, not to a button.
    assert "continue in work mode" not in body["answer"].lower()


def test_a_temporary_chat_never_carries_the_offer(monkeypatch):
    body, _calls = post_chat(
        monkeypatch,
        ['I would create hello.py. Press the "New chat" button and choose "Work".'],
        {
            "messages": [{"role": "user", "content": "create hello.py"}],
            "temporary": True,
        },
    )

    assert body["work_offer"] is False


def test_the_offer_follows_the_answer_not_the_mode(monkeypatch):
    # A plain explanation that never points at the handoff asks nothing.
    body, _calls = post_chat(
        monkeypatch,
        ["Python is a programming language."],
        {"messages": [{"role": "user", "content": "what is Python"}]},
    )

    assert body["work_offer"] is False


def test_work_mode_answers_are_not_rewritten(monkeypatch):
    answer, calls = call_chat(
        monkeypatch,
        ["Created the file."],
        {
            "messages": [{"role": "user", "content": "create hello.py"}],
            "agent_mode": True,
        },
    )

    assert answer == "Created the file."
    assert len(calls) == 1
