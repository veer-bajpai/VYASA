"""Memory records. Working memory (the current conversation) stays in RAM in the brain;
these three kinds are persisted."""
from __future__ import annotations

import re
import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, Field

Kind = Literal["episodic", "semantic", "procedural"]
Status = Literal["active", "pending"]                  # pending = waiting for your review
Sensitivity = Literal["normal", "personal", "sensitive"]
Source = Literal["explicit", "extracted", "episode", "routine", "imported"]


def normalize(text: str) -> str:
    """Comparison key for duplicate detection: lowercase words only."""
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


class Memory(BaseModel):
    id: str = Field(default_factory=lambda: "m-" + uuid.uuid4().hex[:12])
    kind: Kind = "semantic"
    text: str = Field(min_length=1, max_length=1000)
    subject: str = ""                                  # e.g. "name", "preference", "project"
    source: Source = "explicit"
    provenance: str = ""                               # what you said that produced it (redacted)
    confidence: float = Field(default=1.0, ge=0, le=1)
    importance: float = Field(default=0.5, ge=0, le=1)
    sensitivity: Sensitivity = "normal"
    status: Status = "active"
    created: float = Field(default_factory=time.time)
    updated: float = Field(default_factory=time.time)
    last_used: float | None = None
    use_count: int = 0
    expires: float | None = None
    data: dict[str, Any] = Field(default_factory=dict)   # procedural: {"trigger": ..., "action": ...}

    @property
    def norm(self) -> str:
        return normalize(self.text)

    def public(self) -> dict:
        return self.model_dump(mode="json")
