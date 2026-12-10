"""Milestone 7: the desktop app, its settings rules, and the window launcher."""
import asyncio
import http.server
import json
import threading

import pytest
from fastapi.testclient import TestClient

from vyasa import desktop
from vyasa.api import settings as app_settings
from vyasa.api.server import APP, HIVE, create_app
from vyasa.brain import Brain
from vyasa.config import load_config
from vyasa.core.orchestrator import Vyasa
from vyasa.persona import Persona
from vyasa.tools import registry

from .conftest import FakeIO, FakeLLM


@pytest.fixture
def local_file(tmp_path, monkeypatch):
    p = tmp_path / "settings.local.yaml"
    monkeypatch.setattr(app_settings, "LOCAL_FILE", p)
    return p


@pytest.fixture
def client(cfg, bus, local_file):
    v = Vyasa(cfg, FakeIO(), bus, Brain(cfg, registry, Persona(), FakeLLM()))
    with TestClient(create_app(v, allowed_hosts={"testserver"})) as c:
        yield c, v


def test_app_and_shared_files_are_served(client):
    c, _ = client
    r = c.get("/classic")                       # the earlier app; /app is now the Ghostty window
    assert r.status_code == 200 and "ws-settings" in r.text and "/shared/hive.js" in r.text
    js = c.get("/shared/hive.js")
    assert js.status_code == 200 and "javascript" in js.headers["content-type"] and "VyasaHive" in js.text


def test_settings_toggles_apply_at_once_and_persist(client, local_file):
    c, v = client
    s = c.get("/settings").json()
    assert s["toggles"] == {"memory.enabled": True, "vision.save_captures": False, "computer.enabled": True}
    assert s["locked"]["cloud.enabled"] is False and s["locked"]["api"].startswith("127.0.0.1")
    r = c.patch("/settings", json={"key": "vision.save_captures", "value": True}).json()
    assert r["ok"] and r["toggles"]["vision.save_captures"] is True and v.vision.policy.save_captures is True
    c.patch("/settings", json={"key": "memory.enabled", "value": False})
    assert v.memory.enabled is False and v.brain.retriever is None
    c.patch("/settings", json={"key": "computer.enabled", "value": False})
    assert v.cfg.get("computer.enabled") is False
    saved = local_file.read_text(encoding="utf-8")
    assert "save_captures: true" in saved and "enabled: false" in saved
    assert any(r["tool"] == "settings_change" for r in v.safety.recent())


@pytest.mark.parametrize("key", ["cloud.enabled", "api.host", "cloud.require_approval", "safety.approval_ttl_s", "x"])
def test_locked_and_unknown_settings_are_refused(client, local_file, key):
    c, v = client
    r = c.patch("/settings", json={"key": key, "value": True})
    assert r.status_code == 403 and not local_file.exists()
    assert v.cfg.get("cloud.enabled") is False


def test_settings_need_a_real_bool_and_same_origin(client):
    c, _ = client
    assert c.patch("/settings", json={"key": "memory.enabled", "value": "yes please"}).status_code == 422
    evil = {"origin": "https://evil.example"}
    assert c.patch("/settings", json={"key": "memory.enabled", "value": False}, headers=evil).status_code == 403
    assert c.get("/settings", headers=evil).status_code == 403
    assert c.get("/safety", headers=evil).status_code == 403


def test_local_file_can_only_override_the_three_switches(tmp_path):
    (tmp_path / "settings.yaml").write_text("cloud:\n  enabled: false\napi:\n  host: 127.0.0.1\nmemory:\n  enabled: true\n")
    (tmp_path / "settings.local.yaml").write_text(
        "cloud:\n  enabled: true\napi:\n  host: 0.0.0.0\nmemory:\n  enabled: false\n  context_chars: 99999\n")
    cfg = load_config(tmp_path)
    assert cfg.get("cloud.enabled") is False and cfg.get("api.host") == "127.0.0.1"
    assert cfg.get("memory.enabled") is False and cfg.get("memory.context_chars") is None


