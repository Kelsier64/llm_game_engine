from datetime import timedelta

from engine.core import (
    CreateEntity,
    Destroy,
    Entity,
    ModifyNum,
    MoveTo,
    SetProp,
    SpaceGraph,
    Speak,
    Transfer,
    WorldState,
)


def test_replay_reproduces_state(world: WorldState, space: SpaceGraph, start_time):
    world.commit("hero", [Transfer(entity_id="sword", to_container_id="hero")])
    world.clock.advance_to(world.clock.now + timedelta(minutes=30))
    world.commit(
        "hero",
        [
            MoveTo(entity_id="hero", location_id="forest", tile=(9, 5)),
            MoveTo(entity_id="hero", location_id="castle", tile=(0, 5)),
        ],
        intent="穿過大門進城堡",
        note="Aragorn 穿過城門進入石堡。",
        location_id="forest",
    )
    world.clock.advance_to(world.clock.now + timedelta(hours=1))
    world.commit(
        "hero",
        [
            SetProp(entity_id="hero", key="mood", value="tired"),
            ModifyNum(entity_id="hero", key="hunger", delta=-10, minimum=0),
            Speak(entity_id="hero", utterance="總算到了。"),
        ],
        location_id="castle",
    )
    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(id="rat", kind="character", name="老鼠", location_id="castle", tile=(7, 7))
            ),
            Destroy(entity_id="chest"),
        ],
    )

    rebuilt = WorldState.replay(space, world.log.events, start_time)

    assert rebuilt.snapshot() == world.snapshot()
    assert rebuilt.clock.now == world.clock.now
    assert len(rebuilt.log.events) == len(world.log.events)


def test_event_json_roundtrip(world: WorldState):
    from engine.core.events import event_from_json, event_to_json

    world.commit("hero", [Transfer(entity_id="sword", to_container_id="hero")])
    for event in world.log.events:
        assert event_from_json(event_to_json(event)) == event
