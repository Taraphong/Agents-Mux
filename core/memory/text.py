"""Text normalisation, local embeddings and de-duplication helpers.

Everything here runs on the machine: the embedding is a deterministic hashing
vector, so de-duplication and clustering never call the network and the same
text always produces the same vector.
"""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from collections import Counter
from typing import Any, Iterable

from core.redaction import redact_secrets

from .config import EMBED_DIM, MAX_MESSAGE_CHARS

# Words that carry no topic on their own. Both languages are listed because the
# conversation itself may be Thai, English or a mix of the two.
STOPWORDS = {
    "the",
    "and",
    "for",
    "are",
    "but",
    "not",
    "you",
    "your",
    "our",
    "with",
    "this",
    "that",
    "these",
    "those",
    "from",
    "have",
    "has",
    "had",
    "was",
    "were",
    "will",
    "would",
    "can",
    "could",
    "should",
    "about",
    "into",
    "than",
    "then",
    "there",
    "here",
    "what",
    "when",
    "where",
    "which",
    "who",
    "how",
    "all",
    "any",
    "one",
    "two",
    "get",
    "got",
    "use",
    "used",
    "using",
    "just",
    "also",
    "very",
    "more",
    "most",
    "some",
    "such",
    "only",
    "like",
    "make",
    "made",
    "need",
    "want",
    "please",
    "thank",
    "thanks",
    "ok",
    "okay",
    "yes",
    "และ",
    "หรือ",
    "ที่",
    "ใน",
    "ของ",
    "ให้",
    "ได้",
    "ไป",
    "มา",
    "กับ",
    "ก็",
    "จะ",
    "ไม่",
    "เป็น",
    "มี",
    "ทำ",
    "ใช้",
    "ครับ",
    "ค่ะ",
    "นะ",
    "น่ะ",
    "ว่า",
    "แล้ว",
    "ยัง",
    "ต้อง",
    "อยาก",
    "ช่วย",
    "อัน",
    "นี้",
    "นั้น",
    "จาก",
    "แต่",
}

_SLASH_RE = re.compile(r"^/[a-zก-๙][\w-]*(?:\s|$)", re.IGNORECASE)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_TOKEN_RE = re.compile(r"[0-9A-Za-z_]+|[\u0e00-\u0e7f]+")
_THAI_RE = re.compile(r"^[\u0e00-\u0e7f]+$")

# Shapes that are almost certainly a credential even when the key is not one
# this installation knows about (a key pasted from another project, a token in
# a screenshot). Memory is long-lived, so it is better to lose the string.
_SECRET_SHAPES = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|github_pat)_[A-Za-z0-9_]{16,}"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{12,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._-]{20,}"),
    re.compile(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
        re.DOTALL,
    ),
)


def _redact(text: str) -> str:
    """Strip credentials before text is stored, indexed or summarised."""
    value = str(text or "")
    try:
        value = redact_secrets(value)
    except Exception:
        pass
    for pattern in _SECRET_SHAPES:
        value = pattern.sub("[redacted]", value)
    return value


def normalize_text(text: str) -> str:
    """Normalise text for storage and display, keeping URLs intact."""
    # NFC, never NFKC: compatibility normalisation splits Thai SARA AM into
    # NIKHAHIT + SARA AA, which corrupts every Thai sentence it touches.
    value = unicodedata.normalize("NFC", str(text or ""))
    value = value.replace("\u200b", "").replace("\ufeff", "")
    value = re.sub(r"\[\d{1,2}:\d{2}(?::\d{2})?\]", " ", value)
    value = re.sub(r"[ \t]+", " ", value)
    value = re.sub(r"\n{3,}", "\n\n", value)
    return value.strip()[:MAX_MESSAGE_CHARS]


def compare_text(text: str) -> str:
    """Normalise text for hashing and embeddings.

    A timestamp or a run of spaces makes two otherwise identical notes look
    different, so those are collapsed. Links stay in the comparison: two notes
    with the same prose but a different link target are not the same memory.
    """
    return re.sub(r"\s+", " ", normalize_text(text)).strip()[:MAX_MESSAGE_CHARS]


def _link_targets(text: str) -> frozenset[str]:
    """The distinct link targets in one message, compared case-insensitively."""
    return frozenset(
        match.group(0).lower().rstrip(".,;:)]}")
        for match in _URL_RE.finditer(str(text or ""))
    )


def message_text(message: Any) -> str:
    """Flatten a stored chat message (text or multimodal parts) to plain text."""
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    if isinstance(content, dict):
        text = content.get("text")
        return text if isinstance(text, str) else ""
    return ""


def _hash(text: str) -> str:
    """Stable content hash used to collapse repeated messages."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _tokens(text: str) -> list[str]:
    """Split text into comparable tokens, expanding Thai runs into n-grams."""
    tokens: list[str] = []
    for match in _TOKEN_RE.finditer(compare_text(text).lower()):
        token = match.group(0)
        if _THAI_RE.match(token):
            if len(token) <= 3:
                tokens.append(token)
            else:
                tokens.extend(token[i : i + 3] for i in range(0, len(token) - 2))
        elif len(token) > 2 and token not in STOPWORDS:
            tokens.append(token)
    return tokens


def embed(text: str) -> list[float]:
    """Build a deterministic local embedding with the hashing trick.

    This is intentionally dependency-free: it runs on a phone, never calls the
    network and always returns the same vector for the same text, which is all
    the de-duplication and clustering steps need. It is a lexical embedding,
    not a semantic one - that trade-off is what keeps the feature 100% local.
    """
    vector = [0.0] * EMBED_DIM
    counts = Counter(_tokens(text))
    for token, count in counts.items():
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "little")
        index = value % EMBED_DIM
        sign = 1.0 if (value >> 9) & 1 else -1.0
        vector[index] += sign * (1.0 + math.log(count))
    norm = math.sqrt(sum(item * item for item in vector))
    if norm:
        return [item / norm for item in vector]
    return vector


def cosine(left: Iterable[float], right: Iterable[float]) -> float:
    """Cosine similarity of two already-normalised vectors."""
    a = list(left)
    b = list(right)
    if not a or not b or len(a) != len(b):
        return 0.0
    return max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b))))


def keywords(text: str, limit: int = 6) -> list[str]:
    """Return the most repeated meaningful tokens of a text."""
    counts = Counter(token for token in _tokens(text) if len(token) > 2)
    return [token for token, _count in counts.most_common(limit)]
