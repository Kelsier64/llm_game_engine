"""Perception: route committed events into the buffers of characters who can
see them. Characters (including the player) consume their buffer on their
next turn."""

from __future__ import annotations

from engine.core.entity import KIND_CHARACTER
from engine.core.events import Event
from engine.core.world import WorldState


class PerceptionService:
    def __init__(self, world: WorldState) -> None:
        self.world = world
        self._buffers: dict[str, list[str]] = {}

    def on_event(self, event: Event) -> None:
        if not event.note and not any(
            e.type == "speak" for e in event.effects
        ):
            return
        if event.location_id is None:  # global events reach everyone
            recipients = [
                e for e in self.world.entities.values() if e.kind == KIND_CHARACTER
            ]
        else:
            recipients = [
                e
                for e in self.world.entities_at(event.location_id)
                if e.kind == KIND_CHARACTER
            ]

        lines = [f"[{event.game_time:%m-%d %H:%M}] {event.note}".rstrip()]
        for effect in event.effects:
            if effect.type == "speak":
                speaker = self.world.entities.get(effect.entity_id)
                name = speaker.name if speaker else effect.entity_id
                lines.append(f"{name}說:「{effect.utterance}」")

        for character in recipients:
            if character.id == event.actor_id:
                continue  # you don't "observe" your own action; it's memory
            self._buffers.setdefault(character.id, []).extend(lines)

    def drain(self, actor_id: str) -> list[str]:
        return self._buffers.pop(actor_id, [])

    def peek(self, actor_id: str) -> list[str]:
        return list(self._buffers.get(actor_id, []))
