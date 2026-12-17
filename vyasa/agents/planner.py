"""Turns a goal into a validated Plan.

Two ways, both ending in the same validation:
1. From your own words: "open notepad, then type hello, then press ctrl+s" is split into
   clauses and each clause is resolved like a normal command (rules, then the router model).
   Nothing is invented, so the plan runs without a plan-level approval; risky steps still ask.
2. By the model ("agent: tidy my downloads and ..."): Qwen proposes steps as schema-checked JSON.
   The plan is validated, then read back to you and needs your yes before any step runs.

Planning only ever sees your words and the tool list: never screen text, page text or tool
results, so content on screen can't add steps to a plan.
"""
from __future__ import annotations

import json
import logging
import re

from pydantic import ValidationError

from ..brain import rules
from ..brain.llm import LLMUnavailable
from ..tools.base import ToolError
from .contracts import MAX_STEPS, Plan, PlanStep
from .registry import AGENTS, NEVER_DELEGATED, agent_for

log = logging.getLogger("vyasa.agents")

# "then", "after that", "and then", ";" and sentence breaks keep order. "and also" / "meanwhile"
# / "at the same time" mark a step that may run alongside the previous one.
_SEQ = r"(?:,?\s+and then\s+|,?\s+then\s+|,?\s+after that,?\s+|;\s*|(?<=[a-z0-9)])\.\s+(?:then\s+)?)"
_PAR = r"(?:,?\s+and also\s+|,?\s+(?:and )?at the same time,?\s+|,?\s+meanwhile,?\s+)"
_SPLIT = re.compile(f"({_SEQ}|{_PAR})", re.I)
_PAR_RX = re.compile(_PAR, re.I)
# Tools whose argument is free text: if the whole sentence is one of these, "then" is part of the text.
_FREE_TEXT = {"add_note", "add_todo", "remember", "type_text", "web_search", "set_timer"}
MODEL_PREFIX = re.compile(r"^(?:agent|plan it|work out how to|figure out how to)[,:]?\s+(.+)$", re.I | re.S)


class PlanError(Exception):
    """The goal couldn't be turned into a safe plan; the message says why, in plain words."""


def split_clauses(text: str) -> list[tuple[str, bool]]:
    """[(clause, parallel_with_previous)]. A single clause means: not a multi-step request."""
    parts = _SPLIT.split(text.strip().rstrip("."))
    out: list[tuple[str, bool]] = []
    parallel = False
    for i, p in enumerate(parts):
        if i % 2:                                 # a separator
            parallel = bool(_PAR_RX.fullmatch(p))
            continue
        p = p.strip(" ,")
        if p:
            out.append((p, parallel if out else False))
        parallel = False
    if len(out) == 1:                             # "open notepad and type hello": try a plain "and"
        halves = re.split(r",?\s+and\s+", text.strip().rstrip("."), maxsplit=1)
        if len(halves) == 2 and all(rules.match(h) for h in halves):
            return [(halves[0], False), (halves[1], False)]
    return out


def _step(i: int, tool: str, args: dict, say: str, deps: tuple[str, ...], preferred: str | None = None) -> PlanStep:
    agent = agent_for(tool, args, preferred)
    if agent is None:
        why = "that's something you need to ask me for directly" if tool in NEVER_DELEGATED \
            else "no agent is allowed to do that"
        raise PlanError(f"I can't put “{say or tool}” in a plan: {why}.")
    return PlanStep(id=f"s{i}", tool=tool, args=args, agent=agent, say=say, depends_on=deps)


