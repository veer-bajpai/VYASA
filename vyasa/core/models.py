"""Typed contracts shared by the gateway, task manager, API and (later) agents.

Every action, result and task that crosses a module boundary uses these models, so the
face, the audit log and the agents all see the same validated shapes.
"""
from __future__ import annotations

import time
import uuid
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


def new_id(prefix: str = "t") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


# ---------- actions ----------
Source = Literal["voice", "text", "face", "agent", "timer", "system"]


class ActionRequest(BaseModel):
    """One request to run one tool, before the gateway has decided anything."""
    model_config = ConfigDict(frozen=True)

    tool: str = Field(min_length=1, max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)
    source: Source = "voice"
    remote: bool = False
    requested_by: str = "user"          # "user" or an agent name (Milestone 6)


class ActionResult(BaseModel):
    """What a tool did. `verified` is None when the tool has no post-action check."""
    ok: bool = True
    say: str = ""
    data: Any = None
    error: str = ""
    verified: bool | None = None
    duration_ms: int = 0

    @classmethod
    def from_tool(cls, raw: dict | str | None, duration_ms: int = 0) -> "ActionResult":
        if raw is None:
            return cls(duration_ms=duration_ms)
        if isinstance(raw, str):
            return cls(say=raw, duration_ms=duration_ms)
        v = raw.get("verified")
        return cls(ok=bool(raw.get("ok", True)), say=str(raw.get("say", "")), data=raw.get("data"),
                   error=str(raw.get("error", "")), duration_ms=duration_ms,
                   verified=None if v is None else bool(v))


# ---------- tasks ----------
class TaskStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"

    @property
    def finished(self) -> bool:
        return self in (TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.TIMED_OUT)


TaskKind = Literal["tool", "timer", "agent", "function"]


class TaskSpec(BaseModel):
    """What to run and under which limits. Immutable once submitted."""
    model_config = ConfigDict(frozen=True)

    title: str = Field(min_length=1, max_length=200)
    kind: TaskKind = "function"
    owner: str = "orchestrator"
    depends_on: tuple[str, ...] = ()
    timeout_s: float | None = Field(default=30.0, gt=0)     # None = no limit (timers)
    max_retries: int = Field(default=0, ge=0, le=5)
    retry_backoff_s: float = Field(default=0.5, ge=0, le=30)
    retry_on_timeout: bool = False
    meta: dict[str, Any] = Field(default_factory=dict)


class Checkpoint(BaseModel):
    ts: float = Field(default_factory=time.time)
    label: str
    data: dict[str, Any] = Field(default_factory=dict)


class TaskRecord(BaseModel):
    """Live state of one task. This is what the face and the swarm view render, so every
    field reflects what the task manager actually observed, never an estimate."""
    id: str = Field(default_factory=new_id)
    parent_id: str | None = None
    spec: TaskSpec
    status: TaskStatus = TaskStatus.QUEUED
    progress: float | None = Field(default=None, ge=0, le=1)   # None = no measurable progress
    message: str = ""
    attempts: int = 0
    created: float = Field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    result: Any = None
    error: str = ""
    checkpoints: list[Checkpoint] = Field(default_factory=list)

    def public(self) -> dict:
        d = self.model_dump(mode="json", exclude={"checkpoints"})
        d["title"], d["kind"], d["owner"] = self.spec.title, self.spec.kind, self.spec.owner
        d["depends_on"] = list(self.spec.depends_on)
        d["checkpoints"] = len(self.checkpoints)
        return d
