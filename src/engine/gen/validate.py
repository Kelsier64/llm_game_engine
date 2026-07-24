"""Offline validation for generated content — no LLM, no API key, no I/O.

`validate_scenario` checks a whole scenario dict (the CLI generator's gate);
`validate_new_entity` checks one character against a live world (the runtime
spawn gate). Both return a list of human-readable problem strings (empty =
valid). The strings are fed verbatim back to the model on a retry, so each one
names the offending object concretely — specificity is the repair signal.
"""

from __future__ import annotations

from engine.core.effects import CreateEntity
from engine.core.entity import KIND_CHARACTER, Entity
from engine.core.pathfind import astar
from engine.core.prop_classes import PropClasses
from engine.core.space import Location, SpaceGraph
from engine.core.world import ApplyError, WorldState
from engine.gen.spec import EntitySpec, spec_to_entity
from engine.io.scenario import Scenario, parse_scenario

MIN_SIZE = 3
MAX_SIZE = 40


# --------------------------------------------------------------------- scenario


def validate_scenario(data: dict) -> list[str]:
    """Every offline check for a generated scenario dict.

    Structural failures (unparseable, genesis-rejected) short-circuit: later
    geometry/reachability checks assume a well-formed scenario.
    """
    # Phase 0 — prop_classes shape (checked before parse so a bad declaration
    # gets a specific repair signal, not a generic "malformed" from parse).
    pc_problems = _prop_classes_problems(data.get("prop_classes"))
    if pc_problems:
        return pc_problems

    # Phase A — parse + genesis round-trip (catches most schema errors for free)
    try:
        scenario = parse_scenario(data)
    except Exception as e:  # noqa: BLE001 — any malformed dict becomes one problem
        return [f"scenario is malformed and could not be loaded: {e}"]

    try:
        WorldState.genesis(scenario.space, scenario.entities, scenario.start_time)
    except ApplyError as e:
        return e.problems

    problems: list[str] = []

    # Phase B — geometry, per location
    for loc in scenario.space.locations.values():
        problems.extend(validate_location(loc, scenario.space))

    # Phase C — entities
    all_ids = {e.id for e in scenario.entities}
    anchors = _anchors_by_location(scenario.space)
    seed_ids = set(scenario.npc_seeds)
    # Genesis can't catch same-commit duplicate ids (every CreateEntity validates
    # against the pre-apply world, then the last apply silently overwrites), so
    # the authoring gate does.
    seen: set[str] = set()
    for entity in scenario.entities:
        if entity.id in seen:
            problems.append(f"duplicate entity id: '{entity.id}'")
        seen.add(entity.id)
    for entity in scenario.entities:
        problems.extend(
            _entity_problems(entity, scenario.space, all_ids, anchors)
        )
        if entity.id in seed_ids and entity.kind != KIND_CHARACTER:
            problems.append(
                f"entity '{entity.id}' has a mind but is a {entity.kind}, "
                "not a character"
            )
    player = next((e for e in scenario.entities if "player" in e.tags), None)
    if player is not None and player.kind != KIND_CHARACTER:
        problems.append(
            f"player entity '{player.id}' must be a character, not {player.kind}"
        )

    # Phase D — reachability
    problems.extend(_reachability_problems(scenario, anchors))

    return problems


