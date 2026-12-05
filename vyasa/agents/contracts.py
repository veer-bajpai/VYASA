"""Typed contracts for agents, plans and runs. The swarm view renders these, nothing else."""
from __future__ import annotations

import time
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..core.models import new_id

MAX_STEPS = 8


class AgentSpec(BaseModel):
    """An agent is a name, a role and a closed list of tools. It has no other powers."""
    model_config = ConfigDict(frozen=True)

    name: str
    title: str
    description: str
    tools: frozenset[str]
    color: str = "#3ce6a0"


class PlanStep(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str = Field(pattern=r"^s[1-9]$")
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    agent: str
    say: str = ""                                  # how the step reads to you ("open notepad")
    depends_on: tuple[str, ...] = ()


class Plan(BaseModel):
    model_config = ConfigDict(frozen=True)

    goal: str = Field(min_length=1, max_length=500)
    steps: tuple[PlanStep, ...] = Field(min_length=1, max_length=MAX_STEPS)
    source: Literal["rules", "router", "model"]

    @model_validator(mode="after")
    def _graph(self) -> "Plan":
        seen: set[str] = set()
        for s in self.steps:                       # deps must point backwards: no cycles possible
            if s.id in seen:
                raise ValueError(f"duplicate step id {s.id}")
            for d in s.depends_on:
                if d not in seen:
                    raise ValueError(f"step {s.id} depends on {d}, which doesn't come before it")
            seen.add(s.id)
        return self

    @property
    def needs_approval(self) -> bool:
        """A plan written by a model is shown to you and approved as a whole before any step
        runs. Plans built only from your own words (rules, router per clause) are not."""
        return self.source == "model"

    def describe(self) -> str:
        """Speakable in one sentence (numbered items would read as sentence breaks)."""
        parts = [(s.say or s.tool.replace("_", " ")).rstrip(".!?") for s in self.steps]
        return parts[0] if len(parts) == 1 else "first " + ", then ".join(parts)


class StepStatus(str, Enum):
    PENDING = "pending"
    WAITING = "waiting"        # waiting for its turn on the mouse/keyboard or the browser
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REFUSED = "refused"        # the gateway refused, or you declined
    CANCELLED = "cancelled"
    SKIPPED = "skipped"        # a step it depended on didn't succeed

    @property
    def finished(self) -> bool:
        return self not in (StepStatus.PENDING, StepStatus.WAITING, StepStatus.RUNNING)


class StepState(BaseModel):
    status: StepStatus = StepStatus.PENDING
    result: str = ""                               # what the gateway said happened
    verified: bool | None = None
    started: float | None = None
    finished: float | None = None


RunStatus = Literal["queued", "awaiting_approval", "running", "succeeded", "partial", "failed",
                    "cancelled", "declined"]


class AgentRun(BaseModel):
    id: str = Field(default_factory=lambda: new_id("run"))
    plan: Plan
    status: RunStatus = "queued"
    steps: dict[str, StepState] = Field(default_factory=dict)
    created: float = Field(default_factory=time.time)
    finished: float | None = None
    summary: str = ""

    def model_post_init(self, _ctx: Any) -> None:
        for s in self.plan.steps:
            self.steps.setdefault(s.id, StepState())

    def public(self) -> dict:
        return {"id": self.id, "goal": self.plan.goal, "source": self.plan.source, "status": self.status,
                "summary": self.summary, "created": self.created, "finished": self.finished,
                "steps": [{"id": s.id, "tool": s.tool, "agent": s.agent, "say": s.say,
                           "depends_on": list(s.depends_on), **self.steps[s.id].model_dump(mode="json")}
                          for s in self.plan.steps]}
