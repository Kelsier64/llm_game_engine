"""The director: keeps the world alive and under tension.

It periodically reads recent event notes and may inject an environmental
event (weather, distant sounds, off-stage happenings). It never controls a
character and never changes structured state — its output is a pure
narrative event broadcast through the normal commit path, so characters
perceive and remember it like anything else.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.models import Model

if TYPE_CHECKING:
    from engine.api import GameEngine

DIRECTOR_INSTRUCTIONS = """\
You are the narrative director of this simulated world. You receive a
summary of recent events and judge the world's dramatic pacing:
- If things have been flat or tension-free, inject one *environmental
  event*: a change of weather, a distant sound, some worldly stirring that
  belongs to no present character. Keep it subtle, suggestive, and
  consistent with the setting. Write in English.
- You control no character and change no entity's state directly; you only
  provide an event description.
- If recent events are already rich enough, set inject to false — never
  inject for injection's sake.
- note is one or two third-person sentences; location_id is where the event
  happens, or null for a global event (like weather)."""


class DirectorCall(BaseModel):
    inject: bool
    note: str = ""
    location_id: str | None = Field(
        default=None, description="Location id of the event; null for global"
    )


def build_director_agent(model: Model) -> Agent[None, DirectorCall]:
    return Agent(model, output_type=DirectorCall, instructions=DIRECTOR_INSTRUCTIONS)


class Director:
    def __init__(
        self, agent: Agent[None, DirectorCall], every_minutes: int = 120
    ) -> None:
        self.agent = agent
        self.every_minutes = every_minutes

    async def sweep(self, engine: GameEngine) -> None:
        world = engine.world
        recent = world.log.events[-15:]
        lines = [
            f"[{e.game_time:%m-%d %H:%M}] {e.note}" for e in recent if e.note
        ]
        summary = "\n".join(lines) if lines else "(no recent events)"
        prompt = (
            f"Current game time: {world.clock.now:%Y-%m-%d %H:%M}\n"
            f"World locations: {', '.join(world.space.locations)}\n\n"
            f"[Recent events]\n{summary}"
        )
        call = (await self.agent.run(prompt)).output
        if not call.inject or not call.note.strip():
            return
        location_id = (
            call.location_id
            if call.location_id and world.space.has(call.location_id)
            else None
        )
        engine.commit_world_event(call.note.strip(), location_id)
