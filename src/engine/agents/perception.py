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
        # Last known location per character, so a cross-location move can be
        # announced to observers at the origin. A departure event's own
        # location_id is the destination — without this, someone stepping
        # through a gate simply vanishes from the bystanders' point of view.
        self._locations: dict[str, str | None] = {
            e.id: e.location_id
            for e in world.entities.values()
            if e.kind == KIND_CHARACTER
        }

    def _notice_departure(self, event: Event) -> None:
        actor = self.world.entities.get(event.actor_id)
        if actor is None or actor.kind != KIND_CHARACTER:
            return
        prev = self._locations.get(event.actor_id)
        self._locations[event.actor_id] = actor.location_id
        if prev is None or actor.location_id == prev:
            return
        destination = (
            self.world.space.location(actor.location_id).name
            if actor.location_id is not None and self.world.space.has(actor.location_id)
            else None
        )
        line = f"[{event.game_time:%m-%d %H:%M}] {actor.name} left"
        line += f" for {destination}." if destination else "."
        for character in self.world.entities_at(prev):
            if character.kind == KIND_CHARACTER and character.id != event.actor_id:
                self._buffers.setdefault(character.id, []).append(line)

    def on_event(self, event: Event) -> None:
        self._notice_departure(event)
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
                lines.append(f'{name} said: "{effect.utterance}"')

        for character in recipients:
            if character.id == event.actor_id:
                continue  # you don't "observe" your own action; it's memory
            self._buffers.setdefault(character.id, []).extend(lines)

    def drain(self, actor_id: str) -> list[str]:
        return self._buffers.pop(actor_id, [])

    def peek(self, actor_id: str) -> list[str]:
        return list(self._buffers.get(actor_id, []))
