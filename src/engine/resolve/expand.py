"""Movement expansion: turn destination-level proposals into step sequences.

The proposer only names destinations ("move to the well", "pick up the
sword"); this module walks the actor there deterministically with A*, fills
in drop-location defaults, and enforces reach rules (you can't grab what
isn't here). LLMs never plan paths.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from engine.core.effects import Custom, Effect, MoveTo, Speak, Transfer
from engine.core.entity import KIND_CHARACTER
from engine.core.pathfind import astar
from engine.core.world import WorldState

# An utterance that is nothing but a bracketed stage direction, e.g.
# "(nods at Aragorn)" or "*waves*" — an action smuggled into speech. Keeps
# the CJK bracket forms too, since models occasionally emit them regardless
# of the game language.
_STAGE_DIRECTION = re.compile(r"^([（(【\[].*[）)】\]]|\*.*\*)$", re.DOTALL)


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
    if actor.props.get("dead"):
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

    # A restrained character (tied up, pinned) keeps their voice but loses
    # their legs and hands: no walking, no taking/giving/dropping — a
    # deterministic backstop so "bound" survives beyond the narration that
    # created it. Freeing = set_prop immobilized/bound false (by the captor,
    # a helper, or a plausibility-reviewed struggle).
    restrained = bool(actor.props.get("immobilized") or actor.props.get("bound"))

    for effect in effects:
        if restrained and (
            (effect.type == "move_to" and effect.entity_id == actor_id)
            or effect.type == "transfer"
        ):
            result.problems.append(
                f"{actor.name} is bound and cannot walk or handle items; "
                "getting free comes first"
            )
            continue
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
                entity = world.entities.get(effect.entity_id)
                if entity is None:
                    result.problems.append(f"unknown entity: {effect.entity_id}")
                    continue
                # Taking an item held by another *living* person needs their
                # consent (a role interaction). Taking from an inanimate
                # container (drawer, chest) — or searching a corpse — is
                # fine — you just reach in.
                if effect.to_container_id == actor_id and entity.container_id not in (
                    None,
                    actor_id,
                ):
                    holder = world.get(entity.container_id)
                    if holder.kind == KIND_CHARACTER and not holder.props.get("dead"):
                        result.problems.append(
                            f"{entity.name} is held by {holder.name} and cannot simply be taken; "
                            "interact with them instead"
                        )
                        continue
                    if holder.props.get("locked"):
                        result.problems.append(
                            f"{holder.name} is locked; unlock it first to take out {entity.name}"
                        )
                        continue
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
            case Speak():
                # Nobody speaks with another's voice: an actor's plan can
                # only put words in the actor's own mouth. Without this, an
                # NPC's step could commit a speak under the *player's*
                # entity_id and the room would perceive it as the player
                # talking (real playtest finding).
                if effect.entity_id != actor_id:
                    speaker = world.entities.get(effect.entity_id)
                    name = speaker.name if speaker else effect.entity_id
                    result.problems.append(
                        f"only {actor.name} speaks on their own turn; you "
                        f"cannot script {name}'s words — if you expect a "
                        "reply, end the step and let them answer themselves"
                    )
                    continue
                utterance = effect.utterance.strip()
                if not utterance or _STAGE_DIRECTION.fullmatch(utterance):
                    result.problems.append(
                        f'speak is only for words said aloud; "{effect.utterance}" '
                        "is an action or stage direction — put it in the "
                        "summary_note instead, and don't propose speak when "
                        "nothing is spoken"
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
                elif effect.target_id is not None and effect.target_id != actor_id:
                    # A real entity that isn't here can't be spoken to — the
                    # speaker (often the player) may not have noticed they left.
                    target = world.get(effect.target_id)
                    tpos = position_of(effect.target_id)
                    if tpos is None or tpos[0] != cur_loc:
                        result.problems.append(
                            f"{target.name} ({effect.target_id}) is not here "
                            "and cannot hear these words; if the character "
                            "still wants to speak (to themselves or calling "
                            "out), use speak without a target_id and state "
                            "clearly in the summary_note that the person is "
                            "absent"
                        )
                        continue
                    if target.props.get("dead"):
                        result.problems.append(
                            f"{target.name} is dead and will never respond; "
                            "if the character still wants to speak to the "
                            "corpse or to themselves, use speak without a "
                            "target_id and state clearly in the summary_note "
                            "that the person is dead"
                        )
                        continue
                result.effects.append(effect)
            case Custom():
                # A custom act can only reach entities that are actually here.
                # Naming an absent character (e.g. shoving a barkeep who stayed
                # in the tavern) would let the log assert an interaction that
                # never happened — the same failure the speak guard prevents.
                absent = next(
                    (
                        world.get(eid).name
                        for eid in effect.entity_ids
                        if eid != actor_id
                        and eid in world.entities
                        and world.get(eid).kind == KIND_CHARACTER
                        and (
                            (p := position_of(eid)) is None or p[0] != cur_loc
                        )
                    ),
                    None,
                )
                if absent is not None:
                    result.problems.append(
                        f"{absent} is not here, so this act cannot reach "
                        "them; a custom effect can only involve entities "
                        "that are present"
                    )
                    continue
                result.effects.append(effect)
            case _:
                result.effects.append(effect)

    result.final_location_id = cur_loc
    return result
