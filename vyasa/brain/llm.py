"""Minimal client for llama-swap / llama.cpp's OpenAI-compatible API. No API keys, all local."""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx


class LLMUnavailable(Exception):
    """The model server couldn't answer. `retryable` is False for errors a retry can't fix
    (unknown model, bad request), True for connection problems, timeouts and 5xx/429."""

    def __init__(self, message: str = "", retryable: bool = True, unreachable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.unreachable = unreachable      # nothing answered at all (server not running)


def _wrap(e: Exception) -> LLMUnavailable:
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        return LLMUnavailable(f"HTTP {code}", retryable=code >= 500 or code == 429)
    return LLMUnavailable(e.__class__.__name__, retryable=True, unreachable=isinstance(e, httpx.ConnectError))


class LLMClient:
    def __init__(self, base_url: str, timeout_s: float = 60, api_key: str | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = httpx.Timeout(timeout_s, connect=3.0)
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}   # never logged
        # llama.cpp: reuse the cached start of the prompt (persona, few-shots, router examples) between requests,
        # so each reply only processes what's new. Cloud APIs (with a key) don't get llama.cpp's own fields.
        self._local_extras = {} if api_key else {"cache_prompt": True}

    async def models(self) -> list[str]:
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=self._headers) as c:
                r = await c.get(f"{self.base_url}/models")
                r.raise_for_status()
                return [m.get("id") for m in r.json().get("data", [])]
        except httpx.HTTPError as e:
            raise _wrap(e) from e

    async def chat(self, model: str, messages: list[dict], temperature: float = 0.0,
                   max_tokens: int = 256, json_schema: dict | None = None) -> str:
        body: dict = {"model": model, "messages": messages, "temperature": temperature,
                      "max_tokens": max_tokens, "stream": False, **self._local_extras}
        if json_schema is not None:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "result", "schema": json_schema}}
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=self._headers) as c:
                r = await c.post(f"{self.base_url}/chat/completions", json=body)
                r.raise_for_status()
                return r.json()["choices"][0]["message"]["content"] or ""
        except httpx.HTTPError as e:
            raise _wrap(e) from e

    async def stream(self, model: str, messages: list[dict], temperature: float = 0.3,
                     max_tokens: int = 200) -> AsyncIterator[str]:
        body = {"model": model, "messages": messages, "temperature": temperature,
                "max_tokens": max_tokens, "stream": True, **self._local_extras}
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=self._headers) as c:
                async with c.stream("POST", f"{self.base_url}/chat/completions", json=body) as r:
                    r.raise_for_status()
                    async for line in r.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            break
                        try:
                            delta = json.loads(data)["choices"][0].get("delta", {}).get("content")
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
                        if delta:
                            yield delta
        except httpx.HTTPError as e:
            raise _wrap(e) from e
