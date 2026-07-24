"""Regression tests for the playtest-round fixes (G-A, G-C, G-D, G-F, G-B, N1).

All offline — no API key. Each test pins a bug found by hand-playing so it
can't silently come back."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel

from engine.agents.npc import NpcMind, build_decision_agent
from engine.api import GameEngine
from engine.core import (
    ApplyError,
    CreateEntity,
    Entity,
    Location,
    ModifyNum,
    SpaceGraph,
    Transfer,
    TransferNum,
    WorldState,
)
from engine.llm.schemas import NpcDecision
from engine.resolve.pipeline import build_agents
from engine.resolve.view import fmt_prop_value, render_actor_view


def _world() -> WorldState:
    sp = SpaceGraph(locations={"r": Location(id="r", name="Room", width=6, height=6)})
    ents = [
        Entity(id="hero", kind="character", name="Hero", location_id="r", tile=(1, 1),
               props={"coins": 10}),
        Entity(id="mug", kind="item", name="Mug", container_id="hero"),
        Entity(id="npc", kind="character", name="Npc", location_id="r", tile=(2, 2),
               props={"coins": 3}),
    ]
    return WorldState.genesis(sp, ents, datetime(1200, 1, 1, 12, 0))


# ---------------------------------------------------------------- G-A: transfer


def test_no_op_transfer_into_current_container_is_rejected() -> None:
    w = _world()
    problems = w.validate_effect(Transfer(entity_id="mug", to_container_id="hero"))
    assert any("already inside" in p for p in problems)


def test_double_transfer_of_same_item_in_one_commit_is_rejected() -> None:
    w = _world()
    with pytest.raises(ApplyError) as exc:
        w.commit(
            "hero",
            [
                Transfer(entity_id="mug", to_container_id="npc"),
                Transfer(entity_id="mug", to_container_id=None, location_id="r",
                         tile=(3, 3)),
            ],
            note="give then drop the same mug",
        )
    assert any("twice in one commit" in p for p in exc.value.problems)


def test_legitimate_transfer_still_works() -> None:
    w = _world()
    w.commit("hero", [Transfer(entity_id="mug", to_container_id="npc")])
    assert w.get("mug").container_id == "npc"


# --------------------------------------------------------------- G-F: dup id


def test_duplicate_create_in_one_commit_is_rejected() -> None:
    w = _world()
    with pytest.raises(ApplyError) as exc:
        w.commit(
            "$system",
            [
                CreateEntity(entity=Entity(id="dup", kind="item", name="A",
                                           location_id="r", tile=(4, 4))),
                CreateEntity(entity=Entity(id="dup", kind="item", name="B",
                                           location_id="r", tile=(5, 5))),
            ],
            note="two things one id",
        )
    assert any("created twice" in p for p in exc.value.problems)


# --------------------------------------------------------------- G-D: display


def test_integral_float_props_render_as_ints() -> None:
    assert fmt_prop_value(14.0) == "14"
    assert fmt_prop_value(14.5) == "14.5"
    assert fmt_prop_value(30) == "30"
    assert fmt_prop_value(True) == "True"


def test_view_shows_whole_coins_without_decimal() -> None:
    w = _world()
    w.commit("hero", [TransferNum(from_id="hero", to_id="npc", key="coins", amount=1)])
    w.commit("hero", [ModifyNum(entity_id="hero", key="coins", delta=-1)])
    status = [l for l in render_actor_view(w, "hero").splitlines()
              if l.startswith("Your status")][0]
    assert "coins=8" in status and "8.0" not in status


# --------------------------------------------------------- G-C / G-B: scheduling


def _engine(world: WorldState) -> GameEngine:
    return GameEngine(world, build_agents(proposer_model=TestModel()), player_id="hero")


def test_arrival_wakes_bystanders() -> None:
    w = _world()
    eng = _engine(w)
    eng.attach_npc(NpcMind("npc", build_decision_agent(TestModel())))
    # consume npc's initial turn slot, park its next wake far out
    eng.scheduler.pop_next()
    eng.scheduler.schedule(w.clock.now + timedelta(minutes=60), "npc")

    newcomer = Entity(id="stranger", kind="character", name="Stranger",
                      location_id="r", tile=(3, 3))
    eng.apply_effects([CreateEntity(entity=newcomer)], note="Stranger arrives.",
                      location_id="r")

    wake_at, key = eng.scheduler.pop_next()
    eng.scheduler.schedule(wake_at, key)
    assert key == "npc" and wake_at == w.clock.now  # pulled forward to now


class _CountingMind(NpcMind):
    """A mind that records how many real turns it took, and re-arms itself
    reactively each turn to simulate a chatty co-located NPC."""

    def __init__(self, npc_id: str) -> None:
        super().__init__(npc_id, build_decision_agent(TestModel()))
        self.turns = 0

    async def take_turn(self, engine: GameEngine) -> int:
        self.turns += 1
        # re-arm immediately, as a reactive re-wake would within one instant
        engine.scheduler.schedule(engine.world.clock.now, self.npc_id)
        return 30


async def test_per_npc_turn_cap_stops_the_flood() -> None:
    w = _world()
    eng = _engine(w)
    mind = _CountingMind("npc")
    eng.npcs["npc"] = mind
    eng.scheduler.schedule(w.clock.now, "npc")

    await eng.catch_up_npcs()
    # Without the per-NPC cap this NPC would take turns until the global
    # max_turns backstop (8); the cap holds it to one per catch-up.
    assert mind.turns == 1


# ------------------------------------------------------------- N1: spawn guard


def test_runtime_character_cannot_spawn_inside_a_container() -> None:
    from engine.gen.spec import EntitySpec, MindSpec
    from engine.gen.validate import validate_new_entity

    w = _world()
    spec = EntitySpec(
        id="prisoner", name="Prisoner", kind="character", container="mug",
        mind=MindSpec(long_term=["I am stuck."], plans=["Wait."]),
    )
    problems = validate_new_entity(spec, w)
    assert any("cannot be placed inside a container" in p for p in problems)
