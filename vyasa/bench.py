"""`python -m vyasa bench`: measures Vyasa's own overhead on this PC, without the language models
or audio (those depend on llama.cpp and whisper.cpp and are measured by `python -m vyasa latency`
from real voice turns).

Measured, each as p50 / p95 over many runs:
- deciding a command with the rules (tier 1)
- planning a multi-step request from your words
- one tool call through the whole safety gateway and task manager (a read-only tool)
- memory: saving, and retrieval with 1,000 memories stored
- the local API answering /status
- this process's memory (RSS)

Results print as a table and are saved to data/bench.json. A scratch data folder is used, so
your own memories, audit log and to-dos are never touched.
"""
from __future__ import annotations

import asyncio
import json
import statistics
import tempfile
import time
from pathlib import Path

PHRASES = ["open chrome", "volume to 30", "what's the time", "mute", "next song", "set a timer for 5 minutes for tea",
           "add milk to my to-do list", "what's on my to-do list", "open my downloads folder", "how's my RAM",
           "click save", "press ctrl+s", "type hello into the search box", "scroll down", "switch to chrome",
           "read this to me", "what's open", "remember that I prefer dark mode", "lock the pc", "brightness 60"]
PLANS = ["open notepad, then type hello, then press ctrl+s", "mute and also add bread to my to-do list, then lock the pc",
         "set volume to 20 and then set a timer for 5 minutes for tea"]


def _pct(xs: list[float]) -> dict:
    xs = sorted(xs)
    return {"p50_ms": round(statistics.median(xs) * 1000, 3),
            "p95_ms": round(xs[min(len(xs) - 1, int(len(xs) * 0.95))] * 1000, 3), "n": len(xs)}


class _QuietIO:
    supports_follow_up = False

    async def start(self): ...
    async def stop(self): ...
    async def wait_for_trigger(self): return "text"
    async def listen(self, no_speech_timeout=None): return None
    async def chime(self, kind): ...

    async def speak(self, sentences):
        async for _ in sentences:
            pass
        return False


class _NoLLM:
    async def chat(self, *a, **k):
        from .brain.llm import LLMUnavailable
        raise LLMUnavailable("bench", unreachable=True)

    async def stream(self, *a, **k):
        if False:
            yield ""

    async def models(self):
        return []


async def run_bench(rounds: int = 200) -> dict:
    from .brain import Brain, rules
    from .config import load_config
    from .core.events import EventBus
    from .core.orchestrator import Vyasa
    from .persona import Persona
    from .tools import registry

    cfg = load_config()
    scratch = tempfile.mkdtemp(prefix="vyasa-bench-")
    cfg.settings = {**cfg.settings, "paths": {"data_dir": scratch},
                    "memory": {**(cfg.settings.get("memory") or {}), "embeddings": "off"}}
    v = Vyasa(cfg, _QuietIO(), EventBus(), Brain(cfg, registry, Persona(), _NoLLM()))
    out: dict = {"machine": _machine()}

    t = []
    for _ in range(rounds // len(PHRASES) + 1):
        for p in PHRASES:
            s = time.perf_counter(); rules.match(p); t.append(time.perf_counter() - s)
    out["rules_decide"] = _pct(t)

    t = []
    for _ in range(rounds // len(PLANS) + 1):
        for p in PLANS:
            s = time.perf_counter(); await v.brain.planner.from_words(p, use_router=False); t.append(time.perf_counter() - s)
    out["plan_from_words"] = _pct(t)

    t = []
    for _ in range(rounds):
        s = time.perf_counter(); await v.run_tool("get_time", {}, announce=False); t.append(time.perf_counter() - s)
    out["gateway_tool_call"] = _pct(t)

    t = []
    for i in range(1000):
        s = time.perf_counter()
        v.memory.remember(f"Project note {i}: the {['red', 'blue', 'green', 'amber'][i % 4]} build uses module {i * 7}")
        t.append(time.perf_counter() - s)
    out["memory_save"] = _pct(t)
    t = []
    for i in range(rounds):
        s = time.perf_counter(); v.retriever.retrieve(f"which module does the {['red', 'blue'][i % 2]} build use"); t.append(time.perf_counter() - s)
    out["memory_retrieve_1000"] = _pct(t)

    import httpx
    from .api.server import create_app
    app = create_app(v, allowed_hosts={"127.0.0.1:8765", "bench"})
    t = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://bench") as c:
        for _ in range(rounds):
            s = time.perf_counter(); r = await c.get("/status"); t.append(time.perf_counter() - s)
            assert r.status_code == 200
    out["api_status"] = _pct(t)

    try:
        import psutil
        out["process_rss_mb"] = round(psutil.Process().memory_info().rss / 1024 / 1024, 1)
    except Exception:
        out["process_rss_mb"] = None
    return out


def _machine() -> dict:
    import os
    import platform
    import sys
    info = {"python": sys.version.split()[0], "os": platform.platform(terse=True), "cpus": os.cpu_count()}
    try:
        import psutil
        info["ram_gb"] = round(psutil.virtual_memory().total / 1024 ** 3, 1)
    except Exception:
        pass
    return info


BUDGETS_MS = {"rules_decide": 5, "plan_from_words": 20, "gateway_tool_call": 50, "memory_save": 50,
              "memory_retrieve_1000": 100, "api_status": 25}


def report(res: dict) -> str:
    lines = [f"Vyasa bench · {res['machine']}", f"{'measure':24} {'p50 ms':>9} {'p95 ms':>9} {'budget':>8}  ok"]
    for k, budget in BUDGETS_MS.items():
        r = res[k]
        lines.append(f"{k:24} {r['p50_ms']:9.3f} {r['p95_ms']:9.3f} {budget:8}  {'yes' if r['p95_ms'] <= budget else 'NO'}")
    lines.append(f"process memory: {res['process_rss_mb']} MB (models run in llama.cpp, not here)")
    return "\n".join(lines)


def main(save_to: Path | None = None) -> int:
    res = asyncio.run(run_bench())
    print(report(res))
    if save_to:
        save_to.write_text(json.dumps(res, indent=2), encoding="utf-8")
        print(f"saved to {save_to}")
    return 0 if all(res[k]["p95_ms"] <= b for k, b in BUDGETS_MS.items()) else 1
