from pathlib import Path

from engine.api import GameEngine
from engine.core import SetProp, WorldState
from engine.io.persistence import SaveFile
from engine.io.scenario import load_scenario, parse_scenario

DEMO = Path(__file__).parent.parent / "scenarios" / "demo.yaml"


def _scenario_dict(**prop_classes) -> dict:
    """A minimal one-location scenario dict, optionally with prop_classes."""
    data = {
        "name": "decl",
        "start_time": "1200-01-01T12:00",
        "locations": {"room": {"name": "Room", "size": [5, 5]}},
        "entities": [
            {
                "id": "hero", "kind": "character", "name": "Hero",
                "tags": ["player"], "location": "room", "tile": [1, 1],
                "props": {"hp": 20, "hp_max": 20, "shards": 3},
            }
        ],
    }
    if prop_classes:
        data["prop_classes"] = prop_classes
    return data


def test_parse_scenario_builds_declared_prop_classes():
    scenario = parse_scenario(
        _scenario_dict(currency=["shards"], capped={"sanity": "sanity_max"})
    )
    assert scenario.prop_classes.is_currency("shards")  # declared
    assert scenario.prop_classes.is_currency("coins")   # default kept
    assert scenario.prop_classes.is_capped("sanity")


def test_parse_scenario_tolerates_empty_prop_class_subkey():
    # An empty YAML sub-key parses to None; the runtime (unvalidated) path must
    # not crash on it.
    scenario = parse_scenario(_scenario_dict(currency=["shards"], terminal=None))
    assert scenario.prop_classes.is_currency("shards")


def test_replay_preserves_declared_prop_classes():
    # A save reloaded WITHOUT its scenario's prop_classes would silently drop
    # currency conservation / extra caps. Replaying with them keeps enforcement
    # and stays snapshot-equal.
    scenario = parse_scenario(_scenario_dict(currency=["shards"]))
    world = WorldState.genesis(
        scenario.space, scenario.entities, scenario.start_time, scenario.prop_classes
    )
    rebuilt = WorldState.replay(
        scenario.space, world.log.events, scenario.start_time, scenario.prop_classes
    )
    assert rebuilt.snapshot() == world.snapshot()
    assert rebuilt.prop_classes.is_currency("shards")


def test_load_demo_scenario():
    scenario = load_scenario(DEMO)
    assert scenario.player_id == "hero"
    assert set(scenario.space.locations) == {"forest", "castle"}
    forest = scenario.space.location("forest")
    assert forest.exits["castle_gate"].to_location == "castle"
    assert not forest.walkable((8, 8))  # the well is solid
    bread = next(e for e in scenario.entities if e.id == "bread")
    assert bread.container_id == "hunter"


def test_scenario_seeds_npc_minds():
    scenario = load_scenario(DEMO)
    seed = scenario.npc_seeds["hunter"]
    assert any("hunted" in mem for mem in seed.long_term)
    assert seed.plans  # the hunter starts with a plan, not a blank slate
    assert "hero" not in scenario.npc_seeds  # the player has no seeded mind


def test_scenario_world_replays_through_savefile(tmp_path):
    scenario = load_scenario(DEMO)
    world = WorldState.genesis(scenario.space, scenario.entities, scenario.start_time)
    world.commit("hero", [SetProp(entity_id="hero", key="mood", value="alert")])

    save = SaveFile(tmp_path / "demo.db")
    for event in world.log.events:
        save.append(event)
    save.close()

    reopened = SaveFile(tmp_path / "demo.db")
    events = reopened.load_events()
    rebuilt = WorldState.replay(scenario.space, events, scenario.start_time)
    assert rebuilt.snapshot() == world.snapshot()


def test_engine_persists_genesis(tmp_path):
    from tests.test_pipeline import PICKUP, make_agents, proposer_stub

    scenario = load_scenario(DEMO)
    world = WorldState.genesis(scenario.space, scenario.entities, scenario.start_time)
    save = SaveFile(tmp_path / "demo.db")
    engine = GameEngine(world, make_agents(proposer_stub(PICKUP)), save=save)
    assert save.count() == 1  # genesis synced on construction


async def test_engine_persists_and_broadcasts_intents(tmp_path):
    from tests.test_pipeline import PICKUP, make_agents, proposer_stub

    scenario = load_scenario(DEMO)
    world = WorldState.genesis(scenario.space, scenario.entities, scenario.start_time)
    save = SaveFile(tmp_path / "demo.db")
    engine = GameEngine(world, make_agents(proposer_stub(PICKUP)), save=save)

    seen = []
    engine.subscribe(seen.append)
    before = world.clock.now

    result = await engine.submit_intent("hero", "撿起鐵劍")

    assert result.ok
    assert save.count() == 2
    assert seen == [result.event]
    assert world.clock.now > before  # time advanced by the action's duration
