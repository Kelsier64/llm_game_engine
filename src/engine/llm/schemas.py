"""Pydantic models used as `output_type` for the pipeline's agents."""

from __future__ import annotations

from pydantic import BaseModel, Field

from engine.core.effects import Effect


class PlannedStep(BaseModel):
    """One atomic action within a plan; committed as its own event."""

    effects: list[Effect]
    summary_note: str = Field(
        description=(
            "One third-person sentence stating the objective fact of this "
            "step (for bystanders and the log), in English"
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
    """Small-model review of a Custom effect."""

    allowed: bool
    reason: str = ""


class MemoryWrite(BaseModel):
    text: str = Field(description="What to remember, in the first person")
    importance: int = Field(ge=1, le=10, description="Importance 1-10")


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