def validate_location(loc: Location, space: SpaceGraph) -> list[str]:
    """Geometry checks for one location. Reusable for future dynamic maps."""
    problems: list[str] = []
    tag = f"location '{loc.id}'"

    for dim, value in (("width", loc.width), ("height", loc.height)):
        if not MIN_SIZE <= value <= MAX_SIZE:
            problems.append(
                f"{tag}: {dim} {value} is out of range {MIN_SIZE}..{MAX_SIZE}"
            )

    for tile in sorted(loc.blocked):
        if not loc.in_bounds(tile):
            problems.append(f"{tag}: blocked tile {list(tile)} is out of bounds")

    for name, lm in loc.landmarks.items():
        if not loc.in_bounds(lm.anchor):
            problems.append(
                f"{tag}: landmark '{name}' anchor {list(lm.anchor)} is out of bounds"
            )

    for name, ex in loc.exits.items():
        if not loc.in_bounds(ex.position):
            problems.append(
                f"{tag}: exit '{name}' position {list(ex.position)} is out of bounds"
            )
        if not space.has(ex.to_location):
            problems.append(
                f"{tag}: exit '{name}' leads to unknown location '{ex.to_location}'"
            )
            continue
        target = space.location(ex.to_location)
        if not target.in_bounds(ex.arrival):
            problems.append(
                f"{tag}: exit '{name}' arrival {list(ex.arrival)} is out of bounds "
                f"in target '{target.id}' ({target.width}x{target.height})"
            )
        elif not target.walkable(ex.arrival):
            problems.append(
                f"{tag}: exit '{name}' arrival {list(ex.arrival)} is a blocked "
                f"tile in target '{target.id}'"
            )

    return problems


# ---------------------------------------------------------------- new entity


def validate_new_entity(spec: EntitySpec, world: WorldState) -> list[str]:
    """Checks for a character generated to drop into a live world."""
    entity = spec_to_entity(spec)

    # Structural: id collision, unknown location (reuse the engine's own check).
    problems = list(world.validate_effect(CreateEntity(entity=entity)))

    all_ids = set(world.entities) | {spec.id}
    anchors = _anchors_by_location(world.space)
    problems.extend(_entity_problems(entity, world.space, all_ids, anchors))

    if spec.kind == KIND_CHARACTER and spec.mind is None:
        problems.append(f"generated character '{spec.id}' must have a mind block")

    # A fresh arrival should not spawn on top of someone already standing there.
    if entity.location_id is not None and entity.tile is not None:
        for other in world.entities_at(entity.location_id):
            if other.kind == KIND_CHARACTER and other.tile == entity.tile:
                problems.append(
                    f"tile {list(entity.tile)} in '{entity.location_id}' is already "
                    f"occupied by {other.id}"
                )
                break

    return problems


# ------------------------------------------------------------------- helpers


def _prop_classes_problems(pc) -> list[str]:
    """Shape checks for an optional `prop_classes` declaration."""
    if pc is None:
        return []
    if not isinstance(pc, dict):
        return ["prop_classes must be a mapping of currency/restraint/terminal/capped"]
    problems: list[str] = []
    for key in ("currency", "restraint", "terminal"):
        value = pc.get(key)
        if value is None:
            continue
        if not isinstance(value, list) or not all(isinstance(k, str) for k in value):
            problems.append(f"prop_classes.{key} must be a list of prop-key strings")
    capped = pc.get("capped")
    if capped is not None:
        if not isinstance(capped, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in capped.items()
        ):
            problems.append(
                "prop_classes.capped must map a vital prop key to its max prop "
                "key, e.g. {'hp': 'hp_max'}"
            )
        else:
            # Additive only: a scenario declares *new* vital stats, it may not
            # remap an engine default (e.g. point 'hp' at some other prop) — that
            # would silently loosen or tighten a built-in cap. extend() ignores
            # such a remap; the author gets told here rather than seeing it
            # silently dropped.
            defaults = PropClasses.defaults().capped
            for key in capped:
                if key in defaults:
                    problems.append(
                        f"prop_classes.capped cannot redeclare the engine-default "
                        f"vital stat '{key}' (mapped to '{defaults[key]}'); declare "
                        "only new stats"
                    )
    return problems


def _anchors_by_location(space: SpaceGraph) -> dict[str, set]:
    return {
        loc_id: {lm.anchor for lm in loc.landmarks.values()}
        for loc_id, loc in space.locations.items()
    }


