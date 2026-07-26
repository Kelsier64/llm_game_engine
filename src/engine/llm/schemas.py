"""Pydantic models used as `output_type` for the pipeline's agents."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from engine.core.effects import Effect


class PlannedStep(BaseModel):
    """One atomic action within a plan; committed as its own event."""

    effects: list[Effect]
    summary_note: str = Field(
        description=(
            "One third-person sentence stating the objective fact of this "
            "step (for bystanders and the log), in English. Name the acting "
            "character as the subject, not a bare pronoun; if the step "
            "speaks, don't quote or paraphrase the words (they are shown "
            "separately)"
        )
    )
    duration_minutes: int = Field(
        default=0,
        ge=0,
        description="Game minutes this step takes; 0 for instant actions",
    )


class Proposal(BaseModel):
    """The proposer's plan for a free-text intent: one or more ordered steps.

    A simple intent is a single step; a chained request ("pick up the sword,
    walk to the castle, put it on the table") becomes several steps executed
    in order, each its own event.
    """

    steps: list[PlannedStep] = Field(
        min_length=1, description="Action steps executed in order; at least one"
    )


class PlausibilityVerdict(BaseModel):
    """Small-model review of a flagged step.

    Three judgements in one pass: is the act plausible in this world, and does
    the bookkeeping match the story in *both* directions — every outcome the
    step claims backed by an effect, and every effect asked for by the intent.
    The two failure modes are mirror images: narration over unmoved state, and
    state moving with nothing said about it.
    """

    allowed: bool
    reason: str = ""
    unbacked_claims: list[str] = Field(
        default_factory=list,
        description=(
            "State changes the description or note claims happened but no "
            "effect in the step actually performs; empty when the story "
            "matches the bookkeeping"
        ),
    )
    unasked_effects: list[str] = Field(
        default_factory=list,
        description=(
            "Effects that change something neither the character's stated "
            "intent nor the step's note asked for — a stray target, an item "
            "quietly destroyed or handed over, a prop nobody mentioned; empty "
            "when every effect serves the intent"
        ),
    )


class ContestVerdict(BaseModel):
    """Referee ruling on a contested act (attack, grab, restraint attempt).

    A reflex-level adjudication of whether the act connects — the defender's
    considered response still comes on their own (reactively woken) turn.
    """

    outcome: Literal["avoided", "grazed", "solid"] = Field(
        description=(
            "How hard the act connects, a graded scale the engine turns into a "
            'toll multiplier: "avoided" (0x — no mechanical effect, though the '
            'attempt still happened), "grazed" (half the numeric harm; a '
            'restraint attempt fails to hold), or "solid" (full effect; a '
            "restraint holds). You pick the tier, not the number — the engine "
            "scales the proposed toll"
        )
    )
    note: str = Field(
        description=(
            "One objective third-person English sentence stating the attempt "
            "and its outcome, including the defender's visible reaction; name "
            "attacker and defender rather than a bare pronoun; it replaces "
            "the step's log note"
        )
    )
    reason: str = ""


class MemoryWrite(BaseModel):
    text: str = Field(description="What to remember, in the first person")
    importance: int = Field(ge=1, le=10, description="Importance 1-10")


class ActionSuggestions(BaseModel):
    """Candidate next intents offered to the player.

    Plain intent text only: a picked option is fed back through
    submit_intent and the full propose/adjudicate pipeline exactly like
    typed input — it carries no authority of its own.
    """

    options: list[str] = Field(
        max_length=4,
        description=(
            "2-4 short free-text intent sentences the player might type "
            "next, in English"
        ),
    )


class NpcDecision(BaseModel):
    """An NPC's decision for its turn."""

    intent: str = Field(
        description=(
            "The one thing you do next, as a free-text sentence (it goes to "
            "the effect proposer)"
        )
    )
    new_memories: list[MemoryWrite] = Field(
        default_factory=list, description="Things from this turn worth remembering"
    )
    plans: list[str] | None = Field(
        default=None,
        description="Updated short-term plans; omit when no change is needed",
    )
    wake_in_minutes: int = Field(
        default=30,
        ge=1,
        description="Game minutes until you act again after this",
    )
