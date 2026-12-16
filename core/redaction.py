"""Secret and private-key redaction helpers.

Tool output is shown in the chat and written to the log, so anything that looks
like a key, token or PEM block is masked before it leaves the process.
"""

import re
from typing import Any

from core.settings import secret_values


PEM_REDACTED_MARKER = "•••••••• (private key hidden)"
PEM_MARKER_PATTERN = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
# How far before a truncated capture tail to look for an opening BEGIN line.
PEM_LOOKBACK_BYTES = 8192


def pem_state(text: str, inside: bool = False) -> bool:
    """Report whether the text ends inside a private key block."""
    for match in PEM_MARKER_PATTERN.finditer(text):
        inside = match.group(0).startswith("-----BEGIN")
    return inside


def mask_unterminated_pem(text: str, starts_inside: bool = False) -> str:
    """Mask private key blocks, including one cut in half by the read boundary."""
    if not text:
        return text
    ranges: list[tuple[int, int]] = []
    inside = starts_inside
    opened_at = 0
    # A BEGIN can sit further back than the lookback window (or straddle the
    # cut) while its END is in this text: an END seen before any BEGIN means
    # the text from the start belongs to that key block, so mask from the top.
    if not inside:
        first = next(PEM_MARKER_PATTERN.finditer(text), None)
        if first is not None and not first.group(0).startswith("-----BEGIN"):
            inside = True
            opened_at = 0
    for match in PEM_MARKER_PATTERN.finditer(text):
        if match.group(0).startswith("-----BEGIN"):
            if not inside:
                inside = True
                opened_at = match.start()
        elif inside:
            inside = False
            ranges.append((opened_at, match.end()))
    if inside:
        ranges.append((opened_at, len(text)))
    for start, end in reversed(ranges):
        text = text[:start] + PEM_REDACTED_MARKER + text[end:]
    return text


MASKED_VALUE = "••••••••"


# Credentials can also live in a Base URL (https://user:token@host/v1); the
# browser only needs the endpoint, so the userinfo is masked before it is sent.
def mask_url_credentials(value: Any) -> str:
    """Hide the credentials part of a URL, keeping any user name readable."""
    text = str(value or "")
    output: list[str] = []
    cursor = 0
    while cursor < len(text):
        marker = text.find("://", cursor)
        if marker < 1:
            break
        scheme_start = marker - 1
        while scheme_start >= 0 and (
            text[scheme_start].isalnum() or text[scheme_start] in "+.-"
        ):
            scheme_start -= 1
        scheme_start += 1
        if not text[scheme_start:marker] or not text[scheme_start].isalpha():
            cursor = marker + 3
            continue
        output.append(text[cursor : marker + 3])
        end = marker + 3
        while end < len(text) and not text[end].isspace():
            end += 1
        boundaries = [
            index
            for index in (
                text.find("/", marker + 3, end),
                text.find("?", marker + 3, end),
                text.find("#", marker + 3, end),
            )
            if index >= 0
        ]
        authority_end = min(boundaries) if boundaries else end
        authority = text[marker + 3 : authority_end]
        at = authority.rfind("@")
        if at < 0:
            output.append(text[marker + 3 : end])
        else:
            userinfo = authority[:at]
            host = authority[at + 1 :]
            user = userinfo.split(":", 1)[0] if ":" in userinfo else ""
            password = userinfo.split(":", 1)[1] if ":" in userinfo else ""
            replacement = (
                f"{user}:{MASKED_VALUE}@" if user and password else f"{MASKED_VALUE}@"
            )
            output.append(replacement + host + text[authority_end:end])
        cursor = end
    output.append(text[cursor:])
    return "".join(output)


def redact_command_output(text: str, secrets_found: list[str]) -> str:
    """Replace known secrets and any private key block in command output."""
    for secret in secrets_found:
        text = text.replace(secret, "••••••••")
    # mask_unterminated_pem walks the BEGIN/END markers instead of running a
    # DOTALL regex over the whole capture, so large output cannot go quadratic.
    return mask_unterminated_pem(text)


# OpenWeather calls carry the key as `appid=`, and a model that saw such a URL
# can echo it, so the parameter is masked like the other key names.
SECRET_QUERY_PATTERN = re.compile(
    r"([?&](?:key|api[_-]?key|appid|token|access[_-]?token|password)=)[^&\s\"'<>]+",
    re.IGNORECASE,
)


def redact_secrets(text: str, api_key: str | None = None) -> str:
    """Remove API keys and tokens from text before it is returned or logged."""
    value = SECRET_QUERY_PATTERN.sub(r"\1••••••••", str(text))
    # Redact the submitted request's API key if provided
    if api_key:
        value = value.replace(api_key, "••••••••")
    try:
        secrets_found = secret_values()
    except (OSError, ValueError):
        secrets_found = []
    return redact_command_output(value, secrets_found)
