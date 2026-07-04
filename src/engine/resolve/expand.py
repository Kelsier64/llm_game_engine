"""Movement expansion: turn destination-level proposals into step sequences.

The proposer only names destinations ("move to the well", "pick up the
sword"); this module walks the actor there deterministically with A*, fills
in drop-location defaults, and enforces reach rules (you can't grab what
isn't here). LLMs never plan paths.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.core.effects import Effect, MoveTo, Speak, Transfer
from engine.core.pathfind import astar
from engine.core.world import WorldState

# An utterance that is nothing but a bracketed stage direction, e.g.
# "（向亞拉岡點點頭）" — an action smuggled into speech.
_STAGE_DIRECTION = re.compile(r"^[（(【\[].*[）)】\]]$", re.DOTALL)


@dataclass
class Expansion:
    effects: list[Effect] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    final_location_id: str | None = None


def expand_effects(
    world: WorldState, actor_id: str, effects: list[Effect]
) -> Expansion:
    result = Expansion()
    actor = world.entities.get(actor_id)
    if actor is None:
        result.problems.append(f"unknown actor: {actor_id}")
        return result
    if actor.location_id is None or actor.tile is None:
        result.problems.append(f"{actor.name} 不在任何地點，無法行動")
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
            result.problems.append(f"從 {cur_tile} 到 {target} 沒有可行路徑")
            return False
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
                            f"{loc.name} 沒有通往 {effect.location_id} 的出口"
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
                entity = world.entities.get(effect.entity_id)
                if entity is None:
                    result.problems.append(f"unknown entity: {effect.entity_id}")
                    continue
                # Taking from another holder needs their consent (a role
                # interaction), not a silent transfer.
                if (
                    effect.to_container_id == actor_id
                    and entity.container_id is not None
                    and entity.container_id != actor_id
                ):
                    holder = world.get(entity.container_id)
                    result.problems.append(
                        f"{entity.name} 由 {holder.name} 持有，無法直接拿取；"
                        "需要與對方互動"
                    )
                    continue
                # Walk to the item if it's on the ground somewhere here.
                if entity.is_placed():
                    pos = position_of(effect.entity_id)
                    if pos is None or pos[0] != cur_loc:
                        result.problems.append(f"{entity.name} 不在你所在的地點")
                        continue
                    if not walk_to(pos[1]):
                        continue
                # Putting into a container that isn't yourself: walk to it.
                if effect.to_container_id != actor_id:
                    cpos = position_of(effect.to_container_id)
                    if cpos is None or cpos[0] != cur_loc:
                        result.problems.append(
                            f"目標容器 {effect.to_container_id} 不在你所在的地點"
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
            case Speak():
                utterance = effect.utterance.strip()
                if not utterance or _STAGE_DIRECTION.fullmatch(utterance):
                    result.problems.append(
                        f"speak 只能包含實際說出口的話；「{effect.utterance}」"
                        "是動作或舞台指示，寫進 summary_note 即可，"
                        "不說話就不要提案 speak"
                    )
                    continue
                # A dangling target_id would poison the canonical log. If the
                # addressee isn't a real entity, keep the words but drop the
                # target (talking to the air, e.g. calling for an absent king).
                if (
                    effect.target_id is not None
                    and effect.target_id not in world.entities
                ):
                    effect = effect.model_copy(update={"target_id": None})
                result.effects.append(effect)
            case _:
                result.effects.append(effect)

    result.final_location_id = cur_loc
    return result
