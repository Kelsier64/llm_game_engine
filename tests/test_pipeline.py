"""Pipeline integration tests using deterministic fake models (no API key)."""

from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

from engine.core import Speak, WorldState
from engine.llm.prompts import PROPOSER_INSTRUCTIONS
from engine.llm.schemas import ContestVerdict, PlausibilityVerdict, Proposal
from engine.resolve.pipeline import AgentSet, ResolvePipeline
from engine.resolve.view import render_recent_events


def make_agents(
    proposer_model,
    narration: str = "敘事。",
    allowed: bool = True,
    reason: str = "",
    unbacked: list[str] | None = None,
    unasked: list[str] | None = None,
    contest_outcome: str = "solid",
    contest_note: str = "",
    plausibility_model=None,
) -> AgentSet:
    return AgentSet(
        proposer=Agent(
            proposer_model, output_type=Proposal, instructions=PROPOSER_INSTRUCTIONS
        ),
        narrator=Agent(TestModel(custom_output_text=narration), output_type=str),
        plausibility=Agent(
            plausibility_model
            or TestModel(
                custom_output_args={
                    "allowed": allowed,
                    "reason": reason,
                    "unbacked_claims": unbacked or [],
                    "unasked_effects": unasked or [],
                }
            ),
            output_type=PlausibilityVerdict,
        ),
        contest=Agent(
            TestModel(
                custom_output_args={
                    "outcome": contest_outcome,
                    "note": contest_note,
                    "reason": "",
                }
            ),
            output_type=ContestVerdict,
        ),
    )


def _as_plan(proposal: dict) -> dict:
    """Accept either a full plan ({"steps": [...]}) or a single-action dict
    ({"effects", "summary_note", "duration_minutes"}) and return a plan."""
    if "steps" in proposal:
        return proposal
    return {"steps": [proposal]}


def proposer_stub(*proposals: dict) -> FunctionModel:
    """A FunctionModel that returns the given proposals (plans) in order."""
    calls: list[dict] = [_as_plan(p) for p in proposals]

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        args = calls.pop(0) if len(calls) > 1 else calls[0]
        return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=args)])

    return FunctionModel(fn)


PICKUP = {
    "effects": [{"type": "transfer", "entity_id": "sword", "to_container_id": "hero"}],
    "summary_note": "亞拉岡撿起了鐵劍。",
    "duration_minutes": 1,
}


async def test_pickup_expands_movement(world: WorldState):
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(PICKUP)))
    result = await pipeline.resolve("hero", "撿起鐵劍")

    assert result.ok
    assert result.narration == "敘事。"
    assert world.get("sword").container_id == "hero"
    # hero (1,1) auto-walked to the sword (2,1) before the transfer
    assert world.get("hero").tile == (2, 1)
    effects = result.event.effects
    assert effects[-1].type == "transfer"
    assert all(e.type == "move_to" for e in effects[:-1]) and len(effects) > 1
    assert result.event.location_id == "forest"


async def test_cross_location_movement(world: WorldState):
    proposal = {
        "effects": [
            {"type": "move_to", "entity_id": "hero", "location_id": "castle", "tile": [5, 5]}
        ],
        "summary_note": "亞拉岡穿過城門進入石堡。",
        "duration_minutes": 10,
    }
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(proposal)))
    result = await pipeline.resolve("hero", "走去城堡")

    assert result.ok
    hero = world.get("hero")
    assert hero.location_id == "castle" and hero.tile == (5, 5)
    # the path passed through the exit tile in the forest
    forest_steps = [e for e in result.event.effects if e.location_id == "forest"]
    assert forest_steps[-1].tile == (9, 5)


def test_stage_direction_speak_is_rejected(world: WorldState):
    from engine.resolve.expand import expand_effects

    exp = expand_effects(
        world, "hero", [Speak(entity_id="hero", utterance="（向老獵人點點頭）")]
    )
    assert any("stage direction" in p for p in exp.problems)

    exp = expand_effects(
        world, "hero", [Speak(entity_id="hero", utterance="好。（點點頭）")]
    )
    assert exp.problems == []  # real speech with a gesture attached is fine


def test_dead_actor_cannot_act(world: WorldState):
    from engine.core import SetProp
    from engine.resolve.expand import expand_effects

    world.commit("$system", [SetProp(entity_id="hero", key="dead", value=True)])
    exp = expand_effects(
        world, "hero", [Speak(entity_id="hero", utterance="我還活著嗎？")]
    )
    assert any("is dead" in p for p in exp.problems)


