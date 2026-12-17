"""FastAPI server: pushes every event to the face over a WebSocket and accepts typed commands.

Security (Phase 0 audit, S2 and S6):
- Binds to loopback only. Remote access waits for Phase 8 (pairing, auth, TLS).
- Host header must be a local name, which blocks DNS-rebinding pages.
- Browser requests must come from the face's own origin: other websites can't read the
  WebSocket transcript, send commands, approve actions or press the kill switch.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
from pathlib import Path
import logging

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..config import ROOT
from ..core.state import State
from ..safety import ApprovalError

log = logging.getLogger("vyasa.api")
FACE = ROOT / "ui" / "face" / "index.html"
SWARM = ROOT / "ui" / "swarm" / "index.html"
APP = ROOT / "ui" / "term" / "index.html"
CLASSIC = ROOT / "ui" / "desktop" / "index.html"
VENDOR = ROOT / "ui" / "vendor"
VENDOR_TYPES = {".js": "text/javascript", ".wasm": "application/wasm", ".woff2": "font/woff2", ".txt": "text/plain"}
HIVE = ROOT / "ui" / "shared" / "hive.js"
LOCAL_NAMES = ("127.0.0.1", "localhost", "[::1]")


class Command(BaseModel):
    text: str = Field(max_length=500)


class CaptureRequest(BaseModel):
    scope: str = Field(default="window", pattern="^(window|screen)$")


class MemoryIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


class SettingChange(BaseModel):
    key: str = Field(max_length=64)
    value: bool


class Decision(BaseModel):
    decision: str = Field(pattern="^(approve|deny)$")


def is_loopback(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def local_origins(port: int) -> set[str]:
    return {f"http://{h}:{port}" for h in LOCAL_NAMES}


def local_hosts(port: int) -> set[str]:
    return {f"{h}:{port}" for h in LOCAL_NAMES} | set(LOCAL_NAMES)


MAX_BODY_BYTES = 64 * 1024      # every request body Vyasa accepts is small (commands, memories, settings)
ISLAND = ROOT / "ui" / "island" / "index.html"
PAGES = {"/": FACE, "/swarm": SWARM, "/app": APP, "/classic": CLASSIC, "/island": ISLAND}


def script_hashes(*pages: Path) -> list[str]:
    """CSP hashes of each page's inline <script> blocks, computed from the files being served,
    so only those exact scripts run: an injected or modified script is blocked by the browser."""
    import base64
    import hashlib
    import re
    out = []
    for page in pages:
        for body in re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", page.read_text(encoding="utf-8"), re.S):
            out.append("'sha256-" + base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode() + "'")
    return out


def security_headers(csp_scripts: list[str]) -> tuple[dict, str]:
    common = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
              "X-Frame-Options": "SAMEORIGIN", "Cross-Origin-Opener-Policy": "same-origin",
              "Cross-Origin-Resource-Policy": "same-origin",
              "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
              "Cache-Control": "no-store"}
    csp = ("default-src 'none'; script-src 'self' 'wasm-unsafe-eval' " + " ".join(csp_scripts) + "; "
           "style-src 'self' 'unsafe-inline'; font-src 'self'; "
           "img-src 'self' data:; connect-src 'self' data:; frame-src 'self'; frame-ancestors 'self'; "
           "base-uri 'none'; form-action 'self'; object-src 'none'")
    return common, csp


def create_app(vyasa, port: int = 8765, allowed_hosts: set[str] | None = None,
               allowed_origins: set[str] | None = None) -> FastAPI:
    app = FastAPI(title="Vyasa", docs_url=None, redoc_url=None, openapi_url=None)
    hosts = allowed_hosts if allowed_hosts is not None else local_hosts(port)
    origins = allowed_origins if allowed_origins is not None else local_origins(port)
    clients: set[WebSocket] = set()

    def origin_ok(origin: str | None) -> bool:
        # Non-browser clients (curl, scripts on this PC) send no Origin; browsers always do
        # on cross-site requests, so a foreign Origin is refused.
        return origin is None or origin in origins

    common_headers, csp = security_headers(script_hashes(*PAGES.values()))

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.headers.get("host", "") not in hosts:
            return JSONResponse({"error": "host not allowed"}, status_code=421)
        if request.method != "GET" and not origin_ok(request.headers.get("origin")):
            return JSONResponse({"error": "origin not allowed"}, status_code=403)
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            if "chunked" in request.headers.get("transfer-encoding", "").lower():
                return JSONResponse({"error": "length required"}, status_code=411)
            try:
                size = int(request.headers.get("content-length") or 0)
            except ValueError:
                return JSONResponse({"error": "bad length"}, status_code=400)
            if size > MAX_BODY_BYTES:
                return JSONResponse({"error": "request too large"}, status_code=413)
        response = await call_next(request)
        for k, v in common_headers.items():
            response.headers.setdefault(k, v)
        if response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Content-Security-Policy"] = csp
        return response

    async def broadcast(event: dict) -> None:
        if not clients:
            return
        msg = json.dumps(event, default=str)
        for ws in list(clients):
            try:
                await ws.send_text(msg)
            except Exception:
                clients.discard(ws)

    vyasa.bus.subscribe("*", broadcast)

    @app.get("/")
    async def face() -> FileResponse:
        return FileResponse(FACE)

    @app.get("/status")
    async def status() -> dict:
        return {"state": vyasa.state.state.value, "paused": vyasa.safety.paused,
                "tools": len(vyasa.registry.tools), "pending_approvals": len(vyasa.safety.approvals.pending()),
                "active_tasks": len(vyasa.tasks.list(active=True))}

    @app.get("/audit")
    async def audit(request: Request):
        if not origin_ok(request.headers.get("origin")):
            return JSONResponse({"error": "origin not allowed"}, status_code=403)
        return vyasa.safety.recent(50)

    @app.post("/command")
    async def command(cmd: Command):
        return await run_text(cmd.text)

    async def run_text(raw: str):
        if vyasa._busy:
            return JSONResponse({"ok": False, "error": "busy"}, status_code=409)
        text = raw.strip()
        if not text:
            return JSONResponse({"ok": False, "error": "empty"}, status_code=400)

        async def go() -> None:
            vyasa._busy = True
            try:
                await vyasa.handle(text)
            finally:
                vyasa._busy = False
                await vyasa.state.set(State.IDLE)

        asyncio.create_task(go())
        return {"ok": True}

    from . import island
    island.mount(app, vyasa, origin_ok, run_text)

    @app.get("/tasks")
    async def tasks() -> dict:
        return {"active": [r.public() for r in vyasa.tasks.list(active=True)],
                "recent": [r.public() for r in vyasa.tasks.list(active=False)][-20:]}

    @app.post("/tasks/{task_id}/cancel")
    async def cancel_task(task_id: str):
        rec = vyasa.tasks.get(task_id)
        if rec is None:
            return JSONResponse({"ok": False, "error": "Unknown task."}, status_code=404)
        ids = vyasa.tasks.cancel(task_id, "Cancelled from the face.")
        return {"ok": bool(ids), "cancelled": ids}

    @app.get("/vision/status")
    async def vision_status() -> dict:
        from ..vision.ocr import ENGINES
        v = vyasa.vision
        return {"policy": v.policy.public(),
                "ocr_engines": {n: c.available() for n, c in ENGINES.items()},
                "captures_taken": v.captures_taken,
                "last": v.last.public() if v.last else None}

    @app.post("/vision/capture")
    async def vision_capture(req: CaptureRequest):
        """User-triggered capture from the face's Vision panel. Same policy as voice."""
        from ..vision.ocr import OcrUnavailable
        from ..vision.privacy import CaptureDenied
        if vyasa.safety.paused:
            return JSONResponse({"ok": False, "error": "Vyasa is paused."}, status_code=409)
        try:
            ctx = await vyasa.vision.look(req.scope)
        except CaptureDenied as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=403)
        except (OcrUnavailable, ImportError) as e:
            return JSONResponse({"ok": False, "error": str(e) or "Screen capture isn't installed."}, status_code=503)
        vyasa.safety.audit("vision_capture", {"scope": req.scope}, 0, "done",
                           f"{len(ctx.ocr.lines)} lines from {ctx.source}")
        return {"ok": True, **ctx.public()}

    # ---------- memory ----------
    def _mem_guard(request: Request):
        if not origin_ok(request.headers.get("origin")):
            return JSONResponse({"error": "origin not allowed"}, status_code=403)
        return None

    @app.get("/memory")
    def memory_list(request: Request, q: str = "", kind: str = "", status: str = "active", limit: int = 50):
        """Memories are private: like /audit, they can't be read cross-site."""
        if (bad := _mem_guard(request)) is not None:
            return bad
        mm = vyasa.memory
        if q:
            items = [m.public() for m, _ in mm.store.search(q, limit=limit, statuses=(status,) if status else ("active", "pending"))]
        else:
            items = [m.public() for m in mm.store.list(kind=kind or None, status=status or None, limit=min(limit, 200))]
        return {"items": items, "counts": mm.store.count(), "enabled": mm.enabled,
                "search": "keyword + meaning" if vyasa.retriever.embedder is not None else "keyword"}

    @app.post("/memory")
    def memory_add(m: MemoryIn):
        o = vyasa.memory.remember(m.text, provenance="added on the face")
        code = 200 if o.status in ("saved", "updated", "pending") else 422
        return JSONResponse({"status": o.status, "reason": o.reason,
                             "memory": o.memory.public() if o.memory else None}, status_code=code)

    @app.patch("/memory/{mid}")
    def memory_edit(mid: str, m: MemoryIn):
        o = vyasa.memory.correct(mid, m.text)
        if o.status == "refused":
            return JSONResponse({"status": o.status, "reason": o.reason}, status_code=422)
        return {"status": o.status, "memory": o.memory.public()}

    @app.post("/memory/{mid}/approve")
    def memory_approve(mid: str):
        m = vyasa.memory.approve(mid)
        return {"ok": True, "memory": m.public()} if m else JSONResponse({"ok": False}, status_code=404)

    @app.delete("/memory/{mid}")
    def memory_delete(mid: str):
        ok = vyasa.memory.forget(mid)
        if ok:
            vyasa.safety.audit("memory_delete", {"id": mid}, 1, "done", "deleted on the face")
        return {"ok": ok} if ok else JSONResponse({"ok": False}, status_code=404)

    @app.get("/memory/export")
    def memory_export(request: Request):
        if (bad := _mem_guard(request)) is not None:
            return bad
        return JSONResponse(vyasa.memory.store.export(),
                            headers={"Content-Disposition": 'attachment; filename="vyasa-memory.json"'})

    @app.get("/models/health")
    async def models_health():
        llm = vyasa.brain.llm
        return await llm.health() if hasattr(llm, "health") else {"local": {"ok": None}}

    @app.get("/app")
    async def desktop_app() -> FileResponse:
        return FileResponse(APP)

    @app.get("/classic")
    async def classic_app() -> FileResponse:
        return FileResponse(CLASSIC)

    @app.get("/vendor/{folder}/{name}")
    async def vendor(folder: str, name: str):
        """Vendored front-end files (ghostty-web, fonts). Fixed folders and known types only:
        no path traversal, and Windows' registry can't change the MIME type of a module script."""
        path = (VENDOR / folder / name).resolve()
        ext = path.suffix.lower()
        if folder not in ("ghostty-web", "fonts") or path.parent != (VENDOR / folder).resolve() \
                or ext not in VENDOR_TYPES or not path.is_file():
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(path, media_type=VENDOR_TYPES[ext], headers={"Cache-Control": "max-age=86400"})

    @app.get("/shared/hive.js")
    async def hive_js() -> FileResponse:
        return FileResponse(HIVE, media_type="text/javascript")

    @app.get("/safety")
    async def safety_view(request: Request):
        if not origin_ok(request.headers.get("origin")):
            return JSONResponse({"error": "origin not allowed"}, status_code=403)
        al = vyasa.cfg.allowlists
        return {"paused": vyasa.safety.paused, "folders": al.get("folders", []),
                "blocked_paths": al.get("blocked_paths", []),
                "approval_ttl_s": vyasa.safety.approvals.ttl_s,
                "kill_hotkey": vyasa.cfg.get("voice.kill_switch_hotkey", "ctrl+alt+v")}

    @app.get("/settings")
    async def settings_view(request: Request):
        if not origin_ok(request.headers.get("origin")):
            return JSONResponse({"error": "origin not allowed"}, status_code=403)
        from . import settings as app_settings
        return app_settings.view(vyasa)

    @app.patch("/settings")
    async def settings_change(change: SettingChange):
        from . import settings as app_settings
        if change.key not in app_settings.TOGGLES:
            why = app_settings.LOCKED.get(change.key, "That setting can't be changed from the app.")
            return JSONResponse({"ok": False, "error": why}, status_code=403)
        app_settings.apply(vyasa, change.key, change.value)
        vyasa.safety.audit("settings_change", {"key": change.key, "value": change.value}, 1, "done", "changed in the app")
        await vyasa.bus.emit("settings", key=change.key, value=change.value)
        return {"ok": True, **app_settings.view(vyasa)}

    @app.get("/swarm")
    async def swarm() -> FileResponse:
        return FileResponse(SWARM)

    @app.get("/agents")
    async def agents() -> dict:
        from ..agents import registry as agent_registry
        return {"agents": agent_registry.public(), "runs": vyasa.agents.list()}

    @app.post("/agents/runs/{run_id}/cancel")
    async def cancel_run(run_id: str):
        if vyasa.agents.get(run_id) is None:
            return JSONResponse({"ok": False, "error": "Unknown plan."}, status_code=404)
        return {"ok": vyasa.agents.cancel(run_id)}

    @app.get("/approvals")
    async def approvals() -> list:
        return vyasa.safety.approvals.pending()

    @app.post("/approvals/{approval_id}")
    async def decide(approval_id: str, d: Decision):
        try:
            a = vyasa.safety.approvals.resolve(approval_id, d.decision == "approve", via="face")
        except ApprovalError as e:
            return JSONResponse({"ok": False, "error": str(e)}, status_code=409)
        return {"ok": True, "status": a.status}

    @app.post("/kill")
    async def kill() -> dict:
        await vyasa.bus.emit("kill")
        return {"paused": vyasa.safety.paused}

    @app.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        if socket.headers.get("host", "") not in hosts or not origin_ok(socket.headers.get("origin")):
            await socket.close(code=1008)          # policy violation: foreign site or host
            return
        await socket.accept()
        clients.add(socket)
        await socket.send_text(json.dumps({"type": "state", "state": vyasa.state.state.value}))
        for a in vyasa.safety.approvals.pending():  # re-show anything still waiting after a reconnect
            await socket.send_text(json.dumps({"type": "approval", **a}))
        for r in vyasa.agents.list()[:1]:           # and the latest plan, for the swarm view
            await socket.send_text(json.dumps({"type": "agent_run", "step": None, **r}, default=str))
        for r in vyasa.tasks.list(active=True):     # and every task still running
            await socket.send_text(json.dumps({"type": "task", **r.public()}, default=str))
        try:
            while True:
                await socket.receive_text()        # keep-alive; commands go through POST
        except WebSocketDisconnect:
            clients.discard(socket)

    @app.websocket("/term")
    async def term(socket: WebSocket) -> None:
        """The desktop window's terminal: streams the Kali-style screen (vyasa/tui/face.py) and
        takes keystrokes. It runs no shell; actions go through the same API as everything else."""
        if socket.headers.get("host", "") not in hosts or not origin_ok(socket.headers.get("origin")):
            await socket.close(code=1008)
            return
        await socket.accept()
        await serve_term(vyasa, app, socket, next(iter(sorted(hosts))))

    return app


