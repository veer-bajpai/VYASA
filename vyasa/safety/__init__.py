"""Risk tiers, allowlists and the audit log. The tier, not the model, decides what runs."""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

from .approval import Approval, ApprovalError, ApprovalManager, action_hash  # noqa: F401  (re-exported)
from .redact import redact, redact_text


class Tier(IntEnum):
    READ = 0        # looks, changes nothing: runs at once
    REVERSIBLE = 1  # easy to undo: runs, then says what it did
    RISKY = 2       # hard to undo or leaves the PC: needs "confirm"
    NEVER = 3       # not allowed at all


YES = {"confirm", "yes", "yes please", "do it", "go ahead", "proceed", "haan", "ha", "ok", "okay",
       "sure", "yep", "yeah", "affirmative"}
NO = {"no", "cancel", "stop", "don't", "dont", "never mind", "nevermind", "nahi", "nope", "abort"}


def is_yes(text: str | None) -> bool:
    if not text:
        return False
    t = text.lower().strip(" .,!?")
    return t in YES or t.startswith("confirm") or t.startswith("yes")


@dataclass
class Decision:
    action: str            # "run" | "confirm" | "refuse"
    reason: str = ""
    prompt: str = ""


class SafetyGate:
    """The one gateway every tool call passes through: tier decision, path checks,
    approvals bound to the exact action, and the redacted audit log."""

    def __init__(self, allowlists: dict, audit_path: Path, approval_ttl_s: float = 30.0) -> None:
        self.allowed_folders = [self._norm(p) for p in allowlists.get("folders", [])]
        self.blocked = [self._norm(p) for p in allowlists.get("blocked_paths", [])]
        self.bulk_limit = int(allowlists.get("bulk_file_limit", 10))
        self.audit_path = audit_path
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        self.paused = False      # kill switch
        self.approvals = ApprovalManager(approval_ttl_s)

    @staticmethod
    def _norm(p: str | os.PathLike) -> str:
        # realpath resolves symlinks and junctions so they can't be used to escape the allowlist
        return os.path.normcase(os.path.realpath(os.path.expanduser(str(p)))).replace("\\", "/")

    def path_allowed(self, path: str | os.PathLike) -> bool:
        p = self._norm(path)
        if any(p == b or p.startswith(b + "/") for b in self.blocked):
            return False
        return any(p == a or p.startswith(a + "/") for a in self.allowed_folders)

    def decide(self, tool, args: dict, preview: str = "", tier: int | None = None) -> Decision:
        """`tier` is the per-call risk from the tool's plan; it can raise, never lower, the tool's tier."""
        if self.paused:
            return Decision("refuse", "I'm paused. Press the kill switch again to resume.")
        tier = Tier(max(int(tool.tier), int(tier))) if tier is not None else Tier(tool.tier)
        if tier == Tier.NEVER:
            return Decision("refuse", preview or "That's something you'll need to do yourself.")
        for key in ("path", "src", "dst", "folder"):
            if key in args and args[key] and not self.path_allowed(args[key]):
                return Decision("refuse", "That folder is outside the ones I'm allowed to touch.")
        count = args.get("count")
        if tier < Tier.RISKY and isinstance(count, int) and count > self.bulk_limit:
            tier = Tier.RISKY
        if tier == Tier.RISKY:
            prompt = preview or (tool.confirm_text(args) if tool.confirm_text
                                 else f"This will {tool.description.lower()}")
            return Decision("confirm", prompt=f"{prompt.rstrip('.')}. Say confirm to proceed.")
        return Decision("run")

    def audit(self, tool_name: str, args: dict, tier: int, outcome: str, detail: str = "",
              remote: bool = False) -> None:
        row = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": tool_name, "args": redact(args),
               "tier": int(tier), "outcome": outcome, "detail": redact_text(detail or ""), "remote": remote}
        from ..core.jsonlog import append_jsonl
        append_jsonl(self.audit_path, row)

    def recent(self, n: int = 50) -> list[dict]:
        if not self.audit_path.exists():
            return []
        lines = self.audit_path.read_text(encoding="utf-8").splitlines()[-n:]
        return [json.loads(l) for l in lines if l.strip()]