def test_walk_stops_short_of_occupied_tile(world: WorldState):
    # Walking "to" a character ends adjacent to them, never inside their tile.
    from engine.core import CreateEntity, Entity, MoveTo
    from engine.resolve.expand import expand_effects

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id="npc", kind="character", name="老獵人", location_id="forest", tile=(3, 1)
                )
            )
        ],
    )
    exp = expand_effects(
        world, "hero", [MoveTo(entity_id="hero", location_id="forest", tile=(3, 1))]
    )
    assert exp.problems == []
    last = exp.effects[-1]
    assert last.tile != (3, 1)
    assert abs(last.tile[0] - 3) + abs(last.tile[1] - 1) == 1  # adjacent


def test_view_reveals_unlocked_container_contents_hides_locked(world: WorldState):
    from engine.core import CreateEntity, Entity, SetProp
    from engine.resolve.view import render_actor_view

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(id="drawer", kind="prop", name="抽屜", location_id="forest", tile=(2, 2))
            ),
            CreateEntity(entity=Entity(id="coin", kind="item", name="金幣", container_id="drawer")),
            CreateEntity(
                entity=Entity(
                    id="safe", kind="prop", name="保險箱", location_id="forest", tile=(3, 3),
                    props={"locked": True},
                )
            ),
            CreateEntity(entity=Entity(id="gem", kind="item", name="寶石", container_id="safe")),
        ],
    )
    view = render_actor_view(world, "hero")
    assert "contains 金幣" in view          # unlocked drawer reveals its contents
    assert "locked" in view                 # the safe is flagged locked
    assert "寶石" not in view             # locked safe hides its contents


def test_view_does_not_reveal_character_inventory(world: WorldState):
    # You can't see into another character's pockets just by looking at them.
    from engine.core import CreateEntity, Entity
    from engine.resolve.view import render_actor_view

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(id="thief", kind="character", name="扒手", location_id="forest", tile=(2, 2))
            ),
            CreateEntity(entity=Entity(id="loot", kind="item", name="偷來的懷錶", container_id="thief")),
        ],
    )
    view = render_actor_view(world, "hero")
    assert "扒手" in view          # you see the character
    assert "懷錶" not in view      # but not what's in their pockets


async def test_take_item_from_drawer(world: WorldState):
    from engine.core import CreateEntity, Entity

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(id="drawer", kind="prop", name="抽屜", location_id="forest", tile=(5, 5))
            ),
            CreateEntity(entity=Entity(id="coin", kind="item", name="金幣", container_id="drawer")),
        ],
    )
    take = {
        "effects": [{"type": "transfer", "entity_id": "coin", "to_container_id": "hero"}],
        "summary_note": "亞拉岡從抽屜取出金幣。",
        "duration_minutes": 1,
    }
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(take)))
    result = await pipeline.resolve("hero", "拿走抽屜裡的金幣")

    assert result.ok
    assert world.get("coin").container_id == "hero"
    # the hero actually walked to the drawer at (5,5) before reaching in
    assert world.get("hero").tile == (5, 5) or any(
        e.type == "move_to" for e in result.event.effects
    )


async def test_take_from_locked_container_is_rejected(world: WorldState):
    from engine.core import CreateEntity, Entity

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id="safe", kind="prop", name="保險箱", location_id="forest", tile=(5, 5),
                    props={"locked": True},
                )
            ),
            CreateEntity(entity=Entity(id="gem", kind="item", name="寶石", container_id="safe")),
        ],
    )
    take = {
        "effects": [{"type": "transfer", "entity_id": "gem", "to_container_id": "hero"}],
        "summary_note": "亞拉岡取出寶石。",
        "duration_minutes": 1,
    }
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(take)))
    result = await pipeline.resolve("hero", "拿寶石")

    assert not result.ok
    assert any("is locked" in p for p in result.problems)


def test_custom_on_absent_character_is_rejected(world: WorldState):
    # Shoving a barkeep who stayed in another room can't commit — a custom
    # act only reaches entities that are actually present.
    from engine.core import Custom, CreateEntity, Entity
    from engine.resolve.expand import expand_effects

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id="npc", kind="character", name="酒保", location_id="castle", tile=(3, 3)
                )
            )
        ],
    )
    exp = expand_effects(
        world,
        "hero",
        [Custom(description="亞拉岡推開酒保。", entity_ids=["hero", "npc"])],
    )
    assert any("is not here" in p for p in exp.problems)
    assert exp.effects == []


def test_custom_on_present_character_passes(world: WorldState):
    from engine.core import Custom, CreateEntity, Entity
    from engine.resolve.expand import expand_effects

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id="npc", kind="character", name="酒保", location_id="forest", tile=(2, 2)
                )
            )
        ],
    )
    exp = expand_effects(
        world,
        "hero",
        [Custom(description="亞拉岡拍拍酒保的肩。", entity_ids=["hero", "npc"])],
    )
    assert exp.problems == []
    assert len(exp.effects) == 1


