"""Structured-output schema for scenario/character generation.

These pydantic models are what an LLM emits via `output_type=`. They mirror the
scenario YAML shape with one deliberate deviation: `locations`, `landmarks` and
`exits` are lists of specs carrying an explicit `id`/`name` field rather than
the YAML's dynamic-key dicts — structured output handles fixed-field lists far
more reliably than free-form object keys. `spec_to_data` converts back to the
exact dict `parse_scenario`/`load_scenario` consume.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from engine.core.entity import Entity, PropValue


class LandmarkSpec(BaseModel):
    name: str = Field(description="snake_case identifier, e.g. 'strongbox'")
    anchor: tuple[int, int] = Field(
        description="[x, y] tile the landmark sits on; put solid landmarks on a "
        "blocked tile so nobody stands inside them"
    )
    description: str = ""


class ExitSpec(BaseModel):
    name: str = Field(description="snake_case identifier, e.g. 'dock_door'")
    to: str = Field(description="id of the destination location")
    position: tuple[int, int] = Field(
        description="[x, y] tile of this exit within its own location"
    )
    arrival: tuple[int, int] = Field(
        description="[x, y] walkable tile the traveller lands on in the destination"
    )


class LocationSpec(BaseModel):
    id: str = Field(description="snake_case identifier unique across the scenario")
    name: str
    description: str = ""
    size: tuple[int, int] = Field(
        description="[width, height]; tiles are 0-indexed so valid x is 0..width-1"
    )
    blocked: list[tuple[int, int]] = Field(
        default_factory=list,
        description="[x, y] tiles nobody can stand on (walls, furniture, solid "
        "landmarks)",
    )
    landmarks: list[LandmarkSpec] = Field(default_factory=list)
    exits: list[ExitSpec] = Field(
        default_factory=list,
        description="connections out of this location; make passages mirrored "
        "pairs (an exit here and a matching one back)",
    )


class MindSpec(BaseModel):
    """An NPC's starting mind. Only characters have one."""

    long_term: list[str] = Field(
        description="standing first-person knowledge: relationships, secrets, "
        "motives; reference other entities by name to create tension"
    )
    plans: list[str] = Field(
        description="first-person imperatives for what this character is doing "
        "right now"
    )


class EntitySpec(BaseModel):
    id: str = Field(description="snake_case identifier unique across the scenario")
    name: str
    kind: Literal["character", "item", "prop"] = "prop"
    description: str = ""
    tags: list[str] = Field(
        default_factory=list,
        description="exactly one entity in a scenario carries the 'player' tag",
    )
    props: dict[str, PropValue] = Field(
        default_factory=dict,
        description="e.g. {'hp': 30, 'coins': 15}; a lock carries "
        "{'locked': true, 'key_id': <item id>}",
    )
    location: str | None = Field(
        default=None, description="location id; set with `tile`, mutually "
        "exclusive with `container`"
    )
    tile: tuple[int, int] | None = Field(
        default=None, description="[x, y] within `location`"
    )
    container: str | None = Field(
        default=None,
        description="id of the entity holding this one (inventory, chest); "
        "mutually exclusive with location/tile",
    )
    mind: MindSpec | None = Field(
        default=None, description="only for kind='character'; omit for the player"
    )


class PropClassSpec(BaseModel):
    """Extra prop-key semantics for this scenario, added on top of the engine
    defaults (which already cover common coins, `dead`, `immobilized`/`bound`
    and `hp`). Declare a resource that behaves like money but isn't a common
    coin, so it stays conserved; and any vital stat a single blow must not
    overshoot."""

    currency: list[str] = Field(
        default_factory=list,
        description="prop keys that are countable wealth and must be conserved "
        "(moved only with transfer_num), e.g. ['shards', 'favors']",
    )
    restraint: list[str] = Field(
        default_factory=list,
        description="prop keys that, when true, immobilize a character "
        "(handled like the built-in 'bound')",
    )
    terminal: list[str] = Field(
        default_factory=list,
        description="prop keys stating a terminal fact nobody may declare "
        "(handled like the built-in 'dead')",
    )
    capped: dict[str, str] = Field(
        default_factory=dict,
        description="vital stat -> the prop naming its maximum, e.g. "
        "{'hp': 'hp_max', 'sanity': 'sanity_max'}; a single hostile change "
        "can't exceed that maximum",
    )