TERM_FPS = 20
MAX_TERM_INPUT = 4096


async def serve_term(vyasa, app, socket, host: str) -> None:
    import asyncio
    import time

    import httpx

    from ..tui.face import KaliFace, parse_keys, perform, snapshot
    # the window's side panels show the hive and the system stats, so the terminal's home is the history alone
    face = KaliFace(tabs=False, dot_aspect=1.15, theme=str(vyasa.cfg.get("ui.theme", "horizon")), home_hive=False)
    face.connected = True
    face.on_event({"type": "state", "state": vyasa.state.state.value})
    for a in vyasa.safety.approvals.pending():
        face.on_event({"type": "approval", **a})
    for r in vyasa.tasks.list(active=True):
        face.on_event({"type": "task", **r.public()})
    size = {"cols": 120, "rows": 36, "paused": False}
    t0 = time.monotonic()

    def on_event(e: dict) -> None:
        face.on_event(json.loads(json.dumps(e, default=str)), time.monotonic() - t0)
    vyasa.bus.subscribe("*", on_event)
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"http://{host}", timeout=10)
    alive = True

    async def control() -> None:
        await socket.send_text("\x00" + json.dumps({"view": face.view, "paused": vyasa.safety.paused}))

    async def handle(raw: str) -> None:
        msg = json.loads(raw[:MAX_TERM_INPUT])
        if not isinstance(msg, dict):
            return
        kind = msg.get("type")
        if kind == "resize":
            size["cols"] = max(40, min(400, int(msg.get("cols", 120))))
            size["rows"] = max(14, min(200, int(msg.get("rows", 36))))
        elif kind in ("pause", "resume"):
            size["paused"] = kind == "pause"
        elif kind == "view":
            face.key("view:" + str(msg.get("view", "")))
            await control()
        elif kind == "input":
            for k in parse_keys(str(msg.get("data", ""))[:MAX_TERM_INPUT]):
                action = face.key(k)
                if not action or action[0] == "quit":    # the window closes itself; Ctrl+C does nothing here
                    continue
                if action[0] == "view":
                    await control()
                    continue
                await perform(client, face, action)
                face.data = await snapshot(client)
                await control()

    async def receive() -> None:
        nonlocal alive
        try:
            while alive:
                raw = await socket.receive_text()
                try:
                    await handle(raw)
                except (ValueError, TypeError):
                    pass                                  # a malformed (or over-long, cut) message ends nothing but itself
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            alive = False

    def stats() -> dict:
        """What the window's side panels show (the eDEX-style columns). Local numbers only."""
        out = {"state": face.state, "paused": vyasa.safety.paused, "user": face.user,
               "approval": bool(face.approval and face.approval_line and face.approval_line[0] == "!")}
        try:
            import psutil
            vm = psutil.virtual_memory()
            out.update(cpu=psutil.cpu_percent(None), cores=psutil.cpu_count() or 1,
                       ram=[round(vm.used / 2 ** 30, 2), round(vm.total / 2 ** 30, 2)],
                       up=int(time.time() - psutil.Process().create_time()))
        except Exception:
            pass
        d, s = face.data, (face.data.get("settings") or {})
        out["tasks"] = [{"title": t.get("title", ""), "progress": t.get("progress"), "message": t.get("message") or "",
                         "owner": "agents" if t.get("kind") == "agent" else
                                  "you" if t.get("owner") in (None, "", "orchestrator") else t.get("owner")} for t in ((d.get("tasks") or {}).get("active") or [])[:6]]
        busy = {st.get("agent") for r in (d.get("runs") or []) if r.get("status") in ("running", "queued")
                for st in r.get("steps", []) if st.get("status") == "running"}
        out["agents"] = [{"name": a.get("name", ""), "busy": a.get("name") in busy} for a in (d.get("agents") or [])]
        out.update(memory=d.get("memory_count", 0), pending=len(d.get("pending") or []), version=s.get("version", ""),
                   api=(s.get("locked") or {}).get("api", ""), models=s.get("models") or {},
                   cloud=bool((s.get("locked") or {}).get("cloud.enabled")))
        return out

    async def refresh() -> None:
        while alive:
            face.data = await snapshot(client)
            await socket.send_text("\x00" + json.dumps({"stats": stats()}, default=str))
            await asyncio.sleep(1.0)

    async def draw() -> None:
        nonlocal alive
        await socket.send_text("\x1b[?25l\x1b[2J")
        await control()
        next_frame = time.monotonic()
        try:
            while alive:
                if not size["paused"]:
                    await socket.send_text(face.render(time.monotonic() - t0, size["cols"], size["rows"]))
                next_frame += 1 / TERM_FPS
                await asyncio.sleep(max(0.0, next_frame - time.monotonic()))
                if time.monotonic() - next_frame > 0.5:
                    next_frame = time.monotonic()
        except Exception:
            alive = False

    tasks = [asyncio.create_task(x()) for x in (receive, refresh, draw)]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        alive = False
        for t in tasks:
            t.cancel()
        vyasa.bus.unsubscribe("*", on_event)
        await client.aclose()


async def serve(vyasa, host: str, port: int) -> None:
    import uvicorn
    if not is_loopback(host):
        raise SystemExit(
            f"Refusing to listen on {host}: the API has no login yet, so it only binds to "
            "127.0.0.1. Remote access arrives in Phase 8 with pairing and authentication.")
    # lifespan off: Vyasa uses no startup/shutdown hooks, and uvicorn would print a traceback when
    # it's stopped. log_config None: uvicorn logs through Vyasa's (redacted) handlers, so nothing is
    # printed over the terminal face.
    config = uvicorn.Config(create_app(vyasa, port), host=host, port=port, log_level="warning",
                            lifespan="off", log_config=None)
    await uvicorn.Server(config).serve()
