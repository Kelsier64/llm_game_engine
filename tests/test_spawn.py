"""Runtime character spawn: the generated NPC lands in the live world, is
perceived, gets a mind, and doesn't break replay equivalence. No API key."""

from __future__ import annotations

from pydantic_ai.models.test import TestModel

from engine.agents.npc import build_decision_agent
from engine.api import GameEngine
from engine.core.world import WorldState
from engine.gen.spawn import spawn_npc
from engine.gen.spec import EntitySpec, MindSpec
from engine.resolve.pipeline import build_agents


def _engine(world: WorldState) -> GameEngine:
    agents = build_agents(proposer_model=TestModel())
    return GameEngine(world, agents, save=None, player_id="hero")


def _stranger() -> EntitySpec:
    return EntitySpec(
        id="stranger",
        name="Stranger",
        kind="character",
        location="forest",
        tile=(5, 5),
        props={"hp": 20},
        mind=MindSpec(long_term=["I am new here."], plans=["Get my bearings."]),
    )


def test_spawn_places_and_minds_the_character(world: WorldState) -> None:
    engine = _engine(world)
    decision_agent = build_decision_agent(TestModel())

    entity = spawn_npc(engine, _stranger(), decision_agent)

    assert entity.id == "stranger"
    assert engine.world.get("stranger").location_id == "forest"
    assert engine.world.get("stranger").tile == (5, 5)
    assert "stranger" in engine.npcs


def test_spawn_is_perceived_by_bystanders(world: WorldState) -> None:
    engine = _engine(world)
    # hero is co-located in the forest and should notice the arrival.
    spawn_npc(engine, _stranger(), build_decision_agent(TestModel()))
    observed = engine.perception.peek("hero")
    assert any("arrives" in line for line in observed)


def test_spawn_preserves_replay_equivalence(world: WorldState) -> None:
    engine = _engine(world)
    spawn_npc(engine, _stranger(), build_decision_agent(TestModel()))

    replayed = WorldState.replay(
        engine.world.space, engine.world.log.events, engine.world.clock.now
    )
    assert replayed.snapshot() == engine.world.snapshot()
