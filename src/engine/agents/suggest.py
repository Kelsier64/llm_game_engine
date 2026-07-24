"""Suggested next actions for the player: a UX nicety, never an authority.

Suggestions are plain intent text; a picked option is fed back through the
same propose/adjudicate pipeline as anything typed at the keyboard, so it
carries no more weight than a sentence the player wrote themselves.
"""

from __future__ import annotations

from pydantic_ai import Agent
from pydantic_ai.models import Model

from engine.core.world import WorldState
from engine.llm.prompts import SUGGESTER_INSTRUCTIONS
from engine.llm.schemas import ActionSuggestions
from engine.resolve.view import render_actor_view, render_recent_events


def build_suggester_agent(model: Model) -> Agent[None, ActionSuggestions]:
    return Agent(
        model, output_type=ActionSuggestions, instructions=SUGGESTER_INSTRUCTIONS
    )


class ActionSuggester:
    def __init__(self, agent: Agent[None, ActionSuggestions]) -> None:
        self.agent = agent

    async def suggest(self, world: WorldState, actor_id: str) -> list[str]:
        """2-4 candidate intents, or [] on any model failure.

        The broad catch is deliberate: suggestions are decoration and must
        never block or crash the play loop. A flaky small model just means
        no menu this turn — the player types freely as always.
        """
        view = render_actor_view(world, actor_id)
        recent = render_recent_events(world, actor_id)
        prompt = f"[World snapshot]\n{view}\n\n"
        if recent:
            prompt += f"[Recent events]\n{recent}\n\n"
        prompt += "Suggest the player's possible next actions."
        try:
            output = (await self.agent.run(prompt)).output
        except Exception:
            return []
        options = [o.strip() for o in output.options if o.strip()]
        return options[:4]
