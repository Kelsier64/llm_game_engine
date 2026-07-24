"""The generate → validate → retry loop, shared by the scenario and character
generators.

An LLM proposes a spec; the offline validator adjudicates it; any problems are
fed back into the next attempt verbatim. This mirrors the action pipeline's
retry loop (resolve/pipeline.py) — the model never writes content the engine
hasn't checked.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TypeVar

from pydantic import ValidationError
from pydantic_ai import Agent
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models import Model

from engine.core.world import WorldState
from engine.gen.spec import EntitySpec, ScenarioSpec, spec_to_data
from engine.gen.validate import validate_new_entity, validate_scenario
from engine.llm.prompts import (
    CHARACTER_DESIGNER_INSTRUCTIONS,
    SCENARIO_DESIGNER_INSTRUCTIONS,
)

T = TypeVar("T")

ProgressFn = Callable[[int, list[str]], None]


class GenerationFailed(Exception):
    """The generator could not produce valid output within the attempt budget."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems) or "generation failed")
        self.problems = problems


def build_scenario_agent(model: Model) -> Agent[None, ScenarioSpec]:
    return Agent(
        model,
        output_type=ScenarioSpec,
        instructions=SCENARIO_DESIGNER_INSTRUCTIONS,
        retries=3,
    )


def build_character_agent(model: Model) -> Agent[None, EntitySpec]:
    return Agent(
        model,
        output_type=EntitySpec,
        instructions=CHARACTER_DESIGNER_INSTRUCTIONS,
        retries=3,
    )


async def _run_generation(
    agent: Agent[None, T],
    base_prompt: str,
    validate: Callable[[T], list[str]],
    max_attempts: int,
    on_progress: ProgressFn | None = None,
) -> T:
    """Generate, validate offline, and re-prompt with the problems until valid.

    `validate` returns an empty list when the output is acceptable. Malformed
    output (schema violations pydantic-ai's own retries couldn't fix) is turned
    into a re-promptable problem rather than crashing, exactly as the action
    pipeline does.
    """
    problems: list[str] = []
    for attempt in range(1, max_attempts + 1):
        prompt = base_prompt
        if problems:
            rejected = "\n".join(f"- {p}" for p in problems)
            prompt += (
                f"\n\n[Previous attempt rejected]\n{rejected}\n"
                "Fix every issue above and output the complete corrected "
                "result — not a diff."
            )
        try:
            output = (await agent.run(prompt)).output
        except (UnexpectedModelBehavior, ValidationError):
            problems = [
                "The output was malformed. Produce a single valid result that "
                "matches the required schema exactly."
            ]
            if on_progress is not None:
                on_progress(attempt, problems)
            continue

        problems = validate(output)
        if on_progress is not None:
            on_progress(attempt, problems)
        if not problems:
            return output

    raise GenerationFailed(problems)


async def generate_scenario(
    agent: Agent[None, ScenarioSpec],
    brief: str,
    max_attempts: int = 3,
    on_progress: ProgressFn | None = None,
) -> dict:
    """Generate a validated scenario, returned as the dict `load_scenario` reads."""
    spec = await _run_generation(
        agent,
        f"[Theme brief]\n{brief}",
        lambda s: validate_scenario(spec_to_data(s)),
        max_attempts,
        on_progress,
    )
    return spec_to_data(spec)


async def generate_character(
    agent: Agent[None, EntitySpec],
    brief: str,
    world: WorldState,
    location_id: str,
    max_attempts: int = 3,
    on_progress: ProgressFn | None = None,
) -> EntitySpec:
    """Generate a validated character to spawn into `world` at `location_id`."""
    return await _run_generation(
        agent,
        _character_prompt(brief, world, location_id),
        lambda s: validate_new_entity(s, world),
        max_attempts,
        on_progress,
    )


def _character_prompt(brief: str, world: WorldState, location_id: str) -> str:
    loc = world.space.location(location_id)
    lines = [
        f"[Location] id={loc.id} name={loc.name!r} size=[{loc.width},{loc.height}]",
        "blocked tiles: "
        + (str([list(t) for t in sorted(loc.blocked)]) if loc.blocked else "none"),
    ]
    for name, ex in loc.exits.items():
        lines.append(
            f"exit '{name}': position {list(ex.position)}, "
            f"arrival {list(ex.arrival)} in '{ex.to_location}'"
        )
    lines.append("[Characters and objects already here]")
    for e in world.entities_at(location_id):
        tile = list(e.tile) if e.tile is not None else None
        lines.append(f"- {e.id} ({e.kind}) {e.name!r} at {tile}")
    lines.append(f"[Existing entity ids — do not reuse] {sorted(world.entities)}")
    lines.append(f"[Brief]\n{brief}")
    lines.append(
        f"Design one new character to place in location '{location_id}'."
    )
    return "\n".join(lines)
