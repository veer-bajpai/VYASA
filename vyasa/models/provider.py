"""Model providers and the router every model call goes through.

ModelRouter offers the same chat / stream / models interface as the old single client, and adds:
- retries with backoff for transient errors (connection refused, timeouts, 5xx, 429)
- fallback models (`llm.fallback_models`), tried in order when a model fails
- health checks with timing (`health()`), shown in `/models/health`
- local-first privacy: models named "cloud:<model>" go to the optional cloud provider, which is
  OFF by default; when on, every request needs your approval after a redacted preview.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import AsyncIterator, Awaitable, Callable

from ..brain.llm import LLMClient, LLMUnavailable
from ..safety.redact import redact_text

log = logging.getLogger("vyasa.models")
CLOUD_PREFIX = "cloud:"


class CloudBlocked(LLMUnavailable):
    """A cloud call was refused (off, not approved, or no key). Never retried."""

    def __init__(self, message: str) -> None:
        super().__init__(message, retryable=False)


@dataclass
class CloudPreview:
    model: str
    chars: int
    includes_screen_text: bool
    excerpt: str                                  # redacted start of your latest message

    def describe(self) -> str:
        extra = " It includes text read from your screen." if self.includes_screen_text else ""
        return (f"Send about {self.chars} characters to the cloud model {self.model}? "
                f"It starts: “{self.excerpt}”.{extra}")


def _content_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    return ""


def redact_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            out.append({**m, "content": redact_text_full(c)})
        elif isinstance(c, list):                  # images are dropped before any cloud call
            out.append({**m, "content": " ".join(redact_text_full(p.get("text", "")) for p in c
                                                 if isinstance(p, dict) and p.get("type") == "text")})
        else:
            out.append(m)
    return out


def redact_text_full(text: str) -> str:
    """Like redact_text, but without the length cut (prompts must stay whole)."""
    from ..safety.redact import PATTERNS
    for rx, repl in PATTERNS:
        text = rx.sub(repl, text)
    return text


class ModelRouter:
    def __init__(self, cfg, local: LLMClient | None = None, cloud: LLMClient | None = None) -> None:
        self.cfg = cfg
        self.local = local or LLMClient(cfg.get("llm.base_url", "http://127.0.0.1:8080/v1"),
                                        cfg.get("llm.timeout_s", 60))
        self.retries = int(cfg.get("llm.retries", 2))
        self.backoff_s = float(cfg.get("llm.retry_backoff_s", 0.4))
        self.fallbacks: dict[str, list[str]] = dict(cfg.get("llm.fallback_models", {}) or {})
        c = cfg.get("cloud", {}) or {}
        self.cloud_enabled = bool(c.get("enabled", False))
        self.cloud_requires_approval = bool(c.get("require_approval", True))
        self._cloud = cloud
        self._cloud_cfg = c
        self.approver: Callable[[CloudPreview], Awaitable[bool]] | None = None   # set by the orchestrator
        self.audit: Callable[[str, dict], None] | None = None
        self._health: dict = {}
        self._down_until = 0.0              # local server unreachable: fail fast until then
        self.down_grace_s = 5.0
        self.stats = {"calls": 0, "retries": 0, "fallbacks": 0, "cloud_calls": 0, "cloud_blocked": 0}

    # ---------- plumbing ----------
    def _chain(self, model: str) -> list[str]:
        return [model] + [m for m in self.fallbacks.get(model, []) if m != model]

    def _cloud_client(self) -> LLMClient:
        if self._cloud is None:
            key = os.environ.get(self._cloud_cfg.get("api_key_env", "VYASA_CLOUD_API_KEY"), "")
            base = self._cloud_cfg.get("base_url", "")
            if not key or not base:
                raise CloudBlocked("Cloud models are on, but no cloud address or API key is set.")
            self._cloud = LLMClient(base, self.cfg.get("llm.timeout_s", 60), api_key=key)
        return self._cloud

    async def _gate(self, model: str, messages: list[dict]) -> tuple[LLMClient, str, list[dict]]:
        """Returns (client, model name, messages) for this call, enforcing the cloud policy."""
        if not model.startswith(CLOUD_PREFIX):
            return self.local, model, messages
        name = model[len(CLOUD_PREFIX):]
        if not self.cloud_enabled:
            self.stats["cloud_blocked"] += 1
            raise CloudBlocked("Cloud models are turned off; Vyasa is running local-only.")
        safe = redact_messages(messages)
        last_user = next((_content_text(m["content"]) for m in reversed(safe) if m.get("role") == "user"), "")
        preview = CloudPreview(name, sum(len(_content_text(m.get("content"))) for m in safe),
                               "SCREEN_TEXT" in last_user, redact_text(last_user)[:160])
        if self.cloud_requires_approval:
            if self.approver is None or not await self.approver(preview):
                self.stats["cloud_blocked"] += 1
                if self.audit:
                    self.audit("cloud_request", {"model": name, "chars": preview.chars, "outcome": "declined"})
                raise CloudBlocked("You didn't approve sending that to the cloud, so I kept it local.")
        if self.audit:
            self.audit("cloud_request", {"model": name, "chars": preview.chars, "outcome": "sent"})
        self.stats["cloud_calls"] += 1
        return self._cloud_client(), name, safe

    def _local_down(self, client) -> bool:
        return client is self.local and time.monotonic() < self._down_until

    def _mark(self, client, e: LLMUnavailable, attempt: int) -> bool:
        """Returns True if the caller should stop trying this provider entirely."""
        if client is self.local and getattr(e, "unreachable", False) and attempt >= 1:
            self._down_until = time.monotonic() + self.down_grace_s   # every local model is on this server
            return True
        return False

    async def _sleep(self, attempt: int) -> None:
        self.stats["retries"] += 1
        await asyncio.sleep(self.backoff_s * attempt)

    # ---------- interface used by the brain and vision ----------
    async def chat(self, model: str, messages: list[dict], **kw) -> str:
        last: LLMUnavailable | None = None
        for i, name in enumerate(self._chain(model)):
            if i:
                self.stats["fallbacks"] += 1
                log.warning("Falling back from %s to %s", model, name)
            try:
                client, real, msgs = await self._gate(name, messages)
            except CloudBlocked as e:
                last = e
                continue
            if self._local_down(client):
                last = LLMUnavailable("The local model server isn't reachable.", unreachable=True)
                break
            stop = False
            for attempt in range(self.retries + 1):
                self.stats["calls"] += 1
                try:
                    return await client.chat(real, msgs, **kw)
                except LLMUnavailable as e:
                    last = e
                    stop = self._mark(client, e, attempt)
                    if stop or not e.retryable or attempt == self.retries:
                        break
                    await self._sleep(attempt + 1)
            if stop:
                break
        raise last or LLMUnavailable("No model available.")

    async def stream(self, model: str, messages: list[dict], **kw) -> AsyncIterator[str]:
        """Retries and falls back only before the first token; a stream that breaks halfway
        ends there (repeating half an answer would be worse)."""
        last: LLMUnavailable | None = None
        for i, name in enumerate(self._chain(model)):
            if i:
                self.stats["fallbacks"] += 1
                log.warning("Falling back from %s to %s", model, name)
            try:
                client, real, msgs = await self._gate(name, messages)
            except CloudBlocked as e:
                last = e
                continue
            if self._local_down(client):
                last = LLMUnavailable("The local model server isn't reachable.", unreachable=True)
                break
            stop = False
            for attempt in range(self.retries + 1):
                self.stats["calls"] += 1
                started = False
                try:
                    async for delta in client.stream(real, msgs, **kw):
                        started = True
                        yield delta
                    return
                except LLMUnavailable as e:
                    last = e
                    if started:
                        return
                    stop = self._mark(client, e, attempt)
                    if stop or not e.retryable or attempt == self.retries:
                        break
                    await self._sleep(attempt + 1)
            if stop:
                break
        raise last or LLMUnavailable("No model available.")

    async def models(self) -> list[str]:
        return await self.local.models()

    async def health(self, max_age_s: float = 30) -> dict:
        if self._health and time.time() - self._health.get("checked", 0) < max_age_s:
            return self._health
        t0 = time.perf_counter()
        try:
            names = await self.local.models()
            ok, err = True, ""
        except LLMUnavailable as e:
            names, ok, err = [], False, str(e)
        wanted = [self.cfg.get("llm.agent_model"), self.cfg.get("llm.router_model")]
        self._health = {"local": {"ok": ok, "error": err, "latency_ms": round((time.perf_counter() - t0) * 1000),
                                  "models": names, "missing": [m for m in wanted if m and m not in names]},
                        "cloud": {"enabled": self.cloud_enabled, "requires_approval": self.cloud_requires_approval},
                        "fallbacks": self.fallbacks, "stats": dict(self.stats), "checked": time.time()}
        return self._health
