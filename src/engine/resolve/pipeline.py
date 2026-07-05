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
            prompt = f"[World snapshot]\n{view}\n\n"
            if recent:
                prompt += f"[Recent events]\n{recent}\n\n"
            prompt += f"[Intent]\n{intent}"
            if problems:
                rejected = "\n".join(f"- {p}" for p in problems)
                prompt += (
                    f"\n\n[Previous proposal rejected]\n{rejected}\n"
                    "Fix these issues and propose again."
                )

            try:
                proposal = (await self.agents.proposer.run(prompt)).output
            except (UnexpectedModelBehavior, ValidationError):
                # The model failed to produce a valid plan even after its own
                # output retries. Treat it as a rejected proposal and re-prompt
                # rather than letting the exception crash the world. A concise
                # format reminder recovers better than echoing the raw
                # validation error back at the model.
                problems = [
                    "The proposal was malformed. Output a list of steps; "
                    "each step has effects, summary_note and "
                    "duration_minutes, and every effect must carry a type "
                    "field (move_to / transfer / set_prop / modify_num / "
                    "create_entity / destroy / speak / custom) with its "
                    "other fields flat at the same level — never nested "
                    "under the type name"
                ]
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
                    f'{self.world.get(e.entity_id).name} said: "{e.utterance}"'
                    for e in step.effects
                    if isinstance(e, Speak)
                )

            narration = await self._narrate_success(
                actor_id, intent, notes, speech, recent
            )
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

            verdict_problem = await self._review_step(
                actor_id,
                render_actor_view(fork, actor_id),
                step.summary_note,
                expansion.effects,
                fork,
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

    async def _review_step(
        self, actor_id: str, view: str, note: str, effects: list, world: WorldState
    ) -> str | None:
        """Plausibility review + bookkeeping audit for steps with Custom effects.

        The audit closes the "ghost success" hole: a Custom whose description
        (or the step's note) claims a state change — took the key, walked to
        the study — that no structured effect performs would otherwise commit
        as pretty narration over unmoved state, and the false note would feed
        every bystander's perception as fact.
        """
        customs = [e for e in effects if isinstance(e, Custom)]
        if not customs:
            return None
        actor = world.get(actor_id)
        described = "\n".join(f"- {c.description}" for c in customs)
        committed = "\n".join(f"- {e.model_dump_json()}" for e in effects)
        prompt = (
            f"[World context]\n{view}\n\n"
            f"[Custom effect {actor.name} wants to achieve]\n{described}\n\n"
            f"[Step log note]\n{note}\n\n"
            f"[Structured effects that will actually be committed]\n{committed}"
        )
        verdict = (await self.agents.plausibility.run(prompt)).output
        if not verdict.allowed:
            return f"custom effect failed the plausibility review: {verdict.reason}"
        if verdict.unbacked_claims:
            claims = "; ".join(verdict.unbacked_claims)
            return (
                "the step's description/note claims outcomes its effects don't "
                f"perform: {claims}. Add the matching effect (transfer for "
                "taking, move_to for going, set_prop for unlocking, modify_num "
                "for damage or payment, destroy for breaking) or reword the "
                "description and note as a mere attempt"
            )
        return None

    async def _narrate_success(
        self,
        actor_id: str,
        intent: str,
        notes: list[str],
        speech: list[str],
        recent: str = "",
    ) -> str:
        actor = self.world.get(actor_id)
        # The note names the actor in the third person; the narrator must know
        # that name refers to "you" or it produces "You didn't...; actually
        # <name> did...".
        prompt = (
            f'(The "you" being narrated is {actor.name}; always say "you", '
            "never that name.)\n"
        )
        if recent:
            prompt += f"Earlier context:\n{recent}\n\n"
        prompt += f"Intent: {intent}\n"
        if len(notes) == 1:
            prompt += f"What actually happened: {notes[0]}"
        else:
            prompt += "What actually happened (in order):\n" + "\n".join(
                f"- {n}" for n in notes
            )
        if speech:
            prompt += "\nWords spoken:\n" + "\n".join(speech)
        return (await self.agents.narrator.run(prompt)).output

    async def _narrate_failure(
        self, actor_id: str, intent: str, problems: list[str]
    ) -> str:
        actor = self.world.get(actor_id)
        reasons = "; ".join(problems) if problems else "unknown reasons"
        prompt = (
            f'(The "you" being narrated is {actor.name}; always say "you".)\n'
            f"Intent: {intent}\n"
            f"The action failed because: {reasons}\n"
            "Narrate this unsuccessful attempt in the second person."
        )
        return (await self.agents.narrator.run(prompt)).output
