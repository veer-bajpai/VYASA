"""The brain: rules first, then the small router model, then the bigger model for conversation.

Tier 1  rules.py   instant regex rules, no LLM
Tier 2  router     Qwen 0.5B picks a tool + arguments as schema-checked JSON
Tier 3  chat       Qwen 3B answers in persona, streamed sentence by sentence
Multi-step requests become plans (agents/planner.py) before any of these tiers.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
from collections import deque
from dataclasses import dataclass, field
from typing import AsyncIterator

from ..persona import Persona, split_sentences
from ..tools.base import Registry
from . import rules
from .llm import LLMClient, LLMUnavailable

log = logging.getLogger("vyasa.brain")


@dataclass
class Decision:
    kind: str                 # "tool" | "chat" | "stop" | "plan" | "refuse"
    route: str                # "rules" | "router" | "chat" | "planner"
    tool: str = ""
    args: dict = field(default_factory=dict)
    plan: object = None       # agents.contracts.Plan when kind == "plan"
    say: str = ""             # why, when kind == "refuse"


ROUTER_SYSTEM = """You turn a spoken command into a tool call for a Windows assistant.
Reply with JSON only: {{"tool": "<tool name or none>", "args": {{...}}}}.
Use "none" for questions, chat, or anything no tool can do.
Tools:
{tools}"""

ROUTER_EXAMPLES = [
    ("crank the sound up a bit", {"tool": "change_volume", "args": {"delta": 10}}),
    ("fire up visual studio code", {"tool": "open_app", "args": {"name": "vs code"}}),
    ("remind me in 20 minutes to check the oven", {"tool": "set_timer", "args": {"minutes": 20, "label": "check the oven"}}),
    ("why is the sky blue", {"tool": "none", "args": {}}),
]


# Talk, not a command: these never go to the router (a 0.5B model once filed "sing a song" as a note).
CHAT_ONLY = re.compile(
    r"^(?:(?:can|could|will|would) you |please |(?:hey )?vyasa,? (?=\w))*"
    r"(?:sing|hum|rap|recite|tell me (?:a |another |some )?(?:joke|story|riddle|fact|poem)|write (?:me )?(?:a )?(?:poem|song|story|haiku)"
    r"|how are you|how's it going|what's up|who are you|what are you|what can you do|what do you think|do you like"
    r"|are you (?:there|real|alive|ok)|thank|talk to me|let's talk"
    r"|(?:hi|hello|hey|good (?:morning|night|evening|afternoon))(?: there| vyasa)?[.!?,]*$"
    r"|i'm (?:bored|sad|happy|tired)|i feel|motivate me|cheer me up)", re.I)

# Any ask for something creative ("write me a short poem about rain", "compose a song for my mom", "make up a
# story"): that's for the conversation model, never a tool. Unless it says where to put it ("... in notepad").
CREATIVE_ASK = re.compile(
    r"\b(?:write|compose|make|create|give|tell|sing|recite|say|share|come up with|cook up|generate|do|rap|need|want)\b"
    r".*\b(?:poems?|poetry|songs?|story|stories|haikus?|limericks?|jokes?|riddles?|rhymes?|verses?|shayari|lyrics|"
    r"raps?|ghazal|sonnet|tale|bedtime story|speech|toast|wish(?:es)?|quotes?)\b", re.I)
SAVE_WORDS = re.compile(r"\b(?:notepad|note|notes|file|document|doc|word|desktop|folder|save|type|clipboard)\b", re.I)


def is_chat(text: str) -> bool:
    t = text.strip()
    return bool(CHAT_ONLY.match(t) or (CREATIVE_ASK.search(t) and not SAVE_WORDS.search(t)))

# Tools that store or type your words: the router's pick is only used if you said something that asks for it,
# so ordinary chat can't end up saved as a note, a to-do, a memory or typed into an app.
TRIGGERS = {
    "add_note": r"\b(?:note|jot|write (?:this |that |it )?down|save)\b",
    "add_todo": r"\b(?:to-?do|todo|task list|my list|add .+ to)\b",
    "remember": r"\b(?:remember|don't forget|keep in mind|note that)\b",
    "forget": r"\b(?:forget|delete|remove)\b",
    "set_timer": r"\b(?:timer|remind|alarm|minutes?|seconds?|hours?|wake me)\b",
    "type_text": r"\b(?:type|enter|fill)\b|\bwrite\b.*\b(?:in|into)\b",   # "write a poem" is chat, not typing
    "click": r"\b(?:click|press|tap|select|choose|hit|open)\b",
    "shutdown": r"\b(?:shut ?down|power (?:\w+ ){0,3}?off|turn (?:\w+ ){0,3}?off|switch (?:\w+ ){0,3}?off)\b",
    "restart": r"\b(?:restart|reboot)\b",
    "sleep_pc": r"\b(?:sleep|hibernate)\b",
    "lock_pc": r"\block\b",
    "delete_file": r"\b(?:delete|remove|trash|bin|get rid of|throw away)\b",
    "move_file": r"\b(?:move|put|transfer)\b",
    "copy_file": r"\b(?:copy|duplicate|back ?up)\b",
    "rename_file": r"\b(?:rename|call it|name it)\b",
    "create_folder": r"\bfolder\b",
    "run_command": r"\b(?:run|execute|git|pip|npm|pytest|python|install|commit|test)\b",
    "end_app": r"\b(?:force|kill|end|frozen|stuck|hung|not responding)\b",
    "set_wireless": r"\b(?:wi-?fi|wireless|bluetooth|internet|network)\b",
    "close_app": r"\b(?:close|quit|exit|kill|shut)\b",
    "open_file": r"\bopen\b",
}

# Words that point at each tool, beyond its own name and description, for picking the few tools the router sees.
SYNONYMS = {
    "change_volume": "sound louder quieter softer loud quiet audio up down crank turn",
    "set_volume": "sound loud quiet audio level percent",
    "mute": "sound silence quiet shh unmute",
    "media_key": "play pause music song next previous skip track spotify youtube",
    "set_brightness": "screen dim bright darker lighter",
    "open_app": "launch start fire run app program bring",
    "close_app": "quit exit shut kill",
    "web_search": "google look find internet search online",
    "open_url": "website site page link go visit",
    "set_timer": "remind reminder alarm minutes seconds hours later wake",
    "add_note": "jot write save down",
    "add_todo": "todo to-do task list",
    "remember": "remember forget keep mind",
    "system_status": "cpu ram memory battery slow performance usage disk",
    "read_screen": "read screen say text see",
    "explain_screen": "error explain what wrong screen look",
    "set_dark_mode": "dark light theme mode night",
    "set_wireless": "wifi wi-fi wireless bluetooth internet radio",
    "open_settings": "settings setting control panel options",
    "window": "window minimize maximize snap left right screen monitor desktop restore",
    "end_app": "frozen stuck hung responding force",
    "run_command": "git pip npm pytest python install commit test run command",
    "find_file": "where find locate search file document",
    "list_folder": "folder downloads documents desktop show list contents",
    "delete_file": "delete remove trash bin file folder rid",
    "move_file": "move put transfer folder file",
    "copy_file": "copy duplicate backup",
    "rename_file": "rename name call",
    "create_folder": "make create new folder",
    "open_file": "open file document pdf",
}
ALWAYS = ("change_volume", "open_app", "set_timer")      # the router's examples use these


def _words(s: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9-]+", s.lower()):
        for suf in ("ing", "ed", "es", "s"):
            if len(w) > 4 and w.endswith(suf):
                w = w[: -len(suf)]
                break
        out.add(w)
    return out - {"the", "a", "an", "my", "to", "of", "in", "on", "and", "or", "it", "is", "for", "with", "this", "that",
                  "what", "s", "me", "i", "you", "your", "please", "can", "could", "would", "by", "its", "do", "be"}


def shortlist(text: str, registry: Registry, k: int = 10) -> list[str]:
    """The tools that best fit what you said, so the small router model reads ~10 tools instead of all of them:
    a much shorter prompt (faster on a CPU) and fewer wrong picks."""
    said = _words(text)
    scored = []
    for i, (name, tool) in enumerate(registry.tools.items()):
        keys = _words(name.replace("_", " ") + " " + tool.description + " " + SYNONYMS.get(name, ""))
        scored.append((-len(said & keys), i, name))
    picks = [n for s, _, n in sorted(scored) if s < 0][:k]
    return picks + [n for n in ALWAYS if n not in picks and n in registry.tools]


def router_pick_allowed(text: str, tool: str) -> bool:
    pat = TRIGGERS.get(tool)
    return pat is None or re.search(pat, text, re.I) is not None


def parse_router_output(raw: str, registry: Registry) -> tuple[str, dict] | None:
    """Accepts the router's JSON (even with stray text around it) and validates it."""
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    name = str(obj.get("tool", "none")).strip()
    args = obj.get("args") or {}
    if name == "none" or registry.get(name) is None or not isinstance(args, dict):
        return None
    return name, args