class ScenarioSpec(BaseModel):
    name: str = Field(description="short snake_case scenario name")
    start_time: str = Field(
        description="ISO datetime, e.g. '1200-11-20T23:00'"
    )
    locations: list[LocationSpec] = Field(min_length=1)
    entities: list[EntitySpec] = Field(min_length=2)
    prop_classes: PropClassSpec | None = Field(
        default=None,
        description="optional: extra prop-key semantics beyond the engine "
        "defaults; omit unless the scenario uses a non-standard currency, "
        "restraint or vital stat",
    )


def _drop_empty(mapping: dict) -> dict:
    """Strip None values and empty containers so serialized YAML stays clean."""
    return {
        k: v
        for k, v in mapping.items()
        if v is not None and v != [] and v != {}
    }


def entity_to_data(spec: EntitySpec) -> dict:
    """One EntitySpec → the dict shape `parse_scenario` reads for an entity."""
    data: dict = {"id": spec.id, "name": spec.name, "kind": spec.kind}
    if spec.description:
        data["description"] = spec.description
    if spec.tags:
        data["tags"] = list(spec.tags)
    if spec.props:
        data["props"] = dict(spec.props)
    if spec.location is not None:
        data["location"] = spec.location
    if spec.tile is not None:
        data["tile"] = list(spec.tile)
    if spec.container is not None:
        data["container"] = spec.container
    if spec.mind is not None:
        data["mind"] = {
            "long_term": list(spec.mind.long_term),
            "plans": list(spec.mind.plans),
        }
    return data


def spec_to_entity(spec: EntitySpec) -> Entity:
    """One EntitySpec → an engine Entity (mind is carried separately as a seed).

    Maps the spec's YAML-shaped placement fields to the engine's names
    (`location`→`location_id`, `container`→`container_id`).
    """
    return Entity(
        id=spec.id,
        kind=spec.kind,
        name=spec.name,
        description=spec.description,
        tags=set(spec.tags),
        props=dict(spec.props),
        location_id=spec.location,
        tile=tuple(spec.tile) if spec.tile is not None else None,
        container_id=spec.container,
    )


def spec_to_data(spec: ScenarioSpec) -> dict:
    """A whole ScenarioSpec → the dict shape `parse_scenario`/`load_scenario`
    consume: id-keyed location/landmark/exit dicts, tuples flattened to lists."""
    locations: dict = {}
    for loc in spec.locations:
        loc_data: dict = _drop_empty(
            {
                "name": loc.name,
                "description": loc.description,
                "size": list(loc.size),
                "blocked": [list(t) for t in loc.blocked],
                "landmarks": {
                    lm.name: _drop_empty(
                        {"anchor": list(lm.anchor), "description": lm.description}
                    )
                    for lm in loc.landmarks
                },
                "exits": {
                    ex.name: {
                        "to": ex.to,
                        "position": list(ex.position),
                        "arrival": list(ex.arrival),
                    }
                    for ex in loc.exits
                },
            }
        )
        loc_data["size"] = list(loc.size)  # size is required even if [0,0]
        locations[loc.id] = loc_data

    data: dict = {
        "name": spec.name,
        "start_time": spec.start_time,
        "locations": locations,
        "entities": [entity_to_data(e) for e in spec.entities],
    }
    if spec.prop_classes is not None:
        pc = _drop_empty(
            {
                "currency": list(spec.prop_classes.currency),
                "restraint": list(spec.prop_classes.restraint),
                "terminal": list(spec.prop_classes.terminal),
                "capped": dict(spec.prop_classes.capped),
            }
        )
        if pc:
            data["prop_classes"] = pc
    return data
