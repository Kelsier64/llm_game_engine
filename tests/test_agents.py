"""NPC mind tests: perception routing, memory retrieval, full turn cycle."""

from datetime import datetime, timedelta

from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

from engine.agents.memory import MemoryStore
from engine.agents.npc import NpcMind
from engine.api import GameEngine
from engine.core import CreateEntity, Entity, MoveTo, SetProp, Speak, WorldState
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


def test_departure_is_announced_at_origin(world: WorldState):
    # A cross-location move's event happens at the destination; without an
    # explicit announcement, bystanders at the origin never learn the actor
    # left — the player then talks to someone who isn't there anymore.
    from engine.core import MoveTo

    add_npc(world, "hunter", "forest")
    engine = GameEngine(world, make_agents(proposer_stub({})))

    event = world.commit(
        "hero",
        [MoveTo(entity_id="hero", location_id="castle", tile=(0, 5))],
        note="亞拉岡穿過城門進入石堡。",
        location_id="castle",
    )
    engine.perception.on_event(event)

    hunter_sees = engine.perception.drain("hunter")
    assert any("left" in line and "石堡" in line for line in hunter_sees)
    # the destination-side note itself is not visible from the forest
    assert not any("穿過城門" in line for line in hunter_sees)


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


# ------------------------------------------------------------------ prop api


def test_engine_prop_api_creates_and_modifies(world: WorldState):
    add_npc(world, "hunter", "forest")
    engine = GameEngine(world, make_agents(proposer_stub({})))

    # create a brand-new prop, silently (no note → nobody perceives it)
    engine.set_prop("hero", "mana", 10)
    assert world.get("hero").props["mana"] == 10
    assert engine.perception.peek("hunter") == []

    # numeric modify: missing props start at 0, clamping applies
    engine.modify_num("hero", "gold", 5)
    engine.modify_num("hero", "gold", -99, minimum=0)
    assert world.get("hero").props["gold"] == 0

    # a noted change is a diegetic, observable event
    engine.set_prop("hero", "cursed", True, note="亞拉岡的影子突然扭曲了一下。")
    assert any("影子" in line for line in engine.perception.drain("hunter"))

    # everything went through commit(): it's in the canonical log
    assert sum(
        1 for ev in world.log.events for e in ev.effects if e.type in ("set_prop", "modify_num")
    ) == 4


def test_engine_set_prop_triggers_death_rule(world: WorldState):
    add_npc(world, "hunter", "forest")
    engine = GameEngine(world, make_agents(proposer_stub({})))
    engine.set_prop("hunter", "hp", 0)
    assert world.get("hunter").props.get("dead") is True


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
    assert "Long-term memory" in text and "Current plans" in text and "Things you recall" in text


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
    assert any("but failed" in m.text for m in mind.memory.episodic)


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


ATTACK = {
    "effects": [
        {
            "type": "custom",
            "description": "亞拉岡以鐵劍攻擊老獵人。",
            "entity_ids": ["hero", "hunter"],
        },
        {
            "type": "modify_num",
            "entity_id": "hunter",
            "key": "hp",
            "delta": -5,
            "minimum": 0,
        },
    ],
    "summary_note": "亞拉岡揮劍砍向老獵人。",
    "duration_minutes": 1,
}


async def test_attack_wakes_the_victim(world: WorldState):
    # Being hit must pull the victim's turn forward, exactly like being
    # spoken to — he reacts now, not when his idle timer expires.
    add_npc(world, "hunter", "forest")
    world.commit("$system", [SetProp(entity_id="hunter", key="hp", value=20)])
    idle = {
        "effects": [
            {"type": "move_to", "entity_id": "hunter", "location_id": "forest", "tile": [3, 6]}
        ],
        "summary_note": "老獵人挪了挪位置。",
        "duration_minutes": 1,
    }
    react = {
        "effects": [
            {
                "type": "speak",
                "entity_id": "hunter",
                "utterance": "你瘋了嗎！",
                "target_id": "hero",
            }
        ],
        "summary_note": "老獵人踉蹌後退，怒喝出聲。",
        "duration_minutes": 0,
    }
    engine = GameEngine(world, make_agents(proposer_stub(idle, ATTACK, react)))
    decision_model = TestModel(
        custom_output_args={"intent": "做點什麼", "wake_in_minutes": 120}
    )
    engine.attach_npc(NpcMind("hunter", Agent(decision_model, output_type=NpcDecision)))

    await engine.catch_up_npcs()  # initial turn: next natural wake ~2h away
    await engine.submit_intent("hero", "用鐵劍砍老人")
    await engine.catch_up_npcs()  # being attacked pulls his turn forward

    assert world.get("hunter").props["hp"] == 15
    heard = engine.perception.drain("hero")
    assert any("你瘋了嗎" in line for line in heard)


