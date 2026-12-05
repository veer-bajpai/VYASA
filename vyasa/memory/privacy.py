"""Classifies text before it is remembered.

secret     -> never stored (passwords, keys, card numbers ... anything redaction would hide)
sensitive  -> stored only after you approve it in the review queue
              (health, money, identity documents, religion, politics, orientation)
personal   -> stored, marked personal (contact details, birthdays, family)
normal     -> stored
"""
from __future__ import annotations

import re

from ..safety.redact import PATTERNS

_SENSITIVE = [
    r"diagnos\w*", r"medic(?:ine|ation)s?", r"prescri\w+", r"illness", r"disease", r"disorder",
    r"therap(?:y|ist)", r"depress\w*", r"anxiety", r"pregnan\w*", r"hiv", r"cancer", r"diabet\w*",
    r"blood (?:pressure|sugar|test)", r"surgery", r"mental health",
    r"allerg\w*", r"intoleran\w+", r"asthma", r"epilep\w*", r"migraines?", r"adhd", r"autis\w*",
    r"disabilit\w+", r"disabled", r"symptoms?", r"infection", r"injur\w+", r"pain",
    r"salary", r"income", r"debt", r"loan", r"emi", r"credit score", r"bank (?:account|balance)",
    r"net worth", r"savings",
    r"aadhaar", r"aadhar", r"pan (?:card|number)", r"passport", r"voter id", r"driving licen[cs]e",
    r"religio\w*", r"caste", r"political", r"vote[sd]? for", r"sexual\w*", r"gay", r"lesbian",
    r"bisexual", r"transgender", r"criminal", r"arrest\w*",
]
_PERSONAL = [
    r"\b[\w.+-]+@[\w-]+\.[\w.]+\b", r"\+?\d[\d -]{8,}\d", r"\baddress\b", r"\bbirthday\b", r"\bborn\b",
    r"\bmy (?:mom|mother|dad|father|wife|husband|partner|girlfriend|boyfriend|son|daughter|brother|sister)\b",
    r"\blive[sd]? (?:in|at)\b", r"\bphone\b",
]
_SENS_RX = re.compile(r"\b(?:" + "|".join(_SENSITIVE) + r")\b", re.I)
_PERS_RX = [re.compile(p, re.I) for p in _PERSONAL]
_SECRET_WORDS = re.compile(r"\b(password|passcode|passphrase|pin|otp|cvv|api key|secret key|private key|seed phrase|recovery phrase)\b", re.I)


def classify(text: str) -> tuple[str, str]:
    """Returns (class, reason)."""
    if _SECRET_WORDS.search(text) or any(rx.search(text) for rx, _ in PATTERNS):
        return "secret", "it looks like a password, key or account number"
    m = _SENS_RX.search(text)
    if m:
        return "sensitive", f"it mentions “{m.group(0).lower()}”"
    for rx in _PERS_RX:
        if rx.search(text):
            return "personal", "it contains personal details"
    return "normal", ""
