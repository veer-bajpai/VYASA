"""Tools to see and stop Vyasa's background work (timers today; agents from Milestone 6)."""
from __future__ import annotations

from ..safety import Tier
from .base import ToolError, registry

_KINDS = {"timer": "timer", "timers": "timer", "agent": "agent", "agents": "agent", "all": "all"}


def _active(ctx, kind: str = "all"):
    if ctx.tasks is None:
        raise ToolError("Task tracking isn't running.")
    recs = [r for r in ctx.tasks.list(active=True) if r.spec.kind != "tool"]   # not the tool calls themselves
    return recs if kind == "all" else [r for r in recs if r.spec.kind == kind]


@registry.tool("list_tasks", "Say what Vyasa is working on: timers and background tasks", Tier.READ,
               group="tasks")
def list_tasks(ctx) -> dict:
    recs = _active(ctx)
    if not recs:
        return {"ok": True, "say": "Nothing is running in the background.", "data": []}
    parts = [f"{r.spec.title}" + (f", {r.message}" if r.message else "") for r in recs[:3]]
    more = f", and {len(recs) - 3} more" if len(recs) > 3 else ""
    return {"ok": True, "say": f"{len(recs)} running: " + "; ".join(parts) + more + ".",
            "data": [r.public() for r in recs]}


@registry.tool("cancel_tasks", "Cancel background tasks: timers, agents or all", Tier.REVERSIBLE,
               params={"kind": {"type": "string", "enum": ["timer", "agent", "all"]}}, group="tasks")
def cancel_tasks(ctx, kind: str = "all") -> dict:
    k = _KINDS.get(kind.lower().strip(), "all")
    recs = _active(ctx, k)
    if not recs:
        noun = {"timer": "timers", "agent": "agent tasks"}.get(k, "background tasks")
        return {"ok": True, "say": f"There are no {noun} running."}
    for r in recs:
        ctx.tasks.cancel(r.id, "Cancelled by voice.")
    word = "timer" if k == "timer" else "task"
    return {"ok": True, "say": f"Cancelled {len(recs)} {word}{'s' if len(recs) != 1 else ''}.",
            "data": [r.id for r in recs]}
