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

from core.connectors import CONNECTOR_CATALOG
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
# Telling the user to press something is an order. A saved-chat answer that both
# orders a press and names the handoff duplicates the question under it.
_PRESSES = re.compile(r"\bpress\b|\bclick\b|กด|คลิก", re.IGNORECASE)
_INVENTED_SHORTCUT = re.compile(
    r"\b(?:Ctrl|Cmd|Alt|Option|Shift|⌘)\b"
    r"|\b(?:press|hit|กด)\s+Enter\b"
    r"|\bEnter key\b|คีย์ลัด|keyboard shortcut",
    re.IGNORECASE,
)


def chat_answer_repair_instruction(*, temporary: bool = False) -> str:
    """Return the rewrite request for the rules of the chat mode in use.

    A saved chat has a question under the answer that decides the mode, so its
    rewrite must not name a control. A temporary chat has no such question, so
    its rewrite names the two controls the page shows there.
    """
    if temporary:
        next_step = (
            'the second tells the user to press the "New chat" button in the sidebar '
            'and choose the "Work" option'
        )
    else:
        next_step = (
            "the second says the work has to continue in work mode and leaves the "
            "decision to the question under the answer"
        )
    return (
        "Your last reply broke the chat-mode rules: it either said the work was done, "
        "created, saved or written, it named a keyboard shortcut that the page does "
        "not offer, or it left out where the work continues. Nothing runs in chat "
        "mode. Rewrite the answer as two short "
        'sentences: the first starts with "I would" and says what you would do, '
        f"{next_step}. Add nothing else, and write it in the language the user wrote in."
    )


# A temporary chat has no question under the answer, so its rewrite must name
# the two controls the page shows there: the model otherwise answers with a
# stub such as "สร้างไฟล์" that tells the user nothing to do next.
_TEMPORARY_CONTROLS = ("new chat", "แชตใหม่")


def names_temporary_controls(text: str) -> bool:
    """Return whether a text names a control a temporary chat shows."""
    lowered = (text or "").lower()
    return any(label in lowered for label in _TEMPORARY_CONTROLS)


# Models write the destination in several ways, including the Thai spelling
# "โหมดทำงาน" seen on the deployed host: every variant must open the question.
_WORK_MODE_MENTION = re.compile(
    r"work[\s-]*mode"
    r"|โหมด\s*(?:การ)?\s*งาน"
    r"|โหมด\s*(?:การ)?\s*ทำงาน"
    r"|ทำงานต่อ"
    r"|ส่งไปทำต่อ"
    r"|(?:continue|switch|move)\s+(?:on\s+)?(?:in|to)\s+work",
    re.IGNORECASE,
)


def mentions_work_mode(text: str) -> bool:
    """Return whether a chat answer says the work belongs in work mode.

    A saved chat says that instead of naming a control, because the page shows
    the question under the answer and that question is the only decision.
    """
    return bool(_WORK_MODE_MENTION.search(text or ""))


# A turn that asks for work has to end with the next step, but a question about
# a topic does not: "วิธีสร้าง list ใน Python" is an explanation, and forcing a
# work plan on it would hide the answer behind the question. The verbs below are
# the ones a request uses; the how-question forms are excluded first.
_WORK_VERBS = re.compile(
    r"\b(?:create|make|build|write|edit|change|add|remove|delete|rename|move|"
    r"fix|refactor|install|run|execute|update|deploy|generate|implement|"
    r"convert|extract|organize|sort)\b"
    r"|สร้าง|เขียน|แก้|เพิ่ม|ลบ|ย้าย|เปลี่ยนชื่อ|ติดตั้ง|รัน|เรียกใช้|อัปเดต|ปรับปรุง"
    r"|ทำให้|ดำเนินการ",
    re.IGNORECASE,
)
_HOW_QUESTION = re.compile(
    r"ยังไง|อย่างไร|ยังงัย|คืออะไร|หมายถึง|อธิบาย|ทำไม|สอน|ตัวอย่าง"
    r"|\bhow (?:do|does|to|can|should|would)\b|\bwhat (?:is|are|does)\b"
    r"|\bwhy\b|\bexplain\b|\bexamples?\b",
    re.IGNORECASE,
)


# The user can turn the work down after the offer: "keep chatting", "not now",
# "ไม่ต้องสร้าง". Such a message mentions a work verb but asks for no work, so it
# must not force a work-mode next step back into the answer.
_WORK_DECLINE = re.compile(
    r"\b(?:keep|continue|stay)\s+(?:chatting|in\s+chat|the\s+chat)\b"
    r"|\bchat\s+mode\s+is\s+fine\b"
    r"|\b(?:not\s+now|never\s+mind|no\s+need)\b"
    r"|\b(?:don't|do\s+not)\s+(?:do\s+(?:the\s+)?work|do\s+anything|run\s+anything|touch\s+anything)\b"
    r"|คุยต่อ|แชทต่อ|คุยในแชท|คุยกันต่อ"
    r"|ไม่ต้อง(?:ทำงาน|สร้าง|ทำ|เขียน|แก้|รัน|ดำเนินการ)"
    r"|ไม่เอา(?:งาน|โหมดงาน)?|ไม่เป็นไร|ยกเลิกงาน",
    re.IGNORECASE,
)


