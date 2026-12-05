"""Task manager: every piece of work Vyasa does in the background runs here, so it can be
seen, limited, timed out, retried, cancelled and recorded.

- Concurrency limit (asyncio semaphore, configurable; conservative default of 2). Timers are
  exempt: they only wait, and must never block real work.
- Dependencies: a task waits for the tasks it depends on; if one doesn't succeed, it's cancelled.
- Timeouts and retries with backoff, per task.
- Progress and checkpoints come only from the running code (TaskHandle), never invented.
- Cancellation cascades to child tasks and to tasks that depend on the cancelled one.
- Finished tasks are appended to data/tasks.jsonl (redacted) as task history.

Limitation: work running in a worker thread (blocking Windows calls) can't be interrupted
mid-call; cancelling marks the task cancelled at once and its late result is discarded.
"""
from __future__ import annotations

import asyncio
import logging
import time
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..safety.redact import redact
from .models import Checkpoint, TaskRecord, TaskSpec, TaskStatus

log = logging.getLogger("vyasa.tasks")
PROGRESS_EMIT_INTERVAL_S = 0.25
# Waiting-only work that must not block the concurrency limit: timers sleep, and an agent run
# only coordinates (its tool calls are child tasks that do take slots), so it can't deadlock them.
UNLIMITED_KINDS = {"timer", "agent"}
# The task whose code is running: tasks submitted from inside it become its children, so
# cancelling it (or the kill switch) cancels them too.
current_parent: ContextVar[str | None] = ContextVar("vyasa_current_task", default=None)


class TaskRejected(Exception):
    pass


class TaskHandle:
    """Given to the running task so it can report real progress and save checkpoints."""

    def __init__(self, manager: "TaskManager", record: TaskRecord) -> None:
        self._m = manager
        self.record = record
        self._last_emit = 0.0

    @property
    def id(self) -> str:
        return self.record.id

    async def progress(self, fraction: float | None = None, message: str = "") -> None:
        if fraction is not None:
            self.record.progress = max(0.0, min(1.0, float(fraction)))
        changed_msg = bool(message) and message != self.record.message
        if message:
            self.record.message = message
        now = time.monotonic()
        if changed_msg or fraction in (0, 1) or now - self._last_emit >= PROGRESS_EMIT_INTERVAL_S:
            self._last_emit = now
            await self._m._emit(self.record)

    def checkpoint(self, label: str, **data: Any) -> None:
        self.record.checkpoints.append(Checkpoint(label=label, data=data))


TaskFn = Callable[[TaskHandle], Awaitable[Any]]


