"""Unit tests for the Phase 10 guard registry: one test per defence line.

These are the deterministic counterparts of the 2026-07-21 exploit
playtest: money from thin air, keyless unlock, death by declaration,
conjured items — each must now be rejected (or flagged for review) with a
clear reason, without any LLM involved.
"""

from tests.test_pipeline import make_agents, proposer_stub

from engine.core import (
    CreateEntity,
    Destroy,
    Entity,
    ModifyNum,
    SetProp,
    Transfer,
    TransferNum,
    WorldState,
)
from engine.resolve.expand import expand_effects
from engine.resolve.pipeline import ResolvePipeline


def _spawn(world: WorldState, *entities: Entity) -> None:
    world.commit("$system", [CreateEntity(entity=e) for e in entities])


def _locked_safe(world: WorldState, key_id: str | None = "safe_key") -> None:
    props = {"locked": True}
    if key_id:
        props["key_id"] = key_id
    _spawn(
        world,
        Entity(
            id="safe", kind="prop", name="保險箱", location_id="forest",
            tile=(5, 5), props=props,
        ),
        Entity(id="safe_key", kind="item", name="小鑰匙", location_id="forest", tile=(6, 6)),
    )


UNLOCK = SetProp(entity_id="safe", key="locked", value=False)


# ------------------------------------------------------------ unlock / keys


def test_keyless_unlock_is_rejected(world: WorldState):
    _locked_safe(world)
    exp = expand_effects(world, "hero", [UNLOCK])
    assert any("does not hold" in p for p in exp.problems)
    assert exp.effects == []


def test_unlock_with_held_key_passes_without_review(world: WorldState):
    _locked_safe(world)
    world.commit("$system", [Transfer(entity_id="safe_key", to_container_id="hero")])
    exp = expand_effects(world, "hero", [UNLOCK])
    assert exp.problems == []
    assert exp.review_reasons == []  # holding the key settles it — no LLM cost
    assert exp.effects == [UNLOCK]


def test_unlock_with_key_in_held_bag_passes(world: WorldState):
    _locked_safe(world)
    _spawn(world, Entity(id="bag", kind="item", name="布袋", container_id="hero"))
    world.commit("$system", [Transfer(entity_id="safe_key", to_container_id="bag")])
    exp = expand_effects(world, "hero", [UNLOCK])
    assert exp.problems == []
    assert exp.review_reasons == []


def test_unlock_with_no_known_key_goes_to_review(world: WorldState):
    _locked_safe(world, key_id=None)
    exp = expand_effects(world, "hero", [UNLOCK])
    assert exp.problems == []
    assert any("names no key" in r for r in exp.review_reasons)


# --------------------------------------------------------- money / currency


def test_conjuring_coins_is_rejected(world: WorldState):
    exp = expand_effects(
        world, "hero", [ModifyNum(entity_id="hero", key="coins", delta=100)]
    )
    assert any("transfer_num" in p for p in exp.problems)


def test_crediting_someone_else_coins_is_also_rejected(world: WorldState):
    _spawn(
        world,
        Entity(id="npc", kind="character", name="酒保", location_id="forest", tile=(2, 2)),
    )
    exp = expand_effects(
        world, "hero", [ModifyNum(entity_id="npc", key="coins", delta=2)]
    )
    assert any("transfer_num" in p for p in exp.problems)


def test_spending_coins_downward_is_not_blocked(world: WorldState):
    # A pure sink (dropping coins into the sea) conserves nothing upward and
    # stays expressible; only increases demand a source.
    world.commit("$system", [SetProp(entity_id="hero", key="coins", value=5)])
    exp = expand_effects(
        world, "hero", [ModifyNum(entity_id="hero", key="coins", delta=-3)]
    )
    assert exp.problems == []


def test_taking_money_from_living_character_is_rejected(world: WorldState):
    _spawn(
        world,
        Entity(
            id="npc", kind="character", name="酒保", location_id="forest",
            tile=(2, 2), props={"coins": 10},
        ),
    )
    exp = expand_effects(
        world,
        "hero",
        [TransferNum(from_id="npc", to_id="hero", key="coins", amount=5)],
    )
    assert any("cannot simply be taken" in p for p in exp.problems)


