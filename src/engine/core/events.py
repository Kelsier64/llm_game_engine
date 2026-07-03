"""Append-only event log — the single source of truth for world history.

WorldState is only a projection of this log; saves are the log itself and
loading is replay. A future 2D renderer consumes this same stream to drive
animation (events carry tile coordinates).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime

from pydantic import BaseModel, Field, TypeAdapter

from engine.core.effects import Effect


class Event(BaseModel):
    seq: int
    game_time: datetime
    actor_id: str
    effects: list[Effect]
    intent: str = ""  # the original free-text intent, kept for debugging/replay context
    note: str = ""  # short third-person factual line, consumed by perception & narration
    location_id: str | None = None  # visibility scope; None = global (weather, time)


_EVENT_ADAPTER: TypeAdapter[Event] = TypeAdapter(Event)


class EventLog(BaseModel):
    events: list[Event] = Field(default_factory=list)

    @property
    def next_seq(self) -> int:
        return len(self.events)

    def append(self, event: Event) -> None:
        if event.seq != self.next_seq:
            raise ValueError(f"expected seq {self.next_seq}, got {event.seq}")
        self.events.append(event)

    def since(self, seq: int) -> Iterator[Event]:
        yield from self.events[seq:]

    def at_location(self, location_id: str, since_seq: int = 0) -> Iterator[Event]:
        """Events visible at a location: scoped to it, or global."""
        for event in self.events[since_seq:]:
            if event.location_id is None or event.location_id == location_id:
                yield event


def event_to_json(event: Event) -> str:
    return _EVENT_ADAPTER.dump_json(event).decode()


def event_from_json(payload: str | bytes) -> Event:
    return _EVENT_ADAPTER.validate_json(payload)
