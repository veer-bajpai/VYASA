"""Decides what is worth remembering. Deterministic rules, no model needed:

- "remember that ..."            -> explicit fact (saved; sensitive ones go to review)
- "remember: when I say X, Y"    -> routine (procedural memory)
- "I prefer / I like / my name is / I work at ..." said in conversation
                                  -> candidate fact, waits in the review queue
- everything else                 -> not remembered

Never "save everything": ordinary chat produces no memory at all.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_LEAD = r"^(?:hey |ok )?(?:vyasa[,.]?\s+)?(?:please\s+)?(?:can you\s+|could you\s+)?"
ROUTINE_RX = re.compile(_LEAD + r"(?:remember|learn)(?: that)?[:,]?\s+(?:when|whenever|if) i say\s+[\"'“]?(.+?)[\"'”]?\s*[,:-]\s*(?:you should\s+|please\s+|then\s+)?(.+?)[.!]?$", re.I)
EXPLICIT_RX = re.compile(_LEAD + r"(?:remember|don'?t forget|keep in mind|note that you should remember)(?: that)?[:,]?\s+(.+?)[.!]?$", re.I)

_END = r"(?=\s+(?:and|but|because|so|though)\s|[.?!,;]|$)"   # a fact stops at the next clause

_IMPLICIT = [
    ("name", re.compile(r"\bmy name is ([A-Z][\w'-]+(?: [A-Z][\w'-]+){0,2})")),
    ("preference", re.compile(r"\bi (?:really |do )?(?:prefer|like|love|enjoy|hate|dislike|can'?t stand) ([^.?!,;]{3,80}?)" + _END, re.I)),
    ("work", re.compile(r"\bi (?:work|study|intern) (?:at|as|in|for) ([^.?!,;]{3,80}?)" + _END, re.I)),
    ("profile", re.compile(r"\bi(?:'m| am) (?:a |an )?(vegetarian|vegan|student|developer|designer|[a-z]+ (?:engineer|developer|intern))\b", re.I)),
    ("favourite", re.compile(r"\bmy (favou?rite [a-z ]{2,20}) is ([^.?!,;]{2,60})", re.I)),
    ("project", re.compile(r"\bi(?:'m| am) (?:working on|building) ([^.?!,;]{3,80}?)" + _END, re.I)),
]


@dataclass
class Candidate:
    text: str
    kind: str = "semantic"
    subject: str = ""
    explicit: bool = False
    confidence: float = 1.0
    data: dict = field(default_factory=dict)


def _sentence(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip(" .!?\"'")
    return t[:1].upper() + t[1:] if t else t


def extract(utterance: str, explicit_only: bool = False) -> list[Candidate]:
    u = utterance.strip()
    m = ROUTINE_RX.match(u)
    if m:
        trigger, action = m.group(1).strip(), m.group(2).strip()
        return [Candidate(text=f"When you say “{trigger}”: {action}", kind="procedural",
                          subject="routine", explicit=True, data={"trigger": trigger, "action": action})]
    m = EXPLICIT_RX.match(u)
    if m and len(m.group(1).split()) >= 2:
        return [Candidate(text=_sentence(m.group(1)), explicit=True)]
    if explicit_only:
        return []
    out = []
    for subject, rx in _IMPLICIT:
        for mm in rx.finditer(u):
            span = u[max(0, mm.start() - 0):mm.end()]
            if subject == "favourite":
                text = f"My {mm.group(1).strip()} is {mm.group(2).strip()}"
            else:
                text = span
            out.append(Candidate(text=_sentence(text), subject=subject, explicit=False, confidence=0.6))
    seen, uniq = set(), []
    for c in out:
        if c.text.lower() not in seen:
            seen.add(c.text.lower())
            uniq.append(c)
    return uniq[:3]