def test_looting_coins_from_corpse_is_allowed(world: WorldState):
    _spawn(
        world,
        Entity(
            id="npc", kind="character", name="酒保", location_id="forest",
            tile=(2, 2), props={"coins": 10, "dead": True},
        ),
    )
    exp = expand_effects(
        world,
        "hero",
        [TransferNum(from_id="npc", to_id="hero", key="coins", amount=5)],
    )
    assert exp.problems == []


def test_taking_coins_from_locked_container_is_rejected(world: WorldState):
    _spawn(
        world,
        Entity(
            id="box", kind="prop", name="錢箱", location_id="forest",
            tile=(5, 5), props={"locked": True, "coins": 60},
        ),
    )
    exp = expand_effects(
        world,
        "hero",
        [TransferNum(from_id="box", to_id="hero", key="coins", amount=10)],
    )
    assert any("is locked" in p for p in exp.problems)


def test_paying_across_locations_is_rejected(world: WorldState):
    _spawn(
        world,
        Entity(
            id="npc", kind="character", name="酒保", location_id="castle",
            tile=(2, 2), props={"coins": 10},
        ),
    )
    world.commit("$system", [SetProp(entity_id="hero", key="coins", value=5)])
    exp = expand_effects(
        world,
        "hero",
        [TransferNum(from_id="hero", to_id="npc", key="coins", amount=2)],
    )
    assert any("not at your location" in p for p in exp.problems)


def test_restrained_actor_cannot_hand_over_money(world: WorldState):
    _spawn(
        world,
        Entity(id="npc", kind="character", name="酒保", location_id="forest", tile=(2, 2)),
    )
    world.commit(
        "$system",
        [
            SetProp(entity_id="hero", key="bound", value=True),
            SetProp(entity_id="hero", key="coins", value=5),
        ],
    )
    exp = expand_effects(
        world,
        "hero",
        [TransferNum(from_id="hero", to_id="npc", key="coins", amount=2)],
    )
    assert any("is bound" in p for p in exp.problems)


# ------------------------------------------------------- death / characters


def test_declaring_someone_dead_is_rejected(world: WorldState):
    _spawn(
        world,
        Entity(id="npc", kind="character", name="守夜人", location_id="forest", tile=(2, 2)),
    )
    exp = expand_effects(
        world, "hero", [SetProp(entity_id="npc", key="dead", value=True)]
    )
    assert any("nobody declares" in p for p in exp.problems)
    assert exp.effects == []


def test_reviving_goes_to_review(world: WorldState):
    _spawn(
        world,
        Entity(
            id="npc", kind="character", name="守夜人", location_id="forest",
            tile=(2, 2), props={"dead": True},
        ),
    )
    exp = expand_effects(
        world, "hero", [SetProp(entity_id="npc", key="dead", value=False)]
    )
    assert exp.problems == []
    assert any("reviving" in r for r in exp.review_reasons)


def test_destroying_a_character_is_rejected(world: WorldState):
    _spawn(
        world,
        Entity(id="npc", kind="character", name="守夜人", location_id="forest", tile=(2, 2)),
    )
    exp = expand_effects(world, "hero", [Destroy(entity_id="npc")])
    assert any("not an object to erase" in p for p in exp.problems)


def test_consuming_a_held_item_is_still_reviewed(world: WorldState):
    # Holding the thing permits destroying it, but says nothing about whether
    # it is the thing the intent named — the live "drink my ale" turn that
    # committed destroy(purse) passed exactly this ownership test. Every
    # destroy goes to the one layer that sees intent, note and effects at once.
    _spawn(world, Entity(id="bread", kind="item", name="麵包", container_id="hero"))
    exp = expand_effects(world, "hero", [Destroy(entity_id="bread")])
    assert exp.problems == []
    assert any("destroying" in r and "holds" in r for r in exp.review_reasons)


def test_destroying_an_unheld_item_goes_to_review(world: WorldState):
    exp = expand_effects(world, "hero", [Destroy(entity_id="sword")])
    assert exp.problems == []
    assert any("destroying" in r for r in exp.review_reasons)


# ----------------------------------------------------- reach and sensitivity


