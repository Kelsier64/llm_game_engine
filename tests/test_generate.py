"""Generator retry-loop tests using deterministic fake models (no API key)."""

from __future__ import annotations

import copy

import pytest
import yaml
from pydantic_ai import Agent
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from engine.core.world import WorldState
from engine.gen.generate import (
    GenerationFailed,
    generate_character,
    generate_scenario,
)
from engine.gen.spec import EntitySpec, ScenarioSpec
from engine.io.scenario import load_scenario


def sequence_model(payloads: list[dict], sink: list[str] | None = None) -> FunctionModel:
    """A FunctionModel that returns the given tool-call payloads in order,
    holding on the last. Optionally records each call's user-prompt text."""
    remaining = list(payloads)

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if sink is not None:
            sink.append(_last_user_text(messages))
        args = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        return ModelResponse(parts=[ToolCallPart(tool_name="final_result", args=args)])

    return FunctionModel(fn)


def _last_user_text(messages: list[ModelMessage]) -> str:
    for message in reversed(messages):
        for part in getattr(message, "parts", []):
            if isinstance(part, UserPromptPart):
                content = part.content
                return content if isinstance(content, str) else str(content)
    return ""


# ------------------------------------------------------------- payload fixtures


def good_scenario() -> dict:
    return {
        "name": "test_world",
        "start_time": "1200-01-01T12:00",
        "locations": [
            {
                "id": "hall",
                "name": "Hall",
                "description": "A hall.",
                "size": [6, 6],
                "blocked": [[3, 3]],
                "landmarks": [{"name": "pillar", "anchor": [3, 3], "description": ""}],
                "exits": [
                    {"name": "north_door", "to": "yard", "position": [5, 5],
                     "arrival": [0, 0]}
                ],
            },
            {
                "id": "yard",
                "name": "Yard",
                "description": "A yard.",
                "size": [5, 5],
                "blocked": [],
                "landmarks": [],
                "exits": [
                    {"name": "south_door", "to": "hall", "position": [0, 0],
                     "arrival": [5, 5]}
                ],
            },
        ],
        "entities": [
            {"id": "hero", "name": "Hero", "kind": "character", "tags": ["player"],
             "location": "hall", "tile": [1, 1], "props": {"hp": 30}},
            {"id": "guard", "name": "Guard", "kind": "character",
             "location": "yard", "tile": [2, 2], "props": {"hp": 30},
             "mind": {"long_term": ["I guard the yard."], "plans": ["Patrol."]}},
        ],
    }


def good_character() -> dict:
    return {
        "id": "newcomer",
        "name": "Newcomer",
        "kind": "character",
        "location": "forest",
        "tile": [5, 5],
        "props": {"hp": 20},
        "mind": {"long_term": ["I just arrived."], "plans": ["Look around."]},
    }


# ------------------------------------------------------------------- scenarios


@pytest.mark.asyncio
async def test_scenario_happy_path() -> None:
    agent = Agent(sequence_model([good_scenario()]), output_type=ScenarioSpec)
    data = await generate_scenario(agent, "a test world")
    assert data["name"] == "test_world"
    assert set(data["locations"]) == {"hall", "yard"}


@pytest.mark.asyncio
async def test_scenario_repair_path() -> None:
    bad = copy.deepcopy(good_scenario())
    bad["entities"][1]["tile"] = [99, 99]  # guard out of bounds
    prompts: list[str] = []
    agent = Agent(
        sequence_model([bad, good_scenario()], sink=prompts), output_type=ScenarioSpec
    )
    data = await generate_scenario(agent, "a test world")
    assert data["name"] == "test_world"
    # The second attempt's prompt carried the validation problem back.
    assert "rejected" in prompts[1].lower()
    assert "guard" in prompts[1]


@pytest.mark.asyncio
async def test_scenario_exhaustion() -> None:
    bad = copy.deepcopy(good_scenario())
    bad["entities"][1]["tile"] = [99, 99]
    agent = Agent(sequence_model([bad]), output_type=ScenarioSpec)
    with pytest.raises(GenerationFailed) as exc:
        await generate_scenario(agent, "a test world", max_attempts=2)
    assert exc.value.problems


@pytest.mark.asyncio
async def test_scenario_round_trips_through_loader(tmp_path) -> None:
    agent = Agent(sequence_model([good_scenario()]), output_type=ScenarioSpec)
    data = await generate_scenario(agent, "a test world")

    path = tmp_path / "generated.yaml"
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    scenario = load_scenario(path)
    assert scenario.player_id == "hero"
    world = WorldState.genesis(scenario.space, scenario.entities, scenario.start_time)
    assert world.get("guard").tile == (2, 2)


# ------------------------------------------------------------------ characters


@pytest.mark.asyncio
async def test_character_happy_path(world) -> None:
    agent = Agent(sequence_model([good_character()]), output_type=EntitySpec)
    spec = await generate_character(agent, "a wandering bard", world, "forest")
    assert spec.id == "newcomer"
    assert spec.kind == "character"


@pytest.mark.asyncio
async def test_character_repair_path(world) -> None:
    bad = copy.deepcopy(good_character())
    bad["tile"] = [1, 1]  # occupied by hero in the fixture
    prompts: list[str] = []
    agent = Agent(
        sequence_model([bad, good_character()], sink=prompts), output_type=EntitySpec
    )
    spec = await generate_character(agent, "a wandering bard", world, "forest")
    assert spec.id == "newcomer"
    assert "occupied" in prompts[1].lower()
