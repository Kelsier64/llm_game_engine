"""Phase 4 tests: off-screen lazy simulation and the director."""

from datetime import timedelta

from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

from engine.agents.director import Director, DirectorCall
from engine.agents.npc import NpcMind
from engine.api import GameEngine
from engine.core import CreateEntity, Entity, WorldState
from engine.llm.schemas import NpcDecision

from tests.test_pipeline import make_agents, proposer_stub


def add_guard_in_castle(world: WorldState) -> None:
    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id="guard", kind="character", name="守衛", location_id="castle", tile=(2, 2)
                )
            )
        ],
    )


def counting_decision_model(counter: list[int]) -> TestModel:
    model = TestModel(
        custom_output_args={"intent": "巡邏一圈", "wake_in_minutes": 30}
    )
    original = model.request

    async def counted(*args, **kwargs):
        counter.append(1)
        return await original(*args, **kwargs)

    model.request = counted  # type: ignore[method-assign]
    return model


async def test_offscreen_npc_skips_llm(world: WorldState):
    add_guard_in_castle(world)
    engine = GameEngine(world, make_agents(proposer_stub({})), player_id="hero")

    calls: list[int] = []
    mind = NpcMind("guard", Agent(counting_decision_model(calls), output_type=NpcDecision))
    engine.attach_npc(mind)

    await engine.catch_up_npcs()  # guard is in the castle, player in the forest

    assert calls == []  # no LLM decision was made
    assert mind.offscreen_since is not None
    assert len(engine.scheduler) == 1  # rescheduled for later


async def test_returning_npc_records_idle_gap(world: WorldState):
    add_guard_in_castle(world)
    walk = {
        "effects": [
            {"type": "move_to", "entity_id": "guard", "location_id": "castle", "tile": [3, 2]}
        ],
        "summary_note": "守衛換了個位置。",
        "duration_minutes": 2,
    }
    engine = GameEngine(world, make_agents(proposer_stub(walk)), player_id="hero")
    mind = NpcMind(
        "guard",
        Agent(
            TestModel(custom_output_args={"intent": "巡邏", "wake_in_minutes": 30}),
            output_type=NpcDecision,
        ),
    )
    offscreen_at = world.clock.now
    mind.mark_offscreen(offscreen_at)
    world.clock.advance_to(world.clock.now + timedelta(hours=3))

    await mind.take_turn(engine)

    assert mind.offscreen_since is None
    assert any("usual routine" in m.text for m in mind.memory.episodic)


async def test_director_injects_environment_event(world: WorldState):
    engine = GameEngine(world, make_agents(proposer_stub({})), player_id="hero")
    director_agent = Agent(
        TestModel(
            custom_output_args={
                "inject": True,
                "note": "遠處傳來低沉的狼嚎，霧氣似乎更濃了。",
                "location_id": "forest",
            }
        ),
        output_type=DirectorCall,
    )
    director = Director(director_agent, every_minutes=60)

    await director.sweep(engine)

    last = world.log.events[-1]
    assert last.actor_id == "$system"
    assert "狼嚎" in last.note
    assert last.location_id == "forest"
    # the player (in the forest) perceived it
    assert any("狼嚎" in line for line in engine.perception.drain("hero"))


async def test_director_can_decline(world: WorldState):
    engine = GameEngine(world, make_agents(proposer_stub({})), player_id="hero")
    director_agent = Agent(
        TestModel(custom_output_args={"inject": False, "note": ""}),
        output_type=DirectorCall,
    )
    before = len(world.log.events)
    await Director(director_agent).sweep(engine)
    assert len(world.log.events) == before


async def test_director_scheduled_via_catch_up(world: WorldState):
    engine = GameEngine(world, make_agents(proposer_stub({})), player_id="hero")
    director_agent = Agent(
        TestModel(
            custom_output_args={"inject": True, "note": "起風了。", "location_id": None}
        ),
        output_type=DirectorCall,
    )
    engine.attach_director(Director(director_agent, every_minutes=30))

    await engine.catch_up_npcs()  # not due yet
    assert not any(e.note == "起風了。" for e in world.log.events)

    world.clock.advance_to(world.clock.now + timedelta(minutes=31))
    await engine.catch_up_npcs()
    assert any(e.note == "起風了。" for e in world.log.events)
    assert len(engine.scheduler) == 1  # rescheduled for the next sweep
