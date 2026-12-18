"""Finds secret-looking strings by pattern. Reports where they are, never what they are.

`SecretFinding` has no field for the matched text, and nothing in this module logs it, so
the value cannot leak into the database, the API or the logs. Patterns are limited to formats
with a distinctive prefix, plus assignments of literals to names like `password`; it is a
quick screen, not a replacement for a dedicated scanner.
"""

import re

from app.schemas.analysis import SecretFinding

MAX_LINE_LENGTH = 2000
MAX_FINDINGS_PER_FILE = 20

# type -> pattern. The distinctive formats come first and win over the generic rule.
SPECIFIC_PATTERNS: dict[str, re.Pattern[str]] = {
    "aws_access_key": re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA)[A-Z2-7]{16}\b"),
    "github_token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{50,}\b"),
    "slack_token": re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b"),
    "stripe_key": re.compile(r"\b[sr]k_live_[A-Za-z0-9]{20,}\b"),
    "google_api_key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "sendgrid_key": re.compile(r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}\b"),
    "npm_token": re.compile(r"\bnpm_[A-Za-z0-9]{36}\b"),
    "private_key": re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY(?: BLOCK)?-----"),
}

# `password = "hunter2hunter2"`, `"api_key": "..."`, `DB_PASSWORD='...'`. There is deliberately no
# leading `[\w.-]*`: with it, a long line of letters makes the search quadratic, and a hostile
# repository could stall ingestion. The suffix after the keyword is capped for the same reason.
_GENERIC = re.compile(
    r"""(?ix)
    (?:password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token|private[_-]?key)
    [\w.-]{0,40}["']?\s*[:=]\s*["']([^"'\s]{8,})["']
    """
)
_PLACEHOLDER_WORDS = (
    "example",
    "sample",
    "placeholder",
    "changeme",
    "change_me",
    "change-me",
    "your",
    "dummy",
    "fake",
    "redacted",
    "xxxx",
    "todo",
    "insert",
    "replace",
    "secret_here",
    "password_here",
)
_PLACEHOLDER_SHAPE = re.compile(r"^[x*#.\-_<>{}$%\[\]()]+$|^(\$\{|\{\{|<|\$\(|%\()", re.IGNORECASE)


def _is_placeholder(value: str) -> bool:
    lowered = value.lower()
    return bool(_PLACEHOLDER_SHAPE.match(value)) or any(w in lowered for w in _PLACEHOLDER_WORDS)


def scan_text(path: str, text: str) -> list[SecretFinding]:
    """Secret-looking strings in one file: one finding per line and type."""
    findings: list[SecretFinding] = []
    for number, line in enumerate(text.split("\n"), start=1):
        if len(line) > MAX_LINE_LENGTH:
            continue
        types = [name for name, pattern in SPECIFIC_PATTERNS.items() if pattern.search(line)]
        if not types:
            generic = _GENERIC.search(line)
            if generic and not _is_placeholder(generic.group(1)):
                types = ["generic_secret"]
        findings.extend(SecretFinding(path=path, line=number, type=t) for t in types)
        if len(findings) >= MAX_FINDINGS_PER_FILE:
            return findings[:MAX_FINDINGS_PER_FILE]
    return findings
