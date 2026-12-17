"""Timers, notes and to-dos. Stored as plain files in data/ so you can read them yourself."""
from __future__ import annotations

import asyncio
import datetime as dt
import json

from ..safety import Tier
from .base import ToolError, registry

_timers: set[asyncio.Task] = set()


def _span(minutes: int, seconds: int) -> str:
    bits = []
    if minutes:
        bits.append(f"{minutes} minute{'s' if minutes != 1 else ''}")
    if seconds:
        bits.append(f"{seconds} second{'s' if seconds != 1 else ''}")
    return " and ".join(bits)


@registry.tool("set_timer", "Start a countdown timer", Tier.REVERSIBLE,
               params={"minutes": {"type": "integer"}, "seconds": {"type": "integer"},
                       "label": {"type": "string"}}, group="productivity")
async def set_timer(ctx, minutes: int = 0, seconds: int = 0, label: str = "") -> dict:
    total = minutes * 60 + seconds
    if total <= 0:
        raise ToolError("How long should the timer be?")
    if total > 24 * 3600:
        raise ToolError("Timers can be up to 24 hours.")
    span = _span(minutes, seconds)
    what = f" for {label}" if label else ""
    announce = f"{{address}}, your {span} timer{what} is done."

    if ctx.tasks is not None:
        from ..core.models import TaskSpec

        async def countdown(h) -> str:
            loop = asyncio.get_running_loop()
            end = loop.time() + total
            while (left := end - loop.time()) > 0:
                await h.progress(1 - left / total, f"{int(left // 60)}:{int(left % 60):02d} left")
                await asyncio.sleep(min(1.0, left))
            await ctx.bus.emit("announce", text=announce)
            return "rang"

        ctx.tasks.submit(TaskSpec(title=f"Timer: {span}{what}", kind="timer", timeout_s=None,
                                  meta={"seconds": total}), countdown)
    else:                                   # no task manager (unit tests of the bare tool)
        async def ring() -> None:
            await asyncio.sleep(total)
            await ctx.bus.emit("announce", text=announce)
        task = asyncio.create_task(ring())
        _timers.add(task)
        task.add_done_callback(_timers.discard)
    return {"ok": True, "say": f"Timer set for {span}{what}."}


@registry.tool("add_note", "Save a short note", Tier.REVERSIBLE,
               params={"text": {"type": "string"}}, required=["text"], group="productivity")
def add_note(ctx, text: str) -> dict:
    path = ctx.cfg.data_dir / "notes.md"
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    with path.open("a", encoding="utf-8") as f:
        f.write(f"- {stamp}  {text.strip()}\n")
    return {"ok": True, "say": "Noted."}


def _todos_path(ctx):
    return ctx.cfg.data_dir / "todos.json"


def _load_todos(ctx) -> list[dict]:
    p = _todos_path(ctx)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def _save_todos(ctx, items: list[dict]) -> None:
    _todos_path(ctx).write_text(json.dumps(items, indent=2), encoding="utf-8")


@registry.tool("add_todo", "Add an item to the to-do list", Tier.REVERSIBLE,
               params={"text": {"type": "string"}}, required=["text"], group="productivity",
               verify=lambda ctx, args, result: any(i["text"] == args["text"].strip() for i in _load_todos(ctx)))
def add_todo(ctx, text: str) -> dict:
    items = _load_todos(ctx)
    items.append({"text": text.strip(), "done": False, "added": dt.date.today().isoformat()})
    _save_todos(ctx, items)
    open_n = sum(not i["done"] for i in items)
    return {"ok": True, "say": f"Added. That's {open_n} on your list."}


@registry.tool("list_todos", "Read the open to-do items", Tier.READ, group="productivity")
def list_todos(ctx) -> dict:
    items = [i for i in _load_todos(ctx) if not i["done"]]
    if not items:
        return {"ok": True, "say": "Your to-do list is empty."}
    first = ", ".join(i["text"] for i in items[:3])
    more = f", and {len(items) - 3} more" if len(items) > 3 else ""
    return {"ok": True, "say": f"You have {len(items)}: {first}{more}.", "data": items}


@registry.tool("complete_todo", "Mark a to-do item as done", Tier.REVERSIBLE,
               params={"text": {"type": "string"}}, required=["text"], group="productivity")
def complete_todo(ctx, text: str) -> dict:
    items = _load_todos(ctx)
    t = text.lower().strip()
    for i in items:
        if not i["done"] and t in i["text"].lower():
            i["done"] = True
            _save_todos(ctx, items)
            return {"ok": True, "say": f"Marked {i['text']} as done."}
    raise ToolError("I couldn't find that on your list.")