# A request to reach a saved outside service is work too: only work mode has
# the connector token, so plain chat has to point at the handoff instead of
# answering "I cannot reach Slack". A service name alone is not enough
# ("what is Slack" is a question), so an access verb must be present as well.
# The service names come from the connector catalog, so a connector added in
# core/connectors.py is covered here without a second list. A label that is
# also an ordinary English word ("a linear access pattern") is matched by its
# capital letter only, so it is listed apart from the case-insensitive names.
_CAPITALIZED_LABELS = {"Linear"}
# A Thai access verb is unambiguous next to a name that is also an English word.
_THAI_ACCESS = re.compile(
    r"เข้าถึง|เชื่อมต่อ|ส่งข้อความ|ส่งเมล|ส่งอีเมล|อ่านข้อความ|ดึงข้อมูล|ดึงข้อความ"
)
_LINEAR_ANY = re.compile(r"\blinear\b", re.IGNORECASE)


def _label_pattern(labels: list[str]) -> str:
    """Return one whole-word alternative for each service label."""
    # Longest first, so "Google Workspace" wins over a shorter prefix.
    names = sorted(labels, key=len, reverse=True)
    return "|".join(
        r"\b" + r"\s+".join(re.escape(part) for part in name.split()) + r"\b"
        for name in names
    )


# Labels and aliases come from the connector catalog, so one entry there is
# enough for both the settings page and this guard.
_SERVICE_NAMES = [
    name
    for spec in CONNECTOR_CATALOG
    for name in (spec.label, *spec.aliases)
]
_EXTERNAL_SERVICE = re.compile(
    _label_pattern([
        name for name in _SERVICE_NAMES if name not in _CAPITALIZED_LABELS
    ])
    + r"|\bconnectors?\b|ตัวเชื่อม",
    re.IGNORECASE,
)
_EXACT_SERVICE = re.compile(
    _label_pattern([
        name for name in _SERVICE_NAMES if name in _CAPITALIZED_LABELS
    ])
    or r"(?!)"
)
# Only an action the AI would need a token for counts. "read" and "access" also
# appear in questions ("I read a post about GitHub", "a GitHub access token"),
# so each is narrowed: no access tokens or keys, and reading only as a request
# to the AI.
_SERVICE_ACCESS = re.compile(
    r"เข้าถึง|เชื่อมต่อ|ส่งข้อความ|ส่งเมล|ส่งอีเมล|อ่านข้อความ|ดึงข้อมูล|ดึงข้อความ"
    r"|\baccess\b(?!\s+(?:token|tokens|key|keys|level|levels|rights|permissions?))"
    r"|\bconnect\b|\breach\b|\bsend\b|\bfetch\b"
    r"|\b(?:can|could|would)\s+you\s+(?:please\s+)?(?:read|post|search)\b",
    re.IGNORECASE,
)
# A how, why or where question about a service is an explanation, not work:
# "วิธีเชื่อมต่อ Slack" and "Slack ส่งข้อความไม่ได้ เกิดจากอะไร" must keep
# their answer. The shared how-question list is not enough here because it has
# no Thai "วิธี" and no "เกิดจาก".
_SERVICE_QUESTION = re.compile(
    r"วิธี|ขั้นตอน|อย่างไร|ยังไง|ทำไม|เกิดจาก|แนะนำ"
    r"|\bhow\b|\bwhy\b|\bwhat\b|\bwhere\b|\bwhich\b|\bexplain\b|\brecommend\b",
    re.IGNORECASE,
)


def reaches_service(text: str) -> bool:
    """Return whether a message asks to reach a saved outside service."""
    text = text or ""
    if _SERVICE_QUESTION.search(text):
        return False
    if not _SERVICE_ACCESS.search(text):
        return False
    if _EXTERNAL_SERVICE.search(text) or _EXACT_SERVICE.search(text):
        return True
    # "linear" is also an English word, so a Thai request is needed to accept
    # it in lower case; an English request must spell the service name.
    return bool(_THAI_ACCESS.search(text) and _LINEAR_ANY.search(text))


def declines_work(text: str) -> bool:
    """Return whether the user turned the offered work down."""
    return bool(_WORK_DECLINE.search(text or ""))


def requests_work(text: str) -> bool:
    """Return whether a user message asks for work rather than an explanation."""
    text = text or ""
    if not text.strip() or _HOW_QUESTION.search(text) or declines_work(text):
        return False
    return bool(_WORK_VERBS.search(text) or reaches_service(text))


def has_next_step(text: str, *, temporary: bool = False) -> bool:
    """Return whether an answer says where the work can continue.

    A saved chat points at the question under the answer; a temporary chat
    names the controls it still shows.
    """
    if temporary:
        return names_temporary_controls(text)
    return mentions_work_mode(text)


def answer_issues(text: str, *, temporary: bool = False) -> list[str]:
    """Return the chat-mode rules a finished answer breaks, in a stable order."""
    issues = []
    if _COMPLETION_CLAIM.search(text or ""):
        issues.append("completion_claim")
    if _INVENTED_SHORTCUT.search(text or ""):
        issues.append("invented_shortcut")
    # A missing next step is not checked here: only the caller knows the user's
    # message, so routes/index.py adds "missing_next_step" itself.
    # A saved chat decides through the question under the answer, so an answer
    # that presses the user toward work mode gives a second, competing order.
    if not temporary and _PRESSES.search(text or "") and mentions_work_mode(text):
        issues.append("pointed_at_control")
    return issues


def safe_chat_answer(language: str, *, temporary: bool = False) -> str:
    """Return the localized answer used when the model cannot follow the rules.

    The text never claims work and names only what the page offers, so it passes
    ``answer_issues`` in both modes.
    """
    key = "chat_answer_guard_temporary" if temporary else "chat_answer_guard"
    return status_message(language, key)
