"""Pydantic models used as `output_type` for the pipeline's agents."""

from __future__ import annotations

from pydantic import BaseModel, Field

from engine.core.effects import Effect


class Proposal(BaseModel):
    """The proposer's structured answer to a free-text intent."""

    effects: list[Effect]
    summary_note: str = Field(
        description="第三人稱一句話，描述這個行動的客觀事實（給旁觀者與日誌）"
    )
    duration_minutes: int = Field(
        default=0, ge=0, description="行動花費的遊戲分鐘數；立即動作為 0"
    )


class PlausibilityVerdict(BaseModel):
    """Small-model review of a Custom effect."""

    allowed: bool
    reason: str = ""