class TaskManager:
    def __init__(self, bus=None, max_concurrency: int = 2, history_path: Path | None = None,
                 keep_finished: int = 100, prune_grace_s: float = 5.0) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        self.bus = bus
        self.max_concurrency = max_concurrency
        self.history_path = history_path
        self.keep_finished = keep_finished
        self.prune_grace_s = prune_grace_s       # finished tasks stay findable at least this long
        self.accepting = True
        self._sem = asyncio.Semaphore(max_concurrency)
        self._records: dict[str, TaskRecord] = {}
        self._runners: dict[str, asyncio.Task] = {}
        self._done: dict[str, asyncio.Event] = {}
        self._cancel_reason: dict[str, str] = {}
        self.running_now = 0
        self.peak_running = 0

    # ---------- submit / query ----------
    def submit(self, spec: TaskSpec, fn: TaskFn, parent_id: str | None = None) -> TaskRecord:
        if not self.accepting:
            raise TaskRejected("Vyasa is paused; no new tasks start until you resume.")
        for dep in spec.depends_on:
            if dep not in self._records:
                raise TaskRejected(f"Unknown dependency {dep}.")
        rec = TaskRecord(spec=spec, parent_id=parent_id or current_parent.get())
        self._records[rec.id] = rec
        self._done[rec.id] = asyncio.Event()
        self._runners[rec.id] = asyncio.create_task(self._run(rec, fn), name=f"vyasa-task-{rec.id}")
        return rec

    def get(self, task_id: str) -> TaskRecord | None:
        return self._records.get(task_id)

    def list(self, active: bool | None = None, kind: str | None = None) -> list[TaskRecord]:
        recs = list(self._records.values())
        if active is not None:
            recs = [r for r in recs if (not r.status.finished) == active]
        if kind:
            recs = [r for r in recs if r.spec.kind == kind]
        return sorted(recs, key=lambda r: r.created)

    async def wait(self, task_id: str, timeout: float | None = None) -> TaskRecord:
        """Wait for a task to finish. Call it while the task is known (normally right after
        submit); the references held here survive the in-memory pruning of finished tasks."""
        if task_id not in self._records:
            raise KeyError(f"Unknown or already-pruned task {task_id}; see data/tasks.jsonl")
        rec, done = self._records[task_id], self._done[task_id]
        await asyncio.wait_for(done.wait(), timeout)
        return rec

    # ---------- cancellation ----------
    def cancel(self, task_id: str, reason: str = "Cancelled.", cascade: bool = True) -> list[str]:
        rec = self._records.get(task_id)
        if rec is None or rec.status.finished:
            return []
        self._cancel_reason[task_id] = reason
        cancelled = [task_id]
        runner = self._runners.get(task_id)
        if runner and not runner.done():
            runner.cancel()
        if cascade:
            for other in list(self._records.values()):
                if other.status.finished or other.id in cancelled:
                    continue
                if other.parent_id == task_id or task_id in other.spec.depends_on:
                    cancelled += self.cancel(other.id, f"{reason} (parent or dependency cancelled)")
        return cancelled

    def cancel_all(self, reason: str = "Stopped by the kill switch.", kind: str | None = None) -> list[str]:
        out: list[str] = []
        for rec in self.list(active=True, kind=kind):
            out += self.cancel(rec.id, reason, cascade=False)
        return out

    # ---------- running ----------
    async def _run(self, rec: TaskRecord, fn: TaskFn) -> None:
        spec = rec.spec
        try:
            await self._emit(rec)                    # "queued" is always the first event
            for dep in spec.depends_on:
                dep_rec = await self.wait(dep)
                if dep_rec.status != TaskStatus.SUCCEEDED:
                    await self._finish(rec, TaskStatus.CANCELLED,
                                       error=f"Dependency '{dep_rec.spec.title}' {dep_rec.status.value}.")
                    return
            if spec.kind in UNLIMITED_KINDS:         # timers only sleep: they never take a work slot
                await self._attempts(rec, fn)
                return
            async with self._sem:
                self.running_now += 1
                self.peak_running = max(self.peak_running, self.running_now)
                try:
                    await self._attempts(rec, fn)
                finally:
                    self.running_now -= 1
        except asyncio.CancelledError:
            await self._finish(rec, TaskStatus.CANCELLED, error=self._cancel_reason.get(rec.id, "Cancelled."))
        except Exception as e:                       # a bug in the manager itself: never lose the task
            log.exception("Task %s crashed in the manager", rec.id)
            await self._finish(rec, TaskStatus.FAILED, error=f"Internal error: {e!r}")

    async def _attempts(self, rec: TaskRecord, fn: TaskFn) -> None:
        spec = rec.spec
        while True:
            rec.attempts += 1
            rec.status = TaskStatus.RUNNING
            rec.started = rec.started or time.time()
            rec.error = ""
            await self._emit(rec)
            handle = TaskHandle(self, rec)
            try:
                if spec.timeout_s is None:
                    result = await fn(handle)
                else:
                    result = await asyncio.wait_for(fn(handle), spec.timeout_s)
                if rec.progress is not None:
                    rec.progress = 1.0
                await self._finish(rec, TaskStatus.SUCCEEDED, result=result)
                return
            except asyncio.TimeoutError:
                if spec.retry_on_timeout and rec.attempts <= spec.max_retries:
                    await self._retrying(rec, f"Timed out after {spec.timeout_s:g} s")
                    continue
                await self._finish(rec, TaskStatus.TIMED_OUT, error=f"Timed out after {spec.timeout_s:g} s.")
                return
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if rec.attempts <= spec.max_retries:
                    await self._retrying(rec, str(e) or e.__class__.__name__)
                    continue
                await self._finish(rec, TaskStatus.FAILED, error=str(e) or e.__class__.__name__)
                return

    async def _retrying(self, rec: TaskRecord, why: str) -> None:
        rec.message = f"Retrying ({rec.attempts}/{rec.spec.max_retries}): {why}"
        rec.checkpoints.append(Checkpoint(label="retry", data={"attempt": rec.attempts, "error": why}))
        await self._emit(rec)
        await asyncio.sleep(rec.spec.retry_backoff_s * rec.attempts)

    async def _finish(self, rec: TaskRecord, status: TaskStatus, result: Any = None, error: str = "") -> None:
        if rec.status.finished:
            return
        rec.status, rec.finished = status, time.time()
        rec.result, rec.error = result, error
        if status == TaskStatus.SUCCEEDED and not rec.message:
            rec.message = "Done."
        await self._emit(rec)
        self._write_history(rec)
        self._done[rec.id].set()
        self._runners.pop(rec.id, None)
        self._prune()

    # ---------- events, history ----------
    async def _emit(self, rec: TaskRecord) -> None:
        if self.bus is not None:
            await self.bus.emit("task", **rec.public())

    def _write_history(self, rec: TaskRecord) -> None:
        if self.history_path is None:
            return
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            row = redact(rec.public())
            row["result"] = redact(rec.result if isinstance(rec.result, (str, dict, list)) else repr(rec.result))
            from .jsonlog import append_jsonl
            append_jsonl(self.history_path, row)
        except OSError:
            log.exception("Couldn't write task history")

    def _prune(self) -> None:
        """Keep only the newest `keep_finished` finished tasks in memory (history is on disk)."""
        cutoff = time.time() - self.prune_grace_s
        finished = sorted((r for r in self._records.values() if r.status.finished),
                          key=lambda r: r.finished or 0)
        finished = [r for r in finished if (r.finished or 0) <= cutoff] + \
                   [r for r in finished if (r.finished or 0) > cutoff]
        for r in finished[:max(0, len(finished) - self.keep_finished)]:
            if (r.finished or 0) > cutoff:
                break
            self._records.pop(r.id, None)
            self._done.pop(r.id, None)
            self._cancel_reason.pop(r.id, None)