def test_speak_to_target_in_another_location_is_rejected(world: WorldState):
    # The hunter walked into the castle; greeting him from the forest must be
    # rejected (with a reason that surfaces his absence), not silently succeed.
    from engine.core import CreateEntity, Entity
    from engine.resolve.expand import expand_effects

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id="npc", kind="character", name="老獵人", location_id="castle", tile=(3, 4)
                )
            )
        ],
    )
    exp = expand_effects(
        world, "hero", [Speak(entity_id="hero", utterance="你好。", target_id="npc")]
    )
    assert any("is not here" in p for p in exp.problems)


def test_speak_to_co_located_target_passes(world: WorldState):
    from engine.core import CreateEntity, Entity
    from engine.resolve.expand import expand_effects

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id="npc", kind="character", name="老獵人", location_id="forest", tile=(2, 2)
                )
            )
        ],
    )
    exp = expand_effects(
        world, "hero", [Speak(entity_id="hero", utterance="你好。", target_id="npc")]
    )
    assert exp.problems == []
    assert exp.effects[-1].target_id == "npc"


def test_speak_to_dead_target_is_rejected(world: WorldState):
    from engine.core import CreateEntity, Entity, SetProp
    from engine.resolve.expand import expand_effects

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id="npc", kind="character", name="老獵人", location_id="forest", tile=(2, 2)
                )
            )
        ],
    )
    world.commit("$system", [SetProp(entity_id="npc", key="dead", value=True)])
    exp = expand_effects(
        world, "hero", [Speak(entity_id="hero", utterance="老人家？", target_id="npc")]
    )
    assert any("is dead" in p for p in exp.problems)


def test_speak_to_absent_target_drops_dangling_id(world: WorldState):
    from engine.resolve.expand import expand_effects

    exp = expand_effects(
        world,
        "hero",
        [Speak(entity_id="hero", utterance="陛下，我來報告。", target_id="king")],
    )
    assert exp.problems == []
    speak = exp.effects[-1]
    assert speak.type == "speak"
    assert speak.target_id is None  # phantom target dropped, words kept


def test_render_recent_events(world: WorldState):
    world.commit(
        "hero",
        [Speak(entity_id="hero", utterance="有人嗎？")],
        note="亞拉岡喊了一聲。",
        location_id="forest",
    )
    text = render_recent_events(world, "hero")
    assert "喊了一聲" in text
    assert 'Aragorn (you) said: "有人嗎？"' in text


async def test_proposer_prompt_includes_recent_events(world: WorldState):
    world.commit(
        "hero",
        [Speak(entity_id="hero", utterance="有人嗎？")],
        note="亞拉岡喊了一聲。",
        location_id="forest",
    )
    prompts_seen: list[str] = []

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompts_seen.append(str(messages[-1].parts[-1].content))
        return ModelResponse(
            parts=[ToolCallPart(tool_name="final_result", args=_as_plan(PICKUP))]
        )

    pipeline = ResolvePipeline(world, make_agents(FunctionModel(fn)))
    result = await pipeline.resolve("hero", "撿起鐵劍")

    assert result.ok
    assert "[Recent events]" in prompts_seen[0]
    assert "有人嗎" in prompts_seen[0]


async def test_multi_step_plan_commits_each_step(world: WorldState):
    plan = {
        "steps": [
            {
                "effects": [
                    {"type": "transfer", "entity_id": "sword", "to_container_id": "hero"}
                ],
                "summary_note": "亞拉岡撿起了鐵劍。",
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
                "summary_note": "亞拉岡走進石堡。",
                "duration_minutes": 10,
            },
            {
                "effects": [
                    {
                        "type": "transfer",
                        "entity_id": "sword",
                        "to_container_id": None,
                        "location_id": "castle",
                        "tile": [5, 5],
                    }
                ],
                "summary_note": "亞拉岡把鐵劍放在地上。",
                "duration_minutes": 1,
            },
        ]
    }
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(plan)))
    result = await pipeline.resolve("hero", "撿起鐵劍，走到石堡，把劍放下")

    assert result.ok
    assert len(result.events) == 3  # one event per step
    assert result.duration_minutes == 12  # durations summed
    sword = world.get("sword")
    assert sword.container_id is None  # picked up then dropped again
    assert sword.location_id == "castle" and sword.tile == (5, 5)
    assert world.get("hero").location_id == "castle"