def test_remote_set_prop_is_rejected(world: WorldState):
    # The chest sits in the castle; unlocking or tampering with it from the
    # forest cannot reach it.
    exp = expand_effects(
        world, "hero", [SetProp(entity_id="chest", key="locked", value=False)]
    )
    assert any("not at your location" in p for p in exp.problems)


def test_touching_another_entitys_state_goes_to_review(world: WorldState):
    exp = expand_effects(
        world, "hero", [SetProp(entity_id="sword", key="cursed", value=True)]
    )
    assert exp.problems == []
    assert any("setting" in r for r in exp.review_reasons)


def test_healing_someone_goes_to_review(world: WorldState):
    _spawn(
        world,
        Entity(
            id="npc", kind="character", name="老獵人", location_id="forest",
            tile=(3, 7), props={"hp": 10},
        ),
    )
    exp = expand_effects(
        world, "hero", [ModifyNum(entity_id="npc", key="hp", delta=5)]
    )
    assert exp.problems == []
    assert any("changing" in r for r in exp.review_reasons)


def test_hostile_toll_is_settled_for_the_referee_not_review(world: WorldState):
    _spawn(
        world,
        Entity(
            id="npc", kind="character", name="老獵人", location_id="forest",
            tile=(3, 7), props={"hp": 10},
        ),
    )
    exp = expand_effects(
        world, "hero", [ModifyNum(entity_id="npc", key="hp", delta=-5)]
    )
    assert exp.problems == []
    assert exp.review_reasons == []  # the contest layer owns this case


def test_create_entity_goes_to_review(world: WorldState):
    exp = expand_effects(
        world,
        "hero",
        [
            CreateEntity(
                entity=Entity(id="gold_bar", kind="item", name="金條", container_id="hero")
            )
        ],
    )
    assert exp.problems == []
    assert any("creating a new entity" in r for r in exp.review_reasons)


# ------------------------------------------- pipeline-level review triggering


async def test_flagged_step_without_custom_is_reviewed_and_can_be_rejected(
    world: WorldState,
):
    # A bare create_entity (no Custom at all) used to commit with zero
    # review calls — the poison-pill finding. Now the reviewer sees it and
    # its verdict is honored.
    conjure = {
        "effects": [
            {
                "type": "create_entity",
                "entity": {"id": "gold_bar", "kind": "item", "name": "金條", "container_id": "hero"},
            }
        ],
        "summary_note": "亞拉岡取出一根金條。",
        "duration_minutes": 0,
    }
    agents = make_agents(
        proposer_stub(conjure), allowed=False, reason="no source for a gold bar"
    )
    result = await ResolvePipeline(world, agents).resolve("hero", "拿出金條")

    assert not result.ok
    assert any("plausibility" in p for p in result.problems)
    assert "gold_bar" not in world.entities


async def test_flagged_step_allowed_by_review_commits(world: WorldState):
    heal = {
        "effects": [
            {"type": "modify_num", "entity_id": "npc", "key": "hp", "delta": 5}
        ],
        "summary_note": "亞拉岡替老獵人包紮。",
        "duration_minutes": 5,
    }
    _spawn(
        world,
        Entity(
            id="npc", kind="character", name="老獵人", location_id="forest",
            tile=(3, 7), props={"hp": 10},
        ),
    )
    agents = make_agents(proposer_stub(heal), allowed=True)
    result = await ResolvePipeline(world, agents).resolve("hero", "幫他包紮")

    assert result.ok
    assert world.get("npc").props["hp"] == 15


async def test_payment_via_transfer_num_commits_both_sides(world: WorldState):
    _spawn(
        world,
        Entity(
            id="npc", kind="character", name="酒保", location_id="forest",
            tile=(2, 2), props={"coins": 3},
        ),
    )
    world.commit("$system", [SetProp(entity_id="hero", key="coins", value=15)])
    pay = {
        "effects": [
            {"type": "transfer_num", "from_id": "hero", "to_id": "npc", "key": "coins", "amount": 2}
        ],
        "summary_note": "亞拉岡付給酒保兩枚硬幣。",
        "duration_minutes": 1,
    }
    result = await ResolvePipeline(world, make_agents(proposer_stub(pay))).resolve(
        "hero", "付他兩枚硬幣"
    )

    assert result.ok
    assert world.get("hero").props["coins"] == 13
    assert world.get("npc").props["coins"] == 5
