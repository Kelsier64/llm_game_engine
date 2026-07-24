"""WorldState: the deterministic projection of the event log.

All mutation goes through `commit()`: effects are validated against the
current state, applied atomically, and recorded as an Event. Replaying the
log from genesis reproduces the exact same state — that property is what
keeps an LLM-driven world consistent.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime

from engine.core.clock import GameClock
from engine.core.effects import (
    CreateEntity,
    Custom,
    Destroy,
    Effect,
    ModifyNum,
    MoveTo,
    SetProp,
    Speak,
    Transfer,
    TransferNum,
)
from engine.core.entity import SYSTEM_ACTOR, Entity, Tile
from engine.core.events import Event, EventLog
from engine.core.prop_classes import PropClasses
from engine.core.space import SpaceGraph


class ApplyError(Exception):
    """One or more effects are invalid against the current world state."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


class WorldState:
    def __init__(
        self,
        space: SpaceGraph,
        start_time: datetime,
        prop_classes: PropClasses | None = None,
    ) -> None:
        self.space = space
        # Immutable world config, like `space`: the rule-relevant meaning of
        # prop keys (currency / terminal / restraint / capped). Guards read it
        # off the world so a scenario's declarations reach every defence.
        self.prop_classes = prop_classes or PropClasses.defaults()
        self.clock = GameClock(start_time)
        self.log = EventLog()
        self.entities: dict[str, Entity] = {}

    # ------------------------------------------------------------- lifecycle

    def fork(self) -> WorldState:
        """A throwaway copy for planning: the same (immutable) space and
        prop-class table, deep-copied entities, the clock at the current time,
        and an empty log.

        Committing to a fork threads state across a multi-step plan so each step
        is validated against the result of the previous ones — without touching
        the canonical log until the whole plan is known to succeed.
        """
        twin = WorldState(self.space, self.clock.now, self.prop_classes)
        twin.entities = {
            eid: entity.model_copy(deep=True) for eid, entity in self.entities.items()
        }
        return twin

    @classmethod
    def genesis(
        cls,
        space: SpaceGraph,
        entities: Iterable[Entity],
        start_time: datetime,
        prop_classes: PropClasses | None = None,
    ) -> WorldState:
        """Create a world whose initial population is itself an event, so the
        log alone reconstructs everything."""
        world = cls(space, start_time, prop_classes)
        effects: list[Effect] = [CreateEntity(entity=e) for e in entities]
        world.commit(SYSTEM_ACTOR, effects, note="The world begins.")
        return world

    @classmethod
    def replay(
        cls,
        space: SpaceGraph,
        events: Iterable[Event],
        start_time: datetime,
        prop_classes: PropClasses | None = None,
    ) -> WorldState:
        world = cls(space, start_time, prop_classes)
        for event in events:
            world.clock.advance_to(event.game_time)
            problems = world._validate_all(event.effects)
            if problems:
                raise ApplyError([f"replay seq {event.seq}: {p}" for p in problems])
            for effect in event.effects:
                world._apply(effect)
            world.log.append(event)
        return world

    # ---------------------------------------------------------------- commit

    def commit(
        self,
        actor_id: str,
        effects: list[Effect],
        intent: str = "",
        note: str = "",
        location_id: str | None = None,
    ) -> Event:
        """Validate all effects, apply them atomically, append the event."""
        problems = self._validate_all(effects)
        if problems:
            raise ApplyError(problems)
        for effect in effects:
            self._apply(effect)
        event = Event(
            seq=self.log.next_seq,
            game_time=self.clock.now,
            actor_id=actor_id,
            effects=effects,
            intent=intent,
            note=note,
            location_id=location_id,
        )
        self.log.append(event)
        return event

    # ------------------------------------------------------------ validation

    def validate_effect(self, effect: Effect) -> list[str]:
        """Problems this effect has against the current state; empty = valid.

        Note: validates each effect independently. Sequenced effects that
        depend on earlier ones in the same commit (e.g. create-then-move) are
        caught at apply time by commit's atomicity.
        """
        problems: list[str] = []

        def need(entity_id: str) -> Entity | None:
            entity = self.entities.get(entity_id)
            if entity is None:
                problems.append(f"unknown entity: {entity_id}")
            return entity

        match effect:
            case MoveTo():
                if need(effect.entity_id) is None:
                    return problems
                if not self.space.has(effect.location_id):
                    problems.append(f"unknown location: {effect.location_id}")
                elif not self.space.location(effect.location_id).walkable(effect.tile):
                    problems.append(
                        f"tile {effect.tile} in {effect.location_id} is not walkable"
                    )
            case Transfer():
                entity = need(effect.entity_id)
                if entity is None:
                    return problems
                if effect.to_container_id is not None:
                    container = need(effect.to_container_id)
                    if effect.to_container_id == entity.container_id:
                        # A no-op re-delivery: the item is already inside the
                        # target. Left unguarded this let one mug of ale be
                        # "served" to the same holder every round — fiction
                        # moving while state stayed put.
                        problems.append(
                            f"{effect.entity_id} is already inside "
                            f"{effect.to_container_id}; nothing to transfer"
                        )
                    elif container is not None and self._would_cycle(
                        effect.entity_id, effect.to_container_id
                    ):
                        problems.append(
                            f"placing {effect.entity_id} inside {effect.to_container_id} "
                            "would create a containment cycle"
                        )
                else:
                    if effect.location_id is None or effect.tile is None:
                        problems.append(
                            "dropping to ground requires location_id and tile"
                        )
                    elif not self.space.has(effect.location_id):
                        problems.append(f"unknown location: {effect.location_id}")
                    elif not self.space.location(effect.location_id).in_bounds(
                        effect.tile
                    ):
                        problems.append(
                            f"tile {effect.tile} out of bounds in {effect.location_id}"
                        )
            case SetProp() | Speak() | Destroy():
                need(effect.entity_id)
            case ModifyNum():
                entity = need(effect.entity_id)
                if entity is not None:
                    current = entity.props.get(effect.key, 0)
                    if not isinstance(current, (int, float)) or isinstance(
                        current, bool
                    ):
                        problems.append(
                            f"prop {effect.key} of {effect.entity_id} is not numeric"
                        )
            case TransferNum():
                source = need(effect.from_id)
                target = need(effect.to_id)
                if effect.from_id == effect.to_id:
                    problems.append(
                        "transfer_num needs two different entities; "
                        f"got {effect.from_id} on both sides"
                    )
                for entity, side in ((source, "from"), (target, "to")):
                    if entity is None:
                        continue
                    current = entity.props.get(effect.key, 0)
                    if not isinstance(current, (int, float)) or isinstance(
                        current, bool
                    ):
                        problems.append(
                            f"prop {effect.key} of {entity.id} ({side}) is not numeric"
                        )
                if (
                    source is not None
                    and not problems
                    and float(source.props.get(effect.key, 0)) < effect.amount
                ):
                    problems.append(
                        f"{effect.from_id} has only "
                        f"{source.props.get(effect.key, 0)} {effect.key}, "
                        f"not enough to transfer {effect.amount}"
                    )
            case CreateEntity():
                if effect.entity.id in self.entities:
                    problems.append(f"entity id already exists: {effect.entity.id}")
                if effect.entity.location_id is not None and not self.space.has(
                    effect.entity.location_id
                ):
                    problems.append(
                        f"unknown location: {effect.entity.location_id}"
                    )
            case Custom():
                for entity_id in effect.entity_ids:
                    need(entity_id)
        return problems

    def _validate_all(self, effects: list[Effect]) -> list[str]:
        problems: list[str] = []
        for i, effect in enumerate(effects):
            problems.extend(f"effect[{i}]: {p}" for p in self.validate_effect(effect))
        problems.extend(self._batch_problems(effects))
        return problems

    def _batch_problems(self, effects: list[Effect]) -> list[str]:
        """Cross-effect checks a single commit must satisfy — things
        `validate_effect` can't see because it judges each effect against the
        pre-apply state in isolation.

        Movement legitimately repeats an entity (A* expands a walk into many
        MoveTo), so only Transfer and CreateEntity are policed here.
        """
        problems: list[str] = []
        created: set[str] = set()
        transferred: set[str] = set()
        for effect in effects:
            if isinstance(effect, CreateEntity):
                # Two creates of the same id in one commit both pass the
                # per-effect "id already exists" check (nothing is applied
                # during validation), then the later apply silently overwrites.
                if effect.entity.id in created:
                    problems.append(
                        f"entity id created twice in one commit: {effect.entity.id}"
                    )
                created.add(effect.entity.id)
            elif isinstance(effect, Transfer):
                # Give-then-drop of the same item in one step: the log narrates
                # a handover but the item ends wherever the last effect put it.
                if effect.entity_id in transferred:
                    problems.append(
                        f"{effect.entity_id} is transferred twice in one commit; "
                        "an item can only end up in one place"
                    )
                transferred.add(effect.entity_id)
        return problems

    def _would_cycle(self, entity_id: str, container_id: str) -> bool:
        cursor: str | None = container_id
        while cursor is not None:
            if cursor == entity_id:
                return True
            cursor = self.entities[cursor].container_id
        return False

    # ----------------------------------------------------------------- apply

    def _apply(self, effect: Effect) -> None:
        match effect:
            case MoveTo():
                entity = self.entities[effect.entity_id]
                entity.location_id = effect.location_id
                entity.tile = effect.tile
                entity.container_id = None
            case Transfer():
                entity = self.entities[effect.entity_id]
                if effect.to_container_id is not None:
                    entity.container_id = effect.to_container_id
                    entity.location_id = None
                    entity.tile = None
                else:
                    entity.container_id = None
                    entity.location_id = effect.location_id
                    entity.tile = effect.tile
            case SetProp():
                entity = self.entities[effect.entity_id]
                entity.props[effect.key] = effect.value
                if effect.description:
                    entity.prop_meta[effect.key] = effect.description
            case ModifyNum():
                entity = self.entities[effect.entity_id]
                value = float(entity.props.get(effect.key, 0)) + effect.delta
                if effect.minimum is not None:
                    value = max(effect.minimum, value)
                if effect.maximum is not None:
                    value = min(effect.maximum, value)
                entity.props[effect.key] = value
            case TransferNum():
                source = self.entities[effect.from_id]
                target = self.entities[effect.to_id]
                source.props[effect.key] = (
                    float(source.props.get(effect.key, 0)) - effect.amount
                )
                target.props[effect.key] = (
                    float(target.props.get(effect.key, 0)) + effect.amount
                )
            case CreateEntity():
                self.entities[effect.entity.id] = effect.entity.model_copy(deep=True)
            case Destroy():
                destroyed = self.entities.pop(effect.entity_id)
                # Contents spill to where the container was.
                for orphan in self.entities.values():
                    if orphan.container_id == effect.entity_id:
                        orphan.container_id = destroyed.container_id
                        orphan.location_id = destroyed.location_id
                        orphan.tile = destroyed.tile
            case Speak() | Custom():
                pass  # pure events: observers react, state doesn't change

    # --------------------------------------------------------------- queries

    def get(self, entity_id: str) -> Entity:
        entity = self.entities.get(entity_id)
        if entity is None:
            raise KeyError(f"unknown entity: {entity_id}")
        return entity

    def entities_at(self, location_id: str) -> list[Entity]:
        return [e for e in self.entities.values() if e.location_id == location_id]

    def contents(self, container_id: str) -> list[Entity]:
        return [e for e in self.entities.values() if e.container_id == container_id]

    def resolved_position(self, entity_id: str) -> tuple[str, Tile] | None:
        """Where an entity effectively is, following the container chain up
        to a placed entity. None for entities outside the world (limbo)."""
        entity = self.get(entity_id)
        seen: set[str] = set()
        while entity.container_id is not None:
            if entity.id in seen:  # defensive; commit prevents cycles
                return None
            seen.add(entity.id)
            entity = self.get(entity.container_id)
        if entity.location_id is None or entity.tile is None:
            return None
        return entity.location_id, entity.tile

    # -------------------------------------------------------------- snapshot

    def snapshot(self) -> str:
        """Deterministic JSON of all entity state, for replay comparison."""
        dump = {
            entity_id: {
                **entity.model_dump(exclude={"tags"}),
                "tags": sorted(entity.tags),
            }
            for entity_id, entity in sorted(self.entities.items())
        }
        return json.dumps(dump, sort_keys=True, ensure_ascii=False)
