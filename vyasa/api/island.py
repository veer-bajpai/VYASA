"""The island's API (ui/island): a small always-on-top bar at the top of the screen, in urPal's style,
showing what Vyasa is doing, with Home, History, Library and Autopilot when you open it.

Same rules as the rest of the API: loopback only, same-origin for anything that changes something or reads
something private (history, file previews), and every change is audited. The island has no powers the
face doesn't have: commands go through the same orchestrator and safety gateway.
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..config import ROOT

ISLAND_DIR = ROOT / "ui" / "island"
PAGE = ISLAND_DIR / "index.html"
ASSETS = {"island.js": "text/javascript", "island.css": "text/css"}
SUGGESTIONS = ["Open VS Code and my projects folder", "What's on my to-do list?", "Read this error to me",
               "Write a packing list for Goa in Notepad", "How's my RAM?", "Set a timer for 25 minutes"]


class VoicePick(BaseModel):
    preset: str = Field(max_length=32)


class Meter(BaseModel):
    seconds: float = Field(default=30, ge=0, le=120)


class Trust(BaseModel):
    app: str = Field(min_length=1, max_length=80)
    trusted: bool


def greeting(hour: int | None = None) -> str:
    h = time.localtime().tm_hour if hour is None else hour
    return "Good morning" if 5 <= h < 12 else "Good afternoon" if 12 <= h < 17 else "Good evening" if 17 <= h < 22 \
        else "Working late"


def system_glance() -> dict:
    out: dict = {}
    try:
        import psutil
        vm = psutil.virtual_memory()
        out["ram_free_gb"] = round(vm.available / 2 ** 30, 1)
        out["ram_total_gb"] = round(vm.total / 2 ** 30, 1)
        out["cpu"] = psutil.cpu_percent(None)
        b = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        if b is not None:
            out["battery"] = {"percent": round(b.percent), "charging": bool(b.power_plugged)}
    except Exception:
        pass
    return out


def mount(app, vyasa, origin_ok, run_text) -> None:
    """run_text(text) starts a command the same way POST /command does; returns a response or None."""
    _health: dict = {"at": 0.0, "value": None}

    def private(request: Request):
        if not origin_ok(request.headers.get("origin")):
            return JSONResponse({"error": "origin not allowed"}, status_code=403)
        return None

    @app.get("/island")
    async def island_page() -> FileResponse:
        return FileResponse(PAGE)

    @app.get("/island/{name}")
    async def island_asset(name: str):
        if name not in ASSETS or not (ISLAND_DIR / name).is_file():
            return JSONResponse({"error": "not found"}, status_code=404)
        return FileResponse(ISLAND_DIR / name, media_type=ASSETS[name])

    async def model_health() -> dict:
        if time.monotonic() - _health["at"] < 20 and _health["value"] is not None:
            return _health["value"]
        llm = vyasa.brain.llm
        try:
            value = await asyncio.wait_for(llm.health(), 3) if hasattr(llm, "health") else {}
        except Exception:
            value = {"local": {"ok": False}}
        _health.update(at=time.monotonic(), value=value)
        return value

    @app.get("/api/island/glance")
    async def glance(request: Request):
        if (bad := private(request)) is not None:
            return bad
        io = getattr(vyasa, "io", None)
        health = await model_health()
        local = (health or {}).get("local") or {}
        mem_pending = 0
        try:
            counts = vyasa.memory.store.count() or {}           # {kind: {status: n}}
            mem_pending = sum(int((v or {}).get("pending", 0)) for v in counts.values() if isinstance(v, dict))
        except Exception:
            pass
        return {"state": vyasa.state.state.value, "paused": vyasa.safety.paused,
                "greeting": greeting(), "address": vyasa.cfg.get("user.address", "sir"),
                "voice": io.public() if hasattr(io, "public") else {"mode": "text"},
                "models": {"ok": local.get("ok"), "agent": vyasa.cfg.get("llm.agent_model"),
                           "router": vyasa.cfg.get("llm.router_model")},
                "system": system_glance(), "suggestions": SUGGESTIONS[:4],
                "pending_approvals": len(vyasa.safety.approvals.pending()),
                "active_tasks": len(vyasa.tasks.list(active=True)),
                "memory_pending": mem_pending,
                "kill_hotkey": vyasa.cfg.get("voice.kill_switch_hotkey", "ctrl+alt+v"),
                "ptt_hotkey": vyasa.cfg.get("voice.push_to_talk_hotkey", "ctrl+space")}

    @app.get("/api/island/history")
    async def history(request: Request, q: str = "", limit: int = 60):
        if (bad := private(request)) is not None:
            return bad
        rows = vyasa.turns.history(max(1, min(limit, 300)), q[:100])
        return {"items": rows, "counts": _counts(rows)}

    @app.post("/api/island/history/{turn_id}/again")
    async def run_again(turn_id: str):
        t = vyasa.turns.get(turn_id)
        if t is None:
            return JSONResponse({"ok": False, "error": "Unknown task."}, status_code=404)
        return await run_text(t["text"])

    @app.get("/api/island/approvals/{approval_id}/preview")
    async def approval_preview(request: Request, approval_id: str):
        """What the approval card shows: Old / New for a file change, the path for a delete."""
        if (bad := private(request)) is not None:
            return bad
        a = vyasa.safety.approvals.get(approval_id)
        if a is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        out = {"id": a.id, "tool": a.tool, "prompt": a.prompt, "status": a.status,
               "expires_in": max(0, round(a.expires - time.time()))}
        args = a.args or {}
        if a.tool == "write_file" and args.get("path"):
            from ..tools.files import preview_change
            if not vyasa.safety.path_allowed(args["path"]):
                return JSONResponse({"error": "outside the allowed folders"}, status_code=403)
            out["file"] = await asyncio.get_running_loop().run_in_executor(
                None, preview_change, args["path"], args.get("content", ""), args.get("mode", "create"))
        elif a.tool == "delete_file" and args.get("path"):
            out["delete"] = {"path": args["path"], "name": Path(args["path"]).name}
        elif a.tool == "run_command":
            out["command"] = {"command": args.get("command", ""), "folder": args.get("folder", "")}
        return out

    @app.get("/api/island/voices")
    async def voices(request: Request):
        from ..voice import presets
        io = getattr(vyasa, "io", None)
        current = getattr(io, "preset", None) or presets.load_choice(vyasa.cfg.data_dir,
                                                                      str(vyasa.cfg.get("voice.preset", "") or ""))
        return {**presets.public(current), "voice_mode": hasattr(io, "tts")}

    @app.post("/api/island/voice")
    async def set_voice(pick: VoicePick):
        from ..voice import presets
        key = presets.resolve(pick.preset)
        if key is None:
            return JSONResponse({"ok": False, "error": "Unknown voice."}, status_code=400)
        if not vyasa.bus._subs.get("voice_switch"):
            return JSONResponse({"ok": False, "error": "Voices change only in voice mode."}, status_code=409)
        await vyasa.bus.emit("voice_switch", preset=key)
        now = presets.load_choice(vyasa.cfg.data_dir, "")
        vyasa.safety.audit("switch_voice", {"voice": key}, 1, "done" if now == key else "failed", "changed in the island")
        return {"ok": now == key, "preset": now or key}

    @app.post("/api/island/listen")
    async def listen_now():
        """The island's mic button: the same as pressing the push-to-talk hotkey."""
        if vyasa.safety.paused:
            return JSONResponse({"ok": False, "error": "Vyasa is paused."}, status_code=409)
        if not vyasa.bus._subs.get("ptt"):
            return JSONResponse({"ok": False, "error": "The microphone is off in typing mode."}, status_code=409)
        await vyasa.bus.emit("ptt")
        return {"ok": True}

    @app.post("/api/island/wake-meter")
    async def wake_meter(m: Meter):
        await vyasa.bus.emit("wake_meter", seconds=m.seconds)
        return {"ok": True}

    @app.get("/api/island/autopilot")
    async def autopilot(request: Request):
        if (bad := private(request)) is not None:
            return bad
        return {"apps": vyasa.autopilot.public()}

    @app.post("/api/island/autopilot")
    async def trust(t: Trust):
        try:
            vyasa.autopilot.set_trust(t.app, t.trusted)
        except ValueError:
            return JSONResponse({"ok": False, "error": "Which app?"}, status_code=400)
        vyasa.safety.audit("autopilot", {"app": t.app, "trusted": t.trusted}, 1, "done", "changed in the island")
        await vyasa.bus.emit("autopilot", app=t.app.lower(), trusted=t.trusted)
        return {"ok": True, "apps": vyasa.autopilot.public()}


def _counts(rows: list[dict]) -> dict:
    today = time.strftime("%Y-%m-%d")
    out = {"today": 0, "fine": 0, "declined": 0, "failed": 0, "kinds": {}}
    for r in rows:
        if time.strftime("%Y-%m-%d", time.localtime(r.get("ts", 0))) != today:
            continue
        out["today"] += 1
        o = r.get("outcome")
        out["fine" if o in ("done", "answered") else "declined" if o == "declined" else "failed"] += 1
        for s in r.get("steps", []):
            out["kinds"][s.get("kind", "other")] = out["kinds"].get(s.get("kind", "other"), 0) + 1
    return out
