"""Runs plans. One run at a time (the queue); inside a run, steps run as soon as the steps they
depend on have succeeded, up to the task manager's concurrency limit.

- Every step goes through Vyasa.run_tool: the same gateway, tiers, approvals and audit as a
  command you give directly, tagged with the agent that asked.
- Steps that use the real mouse/keyboard/focus share one `ui` lock, and Vyasa's browser has a
  `browser` lock, so two agents never fight over the cursor. Other steps really run in parallel.
- A failed step skips the steps that depend on it; independent steps go on. If you decline a
  step, the rest of the run stops.
- The run is a task in the task manager, and its tool calls are its children: cancelling the
  run, or the kill switch, stops everything still running.
- Everything the swarm view shows comes from the `agent_run` events emitted here.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict
from pathlib import Path

from ..core.models import TaskSpec, TaskStatus
from ..core.task_manager import TaskRejected, current_parent
from ..safety import Tier
from ..safety.redact import redact
from .contracts import AgentRun, Plan, StepStatus
from .registry import lock_for

log = logging.getLogger("vyasa.agents")
KEEP_RUNS = 20


class AgentRunner:
    def __init__(self, vyasa, history_path: Path | None = None) -> None:
        self.v = vyasa
        self.history_path = history_path
        self.runs: OrderedDict[str, AgentRun] = OrderedDict()
        self.task_ids: dict[str, str] = {}
        self._queue_lock = asyncio.Lock()
        self._locks: dict[str, asyncio.Lock] = {"ui": asyncio.Lock(), "browser": asyncio.Lock()}
        self.timeout_s = float(vyasa.cfg.get("agents.run_timeout_s", 300))

    # ---------- public ----------
    def list(self) -> list[dict]:
        return [r.public() for r in reversed(self.runs.values())]

    def get(self, run_id: str) -> AgentRun | None:
        return self.runs.get(run_id)

    def cancel(self, run_id: str) -> bool:
        tid = self.task_ids.get(run_id)
        return bool(tid and self.v.tasks.cancel(tid, "Cancelled by you."))

    async def run(self, plan: Plan, remote: bool = False) -> AgentRun:
        """Queues the plan, runs it, and returns the finished run (the summary is spoken)."""
        run = AgentRun(plan=plan)
        self._keep(run)
        await self._emit(run)
        try:
            rec = self.v.tasks.submit(TaskSpec(title=f"Plan: {plan.goal[:80]}", kind="agent", owner="agents",
                                               timeout_s=self.timeout_s, meta={"run": run.id}),
                                      lambda handle: self._run(run, remote, handle))
        except TaskRejected as e:
            run.status, run.summary = "cancelled", str(e)
            await self._finish(run)
            await self.v.speak(run.summary)
            return run
        self.task_ids[run.id] = rec.id
        rec = await self.v.tasks.wait(rec.id)
        if not run.finished:                        # cancelled, timed out or crashed from outside
            for st in run.steps.values():
                if not st.status.finished:
                    st.status, st.finished = StepStatus.CANCELLED, time.time()
            run.status = "cancelled"
            run.summary = {TaskStatus.TIMED_OUT: "The plan took too long, so I stopped it."}.get(
                rec.status, "I stopped the plan." if rec.status == TaskStatus.CANCELLED
                else "The plan failed. The details are in the log.")
            if rec.status == TaskStatus.FAILED:
                log.error("Agent run %s failed: %s", run.id, rec.error)
                run.status = "failed"
            await self._finish(run)
        await self.v.speak(run.summary)
        return run

    # ---------- running ----------
    async def _run(self, run: AgentRun, remote: bool, handle) -> str:
        async with self._queue_lock:                # one plan at a time; later ones wait their turn
            current_parent.set(handle.id)           # tool calls become children of this task
            plan = run.plan
            if plan.needs_approval:
                run.status = "awaiting_approval"
                await self._emit(run)
                prompt = f"Here's my plan: {plan.describe()}. Shall I go ahead?"
                ok = await self.v._ask_approval("agent_plan", {"goal": plan.goal, "steps": plan.describe()},
                                                int(Tier.RISKY), prompt, remote)
                if ok is None:
                    run.status, run.summary = "declined", "I won't run that plan."
                    for st in run.steps.values():
                        st.status = StepStatus.CANCELLED
                    await self._finish(run)
                    return run.summary
            run.status = "running"
            await self._emit(run)
            done = {s.id: asyncio.Event() for s in plan.steps}
            stop = asyncio.Event()                  # set when you decline a step
            await asyncio.gather(*(self._step(run, s, done, stop, remote, handle) for s in plan.steps))
            self._summarise(run, declined=stop.is_set())
            await self._finish(run)
            return run.summary

    async def _step(self, run: AgentRun, step, done: dict, stop: asyncio.Event, remote: bool, handle) -> None:
        st = run.steps[step.id]
        try:
            for d in step.depends_on:
                await done[d].wait()
            if stop.is_set():
                st.status = StepStatus.CANCELLED
                return
            failed = [d for d in step.depends_on if run.steps[d].status != StepStatus.SUCCEEDED]
            if failed:
                st.status = StepStatus.SKIPPED
                st.result = f"Skipped because step {failed[0][1:]} didn't succeed."
                return
            lock = self._locks.get(lock_for(step.tool, step.args) or "")
            if lock is not None and lock.locked():
                st.status = StepStatus.WAITING
                await self._emit(run)
            async with (lock if lock is not None else _nolock()):
                if stop.is_set():
                    st.status = StepStatus.CANCELLED
                    return
                st.status, st.started = StepStatus.RUNNING, time.time()
                await self._emit(run, step=step.id)
                await handle.progress(None, f"{step.agent}: {step.say or step.tool}")
                out = await self.v.run_tool(step.tool, dict(step.args), remote=remote, announce=False,
                                            requested_by=step.agent)
            st.result, st.verified = out.say, out.verified
            st.status = {"succeeded": StepStatus.SUCCEEDED, "refused": StepStatus.REFUSED,
                         "declined": StepStatus.REFUSED, "cancelled": StepStatus.CANCELLED}.get(
                out.status, StepStatus.FAILED)
            if out.status == "declined":
                stop.set()                          # you said no: don't carry on with the rest
        except asyncio.CancelledError:
            st.status = StepStatus.CANCELLED
            raise
        finally:
            st.finished = time.time()
            done[step.id].set()
            await self._emit(run, step=step.id)

    def _summarise(self, run: AgentRun, declined: bool = False) -> None:
        steps = [(s, run.steps[s.id]) for s in run.plan.steps]
        ok = [x for x in steps if x[1].status == StepStatus.SUCCEEDED]
        n = len(steps)
        unverified = sum(1 for _, st in ok if st.verified is False)
        tail = f" I couldn't confirm {unverified} of them worked." if unverified else ""
        if len(ok) == n:
            run.status = "succeeded"
            last = steps[-1][1].result
            run.summary = (f"All {n} steps done." if n > 1 else "Done.") + tail + \
                (f" {last}" if last and steps[-1][0].tool in _READS else "")
            return
        first_bad = next((s, st) for s, st in steps if st.status != StepStatus.SUCCEEDED)
        if declined:
            run.status = "partial" if ok else "cancelled"
            run.summary = f"I stopped after {len(ok)} of {n} steps, as you said no."
            return
        run.status = "partial" if ok else "failed"
        what = first_bad[0].say or first_bad[0].tool.replace("_", " ")
        run.summary = f"I did {len(ok)} of {n} steps. “{what}” didn't work: {first_bad[1].result}".strip() + tail

    # ---------- events, history ----------
    async def _emit(self, run: AgentRun, step: str | None = None) -> None:
        await self.v.bus.emit("agent_run", step=step, **run.public())

    async def _finish(self, run: AgentRun) -> None:
        run.finished = time.time()
        await self._emit(run)
        if self.history_path is None:
            return
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            from ..core.jsonlog import append_jsonl
            append_jsonl(self.history_path, redact(run.public()))
        except OSError:
            log.exception("Couldn't write agent history")

    def _keep(self, run: AgentRun) -> None:
        self.runs[run.id] = run
        while len(self.runs) > KEEP_RUNS:
            old, _ = self.runs.popitem(last=False)
            self.task_ids.pop(old, None)


_READS = {"get_time", "system_status", "list_todos", "recall", "read_page", "read_screen", "explain_screen",
          "list_windows", "list_controls", "list_tasks"}


class _nolock:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *a):
        return False