async def test_hp_zero_marks_character_dead(world: WorldState):
    add_npc(world, "hunter", "forest")
    world.commit("$system", [SetProp(entity_id="hunter", key="hp", value=5)])
    engine = GameEngine(world, make_agents(proposer_stub(ATTACK)))
    decision_model = TestModel(
        custom_output_args={"intent": "做點什麼", "wake_in_minutes": 1}
    )
    engine.attach_npc(NpcMind("hunter", Agent(decision_model, output_type=NpcDecision)))

    await engine.submit_intent("hero", "用鐵劍砍老人")

    hunter = world.get("hunter")
    assert hunter.props["hp"] == 0
    assert hunter.props.get("dead") is True
    # the death itself is a committed, perceivable system event
    assert any("lifeless" in (ev.note or "") for ev in world.log.events)
    assert any("lifeless" in line for line in engine.perception.drain("hero"))

    # a dead NPC never takes a turn again
    death_seq = len(world.log.events)
    await engine.catch_up_npcs()
    assert all(ev.actor_id != "hunter" for ev in world.log.events[death_seq:])


async def test_theft_wakes_bystander(world: WorldState):
    # The sword sits on the ground next to the hunter. The player grabs it —
    # a transfer, no speech — and the hunter, idle-timer far in the future,
    # must still be pulled forward to react to the theft he witnessed.
    add_npc(world, "hunter", "forest")
    idle = {
        "effects": [
            {"type": "move_to", "entity_id": "hunter", "location_id": "forest", "tile": [3, 6]}
        ],
        "summary_note": "老獵人挪了挪位置。",
        "duration_minutes": 1,
    }
    take = {
        "effects": [
            {"type": "transfer", "entity_id": "sword", "to_container_id": "hero"}
        ],
        "summary_note": "亞拉岡一把抓起地上的鐵劍。",
        "duration_minutes": 1,
    }
    react = {
        "effects": [
            {
                "type": "speak",
                "entity_id": "hunter",
                "utterance": "那不是你的東西！",
                "target_id": "hero",
            }
        ],
        "summary_note": "老獵人喝止亞拉岡。",
        "duration_minutes": 0,
    }
    engine = GameEngine(world, make_agents(proposer_stub(idle, take, react)))
    decision_model = TestModel(
        custom_output_args={"intent": "做點什麼", "wake_in_minutes": 180}
    )
    engine.attach_npc(NpcMind("hunter", Agent(decision_model, output_type=NpcDecision)))

    await engine.catch_up_npcs()  # initial turn: next natural wake ~3h away
    await engine.submit_intent("hero", "搶走鐵劍")
    await engine.catch_up_npcs()  # witnessing the grab pulls his turn forward

    assert any("那不是你的東西" in line for line in engine.perception.drain("hero"))


async def test_steal_and_flee_in_one_plan_still_gets_witness_a_turn(
    world: WorldState,
):
    # Grab-and-run bundled into a single multi-step plan: by the time
    # catch_up_npcs() runs, the thief is already in the castle. The witness's
    # reactive wake-up must not be demoted to offscreen schedule mode — he
    # still gets a real turn to shout, chase, or remember the face.
    add_npc(world, "hunter", "forest")
    idle = {
        "effects": [
            {"type": "move_to", "entity_id": "hunter", "location_id": "forest", "tile": [3, 6]}
        ],
        "summary_note": "老獵人挪了挪位置。",
        "duration_minutes": 1,
    }
    steal_and_flee = {
        "steps": [
            {
                "effects": [
                    {"type": "transfer", "entity_id": "sword", "to_container_id": "hero"}
                ],
                "summary_note": "亞拉岡一把抓起地上的鐵劍。",
                "duration_minutes": 1,
            },
            {
                "effects": [
                    {
                        "type": "move_to",
                        "entity_id": "hero",
                        "location_id": "castle",
                        "tile": [5, 5],
                    }
                ],
                "summary_note": "亞拉岡拔腿衝出森林，逃進石堡。",
                "duration_minutes": 2,
            },
        ]
    }
    react = {
        "effects": [
            {"type": "speak", "entity_id": "hunter", "utterance": "站住！小偷！"}
        ],
        "summary_note": "老獵人朝著城堡方向怒吼。",
        "duration_minutes": 0,
    }
    engine = GameEngine(
        world,
        make_agents(proposer_stub(idle, steal_and_flee, react)),
        player_id="hero",
    )
    decision_model = TestModel(
        custom_output_args={"intent": "做點什麼", "wake_in_minutes": 180}
    )
    engine.attach_npc(NpcMind("hunter", Agent(decision_model, output_type=NpcDecision)))

    await engine.catch_up_npcs()  # initial turn: next natural wake ~3h away
    theft_seq = len(world.log.events)
    await engine.submit_intent("hero", "搶了鐵劍就跑")
    assert world.get("hero").location_id == "castle"  # thief already gone
    await engine.catch_up_npcs()

    # the hunter reacted despite being offscreen relative to the fled player
    hunter_events = [
        ev for ev in world.log.events[theft_seq:] if ev.actor_id == "hunter"
    ]
    assert any(
        e.type == "speak" and "小偷" in e.utterance
        for ev in hunter_events
        for e in ev.effects
    )


