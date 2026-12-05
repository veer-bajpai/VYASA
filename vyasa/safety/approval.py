"""Approval tokens: a risky action may run only with an approval that is bound to that exact
tool and those exact arguments, is still within its expiry, and has not been used before.

Voice ("confirm") and the face's Approve button both resolve the same token, so there is
one approval path whichever way the user answers.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field


class ApprovalError(Exception):
    """Why an approval could not be used. The message is safe to speak."""


def action_hash(tool: str, args: dict) -> str:
    blob = json.dumps({"tool": tool, "args": args}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass
class Approval:
    id: str
    tool: str
    args: dict
    digest: str
    prompt: str
    created: float
    expires: float
    status: str = "pending"          # pending | approved | denied | expired | used
    via: str = ""
    future: asyncio.Future | None = field(default=None, repr=False)

    def public(self) -> dict:
        return {"id": self.id, "tool": self.tool, "args": self.args, "prompt": self.prompt,
                "status": self.status, "expires_in": max(0, round(self.expires - time.time()))}


class ApprovalManager:
    def __init__(self, ttl_s: float = 30.0, clock=time.time) -> None:
        self.ttl_s = ttl_s
        self.clock = clock
        self._items: dict[str, Approval] = {}

    def request(self, tool: str, args: dict, prompt: str) -> Approval:
        frozen = copy.deepcopy(args)
        now = self.clock()
        a = Approval(id=secrets.token_urlsafe(9), tool=tool, args=frozen,
                     digest=action_hash(tool, frozen), prompt=prompt, created=now,
                     expires=now + self.ttl_s)
        try:
            a.future = asyncio.get_running_loop().create_future()
        except RuntimeError:
            a.future = None
        self._items[a.id] = a
        return a

    def get(self, approval_id: str) -> Approval | None:
        return self._items.get(approval_id)

    def pending(self) -> list[dict]:
        self._expire()
        return [a.public() for a in self._items.values() if a.status == "pending"]

    def resolve(self, approval_id: str, approved: bool, via: str) -> Approval:
        a = self._items.get(approval_id)
        if a is None:
            raise ApprovalError("That approval doesn't exist.")
        self._expire()
        if a.status != "pending":
            raise ApprovalError(f"That approval is already {a.status}.")
        a.status = "approved" if approved else "denied"
        a.via = via
        if a.future is not None and not a.future.done():
            a.future.set_result(approved)
        return a

    def consume(self, approval_id: str, tool: str, args: dict) -> dict:
        """Check the approval matches this exact action, mark it used, return the frozen args."""
        a = self._items.get(approval_id)
        if a is None:
            raise ApprovalError("That approval doesn't exist.")
        if self.clock() > a.expires and a.status in ("pending", "approved"):
            a.status = "expired"
        if a.status != "approved":
            raise ApprovalError({"denied": "You declined that.", "expired": "That approval expired.",
                                 "used": "That approval was already used.",
                                 "pending": "That hasn't been approved."}.get(a.status, "Not approved."))
        if a.tool != tool or a.digest != action_hash(tool, args):
            raise ApprovalError("The action changed after you approved it, so I stopped.")
        a.status = "used"
        return copy.deepcopy(a.args)

    def cancel_all(self) -> int:
        n = 0
        for a in self._items.values():
            if a.status == "pending":
                a.status = "denied"
                a.via = "kill switch"
                if a.future is not None and not a.future.done():
                    a.future.set_result(False)
                n += 1
        return n

    def _expire(self) -> None:
        now = self.clock()
        for a in self._items.values():
            if a.status == "pending" and now > a.expires:
                a.status = "expired"
                if a.future is not None and not a.future.done():
                    a.future.set_result(False)
        # keep the store small
        if len(self._items) > 200:
            for k in [k for k, v in self._items.items() if v.status in ("used", "denied", "expired")][:100]:
                self._items.pop(k, None)
