"""MemoryManager: the only code that writes memories. Every write is classified, de-duplicated
and announced on the event bus (so the face's Memory panel stays live)."""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path

from ..safety.redact import redact_text
from .extractor import extract
from .models import Memory, normalize
from .privacy import classify
from .store import MemoryStore

log = logging.getLogger("vyasa.memory")


@dataclass
class Outcome:
    status: str                      # saved | updated | pending | refused | skipped
    memory: Memory | None = None
    reason: str = ""


def _jaccard(a: str, b: str) -> float:
    sa, sb = set(a.split()), set(b.split())
    return len(sa & sb) / max(1, len(sa | sb))


class MemoryManager:
    def __init__(self, cfg, bus=None, store: MemoryStore | None = None, embedder=None) -> None:
        self.cfg = cfg
        self.bus = bus
        self.store = store or MemoryStore(cfg.data_dir / "memory.db")
        self.embedder = embedder
        self.enabled = bool(cfg.get("memory.enabled", True))
        self.retention_days = cfg.get("memory.episodic_retention_days", 90)
        self.near_dup = float(cfg.get("memory.near_duplicate", 0.8))

    # ---------- events ----------
    def _emit(self, action: str, m: Memory | None = None, **extra) -> None:
        if self.bus is None:
            return
        payload = {"action": action, **extra}
        if m is not None:
            payload["memory"] = m.public()
        try:
            self.bus.emit_threadsafe("memory", **payload) if self.bus._loop else None
        except Exception:
            log.debug("memory event not delivered", exc_info=True)

    def _embed(self, m: Memory) -> None:
        if self.embedder is None:
            return
        try:
            self.store.put_vector(m.id, self.embedder.embed([m.text])[0])
        except Exception:
            log.exception("Embedding failed; keyword search still works")

    # ---------- writes ----------
    def remember(self, text: str, kind: str = "semantic", source: str = "explicit", provenance: str = "",
                 confidence: float = 1.0, importance: float = 0.6, subject: str = "",
                 data: dict | None = None, review: bool | None = None) -> Outcome:
        if not self.enabled:
            return Outcome("refused", reason="Memory is turned off in settings.")
        text = " ".join(text.split())[:1000]
        if not text:
            return Outcome("skipped", reason="Nothing to remember.")
        cls, why = classify(text)
        if cls == "secret":
            return Outcome("refused", reason=f"I won't store that, because {why}.")
        sensitivity = "normal" if cls == "normal" else cls
        status = "pending" if (review if review is not None else (source == "extracted" or cls == "sensitive")) else "active"
        prov = redact_text(provenance)[:300]

        existing = self.store.find_exact(kind, normalize(text))
        if existing is None:
            for m, _ in self.store.search(text, limit=3, statuses=("active", "pending"), kind=kind):
                if _jaccard(m.norm, normalize(text)) >= self.near_dup:
                    existing = m
                    break
        if existing is not None:
            prev = existing.data.get("previous", [])
            if existing.norm != normalize(text):
                prev = (prev + [existing.text])[-3:]
            upd = self.store.update(existing.id, text=text, confidence=max(existing.confidence, confidence),
                                    importance=max(existing.importance, importance),
                                    status="active" if existing.status == "active" and status == "active" else status,
                                    provenance=prov or existing.provenance,
                                    data={**existing.data, **(data or {}), **({"previous": prev} if prev else {})})
            self._embed(upd)
            self._emit("updated", upd)
            return Outcome("updated" if upd.status == "active" else "pending", upd)

        m = Memory(kind=kind, text=text, subject=subject, source=source, provenance=prov,
                   confidence=confidence, importance=importance, sensitivity=sensitivity, status=status,
                   data=data or {})
        self.store.add(m)
        self._embed(m)
        self._emit("added", m)
        if status == "pending":
            return Outcome("pending", m, reason=why or "it was picked up from conversation")
        return Outcome("saved", m)

    def learn_from(self, utterance: str, explicit_only: bool = False) -> list[Outcome]:
        """Runs the extractor on something you said and stores what it finds."""
        outcomes = []
        for c in extract(utterance, explicit_only=explicit_only):
            outcomes.append(self.remember(
                c.text, kind=c.kind, source="explicit" if c.explicit else "extracted",
                provenance=utterance, confidence=c.confidence, subject=c.subject, data=c.data,
                importance=0.7 if c.explicit else 0.5))
        return outcomes

    def approve(self, mid: str) -> Memory | None:
        m = self.store.update(mid, status="active")
        if m:
            self._emit("approved", m)
        return m

    def reject(self, mid: str) -> bool:
        ok = self.store.delete(mid)
        if ok:
            self._emit("deleted", id=mid)
        return ok

    def correct(self, mid: str, text: str) -> Outcome:
        old = self.store.get(mid)
        if old is None:
            return Outcome("refused", reason="That memory doesn't exist.")
        cls, why = classify(text)
        if cls == "secret":
            return Outcome("refused", reason=f"I won't store that, because {why}.")
        prev = (old.data.get("previous", []) + [old.text])[-3:]
        m = self.store.update(mid, text=" ".join(text.split()), sensitivity="normal" if cls == "normal" else cls,
                              status="pending" if cls == "sensitive" and old.status != "active" else old.status,
                              data={**old.data, "previous": prev}, source=old.source)
        self._embed(m)
        self._emit("updated", m)
        return Outcome("updated", m)

    def forget(self, mid: str) -> bool:
        ok = self.store.delete(mid)
        if ok:
            self._emit("deleted", id=mid)
        return ok

    def find_to_forget(self, query: str, limit: int = 5) -> list[Memory]:
        """Memories that clearly match a "forget ..." request (for the confirm preview)."""
        hits = self.store.search(query, limit=limit, statuses=("active", "pending"))
        terms = set(normalize(query).split())
        return [m for m, s in hits if s >= 0.5 and len(terms & set(m.norm.split())) >= max(1, min(2, len(terms) // 2))]

    # ---------- episodes and routines ----------
    def record_episode(self, turns: list[dict]) -> Outcome | None:
        """One short, non-sensitive summary of a conversation: what you asked for and what was done."""
        items = []
        for t in turns:
            text = t.get("summary") or t.get("text", "")
            if not text or classify(text)[0] in ("secret", "sensitive"):
                continue
            if text not in items:
                items.append(text)
        if not items:
            return None
        when = time.strftime("%a %d %b, %H:%M", time.localtime(turns[0].get("ts", time.time())))
        body = "; ".join(items[:8]) + ("; and more" if len(items) > 8 else "")
        return self.remember(f"On {when}: {body}", kind="episodic", source="episode", importance=0.3,
                             review=False)

    def routines(self) -> list[Memory]:
        return self.store.list(kind="procedural", status="active")

    def match_routine(self, utterance: str) -> Memory | None:
        key = normalize(utterance)
        for r in self.routines():
            if normalize(r.data.get("trigger", "")) == key:
                return r
        return None

    # ---------- maintenance ----------
    def purge(self) -> int:
        n = self.store.purge(episodic_days=self.retention_days)
        if n:
            log.info("Memory retention removed %d old memories", n)
        return n

    def export(self, path: Path | None = None) -> Path:
        path = path or self.cfg.data_dir / time.strftime("memory-export-%Y%m%d-%H%M%S.json")
        path.write_text(json.dumps(self.store.export(), indent=2, ensure_ascii=False), encoding="utf-8")
        return path
