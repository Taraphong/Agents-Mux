"""Tests for the server-side chat answer guard.

The prompt asks the model not to claim finished work or invent a shortcut; these
tests cover the check that runs on the finished answer, so a model that ignores
the prompt cannot pass a false claim to the page.
"""

import app as app_module

from core.chat_guard import (
    answer_issues,
    chat_answer_repair_instruction,
    declines_work,
    has_next_step,
    mentions_work_mode,
    names_temporary_controls,
    requests_work,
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


def test_the_work_mode_wording_survives_real_spellings():
    # The deployed host produced "โหมดทำงาน"; the other shapes are what a model
    # writes when it drops or adds a word.
    for text in (
        "คุณจะสร้างไฟล์นั้นในโหมดทำงาน",
        "คุณต้องทำงานในโหมดงานต่อไป",
        "งานนี้อยู่ในโหมดการทำงาน",
        "งานนี้ต้องทำต่อที่โหมด งาน",
        "This work belongs in work mode.",
        "This belongs in Work mode.",
        "This belongs in work-mode.",
        "Please continue in work mode.",
        "Move to work mode to finish it.",
    ):
        assert mentions_work_mode(text), text
    for text in (
        "Python is a programming language.",
        "โหมดแชทตอบได้แต่ไม่ทำงาน",
        "ไฟล์นี้ทำงานได้",
    ):
        assert not mentions_work_mode(text), text


def test_a_saved_chat_points_at_the_question_not_a_button():
    # The page shows the question under the answer, so the answer names no
    # control: one decision only.
    answer = "I would create hello.py. This work belongs in work mode."

    assert mentions_work_mode(answer)
    # No control label from either mode leaks into a saved-chat answer.
    assert "continue in work mode" not in answer.lower()
    assert not names_temporary_controls(answer)
    assert answer_issues(answer) == []


def test_an_answer_that_orders_the_handoff_press_is_a_second_order():
    answer = 'I would create hello.py. Press "Continue in work mode".'

    assert answer_issues(answer) == ["pointed_at_control"]
    # A temporary chat has no handoff and no question, so its answer still names
    # the controls the page shows there.
    assert answer_issues(answer, temporary=True) == []


def test_the_fallback_answer_fits_a_build_request_and_a_service_request():
    # The fixed answer must not claim that a file was made: the turn may have
    # asked to reach Slack instead, where nothing is created or saved either.
    for language in ("th", "en"):
        text = safe_chat_answer(language)
        assert "created" not in text.lower()
        assert "saved" not in text.lower()
        assert "สร้าง" not in text
        assert "บันทึก" not in text
        assert mentions_work_mode(text)
        assert answer_issues(text) == []


def test_a_service_question_that_breaks_the_rules_twice_uses_the_fallback(monkeypatch):
    # The model answered "I cannot access Slack" twice, so the page showed the
    # fixed answer, and the question under it was the only way forward.
    body, calls = post_chat(
        monkeypatch,
        ["ฉันไม่สามารถเข้าถึง Slack ได้", "ฉันไม่สามารถเข้าถึง Slack ได้"],
        {"messages": [{"role": "user", "content": "เข้าถึง slack ได้ไหม"}], "lang": "th"},
    )

    assert body["answer"] == safe_chat_answer("th")
    assert body["work_offer"] is True
    assert len(calls) == 2


def test_the_fallback_answer_follows_its_own_mode_rules():
    # A temporary fallback names New chat, which is right there and a competing
    # order only in a saved chat, where the question decides.
    for language in ("th", "en"):
        for temporary in (False, True):
            text = safe_chat_answer(language, temporary=temporary)
            assert text
            assert answer_issues(text, temporary=temporary) == []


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


def test_only_a_temporary_chat_has_controls_to_name():
    assert names_temporary_controls("กดปุ่ม “แชตใหม่”")
    assert names_temporary_controls('Press the "New chat" button')
    assert not names_temporary_controls('Press "Continue in work mode"')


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


def test_a_thai_work_mode_wording_still_carries_the_offer(monkeypatch):
    # The live host answered with "โหมดทำงาน", which the first pattern missed.
    body, _calls = post_chat(
        monkeypatch,
        ["ฉันจะสร้างไฟล์ hello.py. งานนี้ต้องทำต่อในโหมดทำงาน"],
        {"messages": [{"role": "user", "content": "สร้าง hello.py"}], "lang": "th"},
    )

    assert body["work_offer"] is True
    assert "Continue in work mode" not in body["answer"]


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


def test_a_work_request_is_told_apart_from_a_question():
    for text in (
        "create hello.py that prints hi",
        "ช่วยสร้างไฟล์ hello.py พิมพ์ hi",
        "แก้บั๊กใน settings.py ให้หน่อย",
        "install requests and run the tests",
    ):
        assert requests_work(text), text
    # A how-question asks for an explanation, so it must keep it.
    for text in (
        "what is Python",
        "Python คืออะไร",
        "วิธีสร้าง list ใน Python ทำยังไง",
        "อธิบายการทำงานของ guard ให้หน่อย",
        "why does this test fail",
    ):
        assert not requests_work(text), text


def test_a_request_to_reach_a_saved_service_is_work():
    # Plain chat has no connector token, so reaching Slack has to point at the
    # handoff instead of answering "I cannot reach Slack".
    for text in (
        "เข้าถึง slack ได้ไหม",
        "เชื่อมต่อ GitHub ให้หน่อย",
        "ส่งข้อความใน slack",
        "can you access Slack",
        "can you read my Slack messages",
        "fetch my Notion pages",
        "Linear เข้าถึงได้ไหม",
        # A Thai request is clear even when the name is lower case, and the
        # Google aliases share the Google Workspace token.
        "linear เข้าถึงได้ไหม",
        "อ่านข้อความใน Gmail ให้หน่อย",
        "ดึงข้อมูลจาก Google Drive",
    ):
        assert requests_work(text), text
    # A question about a service is an explanation, not work.
    for text in (
        "Slack คืออะไร",
        "what is Slack",
        "how do I use Slack",
        # The service name plus a common word is not a request: these were
        # rewritten into a work offer before the patterns were narrowed.
        "I read a post about GitHub Actions",
        "where can I find a GitHub access token",
        "วิธีเชื่อมต่อ Slack กับ Notion",
        "Slack ส่งข้อความไม่ได้ เกิดจากอะไร",
        "a linear access pattern for the cache",
    ):
        assert not requests_work(text), text


def test_every_catalog_connector_counts_without_a_second_list():
    # The names come from CONNECTOR_CATALOG, so a connector added there is
    # covered here too.
    from core.connectors import CONNECTOR_CATALOG

    for spec in CONNECTOR_CATALOG:
        for name in (spec.label, *spec.aliases):
            assert requests_work(f"เข้าถึง {name} ได้ไหม"), name


def test_a_service_question_without_a_handoff_is_rewritten(monkeypatch):
    # The live host answered "ฉันไม่สามารถเข้าถึง Slack ได้" and showed no
    # work-mode question under it.
    rewritten = "ฉันจะใช้ Slack ในโหมดงาน. งานนี้ต้องทำต่อในโหมดงาน"
    body, calls = post_chat(
        monkeypatch,
        ["ฉันไม่สามารถเข้าถึง Slack ได้ หากต้องการความช่วยเหลืออื่น ๆ โปรดบอก", rewritten],
        {"messages": [{"role": "user", "content": "เข้าถึง slack ได้ไหม"}], "lang": "th"},
    )

    assert body["answer"] == rewritten
    assert body["work_offer"] is True
    assert len(calls) == 2


def test_a_declined_offer_is_not_a_work_request():
    for text in (
        "คุยต่อในโหมดแชท",
        "ไม่ต้องสร้างก็ได้",
        "keep chatting",
        "not now, never mind",
        "don't do the work, just explain",
    ):
        assert declines_work(text), text
        assert not requests_work(text), text
    # A real request still asks for work.
    assert not declines_work("สร้าง hello.py")
    assert requests_work("สร้าง hello.py")


def test_declining_the_offer_keeps_chatting_without_a_new_offer(monkeypatch):
    body, calls = post_chat(
        monkeypatch,
        ["This work belongs in work mode."],
        {
            "messages": [
                {"role": "user", "content": "create hello.py"},
                {
                    "role": "assistant",
                    "content": "I would create hello.py. This work belongs in work mode.",
                },
                {"role": "user", "content": "keep chatting, explain the topic"},
            ]
        },
    )

    # The user turned the offer down, so the same work-mode sentence must not
    # bring the question back: the chat continues as a normal conversation and
    # the answer is kept instead of being repaired into another offer.
    assert body["work_offer"] is False
    assert body["answer"] == "This work belongs in work mode."
    assert len(calls) == 1


def test_an_answer_that_names_no_next_step_is_rewritten(monkeypatch):
    # The first answer accepts the task but sends the user off to do it alone,
    # so the page would show no question under it.
    rewritten = "ฉันจะสร้างไฟล์ hello.py. งานนี้ต้องทำต่อในโหมดงาน"
    body, calls = post_chat(
        monkeypatch,
        [
            "ฉันจะสร้างไฟล์ hello.py ที่มี print('hi')   คุณต้องบันทึกไฟล์นี้ในเครื่องของคุณ",
            rewritten,
        ],
        {
            "messages": [{"role": "user", "content": "สร้างไฟล์ hello.py ให้หน่อย"}],
            "lang": "th",
        },
    )

    assert body["answer"] == rewritten
    assert body["work_offer"] is True
    assert len(calls) == 2


def test_a_topic_question_keeps_its_explanation(monkeypatch):
    explanation = "Python is a programming language."
    body, calls = post_chat(
        monkeypatch,
        [explanation],
        {"messages": [{"role": "user", "content": "what is Python"}]},
    )

    assert body["answer"] == explanation
    assert body["work_offer"] is False
    # No repair request: a topic question is not a work turn.
    assert len(calls) == 1


def test_a_temporary_work_request_names_its_controls(monkeypatch):
    rewritten = 'ฉันจะสร้างไฟล์ hello.py. กดปุ่ม "New chat" แล้วเลือก "Work"'
    answer, calls = call_chat(
        monkeypatch,
        ["ฉันจะสร้างไฟล์ hello.py", rewritten],
        {
            "messages": [{"role": "user", "content": "สร้างไฟล์ hello.py"}],
            "lang": "th",
            "temporary": True,
        },
    )

    assert answer == rewritten
    assert names_temporary_controls(answer)
    assert has_next_step(answer, temporary=True)
    assert len(calls) == 2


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
