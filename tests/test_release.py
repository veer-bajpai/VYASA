"""Milestone 8: performance budgets and an end-to-end session through the public API only,
the way the desktop app drives Vyasa."""
import asyncio
import time

from fastapi.testclient import TestClient

from vyasa.api.server import create_app
from vyasa.bench import BUDGETS_MS, run_bench
from vyasa.brain import Brain
from vyasa.core.orchestrator import Vyasa
from vyasa.persona import Persona
from vyasa.tools import registry

from .conftest import FakeIO, FakeLLM
from .test_computer import FakeUIA, FakeVision, NOTEPAD, els


async def test_overhead_stays_within_budget():
    res = await run_bench(rounds=60)
    for k, budget in BUDGETS_MS.items():
        assert res[k]["p95_ms"] <= budget, (k, res[k])
    assert res["process_rss_mb"] is None or res["process_rss_mb"] < 400


class AwaitFace(FakeIO):
    """Voice never answers, so approvals have to come from the app (the face API)."""
    async def listen(self, no_speech_timeout=None):
        await asyncio.sleep(no_speech_timeout or 5)
        return None


def _wait(cond, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_full_session_through_the_api(cfg, bus):
    v = Vyasa(cfg, AwaitFace(), bus, Brain(cfg, registry, Persona("sir"), FakeLLM()))
    v.computer.uia, v.computer.vision = FakeUIA(els()), FakeVision(NOTEPAD)
    with TestClient(create_app(v, allowed_hosts={"testserver"})) as c:
        def run(text):
            assert c.post("/command", json={"text": text}).json()["ok"]
            assert _wait(lambda: not v._busy), text

        # 1. ordinary commands and a memory that must wait for review
        run("add milk to my to-do list")
        run("remember that I'm allergic to peanuts")
        pending = c.get("/memory?status=pending").json()["items"]
        assert [m["text"] for m in pending] == ["I'm allergic to peanuts"]
        assert c.post(f"/memory/{pending[0]['id']}/approve").json()["ok"]

        # 2. a plan with a risky step, approved from the app
        assert c.post("/command", json={"text": "click save, then click delete, then add eggs to my to-do list"}).json()["ok"]
        assert _wait(lambda: c.get("/approvals").json() != [])
        ap = c.get("/approvals").json()[0]
        assert ap["tool"] == "click" and ap["prompt"].startswith("Desktop agent: Click “Delete”")
        assert c.post(f"/approvals/{ap['id']}", json={"decision": "approve"}).json()["ok"]
        assert _wait(lambda: not v._busy)
        run_ = c.get("/agents").json()["runs"][0]
        assert run_["status"] == "succeeded" and v.computer.uia.clicked == ["Save", "Delete"]

        # 3. kill switch blocks everything, then resumes
        assert c.post("/kill").json()["paused"] is True
        run("add bread to my to-do list")
        assert "paused" in v.io.spoken[-1].lower()
        assert c.post("/kill").json()["paused"] is False
        run("what's on my to-do list")
        assert v.io.spoken[-1] == "You have 2: milk, eggs."

        # 4. the record: audited, approved by the app, nothing secret, no stray failures
        audit = c.get("/audit").json()
        assert any(r["outcome"] == "approved" and "via face" in r["detail"] for r in audit)
        assert [r["tool"] for r in audit if r["outcome"] == "refused"] == ["add_todo"]     # while paused
        assert not any(r["outcome"] == "failed" for r in audit)
        tasks = c.get("/tasks").json()
        assert tasks["active"] == [] and all(t["status"] == "succeeded" for t in tasks["recent"] if t["kind"] != "timer")

