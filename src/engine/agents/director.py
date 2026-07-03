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
你是這個模擬世界的敘事導演。你會收到最近發生的事件摘要，判斷世界的敘事節奏：
- 若最近平淡無事或缺乏張力，注入一個「環境事件」：天氣變化、遠處的聲響、
  不屬於任何在場角色的世界動靜。事件要含蓄、留有想像空間，並與世界觀一致。
- 你不能控制任何角色、不能直接改變任何實體的狀態；只能提供事件描述。
- 若最近事件已經夠豐富，inject 填 false，不要為了注入而注入。
- note 用第三人稱一到兩句；location_id 填事件發生的地點，全域事件（如天氣）填 null。"""


class DirectorCall(BaseModel):
    inject: bool
    note: str = ""
    location_id: str | None = Field(
        default=None, description="事件地點 id；全域事件為 null"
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
        summary = "\n".join(lines) if lines else "（最近沒有任何事件）"
        prompt = (
            f"現在的遊戲時間:{world.clock.now:%Y-%m-%d %H:%M}\n"
            f"世界的地點:{'、'.join(world.space.locations)}\n\n"
            f"【最近發生的事】\n{summary}"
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