def test_safety_view(client):
    c, _ = client
    s = c.get("/safety").json()
    assert s["paused"] is False and s["approval_ttl_s"] == 30 and isinstance(s["folders"], list)


def test_app_never_inserts_html():
    html = APP.read_text(encoding="utf-8")
    assert "innerHTML" not in html and "insertAdjacentHTML" not in html and "document.write" not in html
    assert "eval(" not in html and "new Function" not in html and "new Function" not in HIVE.read_text()


# ---------- window launcher ----------
class _Status(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"state": "idle"}).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(body)

    def log_message(self, *a):
        pass


def _free_port():
    import socket
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


def test_launcher_starts_core_opens_window_and_stops_on_close(monkeypatch):
    port, seen = _free_port(), {}

    def core(stop):
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Status)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        stop.wait()
        seen["stopped"] = True
        srv.shutdown(); srv.server_close()

    monkeypatch.setattr(desktop, "open_window", lambda url: seen.setdefault("url", url) and True)
    assert desktop.run(True, port, core) == 0
    assert seen["url"] == f"http://127.0.0.1:{port}/app" and seen["stopped"]


def test_launcher_reuses_a_running_vyasa(monkeypatch):
    port = _free_port()
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Status)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    started, opened = [], []
    monkeypatch.setattr(desktop, "open_window", lambda url: opened.append(url) or True)
    try:
        assert desktop.run(True, port, lambda stop: started.append(1)) == 0
    finally:
        srv.shutdown(); srv.server_close()
    assert started == [] and opened == [f"http://127.0.0.1:{port}/app"]


def test_launcher_reports_a_core_that_never_starts(monkeypatch):
    monkeypatch.setattr(desktop, "open_window", lambda url: pytest.fail("no window for a dead core"))
    def boom(stop):
        raise RuntimeError("no microphone")
    assert desktop.run(True, _free_port(), boom) == 1


# ---------- the app in a real browser ----------
pw = pytest.importorskip("playwright", reason="playwright not installed")


async def test_app_in_a_real_browser(cfg, bus, local_file, chromium):
    import uvicorn
    from playwright.async_api import async_playwright
    v = Vyasa(cfg, FakeIO(), bus, Brain(cfg, registry, Persona(), FakeLLM()))
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(create_app(v, port), host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(srv.serve())
    while not srv.started:
        await asyncio.sleep(0.05)
    try:
        await v.handle("remember that I'm allergic to peanuts")
        async with async_playwright() as p:
            b = await p.chromium.launch()
            pg = await b.new_page(viewport={"width": 1280, "height": 800})
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            pg.on("console", lambda m: m.type == "error" and errors.append(m.text))
            await pg.goto(f"http://127.0.0.1:{port}/classic#memory")
            await pg.wait_for_selector("text=connected")
            await pg.wait_for_selector("#mem-pending >> text=I'm allergic to peanuts")
            for ws in ("home", "swarm", "tasks", "vision", "safety", "settings"):
                await pg.click(f".nav[data-ws='{ws}']")
                assert await pg.is_visible(f"#ws-{ws}")
            await pg.click("button[data-key='vision.save_captures']")
            # selector waits, not wait_for_function: the page's CSP (no eval) blocks Playwright's string predicates
            await pg.wait_for_selector("button[data-key='vision.save_captures'][aria-checked='true']")
            assert v.vision.policy.save_captures is True
            await pg.fill("#cmd", "add milk to my to-do list")
            await pg.press("#cmd", "Enter")
            await pg.wait_for_selector(".msg.vy", state="attached")      # the reply lands on Home
            await pg.click("#kill")
            await pg.wait_for_selector("#kill.on")
            assert v.safety.paused is True and errors == []
            await b.close()
    finally:
        srv.should_exit = True
        await task