class Brain:
    def __init__(self, cfg, registry: Registry, persona: Persona, llm: LLMClient | None = None,
                 retriever=None) -> None:
        self.cfg = cfg
        self.registry = registry
        self.persona = persona
        self.retriever = retriever             # memory retrieval (Milestone 4); None = no memory
        self.on_memory_used = None             # callback(hits) so the face can show what was used
        if llm is None:
            from ..models.provider import ModelRouter
            llm = ModelRouter(cfg)              # retries, fallback models, cloud gate
        self.llm = llm
        self.history: deque = deque(maxlen=12)      # last 6 turns (user + assistant)
        from ..agents.planner import Planner
        self.planner = Planner(cfg, registry, self)

    async def decide(self, text: str) -> Decision:
        if rules.is_stop(text):
            return Decision("stop", "rules")
        from ..agents.planner import PlanError
        try:
            goal = self.planner.wants_model_plan(text)          # "agent: ..." → the model plans
            plan = await (self.planner.from_model(goal) if goal else self.planner.from_words(text))
        except PlanError as e:
            return Decision("refuse", "planner", say=str(e))
        if plan is not None:
            return Decision("plan", "planner", plan=plan)
        hit = rules.match(text)
        if hit:
            return Decision("tool", "rules", hit[0], hit[1])
        if is_chat(text):
            return Decision("chat", "chat")
        try:
            routed = await self.route(text)
        except LLMUnavailable as e:
            log.warning("Router unavailable: %s", e)
            routed = None
        if routed and not router_pick_allowed(text, routed[0]):
            log.info("Router picked %s for %r without a matching word; answering as chat", routed[0], text)
            routed = None
        if routed:
            return Decision("tool", "router", routed[0], routed[1])
        return Decision("chat", "chat")

    async def route(self, text: str) -> tuple[str, dict] | None:
        names = shortlist(text, self.registry, int(self.cfg.get("llm.router_tools", 10)))
        schema = {"type": "object",
                  "properties": {"tool": {"type": "string", "enum": names + ["none"]},
                                 "args": {"type": "object"}},
                  "required": ["tool", "args"]}
        msgs = [{"role": "system", "content": ROUTER_SYSTEM.format(tools=self.registry.describe(names))}]
        for q, a in ROUTER_EXAMPLES:
            msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": json.dumps(a)}]
        msgs.append({"role": "user", "content": text})
        raw = await self.llm.chat(self.cfg.get("llm.router_model", "qwen-0.5b"), msgs,
                                  temperature=0.0, max_tokens=96, json_schema=schema)
        return parse_router_output(raw, self.registry)

    def remember(self, user: str, assistant: str) -> None:
        self.history.append({"role": "user", "content": user})
        self.history.append({"role": "assistant", "content": assistant})

    async def reply_stream(self, text: str) -> AsyncIterator[str]:
        """Streams the conversational reply as filtered, complete sentences."""
        now = dt.datetime.now().strftime("%A %d %B %Y, %I:%M %p")
        system = self.persona.system_prompt() + f"\nCurrent time: {now}."
        if self.retriever is not None:
            import asyncio as _a
            from ..memory.retriever import memory_block
            try:
                hits = await _a.get_running_loop().run_in_executor(None, self.retriever.retrieve, text)
            except Exception:
                log.exception("Memory retrieval failed; answering without memory")
                hits = []
            block = memory_block(hits, int(self.cfg.get("memory.context_chars", 700)))
            if block:
                system += "\n\n" + block
            if hits and self.on_memory_used:
                await self.on_memory_used(hits)
        msgs = [{"role": "system", "content": system}]
        msgs += self.persona.few_shot_messages()
        msgs += list(self.history)
        msgs.append({"role": "user", "content": text})
        buf, spoken = "", []
        limit = self.persona.limit_for(text)
        creative = limit > self.persona.max_sentences
        try:
            async for delta in self.llm.stream(self.cfg.get("llm.agent_model", "qwen-3b"), msgs,
                                               temperature=self.cfg.get("llm.creative_temperature", 0.9) if creative
                                               else self.cfg.get("llm.reply_temperature", 0.7),
                                               max_tokens=self.cfg.get("llm.max_reply_tokens", 220) * (2 if creative else 1)):
                buf += delta
                done, buf = split_sentences(buf)
                for s in done:
                    s = self.persona.filter(s, spoken=False)
                    if s and len(spoken) < limit:
                        spoken.append(s)
                        yield s
                if len(spoken) >= limit:
                    break
            tail = self.persona.filter(buf, spoken=False)
            if tail and len(spoken) < limit:
                spoken.append(tail)
                yield tail
        except LLMUnavailable:
            msg = "My language model isn't running. Start llama-swap and try again."
            spoken.append(msg)
            yield msg
        finally:
            self.remember(text, " ".join(spoken))
