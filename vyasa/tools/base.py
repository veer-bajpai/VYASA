"""Tool registry. Each tool is small, typed, has a risk tier and returns a short result.

Tools are plain Python today; Phase 2 exposes each group as its own MCP server
without changing these functions.
"""
from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass, field
from typing import Any, Callable

from ..safety import Tier


class ToolError(Exception):
    """A failure the user should hear about in plain words."""


@dataclass
class Tool:
    name: str
    description: str
    tier: int
    fn: Callable[..., Any]
    params: dict = field(default_factory=dict)   # name -> {"type": ..., "description": ...}
    required: list = field(default_factory=list)
    confirm_text: Callable[[dict], str] | None = None
    group: str = ""
    preview: Callable[..., str] | None = None     # (ctx, **args) -> exact description of the effect
    verify: Callable[..., bool] | None = None     # (ctx, args, result) -> did it really happen?
    timeout_s: float = 20.0
    plan: Callable[..., Any] | None = None        # async (ctx, **args) -> (tier, preview, pin) per call

    def signature(self) -> str:
        args = ", ".join(f"{k}: {v.get('type', 'string')}" for k, v in self.params.items() if not k.startswith("_"))
        return f"{self.name}({args}) - {self.description}"

    def schema(self) -> dict:
        return {"type": "object", "properties": self.params, "required": self.required}


@dataclass
class CallPlan:
    """What a tool's plan hook returns: the risk of this exact call, the words for the approval, a fingerprint of
    the target, and the resolved arguments (e.g. "report.pdf in downloads" -> C:/Users/.../Downloads/report.pdf).
    The gateway checks the resolved paths against your allowed folders, and an approval is bound to them."""
    tier: int
    preview: str
    pin: str = ""
    args: dict = field(default_factory=dict)


@dataclass
class ToolContext:
    cfg: Any
    bus: Any
    persona: Any
    tasks: Any = None          # TaskManager, for tools that start background work (timers)
    vision: Any = None         # VisionService, for the screen tools
    memory: Any = None         # MemoryManager
    retriever: Any = None      # memory Retriever
    computer: Any = None       # ComputerController
    llm: Any = None            # the model router, for tools that write text (write_file)


class Registry:
    def __init__(self) -> None:
        self.tools: dict[str, Tool] = {}

    def tool(self, name: str, description: str, tier: Tier, params: dict | None = None,
             required: list | None = None, confirm: Callable[[dict], str] | None = None,
             group: str = "", preview: Callable[..., str] | None = None,
             verify: Callable[..., bool] | None = None, timeout_s: float = 20.0,
             plan: Callable[..., Any] | None = None):
        def deco(fn):
            self.tools[name] = Tool(name, description, int(tier), fn, params or {},
                                    required or [], confirm, group, preview, verify, timeout_s, plan)
            return fn
        return deco

    def get(self, name: str) -> Tool | None:
        return self.tools.get(name)

    def coerce(self, tool: Tool, args: dict) -> dict:
        """Keep only known args and fix their types (small models send "30" for 30)."""
        out = {}
        for k, spec in tool.params.items():
            if k not in args or args[k] is None:
                continue
            v, t = args[k], spec.get("type")
            try:
                if t == "integer":
                    v = int(float(v))
                elif t == "number":
                    v = float(v)
                elif t == "boolean":
                    v = v if isinstance(v, bool) else str(v).lower() in ("true", "1", "yes", "on")
                else:
                    v = str(v)
            except (TypeError, ValueError):
                continue
            out[k] = v
        missing = [k for k in tool.required if k not in out]
        if missing:
            raise ToolError(f"I need the {missing[0].replace('_', ' ')} for that.")
        return out

    async def call(self, name: str, args: dict, ctx: ToolContext) -> dict:
        tool = self.tools[name]
        args = self.coerce(tool, args)
        if inspect.iscoroutinefunction(tool.fn):
            result = await tool.fn(ctx, **args)
        else:
            result = await asyncio.get_running_loop().run_in_executor(None, lambda: tool.fn(ctx, **args))
        if isinstance(result, str):
            result = {"ok": True, "say": result}
        return result

    def describe(self, names: list[str] | None = None) -> str:
        tools = [self.tools[n] for n in names] if names else list(self.tools.values())
        return "\n".join(t.signature() for t in tools)


registry = Registry()
