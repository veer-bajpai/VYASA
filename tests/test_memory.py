"""Milestone 4: memory store, privacy, extraction, retrieval, routines, tools, API."""
import asyncio
import json
import time

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from vyasa.api.server import create_app
from vyasa.brain import Brain
from vyasa.core.events import EventBus
from vyasa.core.orchestrator import Vyasa
from vyasa.memory.extractor import extract
from vyasa.memory.manager import MemoryManager
from vyasa.memory.models import Memory
from vyasa.memory.privacy import classify
from vyasa.memory.retriever import Retriever, memory_block
from vyasa.memory.store import MemoryStore
from vyasa.persona import Persona
from vyasa.tools import registry

from .conftest import FakeIO, FakeLLM


@pytest.fixture
def mm(cfg):
    return MemoryManager(cfg, store=MemoryStore(":memory:"))


def make(cfg, answers=None, llm=None):
    io = FakeIO(answers)
    v = Vyasa(cfg, io, EventBus(), Brain(cfg, registry, Persona("sir"), llm or FakeLLM(reply="Sure thing.")))
    return v, io


# ---------- store ----------
def test_store_roundtrip_search_and_real_delete(tmp_path):
    s = MemoryStore(tmp_path / "m.db")
    m = s.add(Memory(text="My main project is Resolva"))
    assert s.get(m.id).text == m.text
    assert s.search("which project")[0][0].id == m.id
    assert s.delete(m.id)
    assert s.get(m.id) is None and s.search("Resolva") == []
    s.close()
    raw = (tmp_path / "m.db").read_bytes() + ((tmp_path / "m.db-wal").read_bytes() if (tmp_path / "m.db-wal").exists() else b"")
    assert b"Resolva" not in raw                                   # secure_delete overwrote it


def test_store_survives_restart(tmp_path):
    s = MemoryStore(tmp_path / "m.db")
    s.add(Memory(text="I prefer dark mode"))
    s.close()
    s2 = MemoryStore(tmp_path / "m.db")
    assert s2.search("dark mode")[0][0].text == "I prefer dark mode"


def test_keyword_fallback_without_fts(tmp_path):
    s = MemoryStore(":memory:")
    s.fts = False
    s.add(Memory(text="I love masala chai"))
    assert s.search("masala chai")[0][0].text == "I love masala chai"


def test_update_revalidates_and_purge():
    s = MemoryStore(":memory:")
    m = s.add(Memory(text="x y z"))
    with pytest.raises(ValidationError):
        s.update(m.id, confidence=7)
    s.add(Memory(text="temp fact", expires=time.time() - 1))
    s.add(Memory(kind="episodic", text="old event", created=0, updated=time.time() - 100 * 86400))
    assert s.purge(episodic_days=90) == 2
    assert [x.text for x in s.list(status=None)] == ["x y z"]


# ---------- privacy ----------
@pytest.mark.parametrize("text,cls", [
    ("my wifi password is hunter2", "secret"), ("key sk-abcdefghijklmnop1234", "secret"),
    ("my pin is 4321", "secret"), ("card 4111 1111 1111 1111", "secret"),
    ("I take metformin for diabetes", "sensitive"), ("my salary is 30k", "sensitive"),
    ("my passport expires in 2030", "sensitive"), ("my sister's birthday is 3 March", "personal"),
    ("email me at a@b.com", "personal"), ("I prefer VS Code", "normal"),
])
def test_classify(text, cls):
    assert classify(text)[0] == cls


# ---------- extraction + manager ----------
def test_extractor_rules():
    assert extract("why is the sky blue") == []
    assert extract("Remember that I prefer dark mode")[0].explicit
    r = extract("remember: when I say good morning, read my to-do list")[0]
    assert r.kind == "procedural" and r.data == {"trigger": "good morning", "action": "read my to-do list"}
    texts = [c.text for c in extract("honestly I love masala chai and my name is Veer Bajpai")]
    assert texts == ["My name is Veer Bajpai", "I love masala chai"]
    assert all(not c.explicit for c in extract("I work at BisViews"))


def test_manager_dedup_sensitive_secret(mm):
    assert mm.learn_from("Remember that I prefer dark mode")[0].status == "saved"
    assert mm.learn_from("remember that I prefer dark mode.")[0].status == "updated"
    assert mm.learn_from("remember that I prefer dark mode everywhere")[0].status == "updated"   # near-duplicate
    m = mm.store.list()[0]
    assert len(mm.store.list()) == 1 and m.text == "I prefer dark mode everywhere"
    assert "I prefer dark mode" in m.data["previous"]
    assert mm.learn_from("remember that I take metformin for diabetes")[0].status == "pending"
    o = mm.learn_from("remember my wifi password is hunter2")[0]
    assert o.status == "refused" and "hunter2" not in json.dumps(mm.store.export())


