"""NPC mind tests: perception routing, memory retrieval, full turn cycle."""

from datetime import datetime, timedelta

from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

from engine.agents.memory import MemoryStore
from engine.agents.npc import NpcMind
from engine.api import GameEngine
from engine.core import CreateEntity, Entity, SetProp, Speak, WorldState
from engine.llm.schemas import NpcDecision

from tests.test_pipeline import make_agents, proposer_stub

T0 = datetime(1200, 5, 1, 8, 0)


def add_npc(world: WorldState, npc_id: str = "hunter", loc: str = "forest"):
    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id=npc_id, kind="character", name="老獵人", location_id=loc, tile=(3, 7)
                )
            )
        ],
    )


# ------------------------------------------------------------------ perception


def test_perception_routes_by_location(world: WorldState):
    add_npc(world, "hunter", "forest")
    add_npc(world, "guard", "castle")
    engine = GameEngine(world, make_agents(proposer_stub({})))

    event = world.commit(
        "hero",
        [Speak(entity_id="hero", utterance="有人在嗎?")],
        note="亞拉岡在森林裡喊了一聲。",
        location_id="forest",
    )
    engine.perception.on_event(event)

    hunter_sees = engine.perception.drain("hunter")
    assert any("喊了一聲" in line for line in hunter_sees)
    assert any("有人在嗎" in line for line in hunter_sees)
    assert engine.perception.drain("guard") == []  # different location
    assert engine.perception.drain("hero") == []  # actors don't observe themselves
    assert engine.perception.drain("hunter") == []  # drain clears


def test_global_events_reach_everyone(world: WorldState):
    add_npc(world, "guard", "castle")
    engine = GameEngine(world, make_agents(proposer_stub({})))
    event = world.commit(
        "$system",
        [SetProp(entity_id="hero", key="weather_seen", value="rain")],
        note="天空下起了大雨。",
        location_id=None,
    )
    engine.perception.on_event(event)
    assert engine.perception.drain("guard")
    assert engine.perception.drain("hero")


# --------------------------------------------------------------------- memory


def test_memory_retrieval_prefers_relevant_important_recent():
    store = MemoryStore()
    store.remember("早上跟鐵匠聊了天氣", 2, T0)
    store.remember("狼群在北邊的山谷出沒，很危險", 8, T0 + timedelta(hours=1))
    store.remember("午餐吃了黑麵包", 1, T0 + timedelta(hours=2))

    top = store.retrieve("聽說附近有狼群出沒", T0 + timedelta(hours=3), k=1)
    assert "狼群" in top[0].text


def test_memory_render_includes_tiers():
    store = MemoryStore(long_term=["我這輩子都住在森林裡"], short_term=["today: 修好獵弓"])
    store.remember("在井邊看到陌生人", 6, T0)
    text = store.render("陌生人", T0 + timedelta(minutes=30))
    assert "長期記憶" in text and "目前計畫" in text and "想起的事" in text


# ------------------------------------------------------------------- npc turn


async def test_npc_take_turn_full_cycle(world: WorldState):
    add_npc(world, "hunter", "forest")
    walk_proposal = {
        "effects": [
            {"type": "move_to", "entity_id": "hunter", "location_id": "forest", "tile": [8, 7]}
        ],
        "summary_note": "老獵人朝古井走去。",
        "duration_minutes": 5,
    }
    engine = GameEngine(world, make_agents(proposer_stub(walk_proposal)))

    decision_model = TestModel(
        custom_output_args={
            "intent": "去古井邊看看",
            "new_memories": [{"text": "我聽見森林裡有動靜", "importance": 4}],
            "plans": ["巡視古井", "回營地"],
            "wake_in_minutes": 15,
        }
    )
    mind = NpcMind("hunter", Agent(decision_model, output_type=NpcDecision))

    before = world.clock.now
    minutes = await mind.take_turn(engine)

    assert world.get("hunter").tile == (8, 7)
    assert minutes == 5 + 15  # action duration + chosen idle time
    assert world.clock.now == before  # NPC turns don't advance the global clock
    assert any("動靜" in m.text for m in mind.memory.episodic)
    assert mind.memory.short_term == ["巡視古井", "回營地"]
    # the player saw it happen (same location)
    assert any("古井" in line for line in engine.perception.drain("hero"))


async def test_failed_npc_action_becomes_memory(world: WorldState):
    add_npc(world, "hunter", "forest")
    bad_proposal = {
        "effects": [
            {"type": "transfer", "entity_id": "no_such_thing", "to_container_id": "hunter"}
        ],
        "summary_note": "老獵人撿起了不存在的東西。",
        "duration_minutes": 0,
    }
    engine = GameEngine(world, make_agents(proposer_stub(bad_proposal)))
    decision_model = TestModel(
        custom_output_args={"intent": "撿起那個東西", "wake_in_minutes": 10}
    )
    mind = NpcMind("hunter", Agent(decision_model, output_type=NpcDecision))

    await mind.take_turn(engine)
    assert any("沒有成功" in m.text for m in mind.memory.episodic)


async def test_catch_up_runs_due_npcs(world: WorldState):
    add_npc(world, "hunter", "forest")
    walk_proposal = {
        "effects": [
            {"type": "move_to", "entity_id": "hunter", "location_id": "forest", "tile": [6, 7]}
        ],
        "summary_note": "老獵人走了幾步。",
        "duration_minutes": 5,
    }
    engine = GameEngine(world, make_agents(proposer_stub(walk_proposal)))
    decision_model = TestModel(
        custom_output_args={"intent": "走一走", "wake_in_minutes": 60}
    )
    engine.attach_npc(NpcMind("hunter", Agent(decision_model, output_type=NpcDecision)))

    await engine.catch_up_npcs()  # due at start time → acts once
    assert world.get("hunter").tile == (6, 7)

    await engine.catch_up_npcs()  # next wake is in the future → no action
    assert len(engine.scheduler) == 1


async def test_speech_wakes_listening_npc(world: WorldState):
    add_npc(world, "hunter", "forest")
    idle = {
        "effects": [
            {"type": "move_to", "entity_id": "hunter", "location_id": "forest", "tile": [3, 6]}
        ],
        "summary_note": "老獵人挪了挪位置。",
        "duration_minutes": 1,
    }
    greet = {
        "effects": [
            {
                "type": "speak",
                "entity_id": "hero",
                "utterance": "你好，老人家。",
                "target_id": "hunter",
            }
        ],
        "summary_note": "亞拉岡向老獵人打招呼。",
        "duration_minutes": 1,
    }
    reply = {
        "effects": [
            {
                "type": "speak",
                "entity_id": "hunter",
                "utterance": "你好，年輕人。",
                "target_id": "hero",
            }
        ],
        "summary_note": "老獵人抬起頭回了話。",
        "duration_minutes": 1,
    }
    engine = GameEngine(world, make_agents(proposer_stub(idle, greet, reply)))
    decision_model = TestModel(
        custom_output_args={"intent": "做點什麼", "wake_in_minutes": 120}
    )
    engine.attach_npc(NpcMind("hunter", Agent(decision_model, output_type=NpcDecision)))

    await engine.catch_up_npcs()  # initial turn: next natural wake is ~2h away
    await engine.submit_intent("hero", "跟老人打招呼")
    await engine.catch_up_npcs()  # being spoken to pulls his turn forward

    heard = engine.perception.drain("hero")
    assert any("你好，年輕人" in line for line in heard)