def test_npc_to_npc_speech_does_not_arm_offscreen_exemption(world: WorldState):
    # Two off-screen NPCs talking to each other must decay into schedule
    # mode, not re-arm each other's reactive flag into an endless
    # budget-burning conversation. Only player-caused salience is exempt.
    add_npc(world, "hunter", "forest")
    add_npc(world, "watcher", "forest")
    engine = GameEngine(world, make_agents(proposer_stub({})), player_id="hero")
    for npc_id in ("hunter", "watcher"):
        engine.attach_npc(
            NpcMind(
                npc_id,
                Agent(TestModel(custom_output_args={"intent": "x"}), output_type=NpcDecision),
            )
        )

    npc_chat = world.commit(
        "hunter",
        [Speak(entity_id="hunter", utterance="你看到了嗎？", target_id="watcher")],
        note="老獵人低聲問了一句。",
        location_id="forest",
    )
    engine._wake_listeners(npc_chat)
    assert engine.scheduler._next_wake.get("watcher") == world.clock.now  # woken
    assert "watcher" not in engine._reactive_wakes  # but not exempt

    player_theft = world.commit(
        "hero",
        [Speak(entity_id="hero", utterance="這劍歸我了。", target_id="hunter")],
        note="亞拉岡放話。",
        location_id="forest",
    )
    engine._wake_listeners(player_theft)
    assert "hunter" in engine._reactive_wakes  # player-caused: exempt


def test_cross_location_departure_wakes_those_left_behind(world: WorldState):
    # Bolting out of the room rouses whoever remains (to decide about a chase),
    # even though within-room steps don't.
    add_npc(world, "hunter", "forest")
    engine = GameEngine(world, make_agents(proposer_stub({})))
    engine.attach_npc(
        NpcMind("hunter", Agent(TestModel(custom_output_args={"intent": "x"}), output_type=NpcDecision))
    )
    engine.scheduler.cancel("hunter")  # clear the attach-time wake
    engine.scheduler._next_wake.clear()

    event = world.commit(
        "hero",
        [
            MoveTo(entity_id="hero", location_id="forest", tile=(9, 5)),
            MoveTo(entity_id="hero", location_id="castle", tile=(0, 5)),
        ],
        note="亞拉岡穿過城門離開了森林。",
        location_id="castle",
    )
    engine._wake_listeners(event)
    assert engine.scheduler._next_wake.get("hunter") == world.clock.now


async def test_pure_movement_does_not_wake_the_room(world: WorldState):
    # A wandering NPC must not drag every co-located character into a turn:
    # movement alone isn't salient.
    add_npc(world, "hunter", "forest")
    add_npc(world, "watcher", "forest")
    engine = GameEngine(world, make_agents(proposer_stub({})))
    # only hunter is a scheduled NPC; watcher is just standing there
    engine.npcs["watcher"] = NpcMind(
        "watcher", Agent(TestModel(custom_output_args={"intent": "x"}), output_type=NpcDecision)
    )

    event = world.commit(
        "hero",
        [MoveTo(entity_id="hero", location_id="forest", tile=(2, 1))],
        note="亞拉岡走了幾步。",
        location_id="forest",
    )
    engine._wake_listeners(event)
    # nobody's turn was pulled forward to 'now' by mere movement
    assert engine.scheduler._next_wake.get("watcher") is None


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
