"""Finds the memories relevant to what you just said and formats them for the model.

Score = keyword match (FTS5 bm25) and, if available, meaning match (embeddings),
plus small boosts for importance, recency and how often a memory has been useful.
Episodic memories (past events) only rank when you ask about the past.
Pending (unreviewed) memories are never used.
"""
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass

from .embeddings import cosine
from .models import Memory
from .store import MemoryStore

PAST = re.compile(r"\b(yesterday|earlier|last (?:time|week|night)|before|ago|previously|what were we|"
                  r"what did (?:i|we)|did i|have i|when did|history|recently)\b", re.I)
CORE_SUBJECTS = ("name", "work", "profile")


@dataclass
class Hit:
    memory: Memory
    score: float
    why: str                                   # keyword | meaning | both | profile | recent


class Retriever:
    # bge-small cosines for related text sit around 0.6-0.75 and unrelated around 0.4-0.5
    # (measured), so similarity is rescaled from [floor, floor + span] to [0, 1].
    def __init__(self, store: MemoryStore, embedder=None, min_score: float = 0.35,
                 cos_floor: float = 0.55, cos_span: float = 0.15) -> None:
        self.store = store
        self.embedder = embedder
        self.min_score = min_score
        self.cos_floor = cos_floor
        self.cos_span = cos_span

    def retrieve(self, query: str, k: int = 4, include_core: bool = True) -> list[Hit]:
        kw = {m.id: (m, s) for m, s in self.store.search(query, limit=12)}
        sem: dict[str, float] = {}
        if self.embedder is not None:
            try:
                qv = self.embedder.embed([query])[0]
                for mid, vec in self.store.vectors():
                    c = (cosine(qv, vec) - self.cos_floor) / self.cos_span
                    if c > 0:
                        sem[mid] = min(1.0, c)
            except Exception:
                sem = {}
        past = bool(PAST.search(query))
        now = time.time()
        hits: list[Hit] = []
        for mid in set(kw) | set(sem):
            m = kw[mid][0] if mid in kw else self.store.get(mid)
            if m is None or m.status != "active" or m.kind == "procedural":
                continue
            k_s, s_s = (kw[mid][1] if mid in kw else 0.0), sem.get(mid, 0.0)
            base = max(k_s, s_s) + 0.25 * min(k_s, s_s)          # either signal can carry a match
            recency = math.exp(-(now - m.updated) / (30 * 86400))
            score = base * (0.6 + 0.4 * m.confidence) + 0.1 * m.importance + 0.05 * recency + 0.02 * min(m.use_count, 5)
            if m.kind == "episodic" and not past:
                continue                                     # events only when you ask about the past
            why = "both" if (k_s and s_s) else ("meaning" if s_s else "keyword")
            hits.append(Hit(m, round(score, 3), why))
        hits = sorted((h for h in hits if h.score >= self.min_score), key=lambda h: -h.score)[:k]
        if past:                                              # "what did I do earlier": newest events
            have = {h.memory.id for h in hits}
            recent = [m for m in self.store.list(kind="episodic", status="active", limit=3) if m.id not in have]
            hits += [Hit(m, 0.0, "recent") for m in recent[:2]]
        if include_core:
            have = {h.memory.id for h in hits}
            core = [m for m in self.store.list(kind="semantic", status="active", limit=50)
                    if m.subject in CORE_SUBJECTS and m.id not in have][:2]
            hits += [Hit(m, 0.0, "profile") for m in core]
        self.store.touch([h.memory.id for h in hits if h.why not in ("profile", "recent")])
        return hits


def memory_block(hits: list[Hit], max_chars: int = 700) -> str:
    """Formats hits for the system prompt, within a fixed budget."""
    if not hits:
        return ""
    lines, used = [], 0
    for h in hits:
        m = h.memory
        when = time.strftime("%d %b", time.localtime(m.created))
        line = f"- {m.text} ({'event' if m.kind == 'episodic' else 'you were told'} {when})"
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line)
    return ("What you remember about the user (use it only if relevant, naturally, without reciting "
            "it; say 'you told me' if asked how you know):\n" + "\n".join(lines))