async def test_multi_step_plan_is_atomic(world: WorldState):
    # Step 1 is fine; step 2 references a nonexistent entity → whole plan fails
    # and nothing is committed.
    plan = {
        "steps": [
            {
                "effects": [
                    {"type": "transfer", "entity_id": "sword", "to_container_id": "hero"}
                ],
                "summary_note": "亞拉岡撿起了鐵劍。",
                "duration_minutes": 1,
            },
            {
                "effects": [
                    {"type": "transfer", "entity_id": "ghost", "to_container_id": "hero"}
                ],
                "summary_note": "亞拉岡撿起了幽靈。",
                "duration_minutes": 1,
            },
        ]
    }
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(plan)))
    before = len(world.log.events)
    result = await pipeline.resolve("hero", "撿劍再撿幽靈")

    assert not result.ok
    assert len(world.log.events) == before  # first step rolled back with the plan
    assert world.get("sword").container_id is None  # never actually picked up


async def test_malformed_proposal_fails_gracefully(world: WorldState):
    # The model emits an effect under the wrong shape (the discriminator tag
    # used as a key) — a real failure mode. It must not crash the engine.
    malformed = {
        "steps": [
            {
                "effects": [{"move_to": {"location_id": "forest", "tile": [5, 5]}}],
                "summary_note": "壞掉的提案。",
                "duration_minutes": 1,
            }
        ]
    }

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(
            parts=[ToolCallPart(tool_name="final_result", args=malformed)]
        )

    pipeline = ResolvePipeline(world, make_agents(FunctionModel(fn)))
    result = await pipeline.resolve("hero", "走到某處")  # must not raise

    assert not result.ok
    assert len(world.log.events) == 1  # nothing committed beyond genesis


async def test_retry_after_rejection(world: WorldState):
    bad = {
        "effects": [
            {"type": "transfer", "entity_id": "ghost_sword", "to_container_id": "hero"}
        ],
        "summary_note": "亞拉岡撿起了幽靈劍。",
        "duration_minutes": 0,
    }
    prompts_seen: list[str] = []

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompts_seen.append(str(messages[-1]))
        args = bad if len(prompts_seen) == 1 else PICKUP
        return ModelResponse(
            parts=[ToolCallPart(tool_name="final_result", args=_as_plan(args))]
        )

    pipeline = ResolvePipeline(world, make_agents(FunctionModel(fn)))
    result = await pipeline.resolve("hero", "撿起劍")

    assert result.ok
    assert len(prompts_seen) == 2
    assert "rejected" in prompts_seen[1]  # rejection feedback reached the proposer
    assert world.get("sword").container_id == "hero"


async def test_custom_rejected_by_plausibility(world: WorldState):
    proposal = {
        "effects": [
            {"type": "custom", "description": "亞拉岡瞬間學會了飛行", "entity_ids": ["hero"]}
        ],
        "summary_note": "亞拉岡飛了起來。",
        "duration_minutes": 0,
    }
    agents = make_agents(
        proposer_stub(proposal), allowed=False, reason="沒有任何依據能讓人瞬間飛行"
    )
    pipeline = ResolvePipeline(world, agents)
    result = await pipeline.resolve("hero", "我要飛起來")

    assert not result.ok
    assert any("plausibility" in p for p in result.problems)
    assert len(world.log.events) == 1  # nothing was committed


def _spawn_defender(world: WorldState, props: dict | None = None) -> None:
    from engine.core import CreateEntity, Entity

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id="npc",
                    kind="character",
                    name="老獵人",
                    location_id="forest",
                    tile=(3, 7),
                    props=props or {"hp": 10},
                )
            )
        ],
    )


CONTEST_ATTACK = {
    "effects": [
        {
            "type": "custom",
            "description": "亞拉岡揮劍砍向老獵人。",
            "entity_ids": ["hero", "npc"],
        },
        {"type": "modify_num", "entity_id": "npc", "key": "hp", "delta": -8, "minimum": 0},
    ],
    "summary_note": "亞拉岡朝老獵人揮劍。",
    "duration_minutes": 1,
}


async def test_contest_grazed_halves_damage_and_rewrites_note(world: WorldState):
    _spawn_defender(world)
    agents = make_agents(
        proposer_stub(CONTEST_ATTACK),
        contest_outcome="grazed",
        contest_note="The hunter twists aside; the blade only grazes his shoulder.",
    )
    result = await ResolvePipeline(world, agents).resolve("hero", "砍他")

    assert result.ok
    assert world.get("npc").props["hp"] == 6.0  # -8 halved to -4
    assert "grazes" in result.event.note  # referee note replaced the step note


async def test_contest_solid_lands_full_damage(world: WorldState):
    _spawn_defender(world)  # hp 10
    agents = make_agents(proposer_stub(CONTEST_ATTACK), contest_outcome="solid")
    result = await ResolvePipeline(world, agents).resolve("hero", "砍他")

    assert result.ok
    assert world.get("npc").props["hp"] == 2.0  # full -8 lands on "solid"


