"""NPC minds: perceive → retrieve → decide → same pipeline as the player."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from pydantic_ai import Agent
from pydantic_ai.models import Model

from engine.agents.memory import MemoryStore
from engine.llm.prompts import NPC_DECISION_INSTRUCTIONS
from engine.llm.schemas import NpcDecision
from engine.resolve.view import render_actor_view

if TYPE_CHECKING:
    from engine.api import GameEngine


def build_decision_agent(model: Model) -> Agent[None, NpcDecision]:
    return Agent(model, output_type=NpcDecision, instructions=NPC_DECISION_INSTRUCTIONS)


class NpcMind:
    def __init__(
        self,
        npc_id: str,
        decision_agent: Agent[None, NpcDecision],
        memory: MemoryStore | None = None,
    ) -> None:
        self.npc_id = npc_id
        self.decision_agent = decision_agent
        self.memory = memory or MemoryStore()
        self.offscreen_since: datetime | None = None

    def mark_offscreen(self, at: datetime) -> None:
        """Called when a turn is skipped because no observer is around."""
        if self.offscreen_since is None:
            self.offscreen_since = at

    async def take_turn(self, engine: GameEngine) -> int:
        """One perceive→decide→act cycle. Returns minutes until next wake-up."""
        world = engine.world
        now = world.clock.now
        observed = engine.perception.drain(self.npc_id)
        view = render_actor_view(world, self.npc_id)

        query = "\n".join(observed) if observed else view
        memory_text = self.memory.render(query, now)

        prompt_parts = [f"[World snapshot]\n{view}", f"[Your memory]\n{memory_text}"]
        if self.offscreen_since is not None:
            gap_hours = (now - self.offscreen_since).total_seconds() / 3600
            idle_note = (
                f"From {self.offscreen_since:%m-%d %H:%M} until now "
                f"(about {gap_hours:.1f} hours), you went about your usual "
                "routine; nothing notable happened."
            )
            self.memory.remember(idle_note, 1, now)
            prompt_parts.append(f"[Meanwhile]\n{idle_note}")
            self.offscreen_since = None
        if observed:
            prompt_parts.append(
                "[What you just witnessed]\n" + "\n".join(f"- {o}" for o in observed)
            )
        prompt_parts.append("Now decide your next move.")

        decision = (await self.decision_agent.run("\n\n".join(prompt_parts))).output

        for mem in decision.new_memories:
            self.memory.remember(mem.text, mem.importance, now)
        if decision.plans is not None:
            self.memory.set_plans(decision.plans)

        # narrate=False: the narrator writes second-person prose for a player to
        # read, and nobody reads an NPC's. Only `problems` and
        # `duration_minutes` are used below, so narrating here would buy a
        # string and throw it away — one wasted model call per NPC turn, on the
        # path that already scales with how many characters share the room.
        result = await engine.submit_intent(
            self.npc_id, decision.intent, advance_clock=False, narrate=False
        )
        if not result.ok:
            reasons = "；".join(result.problems)
            self.memory.remember(
                f'I tried to "{decision.intent}" but failed ({reasons})', 3, now
            )

        return max(1, result.duration_minutes) + decision.wake_in_minutes
