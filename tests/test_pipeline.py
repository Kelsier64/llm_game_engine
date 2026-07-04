"""Pipeline integration tests using deterministic fake models (no API key)."""

from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

from engine.core import Speak, WorldState
from engine.llm.prompts import PROPOSER_INSTRUCTIONS
from engine.llm.schemas import PlausibilityVerdict, Proposal
from engine.resolve.pipeline import AgentSet, ResolvePipeline
from engine.resolve.view import render_recent_events


def make_agents(
    proposer_model, narration: str = "敘事。", allowed: bool = True, reason: str = ""
) -> AgentSet:
    return AgentSet(
        proposer=Agent(
            proposer_model, output_type=Proposal, instructions=PROPOSER_INSTRUCTIONS
        ),
        narrator=Agent(TestModel(custom_output_text=narration), output_type=str),
        plausibility=Agent(
            TestModel(custom_output_args={"allowed": allowed, "reason": reason}),
            output_type=PlausibilityVerdict,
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
    assert any("舞台指示" in p for p in exp.problems)

    exp = expand_effects(
        world, "hero", [Speak(entity_id="hero", utterance="好。（點點頭）")]
    )
    assert exp.problems == []  # real speech with a gesture attached is fine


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
    assert "Aragorn（你）說:「有人嗎？」" in text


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
    assert "【最近發生的事】" in prompts_seen[0]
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
    assert "駁回" in prompts_seen[1]  # rejection feedback reached the proposer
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
    assert any("審查" in p for p in result.problems)
    assert len(world.log.events) == 1  # nothing was committed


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
    assert any("持有" in p for p in result.problems)
