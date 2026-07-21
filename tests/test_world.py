import pytest

from engine.core import (
    ApplyError,
    CreateEntity,
    Destroy,
    Entity,
    ModifyNum,
    MoveTo,
    SetProp,
    Transfer,
    TransferNum,
    WorldState,
)


def test_genesis_populates_entities(world: WorldState):
    assert set(world.entities) == {"hero", "sword", "chest"}
    assert len(world.log.events) == 1
    assert world.log.events[0].actor_id == "$system"


def test_set_prop_description_persists_and_replays(world: WorldState, space, start_time):
    world.commit(
        "hero",
        [
            SetProp(
                entity_id="hero",
                key="wet",
                value=True,
                description="soaked through; fire won't catch on him",
            )
        ],
    )
    assert world.get("hero").prop_meta["wet"] == (
        "soaked through; fire won't catch on him"
    )
    replayed = WorldState.replay(world.space, world.log.events, start_time)
    assert replayed.snapshot() == world.snapshot()


def test_pickup_and_drop(world: WorldState):
    world.commit("hero", [Transfer(entity_id="sword", to_container_id="hero")])
    sword = world.get("sword")
    assert sword.container_id == "hero"
    assert sword.location_id is None and sword.tile is None
    assert [e.id for e in world.contents("hero")] == ["sword"]
    # effective position follows the holder
    assert world.resolved_position("sword") == ("forest", (1, 1))

    world.commit(
        "hero",
        [Transfer(entity_id="sword", location_id="forest", tile=(5, 5))],
    )
    sword = world.get("sword")
    assert sword.container_id is None
    assert (sword.location_id, sword.tile) == ("forest", (5, 5))


def test_set_and_modify_props(world: WorldState):
    world.commit("hero", [SetProp(entity_id="sword", key="狀態", value="插在土裡")])
    assert world.get("sword").props["狀態"] == "插在土裡"

    world.commit(
        "hero",
        [ModifyNum(entity_id="hero", key="hunger", delta=-60, minimum=0, maximum=100)],
    )
    assert world.get("hero").props["hunger"] == 0  # clamped


def test_move_to_walkable_tile(world: WorldState):
    world.commit("hero", [MoveTo(entity_id="hero", location_id="forest", tile=(3, 3))])
    assert world.get("hero").tile == (3, 3)


def test_move_to_blocked_tile_rejected(world: WorldState):
    with pytest.raises(ApplyError, match="not walkable"):
        world.commit(
            "hero", [MoveTo(entity_id="hero", location_id="forest", tile=(4, 0))]
        )


def test_unknown_entity_rejected(world: WorldState):
    with pytest.raises(ApplyError, match="unknown entity"):
        world.commit("hero", [SetProp(entity_id="ghost", key="x", value=1)])


def test_containment_cycle_rejected(world: WorldState):
    world.commit(
        "$system",
        [CreateEntity(entity=Entity(id="bag", kind="item", name="布袋", container_id="hero"))],
    )
    world.commit("hero", [Transfer(entity_id="sword", to_container_id="bag")])
    with pytest.raises(ApplyError, match="cycle"):
        world.commit("hero", [Transfer(entity_id="bag", to_container_id="bag")])
    with pytest.raises(ApplyError, match="cycle"):
        # sword is inside bag; putting bag inside sword loops
        world.commit("hero", [Transfer(entity_id="bag", to_container_id="sword")])


def test_duplicate_create_rejected(world: WorldState):
    with pytest.raises(ApplyError, match="already exists"):
        world.commit(
            "$system",
            [CreateEntity(entity=Entity(id="sword", kind="item", name="複製劍"))],
        )


def test_destroy_spills_contents(world: WorldState):
    world.commit(
        "$system",
        [CreateEntity(entity=Entity(id="bag", kind="item", name="布袋", location_id="forest", tile=(6, 6)))],
    )
    world.commit("hero", [Transfer(entity_id="sword", to_container_id="bag")])
    world.commit("$system", [Destroy(entity_id="bag")])
    sword = world.get("sword")
    assert sword.container_id is None
    assert (sword.location_id, sword.tile) == ("forest", (6, 6))


def test_transfer_num_conserves_total(world: WorldState, start_time):
    world.commit("$system", [SetProp(entity_id="hero", key="coins", value=15)])
    world.commit(
        "hero",
        [TransferNum(from_id="hero", to_id="chest", key="coins", amount=4)],
    )
    assert world.get("hero").props["coins"] == 11
    assert world.get("chest").props["coins"] == 4
    replayed = WorldState.replay(world.space, world.log.events, start_time)
    assert replayed.snapshot() == world.snapshot()


def test_transfer_num_missing_source_prop_is_insufficient(world: WorldState):
    with pytest.raises(ApplyError, match="not enough"):
        world.commit(
            "hero",
            [TransferNum(from_id="hero", to_id="chest", key="coins", amount=1)],
        )


def test_transfer_num_overdraw_rejected(world: WorldState):
    world.commit("$system", [SetProp(entity_id="hero", key="coins", value=3)])
    before = world.snapshot()
    with pytest.raises(ApplyError, match="not enough"):
        world.commit(
            "hero",
            [TransferNum(from_id="hero", to_id="chest", key="coins", amount=5)],
        )
    assert world.snapshot() == before


def test_transfer_num_same_entity_rejected(world: WorldState):
    world.commit("$system", [SetProp(entity_id="hero", key="coins", value=3)])
    with pytest.raises(ApplyError, match="two different entities"):
        world.commit(
            "hero",
            [TransferNum(from_id="hero", to_id="hero", key="coins", amount=1)],
        )


def test_transfer_num_non_numeric_prop_rejected(world: WorldState):
    world.commit("$system", [SetProp(entity_id="hero", key="coins", value="a purse")])
    with pytest.raises(ApplyError, match="not numeric"):
        world.commit(
            "hero",
            [TransferNum(from_id="hero", to_id="chest", key="coins", amount=1)],
        )


def test_commit_is_atomic(world: WorldState):
    before = world.snapshot()
    with pytest.raises(ApplyError):
        world.commit(
            "hero",
            [
                SetProp(entity_id="hero", key="mood", value="happy"),  # valid
                SetProp(entity_id="ghost", key="x", value=1),  # invalid
            ],
        )
    assert world.snapshot() == before
    assert len(world.log.events) == 1  # only genesis
