"""GameEngine: the headless public interface.

Frontends (CLI today, a 2D renderer later) call `submit_intent()` and
subscribe to the event stream; they never touch WorldState directly.
NPC minds are attached here and caught up between player actions.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import TYPE_CHECKING

from engine.agents.perception import PerceptionService
from engine.core.clock import Scheduler
from engine.core.events import Event
from engine.core.world import WorldState
from engine.io.persistence import SaveFile
from engine.resolve.pipeline import AgentSet, ResolvePipeline, ResolveResult

if TYPE_CHECKING:
    from engine.agents.npc import NpcMind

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
        self.perception = PerceptionService(world)
        self.scheduler = Scheduler()
        self.npcs: dict[str, NpcMind] = {}
        self._subscribers: list[EventSubscriber] = [self.perception.on_event]
        if save is not None:
            # Persist any events the save file doesn't have yet (genesis on a
            # fresh world; nothing after a replayed load).
            for event in world.log.since(save.count()):
                save.append(event)

    # ---------------------------------------------------------------- events

    def subscribe(self, fn: EventSubscriber) -> None:
        self._subscribers.append(fn)

    async def submit_intent(
        self, actor_id: str, intent: str, advance_clock: bool = True
    ) -> ResolveResult:
        result = await self.pipeline.resolve(actor_id, intent)
        if result.ok and result.event is not None:
            if self.save is not None:
                self.save.append(result.event)
            for fn in self._subscribers:
                fn(result.event)
            if advance_clock:
                # Time only moves when something happens; instant actions
                # still cost a minute so the clock can't stall.
                self.world.clock.advance_to(
                    self.world.clock.now
                    + timedelta(minutes=max(1, result.duration_minutes))
                )
        return result

    # ------------------------------------------------------------------ npcs

    def attach_npc(self, mind: NpcMind) -> None:
        """Register an NPC mind and schedule its first turn for right now."""
        self.npcs[mind.npc_id] = mind
        self.scheduler.schedule(self.world.clock.now, mind.npc_id)

    async def catch_up_npcs(self) -> None:
        """Run every NPC turn that is due at or before the current game time.

        NPC actions happen "inside" the time the player's actions consumed,
        so they never advance the global clock themselves.
        """
        while True:
            head = self.scheduler.pop_next()
            if head is None:
                return
            wake_at, npc_id = head
            if wake_at > self.world.clock.now:
                self.scheduler.schedule(wake_at, npc_id)  # not due yet
                return
            mind = self.npcs.get(npc_id)
            if mind is None:
                continue
            minutes = await mind.take_turn(self)
            self.scheduler.schedule(
                self.world.clock.now + timedelta(minutes=minutes), npc_id
            )
