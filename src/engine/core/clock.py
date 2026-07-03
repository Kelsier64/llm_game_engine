"""Game time and the event-driven scheduler.

No global tick: the world only advances to the next scheduled wake-up
(a character's next action, a timer expiring, the director's next sweep).
"""

from __future__ import annotations

import heapq
from datetime import datetime, timedelta


class GameClock:
    def __init__(self, start: datetime) -> None:
        self._now = start

    @property
    def now(self) -> datetime:
        return self._now

    def advance_to(self, t: datetime) -> None:
        if t < self._now:
            raise ValueError(f"clock cannot go backwards: {t} < {self._now}")
        self._now = t


class Scheduler:
    """Priority queue of (game_time, key) wake-ups.

    Keys are opaque strings (typically actor ids). Re-scheduling a key does
    not cancel earlier entries; stale entries are skipped on pop.
    """

    def __init__(self) -> None:
        self._heap: list[tuple[datetime, int, str]] = []
        self._tie = 0
        self._next_wake: dict[str, datetime] = {}

    def schedule(self, at: datetime, key: str) -> None:
        self._tie += 1
        heapq.heappush(self._heap, (at, self._tie, key))
        self._next_wake[key] = at

    def schedule_in(self, now: datetime, delay: timedelta, key: str) -> None:
        self.schedule(now + delay, key)

    def cancel(self, key: str) -> None:
        self._next_wake.pop(key, None)

    def pop_next(self) -> tuple[datetime, str] | None:
        """Earliest live wake-up, or None when the queue is empty."""
        while self._heap:
            at, _, key = heapq.heappop(self._heap)
            if self._next_wake.get(key) == at:
                del self._next_wake[key]
                return at, key
        return None

    def __len__(self) -> int:
        return len(self._next_wake)
