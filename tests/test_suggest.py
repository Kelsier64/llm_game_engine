"""Action-suggestion tests using deterministic fake models (no API key)."""

import pytest
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

from engine.agents.suggest import ActionSuggester
from engine.api import GameEngine
from engine.core.world import WorldState
from engine.io.cli import resolve_pick
from engine.llm.schemas import ActionSuggestions

from .test_pipeline import make_agents, proposer_stub


def _suggester(options: list[str]) -> ActionSuggester:
    agent = Agent(
        TestModel(custom_output_args={"options": options}),
        output_type=ActionSuggestions,
    )
    return ActionSuggester(agent)


async def test_suggest_returns_options(world: WorldState):
    suggester = _suggester(["pick up the iron sword", "walk to the castle"])
    assert await suggester.suggest(world, "hero") == [
        "pick up the iron sword",
        "walk to the castle",
    ]


async def test_suggest_strips_and_drops_blanks(world: WorldState):
    suggester = _suggester(["  look around  ", "   ", "search the well"])
    assert await suggester.suggest(world, "hero") == [
        "look around",
        "search the well",
    ]


async def test_suggest_failure_returns_empty(world: WorldState):
    def boom(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise RuntimeError("model unavailable")

    suggester = ActionSuggester(
        Agent(FunctionModel(boom), output_type=ActionSuggestions)
    )
    assert await suggester.suggest(world, "hero") == []


async def test_engine_without_suggester_returns_empty(world: WorldState):
    engine = GameEngine(world, make_agents(proposer_stub({})), player_id="hero")
    assert await engine.suggest_actions("hero") == []


async def test_engine_suggest_actions_delegates(world: WorldState):
    engine = GameEngine(world, make_agents(proposer_stub({})), player_id="hero")
    engine.attach_suggester(_suggester(["draw the sword", "wait and watch"]))
    assert await engine.suggest_actions("hero") == [
        "draw the sword",
        "wait and watch",
    ]


@pytest.mark.parametrize(
    "text,suggestions,expected",
    [
        ("1", ["a", "b", "c"], "a"),
        ("3", ["a", "b", "c"], "c"),
        ("4", ["a", "b", "c"], None),
        ("0", ["a", "b", "c"], None),
        ("10", ["a", "b", "c"], None),
        ("1", [], None),
        ("attack the guard", ["a", "b", "c"], None),
    ],
)
def test_resolve_pick(text, suggestions, expected):
    assert resolve_pick(text, suggestions) == expected
