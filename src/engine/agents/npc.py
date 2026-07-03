"""NPC minds: perceive → retrieve → decide → same pipeline as the player."""

from __future__ import annotations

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

    async def take_turn(self, engine: GameEngine) -> int:
        """One perceive→decide→act cycle. Returns minutes until next wake-up."""
        world = engine.world
        now = world.clock.now
        observed = engine.perception.drain(self.npc_id)
        view = render_actor_view(world, self.npc_id)

        query = "\n".join(observed) if observed else view
        memory_text = self.memory.render(query, now)

        prompt_parts = [f"【世界快照】\n{view}", f"【你的記憶】\n{memory_text}"]
        if observed:
            prompt_parts.append("【剛才的見聞】\n" + "\n".join(f"- {o}" for o in observed))
        prompt_parts.append("現在決定你的下一步。")

        decision = (await self.decision_agent.run("\n\n".join(prompt_parts))).output

        for mem in decision.new_memories:
            self.memory.remember(mem.text, mem.importance, now)
        if decision.plans is not None:
            self.memory.set_plans(decision.plans)

        result = await engine.submit_intent(
            self.npc_id, decision.intent, advance_clock=False
        )
        if not result.ok:
            reasons = "；".join(result.problems)
            self.memory.remember(
                f"我試著「{decision.intent}」但沒有成功（{reasons}）", 3, now
            )

        return max(1, result.duration_minutes) + decision.wake_in_minutes
