from datetime import datetime

import pytest

from engine.core import (
    Entity,
    Exit,
    Landmark,
    Location,
    SpaceGraph,
    WorldState,
)


@pytest.fixture
def space() -> SpaceGraph:
    forest = Location(
        id="forest",
        name="迷霧森林",
        description="A dense forest with fog.",
        width=10,
        height=10,
        blocked={(4, 0), (4, 1), (4, 2), (4, 3)},  # a wall with a gap at y>=4
        landmarks={"old_well": Landmark(name="old_well", anchor=(8, 8))},
        exits={
            "castle_gate": Exit(
                name="castle_gate",
                to_location="castle",
                position=(9, 5),
                arrival=(0, 5),
            )
        },
    )
    castle = Location(
        id="castle",
        name="石堡",
        description="A large stone castle.",
        width=8,
        height=8,
        exits={
            "forest_gate": Exit(
                name="forest_gate",
                to_location="forest",
                position=(0, 5),
                arrival=(9, 5),
            )
        },
    )
    return SpaceGraph(locations={"forest": forest, "castle": castle})


@pytest.fixture
def start_time() -> datetime:
    return datetime(1200, 5, 1, 8, 0)


@pytest.fixture
def world(space: SpaceGraph, start_time: datetime) -> WorldState:
    entities = [
        Entity(
            id="hero",
            kind="character",
            name="Aragorn",
            location_id="forest",
            tile=(1, 1),
            props={"hunger": 50},
        ),
        Entity(id="sword", kind="item", name="鐵劍", location_id="forest", tile=(2, 1)),
        Entity(
            id="chest", kind="prop", name="木箱", location_id="castle", tile=(3, 3)
        ),
    ]
    return WorldState.genesis(space, entities, start_time)
