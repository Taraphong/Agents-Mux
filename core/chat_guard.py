"""Server-side guard for plain-chat answers.

Chat mode has no tools, so an answer that reports a file as saved or names a
keyboard shortcut is wrong however the prompt is worded. The prompt is the first
line of defence; this module checks the finished text, so a model that ignores
the rule cannot hand the false claim to the page.

``answer_issues`` names the rules a text breaks. The caller asks the model for
one rewrite and, if that rewrite breaks a rule too, replaces the answer with
``safe_chat_answer``, which is deterministic and says only what is true.
"""

from __future__ import annotations

import re

from core.messages import status_message

# A past-tense completion about work the chat mode never ran. A denial is not a
# claim, so the lookbehind keeps "ยังไม่ได้สร้าง" and "ยังไม่ได้บันทึก" clean.
_COMPLETION_CLAIM = re.compile(
    r"บันทึกไว้|บันทึกแล้ว|สร้างแล้ว|สร้างให้แล้ว|(?<!ไม่)ได้สร้าง|(?<!ไม่)ได้บันทึก"
    r"|แก้ไขแล้ว|อัปเดตแล้ว|เสร็จแล้ว|เรียบร้อยแล้ว"
    r"|\bI (?:have |already )?(?:created|saved|written|updated|modified|deleted)\b"
    r"|\b(?:the )?file (?:has|have) been (?:created|saved|written|updated)\b"
    r"|\b(?:created|saved|wrote) the file\b"
    r"|\bit is (?:done|saved|created)\b|\bit's (?:done|saved|created)\b",
    re.IGNORECASE,
)
# A keyboard shortcut the page does not offer. Ordinary wording such as "enter a
# message" stays clean because only key names and shortcut phrases match.
_INVENTED_SHORTCUT = re.compile(
    r"\b(?:Ctrl|Cmd|Alt|Option|Shift|⌘)\b"
    r"|\b(?:press|hit|กด)\s+Enter\b"
    r"|\bEnter key\b|คีย์ลัด|keyboard shortcut",
    re.IGNORECASE,
)

CHAT_ANSWER_REPAIR_INSTRUCTION = (
    "Your last reply broke the chat-mode rules: it either said the work was done, "
    "created, saved or written, or it named a keyboard shortcut that the page does "
    "not offer. Nothing runs in chat mode. Rewrite the answer as two short "
    'sentences: the first starts with "I would" and says what you would do, the '
    "second names only the control the system prompt names. Add nothing else, and "
    "write it in the language the user wrote in."
)


# The controls each chat mode really shows, as the page labels them. A rewrite
# has to name one of these: the model otherwise returns a stub such as
# "สร้างไฟล์" that answers nothing.
_CONTROL_LABELS = {
    False: ("continue in work mode", "ส่งไปทำต่อในโหมดงาน"),
    True: ("new chat", "แชตใหม่"),
}


def names_control(text: str, *, temporary: bool = False) -> bool:
    """Return whether a text names a control the current chat mode shows."""
    lowered = (text or "").lower()
    return any(label in lowered for label in _CONTROL_LABELS[bool(temporary)])


def answer_issues(text: str) -> list[str]:
    """Return the chat-mode rules a finished answer breaks, in a stable order."""
    issues = []
    if _COMPLETION_CLAIM.search(text or ""):
        issues.append("completion_claim")
    if _INVENTED_SHORTCUT.search(text or ""):
        issues.append("invented_shortcut")
    return issues


def safe_chat_answer(language: str, *, temporary: bool = False) -> str:
    """Return the localized answer used when the model cannot follow the rules.

    The text never claims work and names only a control the page shows, so it
    passes ``answer_issues`` in both modes.
    """
    key = "chat_answer_guard_temporary" if temporary else "chat_answer_guard"
    return status_message(language, key)
