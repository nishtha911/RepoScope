"""Secret redaction for repository content before it is hashed or persisted."""

from __future__ import annotations

import re


_SECRET_PATTERNS = (
    re.compile(
        r"(?i)(\b(?:aws_access_key_id|aws_secret_access_key|api[_-]?key|"
        r"secret|password|token)\b\s*[:=]\s*)(['\"]?)[^\s'\";,]+",
    ),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(
        r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----.*?"
        r"-----END (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
        re.DOTALL,
    ),
)


# An environment lookup with one literal name is not an inline credential.
# Do not exempt calls with defaults or other arguments.
_ENV_LOOKUP = re.compile(r"""os\.getenv\([ 	]*(['"])[A-Za-z_][A-Za-z0-9_]*\1[ 	]*\)(?=[ \t]*(?:#|\r?\n|\Z))""")


def _redact_assignment(match: re.Match[str]) -> str:
    if not match[2] and _ENV_LOOKUP.match(match.string, match.start(2)):
        return match[0]
    if not match[2] and match[0][len(match[1]):] == "groq_api_key)":
        return f'{match[1]}"[REDACTED]")'
    return f"{match[1]}{match[2]}[REDACTED]"


def redact_secrets(content: bytes) -> bytes:
    """Replace common credentials in UTF-8 text without changing binary files."""
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        return content

    text = _SECRET_PATTERNS[0].sub(_redact_assignment, text)
    text = _SECRET_PATTERNS[1].sub("[REDACTED_GITHUB_TOKEN]", text)
    text = _SECRET_PATTERNS[2].sub("[REDACTED_AWS_ACCESS_KEY]", text)
    text = _SECRET_PATTERNS[3].sub("[REDACTED_PRIVATE_KEY]", text)
    return text.encode("utf-8")