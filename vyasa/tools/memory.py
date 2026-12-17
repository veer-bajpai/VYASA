"""Memory tools: remember, forget, recall, review, export."""
from __future__ import annotations

from ..memory.models import normalize
from ..safety import Tier
from .base import ToolError, registry


def _mm(ctx):
    if getattr(ctx, "memory", None) is None:
        raise ToolError("Memory isn't available.")
    return ctx.memory


@registry.tool("remember", "Remember a fact, preference or routine you state", Tier.REVERSIBLE,
               params={"text": {"type": "string"}}, required=["text"], group="memory")
def remember(ctx, text: str) -> dict:
    mm = _mm(ctx)
    outcomes = mm.learn_from(text, explicit_only=True)
    if not outcomes:                         # the router sent a bare fact without "remember that"
        outcomes = [mm.remember(text[0].upper() + text[1:], provenance=text)]
    o = outcomes[0]
    if o.status == "refused":
        return {"ok": True, "say": o.reason}
    if o.status == "pending":
        return {"ok": True, "say": f"That looks sensitive, because {o.reason}, so it's waiting in your memory "
                                    "review. Approve it on the face to keep it."}
    if o.memory and o.memory.kind == "procedural":
        trig = o.memory.data.get("trigger", "")
        return {"ok": True, "say": f"Got it. Whenever you say “{trig}”, I'll {o.memory.data.get('action', '')}."}
    return {"ok": True, "say": "Updated what I knew." if o.status == "updated" else "I'll remember that.",
            "data": o.memory.public() if o.memory else None}


def _forget_preview(ctx, query: str) -> str:
    found = _mm(ctx).find_to_forget(query)
    if not found:
        raise ToolError("I don't have anything about that.")
    names = "; ".join(f"“{m.text[:60]}”" for m in found[:3])
    more = f" and {len(found) - 3} more" if len(found) > 3 else ""
    return f"Forget {len(found)} memor{'y' if len(found) == 1 else 'ies'}: {names}{more}; this can't be undone"


@registry.tool("forget", "Permanently delete memories that match what you describe", Tier.RISKY,
               params={"query": {"type": "string"}}, required=["query"], preview=_forget_preview,
               group="memory")
def forget(ctx, query: str) -> dict:
    mm = _mm(ctx)
    found = mm.find_to_forget(query)
    for m in found:
        mm.forget(m.id)
    still = [m for m in found if mm.store.get(m.id) is not None]
    if still:
        return {"ok": False, "say": "Some of it didn't delete. Please try again."}
    return {"ok": True, "say": f"Forgotten. {len(found)} memor{'y' if len(found) == 1 else 'ies'} deleted."}


@registry.tool("recall", "Say what Vyasa remembers, about you or a topic", Tier.READ,
               params={"query": {"type": "string"}}, group="memory")
def recall(ctx, query: str = "") -> dict:
    mm = _mm(ctx)
    if not normalize(query) or normalize(query) in ("me", "myself", "about me"):
        items = mm.store.list(kind="semantic", status="active", limit=5)
    else:
        items = [h.memory for h in ctx.retriever.retrieve(query, k=4, include_core=False)] if getattr(ctx, "retriever", None) \
            else [m for m, _ in mm.store.search(query, limit=4)]
    pending = mm.store.count().get("semantic", {}).get("pending", 0)
    if not items:
        say = "I don't remember anything about that yet."
    else:
        say = f"I remember: {'; '.join(m.text for m in items[:4])}."
    if pending:
        say += f" {pending} more {'is' if pending == 1 else 'are'} waiting for your review."
    return {"ok": True, "say": say, "data": [m.public() for m in items]}


@registry.tool("review_memories", "Say how many memories are waiting for your review", Tier.READ, group="memory")
def review_memories(ctx) -> dict:
    pending = _mm(ctx).store.list(status="pending", limit=50)
    if not pending:
        return {"ok": True, "say": "Nothing is waiting for review."}
    first = pending[0].text[:80]
    return {"ok": True, "say": f"{len(pending)} waiting for review, like “{first}”. "
                               "Approve or discard them in the Memory panel."}


@registry.tool("export_memory", "Save all memories to a JSON file in Vyasa's data folder", Tier.REVERSIBLE,
               group="memory")
def export_memory(ctx) -> dict:
    path = _mm(ctx).export()
    return {"ok": True, "say": f"Exported to {path.name} in Vyasa's data folder.", "data": {"path": str(path)}}
