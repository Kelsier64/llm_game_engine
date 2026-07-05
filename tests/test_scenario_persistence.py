from pathlib import Path

from engine.api import GameEngine
from engine.core import SetProp, WorldState
from engine.io.persistence import SaveFile
from engine.io.scenario import load_scenario

DEMO = Path(__file__).parent.parent / "scenarios" / "demo.yaml"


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
