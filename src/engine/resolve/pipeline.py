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
from engine.core.entity import KIND_CHARACTER, Entity
from engine.core.events import Event
from engine.core.world import ApplyError, WorldState
from engine.llm.prompts import (
    CONTEST_INSTRUCTIONS,
    NARRATOR_INSTRUCTIONS,
    PLAUSIBILITY_INSTRUCTIONS,
    PROPOSER_INSTRUCTIONS,
)
from engine.llm.schemas import (
    ContestVerdict,
    PlannedStep,
    PlausibilityVerdict,
    Proposal,
)
from engine.resolve.expand import expand_effects
from engine.resolve.view import render_actor_view, render_recent_events


@dataclass
class AgentSet:
    proposer: Agent[None, Proposal]
    narrator: Agent[None, str]
    plausibility: Agent[None, PlausibilityVerdict]
    contest: Agent[None, ContestVerdict]


def build_agents(
    proposer_model: Model,
    narrator_model: Model | None = None,
    plausibility_model: Model | None = None,
    contest_model: Model | None = None,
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
        contest=Agent(
            contest_model or plausibility_model or proposer_model,
            output_type=ContestVerdict,
            instructions=CONTEST_INSTRUCTIONS,
        ),
    )


# The contest referee names a graded tier; the engine owns the number. Keeping
# the tier→multiplier map here (not in the prompt or the proposal) is what takes
# magnitude out of the attacker's wording — the referee decides how hard a blow
# lands, and this table decides what that means numerically.
_CONTEST_MULTIPLIER: dict[str, float] = {
    "avoided": 0.0,
    "grazed": 0.5,
    "solid": 1.0,
}
# Tiers on which a restraint attempt actually takes hold; on the others the
# hold slips and its set_prop is dropped.
_RESTRAINT_HOLDS: frozenset[str] = frozenset({"solid"})


def _is_hostile(
    effect: Effect, defenders: set[str], restraint_keys: frozenset[str]
) -> bool:
    """A mechanical toll on a defender: harm, or a restraint taking hold."""
    if effect.type == "modify_num":
        return effect.entity_id in defenders and effect.delta < 0
    if effect.type == "set_prop":
        return (
            effect.entity_id in defenders
            and effect.key in restraint_keys
            and bool(effect.value)
        )
    return False


def _contested_defenders(
    world: WorldState, actor_id: str, effects: list[Effect]
) -> set[str]:
    """Present, living, unrestrained characters the step tries to harm or
    restrain. They get a referee ruling; corpses, the already-bound and the
    absent don't (an attack on a helpless target simply lands)."""
    actor = world.get(actor_id)
    restraint_keys = world.prop_classes.restraint
    targeted: set[str] = set()
    for e in effects:
        if e.type == "modify_num" and e.delta < 0 and e.entity_id != actor_id:
            targeted.add(e.entity_id)
        elif (
            e.type == "set_prop"
            and e.entity_id != actor_id
            and e.key in restraint_keys
            and bool(e.value)
        ):
            targeted.add(e.entity_id)
    defenders: set[str] = set()
    for target_id in targeted:
        target = world.entities.get(target_id)
        if target is None or target.kind != KIND_CHARACTER:
            continue
        if world.prop_classes.is_dead(target) or world.prop_classes.is_restrained(
            target
        ):
            continue
        if target.location_id != actor.location_id:
            continue
        defenders.add(target_id)
    return defenders


