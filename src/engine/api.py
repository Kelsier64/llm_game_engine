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
from engine.core.entity import KIND_CHARACTER, SYSTEM_ACTOR
from engine.core.events import Event
from engine.core.world import WorldState
from engine.io.persistence import SaveFile
from engine.resolve.pipeline import AgentSet, ResolvePipeline, ResolveResult

if TYPE_CHECKING:
    from engine.agents.director import Director
    from engine.agents.npc import NpcMind

EventSubscriber = Callable[[Event], None]

_DIRECTOR_KEY = "$director"


class GameEngine:
    def __init__(
        self,
        world: WorldState,
        agents: AgentSet,
        save: SaveFile | None = None,
        player_id: str | None = None,
    ) -> None:
        self.world = world
        self.pipeline = ResolvePipeline(world, agents)
        self.save = save
        self.player_id = player_id
        self.perception = PerceptionService(world)
        self.scheduler = Scheduler()
        self.npcs: dict[str, NpcMind] = {}
        self.director: Director | None = None
        self._subscribers: list[EventSubscriber] = [self.perception.on_event]
        if save is not None:
            # Persist any events the save file doesn't have yet (genesis on a
            # fresh world; nothing after a replayed load).
            for event in world.log.since(save.count()):
                save.append(event)

    # ---------------------------------------------------------------- events

    def subscribe(self, fn: EventSubscriber) -> None:
        self._subscribers.append(fn)

    def _publish(self, event: Event) -> None:
        if self.save is not None:
            self.save.append(event)
        for fn in self._subscribers:
            fn(event)
        self._wake_listeners(event)

    def _wake_listeners(self, event: Event) -> None:
        """Speech pulls the listeners' next turns forward to right now.

        Without this, an NPC whose idle timer reaches deep into the future
        stays silent when spoken to — their perception buffer fills up but
        their scheduled wake-up never comes due.
        """
        listeners: set[str] = set()
        for effect in event.effects:
            if effect.type != "speak":
                continue
            if effect.target_id is not None:
                listeners.add(effect.target_id)
            elif event.location_id is not None:
                # untargeted speech is heard by everyone in the room
                listeners.update(
                    e.id
                    for e in self.world.entities_at(event.location_id)
                    if e.kind == KIND_CHARACTER
                )
        listeners.discard(event.actor_id)
        for npc_id in listeners & self.npcs.keys():
            self.scheduler.schedule(self.world.clock.now, npc_id)

    async def submit_intent(
        self, actor_id: str, intent: str, advance_clock: bool = True
    ) -> ResolveResult:
        result = await self.pipeline.resolve(actor_id, intent)
        if result.ok:
            # A plan can be several steps; each committed step is published as
            # its own event so observers perceive them in order.
            for event in result.events:
                self._publish(event)
            if advance_clock:
                # Time only moves when something happens; instant actions
                # still cost a minute so the clock can't stall.
                self.world.clock.advance_to(
                    self.world.clock.now
                    + timedelta(minutes=max(1, result.duration_minutes))
                )
        return result

    def commit_world_event(self, note: str, location_id: str | None = None) -> Event:
        """A pure narrative event from the world itself (director, weather).

        No effects, no state change — but characters perceive and remember it
        like anything else.
        """
        event = self.world.commit(
            SYSTEM_ACTOR, [], note=note, location_id=location_id
        )
        self._publish(event)
        return event

    # ------------------------------------------------------------------ npcs

    def attach_npc(self, mind: NpcMind) -> None:
        """Register an NPC mind and schedule its first turn for right now."""
        self.npcs[mind.npc_id] = mind
        self.scheduler.schedule(self.world.clock.now, mind.npc_id)

    def attach_director(self, director: Director) -> None:
        self.director = director
        self.scheduler.schedule(
            self.world.clock.now + timedelta(minutes=director.every_minutes),
            _DIRECTOR_KEY,
        )

    def _npc_is_offscreen(self, npc_id: str) -> bool:
        if self.player_id is None:
            return False
        npc = self.world.entities.get(npc_id)
        player = self.world.entities.get(self.player_id)
        if npc is None or player is None:
            return False
        return npc.location_id != player.location_id

    async def catch_up_npcs(self, max_turns: int = 8) -> None:
        """Run every wake-up due at or before the current game time.

        NPC actions happen "inside" the time the player's actions consumed,
        so they never advance the global clock. NPCs away from the player run
        in schedule mode: no LLM call, they just note the passage of time —
        that's the cost valve that lets a big world stay affordable.

        `max_turns` caps LLM turns per catch-up: reactive wake-ups let NPCs
        answer each other within the same instant, and without a cap a lively
        conversation would never yield control (or budget) back to the player.
        Leftover due wake-ups simply run on the next catch-up.
        """
        turns = 0
        while True:
            head = self.scheduler.pop_next()
            if head is None:
                return
            wake_at, key = head
            if wake_at > self.world.clock.now:
                self.scheduler.schedule(wake_at, key)  # not due yet
                return

            if key == _DIRECTOR_KEY:
                if self.director is not None:
                    await self.director.sweep(self)
                    self.scheduler.schedule(
                        self.world.clock.now
                        + timedelta(minutes=self.director.every_minutes),
                        _DIRECTOR_KEY,
                    )
                continue

            mind = self.npcs.get(key)
            if mind is None or key not in self.world.entities:
                continue  # detached or destroyed
            if self._npc_is_offscreen(key):
                mind.mark_offscreen(wake_at)
                self.scheduler.schedule(
                    self.world.clock.now + timedelta(minutes=60), key
                )
                continue
            minutes = await mind.take_turn(self)
            self.scheduler.schedule(
                self.world.clock.now + timedelta(minutes=minutes), key
            )
            turns += 1
            if turns >= max_turns:
                return
