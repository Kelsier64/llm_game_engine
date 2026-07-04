"""Pydantic models used as `output_type` for the pipeline's agents."""

from __future__ import annotations

from pydantic import BaseModel, Field

from engine.core.effects import Effect


class PlannedStep(BaseModel):
    """One atomic action within a plan; committed as its own event."""

    effects: list[Effect]
    summary_note: str = Field(
        description="第三人稱一句話，描述這一步的客觀事實（給旁觀者與日誌）"
    )
    duration_minutes: int = Field(
        default=0, ge=0, description="這一步花費的遊戲分鐘數；立即動作為 0"
    )


class Proposal(BaseModel):
    """The proposer's plan for a free-text intent: one or more ordered steps.

    A simple intent is a single step; a chained request ("撿劍，走到城堡，放到桌上")
    becomes several steps executed in order, each its own event.
    """

    steps: list[PlannedStep] = Field(
        min_length=1, description="依序執行的行動步驟，至少一步"
    )


class PlausibilityVerdict(BaseModel):
    """Small-model review of a Custom effect."""

    allowed: bool
    reason: str = ""


class MemoryWrite(BaseModel):
    text: str = Field(description="要記住的事，第一人稱")
    importance: int = Field(ge=1, le=10, description="重要性 1-10")


class NpcDecision(BaseModel):
    """An NPC's decision for its turn."""

    intent: str = Field(description="下一步要做的事，一句自由文字（會交給效果提案器）")
    new_memories: list[MemoryWrite] = Field(
        default_factory=list, description="這回合值得記住的事"
    )
    plans: list[str] | None = Field(
        default=None, description="更新後的短期計畫；不需更新時省略"
    )
    wake_in_minutes: int = Field(
        default=30, ge=1, description="做完這件事後，隔多少遊戲分鐘再行動"
    )