async def test_contest_avoided_strips_the_toll_but_keeps_the_attempt(
    world: WorldState,
):
    _spawn_defender(world)
    agents = make_agents(
        proposer_stub(CONTEST_ATTACK),
        contest_outcome="avoided",
        contest_note="The hunter leaps back and the swing cuts only air.",
    )
    result = await ResolvePipeline(world, agents).resolve("hero", "砍他")

    assert result.ok  # the attempt is still a committed event
    assert world.get("npc").props["hp"] == 10  # untouched
    assert all(e.type != "modify_num" for e in result.event.effects)
    assert any(e.type == "custom" for e in result.event.effects)
    assert "cuts only air" in result.event.note


async def test_bound_defender_gets_no_contest(world: WorldState):
    # A helpless target can't dodge: the referee is never consulted (the stub
    # would rule "avoided" if it were) and the blow lands in full.
    _spawn_defender(world, props={"hp": 10, "bound": True})
    agents = make_agents(proposer_stub(CONTEST_ATTACK), contest_outcome="avoided")
    result = await ResolvePipeline(world, agents).resolve("hero", "砍他")

    assert result.ok
    assert world.get("npc").props["hp"] == 2.0  # full -8


async def test_friendly_effects_are_not_contested(world: WorldState):
    # Positive deltas aren't a contest: the "avoided" stub would strip them
    # if the referee were consulted.
    _spawn_defender(world)
    heal = {
        "effects": [
            {"type": "modify_num", "entity_id": "npc", "key": "hp", "delta": 5}
        ],
        "summary_note": "亞拉岡替老獵人包紮。",
        "duration_minutes": 5,
    }
    agents = make_agents(proposer_stub(heal), contest_outcome="avoided")
    result = await ResolvePipeline(world, agents).resolve("hero", "幫他包紮")

    assert result.ok
    assert world.get("npc").props["hp"] == 15


async def test_speaking_with_anothers_voice_is_rejected(world: WorldState):
    # An actor's plan may not commit a speak under someone else's entity_id —
    # otherwise an NPC could put words in the player's mouth (real playtest
    # finding: the room then perceives the player saying things they never said).
    _spawn_defender(world)
    ventriloquism = {
        "effects": [
            {
                "type": "speak",
                "entity_id": "npc",
                "utterance": "我認輸了。",
                "target_id": "hero",
            }
        ],
        "summary_note": "老獵人認輸。",
        "duration_minutes": 0,
    }
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(ventriloquism)))
    result = await pipeline.resolve("hero", "逼他認輸")

    assert not result.ok
    assert any("cannot script" in p for p in result.problems)


async def test_looting_a_corpse_is_allowed(world: WorldState):
    # The consent guard is for the living: a corpse admits objective handling
    # (searching, taking) like any inanimate container.
    from engine.core import CreateEntity, Entity, Transfer

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id="npc",
                    kind="character",
                    name="老獵人",
                    location_id="forest",
                    tile=(3, 7),
                    props={"dead": True},
                )
            )
        ],
    )
    world.commit("$system", [Transfer(entity_id="sword", to_container_id="npc")])
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(PICKUP)))
    result = await pipeline.resolve("hero", "搜刮屍體，拿走鐵劍")

    assert result.ok
    assert world.get("sword").container_id == "hero"


async def test_immobilized_actor_cannot_move_or_take(world: WorldState):
    from engine.core import SetProp

    world.commit(
        "$system", [SetProp(entity_id="hero", key="immobilized", value=True)]
    )
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(PICKUP)))
    result = await pipeline.resolve("hero", "撿起鐵劍")

    assert not result.ok
    assert any("bound" in p for p in result.problems)
    assert world.get("sword").container_id is None


async def test_immobilized_actor_can_still_speak(world: WorldState):
    from engine.core import SetProp

    world.commit("$system", [SetProp(entity_id="hero", key="bound", value=True)])
    shout = {
        "effects": [{"type": "speak", "entity_id": "hero", "utterance": "救命！"}],
        "summary_note": "亞拉岡大喊救命。",
        "duration_minutes": 0,
    }
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(shout)))
    result = await pipeline.resolve("hero", "大喊救命")

    assert result.ok


