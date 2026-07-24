"""Offline validator tests — no API key. Each bad case mutates a known-good
base scenario so the failure is isolated to the check under test."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from engine.gen.spec import EntitySpec, MindSpec
from engine.gen.validate import validate_new_entity, validate_scenario

SCENARIOS = Path(__file__).resolve().parents[1] / "scenarios"


# ------------------------------------------------------------- shipped scenarios


@pytest.mark.parametrize("path", sorted(SCENARIOS.glob("*.yaml")), ids=lambda p: p.stem)
def test_shipped_scenarios_pass(path: Path) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert validate_scenario(data) == []


# --------------------------------------------------------------- base + mutators


def base() -> dict:
    """A minimal two-location scenario that validates clean."""
    return {
        "name": "test_world",
        "start_time": "1200-01-01T12:00",
        "locations": {
            "hall": {
                "name": "Hall",
                "size": [6, 6],
                "blocked": [[3, 3]],
                "landmarks": {"pillar": {"anchor": [3, 3]}},
                "exits": {
                    "north_door": {"to": "yard", "position": [5, 5], "arrival": [0, 0]}
                },
            },
            "yard": {
                "name": "Yard",
                "size": [5, 5],
                "exits": {
                    "south_door": {"to": "hall", "position": [0, 0], "arrival": [5, 5]}
                },
            },
        },
        "entities": [
            {
                "id": "hero",
                "kind": "character",
                "name": "Hero",
                "tags": ["player"],
                "location": "hall",
                "tile": [1, 1],
                "props": {"hp": 30},
            },
            {
                "id": "guard",
                "kind": "character",
                "name": "Guard",
                "location": "yard",
                "tile": [2, 2],
                "props": {"hp": 30},
                "mind": {"long_term": ["I guard the yard."], "plans": ["Patrol."]},
            },
            {
                "id": "chest",
                "kind": "prop",
                "name": "Chest",
                "location": "hall",
                "tile": [4, 4],
                "props": {"locked": True, "key_id": "key"},
            },
            {"id": "key", "kind": "item", "name": "Key", "container": "guard"},
        ],
    }


def test_base_is_valid() -> None:
    assert validate_scenario(base()) == []


def test_prop_on_blocked_landmark_anchor_ok() -> None:
    data = base()
    # A prop sitting on its own blocked landmark anchor is the strongbox pattern.
    data["entities"].append(
        {"id": "statue", "kind": "prop", "name": "Statue", "location": "hall",
         "tile": [3, 3]}
    )
    assert validate_scenario(data) == []


def _find(problems: list[str], needle: str) -> bool:
    return any(needle in p for p in problems)


def test_character_tile_out_of_bounds() -> None:
    data = base()
    data["entities"][1]["tile"] = [99, 99]
    assert _find(validate_scenario(data), "guard")


def test_character_on_blocked_tile() -> None:
    data = base()
    data["entities"][0]["tile"] = [3, 3]  # the pillar
    assert _find(validate_scenario(data), "hero")


def test_exit_to_unknown_location() -> None:
    data = base()
    data["locations"]["hall"]["exits"]["north_door"]["to"] = "nowhere"
    assert _find(validate_scenario(data), "nowhere")


def test_exit_arrival_out_of_bounds() -> None:
    data = base()
    data["locations"]["hall"]["exits"]["north_door"]["arrival"] = [50, 50]
    assert _find(validate_scenario(data), "arrival")


def test_exit_arrival_on_blocked_tile() -> None:
    data = base()
    data["locations"]["yard"]["blocked"] = [[0, 0]]  # hall's arrival lands here
    problems = validate_scenario(data)
    assert _find(problems, "arrival")


def test_landmark_anchor_out_of_bounds() -> None:
    data = base()
    data["locations"]["hall"]["landmarks"]["pillar"]["anchor"] = [40, 40]
    assert _find(validate_scenario(data), "pillar")


def test_no_player() -> None:
    data = base()
    data["entities"][0]["tags"] = []
    assert validate_scenario(data)  # parse error surfaces


def test_two_players() -> None:
    data = base()
    data["entities"][1]["tags"] = ["player"]
    assert validate_scenario(data)


def test_duplicate_entity_id() -> None:
    data = base()
    data["entities"][2]["id"] = "hero"
    assert _find(validate_scenario(data), "hero")


def test_container_cycle() -> None:
    data = base()
    # key in guard, but make guard contained in key → a 2-cycle
    data["entities"][1]["mind"] = None
    data["entities"][1].pop("location")
    data["entities"][1].pop("tile")
    data["entities"][1]["container"] = "key"
    problems = validate_scenario(data)
    assert problems  # genesis or entity check rejects the cycle


def test_dangling_key_id() -> None:
    data = base()
    data["entities"][2]["props"]["key_id"] = "ghost_key"
    assert _find(validate_scenario(data), "ghost_key")


def test_character_walled_in() -> None:
    data = base()
    # Wall the guard into tile (2,2) with blocked tiles on all four sides.
    data["locations"]["yard"]["blocked"] = [[1, 2], [3, 2], [2, 1], [2, 3]]
    problems = validate_scenario(data)
    assert _find(problems, "guard")


def test_unreachable_location() -> None:
    data = base()
    # Drop the hall→yard exit so the yard (and the guard) are cut off.
    data["locations"]["hall"]["exits"] = {}
    assert _find(validate_scenario(data), "yard")


def test_mind_on_item() -> None:
    data = base()
    data["entities"][3]["mind"] = {"long_term": ["I am a key."], "plans": []}
    assert _find(validate_scenario(data), "key")


def test_size_too_small() -> None:
    data = base()
    data["locations"]["yard"]["size"] = [2, 5]
    assert _find(validate_scenario(data), "yard")


def test_valid_prop_classes_declaration_passes() -> None:
    data = base()
    data["prop_classes"] = {
        "currency": ["shards"],
        "capped": {"sanity": "sanity_max"},
    }
    data["entities"][0]["props"] = {"hp": 30, "hp_max": 30, "shards": 4}
    assert validate_scenario(data) == []


def test_malformed_prop_classes_currency_is_rejected() -> None:
    data = base()
    data["prop_classes"] = {"currency": "shards"}  # should be a list
    assert _find(validate_scenario(data), "prop_classes.currency")


def test_malformed_prop_classes_capped_is_rejected() -> None:
    data = base()
    data["prop_classes"] = {"capped": ["hp"]}  # should be a mapping
    assert _find(validate_scenario(data), "prop_classes.capped")


def test_capped_remap_of_engine_default_is_rejected() -> None:
    # Additive only: a scenario may not repoint the built-in hp cap at another
    # prop (which would loosen/tighten the magnitude guard).
    data = base()
    data["prop_classes"] = {"capped": {"hp": "hunger"}}
    assert _find(validate_scenario(data), "redeclare")


def test_new_capped_stat_declaration_passes() -> None:
    data = base()
    data["prop_classes"] = {"capped": {"sanity": "sanity_max"}}
    assert validate_scenario(data) == []


def test_empty_prop_class_subkey_validates_clean() -> None:
    data = base()
    data["prop_classes"] = {"currency": ["shards"], "terminal": None}
    assert validate_scenario(data) == []


def test_spec_to_data_round_trips_prop_classes() -> None:
    from engine.gen.spec import (
        EntitySpec as ES,
        LocationSpec,
        MindSpec,
        PropClassSpec,
        ScenarioSpec,
        spec_to_data,
    )

    spec = ScenarioSpec(
        name="t",
        start_time="1200-01-01T12:00",
        locations=[LocationSpec(id="hall", name="Hall", size=(6, 6))],
        entities=[
            ES(id="hero", name="H", kind="character", tags=["player"],
               location="hall", tile=(1, 1), props={"hp": 30, "hp_max": 30}),
            ES(id="g", name="G", kind="character", location="hall", tile=(2, 2),
               props={"hp": 30}, mind=MindSpec(long_term=["x"], plans=["y"])),
        ],
        prop_classes=PropClassSpec(currency=["shards"], capped={"hp": "hp_max"}),
    )
    data = spec_to_data(spec)
    assert data["prop_classes"]["currency"] == ["shards"]
    assert data["prop_classes"]["capped"] == {"hp": "hp_max"}
    # Omitting the declaration emits no key at all (clean YAML).
    assert "prop_classes" not in spec_to_data(spec.model_copy(update={"prop_classes": None}))


# --------------------------------------------------------------- new entity (live)


def _new_char(**overrides) -> EntitySpec:
    fields = {
        "id": "newcomer",
        "name": "Newcomer",
        "kind": "character",
        "location": "forest",
        "tile": (5, 5),
        "props": {"hp": 20},
        "mind": MindSpec(long_term=["I just arrived."], plans=["Look around."]),
    }
    fields.update(overrides)
    return EntitySpec(**fields)


def test_new_entity_valid(world) -> None:
    assert validate_new_entity(_new_char(), world) == []


def test_new_entity_id_collision(world) -> None:
    assert _find(validate_new_entity(_new_char(id="hero"), world), "hero")


def test_new_entity_tile_occupied(world) -> None:
    # hero is at (1,1) in the forest fixture.
    assert _find(validate_new_entity(_new_char(tile=(1, 1)), world), "occupied")


def test_new_entity_character_needs_mind(world) -> None:
    assert _find(validate_new_entity(_new_char(mind=None), world), "mind")


def test_new_entity_tile_out_of_bounds(world) -> None:
    assert validate_new_entity(_new_char(tile=(99, 99)), world)


def test_new_entity_unknown_location(world) -> None:
    assert validate_new_entity(_new_char(location="void"), world)