def test_implicit_needs_review_then_approve_reject(mm):
    outs = mm.learn_from("I love masala chai")
    assert outs[0].status == "pending"
    mid = outs[0].memory.id
    assert Retriever(mm.store).retrieve("chai") == []                 # pending is never used
    mm.approve(mid)
    assert Retriever(mm.store).retrieve("chai", include_core=False)[0].memory.id == mid
    assert mm.reject(mid) and mm.store.get(mid) is None


def test_correct_keeps_history_and_refuses_secret(mm):
    m = mm.remember("My main project is Resolva").memory
    assert mm.correct(m.id, "My main project is Vyasa").memory.data["previous"] == ["My main project is Resolva"]
    assert mm.correct(m.id, "my password is abc123").status == "refused"
    assert mm.store.get(m.id).text == "My main project is Vyasa"


def test_episode_skips_sensitive(mm):
    o = mm.record_episode([{"summary": "open app vs code", "ts": time.time()},
                           {"summary": "asked about my salary"}, {"summary": "set timer 10"}])
    assert o.memory.kind == "episodic" and "salary" not in o.memory.text and "vs code" in o.memory.text


def test_memory_disabled(cfg):
    cfg.settings = {**cfg.settings, "memory": {"enabled": False}}
    mm = MemoryManager(cfg, store=MemoryStore(":memory:"))
    assert mm.remember("I prefer dark mode").status == "refused" and mm.store.list() == []


# ---------- retrieval ----------
class FakeEmbedder:
    """Two-dimensional 'meaning': theme-ish vs drink-ish."""
    VOCAB = {"theme": (1, 0), "dark": (1, 0), "mode": (1, 0), "colour": (1, 0),
             "drink": (0, 1), "chai": (0, 1), "tea": (0, 1)}

    def embed(self, texts):
        out = []
        for t in texts:
            v = [0.05, 0.05]
            for w in t.lower().split():
                a, b = self.VOCAB.get(w.strip(".?!,"), (0, 0))
                v[0] += a
                v[1] += b
            out.append(v)
        return out


def test_hybrid_retrieval_finds_by_meaning():
    s = MemoryStore(":memory:")
    e = FakeEmbedder()
    for t in ["I prefer dark mode", "I love masala chai"]:
        m = s.add(Memory(text=t))
        s.put_vector(m.id, e.embed([t])[0])
    assert Retriever(s).retrieve("which theme should I use", include_core=False) == []       # keywords alone miss
    hits = Retriever(s, e, cos_floor=0.5, cos_span=0.5).retrieve("which theme should I use", include_core=False)
    assert hits[0].memory.text == "I prefer dark mode" and hits[0].why == "meaning"


def test_episodic_only_for_past_and_core_profile():
    s = MemoryStore(":memory:")
    s.add(Memory(kind="episodic", text="opened VS Code and read a Python error"))
    s.add(Memory(text="My name is Veer", subject="name"))
    r = Retriever(s)
    assert [h.why for h in r.retrieve("tell me about VS Code")] in (["profile"], [])
    past = r.retrieve("what did I do earlier")
    assert any(h.memory.kind == "episodic" for h in past)
    assert any(h.why == "profile" for h in r.retrieve("hello"))


def test_memory_block_budget():
    s = MemoryStore(":memory:")
    for i in range(20):
        s.add(Memory(text=f"fact number {i} " + "x" * 80, subject="name"))
    block = memory_block(Retriever(s).retrieve("fact number", k=20), max_chars=300)
    assert len(block) < 600 and block.startswith("What you remember")


# ---------- end to end through the assistant ----------
async def test_remember_then_answer_uses_memory(cfg):
    llm = FakeLLM(reply="You like dark mode.")
    v, io = make(cfg, llm=llm)
    used = []
    v.bus.subscribe("memory_used", lambda e: used.append(e["items"]))
    await v.handle("Remember that I prefer dark mode in every app")
    assert io.spoken[-1] == "I'll remember that."
    await v.handle("do I prefer dark mode or light mode")
    system = llm.messages[-1][0]["content"]
    assert "I prefer dark mode in every app" in system and used


