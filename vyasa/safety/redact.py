"""Redaction for anything written to logs: secrets never reach the audit file."""
from __future__ import annotations

import re
from typing import Any

SECRET_KEYS = re.compile(r"pass(word)?|secret|token|api[_-]?key|auth|credential|otp|pin|cvv", re.I)
PATTERNS = [
    (re.compile(r"\b(?:sk|pk|rk|ghp|gho|xox[abp])[-_][A-Za-z0-9_\-]{12,}\b"), "[redacted key]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[redacted key]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}\b"), "[redacted token]"),
    (re.compile(r"\b(?:\d[ -]?){13,19}\b"), "[redacted number]"),               # card-like numbers
    (re.compile(r"(?i)(password|passcode|pin)\s*(is|:|=)\s*\S+"), r"\1 \2 [redacted]"),
]
MAX_TEXT = 200
# Text typed into a field whose name looks secret is redacted whole, whatever the text looks like.
SECRET_FIELD = re.compile(r"pass(word|code|phrase)?|\bpin\b|otp|one[- ]time|cvv|cvc|card ?number|security code|"
                          r"secret|token|api ?key|account number|routing|iban|ssn|aadhaar|\bpan\b", re.I)
TARGET_KEYS = ("field", "target", "label")


def redact_text(text: str) -> str:
    out = text
    for pattern, repl in PATTERNS:
        out = pattern.sub(repl, out)
    if len(out) > MAX_TEXT:
        out = out[:MAX_TEXT] + "…"
    return out


def redact(value: Any, key: str = "") -> Any:
    if key and SECRET_KEYS.search(key):
        return "[redacted]"
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        out = {k: redact(v, str(k)) for k, v in value.items()}
        if "text" in value and any(isinstance(value.get(t), str) and SECRET_FIELD.search(value[t])
                                   for t in TARGET_KEYS):
            out["text"] = "[redacted]"
        return out
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value