class Planner:
    def __init__(self, cfg, registry, brain) -> None:
        self.cfg, self.registry, self.brain = cfg, registry, brain

    # ---------- 1. from your words ----------
    async def from_words(self, text: str, use_router: bool = True) -> Plan | None:
        """A Plan if `text` is clearly several commands, else None (handle it as one command)."""
        clauses = split_clauses(text)
        if len(clauses) < 2:
            return None
        whole = rules.match(text)
        if whole and whole[0] in _FREE_TEXT:      # "take a note: call mom then pay the bill"
            return None
        if len(clauses) > MAX_STEPS:
            raise PlanError(f"That's more than {MAX_STEPS} steps. Please split it up.")
        hits = [rules.match(c) for c, _ in clauses]
        if not any(hits):                         # nothing here reads as a command: a question or chat
            return None
        from ..brain import is_chat, router_pick_allowed
        if any(h is None and is_chat(c) for (c, _), h in zip(clauses, hits)):
            return None                           # "write a poem and then read it to me": a conversation, not a plan
        resolved, source = [], "rules"
        for (clause, parallel), hit in zip(clauses, hits):
            if hit is None and use_router:
                try:
                    hit = await self.brain.route(clause)
                except LLMUnavailable:
                    hit = None
                if hit and not router_pick_allowed(clause, hit[0]):
                    hit = None                    # same check as a single command: no note/typing from chat
                if hit:
                    source = "router"
            if hit is None:                       # (a rule that swallowed "then" isn't a command either)
                raise PlanError(f"I couldn't work out the step “{clause}”, so I haven't started anything.")
            resolved.append((clause, parallel, hit))
        # In order unless you said a step can happen at the same time. Steps said to run together
        # form a group; the next in-order step waits for the whole group.
        steps: list[PlanStep] = []
        group: list[str] = []
        group_deps: tuple[str, ...] = ()
        for i, (clause, parallel, (tool, args)) in enumerate(resolved, 1):
            try:
                args = self.registry.coerce(self.registry.get(tool), args)
            except ToolError as e:
                raise PlanError(f"I couldn't work out the step “{clause}”: {e}") from e
            if not parallel:
                group_deps, group = tuple(group), []
            steps.append(_step(i, tool, args, clause, group_deps))
            group.append(f"s{i}")
        return Plan(goal=text, steps=tuple(steps), source=source)

    # ---------- 2. by the model ----------
    def wants_model_plan(self, text: str) -> str | None:
        m = MODEL_PREFIX.match(text.strip())
        return m.group(1).strip() if m else None

    def _tool_list(self) -> str:
        lines = []
        for a in AGENTS.values():
            lines.append(f"[{a.name}] {a.description}")
            lines += [f"  {self.registry.get(t).signature()}" for t in sorted(a.tools) if self.registry.get(t)]
        return "\n".join(lines)

    async def from_model(self, goal: str) -> Plan:
        tools = sorted(set().union(*(a.tools for a in AGENTS.values())))
        schema = {"type": "object", "required": ["steps"], "properties": {"steps": {
            "type": "array", "minItems": 1, "maxItems": MAX_STEPS, "items": {
                "type": "object", "required": ["tool", "args", "say"],
                "properties": {"tool": {"type": "string", "enum": tools},
                               "agent": {"type": "string", "enum": list(AGENTS)},
                               "args": {"type": "object"},
                               "say": {"type": "string"},
                               "after": {"type": "array", "items": {"type": "integer"}}}}}}}
        system = ("You plan small tasks on a Windows PC as a list of tool calls. Use only these tools, "
                  f"at most {MAX_STEPS} steps, no step that isn't needed. 'say' is a short plain description. "
                  "'after' lists the numbers of earlier steps a step must wait for; leave it empty if it can "
                  "start at once. Reply with JSON only.\n" + self._tool_list())
        try:
            raw = await self.brain.llm.chat(self.cfg.get("llm.agent_model", "qwen-3b"),
                                            [{"role": "system", "content": system},
                                             {"role": "user", "content": goal}],
                                            temperature=0.0, max_tokens=500, json_schema=schema)
        except LLMUnavailable as e:
            raise PlanError("My language model isn't running, so I can't plan that.") from e
        return self.validate_model_output(goal, raw)

    def validate_model_output(self, goal: str, raw: str) -> Plan:
        """Strict: unknown tools, missing arguments, forbidden tools or bad ordering reject the
        whole plan. Nothing is guessed or repaired silently except argument types."""
        m = re.search(r"\{.*\}", raw or "", re.S)
        try:
            items = json.loads(m.group(0))["steps"] if m else None
        except (json.JSONDecodeError, KeyError, TypeError):
            items = None
        if not isinstance(items, list) or not items:
            raise PlanError("The plan I came up with didn't make sense, so I haven't started anything.")
        if len(items) > MAX_STEPS:
            raise PlanError(f"The plan had more than {MAX_STEPS} steps, so I haven't started anything.")
        steps = []
        for i, it in enumerate(items, 1):
            if not isinstance(it, dict):
                raise PlanError("The plan I came up with didn't make sense, so I haven't started anything.")
            name, args = str(it.get("tool", "")), it.get("args") or {}
            tool = self.registry.get(name)
            if tool is None or not isinstance(args, dict):
                raise PlanError(f"Step {i} used a tool I don't have, so I haven't started anything.")
            try:
                args = self.registry.coerce(tool, args)
            except ToolError as e:
                raise PlanError(f"Step {i} ({name.replace('_', ' ')}) can't run as planned: {e}") from e
            missing = [r for r in tool.required if r not in args]
            if missing:
                raise PlanError(f"Step {i} ({name.replace('_', ' ')}) was missing {', '.join(missing)}, "
                                "so I haven't started anything.")
            after = it.get("after") or []
            if not isinstance(after, list) or any(not isinstance(n, int) or not 1 <= n < i for n in after):
                raise PlanError(f"Step {i} waited for a step that doesn't come before it.")
            say = str(it.get("say", ""))[:120] or name.replace("_", " ")
            steps.append(_step(i, name, args, say, tuple(f"s{n}" for n in sorted(set(after))),
                               str(it.get("agent") or "") or None))
        try:
            return Plan(goal=goal, steps=tuple(steps), source="model")
        except ValidationError as e:
            raise PlanError("The plan I came up with didn't hold together, so I haven't started anything.") from e
