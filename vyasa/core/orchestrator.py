"""The main loop: trigger -> listen -> decide -> (confirm) -> act -> speak -> follow-up."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import AsyncIterator

from ..brain import Brain
from ..config import Config
from ..persona import Persona
from ..safety import ApprovalError, SafetyGate, Tier, is_yes
from ..tools import ToolContext, ToolError, registry
from .events import EventBus
from .latency import LatencyLog
from .models import ActionResult, TaskSpec, TaskStatus
from .state import State, StateMachine
from .task_manager import TaskManager, TaskRejected

log = logging.getLogger("vyasa")


def _summary(tool: str, args: dict) -> str:
    """Short, human description of a tool call for conversation summaries."""
    vals = [str(v) for k, v in args.items() if k not in ("question",) and v not in ("", None, 0)]
    return (tool.replace("_", " ") + (" " + " ".join(vals[:2]) if vals else "")).strip()


async def _one(text: str) -> AsyncIterator[str]:
    yield text


@dataclass
class StepOutcome:
    """What happened to one action at the gateway. status: succeeded, failed, refused,
    declined or cancelled."""
    ok: bool
    status: str
    say: str
    result: ActionResult | None = None

    @property
    def verified(self) -> bool | None:
        return self.result.verified if self.result else None


class Vyasa:
    def __init__(self, cfg: Config, io, bus: EventBus | None = None, brain: Brain | None = None) -> None:
        self.cfg = cfg
        self.bus = bus or EventBus()
        self.state = StateMachine(self.bus)
        self.persona = Persona(cfg.get("user.address", "sir"))
        self.registry = registry
        self.brain = brain or Brain(cfg, registry, self.persona)
        self.safety = SafetyGate(cfg.allowlists, cfg.data_dir / "audit.jsonl",
                                 float(cfg.get("safety.approval_ttl_s", 30)))
        self.latency = LatencyLog(cfg.data_dir / "latency.jsonl")
        self.tasks = TaskManager(self.bus, max_concurrency=int(cfg.get("tasks.max_concurrency", 2)),
                                 history_path=cfg.data_dir / "tasks.jsonl")
        from ..memory.manager import MemoryManager
        from ..memory.retriever import Retriever
        from ..vision.service import VisionService
        self.vision = VisionService(cfg, self.bus, self.brain.llm, self.persona)
        self.memory = MemoryManager(cfg, self.bus)
        self.retriever = Retriever(self.memory.store)
        if getattr(self.brain, "retriever", None) is None:
            self.brain.retriever = self.retriever if self.memory.enabled else None
        self.brain.on_memory_used = self._on_memory_used
        if hasattr(self.brain.llm, "approver"):                   # cloud requests need your approval
            self.brain.llm.approver = self._approve_cloud
            self.brain.llm.audit = lambda name, args: self.safety.audit(name, args, 2, args.get("outcome", ""))
        from ..computer.controller import ComputerController
        self.computer = ComputerController(cfg, self.bus, self.vision)
        from ..agents.runner import AgentRunner
        self.agents = AgentRunner(self, cfg.data_dir / "agent_runs.jsonl")
        self.ctx = ToolContext(cfg, self.bus, self.persona, self.tasks, self.vision, self.memory, self.retriever,
                               self.computer, llm=self.brain.llm)
        from ..safety.autopilot import Autopilot
        from .turns import TurnLog
        self.autopilot = Autopilot(cfg.data_dir / "autopilot.json")
        self.turns = TurnLog(cfg.data_dir / "turns.jsonl", self.bus)
        self.ack_after_s = float(cfg.get("voice.ack_after_s", 2.5))
        self.ack_phrase = str(cfg.get("voice.ack_phrase", "One moment."))
        self._session: list[dict] = []
        self._last_turn = 0.0
        self.session_gap_s = float(cfg.get("memory.session_gap_minutes", 10)) * 60
        self.io = io
        self.follow_up_s = float(cfg.get("voice.follow_up_window_s", 8))
        self._speak_lock = asyncio.Lock()
        self._approval_lock = asyncio.Lock()      # parallel agent steps ask one at a time
        self._busy = False
        self.running = True
        self.bus.subscribe("announce", self._on_announce)
        self.bus.subscribe("kill", self._on_kill)

    # ---------- speaking ----------
    async def speak(self, text_or_stream, route: str = "") -> bool:
        stream = _one(self.persona.say(text_or_stream)) if isinstance(text_or_stream, str) else text_or_stream
        if not isinstance(text_or_stream, str) and getattr(self.io, "wants_ack", False) and self.ack_after_s > 0:
            stream = self._acked(stream)

        async def marked() -> AsyncIterator[str]:
            first = True
            async for s in stream:
                if first:
                    self.latency.mark("first_token")
                    first = False
                await self.bus.emit("say", text=s)
                yield s

        async with self._speak_lock:
            await self.state.set(State.SPEAKING)
            interrupted = await self.io.speak(marked())
        if interrupted:
            await self.bus.emit("log", text="Interrupted.")
        return interrupted

    async def _acked(self, stream: AsyncIterator[str]) -> AsyncIterator[str]:
        """If the model hasn't produced its first sentence after a moment, say "One moment." so you know
        you were heard (after jarvis)."""
        it = stream.__aiter__()
        first = asyncio.ensure_future(it.__anext__())
        try:
            done, _ = await asyncio.wait({first}, timeout=self.ack_after_s)
            if not done and self.ack_phrase:
                yield self.ack_phrase
            try:
                sentence = await first
            except StopAsyncIteration:
                return
            yield sentence
            async for sentence in it:
                yield sentence
        finally:
            if not first.done():
                first.cancel()

    async def _on_announce(self, event: dict) -> None:
        """Timers and other things Vyasa says on its own, when it's not mid-conversation."""
        while self._busy:
            await asyncio.sleep(0.5)
        await self.io.chime("done")
        await self.speak(event["text"])
        await self.state.set(State.IDLE)

    async def _on_memory_used(self, hits) -> None:
        await self.bus.emit("memory_used", items=[{"id": h.memory.id, "text": h.memory.text, "why": h.why}
                                                   for h in hits])

    async def _approve_cloud(self, preview) -> bool:
        frozen = await self._ask_approval("cloud_request", {"model": preview.model, "chars": preview.chars},
                                          int(Tier.RISKY), preview.describe(), False)
        return frozen is not None

    def flush_session(self) -> None:
        """Saves one short, non-sensitive summary of the conversation that just ended."""
        if self._session and self.memory.enabled:
            try:
                self.memory.record_episode(self._session)
            except Exception:
                log.exception("Couldn't save the conversation summary")
        self._session = []

    async def load_memory_extras(self) -> None:
        """Purges expired memories and loads the optional meaning-search model in the background."""
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(None, self.memory.purge)
            from ..memory.embeddings import select_embedder
            emb = await loop.run_in_executor(None, select_embedder, self.cfg)
            if emb is not None:
                self.memory.embedder = emb
                self.retriever.embedder = emb
                await self.bus.emit("log", text="Meaning-based memory search is on.")
        except Exception:
            log.exception("Memory start-up tasks failed; memory still works with keyword search")

    async def _on_kill(self, event: dict) -> None:
        self.safety.paused = not self.safety.paused
        if hasattr(self.io, "cancel_speech"):
            self.io.cancel_speech()
        self.tasks.accepting = not self.safety.paused
        if self.safety.paused:
            n = self.safety.approvals.cancel_all()      # nothing waiting for approval can run later
            if n:
                await self.bus.emit("approval", status="cancelled", count=n)
            stopped = self.tasks.cancel_all("Stopped by the kill switch.")
            if stopped:
                await self.bus.emit("log", text=f"Kill switch stopped {len(stopped)} running task(s).")
        if self.safety.paused:
            await self.state.set(State.MUTED)
            await self.bus.emit("log", text="Kill switch on: all actions blocked.")
        else:
            await self.state.set(State.IDLE)
            await self.bus.emit("log", text="Kill switch off.")

    # ---------- one request ----------
    async def handle(self, text: str, remote: bool = False) -> None:
        """One request, with an error boundary: an unexpected failure is logged, spoken
        plainly, and Vyasa returns to idle instead of crashing."""
        self.turns.begin(text)
        try:
            await self._handle(text, remote)
            turn = self.turns.end()
            if turn is not None:
                await self.bus.emit("turn", **turn)
        except asyncio.CancelledError:
            self.turns.end("cancelled")
            raise
        except Exception:
            log.exception("Turn failed for %r", text)
            turn = self.turns.end("failed")
            if turn is not None:
                await self.bus.emit("turn", **turn)
            await self.bus.emit("log", text="Something went wrong; details are in the console log.")
            try:
                await self.state.set(State.ERROR)
                await self.io.chime("error")
                await self.speak("Something went wrong on my side. The details are in the log.")
            except Exception:
                log.exception("Could not report the error")

    async def _handle(self, text: str, remote: bool, _from_routine: bool = False) -> None:
        now = time.time()
        if self._session and now - self._last_turn > self.session_gap_s:
            self.flush_session()
        self._last_turn = now
        await self.bus.emit("heard", text=text)
        await self.state.set(State.THINKING)
        routine = None if _from_routine or not self.memory.enabled else self.memory.match_routine(text)
        if routine is not None:                            # a routine you taught: run its action,
            action = routine.data.get("action", "")        # through the same decide + safety path
            await self.bus.emit("log", text=f"Routine “{routine.data.get('trigger')}” → {action}")
            self._session.append({"summary": f"ran the routine “{routine.data.get('trigger')}”", "ts": now})
            await self._handle(action, remote, _from_routine=True)
            return
        d = await self.brain.decide(text)
        route = d.route
        if d.kind == "stop":
            await self.speak("Very well.")
        elif d.kind == "refuse":
            await self.speak(d.say)
        elif d.kind == "plan":
            await self.bus.emit("log", text=f"Plan ({d.plan.source}): {d.plan.describe()}")
            run = await self.agents.run(d.plan, remote=remote)
            self._session.append({"summary": f"ran a {len(d.plan.steps)}-step plan ({run.status})", "ts": now})
        elif d.kind == "tool":
            await self.run_tool(d.tool, d.args, remote=remote)
            self._session.append({"summary": _summary(d.tool, d.args), "ts": now})
        else:
            await self.speak(self.brain.reply_stream(text))
            self._session.append({"summary": f"asked “{text[:60]}”", "ts": now})
            if self.memory.enabled:                        # candidate facts go to the review queue
                try:
                    found = await asyncio.get_running_loop().run_in_executor(None, self.memory.learn_from, text)
                    if any(o.status == "pending" for o in found):
                        await self.bus.emit("log", text="New memory suggestion waiting for review.")
                except Exception:
                    log.exception("Memory extraction failed")
        self.latency.finish_turn(text, route)

    async def _ask_approval(self, name: str, args: dict, tier: int, prompt: str, remote: bool) -> dict | None:
        """Creates an approval bound to this exact action, asks by voice and on the face, and
        returns the frozen arguments if (and only if) the approval is valid when used.
        Only one approval is asked at a time, so parallel agent steps can't talk over each other."""
        async with self._approval_lock:
            if self.safety.paused:
                return None
            return await self._ask_approval_locked(name, args, tier, prompt, remote)

    async def _ask_approval_locked(self, name: str, args: dict, tier: int, prompt: str,
                                   remote: bool) -> dict | None:
        approvals = self.safety.approvals
        ap = approvals.request(name, args, prompt)
        await self.bus.emit("approval", **ap.public())
        await self.state.set(State.CONFIRM, tool=name)
        await self.io.chime("confirm")
        await self.speak(prompt)
        await self.state.set(State.CONFIRM, tool=name)      # stays amber while waiting; mic is open
        listen = asyncio.create_task(self.io.listen(no_speech_timeout=min(8.0, approvals.ttl_s)))
        waiters = {listen} | ({ap.future} if ap.future is not None else set())
        done, _ = await asyncio.wait(waiters, timeout=approvals.ttl_s, return_when=asyncio.FIRST_COMPLETED)
        if listen in done and ap.status == "pending":
            answer = listen.result()
            approvals.resolve(ap.id, is_yes(answer), via="remote voice" if remote else "voice")
        elif not listen.done():
            listen.cancel()
            try:
                await listen
            except (asyncio.CancelledError, Exception):
                pass
        try:
            frozen = approvals.consume(ap.id, name, args)
        except ApprovalError as e:
            outcome = "expired" if "expired" in str(e) else "declined"
            self.safety.audit(name, args, tier, outcome, f"{e} (approval {ap.id})", remote)
            await self.bus.emit("approval", **ap.public())
            await self.speak("Cancelled." if outcome == "declined" else str(e))
            return None
        await self.bus.emit("approval", **ap.public())
        self.safety.audit(name, args, tier, "approved", f"approval {ap.id} via {ap.via}", remote)
        return frozen

    async def run_tool(self, name: str, args: dict, remote: bool = False, announce: bool = True,
                       requested_by: str = "user") -> StepOutcome:
        """The one gateway every action goes through, whoever asked (you or an agent).
        With announce=False (agent steps) results aren't spoken, but approvals still are."""
        info: dict = {}
        out = await self._run_tool(name, args, remote, announce, requested_by, info)
        self.turns.step(name, out.status, out.say, info.get("app", ""), info.get("autopilot", False))
        return out

    async def _run_tool(self, name: str, args: dict, remote: bool, announce: bool, requested_by: str,
                        info: dict) -> StepOutcome:
        tag = "" if requested_by == "user" else f"[agent {requested_by}] "

        def audit(tier, outcome, detail=""):
            self.safety.audit(name, args, tier, outcome, tag + (detail or ""), remote)

        async def report(out: StepOutcome, error: bool = False) -> StepOutcome:
            if announce:
                if error:
                    await self.state.set(State.ERROR)
                    await self.io.chime("error")
                await self.speak(out.say)
            return out

        tool = self.registry.get(name)
        if tool is None:
            return await report(StepOutcome(False, "refused", "I don't have a tool for that yet."))
        call_tier = None
        try:
            args = self.registry.coerce(tool, args)
            preview = tool.preview(self.ctx, **args) if tool.preview else ""
            if tool.plan:                       # per-call risk + exact preview + pinned target
                await self.state.set(State.ACTING, tool=name)
                p = await tool.plan(self.ctx, **{k: v for k, v in args.items() if not k.startswith("_")})
                call_tier, preview = p.tier, p.preview
                info["app"] = getattr(p, "app", "") or ""
                if int(call_tier) >= int(Tier.RISKY) and not self.safety.paused and self.autopilot.allows(name, p):
                    call_tier, info["autopilot"] = Tier.REVERSIBLE, True      # a trusted app: no card for this
                    tag += "[autopilot] "
                if info["app"]:
                    self.autopilot.note(info["app"], bool(info.get("autopilot")))
                args = {**args, **(getattr(p, "args", None) or {}), "_pin": p.pin}   # resolved args, then the gate checks
                                                                                       # them; approval binds to this target
        except ToolError as e:
            audit(tool.tier, "refused", str(e))
            return await report(StepOutcome(False, "refused", str(e)))
        decision = self.safety.decide(tool, args, preview, call_tier)
        await self.bus.emit("action", tool=name, args=args, tier=tool.tier, status="checking", by=requested_by,
                            app=info.get("app", ""), autopilot=bool(info.get("autopilot")))
        if decision.action == "refuse":
            audit(tool.tier, "refused", decision.reason)
            return await report(StepOutcome(False, "refused", decision.reason))
        if decision.action == "confirm":
            prompt = decision.prompt if requested_by == "user" else f"{requested_by.title()} agent: {decision.prompt}"
            frozen = await self._ask_approval(name, args, tool.tier, prompt, remote)
            if frozen is None:                          # declined or expired (already spoken)
                return StepOutcome(False, "declined", "You declined that step.")
            args = frozen
            if self.safety.paused:                      # kill switch pressed while we waited
                audit(tool.tier, "refused", "paused after approval")
                return await report(StepOutcome(False, "refused", "I'm paused, so I didn't do it."))
        await self.state.set(State.ACTING, tool=name)
        result, status = await self._execute(tool, args)
        if status != TaskStatus.SUCCEEDED or result is None:
            say = {TaskStatus.TIMED_OUT: "That took too long, so I stopped waiting.",
                   TaskStatus.CANCELLED: "Stopped."}.get(status, "That didn't work. The details are in the log.")
            audit(tool.tier, status.value, say)
            kind = "cancelled" if status == TaskStatus.CANCELLED else "failed"
            return await report(StepOutcome(False, kind, say), error=True)
        if not result.ok:                                   # the tool reported a plain failure
            audit(tool.tier, "failed", result.say)
            return await report(StepOutcome(False, "failed", result.say or "That didn't work.", result),
                                error=True)
        outcome = "done" if result.verified is not False else "unverified"
        audit(tool.tier, outcome, f"{result.say} ({result.duration_ms} ms, verified={result.verified})")
        await self.bus.emit("action", tool=name, args=args, tier=tool.tier, status=outcome,
                            result=result.say, verified=result.verified, by=requested_by)
        say = result.say or "Done."
        if result.verified is False:
            # Joined to the first sentence so the two-sentence speech limit can't drop the warning.
            first = re.split(r"(?<=[.!?])\s+", say.strip())[0].rstrip(".!?")
            say = f"{first}, but I couldn't confirm it worked."
        return await report(StepOutcome(True, "succeeded", say, result))

    async def _execute(self, tool, args: dict) -> tuple[ActionResult | None, TaskStatus]:
        """Runs one tool call as a task: timeout, kill-switch cancellation, timing, and the
        tool's own post-action check."""
        async def job(handle) -> ActionResult:
            t0 = asyncio.get_running_loop().time()
            try:
                raw = await self.registry.call(tool.name, args, self.ctx)
            except ToolError as e:
                return ActionResult(ok=False, say=str(e), error="ToolError")
            ms = round((asyncio.get_running_loop().time() - t0) * 1000)
            res = ActionResult.from_tool(raw, ms)
            if tool.verify and res.ok:
                handle.checkpoint("verify")
                try:
                    res.verified = bool(await asyncio.get_running_loop().run_in_executor(
                        None, lambda: tool.verify(self.ctx, args, raw if isinstance(raw, dict) else {})))
                except Exception:
                    log.exception("Verification of %s failed to run", tool.name)
                    res.verified = False
            return res

        try:
            rec = self.tasks.submit(TaskSpec(title=tool.name.replace("_", " "), kind="tool",
                                             timeout_s=tool.timeout_s, meta={"tool": tool.name}), job)
        except TaskRejected:
            return None, TaskStatus.CANCELLED
        rec = await self.tasks.wait(rec.id)
        if rec.status == TaskStatus.FAILED:
            log.error("Tool %s failed: %s", tool.name, rec.error)
        return (rec.result if rec.status == TaskStatus.SUCCEEDED else None), rec.status

    # ---------- main loop ----------
    async def run(self) -> None:
        await self.io.start()
        await self.state.set(State.IDLE)
        await self.bus.emit("log", text="Vyasa is ready.")
        asyncio.create_task(self.load_memory_extras())
        while self.running:
            source = await self.io.wait_for_trigger()
            self._busy = source != "text"       # typing mode is only busy once a line arrives
            try:
                if source != "text":
                    if self.safety.paused:
                        await self.speak("I'm paused. Press the kill switch again to resume.")
                        continue
                    self.latency.start_turn()
                    await self.state.set(State.LISTENING)
                    await self.io.chime("wake")
                text = await self.io.listen()
                if text is None:
                    continue
                while self._busy and source == "text":   # a web command is running
                    await asyncio.sleep(0.1)
                self._busy = True
                if text.lower() in ("quit", "exit") and source == "text":
                    self.running = False
                    break
                await self.handle(text)
                while self.io.supports_follow_up and not self.safety.paused \
                        and getattr(self.io, "follow_up_ok", lambda: True)():
                    await self.state.set(State.LISTENING)
                    self.latency.start_turn()
                    text = await self.io.listen(no_speech_timeout=self.follow_up_s)
                    if text is None:
                        break
                    await self.handle(text)
            finally:
                self._busy = False
                if self.state.state != State.MUTED:
                    await self.state.set(State.IDLE)
        self.flush_session()
        await self.io.stop()
