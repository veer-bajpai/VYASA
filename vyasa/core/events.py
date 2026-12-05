"""A tiny async event bus. Everything that the face, log or API shows flows through here."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Any, Awaitable, Callable

Handler = Callable[[dict], Awaitable[None] | None]
log = logging.getLogger("vyasa.events")


class EventBus:
    def __init__(self) -> None:
        self._subs: dict[str, list[Handler]] = defaultdict(list)
        self._loop: asyncio.AbstractEventLoop | None = None
        self.errors = 0

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, topic: str, handler: Handler) -> None:
        """topic "*" receives every event."""
        self._subs[topic].append(handler)

    def unsubscribe(self, topic: str, handler: Handler) -> None:
        try:
            self._subs[topic].remove(handler)
        except ValueError:
            pass

    async def emit(self, topic: str, **data: Any) -> None:
        """Deliver to every subscriber. A failing subscriber is logged and skipped, so a broken
        face connection or a bad handler can never stop the assistant or other subscribers."""
        event = {"type": topic, **data}
        for h in self._subs.get(topic, []) + self._subs.get("*", []):
            try:
                res = h(event)
                if asyncio.iscoroutine(res):
                    await res
            except asyncio.CancelledError:
                raise
            except Exception:
                self.errors += 1
                log.exception("Event handler failed for %r", topic)

    def emit_threadsafe(self, topic: str, **data: Any) -> None:
        """Emit from a non-async thread (audio callbacks, hotkeys)."""
        if self._loop is None:
            return
        asyncio.run_coroutine_threadsafe(self.emit(topic, **data), self._loop)
