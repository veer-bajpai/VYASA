"""Task manager: real progress, limits, timeouts, retries, dependencies, cancellation, history."""
import asyncio
import json

import pytest
from pydantic import ValidationError

from vyasa.core.events import EventBus
from vyasa.core.models import ActionRequest, ActionResult, TaskRecord, TaskSpec, TaskStatus
from vyasa.core.task_manager import TaskManager, TaskRejected


def spec(title="job", **kw):
    return TaskSpec(title=title, **kw)


async def test_success_result_and_events():
    bus, events = EventBus(), []
    bus.subscribe("task", lambda e: events.append((e["status"], e.get("progress"))))
    tm = TaskManager(bus)

    async def work(h):
        await h.progress(0.0, "starting")
        await h.progress(0.5, "halfway")
        h.checkpoint("half", n=1)
        return 42

    rec = tm.submit(spec(), work)
    done = await tm.wait(rec.id, timeout=2)
    assert done.status == TaskStatus.SUCCEEDED and done.result == 42 and done.progress == 1.0
    assert done.attempts == 1 and done.checkpoints[0].label == "half"
    statuses = [s for s, _ in events]
    assert statuses[0] == "queued" and "running" in statuses and statuses[-1] == "succeeded"
    assert (("running", 0.5) in events)


async def test_progress_is_none_unless_reported():
    tm = TaskManager()

    async def quiet(h):
        return "ok"
    rec = await tm.wait(tm.submit(spec(), quiet).id)
    assert rec.progress is None                 # never invented


async def test_timeout():
    tm = TaskManager()

    async def slow(h):
        await asyncio.sleep(5)
    rec = await tm.wait(tm.submit(spec(timeout_s=0.05), slow).id, timeout=2)
    assert rec.status == TaskStatus.TIMED_OUT and "Timed out" in rec.error


async def test_retries_then_success():
    tm = TaskManager()
    calls = []

    async def flaky(h):
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("transient")
        return "third time"
    rec = await tm.wait(tm.submit(spec(max_retries=2, retry_backoff_s=0), flaky).id, timeout=2)
    assert rec.status == TaskStatus.SUCCEEDED and rec.attempts == 3
    assert [c.label for c in rec.checkpoints] == ["retry", "retry"]


async def test_retries_exhausted_fails():
    tm = TaskManager()

    async def broken(h):
        raise ValueError("always")
    rec = await tm.wait(tm.submit(spec(max_retries=1, retry_backoff_s=0), broken).id, timeout=2)
    assert rec.status == TaskStatus.FAILED and rec.attempts == 2 and rec.error == "always"


async def test_concurrency_limit_respected():
    tm = TaskManager(max_concurrency=2)
    live, peak = [0], [0]

    async def work(h):
        live[0] += 1
        peak[0] = max(peak[0], live[0])
        await asyncio.sleep(0.05)
        live[0] -= 1
    recs = [tm.submit(spec(f"j{i}"), work) for i in range(6)]
    await asyncio.gather(*(tm.wait(r.id, 3) for r in recs))
    assert peak[0] == 2 and tm.peak_running == 2


async def test_dependencies_run_in_order():
    tm = TaskManager(max_concurrency=4)
    order = []

    def step(name, delay):
        async def run(h):
            await asyncio.sleep(delay)
            order.append(name)
        return run
    a = tm.submit(spec("a"), step("a", 0.05))
    b = tm.submit(spec("b", depends_on=(a.id,)), step("b", 0))
    await tm.wait(b.id, 2)
    assert order == ["a", "b"]


async def test_failed_dependency_cancels_dependent():
    tm = TaskManager()

    async def bad(h):
        raise RuntimeError("nope")

    async def never(h):
        raise AssertionError("must not run")
    a = tm.submit(spec("a"), bad)
    b = tm.submit(spec("b", depends_on=(a.id,)), never)
    rec = await tm.wait(b.id, 2)
    assert rec.status == TaskStatus.CANCELLED and "Dependency" in rec.error


async def test_cancel_running_and_cascade():
    tm = TaskManager(max_concurrency=4)
    started = asyncio.Event()

    async def long(h):
        started.set()
        await asyncio.sleep(10)
    parent = tm.submit(spec("parent"), long)
    child = tm.submit(spec("child"), long, parent_id=parent.id)
    dependent = tm.submit(spec("dep", depends_on=(parent.id,)), long)
    await started.wait()
    ids = tm.cancel(parent.id, "User said stop.")
    assert set(ids) == {parent.id, child.id, dependent.id}
    for r in (parent, child, dependent):
        assert (await tm.wait(r.id, 2)).status == TaskStatus.CANCELLED
    assert tm.get(parent.id).error == "User said stop."


async def test_cancel_all_and_reject_while_paused():
    tm = TaskManager(max_concurrency=1)

    async def long(h):
        await asyncio.sleep(10)
    recs = [tm.submit(spec(f"j{i}"), long) for i in range(3)]   # 1 running, 2 queued
    await asyncio.sleep(0.01)
    tm.accepting = False
    assert len(tm.cancel_all()) == 3
    for r in recs:
        assert (await tm.wait(r.id, 2)).status == TaskStatus.CANCELLED
    with pytest.raises(TaskRejected):
        tm.submit(spec(), long)


async def test_unknown_dependency_rejected():
    tm = TaskManager()
    with pytest.raises(TaskRejected):
        tm.submit(spec(depends_on=("t-missing",)), lambda h: asyncio.sleep(0))


async def test_history_written_and_redacted(tmp_path):
    path = tmp_path / "tasks.jsonl"
    tm = TaskManager(history_path=path)

    async def secret(h):
        return {"note": "password is hunter2"}
    await tm.wait(tm.submit(spec("save note"), secret).id, 2)
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert row["status"] == "succeeded" and row["title"] == "save note"
    assert "hunter2" not in path.read_text(encoding="utf-8")


async def test_finished_tasks_findable_within_grace():
    tm = TaskManager(keep_finished=3)               # default 5 s grace

    async def quick(h):
        return 1
    recs = [tm.submit(spec(f"j{i}"), quick) for i in range(6)]
    done = await asyncio.gather(*(tm.wait(r.id, 2) for r in recs))
    assert all(r.status == TaskStatus.SUCCEEDED for r in done)


async def test_old_finished_tasks_pruned_active_kept():
    tm = TaskManager(keep_finished=3, prune_grace_s=0)

    async def quick(h):
        return 1

    async def long(h):
        await asyncio.sleep(10)
    active = tm.submit(spec("still running"), long)
    recs = [tm.submit(spec(f"j{i}"), quick) for i in range(6)]
    await asyncio.sleep(0.1)
    assert all(r.status == TaskStatus.SUCCEEDED for r in recs)   # submit() returns the live record
    assert len(tm.list(active=False)) == 3 and tm.get(active.id) is not None
    tm.cancel(active.id)


def test_models_validate():
    with pytest.raises(ValidationError):
        TaskSpec(title="")
    with pytest.raises(ValidationError):
        TaskSpec(title="x", max_retries=99)
    with pytest.raises(ValidationError):
        TaskRecord(spec=TaskSpec(title="x"), progress=1.5)
    req = ActionRequest(tool="set_volume", args={"level": 3})
    with pytest.raises(ValidationError):
        req.tool = "other"                         # frozen
    r = ActionResult.from_tool({"ok": False, "say": "nope"}, 12)
    assert (r.ok, r.say, r.duration_ms, r.verified) == (False, "nope", 12, None)