async def test_secret_and_sensitive_by_voice(cfg):
    v, io = make(cfg)
    await v.handle("remember my bank pin is 1234")
    assert io.spoken[-1].startswith("I won't store that")
    await v.handle("remember that I take metformin for diabetes")
    assert "waiting in your memory review" in io.spoken[-1]


async def test_routine_runs_action_through_gateway(cfg):
    v, io = make(cfg, answers=["no"])
    await v.handle("remember: when I say good morning, read my to-do list")
    assert io.spoken[-1].startswith("Got it. Whenever you say “good morning”")
    await v.handle("Good morning!")
    assert io.spoken[-1] == "Your to-do list is empty."
    await v.handle("remember: when I say bedtime, shut down the computer")
    await v.handle("bedtime")
    assert "Say confirm to proceed" in io.spoken[-2] and io.spoken[-1] == "Cancelled."   # still asks


async def test_forget_requires_confirmation(cfg):
    v, io = make(cfg, answers=["confirm"])
    await v.handle("remember that I love masala chai")
    await v.handle("forget that I love masala chai")
    assert "Forget 1 memory" in io.spoken[-2] and io.spoken[-1].startswith("Forgotten.")
    assert v.memory.store.search("chai", statuses=("active", "pending")) == []
    await v.handle("forget my favourite colour")
    assert io.spoken[-1] == "I don't have anything about that."


async def test_recall_and_chat_extraction(cfg):
    v, io = make(cfg)
    await v.handle("remember that my main project is Resolva")
    await v.handle("what do you know about me")
    assert "My main project is Resolva" in io.spoken[-1]
    await v.handle("by the way I love masala chai")                    # chat, not a command
    assert v.memory.store.list(status="pending")[0].text == "I love masala chai"


async def test_session_summary_after_gap(cfg):
    v, io = make(cfg)
    await v.handle("take a note: test the mic")
    v._last_turn -= v.session_gap_s + 1
    await v.handle("what time is it")
    eps = v.memory.store.list(kind="episodic")
    assert len(eps) == 1 and "add note" in eps[0].text


def test_memory_api(cfg):
    v, _ = make(cfg)
    app = create_app(v, allowed_hosts={"testserver"}, allowed_origins={"http://testserver"})
    with TestClient(app) as c:
        r = c.post("/memory", json={"text": "I prefer dark mode"}).json()
        assert r["status"] == "saved"
        mid = r["memory"]["id"]
        assert c.post("/memory", json={"text": "my password is abc"}).status_code == 422
        assert c.get("/memory?q=dark").json()["items"][0]["id"] == mid
        assert c.patch(f"/memory/{mid}", json={"text": "I prefer light mode"}).json()["memory"]["text"] == "I prefer light mode"
        pend = c.post("/memory", json={"text": "my salary is 30k"}).json()["memory"]
        assert pend["status"] == "pending"
        assert c.post(f"/memory/{pend['id']}/approve").json()["memory"]["status"] == "active"
        assert len(c.get("/memory/export").json()) == 2
        assert c.get("/memory", headers={"Origin": "https://evil.example"}).status_code == 403
        assert c.get("/memory/export", headers={"Origin": "https://evil.example"}).status_code == 403
        assert c.delete(f"/memory/{mid}").json()["ok"] and c.delete(f"/memory/{mid}").status_code == 404
        assert c.delete(f"/memory/{pend['id']}", headers={"Origin": "https://evil.example"}).status_code == 403


def test_real_embeddings_if_installed(tmp_path):
    fastembed = pytest.importorskip("fastembed")
    from vyasa.memory.embeddings import FastEmbedder
    e = FastEmbedder()
    s = MemoryStore(":memory:")
    for t in ["I prefer dark mode in every app", "I love masala chai in the evening", "My main project is Resolva"]:
        m = s.add(Memory(text=t))
        s.put_vector(m.id, e.embed([t])[0])
    r = Retriever(s, e)
    assert r.retrieve("which theme do I like", include_core=False)[0].memory.text.startswith("I prefer dark mode")
    assert r.retrieve("what should I drink", include_core=False)[0].memory.text.startswith("I love masala chai")
    assert r.retrieve("what's the capital of France", include_core=False) == []


@pytest.mark.parametrize("text", ["I'm allergic to peanuts", "I have asthma", "lactose intolerance runs in my family",
                                  "I get migraines on Mondays", "I have ADHD"])
def test_health_facts_wait_for_review(text):
    from vyasa.memory.privacy import classify
    assert classify(text)[0] == "sensitive"
