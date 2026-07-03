"""The shared intent-resolution pipeline: propose → adjudicate → commit → narrate.

Players and NPCs both go through here — a player is just an agent whose
intents come from the keyboard.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic_ai import Agent
from pydantic_ai.models import Model

from engine.core.effects import Custom
from engine.core.events import Event
from engine.core.world import ApplyError, WorldState
from engine.llm.prompts import (
    NARRATOR_INSTRUCTIONS,
    PLAUSIBILITY_INSTRUCTIONS,
    PROPOSER_INSTRUCTIONS,
)
from engine.llm.schemas import PlausibilityVerdict, Proposal
from engine.resolve.expand import expand_effects
from engine.resolve.view import render_actor_view


@dataclass
class AgentSet:
    proposer: Agent[None, Proposal]
    narrator: Agent[None, str]
    plausibility: Agent[None, PlausibilityVerdict]


def build_agents(
    proposer_model: Model,
    narrator_model: Model | None = None,
    plausibility_model: Model | None = None,
) -> AgentSet:
    return AgentSet(
        proposer=Agent(
            proposer_model, output_type=Proposal, instructions=PROPOSER_INSTRUCTIONS
        ),
        narrator=Agent(
            narrator_model or proposer_model,
            output_type=str,
            instructions=NARRATOR_INSTRUCTIONS,
        ),
        plausibility=Agent(
            plausibility_model or proposer_model,
            output_type=PlausibilityVerdict,
            instructions=PLAUSIBILITY_INSTRUCTIONS,
        ),
    )


@dataclass
class ResolveResult:
    ok: bool
    narration: str
    event: Event | None = None
    duration_minutes: int = 0
    problems: list[str] = field(default_factory=list)


class ResolvePipeline:
    def __init__(self, world: WorldState, agents: AgentSet, max_retries: int = 2):
        self.world = world
        self.agents = agents
        self.max_retries = max_retries

    async def resolve(self, actor_id: str, intent: str) -> ResolveResult:
        view = render_actor_view(self.world, actor_id)
        problems: list[str] = []

        for _ in range(self.max_retries + 1):
            prompt = f"【世界快照】\n{view}\n\n【行動意圖】\n{intent}"
            if problems:
                rejected = "\n".join(f"- {p}" for p in problems)
                prompt += f"\n\n【上次提案被駁回】\n{rejected}\n請修正後重新提案。"

            proposal = (await self.agents.proposer.run(prompt)).output

            expansion = expand_effects(self.world, actor_id, proposal.effects)
            if expansion.problems:
                problems = expansion.problems
                continue

            verdict_problem = await self._review_customs(
                actor_id, view, expansion.effects
            )
            if verdict_problem:
                problems = [verdict_problem]
                continue

            try:
                event = self.world.commit(
                    actor_id,
                    expansion.effects,
                    intent=intent,
                    note=proposal.summary_note,
                    location_id=expansion.final_location_id,
                )
            except ApplyError as e:
                problems = e.problems
                continue

            narration = await self._narrate_success(intent, proposal)
            return ResolveResult(
                ok=True,
                narration=narration,
                event=event,
                duration_minutes=proposal.duration_minutes,
            )

        narration = await self._narrate_failure(actor_id, intent, problems)
        return ResolveResult(ok=False, narration=narration, problems=problems)

    async def _review_customs(
        self, actor_id: str, view: str, effects: list
    ) -> str | None:
        customs = [e for e in effects if isinstance(e, Custom)]
        if not customs:
            return None
        actor = self.world.get(actor_id)
        described = "\n".join(f"- {c.description}" for c in customs)
        prompt = (
            f"【世界情境】\n{view}\n\n"
            f"【{actor.name} 想達成的自訂效果】\n{described}"
        )
        verdict = (await self.agents.plausibility.run(prompt)).output
        if not verdict.allowed:
            return f"自訂效果未通過合理性審查:{verdict.reason}"
        return None

    async def _narrate_success(self, intent: str, proposal: Proposal) -> str:
        speech = [
            f"{self.world.get(e.entity_id).name}說:「{e.utterance}」"
            for e in proposal.effects
            if getattr(e, "type", "") == "speak"
        ]
        prompt = (
            f"玩家的行動意圖:{intent}\n"
            f"實際發生的事:{proposal.summary_note}\n"
            f"耗時:{proposal.duration_minutes} 分鐘"
        )
        if speech:
            prompt += "\n說出的話:\n" + "\n".join(speech)
        return (await self.agents.narrator.run(prompt)).output

    async def _narrate_failure(
        self, actor_id: str, intent: str, problems: list[str]
    ) -> str:
        actor = self.world.get(actor_id)
        reasons = "；".join(problems) if problems else "原因不明"
        prompt = (
            f"{actor.name} 的行動意圖:{intent}\n"
            f"行動失敗了，原因:{reasons}\n"
            "請以第二人稱敘述這次未能成功的嘗試。"
        )
        return (await self.agents.narrator.run(prompt)).output
