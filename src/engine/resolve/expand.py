"""Movement expansion: turn destination-level proposals into step sequences.

The proposer only names destinations ("move to the well", "pick up the
sword"); this module walks the actor there deterministically with A*, fills
in drop-location defaults, and enforces reach rules (you can't grab what
isn't here). LLMs never plan paths.

Rule-level checks (consent, restraint, locks, conservation, presence) live
in the guard registry (`resolve/guards.py`); each effect passes the guards
before it is expanded here.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from engine.core.effects import Effect, MoveTo, Transfer
from engine.core.entity import KIND_CHARACTER
from engine.core.pathfind import astar
from engine.core.world import WorldState
from engine.resolve.guards import GuardContext, magnitude_batch_problem, run_guards


@dataclass
class Expansion:
    effects: list[Effect] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)
    final_location_id: str | None = None


def expand_effects(
    world: WorldState, actor_id: str, effects: list[Effect]
) -> Expansion:
    result = Expansion()
    actor = world.entities.get(actor_id)
    if actor is None:
        result.problems.append(f"unknown actor: {actor_id}")
        return result
    if world.prop_classes.is_dead(actor):
        result.problems.append(f"{actor.name} is dead and can no longer act")
        return result
    if actor.location_id is None or actor.tile is None:
        result.problems.append(f"{actor.name} is nowhere and cannot act")
        return result

    cur_loc: str = actor.location_id
    cur_tile = actor.tile

    def walk_to(target: tuple[int, int]) -> bool:
        """Append MoveTo steps toward target (or adjacent if solid)."""
        nonlocal cur_tile
        if cur_tile == target:
            return True
        loc = world.space.location(cur_loc)
        path = astar(loc, cur_tile, target)
        if path is None:
            result.problems.append(f"no walkable path from {cur_tile} to {target}")
            return False
        # Never end a walk standing inside another character: stop one short.
        if (
            len(path) > 1
            and path[-1] == target
            and any(
                e.kind == KIND_CHARACTER
                and e.id != actor_id
                and e.location_id == cur_loc
                and e.tile == target
                for e in world.entities.values()
            )
        ):
            path = path[:-1]
        for step in path[1:]:
            result.effects.append(
                MoveTo(entity_id=actor_id, location_id=cur_loc, tile=step)
            )
        cur_tile = path[-1]
        return True

    def position_of(entity_id: str) -> tuple[str, tuple[int, int]] | None:
        try:
            return world.resolved_position(entity_id)
        except KeyError:
            return None

    for effect in effects:
        ctx = GuardContext(world=world, actor=actor, location_id=cur_loc)
        guarded, problem, reviews = run_guards(ctx, effect)
        if problem:
            result.problems.append(problem)
            continue
        result.review_reasons.extend(reviews)
        effect = guarded
        match effect:
            case MoveTo() if effect.entity_id == actor_id:
                if effect.location_id == cur_loc:
                    walk_to(effect.tile)
                else:
                    loc = world.space.location(cur_loc)
                    exit_ = next(
                        (
                            x
                            for x in loc.exits.values()
                            if x.to_location == effect.location_id
                        ),
                        None,
                    )
                    if exit_ is None:
                        result.problems.append(
                            f"{loc.name} has no exit leading to {effect.location_id}"
                        )
                        continue
                    if not walk_to(exit_.position):
                        continue
                    result.effects.append(
                        MoveTo(
                            entity_id=actor_id,
                            location_id=exit_.to_location,
                            tile=exit_.arrival,
                        )
                    )
                    cur_loc, cur_tile = exit_.to_location, exit_.arrival
                    if world.space.location(cur_loc).walkable(effect.tile):
                        walk_to(effect.tile)
            case Transfer() if effect.to_container_id is not None:
                entity = world.get(effect.entity_id)  # guards vetted existence
                # Walk to the item — whether it lies on the ground or sits
                # inside a container here, its resolved position is where to go.
                if effect.to_container_id == actor_id and entity.container_id != actor_id:
                    pos = position_of(effect.entity_id)
                    if pos is None or pos[0] != cur_loc:
                        result.problems.append(f"{entity.name} is not at your location")
                        continue
                    if not walk_to(pos[1]):
                        continue
                # Putting into a container that isn't yourself: walk to it.
                if effect.to_container_id != actor_id:
                    cpos = position_of(effect.to_container_id)
                    if cpos is None or cpos[0] != cur_loc:
                        result.problems.append(
                            "target container " f"{effect.to_container_id} is not at your location"
                        )
                        continue
                    if not walk_to(cpos[1]):
                        continue
                result.effects.append(effect)
            case Transfer():  # drop to ground; default to the actor's feet
                fixed = effect.model_copy(
                    update={
                        "location_id": effect.location_id or cur_loc,
                        "tile": effect.tile or cur_tile,
                    }
                )
                if fixed.location_id == cur_loc and fixed.tile != cur_tile:
                    if not walk_to(fixed.tile):  # walks adjacent if solid
                        continue
                result.effects.append(fixed)
            case _:
                result.effects.append(effect)

    # Cross-effect magnitude ceiling: the per-effect guard can't see siblings,
    # so a hostile toll split across several modify_num is caught here.
    batch_problem = magnitude_batch_problem(world, actor_id, result.effects)
    if batch_problem:
        result.problems.append(batch_problem)

    result.final_location_id = cur_loc
    return result
