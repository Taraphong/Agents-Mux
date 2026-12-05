"""Server-Sent Events parsing shared by the streamed provider calls.

Every provider streams the same way at the wire level: ``event:``/``data:``
lines grouped by a blank line. The provider modules turn those events back into
the non-streaming response shape they already parse, so the rest of the app
does not need to know the answer arrived in pieces.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any


def is_event_stream(response: Any) -> bool:
    """Whether a response carries SSE, not the plain JSON a proxy may send."""
    headers = getattr(response, "headers", None) or {}
    content_type = str(headers.get("Content-Type") or "").lower()
    return "text/event-stream" in content_type


def event_stream_text(response: Any) -> str:
    """Decode an SSE body as UTF-8.

    ``requests`` falls back to ISO-8859-1 for a ``text/event-stream`` body with
    no charset, which would mangle any Thai (or other non-Latin) answer.
    """
    content = getattr(response, "content", b"")
    if isinstance(content, bytes):
        return content.decode("utf-8", "replace")
    return str(content)


def iter_sse(body: str) -> Iterator[tuple[str, str]]:
    """Yield ``(event, data)`` for each server-sent event in a body."""
    event = ""
    data: list[str] = []
    for line in body.splitlines():
        if not line:
            if data:
                yield event or "message", "\n".join(data)
                event, data = "", []
            continue
        if line.startswith(":"):
            # Comment/keep-alive line.
            continue
        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            event = value
        elif field == "data":
            data.append(value)
    if data:
        yield event or "message", "\n".join(data)
