"""Pipeline integration tests using deterministic fake models (no API key)."""

from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

from engine.core import WorldState
from engine.llm.prompts import PROPOSER_INSTRUCTIONS
from engine.llm.schemas import PlausibilityVerdict, Proposal
from engine.resolve.pipeline import AgentSet, ResolvePipeline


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


def proposer_stub(*proposals: dict) -> FunctionModel:
    """A FunctionModel that returns the given proposals in order."""
    calls: list[dict] = list(proposals)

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
        return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=args)])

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
