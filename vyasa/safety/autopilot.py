"""Autopilot, after urPal's: trust an app once and Vyasa stops asking about routine confirmations in it.

What Autopilot can skip, in a trusted app only:
  - pressing Enter, or typing and pressing Enter
  - clicking a dialog's OK / Yes / Continue / Apply / Save changes
What it never skips, trusted or not:
  - anything with send, delete, pay, buy, install, sign out ... in it (destructive clicks)
  - clicks found only by reading the screen (coordinate fallback), closing keys (Alt+F4, Ctrl+W) and other
    unknown key combos
  - every non-computer action: commands, files, settings, shutdown, memory, the cloud
  - anything while the kill switch is on (the gateway refuses before Autopilot is asked)
Trusted apps live in data/autopilot.json; every action Autopilot let through is tagged in the audit log.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

SKIPPABLE = {"confirm-word", "submit", "enter"}
COMPUTER_TOOLS = {"click", "type_text", "press_keys"}
MAX_SEEN = 40


class Autopilot:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.trusted: dict[str, float] = {}
        self.seen: dict[str, dict] = {}            # app -> {"last": ts, "actions": n, "auto": n}
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.trusted = {str(k): float(v) for k, v in (raw.get("trusted") or {}).items()}
            self.seen = {str(k): dict(v) for k, v in (raw.get("seen") or {}).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            self.trusted, self.seen = {}, {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"trusted": self.trusted, "seen": self.seen}, indent=1), encoding="utf-8")

    def note(self, app: str, auto: bool = False) -> None:
        """An app Vyasa acted in: it gets a card in the island's Autopilot tab."""
        if not app:
            return
        s = self.seen.setdefault(app, {"last": 0, "actions": 0, "auto": 0})
        s["last"] = time.time()
        s["actions"] = int(s.get("actions", 0)) + 1
        s["auto"] = int(s.get("auto", 0)) + (1 if auto else 0)
        if len(self.seen) > MAX_SEEN:
            for old in sorted(self.seen, key=lambda a: self.seen[a].get("last", 0))[:len(self.seen) - MAX_SEEN]:
                if old not in self.trusted:
                    self.seen.pop(old, None)
        self._save()

    def set_trust(self, app: str, trusted: bool) -> None:
        app = app.strip().lower()
        if not app:
            raise ValueError("no app")
        if trusted:
            self.trusted[app] = time.time()
            self.seen.setdefault(app, {"last": time.time(), "actions": 0, "auto": 0})
        else:
            self.trusted.pop(app, None)
        self._save()

    def allows(self, tool: str, plan) -> bool:
        app = (getattr(plan, "app", "") or "").lower()
        why = getattr(plan, "why", "") or ""
        return tool in COMPUTER_TOOLS and app in self.trusted and why in SKIPPABLE

    def public(self) -> list[dict]:
        apps = set(self.seen) | set(self.trusted)
        out = [{"app": a, "trusted": a in self.trusted, **{k: self.seen.get(a, {}).get(k, 0) for k in ("last", "actions", "auto")}}
               for a in apps]
        return sorted(out, key=lambda r: (not r["trusted"], -float(r["last"] or 0)))
