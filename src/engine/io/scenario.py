"""Scenario loader: YAML world definitions → SpaceGraph + initial entities.

The player character is the entity tagged `player`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml

from engine.core.entity import Entity
from engine.core.prop_classes import PropClasses
from engine.core.space import Exit, Landmark, Location, SpaceGraph


@dataclass
class NpcSeed:
    """Initial mind state for an NPC: standing knowledge and a starting plan.

    Plain data so the io layer needn't depend on the agents layer; the caller
    turns these into a MemoryStore when building the NPC.
    """

    long_term: list[str]
    plans: list[str]


@dataclass
class Scenario:
    name: str
    space: SpaceGraph
    entities: list[Entity]
    start_time: datetime
    player_id: str
    npc_seeds: dict[str, NpcSeed]
    prop_classes: PropClasses


def _tile(value: list[int]) -> tuple[int, int]:
    return (int(value[0]), int(value[1]))


def load_scenario(path: str | Path) -> Scenario:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return parse_scenario(data, default_name=Path(path).stem)


def parse_scenario(data: dict, default_name: str = "scenario") -> Scenario:
    """Build a Scenario from an already-parsed YAML dict.

    The file-free half of loading: the offline validator and the scenario
    generator both feed dicts through here without touching the filesystem.
    """
    locations: dict[str, Location] = {}
    for loc_id, loc in data["locations"].items():
        width, height = loc["size"]
        locations[loc_id] = Location(
            id=loc_id,
            name=loc["name"],
            description=loc.get("description", ""),
            width=width,
            height=height,
            blocked={_tile(t) for t in loc.get("blocked", [])},
            landmarks={
                name: Landmark(
                    name=name,
                    description=lm.get("description", ""),
                    anchor=_tile(lm["anchor"]),
                )
                for name, lm in loc.get("landmarks", {}).items()
            },
            exits={
                name: Exit(
                    name=name,
                    to_location=ex["to"],
                    position=_tile(ex["position"]),
                    arrival=_tile(ex["arrival"]),
                )
                for name, ex in loc.get("exits", {}).items()
            },
        )
    space = SpaceGraph(locations=locations)

    entities: list[Entity] = []
    npc_seeds: dict[str, NpcSeed] = {}
    player_id: str | None = None
    for spec in data["entities"]:
        entity = Entity(
            id=spec["id"],
            kind=spec.get("kind", "prop"),
            name=spec["name"],
            description=spec.get("description", ""),
            tags=set(spec.get("tags", [])),
            props=dict(spec.get("props", {})),
            location_id=spec.get("location"),
            tile=_tile(spec["tile"]) if "tile" in spec else None,
            container_id=spec.get("container"),
        )
        entities.append(entity)
        if "mind" in spec:
            mind = spec["mind"]
            npc_seeds[entity.id] = NpcSeed(
                long_term=list(mind.get("long_term", [])),
                plans=list(mind.get("plans", [])),
            )
        if "player" in entity.tags:
            if player_id is not None:
                raise ValueError("scenario has more than one entity tagged 'player'")
            player_id = entity.id
    if player_id is None:
        raise ValueError("scenario needs exactly one entity tagged 'player'")

    pc = data.get("prop_classes") or {}
    # `or ()` (not a get default) so an empty YAML sub-key — `currency:` parsed
    # as None — is an empty declaration, not a TypeError on the runtime path.
    prop_classes = PropClasses.defaults().extend(
        currency=pc.get("currency") or (),
        terminal=pc.get("terminal") or (),
        restraint=pc.get("restraint") or (),
        capped=pc.get("capped") or {},
    )

    return Scenario(
        name=data.get("name", default_name),
        space=space,
        entities=entities,
        start_time=datetime.fromisoformat(data["start_time"]),
        player_id=player_id,
        npc_seeds=npc_seeds,
        prop_classes=prop_classes,
    )
