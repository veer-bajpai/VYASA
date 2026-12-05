"""Milestone 2 integration: tool calls as tasks, timers as tasks, kill switch, API and WS."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from vyasa.api.server import create_app
from vyasa.brain import Brain
from vyasa.core.events import EventBus
from vyasa.core.models import TaskStatus
from vyasa.core.orchestrator import Vyasa
from vyasa.persona import Persona
from vyasa.tools import registry

from .conftest import FakeIO, FakeLLM


def make(cfg, answers=None):
    io = FakeIO(answers)
    return Vyasa(cfg, io, EventBus(), Brain(cfg, registry, Persona("sir"), FakeLLM())), io


@pytest.fixture
def patch_tool(monkeypatch):
    def apply(name, fn=None, **attrs):
        t = registry.get(name)
        if fn is not None:
            monkeypatch.setattr(t, "fn", fn)
        for k, v in attrs.items():
            monkeypatch.setattr(t, k, v)
        return t
    return apply


async def test_tool_call_is_a_recorded_task(cfg):
    v, io = make(cfg)
    events = []
    v.bus.subscribe("task", lambda e: events.append((e["kind"], e["status"])))
    await v.handle("take a note: tasks work")
    assert io.spoken == ["Noted."]
    assert ("tool", "queued") in events and ("tool", "succeeded") in events
    rec = v.tasks.list(kind="tool")[-1]
    assert rec.status == TaskStatus.SUCCEEDED and rec.result.duration_ms >= 0
    assert (cfg.data_dir / "tasks.jsonl").exists()


async def test_verified_result_recorded(cfg):
    v, io = make(cfg)
    await v.handle("add buy an SSD to my todo list")
    assert v.safety.recent()[-1]["outcome"] == "done"
    assert "verified=True" in v.safety.recent()[-1]["detail"]


async def test_failed_verification_is_said(cfg, patch_tool):
    patch_tool("add_todo", verify=lambda ctx, args, result: False)
    v, io = make(cfg)
    await v.handle("add milk to my todo list")
    assert io.spoken[-1] == "Added, but I couldn't confirm it worked."
    assert v.safety.recent()[-1]["outcome"] == "unverified"


async def test_tool_timeout(cfg, patch_tool):
    async def slow(ctx, text):
        await asyncio.sleep(5)
    patch_tool("add_note", slow, timeout_s=0.05)
    v, io = make(cfg)
    await asyncio.wait_for(v.handle("take a note: slow one"), 2)
    assert io.spoken[-1] == "That took too long, so I stopped waiting."
    assert v.safety.recent()[-1]["outcome"] == "timed_out"


async def test_kill_switch_stops_running_tool(cfg, patch_tool):
    started = asyncio.Event()

    async def slow(ctx, text):
        started.set()
        await asyncio.sleep(5)
    patch_tool("add_note", slow)
    v, io = make(cfg)

    async def kill():
        await started.wait()
        await v.bus.emit("kill")
    await asyncio.wait_for(asyncio.gather(v.handle("take a note: interrupted"), kill()), 2)
    assert io.spoken[-1] == "Stopped."
    assert v.tasks.list(kind="tool")[-1].status == TaskStatus.CANCELLED
    assert v.tasks.accepting is False


async def test_timer_is_visible_listable_and_cancellable(cfg):
    v, io = make(cfg)
    await v.handle("set a timer for 10 minutes for tea")
    timers = v.tasks.list(active=True, kind="timer")
    assert len(timers) == 1 and timers[0].spec.title == "Timer: 10 minutes for tea"
    await asyncio.sleep(0.05)
    assert timers[0].progress is not None and "left" in timers[0].message   # real countdown state
    await v.handle("what are you working on")
    assert io.spoken[-1].startswith("1 running: Timer: 10 minutes for tea")
    await v.handle("cancel the timer")
    assert io.spoken[-1] == "Cancelled 1 timer."
    rec = await v.tasks.wait(timers[0].id, 1)
    assert rec.status == TaskStatus.CANCELLED


async def test_short_timer_rings(cfg):
    v, io = make(cfg)
    await v.handle("set a timer for 1 second")
    await asyncio.sleep(1.4)
    assert any("timer is done" in s for s in io.spoken)
    assert v.tasks.list(kind="timer")[-1].status == TaskStatus.SUCCEEDED


async def test_timers_never_block_tool_calls(cfg):
    v, io = make(cfg)
    for _ in range(3):                                   # more timers than the limit of 2
        await v.handle("set a timer for 10 minutes")
    await asyncio.wait_for(v.handle("take a note: still responsive"), 1)
    assert io.spoken[-1] == "Noted."
    v.tasks.cancel_all()


async def test_no_timers_message(cfg):
    v, io = make(cfg)
    await v.handle("cancel the timer")
    assert io.spoken[-1] == "There are no timers running."


def test_tasks_api_and_cancel(cfg):
    v, _ = make(cfg)
    app = create_app(v, allowed_hosts={"testserver"}, allowed_origins={"http://testserver"})
    with TestClient(app) as c:
        assert c.post("/command", json={"text": "set a timer for 10 minutes"}).json()["ok"]
        for _ in range(50):
            active = c.get("/tasks").json()["active"]
            if any(t["kind"] == "timer" for t in active):
                break
            import time; time.sleep(0.02)
        timer = next(t for t in active if t["kind"] == "timer")
        assert timer["status"] == "running" and timer["title"].startswith("Timer")
        with c.websocket_connect("/ws", headers={"Origin": "http://testserver"}) as ws:
            first = [ws.receive_json() for _ in range(2)]
            assert any(m["type"] == "task" and m["id"] == timer["id"] for m in first)   # replayed on connect
        r = c.post(f"/tasks/{timer['id']}/cancel").json()
        assert r["ok"] and r["cancelled"] == [timer["id"]]
        assert c.post("/tasks/t-nope/cancel").status_code == 404
        assert c.post(f"/tasks/{timer['id']}/cancel", headers={"Origin": "https://evil.example"}).status_code == 403
