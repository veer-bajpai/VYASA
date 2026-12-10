"""Task history for the island: one line per request you made (what you said, the steps it took, how it
ended), in data/turns.jsonl. The audit log stays the record of every tool call; this is the readable view
of it, grouped by request, with "Run again".
"""
from __future__ import annotations

import json
import secrets
import time
from pathlib import Path

from ..safety.redact import redact_text
from .jsonlog import append_jsonl

KIND = {"open_app": "apps", "close_app": "apps", "switch_to": "apps", "window": "apps", "end_app": "apps",
        "run_command": "commands", "write_file": "files", "delete_file": "files", "move_file": "files",
        "copy_file": "files", "rename_file": "files", "create_folder": "files", "open_file": "files",
        "list_folder": "files", "find_file": "files", "open_folder": "files", "read_screen": "screen",
        "explain_screen": "screen", "list_windows": "screen", "browse": "web", "read_page": "web",
        "open_url": "web", "web_search": "web", "click": "apps", "type_text": "apps", "press_keys": "apps",
        "set_timer": "timers", "add_note": "notes", "add_todo": "notes", "list_todos": "notes",
        "complete_todo": "notes", "switch_voice": "voice", "list_voices": "voice"}
MAX_READ = 2000


class TurnLog:
    def __init__(self, path: Path, bus=None) -> None:
        self.path = path
        self.bus = bus
        self.current: dict | None = None

    def begin(self, text: str) -> dict:
        self.current = {"id": secrets.token_urlsafe(6), "ts": time.time(), "text": redact_text(text)[:300],
                        "steps": [], "outcome": "running", "reply": ""}
        return self.current

    def step(self, tool: str, status: str, say: str = "", app: str = "", autopilot: bool = False) -> None:
        if self.current is None:
            return
        self.current["steps"].append({"tool": tool, "kind": KIND.get(tool, "other"), "status": status,
                                      "say": redact_text(say or "")[:200], "app": app, "autopilot": autopilot})

    def end(self, outcome: str | None = None, reply: str = "") -> dict | None:
        t, self.current = self.current, None
        if t is None:
            return None
        if outcome is None:
            st = [s["status"] for s in t["steps"]]
            outcome = ("answered" if not st else "declined" if "declined" in st else
                       "failed" if any(s in ("failed", "refused", "cancelled") for s in st) else "done")
        t["outcome"] = outcome
        t["reply"] = redact_text(reply or "")[:200]
        t["ms"] = round((time.time() - t["ts"]) * 1000)
        append_jsonl(self.path, t)
        return t

    def history(self, limit: int = 100, q: str = "") -> list[dict]:
        if not self.path.exists():
            return []
        rows = []
        for line in self.path.read_text(encoding="utf-8").splitlines()[-MAX_READ:]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        if q:
            ql = q.lower()
            rows = [r for r in rows if ql in r.get("text", "").lower()
                    or any(ql in s.get("say", "").lower() for s in r.get("steps", []))]
        return list(reversed(rows))[:limit]

    def get(self, turn_id: str) -> dict | None:
        return next((r for r in self.history(MAX_READ) if r.get("id") == turn_id), None)