def _describe_defender(entity: Entity) -> str:
    bits = [f"{entity.name} (id: {entity.id})"]
    if entity.description:
        bits.append(entity.description)
    if entity.props:
        props = ", ".join(
            f"{k}={v}"
            + (f" ({entity.prop_meta[k]})" if k in entity.prop_meta else "")
            for k, v in sorted(entity.props.items())
        )
        bits.append(f"status: {props}")
    return "- " + " — ".join(bits)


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

    async def resolve(
        self, actor_id: str, intent: str, narrate: bool = True
    ) -> ResolveResult:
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
                    "transfer_num / create_entity / destroy / speak / custom) "
                    "with its "
                    "other fields flat at the same level — never nested "
                    "under the type name"
                ]
                continue

            # Validate the whole plan on a throwaway fork first, so a failure in
            # a later step doesn't leave earlier steps committed: the plan is
            # all-or-nothing and can be re-proposed cleanly.
            ready, problems = await self._plan(actor_id, intent, proposal.steps)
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

            narration = (
                await self._narrate_success(actor_id, intent, notes, speech, recent)
                if narrate
                else ""
            )
            return ResolveResult(
                ok=True,
                narration=narration,
                events=events,
                duration_minutes=total_minutes,
            )

        narration = (
            await self._narrate_failure(actor_id, intent, problems) if narrate else ""
        )
        return ResolveResult(ok=False, narration=narration, problems=problems)

    async def _plan(
        self, actor_id: str, intent: str, steps: list[PlannedStep]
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
                intent,
                render_actor_view(fork, actor_id),
                step.summary_note,
                expansion.effects,
                fork,
                expansion.review_reasons,
            )
            if verdict_problem:
                return [], [verdict_problem]

            effects, note = expansion.effects, step.summary_note
            defenders = _contested_defenders(fork, actor_id, effects)
            if defenders:
                effects, note = await self._contest_step(
                    actor_id, fork, effects, note, defenders
                )

            try:
                fork.commit(
                    actor_id,
                    effects,
                    note=note,
                    location_id=expansion.final_location_id,
                )
            except ApplyError as e:
                return [], e.problems

            ready.append(
                _ReadyStep(
                    effects=effects,
                    note=note,
                    location_id=expansion.final_location_id,
                    duration_minutes=step.duration_minutes,
                )
            )
        return ready, []

    async def _review_step(
        self,
        actor_id: str,
        intent: str,
        view: str,
        note: str,
        effects: list,
        world: WorldState,
        review_reasons: list[str] | None = None,
    ) -> str | None:
        """Plausibility review + two-way bookkeeping audit for flagged steps.

        Runs when a step carries Custom effects, or when a guard flagged a
        sensitive structured effect (creating entities, destroying anything,
        touching another entity's state, unlocking with no known key).

        This is the only layer that sees the actor's *original intent*, the
        step's note and the committed effects at once — everything below it
        judges a single effect against world state, which cannot notice that
        the effects and the sentence are about different things. So the audit
        runs in both directions:

        - `unbacked_claims` — the note claims a change no effect performs
          ("ghost success": pretty narration over unmoved state).
        - `unasked_effects` — an effect performs a change neither the intent
          nor the note asked for ("drink from my ale" committing
          destroy(purse), or a mug silently leaving the inventory).
        """
        customs = [e for e in effects if isinstance(e, Custom)]
        if not customs and not review_reasons:
            return None
        actor = world.get(actor_id)
        described = "\n".join(f"- {c.description}" for c in customs) or f"- {note}"
        committed = "\n".join(f"- {e.model_dump_json()}" for e in effects)
        prompt = (
            f"[World context]\n{view}\n\n"
            f"[What {actor.name} actually asked to do]\n{intent}\n\n"
            f"[What this step is meant to achieve]\n{described}\n\n"
            f"[Step log note]\n{note}\n\n"
            f"[Structured effects that will actually be committed]\n{committed}"
        )
        if review_reasons:
            flagged = "\n".join(f"- {r}" for r in review_reasons)
            prompt += f"\n\n[Flagged by the engine for review]\n{flagged}"
        verdict = (await self.agents.plausibility.run(prompt)).output
        if not verdict.allowed:
            return f"custom effect failed the plausibility review: {verdict.reason}"
        if verdict.unbacked_claims:
            claims = "; ".join(verdict.unbacked_claims)
            return (
                "the step's description/note claims outcomes its effects don't "
                f"perform: {claims}. Add the matching effect (transfer for "
                "taking, move_to for going, set_prop for unlocking, modify_num "
                "for damage, transfer_num for payment or loot, destroy for "
                "breaking) or reword the description and note as a mere attempt"
            )
        if verdict.unasked_effects:
            unasked = "; ".join(verdict.unasked_effects)
            return (
                "the step commits changes nobody asked for: "
                f"{unasked}. Every effect must serve the stated intent and be "
                "stated in the note — drop the stray effect, or target the "
                "entity the intent actually names"
            )
        return None

    async def _contest_step(
        self,
        actor_id: str,
        world: WorldState,
        effects: list[Effect],
        note: str,
        defenders: set[str],
    ) -> tuple[list[Effect], str]:
        """Referee a contested act (attack, grab, restraint attempt).

        A reflex-level ruling on how hard the act connects. The referee names a
        graded tier; the engine — not the referee, not the proposer — turns it
        into a numeric multiplier (`_CONTEST_MULTIPLIER`) on the proposed toll:
        "solid" keeps it, "grazed" halves it, "avoided" strips it. A restraint
        only holds on a tier in `_RESTRAINT_HOLDS`. The attempt commits as an
        event either way, and the referee's note replaces the step note so the
        log always states the true outcome. The defender's considered response
        stays on their own (reactively woken) turn.
        """
        actor = world.get(actor_id)
        restraint_keys = world.prop_classes.restraint
        acts = [e.description for e in effects if isinstance(e, Custom)] or [note]
        toll = "\n".join(
            f"- {e.model_dump_json()}"
            for e in effects
            if _is_hostile(e, defenders, restraint_keys)
        )
        prompt = (
            f"[World context]\n{render_actor_view(world, actor_id)}\n\n"
            f"[The contested act by {actor.name}]\n"
            + "\n".join(f"- {a}" for a in acts)
            + f"\n\n[Proposed mechanical toll]\n{toll}\n\n"
            + "[Defender(s)]\n"
            + "\n".join(_describe_defender(world.get(d)) for d in sorted(defenders))
        )
        verdict = (await self.agents.contest.run(prompt)).output
        multiplier = _CONTEST_MULTIPLIER.get(verdict.outcome, 1.0)
        restraint_holds = verdict.outcome in _RESTRAINT_HOLDS
        kept: list[Effect] = []
        for e in effects:
            if not _is_hostile(e, defenders, restraint_keys):
                kept.append(e)
            elif e.type == "modify_num":
                if multiplier >= 1.0:
                    kept.append(e)
                elif multiplier > 0.0:
                    kept.append(e.model_copy(update={"delta": e.delta * multiplier}))
                # multiplier == 0 → the toll is stripped
            elif restraint_holds:  # a restraint set_prop that took hold
                kept.append(e)
            # else the hold failed and is dropped
        effects = kept
        if verdict.note.strip():
            note = verdict.note.strip()
        return effects, note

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