def _entity_problems(
    entity: Entity,
    space: SpaceGraph,
    all_ids: set[str],
    anchors: dict[str, set],
) -> list[str]:
    """Placement, tile walkability, container/key references for one entity."""
    problems: list[str] = []
    tag = f"entity '{entity.id}'"

    placed = entity.location_id is not None
    contained = entity.container_id is not None
    if placed and contained:
        problems.append(
            f"{tag} is both placed in '{entity.location_id}' and inside "
            f"'{entity.container_id}'; pick one"
        )
    elif not placed and not contained:
        problems.append(f"{tag} has no location and no container")

    if placed:
        if entity.tile is None:
            problems.append(f"{tag} has a location but no tile")
        elif not space.has(entity.location_id):
            problems.append(f"{tag}: unknown location '{entity.location_id}'")
        else:
            loc = space.location(entity.location_id)
            if not loc.in_bounds(entity.tile):
                problems.append(
                    f"{tag}: tile {list(entity.tile)} is out of bounds in "
                    f"'{loc.id}' ({loc.width}x{loc.height})"
                )
            elif not loc.walkable(entity.tile):
                on_anchor = entity.tile in anchors.get(entity.location_id, set())
                if entity.kind == KIND_CHARACTER or not on_anchor:
                    problems.append(
                        f"{tag}: tile {list(entity.tile)} in '{loc.id}' is a "
                        "blocked tile"
                        + ("" if entity.kind == KIND_CHARACTER
                           else " and no landmark anchors it there")
                    )
    elif entity.tile is not None:
        problems.append(f"{tag} has a tile but no location")

    if contained:
        if entity.kind == KIND_CHARACTER:
            # A character stuffed in a container has no location, so perception
            # can't route events to or about them — they'd be invisible and
            # unable to be greeted. Restraint is a prop (immobilized/bound),
            # never containment.
            problems.append(
                f"{tag} is a character and cannot be placed inside a container"
            )
        if entity.container_id not in all_ids:
            problems.append(
                f"{tag}: container '{entity.container_id}' does not exist"
            )
        elif entity.container_id == entity.id:
            problems.append(f"{tag} is inside itself")

    key_id = entity.props.get("key_id")
    if isinstance(key_id, str) and key_id not in all_ids:
        problems.append(
            f"{tag}: key_id '{key_id}' names an entity that does not exist"
        )

    return problems


def _reachability_problems(
    scenario: Scenario, anchors: dict[str, set]
) -> list[str]:
    """No character walled in; every location reachable from the player start."""
    problems: list[str] = []
    space = scenario.space

    for entity in scenario.entities:
        if entity.kind != KIND_CHARACTER or entity.location_id is None:
            continue
        if entity.tile is None or not space.has(entity.location_id):
            continue  # already reported by _entity_problems
        loc = space.location(entity.location_id)
        for name, ex in loc.exits.items():
            if not loc.in_bounds(ex.position):
                continue  # geometry check already flagged it
            if astar(loc, entity.tile, ex.position) is None:
                problems.append(
                    f"character '{entity.id}' cannot reach exit '{name}' at "
                    f"{list(ex.position)} in '{loc.id}' (blocked in)"
                )

    by_id = {e.id: e for e in scenario.entities}
    player = by_id.get(scenario.player_id)
    if player is not None and player.location_id is not None and player.tile is not None:
        if space.has(player.location_id):
            ploc = space.location(player.location_id)
            for name, lm in ploc.landmarks.items():
                if ploc.in_bounds(lm.anchor) and astar(ploc, player.tile, lm.anchor) is None:
                    problems.append(
                        f"player cannot reach landmark '{name}' at "
                        f"{list(lm.anchor)} in '{ploc.id}'"
                    )
        # Cross-location reachability over the exit graph.
        reachable = {player.location_id}
        frontier = [player.location_id]
        while frontier:
            loc_id = frontier.pop()
            if not space.has(loc_id):
                continue
            for ex in space.location(loc_id).exits.values():
                if ex.to_location not in reachable and space.has(ex.to_location):
                    reachable.add(ex.to_location)
                    frontier.append(ex.to_location)
        for loc_id in space.locations:
            if loc_id not in reachable:
                problems.append(
                    f"location '{loc_id}' is unreachable from the player's "
                    "starting location"
                )

    return problems
