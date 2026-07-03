"""GameEngine: the headless public interface.

Frontends (CLI today, a 2D renderer later) call `submit_intent()` and
subscribe to the event stream; they never touch WorldState directly.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

from engine.core.events import Event
from engine.core.world import WorldState
from engine.io.persistence import SaveFile
from engine.resolve.pipeline import AgentSet, ResolvePipeline, ResolveResult

EventSubscriber = Callable[[Event], None]


class GameEngine:
    def __init__(
        self,
        world: WorldState,
        agents: AgentSet,
        save: SaveFile | None = None,
    ) -> None:
        self.world = world
        self.pipeline = ResolvePipeline(world, agents)
        self.save = save
        self._subscribers: list[EventSubscriber] = []
        if save is not None:
            # Persist any events the save file doesn't have yet (genesis on a
            # fresh world; nothing after a replayed load).
            for event in world.log.since(save.count()):
                save.append(event)

    def subscribe(self, fn: EventSubscriber) -> None:
        self._subscribers.append(fn)

    async def submit_intent(self, actor_id: str, intent: str) -> ResolveResult:
        result = await self.pipeline.resolve(actor_id, intent)
        if result.ok and result.event is not None:
            if self.save is not None:
                self.save.append(result.event)
            for fn in self._subscribers:
                fn(result.event)
            # Time only moves when something happens; instant actions still
            # cost a minute so the clock can't stall.
            self.world.clock.advance_to(
                self.world.clock.now
                + timedelta(minutes=max(1, result.duration_minutes))
            )
        return result
