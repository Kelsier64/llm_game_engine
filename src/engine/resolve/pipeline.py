"""The shared intent-resolution pipeline: propose → adjudicate → commit → narrate.

Players and NPCs both go through here — a player is just an agent whose
intents come from the keyboard.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import ValidationError
from pydantic_ai import Agent
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models import Model

from engine.core.effects import Custom, Effect, Speak
from engine.core.events import Event
from engine.core.world import ApplyError, WorldState
from engine.llm.prompts import (
    NARRATOR_INSTRUCTIONS,
    PLAUSIBILITY_INSTRUCTIONS,
    PROPOSER_INSTRUCTIONS,
)
from engine.llm.schemas import PlannedStep, PlausibilityVerdict, Proposal
from engine.resolve.expand import expand_effects
from engine.resolve.view import render_actor_view, render_recent_events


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
            proposer_model,
            output_type=Proposal,
            instructions=PROPOSER_INSTRUCTIONS,
            # Let the model self-correct malformed output (e.g. a discriminated
            # effect emitted under the wrong shape) from the validation error.
            retries=3,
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
class _ReadyStep:
    """A plan step that has passed validation and is ready to commit."""

    effects: list[Effect]
    note: str
    location_id: str | None
    duration_minutes: int


@dataclass
class ResolveResult:
    ok: bool
    narration: str
    events: list[Event] = field(default_factory=list)
    duration_minutes: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def event(self) -> Event | None:
        """The last committed event (the whole action for a single-step plan)."""
        return self.events[-1] if self.events else None


class ResolvePipeline:
    def __init__(self, world: WorldState, agents: AgentSet, max_retries: int = 2):
        self.world = world
        self.agents = agents
        self.max_retries = max_retries

    async def resolve(self, actor_id: str, intent: str) -> ResolveResult:
        view = render_actor_view(self.world, actor_id)
        recent = render_recent_events(self.world, actor_id)
        problems: list[str] = []

        for _ in range(self.max_retries + 1):
            prompt = f"【世界快照】\n{view}\n\n"
            if recent:
                prompt += f"【最近發生的事】\n{recent}\n\n"
            prompt += f"【行動意圖】\n{intent}"
            if problems:
                rejected = "\n".join(f"- {p}" for p in problems)
                prompt += f"\n\n【上次提案被駁回】\n{rejected}\n請修正後重新提案。"

            try:
                proposal = (await self.agents.proposer.run(prompt)).output
            except (UnexpectedModelBehavior, ValidationError) as e:
                # The model failed to produce a valid plan even after its own
                # output retries. Treat it as a rejected proposal and re-prompt
                # rather than letting the exception crash the world.
                problems = [f"提案格式無效，無法解析：{e}"]
                continue

            # Validate the whole plan on a throwaway fork first, so a failure in
            # a later step doesn't leave earlier steps committed: the plan is
            # all-or-nothing and can be re-proposed cleanly.
            ready, problems = await self._plan(actor_id, proposal.steps)
            if problems:
                continue

            events: list[Event] = []
            notes: list[str] = []
            speech: list[str] = []
            total_minutes = 0
            for step in ready:
                event = self.world.commit(
                    actor_id,
                    step.effects,
                    intent=intent,
                    note=step.note,
                    location_id=step.location_id,
                )
                events.append(event)
                notes.append(step.note)
                total_minutes += step.duration_minutes
                speech.extend(
                    f"{self.world.get(e.entity_id).name}說:「{e.utterance}」"
                    for e in step.effects
                    if isinstance(e, Speak)
                )

            narration = await self._narrate_success(intent, notes, speech, recent)
            return ResolveResult(
                ok=True,
                narration=narration,
                events=events,
                duration_minutes=total_minutes,
            )

        narration = await self._narrate_failure(actor_id, intent, problems)
        return ResolveResult(ok=False, narration=narration, problems=problems)

    async def _plan(
        self, actor_id: str, steps: list[PlannedStep]
    ) -> tuple[list[_ReadyStep], list[str]]:
        """Dry-run every step against a fork, threading state between them.

        Returns the ready-to-commit steps, or the problems from the first step
        that failed (so nothing is committed and the plan can be re-proposed).
        """
        fork = self.world.fork()
        ready: list[_ReadyStep] = []
        for step in steps:
            expansion = expand_effects(fork, actor_id, step.effects)
            if expansion.problems:
                return [], expansion.problems

            verdict_problem = await self._review_customs(
                actor_id, render_actor_view(fork, actor_id), expansion.effects, fork
            )
            if verdict_problem:
                return [], [verdict_problem]

            try:
                fork.commit(
                    actor_id,
                    expansion.effects,
                    note=step.summary_note,
                    location_id=expansion.final_location_id,
                )
            except ApplyError as e:
                return [], e.problems

            ready.append(
                _ReadyStep(
                    effects=expansion.effects,
                    note=step.summary_note,
                    location_id=expansion.final_location_id,
                    duration_minutes=step.duration_minutes,
                )
            )
        return ready, []

    async def _review_customs(
        self, actor_id: str, view: str, effects: list, world: WorldState
    ) -> str | None:
        customs = [e for e in effects if isinstance(e, Custom)]
        if not customs:
            return None
        actor = world.get(actor_id)
        described = "\n".join(f"- {c.description}" for c in customs)
        prompt = (
            f"【世界情境】\n{view}\n\n"
            f"【{actor.name} 想達成的自訂效果】\n{described}"
        )
        verdict = (await self.agents.plausibility.run(prompt)).output
        if not verdict.allowed:
            return f"自訂效果未通過合理性審查:{verdict.reason}"
        return None

    async def _narrate_success(
        self, intent: str, notes: list[str], speech: list[str], recent: str = ""
    ) -> str:
        prompt = ""
        if recent:
            prompt += f"之前的情境:\n{recent}\n\n"
        prompt += f"玩家的行動意圖:{intent}\n"
        if len(notes) == 1:
            prompt += f"實際發生的事:{notes[0]}"
        else:
            prompt += "實際發生的事（依序）:\n" + "\n".join(f"- {n}" for n in notes)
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