async def test_ghost_claim_rejected_by_audit(world: WorldState):
    # A Custom that *claims* the sword was taken, with no transfer to back it
    # — the exact "ghost success" shape from the manor playtest.
    ghost = {
        "effects": [
            {
                "type": "custom",
                "description": "亞拉岡拿走了鐵劍。",
                "entity_ids": ["hero", "sword"],
            }
        ],
        "summary_note": "Aragorn took the iron sword.",
        "duration_minutes": 1,
    }
    agents = make_agents(
        proposer_stub(ghost), unbacked=["taking the iron sword has no transfer effect"]
    )
    pipeline = ResolvePipeline(world, agents)
    result = await pipeline.resolve("hero", "拿走鐵劍")

    assert not result.ok
    assert any("claims outcomes" in p for p in result.problems)
    assert world.get("sword").container_id is None  # sword never moved
    assert len(world.log.events) == 1  # nothing was committed


async def test_audit_rejection_feeds_back_and_corrected_retry_commits(
    world: WorldState,
):
    ghost = {
        "effects": [
            {
                "type": "custom",
                "description": "亞拉岡拿走了鐵劍。",
                "entity_ids": ["hero", "sword"],
            }
        ],
        "summary_note": "Aragorn took the iron sword.",
        "duration_minutes": 1,
    }
    # Retry proposes a real transfer (no Custom → audit not consulted).
    agents = make_agents(
        proposer_stub(ghost, PICKUP),
        unbacked=["taking the iron sword has no transfer effect"],
    )
    pipeline = ResolvePipeline(world, agents)
    result = await pipeline.resolve("hero", "拿走鐵劍")

    assert result.ok
    assert world.get("sword").container_id == "hero"


async def test_taking_held_item_is_rejected(world: WorldState):
    # give the sword to a holder first
    from engine.core import CreateEntity, Entity, Transfer

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(
                    id="npc", kind="character", name="老獵人", location_id="forest", tile=(3, 7)
                )
            )
        ],
    )
    world.commit("$system", [Transfer(entity_id="sword", to_container_id="npc")])
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(PICKUP)))
    result = await pipeline.resolve("hero", "撿起鐵劍")

    assert not result.ok
    assert any("is held by" in p for p in result.problems)


# --------------------------------------------------------- magnitude cap (工事一)


def test_hostile_magnitude_over_full_bar_is_rejected(world: WorldState):
    # A -999 blow on a 10-hp target is rejected outright: the proposer doesn't
    # get to dictate an overwhelming number. A sane toll passes the guard.
    from engine.core import ModifyNum
    from engine.resolve.expand import expand_effects

    _spawn_defender(world, props={"hp": 10})
    over = expand_effects(
        world, "hero", [ModifyNum(entity_id="npc", key="hp", delta=-999, minimum=0)]
    )
    assert any("single blow cannot take more" in p for p in over.problems)

    ok = expand_effects(
        world, "hero", [ModifyNum(entity_id="npc", key="hp", delta=-8, minimum=0)]
    )
    assert ok.problems == []  # a plausible toll is left for the referee to scale


def test_hostile_magnitude_uses_hp_max_not_current(world: WorldState):
    # A wounded target (hp 3, hp_max 35): a heavy but plausible blow is capped
    # by the FULL bar, not the sliver of health left.
    from engine.core import ModifyNum
    from engine.resolve.expand import expand_effects

    _spawn_defender(world, props={"hp": 3, "hp_max": 35})
    ok = expand_effects(
        world, "hero", [ModifyNum(entity_id="npc", key="hp", delta=-20, minimum=0)]
    )
    assert ok.problems == []
    over = expand_effects(
        world, "hero", [ModifyNum(entity_id="npc", key="hp", delta=-40, minimum=0)]
    )
    assert any("single blow cannot take more" in p for p in over.problems)


async def test_magnitude_cap_protects_a_helpless_target(world: WorldState):
    # The contest referee is skipped for a bound target — so without the guard,
    # a -999 blow would land in full. The cap runs first and rejects it.
    big_attack = {
        "effects": [
            {
                "type": "custom",
                "description": "亞拉岡對綁住的獵人猛砍。",
                "entity_ids": ["hero", "npc"],
            },
            {"type": "modify_num", "entity_id": "npc", "key": "hp", "delta": -999, "minimum": 0},
        ],
        "summary_note": "亞拉岡朝綁住的獵人揮出致命一擊。",
        "duration_minutes": 1,
    }
    _spawn_defender(world, props={"hp": 10, "bound": True})
    pipeline = ResolvePipeline(world, make_agents(proposer_stub(big_attack)))
    result = await pipeline.resolve("hero", "一擊斃了他")

    assert not result.ok
    assert any("single blow cannot take more" in p for p in result.problems)
    assert world.get("npc").props["hp"] == 10  # untouched


# ------------------------------------------- scenario-declared prop classes (地基)


