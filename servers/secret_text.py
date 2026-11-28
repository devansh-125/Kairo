"""What counts as a secret inside ordinary text: API keys, private keys, tokens, passwords.

Layer 1 (plain functions). One list of patterns, used everywhere content leaves the laptop
for the brain, which runs in the cloud: read_file hides secrets in text (D-20), and
view_image covers the same secrets in pictures (D-29).
Tests: F-RD-07 and F-IMG-05 to F-IMG-08 in TEST_CASES.md.
"""

import re

HIDDEN = "[secret hidden by Kairo]"
SECRET_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.DOTALL),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),                  # OpenAI and Anthropic keys (sk-..., sk-ant-...)
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                     # AWS access keys
    re.compile(r"\bAIza[0-9A-Za-z_-]{35}"),                  # Google keys (Gemini, Maps...)
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})"),  # GitHub tokens
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),           # Slack tokens
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),  # login tokens (JWT)
]
# "password = hunter2", "API_KEY: abc123", "\"secret\": \"x\"": keep the name, hide the value.
SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(password|passwd|secret|client_secret|api[_-]?key|access[_-]?token|auth[_-]?token)"
    r"([\"']?[ \t]*[:=][ \t]*)"
    r"(\"[^\"\n]+\"|'[^'\n]+'|[^\s,;\"']+)"
)


def hide_secrets(text: str) -> tuple[str, int]:
    """Replace API keys, private keys, tokens and passwords with HIDDEN. Returns (text, how many)."""
    text, hidden = SECRET_ASSIGNMENT.subn(lambda match: match.group(1) + match.group(2) + HIDDEN, text)
    for pattern in SECRET_PATTERNS:
        text, count = pattern.subn(HIDDEN, text)
        hidden += count
    return text, hidden


def secret_spans(text: str) -> list[tuple[int, int]]:
    """Where the secrets are: (start, end) character positions of every part hide_secrets() would hide.

    For "password = hunter2" only the value counts, so the name stays readable.
    """
    spans = [match.span(3) for match in SECRET_ASSIGNMENT.finditer(text)]
    for pattern in SECRET_PATTERNS:
        spans += [match.span() for match in pattern.finditer(text)]
    return spans
