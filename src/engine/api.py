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
from engine.core.effects import Effect, ModifyNum, SetProp
from engine.core.entity import KIND_CHARACTER, SYSTEM_ACTOR, PropValue
from engine.core.events import Event
from engine.core.prop_classes import DEAD_KEY
from engine.core.world import WorldState
from engine.io.persistence import SaveFile
from engine.resolve.pipeline import AgentSet, ResolvePipeline, ResolveResult

if TYPE_CHECKING:
    from engine.agents.director import Director
    from engine.agents.npc import NpcMind
    from engine.agents.suggest import ActionSuggester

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
        self.suggester: ActionSuggester | None = None
        self._subscribers: list[EventSubscriber] = [self.perception.on_event]
        # NPCs whose next wake-up is *reactive* (they were addressed, affected
        # or witnessed something salient). A reactive wake gets a real turn
        # even if the player has already left the room — otherwise a
        # steal-and-flee bundled into one plan demotes every witness to
        # schedule mode and the theft goes unanswered.
        self._reactive_wakes: set[str] = set()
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
        """Being spoken to, affected, or *witnessing something salient* pulls a
        character's next turn forward to right now.

        Without this, an NPC whose idle timer reaches deep into the future
        stays inert when addressed, attacked, or watching a theft happen in
        front of them — their perception buffer fills up but their scheduled
        wake-up never comes due. Pure movement is not salient (bystanders
        don't stop everything because someone walked past), so a wandering
        NPC never wakes the whole room.
        """
        listeners: set[str] = set()
        witnessed = False  # a salient act every co-located character reacts to
        for effect in event.effects:
            if effect.type == "speak":
                if effect.target_id is not None:
                    listeners.add(effect.target_id)
                else:
                    witnessed = True  # an utterance to the room at large
            elif effect.type == "custom":
                # freeform acts (a shove, a threat, a flourish) are witnessed
                listeners.update(effect.entity_ids)
                witnessed = True
            elif effect.type == "transfer":
                # taking or being handed an item is socially loaded — the
                # barkeep looks up when a mug leaves the bar without payment
                if effect.to_container_id in self.world.entities:
                    listeners.add(effect.to_container_id)
                    witnessed = True
            elif effect.type == "transfer_num":
                # money changing hands is as loaded as an item transfer:
                # payer and payee both rouse, bystanders see it happen
                listeners.update(
                    eid
                    for eid in (effect.from_id, effect.to_id)
                    if eid in self.world.entities
                )
                witnessed = True
            elif effect.type in ("modify_num", "destroy"):
                # a direct state change (a wound) always rouses its subject
                touched = getattr(effect, "entity_id", None)
                if touched is not None:
                    listeners.add(touched)
            elif effect.type == "create_entity":
                # someone (or something) appearing in the room is as salient as
                # a shove: the people already there look up. Genesis is exempt
                # because it carries no location_id (the guard below).
                witnessed = True
        if witnessed and event.location_id is not None:
            listeners.update(
                e.id
                for e in self.world.entities_at(event.location_id)
                if e.kind == KIND_CHARACTER
            )
        # A cross-location departure (leaving the room, not stepping across it)
        # rouses whoever is left behind — enough to decide whether to give
        # chase. Within-room movement stays non-salient.
        move_locs = [e.location_id for e in event.effects if e.type == "move_to"]
        if len(set(move_locs)) > 1:
            listeners.update(
                e.id
                for e in self.world.entities_at(move_locs[0])
                if e.kind == KIND_CHARACTER
            )
        listeners.discard(event.actor_id)
        for npc_id in listeners & self.npcs.keys():
            npc = self.world.entities.get(npc_id)
            if npc is not None and not self.world.prop_classes.is_dead(npc):
                self.scheduler.schedule(self.world.clock.now, npc_id)
                # Only *player-caused* salience earns the off-screen
                # exemption. If NPC-to-NPC chatter armed it too, two NPCs
                # out of the player's sight would re-arm each other every
                # turn and burn LLM budget forever — exactly the endless
                # conversation the schedule-mode valve exists to prevent.
                if event.actor_id == self.player_id:
                    self._reactive_wakes.add(npc_id)

    async def submit_intent(
        self,
        actor_id: str,
        intent: str,
        advance_clock: bool = True,
        narrate: bool = True,
    ) -> ResolveResult:
        """Resolve one free-text intent into committed events.

        `narrate=False` skips the closing narrator call and leaves
        `result.narration` empty — for actors whose prose nobody reads (NPC
        turns), where narrating is a paid-for string thrown away.
        """
        result = await self.pipeline.resolve(actor_id, intent, narrate=narrate)
        if result.ok:
            # A plan can be several steps; each committed step is published as
            # its own event so observers perceive them in order.
            for event in result.events:
                self._publish(event)
            self._reap_casualties()
            if advance_clock:
                # Time only moves when something happens; instant actions
                # still cost a minute so the clock can't stall.
                self.world.clock.advance_to(
                    self.world.clock.now
                    + timedelta(minutes=max(1, result.duration_minutes))
                )
        return result

    def _reap_casualties(self) -> None:
        """Deterministic death rule: a character whose hp prop reaches 0 dies.

        The death is itself a committed system event (so it replays), and it's
        published so everyone present perceives the fall. Characters without an
        hp prop are outside the rule and cannot die this way.
        """
        for entity in list(self.world.entities.values()):
            if entity.kind != KIND_CHARACTER or self.world.prop_classes.is_dead(entity):
                continue
            hp = entity.props.get("hp")
            if (
                isinstance(hp, (int, float))
                and not isinstance(hp, bool)
                and hp <= 0
            ):
                event = self.world.commit(
                    SYSTEM_ACTOR,
                    [SetProp(entity_id=entity.id, key=DEAD_KEY, value=True)],
                    note=f"{entity.name} collapses, lifeless.",
                    location_id=entity.location_id,
                )
                self._publish(event)

    def is_dead(self, entity_id: str) -> bool:
        """Whether a character has fallen — the reading frontends should use for
        their game-over check, instead of reaching for the raw prop."""
        entity = self.world.entities.get(entity_id)
        return entity is not None and self.world.prop_classes.is_dead(entity)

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

    def apply_effects(
        self,
        effects: list[Effect],
        note: str = "",
        actor_id: str = SYSTEM_ACTOR,
        location_id: str | None = None,
    ) -> Event:
        """Deterministic, non-LLM mutation path for hosts (frontends, scripts,
        scenario logic): validated and committed like any other event, then
        published so perception, wake-ups, death rules and the save file all
        see it. An empty note keeps the change silent (nobody perceives it);
        pass a note to make it a diegetic, observable event.
        """
        event = self.world.commit(actor_id, effects, note=note, location_id=location_id)
        self._publish(event)
        self._reap_casualties()
        return event

    def set_prop(
        self, entity_id: str, key: str, value: PropValue, note: str = ""
    ) -> Event:
        """Create or overwrite one prop on an entity (silent unless noted)."""
        return self.apply_effects(
            [SetProp(entity_id=entity_id, key=key, value=value)], note=note
        )

    def modify_num(
        self,
        entity_id: str,
        key: str,
        delta: float,
        minimum: float | None = None,
        maximum: float | None = None,
        note: str = "",
    ) -> Event:
        """Add to a numeric prop (missing props start at 0), with clamping."""
        return self.apply_effects(
            [
                ModifyNum(
                    entity_id=entity_id,
                    key=key,
                    delta=delta,
                    minimum=minimum,
                    maximum=maximum,
                )
            ],
            note=note,
        )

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

    def attach_suggester(self, suggester: ActionSuggester) -> None:
        self.suggester = suggester

    async def suggest_actions(self, actor_id: str) -> list[str]:
        """Candidate next intents for a frontend to offer the player.

        Returns [] when no suggester is attached or the call fails. Picked
        options must be fed back through submit_intent — they are plain
        intent text and carry no authority of their own.
        """
        if self.suggester is None:
            return []
        return await self.suggester.suggest(self.world, actor_id)

    def _npc_is_offscreen(self, npc_id: str) -> bool:
        if self.player_id is None:
            return False
        npc = self.world.entities.get(npc_id)
        player = self.world.entities.get(self.player_id)
        if npc is None or player is None:
            return False
        return npc.location_id != player.location_id

    async def catch_up_npcs(
        self, max_turns: int = 8, max_turns_per_npc: int = 1
    ) -> None:
        """Run every wake-up due at or before the current game time.

        NPC actions happen "inside" the time the player's actions consumed,
        so they never advance the global clock. NPCs away from the player run
        in schedule mode: no LLM call, they just note the passage of time —
        that's the cost valve that lets a big world stay affordable.

        Two caps keep reactive wake-ups from drowning the player, since NPC
        turns don't advance the clock and co-located NPCs re-arm each other
        within the same frozen instant:
        - `max_turns` caps total LLM turns per catch-up (global backstop).
        - `max_turns_per_npc` caps how many turns any single NPC takes per
          catch-up. At 1, each present character reacts once to a given player
          action (the posse still forms — different NPCs each act), but nobody
          thanks you for the same drink four times in zero game-time. A capped
          NPC's pending wake is deferred a minute so it acts first thing on the
          next catch-up instead of piling on now.
        Leftover due wake-ups simply run on the next catch-up.
        """
        turns = 0
        per_npc: dict[str, int] = {}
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
            npc = self.world.entities.get(key)
            reactive = key in self._reactive_wakes
            self._reactive_wakes.discard(key)
            if mind is None or npc is None or self.world.prop_classes.is_dead(npc):
                continue  # detached, destroyed, or dead — never wakes again
            # A reactive wake (spoken to, robbed, watched someone bolt) takes
            # a real turn even when the player has moved on: the witness of a
            # grab-and-run must not be silently demoted to schedule mode just
            # because the thief is already in the next room.
            if not reactive and self._npc_is_offscreen(key):
                mind.mark_offscreen(wake_at)
                self.scheduler.schedule(
                    self.world.clock.now + timedelta(minutes=60), key
                )
                continue
            if per_npc.get(key, 0) >= max_turns_per_npc:
                # already reacted this cycle — defer the extra wake so it lands
                # on the next catch-up rather than flooding this frozen instant.
                self.scheduler.schedule(
                    self.world.clock.now + timedelta(minutes=1), key
                )
                continue
            minutes = await mind.take_turn(self)
            per_npc[key] = per_npc.get(key, 0) + 1
            self.scheduler.schedule(
                self.world.clock.now + timedelta(minutes=minutes), key
            )
            turns += 1
            if turns >= max_turns:
                return