def test_scenario_declared_currency_cannot_be_minted(space, start_time):
    from engine.core import Entity, ModifyNum, PropClasses, WorldState
    from engine.resolve.expand import expand_effects

    hero = Entity(
        id="hero", kind="character", name="Aragorn",
        location_id="forest", tile=(1, 1), props={"shards": 5},
    )
    mint = [ModifyNum(entity_id="hero", key="shards", delta=50)]

    # Declared as currency → conserved: a bare positive modify_num is rejected.
    declared = WorldState.genesis(
        space, [hero], start_time, PropClasses.defaults().extend(currency=["shards"])
    )
    exp = expand_effects(declared, "hero", mint)
    assert any("cannot increase out of nowhere" in p for p in exp.problems)

    # Undeclared in a default world → just an ordinary numeric prop, allowed.
    plain = WorldState.genesis(space, [hero.model_copy(deep=True)], start_time)
    assert expand_effects(plain, "hero", mint).problems == []


def test_hostile_magnitude_split_across_effects_is_capped(world: WorldState):
    # The per-effect cap can't see siblings; two -20 on a 35-hp target sum to
    # -40 and must be rejected by the cross-effect batch check.
    from engine.core import ModifyNum
    from engine.resolve.expand import expand_effects

    _spawn_defender(world, props={"hp": 35, "hp_max": 35})
    split = expand_effects(
        world,
        "hero",
        [
            ModifyNum(entity_id="npc", key="hp", delta=-20, minimum=0),
            ModifyNum(entity_id="npc", key="hp", delta=-20, minimum=0),
        ],
    )
    assert any("combined change" in p for p in split.problems)

    # A combined toll within the bar is fine.
    ok = expand_effects(
        world,
        "hero",
        [
            ModifyNum(entity_id="npc", key="hp", delta=-6, minimum=0),
            ModifyNum(entity_id="npc", key="hp", delta=-6, minimum=0),
        ],
    )
    assert ok.problems == []


def test_declared_capped_stat_is_magnitude_capped(space, start_time):
    # A scenario-declared capped stat (sanity->sanity_max) gets the same
    # single-blow ceiling as the built-in hp.
    from engine.core import Entity, ModifyNum, PropClasses, WorldState
    from engine.resolve.expand import expand_effects

    hero = Entity(
        id="hero", kind="character", name="Aragorn",
        location_id="forest", tile=(1, 1), props={"hp": 30, "hp_max": 30},
    )
    npc = Entity(
        id="npc", kind="character", name="Seer",
        location_id="forest", tile=(3, 7), props={"sanity": 12, "sanity_max": 40},
    )
    pc = PropClasses.defaults().extend(capped={"sanity": "sanity_max"})
    w = WorldState.genesis(space, [hero, npc], start_time, pc)

    over = expand_effects(
        w, "hero", [ModifyNum(entity_id="npc", key="sanity", delta=-50)]
    )
    assert any("ceiling" in p for p in over.problems)  # 50 > sanity_max 40
    ok = expand_effects(
        w, "hero", [ModifyNum(entity_id="npc", key="sanity", delta=-30)]
    )
    assert ok.problems == []  # 30 <= 40, capped by sanity_max not current 12


# ------------------------------------------ restraint through the contest (工事二)


RESTRAIN_ATTEMPT = {
    "effects": [
        {
            "type": "custom",
            "description": "亞拉岡撲上去要壓制老獵人。",
            "entity_ids": ["hero", "npc"],
        },
        {"type": "set_prop", "entity_id": "npc", "key": "immobilized", "value": True},
    ],
    "summary_note": "亞拉岡試圖壓制老獵人。",
    "duration_minutes": 1,
}


async def test_contest_solid_holds_the_restraint(world: WorldState):
    _spawn_defender(world)  # living, unrestrained → the referee is consulted
    agents = make_agents(proposer_stub(RESTRAIN_ATTEMPT), contest_outcome="solid")
    result = await ResolvePipeline(world, agents).resolve("hero", "壓制他")

    assert result.ok
    assert world.get("npc").props.get("immobilized") is True  # hold took


async def test_contest_grazed_drops_the_restraint(world: WorldState):
    _spawn_defender(world)
    agents = make_agents(proposer_stub(RESTRAIN_ATTEMPT), contest_outcome="grazed")
    result = await ResolvePipeline(world, agents).resolve("hero", "壓制他")

    assert result.ok
    assert not world.get("npc").props.get("immobilized")  # hold slipped
    assert any(e.type == "custom" for e in result.event.effects)  # attempt still logged


async def test_contest_avoided_drops_the_restraint(world: WorldState):
    _spawn_defender(world)
    agents = make_agents(proposer_stub(RESTRAIN_ATTEMPT), contest_outcome="avoided")
    result = await ResolvePipeline(world, agents).resolve("hero", "壓制他")

    assert result.ok
    assert not world.get("npc").props.get("immobilized")


