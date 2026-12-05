"""Milestone 8: security headers and content policy, request limits, log rotation."""
import asyncio
import json
import re

import pytest
from fastapi.testclient import TestClient

from vyasa.api.server import APP, CLASSIC, FACE, MAX_BODY_BYTES, SWARM, create_app, script_hashes
from vyasa.brain import Brain
from vyasa.core.jsonlog import append_jsonl
from vyasa.core.orchestrator import Vyasa
from vyasa.persona import Persona
from vyasa.safety import SafetyGate
from vyasa.tools import registry

from .conftest import FakeIO, FakeLLM


@pytest.fixture
def client(cfg, bus):
    v = Vyasa(cfg, FakeIO(), bus, Brain(cfg, registry, Persona(), FakeLLM()))
    with TestClient(create_app(v, allowed_hosts={"testserver"})) as c:
        yield c


@pytest.mark.parametrize("path", ["/", "/swarm", "/app", "/classic"])
def test_pages_carry_a_strict_policy(client, path):
    r = client.get(path)
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "object-src 'none'" in csp and "base-uri 'none'" in csp
    assert "frame-ancestors 'self'" in csp and "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
    assert "'unsafe-eval'" not in csp
    for h, v in {"x-content-type-options": "nosniff", "referrer-policy": "no-referrer",
                 "x-frame-options": "SAMEORIGIN", "cache-control": "no-store"}.items():
        assert r.headers[h] == v
    assert "microphone=()" in r.headers["permissions-policy"]


def test_every_inline_script_is_pinned_by_hash(client):
    csp = client.get("/").headers["content-security-policy"]
    hashes = script_hashes(FACE, SWARM, APP, CLASSIC)
    assert len(hashes) == 4 and all(h in csp for h in hashes)        # face, swarm, Ghostty app, classic app (hive.js is a file)
    assert re.findall(r"'sha256-[A-Za-z0-9+/=]{44}'", csp) == hashes


def test_json_and_scripts_get_safe_headers_without_page_policy(client):
    r = client.get("/status")
    assert r.headers["x-content-type-options"] == "nosniff" and "content-security-policy" not in r.headers
    assert client.get("/shared/hive.js").headers["x-content-type-options"] == "nosniff"


def test_request_body_limits(client):
    big = "x" * (MAX_BODY_BYTES + 10)
    assert client.post("/command", content=json.dumps({"text": big}), headers={"content-type": "application/json"}).status_code == 413
    assert client.post("/command", json={"text": "x" * 600}).status_code == 422        # max_length still applies
    def chunks():
        yield b'{"text": "hi"}'
    assert client.post("/command", content=chunks(), headers={"content-type": "application/json"}).status_code == 411


def test_jsonl_rotation_caps_disk_use(tmp_path):
    p = tmp_path / "audit.jsonl"
    for i in range(400):
        append_jsonl(p, {"i": i, "pad": "x" * 100}, max_bytes=4000, keep=2)
    files = sorted(f.name for f in tmp_path.iterdir())
    assert files == ["audit.1.jsonl", "audit.2.jsonl", "audit.jsonl"]
    total = sum(f.stat().st_size for f in tmp_path.iterdir())
    assert total < 3 * 4000 + 200
    last = json.loads(p.read_text().splitlines()[-1])
    assert last["i"] == 399                                           # the newest entries are never lost


def test_audit_log_uses_rotation(tmp_path, monkeypatch):
    import vyasa.core.jsonlog as jl
    monkeypatch.setattr(jl, "DEFAULT_MAX_BYTES", 2000)
    gate = SafetyGate({}, tmp_path / "audit.jsonl")
    for i in range(100):
        gate.audit("get_time", {"n": i}, 0, "done", "x" * 50)
    assert (tmp_path / "audit.1.jsonl").exists() and gate.recent(5)[-1]["args"]["n"] == 99


pw = pytest.importorskip("playwright", reason="playwright not installed")


async def test_pages_run_under_the_policy_and_injected_scripts_are_blocked(cfg, bus, chromium):
    """Real Chromium: no policy violations on any page, and a script injected into the
    page is refused by the browser."""
    import socket

    import uvicorn
    from playwright.async_api import async_playwright
    v = Vyasa(cfg, FakeIO(), bus, Brain(cfg, registry, Persona(), FakeLLM()))
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    srv = uvicorn.Server(uvicorn.Config(create_app(v, port), host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(srv.serve())
    while not srv.started:
        await asyncio.sleep(0.05)
    try:
        async with async_playwright() as p:
            b = await p.chromium.launch()
            for path in ("/", "/swarm", "/app#swarm"):
                pg = await b.new_page()
                errors = []
                pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
                pg.on("pageerror", lambda e: errors.append(str(e)))
                await pg.add_init_script("document.addEventListener('securitypolicyviolation', e => console.error('CSP ' + e.violatedDirective + ' ' + e.blockedURI))")
                await pg.goto(f"http://127.0.0.1:{port}{path}")
                await pg.wait_for_timeout(1200)
                assert errors == [], (path, errors)
                ran = await pg.evaluate("""() => new Promise(res => {
                    window.__pwned = false;
                    const s = document.createElement('script'); s.textContent = 'window.__pwned = true';
                    document.body.appendChild(s); setTimeout(() => res(window.__pwned), 200); })""")
                assert ran is False, path
                await pg.close()
            await b.close()
    finally:
        srv.should_exit = True
        await task
