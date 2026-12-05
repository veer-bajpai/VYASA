"""Assistant states. The face, chimes and log all react to these."""
from __future__ import annotations

from enum import Enum

from .events import EventBus


class State(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    ACTING = "acting"
    CONFIRM = "confirm"
    ERROR = "error"
    MUTED = "muted"


class StateMachine:
    """Holds the current state and announces changes. While MUTED (kill switch),
    only IDLE or MUTED are accepted, so nothing can sneak an action through."""

    def __init__(self, bus: EventBus) -> None:
        self.bus = bus
        self.state = State.IDLE

    def can_go(self, new: State) -> bool:
        if self.state == State.MUTED:
            return new in (State.IDLE, State.MUTED)
        return True

    async def set(self, new: State, **info) -> None:
        if not self.can_go(new):
            return
        old, self.state = self.state, new
        if old != new:
            await self.bus.emit("state", state=new.value, previous=old.value, **info)