def test_contest_multiplier_map_covers_every_verdict_tier():
    # A contract test: every ContestVerdict.outcome literal must have a
    # multiplier, so renaming/adding a tier without updating the engine map
    # fails here instead of silently dealing full damage via .get(..., 1.0).
    from typing import get_args

    from engine.llm.schemas import ContestVerdict
    from engine.resolve.pipeline import _CONTEST_MULTIPLIER, _RESTRAINT_HOLDS

    tiers = set(get_args(ContestVerdict.model_fields["outcome"].annotation))
    assert tiers == set(_CONTEST_MULTIPLIER)
    assert _RESTRAINT_HOLDS <= set(_CONTEST_MULTIPLIER)


# ------------------------------------- intent fidelity: the effects must match
# what the character actually asked for. The review is the only layer that sees
# the intent, the note and the effects together — everything below it judges one
# effect against world state and cannot notice they are about different things.


def plausibility_recorder(prompts: list[str], **verdict) -> FunctionModel:
    """A plausibility model that records the prompts it was given."""

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        for message in messages:
            for part in message.parts:
                content = getattr(part, "content", None)
                if isinstance(content, str):
                    prompts.append(content)
        args = {
            "allowed": True,
            "reason": "",
            "unbacked_claims": [],
            "unasked_effects": [],
        }
        args.update(verdict)
        return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=args)])

    return FunctionModel(fn)


def _give_hero_a_purse_and_a_mug(world: WorldState) -> None:
    from engine.core import CreateEntity, Entity

    world.commit(
        "$system",
        [
            CreateEntity(
                entity=Entity(id="purse", kind="item", name="錢包", container_id="hero")
            ),
            CreateEntity(
                entity=Entity(id="mug", kind="item", name="麥酒", container_id="hero")
            ),
        ],
    )


DRINK_BUT_DESTROY_THE_PURSE = {
    "effects": [{"type": "destroy", "entity_id": "purse"}],
    "summary_note": "亞拉岡喝了一口他的麥酒。",
    "duration_minutes": 1,
}


async def test_review_prompt_carries_the_original_intent(world: WorldState):
    _give_hero_a_purse_and_a_mug(world)
    prompts: list[str] = []
    agents = make_agents(
        proposer_stub(DRINK_BUT_DESTROY_THE_PURSE),
        plausibility_model=plausibility_recorder(prompts),
    )
    await ResolvePipeline(world, agents).resolve("hero", "drink from my mug of ale")

    assert prompts, "a destroy must reach the reviewer"
    assert any("drink from my mug of ale" in p for p in prompts)


async def test_unasked_effects_reject_the_whole_plan(world: WorldState):
    # The live bug: intent "drink from my mug of ale" committing
    # destroy(purse) with a note about the ale — the purse was the player's to
    # destroy, so ownership never objected, and the log lied about it.
    _give_hero_a_purse_and_a_mug(world)
    agents = make_agents(
        proposer_stub(DRINK_BUT_DESTROY_THE_PURSE),
        unasked=["the purse is destroyed but the intent was about the mug of ale"],
    )
    result = await ResolvePipeline(world, agents).resolve(
        "hero", "drink from my mug of ale"
    )

    assert not result.ok
    assert any("nobody asked for" in p for p in result.problems)
    assert "purse" in world.entities  # nothing committed


async def test_destroying_a_held_item_still_commits_when_the_review_agrees(
    world: WorldState,
):
    # The guard now flags every destroy, but a consumable the intent really did
    # consume must still go through — reviewing is not forbidding.
    _give_hero_a_purse_and_a_mug(world)
    proposal = {
        "effects": [{"type": "destroy", "entity_id": "mug"}],
        "summary_note": "亞拉岡喝光了他的麥酒。",
        "duration_minutes": 1,
    }
    agents = make_agents(proposer_stub(proposal))
    result = await ResolvePipeline(world, agents).resolve("hero", "drain my ale")

    assert result.ok
    assert "mug" not in world.entities


async def test_narrate_false_skips_the_narrator(world: WorldState):
    # NPC turns read only problems/duration; narrating for them buys a string
    # and throws it away.
    narrator_calls: list[str] = []

    def narrator_fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        narrator_calls.append("called")
        return ModelResponse(parts=[TextPart(content="敘事。")])

    agents = make_agents(proposer_stub(PICKUP))
    agents.narrator = Agent(FunctionModel(narrator_fn), output_type=str)

    result = await ResolvePipeline(world, agents).resolve("hero", "撿劍", narrate=False)

    assert result.ok
    assert result.narration == ""
    assert narrator_calls == []
    assert world.get("sword").container_id == "hero"  # the action still happened
